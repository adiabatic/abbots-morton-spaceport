"""Parity between the Python `data-expect` checker (`engine/validation`: the grammar `expect.py`, the collector `corpus.py`, the checker `check.py` with `classify.py` and `shaping.py`) and the crate's (`ams-sweep check-pins` and `parse-expect`, `engine/sweep-rs/src/check_pins.rs`, through `engine/tools/pins_exec.py`): the same pins, each with the same runs, status and messages, and the same parse or the same error for each expect string. The file holds everything the comparison needs, so it goes whole when the Python checker does.

- Every pin of the pin pages (`corpus.PIN_PAGES`) against the mini bundle's Senior (`engine/review/fixtures/mini/Senior-Regular.otf`), in each setting `mini_settings` gives: with a glyph-facts sidecar made from the spec's traits (`_mini_facts`) and the same font as the Junior, without a sidecar and with the Junior skipped for the pin gate's reason, held to glyph identity, and with neither font, which leaves the collector and the grammar alone.
- The golden answer the crate's own tests hold it to (`write_golden`), which must stay the Python checker's for the golden inputs.
- The synthetic pins of `engine/test_validation_check.py` and `engine/test_manual_pins.py`, written as a page.
- `MUTATED_VARIANTS` copies of the pin pages with each pin's expect string mutated (`_mutate`: a connection changed, a modifier added or removed, a ligature claimed, kept, split or made a maybe, a join made a break), so failures are compared message by message.
- `FUZZED_EXPRESSIONS` random expect strings made of the pieces the grammar is meant to read (`fuzz_expression`), some with one of the mistakes an author makes of them, through both grammars, and every escape the glyph-name map holds of a character that is neither whitespace nor a control character.
- A documented difference, which only the crate is run on: a run past the crate's bound on maybe-ligatures. The crate is stricter than Python elsewhere too, each place named in its module docs (an escaped whitespace character, the markup the page scanner refuses); no page holds such input, and nothing here feeds it to both.
- The six fonts under a checkout's `site/` (`SITE_FONTS`), each in every setting it supports, over the pin pages and their mutated copies. The engine suite reads no live build artifact, so this one runs only when `PARITY_ROOT_ENV` names a checkout whose fonts and Senior sidecar are on disk, and it shapes the Python side in a child process, which the suite's audit guard does not follow.
"""

from __future__ import annotations

import html
import json
import os
import random
import re
import subprocess
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fontTools.ttLib import TTFont

from engine.pipeline.spec_load import load_default_spec
from engine.tools import pins_exec, sweep_binary
from engine.validation import check, corpus, expect

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
PARITY_ROOT_ENV = "AMS_PIN_PARITY_ROOT"
# The fonts the real-data comparison reads under the checkout `PARITY_ROOT_ENV` names, and the Senior's sidecar beside the build.
SITE_FONTS = {
    "senior-regular": "site/AbbotsMortonSpaceportSansSenior-Regular.otf",
    "senior-bold": "site/AbbotsMortonSpaceportSansSenior-Bold.otf",
    "junior-regular": "site/AbbotsMortonSpaceportSansJunior-Regular.otf",
    "junior-bold": "site/AbbotsMortonSpaceportSansJunior-Bold.otf",
    "mono-regular": "site/AbbotsMortonSpaceportMono-Regular.otf",
    "mono-bold": "site/AbbotsMortonSpaceportMono-Bold.otf",
}
SITE_FACTS = "engine/out/build/Senior.glyph-facts.json"
JUNIOR_SKIP_REASON = "the build compiles Senior only; make test checks Junior runs against the built Junior"
FUZZED_EXPRESSIONS = 4000
MUTATED_VARIANTS = 4


@dataclass(frozen=True)
class Setting:
    """The fonts a comparison checks pins against, as both checkers take them: the Senior with its sidecar, read for its joins unless `glyphs_only`, the Junior, and each skipped font's reason."""

    senior: str | None = None
    glyph_facts: str | None = None
    glyphs_only: bool = False
    junior: str | None = None
    skip_reasons: dict[str, str] = field(default_factory=dict)


# ---- The two sides ----


