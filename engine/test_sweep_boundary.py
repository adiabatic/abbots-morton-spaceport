"""The mini builds the sweeps' fixtures hold, the facts written over them, and the bound every test that runs the program over them is held to.

It builds the two mini fonts `mini` and `leaky`, which `engine/fixtures/sweep_cases.py` builds once a run into the session build `sweep-mini`, over which `engine/test_program_runs_units.py` runs whole units. `mini` is the pipeline's mini fixture with the kern lookup, two ligatures, the ZWNJ lock, the space, the namer dot, the ss10 copies and a cosmetic set, compiled from the kernel's own tables as run_build compiles the shipped font, and compiled again with substitutions that double a letter before a space (`_doubling_code`) and that swap one ss10 copy for another before a space (`_swapping_code`). `leaky` shows the leak the ZWNJ lock closes: with a join row shipped ahead of its boundary row (`_misordered`), HarfBuzz settles a letter across a ZWNJ exactly when the lock leaves the rune after the ZWNJ raw (`_without_the_lock_on`). The sweeps themselves are the packages' to test (`conform_command_tests.blood` and `sweep_facts_cases_tests.blood` in `engine/build-blood/`, `sweep_run_tests.blood` in `engine/sweep-blood/`).
"""

from __future__ import annotations

import contextlib
import dataclasses
import itertools
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.fixtures import (
    chain_runs,
    compile_runs,
    drawn_glyphs,
    gsub_rules,
    spec_dumps,
    sweep_facts,
    table_runs,
)
from engine.pipeline import fixtures, labels
from engine.pipeline.model import Bitmap, CosmeticRecord, FeatureInfo, KernBlock, KernFollower, KernRecord
from engine.review.kern_routes import KERN_CLASSES_FORMAT, KERN_CLASSES_JSON
from engine.tools import ams_program, cycle_stop

# The settlement configurations the leaky font's ordering fault is looked for in.
CONFIGS = ("default", "ss03")
STAMP = "sweep-boundary"
BOUNDARY_GLYPH_NAMES = {"space", "uni200C", "periodcentered", "periodcentered.lowered"}
KERN_RECORDS = {
    "qsPea": (KernRecord(rune="qsPea", right=KernFollower(family=("qsIt", "qsLow", "qsDay")), by=-1),),
    "qsIt": (KernRecord(rune="qsIt", right=KernFollower(family=("qsPea",)), by=-1),),
}
ZWNJ = "\u200c"

# What the name of a letter's ss10 copy has after the letter's, as the glyph chain and the sweep's facts spell it (`mint.blood`, `sweep_facts.blood`).
SS10_COPY_SUFFIX = ".ss10"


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
    befores = ["", *spec_dumps.spec_alphabet(spec)] if rule.backtrack else [""]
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
    """The mini fixture with two kern records, ·May isolated without a live exit (`_isolated_without_a_live_exit`), and ss06 registered as a cosmetic set that redraws one stance (`_redrawn`), its table built by the kernel, compiled into `directory` with the kern lookup, the ss10 copies and the cosmetic copies as run_build compiles the shipped font, and compiled again with `_doubling_code` appended, again with `_swapping_code`, and again without the cosmetic lookup, its copies' glyphs kept (`uncosmetic`). Returns the spec, the four fonts, the table (`table_runs.build_tables`' pair), the kern assignment a build writes beside the font (`kern_classes`), and the glyph inventory."""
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
    tables, _digest = table_runs.build_tables(spec, built, inputs=STAMP)
    cell_glyphs = drawn_glyphs.mint_cell_glyphs(spec, tables[0])
    plain = chain_runs.emission(spec, built, inputs=STAMP)
    spec = _redrawn(spec, cell_glyphs)
    emission = chain_runs.emission(spec, built, inputs=STAMP, answered=("kern_classes",))
    assert emission.chain.glyphs["cosmetic"] and set(emission.chain.cosmetic_substitutions) == {"ss06"}
    glyphs, code = emission.glyphs, emission.code()
    font = compile_runs.build_font(glyphs, code, directory / "SeniorSweep.otf")
    order = glyph_order(font)
    doubled = compile_runs.build_font(glyphs, code + _doubling_code(order), directory / "SeniorDoubled.otf")
    gsub_rules.write_sequences(doubled, {name: [name, name] for name in _doubled_letters(order)})
    swapped = compile_runs.build_font(glyphs, code + _swapping_code(order), directory / "SeniorSwapped.otf")
    # The glyphs of the font with ss06, the cosmetic copies among them, and the substitutions of the spec without it.
    uncosmetic = compile_runs.build_font(
        glyphs,
        [
            *json.loads(plain.texts["substitution"]),
            *json.loads(emission.texts["cursive"]),
            *json.loads(emission.texts["kern"]),
        ],
        directory / "SeniorUncosmetic.otf",
    )
    classes = directory / KERN_CLASSES_JSON
    classes.write_text(emission.chain.texts["kern_classes"])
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
    """`leaky_spec`, with its table built by the kernel and no kern lookup, not even the word space's, compiled into `directory` four ways: as built (`font`), with one join row copied ahead of its boundary row (`misordered`, `_misordered`), with the ZWNJ lock leaving the ligature without an entry raw (`unlocked`, `_without_the_lock_on`), and with both (`misordered_unlocked`). `misordered_unlocked_whole` is that last font with its settlement lookup kept whole, holding its own rules in their order, which is how a lookup that holds its own rules reads a ZWNJ after the input (`_kept_whole`)."""
    spec = leaky_spec()
    built = directory / "tables"
    tables, _digest = table_runs.build_tables(spec, built, inputs=STAMP)
    emission = chain_runs.emission(spec, built, inputs=STAMP)
    assert not any(rune.kern.records for rune in spec.runes.values()), "the fonts leave the kern lookup out"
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
        name: compile_runs.build_font(
            emission.glyphs, statements + gpos_code, directory / f"SeniorLeak-{name}.otf"
        )
        for name, statements in variants.items()
    }
    fonts["misordered_unlocked_whole"] = compile_runs.build_font(
        emission.glyphs,
        _kept_whole(variants["misordered_unlocked"]) + gpos_code,
        directory / "SeniorLeak-misordered_unlocked_whole.otf",
    )
    return SimpleNamespace(
        spec=spec, tables=tables, glyphs=emission.chain.glyphs["cells"], leak=leak, **fonts
    )


