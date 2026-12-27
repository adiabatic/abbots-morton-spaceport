"""The sweeps' Python-to-binary boundary, and the mini builds the sweeps' fixtures hold.

The conformance gate and `make conform-deep` run the sweeps in the binaries: `ams-build sweep-facts` writes the facts every unit reads (`engine/tools/sweep_facts_exec.py`), and `ams-sweep sweep-run` cuts the units, runs them, merges their results and writes the summary (`engine/tools/sweep_run_exec.py`). The sweeps' own behavior is the packages' tests' (`sweep_facts_cases_tests.blood` in `engine/build-blood/`, `sweep_unit_tests.blood` and `sweep_run_tests.blood` in `engine/sweep-blood/`). This module holds what crosses the boundary: the requests the exec modules write, how they decode the answers and refusals, that every caller reads the answer's `pass` and not the exit status, how a stop reaches the driver and leaves no unit behind, and the constants the programs and the Python both spell.

It also builds the two mini fonts `mini` and `leaky`, which `engine/fixtures/make_sweep_mini.py` writes into `engine/fixtures/sweep-mini/`. `mini` is the pipeline's mini fixture with the kern lookup, two ligatures, the ZWNJ lock, the space, the namer dot, the ss10 copies and a cosmetic set, compiled from the kernel's own tables as run_build compiles the shipped font, and compiled again with substitutions that double a letter before a space (`_doubling_code`) and that swap one ss10 copy for another before a space (`_swapping_code`). `leaky` shows the leak the ZWNJ lock closes: with a join row shipped ahead of its boundary row (`_misordered`), HarfBuzz settles a letter across a ZWNJ exactly when the lock leaves the rune after the ZWNJ raw (`_without_the_lock_on`).
"""

from __future__ import annotations

import contextlib
import dataclasses
import itertools
import json
import os
import random
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, cast

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import make_sweep_mini, make_sweep_runs
from engine.pipeline import (
    compile_exec,
    conform,
    fixtures,
    kern,
    minting,
    table_build_exec,
)
from engine.pipeline.labels import BOUNDARY_GLYPH_NAMES
from engine.pipeline.model import (
    SS10_COPY_SUFFIX,
    Bitmap,
    CosmeticRecord,
    FeatureInfo,
    KernBlock,
    KernFollower,
    KernRecord,
)
from engine.tools import gsub_rules

# The settlement configurations the mini font's units sweep.
CONFIGS = ("default", "ss03")
STAMP = "sweep-boundary"
KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}
ZWNJ = "\u200c"


def glyph_order(font: Path) -> list[str]:
    """The font's glyph order, as fontTools reads it."""
    with TTFont(font, lazy=True) as tt:
        return tt.getGlyphOrder()


def _doubled_letters(order) -> list[str]:
    return [
        name for name in order if name != ".notdef" and name not in BOUNDARY_GLYPH_NAMES and name != "uni200C"
    ]


def _doubling_code(order) -> list[Any]:
    """Substitutions appended after every lookup the font has: each letter glyph before a space becomes itself, and two of itself once `build_mini` has rewritten the lookup (`gsub_rules.write_sequences`), since the feature compiler takes no rule that makes one glyph several. Shaped whole, a text holds one glyph more than its settled stream; shaped split at the space, its first segment does not, so the two shapings differ in count too."""
    letters = _doubled_letters(order)
    return [
        {"class": "@SWEEP_LETTERS", "glyphs": letters},
        {"lookup": "sweep_double", "statements": [{"sub": [name], "by": name} for name in letters]},
        {
            "feature": "calt",
            "statements": [
                {"chain": "sub", "before": [], "at": [["@SWEEP_LETTERS", "sweep_double"]], "after": ["space"]}
            ],
        },
    ]


def _swapping_code(order) -> list[Any]:
    """Substitutions appended after every lookup the font has: the first ss10 copy in glyph order becomes the second before a space. Under the overlay a text that holds the first copy's letter before a space then shapes a glyph its overlay label does not name, and shaped split at the space, its first segment keeps the first copy."""
    first, second = [name for name in order if name.endswith(SS10_COPY_SUFFIX)][:2]
    return [
        {"lookup": "sweep_swap", "statements": [{"sub": [first], "by": second}]},
        {
            "feature": "calt",
            "statements": [{"chain": "sub", "before": [], "at": [[first, "sweep_swap"]], "after": ["space"]}],
        },
    ]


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


def _settled_under(glyph: str) -> str:
    """The configuration whose texts reach a settlement row of the one table with input `glyph`: `default` for a raw letter, and the sets of a marker copy (`qsTea.ss03`, `qsTea.ss03_ss05`) joined by `+`."""
    copy = re.search(r"\.(ss\d\d(?:_ss\d\d)*)(?:\.|$)", glyph)
    return "default" if copy is None else copy.group(1).replace("_", "+")


def _misordered(spec, emission) -> SimpleNamespace:
    """`emission`'s substitution statements with one join row copied ahead of its boundary row, the ordering fault only a ZWNJ skip can expose. The join row is the first settlement row of a raw input whose configuration (`_settled_under`) is one of `CONFIGS`, whose last lookahead class names a ligature rune without an entry and whose outcome is not that of its boundary row, the row with the same backtrack and earlier slots and the boundary class in that last slot. Its copy, with that ligature alone in the last class, goes just before the boundary row. Read literally the copy changes nothing: its last class and the boundary row's share no glyph, and the row it copies still follows. HarfBuzz skips a ZWNJ the copy's last class does not name, so the copy answers its window with a ZWNJ before the ligature wherever the ligature follows that ZWNJ raw.

    Returns those statements, the configuration, the glyph the input settles to before the ZWNJ (`settled`) and the glyph the copy gives it (`leaked`), the ligature's letters, and texts that end in the row's input, its earlier lookahead letters, a ZWNJ and the ligature, after each rune the backtrack class names and each symbol before that.
    """
    boundary_class = frozenset(BOUNDARY_GLYPH_NAMES - {"periodcentered.lowered"})
    entryless = {name for name in _entryless(spec) if spec.runes[name].sequence}
    rules = emission.settle_rules()
    found = None
    for at, rule in enumerate(rules):
        configs = [config for config in (_settled_under(rule.input_glyph),) if config in CONFIGS]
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
    code = json.loads(emission.texts["substitution"])
    settle = _settle_lookup(code)
    statements = settle["statements"]
    rows = [index for index, statement in enumerate(statements) if statement != "subtable"]
    assert len(rows) == len(rules)
    row = statements[rows[at]]
    assert row["chain"] == "sub" and row["after"] and "by" not in row
    statements.insert(rows[boundary], {**row, "after": [*row["after"][:-1], ligature]})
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
        code=code,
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


def _settle_lookup(code: list[Any]) -> dict[str, Any]:
    """The settlement lookup among `code`'s statements, which holds one."""
    (settle,) = [
        statement
        for statement in code
        if isinstance(statement, dict) and statement.get("lookup") == "qs_settle"
    ]
    return settle


def _without_the_lock_on(code: list[Any], runes: list[str]) -> list[Any]:
    """`code` with the ZWNJ lock leaving `runes` raw after a ZWNJ: their names out of the input slot of its one rule, the substitution in the lookup `qs_zwnj`, and their locked copies out of its output. Such a rune settles to its ordinary cells either way, so the font shapes alike wherever no rule matches across the ZWNJ."""
    classes = {
        statement["class"]: statement["glyphs"]
        for statement in code
        if isinstance(statement, dict) and "class" in statement
    }

    def members(slot: Any) -> list[str]:
        if isinstance(slot, list):
            return slot
        return classes[slot] if slot.startswith("@") else [slot]

    def unlocked(lookup: dict[str, Any]) -> dict[str, Any]:
        (rule,) = lookup["statements"]
        ((slot,),) = rule["at"]
        pairs = list(zip(members(slot), members(rule["by"]), strict=True))
        kept = [(name, copy) for name, copy in pairs if name.split(".")[0] not in runes]
        assert kept != pairs
        return {
            **lookup,
            "statements": [{**rule, "at": [[[name for name, _ in kept]]], "by": [copy for _, copy in kept]}],
        }

    stripped = [
        (
            unlocked(statement)
            if isinstance(statement, dict) and statement.get("lookup") == "qs_zwnj"
            else statement
        )
        for statement in code
    ]
    assert stripped != code
    return stripped