def python_rows(root: Path, pages: Sequence[str], setting: Setting, cache: dict) -> list[dict[str, Any]]:
    """Collect and check every pin of `pages` under `root` with the Python checker, each as the row `pins_exec.CheckedPin` gives the crate's: a shaping `shaping.Shaper` refuses with an `AssertionError` is an `error` row with that one message. `cache` keeps each `CheckFont` between calls."""

    def font(path: str | None, facts: str | None, cursive: bool) -> check.CheckFont | None:
        if path is None:
            return None
        key = (path, facts, cursive)
        if key not in cache:
            cache[key] = check.CheckFont(path, glyph_facts=facts, cursive=cursive)
        return cache[key]

    fonts = {
        "senior": font(setting.senior, setting.glyph_facts, not setting.glyphs_only),
        "junior": font(setting.junior, None, False),
    }
    rows = []
    for pin in corpus.read_pins(root, tuple(pages)):
        try:
            outcome = check.check_pin(fonts, pin, setting.skip_reasons)
            found = {
                "status": outcome.status,
                "errors": list(outcome.errors),
                "vocabulary": list(outcome.vocabulary),
                "checked_runs": outcome.checked_runs,
                "skipped_runs": list(outcome.skipped_runs),
            }
        except AssertionError as refused:
            found = {
                "status": "error",
                "errors": [str(refused)],
                "vocabulary": [],
                "checked_runs": 0,
                "skipped_runs": [],
            }
        rows.append(
            {
                "page": pin.page,
                "line": pin.line,
                "text": pin.text,
                "expect": pin.expect,
                "features": list(pin.features),
                "runs": [
                    {"font": run["font"], "text": run["text"], "features": list(run.get("features") or {})}
                    for run in pin.runs
                ],
                "pending": pin.pending,
                **found,
            }
        )
    return rows


def crate_rows(root: Path, pages: Sequence[str], setting: Setting) -> list[dict[str, Any]]:
    """The crate's answer for the same pins, each pin a row of `pins_exec.CheckedPin`'s fields with lists for tuples."""
    pins = pins_exec.check_pins(
        root,
        pages=pages,
        senior=None if setting.senior is None else Path(setting.senior),
        glyph_facts=None if setting.glyph_facts is None else Path(setting.glyph_facts),
        glyphs_only=setting.glyphs_only,
        junior=None if setting.junior is None else Path(setting.junior),
        skip_reasons=setting.skip_reasons,
    )
    rows = []
    for pin in pins:
        row = asdict(pin)
        row["runs"] = [{**run, "features": list(run["features"])} for run in row["runs"]]
        for key in ("features", "errors", "vocabulary", "skipped_runs"):
            row[key] = list(row[key])
        rows.append(row)
    return rows


def assert_same_rows(python: list[dict[str, Any]], crate: list[dict[str, Any]], label: str) -> None:
    """Fail with each differing field of the first differing pins, both sides' values shown whole."""
    assert len(python) == len(crate), f"{label}: Python collects {len(python)} pins, the crate {len(crate)}"
    differences = []
    for ours, theirs in zip(python, crate):
        if ours == theirs:
            continue
        fields = [key for key in pins_exec.PIN_KEYS if ours.get(key) != theirs.get(key)]
        differences.append(
            f"{ours['page']}:{ours['line']} {ours['expect']!r}:\n"
            + "\n".join(
                f"  {key}:\n    Python: {ours.get(key)!r}\n    crate:  {theirs.get(key)!r}" for key in fields
            )
        )
    assert not differences, f"{label}: {len(differences)} pins differ\n" + "\n".join(differences[:5])


def compare(
    root: Path, pages: Sequence[str], setting: Setting, cache: dict, label: str
) -> list[dict[str, Any]]:
    python = python_rows(root, pages, setting, cache)
    assert_same_rows(python, crate_rows(root, pages, setting), label)
    return python


# ---- The mini bundle's settings ----


def _mini_facts(path: Path) -> Path:
    """Write a glyph-facts sidecar for the mini font from the live spec: each cell's traits are its stance's and a raw glyph's its rune's isolated stance's, the bare cmap glyph and a cell of the isolated stance with no entry, exit or adjustment draw the isolated cell, and a cell that enters draws the first bitmap its stance names. Both checkers read the same file, so what it claims need only be plausible."""
    spec = load_default_spec()
    glyphs: dict[str, dict] = {}
    for name in TTFont(str(MINI_FONT)).getGlyphOrder():
        try:
            parsed = check.parse_glyph_name(name)
        except ValueError:
            continue
        rune = spec.runes.get(parsed.base)
        if rune is None:
            continue
        stance_name = parsed.stance or rune.default_stance
        stance = rune.stances.get(stance_name)
        if stance is None:
            continue
        entry: dict = {}
        if stance.traits:
            entry["traits"] = sorted(stance.traits)
        if parsed.stance is not None and parsed.entry is not None and stance.bitmaps:
            entry["bitmap"] = sorted(stance.bitmaps)[0]
        bare_cell = parsed.stance == rune.default_stance and parsed.entry is None and parsed.exit is None
        if name == parsed.base or (bare_cell and not parsed.adjustments and not parsed.features):
            entry["isolated"] = True
        glyphs[name] = entry
    path.write_text(
        json.dumps({"format": check.GLYPH_FACTS_FORMAT, "glyphs": glyphs}, indent=1, sort_keys=True)
    )
    return path


@pytest.fixture(scope="module")
def mini_settings(tmp_path_factory) -> dict[str, Setting]:
    facts = str(_mini_facts(tmp_path_factory.mktemp("facts") / "mini.glyph-facts.json"))
    mini = str(MINI_FONT)
    return {
        "joins, sidecar, Junior": Setting(senior=mini, glyph_facts=facts, junior=mini),
        "joins, no sidecar, the gate's Junior skip": Setting(
            senior=mini, skip_reasons={"junior": JUNIOR_SKIP_REASON}
        ),
        "glyph identity, sidecar": Setting(senior=mini, glyph_facts=facts, glyphs_only=True),
        "no fonts": Setting(),
    }


@pytest.fixture(scope="module")
def fonts_cache() -> dict:
    return {}


# ---- Mutations and fuzzing ----

LETTER = re.compile(r"·(?:-ing|J['’]?ai|[A-Z][a-z]*)(\+[?|]?[A-Z][a-z]*)?((?:\.(?:!?[a-z][-a-z0-9]*|∅))*)")
GAP = re.compile(r"\s*(?:~[xbt6]~|\|\?\||\?|\|)\s*|\s+")
CONNECTORS = (" ", " ~x~ ", " ~b~ ", " ~t~ ", " ~6~ ", " | ", " |?| ", " ? ")
MODIFIERS = (
    ".half",
    ".!half",
    ".alt",
    ".!alt",
    ".exit",
    ".!exit",
    ".entry",
    ".en-y5",
    ".ex-y0",
    ".!ex-y5",
    ".extended",
    ".en-ext-1",
    ".ex-con-1",
    ".locked",
    ".∅",
    ".reaches-way-back",
    ".bogus",
)
EXPECT_ATTRIBUTE = re.compile(r'(data-expect(?:-noncanonically)?=")([^"]*)(")')


def _mutate(expect_string: str, rng: random.Random) -> str:
    """One deliberate mistake in a pin's expect string: a different connection between two letters, a join turned into a break, a modifier added or the token's modifiers dropped, or a ligature claimed between two letters, made a maybe, or split. A string with no letter token gains a modifier on an appended one."""
    letters = list(LETTER.finditer(expect_string))
    if not letters:
        return expect_string + " ~x~ ·Pea.half"
    gaps = [
        (left.end(), right.start())
        for left, right in zip(letters, letters[1:])
        if GAP.fullmatch(expect_string[left.end() : right.start()])
    ]
    kind = rng.choice(("connection", "break", "modifier", "ligature"))
    if kind in ("connection", "break") and gaps:
        start, end = rng.choice(gaps)
        current = expect_string[start:end]
        replacement = (
            " | "
            if kind == "break" and current.strip() != "|"
            else rng.choice([c for c in CONNECTORS if c != current])
        )
        return expect_string[:start] + replacement + expect_string[end:]
    if kind == "ligature":
        with_partner = [letter for letter in letters if letter.group(1)]
        if with_partner and (not gaps or rng.random() < 0.5):
            letter = rng.choice(with_partner)
            partner = letter.group(1)
            name = partner.lstrip("+?|")
            replacement = rng.choice((f"+?{name}", f"+|{name}", f" ·{name}", f"+{name}"))
            return expect_string[: letter.start(1)] + replacement + expect_string[letter.end(1) :]
        if gaps:
            start, end = rng.choice(gaps)
            following = LETTER.match(expect_string, end)
            assert following is not None
            name = expect_string[end + 1 : following.start(1) if following.group(1) else following.start(2)]
            if re.fullmatch(r"[A-Z][a-z]*", name):
                return expect_string[:start] + "+" + expect_string[end + 1 :]
    letter = rng.choice(letters)
    if letter.group(2) and rng.random() < 0.5:
        return expect_string[: letter.start(2)] + expect_string[letter.end(2) :]
    return expect_string[: letter.end()] + rng.choice(MODIFIERS) + expect_string[letter.end() :]


def mutated_pages(source_root: Path, pages: Sequence[str], out_root: Path, seed: int) -> list[str]:
    """Write `MUTATED_VARIANTS` copies of each page under `out_root`, each pin's expect string mutated (`_mutate`) with a random generator seeded per copy, and return their names. Only the attribute's value changes, so every pin keeps its text, its runs and its line."""
    names = []
    for variant in range(MUTATED_VARIANTS):
        rng = random.Random(seed * 1000 + variant)
        for page in pages:
            text = (source_root / page).read_text(encoding="utf-8")

            def replace(match: re.Match[str]) -> str:
                mutated = _mutate(html.unescape(match.group(2)), rng)
                return match.group(1) + html.escape(mutated, quote=True) + match.group(3)

            name = f"{page}.mutated-{variant}.html"
            target = out_root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(EXPECT_ATTRIBUTE.sub(replace, text), encoding="utf-8")
            names.append(name)
    return names


# ---- The crate's golden answer ----

# The inputs and the answer `engine/sweep-rs/tests/check_pins.rs` compares the crate's own answer with (`write_golden`).
GOLDEN = REPO_ROOT / "engine" / "sweep-rs" / "tests" / "fixtures" / "golden"
GOLDEN_PAGES = ("pins.html", "pins-mutated.html")
GOLDEN_FACTS = "mini.glyph-facts.json"
GOLDEN_ANSWER = "answer.json"
GOLDEN_SEED = 3


def _render_pin(pin: corpus.Pin, expect_string: str) -> str:
    """One pin as one element of page source: its expect string, its own stylistic sets and its pending reason as attributes, and each run its own `<span>`, with `force-junior` for a Junior run and the run's sets as its `data-stylistic-set`."""
    attributes = [f'data-expect="{html.escape(expect_string, quote=True)}"']
    if pin.features:
        attributes.append(f'data-stylistic-set="{" ".join(feature[2:] for feature in pin.features)}"')
    if pin.pending is not None:
        attributes.append(f'data-expect-pending="{html.escape(pin.pending, quote=True)}"')
    inner = []
    for run in pin.runs:
        text = html.escape(run["text"], quote=False)
        marks = ['class="force-junior"'] if run["font"] == "junior" else []
        features = run.get("features") or {}
        if features:
            marks.append(f'data-stylistic-set="{" ".join(feature[2:] for feature in features)}"')
        inner.append(f"<span {' '.join(marks)}>{text}</span>" if marks else text)
    return f"<span {' '.join(attributes)}>{''.join(inner)}</span>"


def golden_setting() -> Setting:
    """The mini bundle's Senior, read for its joins with the golden sidecar, and the same font as the Junior."""
    return Setting(senior=str(MINI_FONT), glyph_facts=str(GOLDEN / GOLDEN_FACTS), junior=str(MINI_FONT))


def golden_document(rows: list[dict[str, Any]]) -> str:
    """Rows as the crate's answer document, one pin a line."""
    lines = ",\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows)
    return f'{{"format":"{pins_exec.PIN_ANSWER_FORMAT}","pins":[\n{lines}\n]}}\n'


def write_golden() -> None:
    """Write the golden inputs and answer under `GOLDEN`: the pins of the pin pages as they stand, one a line (`_render_pin`), and a copy with each expect string mutated (`_mutate`, seeded with `GOLDEN_SEED`); the mini font's sidecar (`_mini_facts`); and the Python checker's answer for both pages in `golden_setting`, written as the crate writes its own. Run it with `uv run python -c "from engine.test_check_pins_parity import write_golden; write_golden()"`."""
    GOLDEN.mkdir(parents=True, exist_ok=True)
    pins = corpus.read_pins(REPO_ROOT)
    rng = random.Random(GOLDEN_SEED)
    (GOLDEN / GOLDEN_PAGES[0]).write_text(
        "".join(_render_pin(pin, pin.expect) + "\n" for pin in pins), encoding="utf-8"
    )
    mutated = "".join(_render_pin(pin, _mutate(pin.expect, rng)) + "\n" for pin in pins)
    (GOLDEN / GOLDEN_PAGES[1]).write_text(mutated, encoding="utf-8")
    _mini_facts(GOLDEN / GOLDEN_FACTS)
    rows = python_rows(GOLDEN, GOLDEN_PAGES, golden_setting(), {})
    (GOLDEN / GOLDEN_ANSWER).write_text(golden_document(rows), encoding="utf-8")


# The pieces of an expect string the grammar is meant to read, which the fuzzed strings are made of.
FUZZ_NAMES = ("·Pea", "·Tea", "·Day", "·-ing", "·J'ai", "·J’ai", "·Jai", "·Utter", "·Roe")
FUZZ_LIGATURES = ("+Utter", "+?Utter", "+|Utter")
FUZZ_VARIANTS = (".half", ".!half", ".alt", ".exit", ".!ex-y0", ".en-y5", ".extended", ".locked", ".∅")
FUZZ_ESCAPES = ("\\-", "\\·", "\\.", "\\,", "\\=")
FUZZ_LOZENGES = ("◊space", "◊ZWNJ")
FUZZ_CONNECTIONS = (" ", "  ", " ~x~ ", " ~b~ ", " ~t~ ", " ~6~ ", " | ", " |?| ", " ? ", "|", "~x~")
# The mistakes an author makes of those pieces, each put in place of one piece: a missing or doubled connection, a bare or lowercase letter, an unknown lozenge or connector, a doubled or combined `.∅`, a partner missing after `+`, and a dangling `.`.
FUZZ_MISTAKES = ("", " | | ", "·", "·pea", "◊tab", " ~q~ ", ".∅.∅", ".∅.half", "+", ".")


def _fuzz_token(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.1:
        return rng.choice(FUZZ_ESCAPES)
    if roll < 0.15:
        return rng.choice(FUZZ_LOZENGES)
    token = rng.choice(FUZZ_NAMES)
    if rng.random() < 0.3:
        token += rng.choice(FUZZ_LIGATURES)
    if rng.random() < 0.1:
        return token + ".∅"
    for _ in range(rng.choice((0, 0, 1, 1, 2))):
        token += rng.choice(FUZZ_VARIANTS[:-1])
    return token


def fuzz_expression(rng: random.Random) -> str:
    """A random expect string: one to six tokens with connections between them, made of the pieces the grammar is meant to read, and in half of the strings one piece replaced by one of `FUZZ_MISTAKES`."""
    pieces: list[str] = []
    for index in range(rng.randint(1, 6)):
        if index:
            pieces.append(rng.choice(FUZZ_CONNECTIONS))
        pieces.append(_fuzz_token(rng))
    if rng.random() < 0.5:
        pieces[rng.randrange(len(pieces))] = rng.choice(FUZZ_MISTAKES)
    return "".join(pieces)


@pytest.fixture(scope="module")
def built() -> None:
    sweep_binary.ensure_built()


class TestThePinPages:
    @pytest.mark.parametrize(
        "label",
        [
            "joins, sidecar, Junior",
            "joins, no sidecar, the gate's Junior skip",
            "glyph identity, sidecar",
            "no fonts",
        ],
    )
    def test_every_pin_checks_alike_on_the_mini_font(self, built, mini_settings, fonts_cache, label):
        compare(REPO_ROOT, corpus.PIN_PAGES, mini_settings[label], fonts_cache, label)

    def test_mutated_pins_fail_alike(self, built, mini_settings, fonts_cache, tmp_path):
        pages = mutated_pages(REPO_ROOT, corpus.PIN_PAGES, tmp_path, seed=1)
        for label in ("joins, sidecar, Junior", "joins, no sidecar, the gate's Junior skip"):
            rows = compare(tmp_path, pages, mini_settings[label], fonts_cache, f"mutated, {label}")
            assert sum(row["status"] == "fail" for row in rows) > len(rows) // 4


def _synthetic_page() -> str:
    """The synthetic pins of `engine/test_validation_check.py` and `engine/test_manual_pins.py`, one a line, as page source, and a right-to-left pin, whose clusters run backward, which the shaper refuses."""
    pins = [
        '<span data-expect="x"><span data-stylistic-set="10">A<span class="force-junior">B</span>C</span></span>',
        '<span data-expect="x"><span data-stylistic-set="10">A<span data-stylistic-set="02">B</span>C</span></span>',
        '<span data-expect="x"><span data-stylistic-set="10">A<span class="force-junior" data-stylistic-set="02">B</span>C</span></span>',
        '<td data-expect="·May | ·Tea" data-stylistic-set="03" data-expect-pending="why"></td><dd data-expect="">x</dd>',
        '<span data-expect="·Tea ~b~ ·Utter"></span>',
        '<span data-expect="·Tea | ·Utter"></span>',
        '<span data-expect="·Tea | ·Utter" data-expect-pending="why"></span>',
        '<span data-expect="·Tea ~b~ ·Utter" data-expect-pending="why"></span>',
        '<span data-expect="·Tea.noentry | ·Utter" data-expect-pending="why"></span>',
        '<span data-expect="·Tea ~b~ ·Utter" data-stylistic-set="02"></span>',
        '<span data-expect="·Tea ~b~ ·Utter"><span class="force-junior"></span></span>',
        '<span data-expect="·Pea.∅"></span>',
        '<span data-expect="·Tea.∅"></span>',
        '<span data-expect="·Pea | ·Tea"></span>',
        '<span data-expect="·Pea ~x~ ·Tea"></span>',
        '<span data-expect="·Pea | ·Tea" data-expect-pending="why"></span>',
        '<span data-expect="·Pea ~x~ ·Tea" data-expect-pending="why"></span>',
        '<span data-expect="·May \\- ·Tea">-</span>',
        '<span data-expect="·Way.half | \\= ~x~ ◊ZWNJ">=‌</span>',
        '<span data-expect="\\א | \\ב">אב</span>',
    ]
    return "\n".join(pins) + "\n"


class TestTheFixturePins:
    def test_the_synthetic_pins_check_alike(self, built, mini_settings, fonts_cache, tmp_path):
        (tmp_path / "synthetic").write_text(_synthetic_page(), encoding="utf-8")
        for label, setting in mini_settings.items():
            compare(tmp_path, ["synthetic"], setting, fonts_cache, f"synthetic, {label}")
        skipped = Setting(senior=str(MINI_FONT), skip_reasons={"junior": "no Junior here"})
        rows = compare(tmp_path, ["synthetic"], skipped, fonts_cache, "synthetic, Junior skipped")
        assert {"pass", "fail", "pending", "pending-passes", "invalid", "error"} <= {
            row["status"] for row in rows
        }


class TestTheGrammar:
    def test_fuzzed_expressions_parse_alike(self, built):
        rng = random.Random(20261206)
        expressions = [fuzz_expression(rng) for _ in range(FUZZED_EXPRESSIONS)]
        expressions += [
            f"\\{ch}" for ch in expect.CHAR_TO_GLYPH if not (ch.isspace() or unicodedata.category(ch) == "Cc")
        ]
        expressions += ["\\☃", "\\\U0001d11e"]
        crate = pins_exec.parse_expects(expressions)
        differences = []
        for expression, theirs in zip(expressions, crate):
            try:
                ours: Any = expect.parse_expect(expression)
            except ValueError as error:
                ours = str(error)
            if isinstance(ours, tuple):
                ours = (list(ours[0]), list(ours[1]))
            if ours != theirs:
                differences.append(f"{expression!r}:\n  Python: {ours!r}\n  crate:  {theirs!r}")
        assert not differences, f"{len(differences)} of {len(expressions)} differ\n" + "\n".join(
            differences[:5]
        )
        assert sum(isinstance(result, str) for result in crate) > len(crate) // 5
        assert sum(not isinstance(result, str) for result in crate) > len(crate) // 5

    def test_a_run_past_the_maybe_ligature_bound_is_refused_by_the_crate_alone(self, built, tmp_path):
        """A documented difference: a run with more maybe-ligatures than the crate's `MAX_MAYBE_LIGATURES` (16, `engine/sweep-rs/src/expect.rs`) is refused as not fitting its pin, where Python's checker builds every one of its 2ⁿ readings and answers ever more slowly. Python is not run here."""
        count = 17
        expect_string = " ".join(["·Day+?Utter"] * count)
        text = "" * count
        (tmp_path / "page.html").write_text(
            f'<span data-expect="{expect_string}">{text}</span>\n', encoding="utf-8"
        )
        (pin,) = crate_rows(tmp_path, ["page.html"], Setting(senior=str(MINI_FONT)))
        assert pin["status"] == "invalid"
        assert pin["vocabulary"] == [
            f"page.html:1: {expect_string!r} does not fit run {text!r}: the run holds 17 maybe-ligatures, and the checker reads at most 16 in one run"
        ]


class TestTheGoldenAnswer:
    def test_the_golden_answer_is_the_python_checkers(self, fonts_cache):
        """The answer `engine/sweep-rs/tests/check_pins.rs` holds the crate to is the Python checker's for the golden inputs (`write_golden`)."""
        rows = python_rows(GOLDEN, GOLDEN_PAGES, golden_setting(), fonts_cache)
        golden = json.loads((GOLDEN / GOLDEN_ANSWER).read_text(encoding="utf-8"))
        assert golden == {"format": pins_exec.PIN_ANSWER_FORMAT, "pins": rows}


# ---- The six site fonts, by hand ----


def site_settings(root: Path) -> dict[str, Setting]:
    """Each site font in every setting it supports: a Senior read for its joins with the build's sidecar and its weight's Junior, and every font held to glyph identity as both the Senior and the Junior."""
    fonts = {name: str(root / path) for name, path in SITE_FONTS.items()}
    facts = str(root / SITE_FACTS)
    settings = {}
    for weight in ("regular", "bold"):
        settings[f"senior-{weight} joins"] = Setting(
            senior=fonts[f"senior-{weight}"], glyph_facts=facts, junior=fonts[f"junior-{weight}"]
        )
    for name, path in fonts.items():
        settings[f"{name} glyph identity"] = Setting(
            senior=path,
            glyph_facts=facts if name.startswith("senior") else None,
            glyphs_only=True,
            junior=path,
        )
    settings["senior-regular, the gate's Junior skip"] = Setting(
        senior=fonts["senior-regular"], glyph_facts=facts, skip_reasons={"junior": JUNIOR_SKIP_REASON}
    )
    return settings


def _child_main() -> None:
    """The real-data comparison's Python side, run in a child: reads `[root, pages, settings]` as JSON from the file `sys.argv[1]` and writes each setting's rows to the file `sys.argv[2]`."""
    root, pages, settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    cache: dict = {}
    rows = [python_rows(Path(root), pages, Setting(**setting), cache) for setting in settings]
    Path(sys.argv[2]).write_text(json.dumps(rows), encoding="utf-8")


def _python_rows_in_child(
    root: Path, pages: Sequence[str], settings: Iterable[Setting], scratch: Path
) -> list:
    request = scratch / "python-request.json"
    answer = scratch / "python-answer.json"
    request.write_text(
        json.dumps([str(root), list(pages), [asdict(setting) for setting in settings]]), encoding="utf-8"
    )
    code = "from engine.test_check_pins_parity import _child_main; _child_main()"
    subprocess.run([sys.executable, "-c", code, str(request), str(answer)], cwd=REPO_ROOT, check=True)
    return json.loads(answer.read_text(encoding="utf-8"))


def test_the_six_site_fonts(built, tmp_path):
    """Every pin of the pin pages and of their mutated copies against each site font in every setting it supports, when `PARITY_ROOT_ENV` names a checkout that holds the fonts and the Senior's sidecar."""
    named = os.environ.get(PARITY_ROOT_ENV)
    if not named:
        pytest.skip(
            f"set {PARITY_ROOT_ENV} to a checkout whose site/ holds the six fonts and whose {SITE_FACTS} is built"
        )
    root = Path(named).resolve()
    missing = [
        path for path in (*SITE_FONTS.values(), SITE_FACTS, *corpus.PIN_PAGES) if not (root / path).exists()
    ]
    if missing:
        pytest.skip(f"{root} lacks {', '.join(missing)}")
    settings = site_settings(root)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    mutated = mutated_pages(root, corpus.PIN_PAGES, tmp_path, seed=2)
    runs = [(root, list(corpus.PIN_PAGES)), (tmp_path, mutated)]
    for source, pages in runs:
        python = _python_rows_in_child(source, pages, settings.values(), scratch)
        for (label, setting), rows in zip(settings.items(), python):
            assert_same_rows(rows, crate_rows(source, pages, setting), f"{source.name}, {label}")