@pytest.fixture(scope="module")
def mini(tmp_path_factory) -> SimpleNamespace:
    """`build_mini` into a directory of its own."""
    return build_mini(tmp_path_factory.mktemp("sweep-mini"))


REPO_ROOT = Path(__file__).resolve().parent.parent
# Where the Blood code spells what the Python spells too, and what the facts' writer and their reader both spell: the source under engine/ and the constant's name there.
SPELLED = {
    "kern assignment": ("build-blood/kern_stage.blood", "CLASSES_FORMAT"),
    "kern assignment read": ("build-blood/sweep_facts.blood", "FACTS_KERN_FORMAT"),
    "facts written": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_FORMAT"),
    "facts read": ("sweep-blood/sweep_facts.blood", "FACTS_FORMAT"),
    "facts request": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_REQUEST_FORMAT"),
    "facts answer": ("build-blood/sweep_facts.blood", "SWEEP_FACTS_ANSWER_FORMAT"),
    "cosmetic configurations": ("build-blood/sweep_facts.blood", "FACTS_COSMETIC_CONFIGS"),
    "boundary glyphs": ("build-blood/sweep_facts.blood", "FACTS_BOUNDARY_GLYPHS"),
    "staging suffix": ("build-blood/sweep_facts.blood", "FACTS_STAGING_SUFFIX"),
}
# The longest a test that runs the program may take, and the most its processes may hold resident between them, before every process it started is killed.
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
    """Hold a lock under the run's shared temporary directory, which every xdist worker sees, so one test of this module runs the program at a time across the whole run, and the bound (`bounded`) for the test's length. The program is built before the bound starts, so a compile is not counted against it."""
    from engine.review import store_lock

    basetemp = tmp_path_factory.getbasetemp()
    root = basetemp.parent if hasattr(request.config, "workerinput") else basetemp
    with store_lock.hold_flock(root / "sweep-boundary-one.lock"):
        ams_program.ensure_built()
        ams_program.ensure_built()
        with bounded():
            yield


def _strings(path: str, name: str) -> list[str]:
    """The strings of the constant `name` in the source at `path` under engine/, which holds one string or an array of them."""
    text = (REPO_ROOT / "engine" / path).read_text()
    found = re.findall(rf"^(?:pub |priv )?const {name}: [^=]+= (.+?)\n(?! )", text, re.DOTALL | re.MULTILINE)
    assert len(found) == 1, (path, name)
    return re.findall(r'"([^"]*)"', found[0])


def test_the_constants_the_programs_and_the_python_both_spell_are_equal():
    """The facts' format, which `ams sweep-facts` writes and the unit reads; its request's and answer's formats, which the tests' writer writes and reads; the kern assignment's format, the cosmetic configurations and the glyph names the facts restate, and the suffixes of the ss10 copies and of a staging file."""
    from engine.pipeline import output_sink

    spelled = {what: _strings(path, name) for what, (path, name) in SPELLED.items()}
    assert spelled.pop("facts written") == spelled.pop("facts read") != []
    expected = {
        "kern assignment": [KERN_CLASSES_FORMAT],
        "facts request": [sweep_facts.REQUEST_FORMAT],
        "facts answer": [sweep_facts.ANSWER_FORMAT],
        "cosmetic configurations": list(labels.COSMETIC_CONFIGS),
        "boundary glyphs": sorted(BOUNDARY_GLYPH_NAMES),
        "ss10 suffix": [SS10_COPY_SUFFIX],
        "staging suffix": [output_sink.STAGING_SUFFIX],
    }
    expected["kern assignment read"] = expected["kern assignment"]
    for source in ("mint", "sweep_facts"):
        text = (REPO_ROOT / "engine" / "build-blood" / f"{source}.blood").read_text()
        assert re.findall(r'}(\.\w+)"', text) == expected["ss10 suffix"], source
    del expected["ss10 suffix"]
    assert spelled == expected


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
def test_the_facts_requests_fields_are_the_glyph_chains(mini, tmp_path):
    """The facts' request names the cosmetic records as the glyph chain's request does (`minting.spec_extras`), and with no table directory names no table."""
    from engine.pipeline import minting

    font, output = tmp_path / "Senior.otf", tmp_path / "facts.json"
    ours = sweep_facts.request_document(mini.spec, tmp_path, STAMP, font, None, output)
    assert ours["cosmetic"] and ours["cosmetic"] == minting.spec_extras(mini.spec)["cosmetic"]
    assert (ours["inputs"], ours["font"], ours["kern_classes"], ours["output"]) == (
        STAMP,
        str(font),
        None,
        str(output),
    )
    assert list(ours) == ["format", "inputs", "table", "cosmetic", "font", "kern_classes", "output"]
    assert sweep_facts.request_document(mini.spec, None, STAMP, font, None, output)["table"] is None