def _kept_whole(code: list[Any]) -> list[Any]:
    """`code` with a rule of two input slots that names no lookup at the end of the settlement lookup, over `periodcentered.lowered` twice, which no text reaches there, since only the namer-dot stage after settlement makes the lowered dot. The compile dispatches only a lookup whose every rule has one input slot (`qualifies` in engine/build-blood/pack_gsub.blood), so it keeps this one whole, each rule where the statements put it."""
    ignored = {
        "chain": "sub",
        "before": [],
        "at": [["periodcentered.lowered"], ["periodcentered.lowered"]],
        "after": [],
    }
    return [
        (
            {**statement, "statements": [*statement["statements"], ignored]}
            if isinstance(statement, dict) and statement.get("lookup") == "qs_settle"
            else statement
        )
        for statement in code
    ]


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
    """·May with its x-height exit `unjoined: safe`, so its isolated cell has no live side, as no letter's has in the shipped spec: the kern stage gives a letter's ss10 copy its isolated cell's sides only then (`Collection.add_under` in `engine/kernel-blood/kern_breaks.blood`), so with it every pair of ss10 copies kerns, as in the shipped font."""
    loop = rune.stances["loop"]
    exits = {"x-height": dataclasses.replace(loop.surface.exits["x-height"], unjoined="safe")}
    stance = dataclasses.replace(loop, surface=dataclasses.replace(loop.surface, exits=exits))
    return dataclasses.replace(rune, stances={**rune.stances, "loop": stance})


def build_mini(directory: Path) -> SimpleNamespace:
    """The mini fixture with two kern records, ·May isolated without a live exit (`_isolated_without_a_live_exit`), and ss06 registered as a cosmetic set that redraws one stance (`_redrawn`), its table built by the kernel, compiled into `directory` with the kern lookup, the ss10 copies and the cosmetic copies as run_build compiles the shipped font, and compiled again with `_doubling_code` appended, again with `_swapping_code`, and again without the cosmetic lookup, its copies' glyphs kept (`uncosmetic`). Returns the spec, the four fonts, the table (`table_build_exec.build_tables`' pair), the kern assignment a build writes beside the font (`kern_classes`), and the glyph inventory."""
    base = build_mini_spec()
    runes = {
        name: (
            dataclasses.replace(rune, kern=KernBlock(records=KERN_RECORDS[name], inherits=rune.kern.inherits))
            if name in KERN_RECORDS
            else rune
        )
        for name, rune in base.runes.items()
    }
    spec = dataclasses.replace(base, runes=runes)
    built = directory / "tables"
    tables, _digest = table_build_exec.build_tables(spec, built, inputs=STAMP)
    cell_glyphs = minting.mint_cell_glyphs(spec, tables[0])
    plain = fixtures.emission(spec, built, inputs=STAMP)
    spec = _redrawn(spec, cell_glyphs)
    emission = fixtures.emission(spec, built, inputs=STAMP)
    assert emission.chain.glyphs["cosmetic"] and set(emission.chain.cosmetic_substitutions) == {"ss06"}
    glyphs, code = emission.glyphs, emission.code()
    font = compile_exec.build_font(glyphs, code, directory / "SeniorSweep.otf")
    order = glyph_order(font)
    doubled = compile_exec.build_font(glyphs, code + _doubling_code(order), directory / "SeniorDoubled.otf")
    gsub_rules.write_sequences(doubled, {name: [name, name] for name in _doubled_letters(order)})
    swapped = compile_exec.build_font(glyphs, code + _swapping_code(order), directory / "SeniorSwapped.otf")
    # The glyphs of the font with ss06, the cosmetic copies among them, and the substitutions of the spec without it.
    uncosmetic = compile_exec.build_font(
        glyphs,
        [
            *json.loads(plain.texts["substitution"]),
            *json.loads(emission.texts["cursive"]),
            *json.loads(emission.texts["kern"]),
        ],
        directory / "SeniorUncosmetic.otf",
    )
    resolution = kern.resolve(spec, tables, cell_glyphs, emission.chain.ss10_copies)
    classes = directory / kern.KERN_CLASSES_JSON
    classes.write_text(json.dumps(kern.classes_document(resolution, cell_glyphs), indent=1) + "\n")
    return SimpleNamespace(
        spec=spec,
        font=font,
        doubled=doubled,
        swapped=swapped,
        uncosmetic=uncosmetic,
        tables=tables,
        kern_classes=classes,
        glyphs=cell_glyphs,
    )


def leaky_spec():
    """The mini fixture with the ·May that has no entry drawn as its grounded loop first (`policy.order`), so its isolated cell has no live side and the glyph chain takes it, and ·May before the ligature without an entry still draws its unjoined exit otherwise than before a boundary."""
    base = fixtures.mini_spec()
    may = base.runes["qsMay"]
    may = dataclasses.replace(may, policy=dataclasses.replace(may.policy, order=("grounded-loop", "loop")))
    return dataclasses.replace(base, runes={**base.runes, "qsMay": may})


def build_leaky(directory: Path) -> SimpleNamespace:
    """`leaky_spec`, with its table built by the kernel and no kern lookup, compiled into `directory` four ways: as built (`font`), with one join row copied ahead of its boundary row (`misordered`, `_misordered`), with the ZWNJ lock leaving the ligature without an entry raw (`unlocked`, `_without_the_lock_on`), and with both (`misordered_unlocked`). `misordered_unlocked_whole` is that last font with its settlement lookup kept whole, holding its own rules in their order, which is how a lookup that holds its own rules reads a ZWNJ after the input (`_kept_whole`)."""
    spec = leaky_spec()
    built = directory / "tables"
    tables, _digest = table_build_exec.build_tables(spec, built, inputs=STAMP)
    emission = fixtures.emission(spec, built, inputs=STAMP)
    assert not json.loads(emission.texts["kern"])
    code, gpos_code = json.loads(emission.texts["substitution"]), json.loads(emission.texts["cursive"])
    leak = _misordered(spec, emission)
    entryless = _entryless(spec)
    variants = {
        "font": code,
        "misordered": leak.code,
        "unlocked": _without_the_lock_on(code, entryless),
        "misordered_unlocked": _without_the_lock_on(leak.code, entryless),
    }
    fonts = {
        name: compile_exec.build_font(
            emission.glyphs, statements + gpos_code, directory / f"SeniorLeak-{name}.otf"
        )
        for name, statements in variants.items()
    }
    fonts["misordered_unlocked_whole"] = compile_exec.build_font(
        emission.glyphs,
        _kept_whole(variants["misordered_unlocked"]) + gpos_code,
        directory / "SeniorLeak-misordered_unlocked_whole.otf",
    )
    return SimpleNamespace(
        spec=spec, tables=tables, glyphs=emission.chain.glyphs["cells"], leak=leak, **fonts
    )


def listed_texts(spec) -> list[str]:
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


@pytest.fixture(scope="module")
def mini(tmp_path_factory) -> SimpleNamespace:
    """`build_mini` into a directory of its own."""
    return build_mini(tmp_path_factory.mktemp("sweep-mini"))


@pytest.fixture(scope="module")
def leaky(tmp_path_factory) -> SimpleNamespace:
    """`build_leaky` into a directory of its own."""
    return build_leaky(tmp_path_factory.mktemp("sweep-leaky"))


@pytest.fixture(autouse=True)
def the_acceptance_configurations_alone(monkeypatch) -> None:
    """Keep the combinations of stylistic sets out of this module's requests and counts (`conform.swept_configs`, `conform.combined_configs`, `conform.combined_triggers`), since the driver's goldens and the configurations its command-line tests hand it are the acceptance configurations'. The combinations' sweeps are engine/test_combined_sweep.py's."""
    monkeypatch.setattr(conform, "swept_configs", lambda spec: conform.ACCEPTANCE_CONFIGS)
    monkeypatch.setattr(conform, "combined_configs", lambda spec: ())
    monkeypatch.setattr(conform, "combined_triggers", lambda spec: {})


REPO_ROOT = Path(__file__).resolve().parent.parent
# Where the programs spell what the Python spells too, and what the facts' writer and their reader both spell: the source under engine/ and the constant's name there.
SPELLED = {
    "behavior classes": ("build-blood/emit_gsub.blood", "BEHAVIOR_CLASSES_FORMAT"),
    "kern assignment": ("build-blood/kern_stage.blood", "CLASSES_FORMAT"),
    "kern assignment read": ("build-blood/sweep_facts.blood", "FACTS_KERN_FORMAT"),
    "facts written": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_FORMAT"),
    "facts read": ("sweep-blood/sweep_facts.blood", "FACTS_FORMAT"),
    "facts request": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_REQUEST_FORMAT"),
    "facts answer": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_ANSWER_FORMAT"),
    "cosmetic configurations": ("build-blood/sweep_facts.blood", "FACTS_COSMETIC_CONFIGS"),
    "boundary glyphs": ("build-blood/sweep_facts.blood", "FACTS_BOUNDARY_GLYPHS"),
    "staging suffix": ("build-blood/sweep_facts.blood", "FACTS_STAGING_SUFFIX"),
    "run request": ("sweep-blood/sweep_request.blood", "RUN_REQUEST_FORMAT"),
    "run answer": ("sweep-blood/sweep_merge.blood", "RUN_ANSWER_FORMAT"),
    "run plan": ("sweep-blood/sweep_request.blood", "RUN_PLAN_FORMAT"),
}
# The longest a test that runs the binaries may take, and the most its processes may hold resident between them, before every process it started is killed.
BOUND_SECONDS = 120.0
BOUND_BYTES = 1_000_000_000


def _descendants() -> dict[int, int]:
    """Every process descended from this one, by pid, with its resident bytes, less the `ps` that lists them."""
    with subprocess.Popen(["ps", "-A", "-o", "pid=,ppid=,rss="], stdout=subprocess.PIPE, text=True) as lister:
        listing, _ = lister.communicate()
    children: dict[int, list[tuple[int, int]]] = {}
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 3 and all(field.isdigit() for field in fields) and int(fields[0]) != lister.pid:
            pid, parent, kib = (int(field) for field in fields)
            children.setdefault(parent, []).append((pid, kib * 1024))
    found: dict[int, int] = {}
    queue = [os.getpid()]
    while queue:
        for pid, held in children.get(queue.pop(), []):
            if pid not in found:
                found[pid] = held
                queue.append(pid)
    return found


def _kill(pids) -> None:
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


@contextlib.contextmanager
def bounded(seconds: float = BOUND_SECONDS, most_bytes: int = BOUND_BYTES) -> Iterator[None]:
    """Kill every process started during the block once it has run `seconds` or they hold more than `most_bytes` resident between them; on the way out, wait for them to end and fail when any is left, killing it."""
    before = set(_descendants())
    done = threading.Event()

    def watch() -> None:
        started = time.monotonic()
        while not done.wait(0.2):
            started_here = {pid: held for pid, held in _descendants().items() if pid not in before}
            if time.monotonic() - started > seconds or sum(started_here.values()) > most_bytes:
                _kill(started_here)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        done.set()
        watcher.join()
        deadline = time.monotonic() + 10
        while set(_descendants()) - before and time.monotonic() < deadline:
            time.sleep(0.05)
        left = sorted(set(_descendants()) - before)
        _kill(left)
        assert left == [], f"processes left behind: {left}"


@pytest.fixture
def one_driver(tmp_path_factory, request) -> Iterator[None]:
    """Hold a lock under the run's shared temporary directory, which every xdist worker sees, so one test of this module runs the binaries at a time across the whole run, and the bound (`bounded`) for the test's length. The binaries are built before the bound starts, so a compile is not counted against it."""
    from engine.pipeline import build_exec
    from engine.review import store_lock
    from engine.tools import sweep_binary

    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "sweep-boundary-one.lock"):
        build_exec.ensure_built()
        sweep_binary.ensure_built()
        with bounded():
            yield


def _strings(path: str, name: str) -> list[str]:
    """The strings of the constant `name` in the source at `path` under engine/, which holds one string or an array of them."""
    text = (REPO_ROOT / "engine" / path).read_text()
    found = re.findall(rf"^(?:pub |priv )?const {name}: [^=]+= (.+?)\n(?! )", text, re.DOTALL | re.MULTILINE)
    assert len(found) == 1, (path, name)
    return re.findall(r'"([^"]*)"', found[0])


def test_the_constants_the_programs_and_the_python_both_spell_are_equal():
    """The behavior classes' format, which the emission writes and the sweeps' keys read; the facts' format, which the facts binary writes and the unit reads; the requests' and answers' formats, which the exec modules write and read; the configurations and glyph names the facts restate from `conform`, `labels` and `model`; the kern assignment's format the facts read from the kern stage's file; and the staging suffix the facts write through, as `output_sink` names it. The Blood programs write the ss10 suffix into the strings that hold a copy's name."""
    from engine.pipeline import model, output_sink
    from engine.pipeline.labels import BOUNDARY_GLYPH_NAMES as LABELS
    from engine.tools import sweep_facts_exec, sweep_run_exec
    from engine.tools.artifact_cycle import BEHAVIOR_CLASSES_FORMAT

    spelled = {what: _strings(path, name) for what, (path, name) in SPELLED.items()}
    assert spelled.pop("facts written") == spelled.pop("facts read") != []
    expected = {
        "behavior classes": [BEHAVIOR_CLASSES_FORMAT],
        "kern assignment": [kern.KERN_CLASSES_FORMAT],
        "facts request": [sweep_facts_exec.REQUEST_FORMAT],
        "facts answer": [sweep_facts_exec.ANSWER_FORMAT],
        "cosmetic configurations": list(conform.COSMETIC_CONFIGS),
        "boundary glyphs": sorted(LABELS),
        "ss10 suffix": [model.SS10_COPY_SUFFIX],
        "staging suffix": [output_sink.STAGING_SUFFIX],
        "run request": [sweep_run_exec.REQUEST_FORMAT],
        "run answer": [sweep_run_exec.ANSWER_FORMAT],
        "run plan": [sweep_run_exec.PLAN_FORMAT],
    }
    expected["kern assignment read"] = expected["kern assignment"]
    for source in ("mint", "sweep_facts"):
        text = (REPO_ROOT / "engine" / "build-blood" / f"{source}.blood").read_text()
        assert re.findall(r'}(\.\w+)"', text) == expected["ss10 suffix"], source
    del expected["ss10 suffix"]
    assert spelled == expected


def _driver_configs() -> list[dict[str, Any]]:
    """The configurations the package's tests hand the driver (`configs_text` in engine/sweep-blood/sweep_request_tests.blood), each the texts a row gives `config_text`, which sets the flags by the roster."""
    text = (REPO_ROOT / "engine" / "sweep-blood" / "sweep_request_tests.blood").read_text()
    found = re.search(r"^pub fn configs_text\(.*?^}$", text, re.DOTALL | re.MULTILINE)
    assert found is not None
    rows = [json.loads(f"[{row}]") for row in re.findall(r"^ +config_text\((.*)\),$", found[0], re.MULTILINE)]
    assert len(rows) == found[0].count("config_text(")
    return [
        {
            "name": name,
            "roster": roster,
            "features": json.loads(f"[{features}]"),
            "settle_features": json.loads(f"[{settled}]"),
            "cosmetic": roster == "cosmetic",
            "overlay": roster == "overlay",
        }
        for name, roster, features, settled in rows
    ]


def test_the_request_lists_the_configurations_as_the_drivers_tests_read_them():
    """The configurations the request lists for the mini spec, their rosters, features, settlement features and kinds, are the ones the driver's tests hand it, so those tests run the driver over what the gate and the deep sweep send."""
    from engine.tools import sweep_run_exec

    assert sweep_run_exec.config_entries(build_mini_spec()) == _driver_configs()


def build_mini_spec():
    """`build_mini`'s spec without its kern records, tables or fonts: the mini fixture with ·May isolated without a live exit (`_isolated_without_a_live_exit`) and ss06 registered as a cosmetic set, which is all the request's configurations read."""
    base = fixtures.mini_spec()
    runes = {**base.runes, "qsMay": _isolated_without_a_live_exit(base.runes["qsMay"])}
    registry = dataclasses.replace(
        base.registry,
        features={**base.registry.features, "ss06": FeatureInfo(kind="taste", overlay="cosmetic")},
    )
    return dataclasses.replace(base, runes=runes, registry=registry)


@pytest.mark.usefixtures("one_driver")
def test_the_mini_store_is_what_its_writer_writes(mini, leaky):
    """`engine/fixtures/sweep-mini/` holds what `make_sweep_mini.py` writes over the mini builds as they stand, every entry but the fonts, over the checked-in fonts."""
    assert make_sweep_mini.check(mini, leaky) == []


@pytest.mark.usefixtures("one_driver")
@pytest.mark.parametrize("mode", make_sweep_runs.MODES)
def test_the_sweep_runs_are_what_their_writer_writes(mode):
    """Each file of `engine/fixtures/sweep-runs/` is what the driver answers to its run, real units over the mini build's store, as built and perturbed, and the folder holds one file for each run of every mode and nothing else."""
    assert sorted(path.name for path in make_sweep_runs.OUT.iterdir()) == sorted(
        f"{each}-{perturbation}.json"
        for each, perturbations in make_sweep_runs.MODES.items()
        for perturbation in perturbations
    )
    for perturbation in make_sweep_runs.MODES[mode]:
        path = make_sweep_runs.OUT / f"{mode}-{perturbation}.json"
        assert make_sweep_runs.answer(mode, perturbation) == path.read_text(), path.name


@pytest.mark.usefixtures("one_driver")
def test_the_facts_requests_fields_are_the_glyph_chains(mini, tmp_path):
    """The facts' request names the table and the cosmetic records as the glyph chain's request does, and with no table directory names no table."""
    from engine.pipeline import glyph_chain_exec
    from engine.tools import sweep_facts_exec

    font, output = tmp_path / "Senior.otf", tmp_path / "facts.json"
    ours = sweep_facts_exec.request_document(mini.spec, tmp_path, STAMP, font, None, output)
    chain = glyph_chain_exec.request_document(
        mini.spec, tmp_path, STAMP, namer_dots=glyph_chain_exec.namer_dot_glyphs(), allow=()
    )
    assert {key: ours[key] for key in ("inputs", "table", "cosmetic")} == {
        key: chain[key] for key in ("inputs", "table", "cosmetic")
    }
    assert ours["cosmetic"]
    assert (ours["font"], ours["kern_classes"], ours["output"]) == (str(font), None, str(output))
    assert list(ours) == ["format", "inputs", "table", "cosmetic", "font", "kern_classes", "output"]
    assert sweep_facts_exec.request_document(mini.spec, None, STAMP, font, None, output)["table"] is None


@pytest.mark.usefixtures("one_driver")
def test_each_facts_refusal_reaches_the_caller_in_its_words(mini, tmp_path):
    """A kern assignment of another format is refused in the words the facts give it, naming the file; a font that does not read is refused naming the font; one that lacks a minted cell's glyph is refused saying the font and the tables are not one build's; a request out of shape names what is wrong. Each reaches the caller as `SweepFactsRunError` with the binary's one line, and none writes the facts."""
    from engine.test_kern_inventory import write_tables
    from engine.tools import sweep_facts_exec

    build = tmp_path / "build"
    write_tables(build, mini.tables, STAMP)
    output = tmp_path / "facts.json"

    def facts(font: Path, kern_classes: Path | None) -> Path:
        return sweep_facts_exec.sweep_facts(output, font, mini.spec, build, STAMP, kern_classes)

    other = tmp_path / "kern-classes.json"
    other.write_text(
        json.dumps({"format": "ams-kern-classes/1", "leading": {}, "following": {}, "values": []})
    )
    with pytest.raises(sweep_facts_exec.SweepFactsRunError) as refused:
        facts(mini.font, other)
    assert str(refused.value) == f"{other}: not a ams-kern-classes/2 document"
    broken = tmp_path / "Broken.otf"
    broken.write_bytes(b"not a font")
    with pytest.raises(sweep_facts_exec.SweepFactsRunError) as refused:
        facts(broken, None)
    assert str(refused.value).startswith(f"{broken}: it is not an OpenType font: ")
    stranger = REPO_ROOT / "engine" / "fixtures" / "review-corpus" / "new" / "Senior-Regular.otf"
    with pytest.raises(sweep_facts_exec.SweepFactsRunError) as refused:
        facts(stranger, None)
    assert str(refused.value) == (
        f"{stranger}: it has no glyph qsDay.full, the glyph a settled cell of this table is minted as: the font and this table are not one build's"
    )
    request = sweep_facts_exec.request_document(mini.spec, build, STAMP, mini.font, None, output)
    del request["output"]
    with pytest.raises(sweep_facts_exec.SweepFactsRunError, match="where it holds exactly"):
        sweep_facts_exec.run(mini.spec, request)
    assert not output.exists()
    assert facts(mini.font, mini.kern_classes) == output and output.is_file()


@pytest.mark.usefixtures("one_driver")
def test_a_rune_edit_before_the_deep_sweep_loads_the_spec_stops_the_sweep(mini, tmp_path, monkeypatch):
    """`make conform-deep` reads the rune digests before its checks of the table's stamp and loads the spec only after them, in `deep_sweep.sweep_inputs`, which has the facts written over the tables under the stamp of the sources on disk at that moment. A rune edit in that gap moves the stamp (`run_build.tables_inputs`), so the facts are refused and the sweep stops before it plans, and its refresh of the deep replay's record never names digests the swept spec was not loaded from."""
    from engine.pipeline import run_build, spec_load
    from engine.test_kern_inventory import write_tables
    from engine.tools import deep_sweep, sweep_run_exec

    build = tmp_path / "build"
    write_tables(build, mini.tables, STAMP)
    (build / sweep_run_exec.FONT_NAME).write_bytes(mini.font.read_bytes())
    monkeypatch.setattr(run_build, "OUT_DIR", build)
    monkeypatch.setattr(spec_load, "load_default_spec", lambda: mini.spec)
    monkeypatch.setattr(deep_sweep, "build_kern_classes", lambda: mini.kern_classes)
    monkeypatch.setattr(run_build, "tables_inputs", lambda: STAMP)
    with deep_sweep.sweep_inputs("ams-deep-sweep-") as inputs:
        assert inputs.facts.is_file() and inputs.spec is mini.spec
    monkeypatch.setattr(run_build, "tables_inputs", lambda: f"{STAMP}-edited")
    with pytest.raises(SystemExit, match="the sweep's facts were refused") as refused:
        with deep_sweep.sweep_inputs("ams-deep-sweep-"):
            pytest.fail("the facts were written over tables stamped for other sources")
    assert f'the head is stamped "{STAMP}" where the build is stamped "{STAMP}-edited"' in str(refused.value)


@pytest.mark.parametrize(
    "stdout",
    [
        b"",
        b"[]\n",
        b'{"format":"ams-sweep-facts-answer/1","glyphs":1}\n',
        b'{"format":"ams-sweep-facts-answer/1","glyphs":true,"cells":0}\n',
        b'{"format":"ams-sweep-facts-answer/1","glyphs":1,"cells":0}',
        b'{"format":"other","glyphs":1,"cells":0}\n',
    ],
)
def test_a_facts_answer_outside_the_specification_is_refused(stdout):
    from engine.tools import sweep_facts_exec

    with pytest.raises(sweep_facts_exec.SweepFactsRunError):
        sweep_facts_exec.decode(stdout)
    assert sweep_facts_exec.decode(b'{"format":"ams-sweep-facts-answer/1","glyphs":3,"cells":2}\n') == (
        sweep_facts_exec.Answer(3, 2)
    )


def driver_answer(texts, units: int, targeted=None, divergences=None) -> dict:
    """A whole answer of the driver's to a run over `texts`, each configuration's count, in `units` units one at a time: with no divergences, or in each configuration `divergences` names that many of one kind, the first kept as its exemplar. `targeted` is the targeted mode's counts, None for the exhaustive mode."""
    results = []
    lines = []
    for config, count in texts.items():
        found = (divergences or {}).get(config, 0)
        exemplar = {
            "text": "\ue650\ue652",
            "position": 1,
            "expected": "gap 0",
            "got": "gap 50",
            "kind": "gap",
            "length": 2,
            "rank": 7,
        }
        results.append(
            {
                "config": config,
                "sequences": count,
                "shaping_runs": 2 * count,
                "divergences_by_kind": {"gap": found} if found else {},
                "first_seen": {"gap": [2, 7, 0]} if found else {},
                "exemplars": [exemplar] if found else [],
                "notes": [],
                "modes": [],
            }
        )
        if found:
            lines.append(f"{config} E650:E652 position 1 [gap] expected gap 0 got gap 50")
    counts = list(texts.values())
    total = sum((divergences or {}).values())
    return {
        "format": "ams-sweep-run/1",
        "summary": {
            "sequences": sum(counts[:1] if targeted is None else counts),
            "shaping_runs": 2 * sum(counts),
            "divergences": total,
            "pass": total == 0,
            "notes": [],
            **({"divergence_exemplars": lines} if lines else {}),
        },
        "sequences_by_config": dict(texts),
        "results": results,
        "peaks": {config: 5 for config in texts},
        "driver_peak": {"footprint": 1, "resident": 2},
        "units": units,
        "width": 1,
        "targeted": targeted,
    }


ANSWER = driver_answer({"default": 3, "ss03": 1}, 2)
PLAN = {
    "format": "ams-sweep-run-plan/3",
    "width": 1,
    "units": [{}],
    "config_texts": {"default": 3},
    "targeted": None,
}


def _less(document: dict, key: str) -> dict:
    return {held: value for held, value in document.items() if held != key}


@pytest.mark.parametrize(
    "stdout",
    [
        b"",
        json.dumps(ANSWER).encode(),
        (json.dumps(ANSWER) + "\n" + json.dumps(ANSWER) + "\n").encode(),
        b"not json\n",
        b"[]\n",
        (json.dumps({**ANSWER, "format": "other"}) + "\n").encode(),
    ],
)
def test_a_driver_answer_that_is_not_one_line_in_its_format_is_refused(stdout):
    """An answer is one JSON line in the answer's format."""
    from engine.tools import sweep_binary, sweep_run_exec

    with pytest.raises(sweep_binary.SweepRunError):
        sweep_run_exec._answer(stdout, sweep_run_exec.ANSWER_FORMAT, plan=False)
    line = (json.dumps(ANSWER) + "\n").encode()
    assert sweep_run_exec._answer(line, sweep_run_exec.ANSWER_FORMAT, plan=False) == ANSWER


def test_a_plan_out_of_shape_is_refused():
    """A plan holds exactly the fields the head of `engine/sweep-blood/sweep_request.blood` specifies, each in shape, in either mode and with no unit to run."""
    from engine.tools import sweep_binary, sweep_run_exec

    def planned(plan: dict) -> dict:
        return sweep_run_exec._answer(
            (json.dumps(plan) + "\n").encode(), sweep_run_exec.PLAN_FORMAT, plan=True
        )

    counts = {"default": {"rules": 1, "texts": 3}}
    for plan in (PLAN, {**PLAN, "units": [], "config_texts": {}}, {**PLAN, "targeted": counts}):
        assert planned(plan) == plan
    for plan in (
        _less(PLAN, "config_texts"),
        {**PLAN, "units": 1},
        {**PLAN, "config_texts": {"default": "3"}},
        {**PLAN, "targeted": {"default": {"rules": 1}}},
    ):
        with pytest.raises(sweep_binary.SweepRunError, match="planned other than its specification says"):
            planned(plan)


def _with_result(answer: dict, **changed) -> dict:
    """`answer` with the fields in `changed` replaced in its first result."""
    first, *rest = answer["results"]
    return {**answer, "results": [{**first, **changed}, *rest]}


def _with_summary(answer: dict, **changed) -> dict:
    return {**answer, "summary": {**answer["summary"], **changed}}


RED = driver_answer({"default": 3, "ss03": 1}, 2, divergences={"default": 4})
TARGETED_COUNTS = {
    "default": {"rules": 1, "texts": 3},
    "ss03": {"rules": 1, "texts": 1},
}
TARGETED = driver_answer({"default": 3, "ss03": 1}, 2, TARGETED_COUNTS)

REFUSED_ANSWERS = {
    "each-result-just-its-configuration": (
        {**ANSWER, "results": [{"config": "default"}, {"config": "ss03"}], "summary": {"pass": True}},
        "its summary holds",
    ),
    "a-result-just-its-configuration": (
        {**ANSWER, "results": [{"config": "default"}, ANSWER["results"][1]]},
        "a result holds",
    ),
    "a-field-missing": (_less(ANSWER, "peaks"), "it holds the fields"),
    "a-field-more": ({**ANSWER, "more": 1}, "it holds the fields"),
    "pass-not-a-boolean": (_with_summary(ANSWER, **{"pass": 1}), "summary's pass is out of shape"),
    "no-pass": ({**ANSWER, "summary": _less(ANSWER["summary"], "pass")}, "its summary holds"),
    "no-sequences": ({**ANSWER, "summary": _less(ANSWER["summary"], "sequences")}, "its summary holds"),
    "a-negative-count": (_with_summary(ANSWER, divergences=-1), "summary's divergences is out of shape"),
    "a-boolean-count": (_with_result(ANSWER, sequences=True), "sequences is out of shape"),
    "a-count-in-text": (
        _with_result(ANSWER, divergences_by_kind={"gap": "4"}),
        "divergences_by_kind is out of shape",
    ),
    "a-short-exemplar": (
        _with_result(RED, exemplars=[{"text": "a", "kind": "gap"}]),
        "exemplars is out of shape",
    ),
    "a-result-that-diverged-under-a-pass": (
        {**RED, "summary": ANSWER["summary"]},
        "the summary's divergences are 0 where its results give 4",
    ),
    "a-pass-beside-its-own-divergences": (
        _with_summary(RED, **{"pass": True}),
        "the summary's pass are True where its results give False",
    ),
    "a-kind-first-seen-and-not-counted": (
        _with_result(ANSWER, first_seen={"gap": [2, 7, 0]}),
        "first saw ['gap']",
    ),
    "an-exemplar-of-no-divergence": (
        _with_result(ANSWER, exemplars=RED["results"][0]["exemplars"]),
        "1 exemplars of 0 divergences",
    ),
    "no-exemplar-lines": (
        {**RED, "summary": _less(RED["summary"], "divergence_exemplars")},
        "the summary's divergence_exemplars",
    ),
    "texts-not-shaped": (_with_result(ANSWER, shaping_runs=2), "2 shaping runs over 3 texts"),
    "texts-counted-otherwise": (
        {**ANSWER, "sequences_by_config": {"default": 3, "ss03": 2}},
        "the texts by configuration",
    ),
    "a-summary-over-other-texts": (_with_summary(ANSWER, sequences=4), "the summary's sequences are 4"),
    "a-summary-over-other-runs": (_with_summary(ANSWER, shaping_runs=9), "the summary's shaping_runs are 9"),
    "a-note-from-nowhere": (_with_summary(ANSWER, notes=["mode"]), "the summary's notes"),
    "no-units": ({**ANSWER, "units": 0}, "0 units shaped texts for"),
    "no-width": ({**ANSWER, "width": 0}, "at a width of 0"),
    "a-width-past-its-units": ({**ANSWER, "width": 3}, "at a width of 3"),
    "a-configuration-twice": (
        {**ANSWER, "results": [ANSWER["results"][0]] * 2},
        "it answers a configuration twice",
    ),
    "targeted-texts-counted-otherwise": (
        {**TARGETED, "targeted": {**TARGETED_COUNTS, "ss03": {"rules": 1, "texts": 2}}},
        "the targeted texts",
    ),
    "targeted-counts-short-a-field": (
        {**TARGETED, "targeted": {**TARGETED_COUNTS, "ss03": {"rules": 1}}},
        "targeted is out of shape",
    ),
}


@pytest.mark.parametrize("name", REFUSED_ANSWERS)
def test_a_driver_answer_short_of_the_specification_or_against_itself_is_refused(name):
    """An answer holds exactly the fields the head of `engine/sweep-blood/sweep_merge.blood` specifies, each of its kind, and its summary and counts are what its own results add up to, so a summary that says `pass` beside results without their counts, or beside a divergence, is refused (`sweep_binary.SweepRunError`), never read as a green or left to a `KeyError`."""
    from engine.tools import sweep_binary, sweep_run_exec

    answer, named = REFUSED_ANSWERS[name]
    with pytest.raises(
        sweep_binary.SweepRunError, match="sweep-run answered other than its specification says"
    ) as refused:
        sweep_run_exec.Answer.of(answer)
    assert named in str(refused.value)


def test_every_shape_of_run_the_driver_answers_decodes():
    """No run the driver finishes is refused: a clean one and one that diverged, in either mode, a configuration with no text to shape, a targeted run whose tables hold no `settle:bk1-la4` rule, which cuts no unit and answers a width of one, and the merge's notes and modes. Only the summary's `pass` tells the clean one from the diverged, since the driver exits 0 for both."""
    from engine.tools import sweep_run_exec

    clean = sweep_run_exec.Answer.of(ANSWER)
    assert clean.passed and clean.units == 2
    assert list(clean.deep_summary()) == [
        "sequences",
        "sequences_by_config",
        "shaping_runs",
        "divergences",
        "pass",
        "notes",
    ]
    red = sweep_run_exec.Answer.of(RED)
    assert not red.passed and red.summary["divergences"] == 4
    targeted = sweep_run_exec.Answer.of(TARGETED)
    assert targeted.passed and targeted.summary["sequences"] == 4
    textless = driver_answer({"default": 3, "ss03": 0}, 2)
    assert sweep_run_exec.Answer.of(textless).passed
    none = {"rules": 0, "texts": 0}
    ruleless = driver_answer({"default": 3, "ss03": 0}, 1, {"default": {**none, "texts": 3}, "ss03": none})
    assert sweep_run_exec.Answer.of(ruleless).passed
    unitless = driver_answer({"default": 0, "ss03": 0}, 0, {"default": none, "ss03": none})
    assert sweep_run_exec.Answer.of(unitless).passed
    first, second = ANSWER["results"]
    noted = _with_summary(
        {
            **ANSWER,
            "results": [{**first, "notes": ["n"], "modes": ["b"]}, {**second, "modes": ["a", "b"]}],
        },
        notes=["n", "a", "b"],
    )
    assert sweep_run_exec.Answer.of(noted).summary["notes"] == ["n", "a", "b"]


def test_the_golden_answers_decode():
    """Every run `engine/fixtures/sweep-runs/` holds (`make_sweep_runs.py`), real units over the mini build in both modes, as built and perturbed, decodes once the fields a golden leaves out (the format, the peaks, the units and the width) are given back, so the checks refuse nothing the driver's merge writes."""
    from engine.tools import sweep_run_exec

    held = []
    for path in sorted(make_sweep_runs.OUT.glob("*.json")):
        document = json.loads(path.read_text())
        answer = sweep_run_exec.Answer.of(
            {
                **_less(document, "summary_file"),
                "format": sweep_run_exec.ANSWER_FORMAT,
                "peaks": {config: 5 for config in document["sequences_by_config"]},
                "driver_peak": {"footprint": 1, "resident": 2},
                "units": 75,
                "width": 4,
            }
        )
        assert answer.summary == document["summary"] and answer.results == document["results"]
        held.append(path.name.split("-")[0])
    assert set(held) == {"conform", "deep", "targeted"}


@pytest.mark.parametrize("status", [0, 2])
def test_a_driver_answer_beside_an_error_line_is_refused(monkeypatch, tmp_path, status):
    """Beside the answers `_answer` refuses, `run` refuses a well-formed answer the binary writes while it also writes an error line (`ams-sweep: `): even on exit 0 that is no answer, and `sweep_binary.SweepRunError` carries the binary's lines, as it does for an exit the module docstring does not name."""
    from engine.tools import sweep_binary, sweep_run_exec

    program = tmp_path / "binary"
    program.write_text(
        "#!/bin/sh\ncat > /dev/null\n"
        f"printf '%s\\n' '{json.dumps(ANSWER)}'\n"
        "echo '[progress] 1/1 units' >&2\necho 'ams-sweep: the summary was not written' >&2\n"
        f"exit {status}\n"
    )
    program.chmod(0o755)

    def spawn(arguments, *, stdin, stderr=subprocess.PIPE, pass_fds=(), lock_timeout=None):
        return subprocess.Popen(
            [str(program), *arguments],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=stderr,
            pass_fds=tuple(pass_fds),
        )

    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
    monkeypatch.setattr(sweep_binary, "spawn", spawn)
    said: list[str] = []
    with pytest.raises(sweep_binary.SweepRunError, match="the summary was not written") as refused:
        sweep_run_exec.run({"format": sweep_run_exec.REQUEST_FORMAT}, say=said.append)
    assert f"exited {status}" in str(refused.value)
    assert said == ["[progress] 1/1 units"]


def test_gate_conforms_sweep_writes_the_facts_then_asks_the_driver_over_them(monkeypatch, tmp_path):
    """`conform_sweep` writes the facts over the table under the build, stamped as the gate checked them, and the kern assignment it names, then hands the driver a conform request over those facts, the build's font and its summary, every text to the maximum length and no trigger, window ceiling or report, and returns its answer."""
    from engine.tools import sweep_facts_exec, sweep_run_exec

    asked: list[tuple] = []

    def facts(path, font, spec, tables_dir, inputs, kern_classes):
        asked.append((font, tables_dir, inputs, kern_classes))
        path.write_text("{}\n")
        return path

    handed: list[dict] = []
    monkeypatch.setattr(sweep_facts_exec, "sweep_facts", facts)
    answered = _counted(build_mini_spec(), 4)
    monkeypatch.setattr(sweep_run_exec, "run", lambda request, say=None: handed.append(request) or answered)
    answer = sweep_run_exec.conform_sweep(
        build_mini_spec(), tmp_path, 4, 3, "stamp", tmp_path / "kern-classes.json", say=None
    )
    assert answer.summary == answered["summary"]
    assert asked == [
        (
            tmp_path / "Senior-Regular.otf",
            tmp_path,
            "stamp",
            tmp_path / "kern-classes.json",
        )
    ]
    (request,) = handed
    assert (request["driver"], request["jobs"], request["memo_windows"], request["report_seconds"]) == (
        "conform",
        3,
        None,
        None,
    )
    assert request["texts"] == {"kind": "exhaustive", "max_length": 4, "triggers": {}}
    assert (request["font"], request["summary"]) == (
        str(tmp_path / "Senior-Regular.otf"),
        str(tmp_path / "conform_summary.json"),
    )
    assert Path(request["facts"]).name == "facts.json" and not Path(request["facts"]).exists()


def _counted(spec, max_length: int) -> dict:
    """A passing answer to gate:conform's request over `spec` at `max_length`: every acceptance configuration, in order, each having shaped every text of its lengths (`sweep_run_exec.expected_texts`), in the units the driver cuts."""
    from engine.tools import sweep_run_exec

    return driver_answer(sweep_run_exec.expected_texts(spec, max_length), sweep_run_exec.expected_units(spec))


@pytest.mark.parametrize(
    ("another", "named"),
    [
        (
            lambda texts, units: driver_answer(dict(list(texts.items())[:-1]), units),
            "it answered results for",
        ),
        (
            lambda texts, units: driver_answer(dict(reversed(texts.items())), units),
            "it answered results for",
        ),
        (
            lambda texts, units: driver_answer({**texts, "ss10": texts["ss10"] - 1}, units),
            "it counted the texts shaped as",
        ),
        (lambda texts, units: driver_answer(texts, units - 1), "it counted the units as"),
        (
            lambda texts, units: {**driver_answer(texts, units), "peaks": {"ss99": 5}},
            "it answered peaks for ['ss99']",
        ),
        (
            lambda texts, units: driver_answer(
                texts,
                units,
                {config: {"rules": 0, "texts": count} for config, count in texts.items()},
            ),
            "it counted the targeted rules",
        ),
    ],
    ids=[
        "a-configuration-short",
        "out-of-order",
        "a-count-short",
        "a-unit-short",
        "a-stray-peak",
        "targeted",
    ],
)
def test_gate_conforms_sweep_refuses_an_answer_to_another_run(monkeypatch, tmp_path, another, named):
    """gate:conform's answer must be for exactly `conform.ACCEPTANCE_CONFIGS`, in order, each having shaped every text of its lengths as `sweep_run_exec.expected_texts` counts them apart from the driver, in the units `sweep_run_exec.expected_units` counts, with peaks for none other and no targeted counts; a whole answer that is not, even one whose summary passed, raises `sweep_binary.SweepRunError` naming how it differs, which the gate records as a failed red check (`TestTheConformanceSweep` in engine/test_run_build_green.py)."""
    from engine.tools import sweep_binary, sweep_facts_exec, sweep_run_exec

    spec = build_mini_spec()
    texts = sweep_run_exec.expected_texts(spec, 4)
    assert list(texts) == list(conform.ACCEPTANCE_CONFIGS)
    monkeypatch.setattr(sweep_facts_exec, "sweep_facts", lambda path, *rest: path)
    answered = another(texts, sweep_run_exec.expected_units(spec))
    assert answered["summary"]["pass"] is True
    monkeypatch.setattr(sweep_run_exec, "run", lambda request, say=None: answered)
    with pytest.raises(
        sweep_binary.SweepRunError, match="sweep-run answered a run other than the one asked for"
    ) as refused:
        sweep_run_exec.conform_sweep(spec, tmp_path, 4, 1, "stamp", None, say=None)
    assert named in str(refused.value)


def test_the_texts_a_sweep_must_shape_are_counted_apart_from_the_driver():
    """`sweep_run_exec.expected_units` counts the units gate:conform's sweep cuts, 75 over the mini spec, as the driver's tests count them, and `sweep_run_exec.expected_texts` counts, from the spec's alphabet, every text of one symbol up to each configuration's maximum length, the overlay's and the cosmetic configurations' their own, and in a configuration given trigger letters only the texts that hold one, as the driver's goldens over the mini build count them (`conform-built.json` and `deep-built.json` of `engine/fixtures/sweep-runs/`)."""
    from engine.tools import sweep_run_exec

    spec = build_mini_spec()
    size = len(conform.spec_alphabet(spec))
    assert sweep_run_exec.expected_units(spec) == 3 + 6 * size == 75
    built = json.loads((make_sweep_runs.OUT / "conform-built.json").read_text())
    assert sweep_run_exec.expected_texts(spec, 3) == built["sequences_by_config"]
    assert sweep_run_exec.expected_texts(spec, 3)["default"] == size + size**2 + size**3
    deep = json.loads((make_sweep_runs.OUT / "deep-built.json").read_text())
    tea = {"ss03": (frozenset("\ue652"),)}
    assert sweep_run_exec.expected_texts(spec, 3, tea) == deep["sequences_by_config"]
    assert sweep_run_exec.expected_texts(spec, 3, tea)["ss03"] == sum(
        size**n - (size - 1) ** n for n in (1, 2, 3)
    )


def _stand_in(directory: Path, body: str) -> Path:
    program = directory / "unit"
    program.write_text(f"#!/bin/sh\n{body}\n")
    program.chmod(0o755)
    return program


def _request(tmp_path: Path, program: Path, jobs: int) -> dict:
    """A conform request over the stored mini facts, whose units `program` runs in place of `sweep-font`."""
    from engine.tools import sweep_run_exec

    manifest = json.loads(make_sweep_mini.MANIFEST.read_text())
    facts = tmp_path / "facts.json"
    facts.write_bytes(
        make_sweep_mini.unpack(make_sweep_mini.STORE, manifest["mini"]["facts"]["built"], "json")
    )
    return sweep_run_exec.request_document(
        build_mini_spec(),
        facts,
        tmp_path / "Senior-Regular.otf",
        tmp_path / "summary.json",
        driver="conform",
        jobs=jobs,
        texts=sweep_run_exec.exhaustive_texts(3),
        unit_program=program,
    )


@pytest.mark.usefixtures("one_driver")
def test_a_failing_unit_raises_the_drivers_error_naming_the_unit(tmp_path):
    """A unit that fails, here the ss06+ss07 unit, ends the run with `sweep_binary.SweepRunError` carrying the binary's message, the unit it names first; no summary is written and no unit is left running."""
    from engine.tools import sweep_binary, sweep_run_exec

    program = _stand_in(
        tmp_path,
        "case \"$*\" in *--config=ss06+ss07*) echo 'ams-sweep: boom' >&2; exit 1;; esac\nexec sleep 30",
    )
    with pytest.raises(sweep_binary.SweepRunError) as failed:
        sweep_run_exec.run(_request(tmp_path, program, 4), say=None)
    assert (
        str(failed.value)
        == "unit 3 of 75 (ss06+ss07, swept whole): the sweep binary exited 1 on sweep-font: ams-sweep: boom"
    )
    assert not (tmp_path / "summary.json").exists()


@pytest.mark.usefixtures("one_driver")
def test_a_stop_signal_to_the_binary_raises_cycle_stopped_and_leaves_no_unit(tmp_path):
    """SIGTERM sent to the binary while its units run kills every unit's process and ends the run with 128 plus the signal's number, which the exec raises as `artifact_cycle.CycleStopped`, as `deep_sweep.main` catches it."""
    from engine.tools import sweep_run_exec
    from engine.tools.artifact_cycle import CycleStopped

    parents = tmp_path / "parents"
    program = _stand_in(tmp_path, f'echo "$PPID" >> "{parents}"\nexec sleep 30')

    def stop() -> None:
        deadline = time.monotonic() + 30
        while not parents.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        os.kill(int(parents.read_text().split()[0]), signal.SIGTERM)

    stopper = threading.Thread(target=stop)
    stopper.start()
    with pytest.raises(CycleStopped) as stopped:
        sweep_run_exec.run(_request(tmp_path, program, 3), say=None)
    stopper.join()
    assert stopped.value.signum == signal.SIGTERM


@pytest.mark.usefixtures("one_driver")
def test_a_stop_while_a_plan_waits_ends_it_at_once_and_leaves_no_process(monkeypatch, tmp_path):
    """A stop that ends the wait for a plan (`KeyboardInterrupt`, raised here as the request is written, so the plan still waits for it on its standard input) closes the plan's lifeline and then its standard input, which ends the plan at once with the lifeline's 3, well inside `STOP_GRACE_SECONDS`: the caller is not held for the grace, the plan is not killed, and no process is left."""
    from engine.tools import sweep_binary, sweep_run_exec

    class Interrupted:
        def __init__(self, pipe) -> None:
            self.pipe = pipe

        def write(self, data: bytes) -> int:
            raise KeyboardInterrupt

        @property
        def raw(self):
            return self.pipe.raw

    spawned: list[tuple[subprocess.Popen, object]] = []
    spawn = sweep_binary.spawn

    def interrupted(arguments, **kwargs):
        process = spawn(arguments, **kwargs)
        spawned.append((process, process.stdin))
        cast(Any, process).stdin = Interrupted(process.stdin)
        return process

    monkeypatch.setattr(sweep_binary, "spawn", interrupted)
    request = _request(tmp_path, _stand_in(tmp_path, "exit 0"), 1)
    started = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        sweep_run_exec.plan(request)
    took = time.monotonic() - started
    ((process, pipe),) = spawned
    assert cast(IO[bytes], pipe).closed
    assert process.returncode == 3
    assert took < 2, took
    assert not _alive(process.pid)


# A driver that reads nothing until `go` is there, then its standard input to the end, whatever its lifeline does, and says in `ended` that it met that end.
DEAF_DRIVER = """while [ ! -e "{go}" ]; do sleep 0.05; done
cat > /dev/null
echo ended > "{ended}"
exit 3"""


def _standing_in(monkeypatch, program: Path) -> list[subprocess.Popen]:
    """Have `sweep_binary.spawn` start `program` in the binary's place, and return the list each process it starts joins."""
    from engine.tools import sweep_binary

    started: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin, pass_fds=(), **_):
        process = subprocess.Popen(
            [str(program)],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            pass_fds=tuple(pass_fds),
        )
        started.append(process)
        return process

    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
    monkeypatch.setattr(sweep_binary, "spawn", spawn)
    return started


def _end(started: list[subprocess.Popen]) -> None:
    for process in started:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_a_stop_is_not_lost_to_a_request_its_driver_never_read(monkeypatch, tmp_path):
    """A stop that comes once the request is buffered, over a driver that has ended without reading it, stays the stop: the cleanup closes the pipe without writing what is buffered for it, which would raise `BrokenPipeError` in the stop's place."""
    from engine.tools import sweep_binary, sweep_run_exec

    started = _standing_in(monkeypatch, _stand_in(tmp_path, "exit 3"))
    spawn = sweep_binary.spawn

    class Interrupted:
        def __init__(self, process) -> None:
            self.process, self.pipe, self.raw = process, process.stdin, process.stdin.raw

        def write(self, data: bytes) -> int:
            self.pipe.write(data)
            self.process.wait()
            raise KeyboardInterrupt

        def close(self) -> None:
            self.pipe.close()

    def interrupted(arguments, **kwargs):
        process = spawn(arguments, **kwargs)
        cast(Any, process).stdin = Interrupted(process)
        return process

    monkeypatch.setattr(sweep_binary, "spawn", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            sweep_run_exec.run({"small": 1}, say=None)
    finally:
        _end(started)


def test_a_stop_ends_the_request_of_a_driver_that_reads_no_lifeline(monkeypatch, tmp_path):
    """A stop that ends the write of the request, here while the pipe is full and the driver reads nothing, closes the driver's standard input as well as its lifeline, before the grace starts: a driver that watches no lifeline and reads its request to the end reaches that end and exits by itself inside `STOP_GRACE_SECONDS`, and is not killed."""
    from engine.tools import sweep_run_exec

    go, ended = tmp_path / "go", tmp_path / "ended"
    program = _stand_in(tmp_path, DEAF_DRIVER.format(go=go, ended=ended))
    started = _standing_in(monkeypatch, program)

    def interrupted(signum, frame):
        go.touch()
        raise KeyboardInterrupt

    before = signal.signal(signal.SIGALRM, interrupted)
    began = time.monotonic()
    try:
        signal.setitimer(signal.ITIMER_REAL, 0.5)
        with pytest.raises(KeyboardInterrupt):
            sweep_run_exec.run({"padding": "x" * (1 << 20)}, say=None)
        took = time.monotonic() - began
        (process,) = started
        assert process.returncode == 3
        assert ended.exists()
        assert took < sweep_run_exec.STOP_GRACE_SECONDS, took
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
        _end(started)


STOPPED_RUN = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from engine.tools import sweep_run_exec
from engine.tools.artifact_cycle import CycleStopped, stop_signals

request = json.loads(Path(sys.argv[2]).read_text())
with stop_signals():
    try:
        sweep_run_exec.run(request, say=None)
    except CycleStopped as stopped:
        print(f"stopped by {stopped.signum}", flush=True)
        sys.exit(128 + stopped.signum)
sys.exit(0)
"""


@pytest.mark.usefixtures("one_driver")
def test_a_stop_that_reaches_this_process_is_forwarded_to_the_driver_and_leaves_no_unit(tmp_path):
    """A stop signal that reaches the Python process alone, as `kill` on the deep sweep or a launchd job's stop sends one, raises `CycleStopped` there (`artifact_cycle.stop_signals`), and the exec forwards the stop by closing the driver's lifeline: the driver kills every unit, waits for their pipes to close and exits, and the process exits with 128 plus the signal's number, leaving neither the driver nor any unit running."""
    from engine.tools import sweep_binary

    pids = tmp_path / "pids"
    program = _stand_in(tmp_path, f'echo "$$ $PPID" >> "{pids}"\nexec sleep 30')
    request = tmp_path / "request.json"
    request.write_text(json.dumps(_request(tmp_path, program, 3)))
    script = tmp_path / "run.py"
    script.write_text(STOPPED_RUN)
    started = subprocess.Popen(
        [sys.executable, str(script), str(REPO_ROOT), str(request)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while (not pids.exists() or len(pids.read_text().split("\n")) < 4) and time.monotonic() < deadline:
            time.sleep(0.05)
        recorded = [line.split() for line in pids.read_text().splitlines()]
        units = {int(unit) for unit, _driver in recorded}
        drivers = {int(driver) for _unit, driver in recorded}
        assert len(units) == 3 and len(drivers) == 1
        os.kill(started.pid, signal.SIGTERM)
        stdout, stderr = started.communicate(timeout=30)
        assert started.returncode == 128 + signal.SIGTERM, stderr
        assert stdout.strip() == f"stopped by {int(signal.SIGTERM)}"
        deadline = time.monotonic() + 5
        while any(_alive(pid) for pid in units | drivers) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert [pid for pid in units | drivers if _alive(pid)] == []
        listed = subprocess.run(
            ["pgrep", "-f", str(sweep_binary.BINARY)], capture_output=True, text=True, check=False
        )
        assert not (set(map(int, listed.stdout.split())) & drivers)
    finally:
        if started.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(started.pid, signal.SIGKILL)
            started.wait()


def _alive(pid: int) -> bool:
    """Whether `pid` runs: it answers a null signal and is no zombie."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return bool(state.stdout.strip()) and not state.stdout.strip().startswith("Z")


REPORTED_UNIT = """config=default; n=1; whole=1
for a; do case "$a" in --config=*) config="${a#--config=}";; --last=*) whole=0;; esac; done
if [ "$whole" = 1 ]; then case "$config" in ss10) n=156;; *) n=1884;; esac; fi
sleep 0.1
printf '[p] shaped %s\\n' "$n" >&2
printf '{"config":"%s","sequences":%s,"shaping_runs":%s,"divergences_by_kind":{},"first_seen":{},"exemplars":[],"modes":[]}\\n' "$config" "$n" "$n"
"""


@pytest.mark.usefixtures("one_driver")
def test_the_drivers_progress_and_report_reach_the_caller_as_console_lines(tmp_path):
    """Each line the driver writes that is not its error reaches `say` as it arrives: a `[progress] <k>/<n> units` line after each unit, and with a report interval the deep sweep's report, whose counter line `console.parse_line` reads as progress and whose other lines are its per-configuration lines, which it reads as none; the run then answers its summary."""
    from engine.tools import console, sweep_run_exec

    program = _stand_in(tmp_path, REPORTED_UNIT)
    request = _request(tmp_path, program, 4)
    request.update(
        driver="deep",
        texts=sweep_run_exec.exhaustive_texts(1),
        memo_windows=7,
        report_seconds=0.05,
    )
    said: list[str] = []
    answer = sweep_run_exec.Answer.of(sweep_run_exec.run(request, say=said.append))
    assert answer.passed and answer.units == 75 and answer.width == 4
    events = [console.parse_line(line) for line in said]
    units = [event for event in events if isinstance(event, console.Progress) and event.unit == "units"]
    assert [(event.done, event.total) for event in units] == [(k, 75) for k in range(1, 76)]
    reports = [line for line in said if line.startswith(console.PROGRESS) and " texts, " in line]
    assert reports, said
    assert all(isinstance(console.parse_line(line), console.Progress) for line in reports)
    others = [line for line in said if not line.startswith(console.PROGRESS)]
    assert others and all(line.startswith("deep sweep[") for line in others), others
    assert all(console.parse_line(line) is None for line in others)