@pytest.mark.usefixtures("one_driver")
def test_each_facts_refusal_reaches_the_caller_in_its_words(mini, tmp_path):
    """A kern assignment of another format is refused in the words the facts give it, naming the file; a font that does not read is refused naming the font; one that lacks a minted cell's glyph is refused saying the font and the tables are not one build's; a request out of shape names what is wrong. Each reaches the caller as `SweepFactsRunError` with the binary's one line, and none writes the facts."""
    from engine.test_kern_inventory import write_tables

    build = tmp_path / "build"
    write_tables(build, mini.tables, STAMP)
    output = tmp_path / "facts.json"

    def facts(font: Path, kern_classes: Path | None) -> Path:
        return sweep_facts.sweep_facts(output, font, mini.spec, build, STAMP, kern_classes)

    other = tmp_path / "kern-classes.json"
    other.write_text(
        json.dumps({"format": "ams-kern-classes/1", "leading": {}, "following": {}, "values": []})
    )
    with pytest.raises(sweep_facts.SweepFactsRunError) as refused:
        facts(mini.font, other)
    assert str(refused.value) == f"{other}: not a ams-kern-classes/2 document"
    broken = tmp_path / "Broken.otf"
    broken.write_bytes(b"not a font")
    with pytest.raises(sweep_facts.SweepFactsRunError) as refused:
        facts(broken, None)
    assert str(refused.value).startswith(f"{broken}: it is not an OpenType font: ")
    from engine.fixtures import make_review_corpus

    stranger = tmp_path / "Stranger.otf"
    make_review_corpus.write_font(stranger, taller=True)
    with pytest.raises(sweep_facts.SweepFactsRunError) as refused:
        facts(stranger, None)
    assert str(refused.value) == (
        f"{stranger}: it has no glyph qsDay.full, the glyph a settled cell of this table is minted as: the font and this table are not one build's"
    )
    assert not output.exists()
    assert facts(mini.font, mini.kern_classes) == output and output.is_file()


def test_stop_signals_takes_over_a_callers_handler_and_leaves_an_outer_blocks_own(stop_dispositions):
    """A detached pass starts under a handler of its supervisor's, which knows nothing of the pass's children, so the pass takes it over and gives it back. A run of the program inside the pass is no pass of its own: a stop that the pass has caught is not raised again there."""

    def supervisor(_signum, _frame):
        pytest.fail("the supervisor's handler ran while the block had the signal")

    signal.signal(signal.SIGTERM, supervisor)
    with cycle_stop.stop_signals():
        outer = signal.getsignal(signal.SIGTERM)
        assert callable(outer)
        with cycle_stop.stop_signals():
            assert signal.getsignal(signal.SIGTERM) is outer
            with pytest.raises(cycle_stop.CycleStopped):
                outer(signal.SIGTERM, None)
        assert signal.getsignal(signal.SIGTERM) is outer
        assert outer(signal.SIGTERM, None) is None
    assert signal.getsignal(signal.SIGTERM) is supervisor


def test_stop_signals_raises_once_leaves_an_ignored_signal_alone_and_restores_the_handlers(
    stop_dispositions,
):
    """The handler raises for the first signal and ignores the rest, because a group signal reaches the driver twice (directly and forwarded by its `uv run` wrapper) and the second must not interrupt the cleanup the first started. A signal ignored on entry stays ignored, as `nohup` leaves SIGHUP, and every replaced handler is restored on exit. The test calls the handler directly, so the test process receives no signal."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    with cycle_stop.stop_signals():
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
        stop = signal.getsignal(signal.SIGTERM)
        assert callable(stop)
        assert signal.getsignal(signal.SIGINT) is stop
        with pytest.raises(cycle_stop.CycleStopped) as caught:
            stop(signal.SIGTERM, None)
        assert caught.value.signum == signal.SIGTERM
        assert isinstance(caught.value, KeyboardInterrupt)
        assert stop(signal.SIGINT, None) is None
        assert stop(signal.SIGTERM, None) is None
    assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    assert signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler
