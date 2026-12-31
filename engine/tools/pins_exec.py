"""Run the `data-expect` pin checker in `ams sweep` and decode its answers strictly. `check_pins` collects the pins of the pin pages and checks each against the fonts it is given, and `parse_glyph_names` parses glyph names as the checker reads them (`engine/sweep-blood/check_pins.blood` specifies the two answers); `check_texts` shapes texts as the checker does and checks each against candidate expect strings (`engine/sweep-blood/check_texts.blood`), and `TextChecker` holds one font's arguments to it. The root conftest's pin items and the build's pin gate (`engine/pipeline/manual_pins.py`) check the pins through `check_pins`, and the font suite's regression checks and `tools/manual_letters_prefill.py` shape through `check_texts`.

Each answer is one versioned JSON document on one line. The decoders refuse anything else, and the shapes the binary never writes, with `PinAnswerError`: a document of another format, an object with a key missing or extra, a value of another type, a status the pin's failures, faults and pending mark do not give, a pin with no runs or with more runs checked and skipped than it has, a raw glyph's parse with heights or adjustments, a shaped text whose slots, clusters, positions or junctions do not line up with it or whose candidates' failures do not end where its match is, and a glyph table that does not list the texts' glyphs in the order they first appear or numbers their outlines out of that order. `check_pins` and `check_texts` refuse with `ValueError`, before they run anything, the arguments the command line or a request line cannot carry. The program is built through `engine/tools/ams_program.py` and started through `engine/tools/sweep_binary.py`, leaves like this module, which import no pipeline code; `engine/test_pins_exec.py` tests the decoders and the refusals.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import yaml

from engine.tools import ams_program, sweep_binary

REPO_ROOT = Path(__file__).resolve().parents[2]
# The map from each glyph name to its code point that the checker's grammar reads an escaped character by, which `check_pins` and `check_texts` name to it (`--glyph-names=`), and `glyph_characters` reads.
GLYPH_NAMES = REPO_ROOT / "postscript_glyph_names.yaml"
PIN_ANSWER_FORMAT = "ams-pin-answer/1"
GLYPH_NAME_ANSWER_FORMAT = "ams-glyph-name-answer/1"
TEXT_ANSWER_FORMAT = "ams-text-answer/1"
# The attribute that marks a pin the engine disagrees with, as the checker's collector reads it (`engine/sweep-blood/pins.blood`); its value says why.
PENDING_ATTRIBUTE = "data-expect-pending"
# The pages `check_pins` checks when it is given none, as the checker's collector names them (`PIN_PAGES` in `engine/sweep-blood/pins.blood`).
PIN_PAGES = ("site/index.html", "site/the-manual.html")
RUN_FONTS = ("senior", "junior")
# A pin's status, as the checker names it (`PinOutcome.status` in `engine/sweep-blood/pin_check.blood`): `derived_status`'s values, and `error` for a shaping the checker refuses.
STATUSES = ("pass", "fail", "pending", "pending-passes", "invalid", "error")
PIN_KEYS = (
    "page",
    "line",
    "text",
    "expect",
    "features",
    "runs",
    "pending",
    "status",
    "errors",
    "vocabulary",
    "checked_runs",
    "skipped_runs",
)
RUN_KEYS = ("font", "text", "features")
GLYPH_NAME_KEYS = ("base", "stance", "entry", "exit", "adjustments", "features", "locked")
TEXT_KEYS = ("names", "clusters", "positions", "junctions", "match", "failures")
GLYPH_KEYS = ("name", "facts", "outline")
FACTS_KEYS = ("traits", "bitmap", "isolated")
# A junction between two adjacent characters: `lig` inside one glyph, the heights a join is made at (`y0+y5`), or `break`.
JUNCTION_RE = re.compile(r"lig|break|y\d+(?:\+y\d+)*")

Status = Literal["pass", "fail", "pending", "pending-passes", "invalid", "error"]


class PinAnswerError(ams_program.RunError):
    """The binary answered something other than the document its subcommand writes."""


@dataclass(frozen=True)
class PinRun:
    """One run of a pin as the collector reads it: its font (`senior` or `junior`), its text, and the features its descendants turn on, in order."""

    font: str
    text: str
    features: tuple[str, ...]


@dataclass(frozen=True)
class CheckedPin:
    """One pin and what the checker found: where it is, its text and expect string, the features its own `data-stylistic-set` turns on, its runs, and its pending reason; its `status`, one of `STATUSES`; and its failures (`errors`), its vocabulary and structural faults (`vocabulary`), the runs it checked and a line for each run it skipped."""

    page: str
    line: int
    text: str
    expect: str
    features: tuple[str, ...]
    runs: tuple[PinRun, ...]
    pending: str | None
    status: Status
    errors: tuple[str, ...]
    vocabulary: tuple[str, ...]
    checked_runs: int
    skipped_runs: tuple[str, ...]

    @property
    def source(self) -> str:
        return f"{self.page}:{self.line}"

    def message(self) -> str:
        """The pin's message: its vocabulary faults, then its failures, a line each."""
        return "\n".join([*self.vocabulary, *self.errors])


def _refuse(what: str, value: object) -> PinAnswerError:
    return PinAnswerError(f"the pin checker answered {what} {str(value)[:200]!r}")


def _one_line(stdout: bytes, subcommand: str) -> object:
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1]:
        raise PinAnswerError(f"{subcommand} answered other than one line")
    try:
        return json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PinAnswerError(f"{subcommand} answered other than JSON: {error}") from None


def _object(value: object, keys: Sequence[str], what: str) -> dict[str, Any]:
    if not isinstance(value, dict) or list(value) != list(keys):
        raise _refuse(f"{what} other than an object of {', '.join(keys)}:", value)
    return cast(dict[str, Any], value)


def _string(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise _refuse(f"a {what} that is not a string:", value)
    return value


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _refuse(f"{what} that are not a list:", value)
    return tuple(_string(item, what) for item in value)


def _count(value: object, what: str, least: int) -> int:
    if type(value) is not int or value < least:
        raise _refuse(f"a {what} that is not a whole number from {least}:", value)
    return value


def derived_status(errors: Sequence[str], vocabulary: Sequence[str], pending: str | None) -> Status:
    """A checked pin's status from its failures, its faults and its pending reason: `invalid` for any fault, then `pending-passes` or `pending` for a pending pin, and `pass` or `fail` otherwise."""
    if vocabulary:
        return "invalid"
    if pending is not None:
        return "pending-passes" if not errors else "pending"
    return "pass" if not errors else "fail"


def _pin(value: object) -> CheckedPin:
    row = _object(value, PIN_KEYS, "a pin")
    runs = []
    if not isinstance(row["runs"], list):
        raise _refuse("runs that are not a list:", row["runs"])
    for item in row["runs"]:
        run = _object(item, RUN_KEYS, "a run")
        if run["font"] not in RUN_FONTS:
            raise _refuse("a run of a font that is neither senior nor junior:", run["font"])
        runs.append(
            PinRun(run["font"], _string(run["text"], "run text"), _strings(run["features"], "run features"))
        )
    if not runs:
        raise _refuse("a pin with no runs, where the collector gives each pin at least one:", value)
    pending = row["pending"]
    if pending is not None:
        pending = _string(pending, "pending reason")
    status = row["status"]
    if status not in STATUSES:
        raise _refuse("a status outside the checker's:", status)
    pin = CheckedPin(
        page=_string(row["page"], "page"),
        line=_count(row["line"], "line", 1),
        text=_string(row["text"], "text"),
        expect=_string(row["expect"], "expect string"),
        features=_strings(row["features"], "features"),
        runs=tuple(runs),
        pending=pending,
        status=status,
        errors=_strings(row["errors"], "errors"),
        vocabulary=_strings(row["vocabulary"], "vocabulary faults"),
        checked_runs=_count(row["checked_runs"], "count of checked runs", 0),
        skipped_runs=_strings(row["skipped_runs"], "skipped runs"),
    )
    if status == "error":
        if len(pin.errors) != 1 or pin.vocabulary or pin.checked_runs or pin.skipped_runs:
            raise _refuse("an error pin with other than its one message:", value)
    elif status != derived_status(pin.errors, pin.vocabulary, pin.pending):
        raise _refuse("a status its failures, faults and pending reason do not give:", value)
    if pin.checked_runs + len(pin.skipped_runs) > len(pin.runs):
        raise _refuse("more runs checked and skipped than the pin has:", value)
    return pin


def _check_arguments(
    pages: Sequence[str] | None,
    senior: Path | None,
    glyph_facts: Path | None,
    glyphs_only: bool,
    skip_reasons: Mapping[str, str],
) -> None:
    """Refuse, with `ValueError`, what `check-pins`' command line cannot carry or refuses as a usage error: an empty page name or one with a comma, which the `--pages=` list splits on; a sidecar or `glyphs_only` without a Senior; and a skip reason for a font other than `senior` or `junior`, or an empty one."""
    for page in pages or ():
        if not page or "," in page:
            raise ValueError(f"check-pins takes no empty page name or one with a comma, as {page!r} is")
    if senior is None and (glyph_facts is not None or glyphs_only):
        raise ValueError(
            "check-pins reads a glyph-facts sidecar and holds to glyph identity only a Senior it is given"
        )
    for font, reason in skip_reasons.items():
        if font not in RUN_FONTS or not reason:
            raise ValueError(
                f"check-pins takes a non-empty skip reason for senior or junior, not {font!r}: {reason!r}"
            )


def check_pins(
    root: Path,
    *,
    pages: Sequence[str] | None = None,
    senior: Path | None = None,
    glyph_facts: Path | None = None,
    glyphs_only: bool = False,
    junior: Path | None = None,
    skip_reasons: Mapping[str, str] | None = None,
) -> list[CheckedPin]:
    """Collect the pins of `pages` under `root` (the checker's `PIN_PAGES` when None) and check each with `ams sweep check-pins`, a Senior run against `senior` (its joins read from its `curs` lookups unless `glyphs_only`, its traits, bitmaps and isolated glyphs from the sidecar `glyph_facts`) and a Junior run against `junior` (glyph identity only). A run whose font is not given is skipped with `skip_reasons`' reason for that font. Returns each pin with what the checker found, in page order and document order; an empty `pages` returns no pins without running the binary. Raises `ValueError` for arguments the command line cannot carry (`_check_arguments`), `ams_program.RunError` for a failed run, and `PinAnswerError` for an answer the decoder refuses."""
    _check_arguments(pages, senior, glyph_facts, glyphs_only, skip_reasons or {})
    if pages is not None and not pages:
        return []
    ams_program.ensure_built()
    arguments = ["check-pins", str(root), f"--glyph-names={GLYPH_NAMES}"]
    if pages is not None:
        arguments.append(f"--pages={','.join(pages)}")
    if senior is not None:
        arguments.append(f"--senior={senior}")
    if glyph_facts is not None:
        arguments.append(f"--glyph-facts={glyph_facts}")
    if glyphs_only:
        arguments.append("--glyphs-only")
    if junior is not None:
        arguments.append(f"--junior={junior}")
    for font, reason in (skip_reasons or {}).items():
        arguments.append(f"--skip-reason={font}:{reason}")
    document = _object(_one_line(sweep_binary.run(arguments), "check-pins"), ("format", "pins"), "an answer")
    if document["format"] != PIN_ANSWER_FORMAT:
        raise _refuse(f"a document other than {PIN_ANSWER_FORMAT}:", document["format"])
    if not isinstance(document["pins"], list):
        raise _refuse("pins that are not a list:", document["pins"])
    return [_pin(row) for row in document["pins"]]


def glyph_characters(path: Path = GLYPH_NAMES) -> dict[str, str]:
    """Return each glyph name of `postscript_glyph_names.yaml` (`GLYPH_NAMES`), the map the checker's grammar reads, and the character it names."""
    names = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return {name: chr(codepoint) for name, codepoint in names.items()}


@dataclass(frozen=True)
class GlyphName:
    """A compiled glyph's name as the checker parses it (`GlyphName.parse` in `engine/sweep-blood/glyph_name.blood`): its base, and a cell's stance, entry and exit heights and adjustments, the stylistic sets a raw copy stands for or a cosmetic copy is drawn for, and whether it is a locked form."""

    name: str
    base: str
    stance: str | None
    entry: int | None
    exit: int | None
    adjustments: tuple[str, ...]
    features: tuple[str, ...]
    locked: bool

    @property
    def is_rune(self) -> bool:
        return self.base.startswith("qs")


def _optional(value: object, what: str) -> Any:
    return None if value is None else _string(value, what)


def _height(value: object) -> int | None:
    return None if value is None else _count(value, "height", 0)


def _boolean(value: object, what: str) -> bool:
    if not isinstance(value, bool):
        raise _refuse(f"a {what} that is not a boolean:", value)
    return value


def _glyph_name(name: str, value: object) -> GlyphName | str:
    """One parse of `name` as the binary writes it, or the parser's message."""
    if isinstance(value, dict) and list(value) == ["error"]:
        return _string(value["error"], "glyph-name error")
    entry = _object(value, GLYPH_NAME_KEYS, "a glyph name's parse")
    parsed = GlyphName(
        name=name,
        base=_string(entry["base"], "glyph base"),
        stance=_optional(entry["stance"], "stance"),
        entry=_height(entry["entry"]),
        exit=_height(entry["exit"]),
        adjustments=_strings(entry["adjustments"], "adjustments"),
        features=_strings(entry["features"], "glyph features"),
        locked=_boolean(entry["locked"], "locked flag"),
    )
    if parsed.stance is None and (parsed.entry is not None or parsed.exit is not None or parsed.adjustments):
        raise _refuse("a raw glyph's parse with heights or adjustments:", value)
    return parsed


def parse_glyph_names(names: Sequence[str]) -> list[GlyphName | str]:
    """Parse each of `names` with `ams sweep parse-glyph-names` and return, for each, its parse, or the parser's message for a rune glyph's name that fits neither of its forms. Raises `ams_program.RunError` for a failed run, and `PinAnswerError` for an answer the decoder refuses, a count of parses other than the count of names among them."""
    ams_program.ensure_built()
    payload = "".join(json.dumps(name) + "\n" for name in names).encode()
    document = _object(
        _one_line(sweep_binary.run(["parse-glyph-names", "-"], payload), "parse-glyph-names"),
        ("format", "names"),
        "an answer",
    )
    if document["format"] != GLYPH_NAME_ANSWER_FORMAT:
        raise _refuse(f"a document other than {GLYPH_NAME_ANSWER_FORMAT}:", document["format"])
    entries = document["names"]
    if not isinstance(entries, list) or len(entries) != len(names):
        raise _refuse(f"other than {len(names)} parses:", entries)
    return [_glyph_name(name, entry) for name, entry in zip(names, entries)]


@dataclass(frozen=True)
class GlyphFacts:
    """What the glyph-facts sidecar says of a glyph: its stance's traits, the bound bitmap it draws, and whether it draws the isolated cell. A glyph the sidecar has no entry for has none of them."""

    traits: frozenset[str]
    bitmap: str | None
    isolated: bool


@dataclass(frozen=True)
class ShapedGlyph:
    """One glyph of a `check_texts` answer: its name's parse, or the parser's message (`parse`); its sidecar facts, None when no sidecar was given; and its outline's number, equal for two glyphs of one answer exactly when they draw the same outline."""

    name: str
    parse: GlyphName | str
    facts: GlyphFacts | None
    outline: int


@dataclass(frozen=True)
class TextRequest:
    """One text for `check_texts`: the feature tags it turns on, whether `kern` stays on, and the candidate expect strings it is checked against in order, as one Senior run (none, to shape it alone)."""

    text: str
    features: tuple[str, ...] = ()
    kern: bool = True
    expects: tuple[str, ...] = ()


@dataclass(frozen=True)
class ShapedText:
    """One text of a `check_texts` answer: its request; each slot's glyph name, cluster and `(x_offset, y_offset, x_advance)`; the junction between each pair of adjacent characters (`lig`, the joined heights such as `y0+y5`, or `break`); the index of the first candidate that matched, or None; and the failure of each candidate tried that did not match."""

    request: TextRequest
    names: tuple[str, ...]
    clusters: tuple[int, ...]
    positions: tuple[tuple[int, int, int], ...]
    junctions: tuple[str, ...]
    match: int | None
    failures: tuple[str, ...]

    def _last_covering(self, position: int) -> int:
        covering = [index for index, cluster in enumerate(self.clusters) if cluster <= position]
        if not covering:
            raise ValueError(f"no glyph covers input position {position} of {self.request.text!r}")
        return covering[-1]

    def left_glyph(self, position: int) -> str:
        """The glyph that holds the character at `position`, as the left side of the junction after it: the last slot whose cluster is at or before it."""
        return self.names[self._last_covering(position)]

    def right_glyph(self, position: int) -> str:
        """The glyph that holds the character at `position`, as the right side of the junction before it: the first slot of the cluster `left_glyph` finds."""
        last = self._last_covering(position)
        first = last
        while first > 0 and self.clusters[first - 1] == self.clusters[last]:
            first -= 1
        return self.names[first]

    def any_of_failure(self) -> str | None:
        """The any-of check's message when the request's candidates gave none that matched: the text, then each candidate with its failure, a line each. None when one matched or the request gave none."""
        if self.match is not None or not self.request.expects:
            return None
        attempts = "\n".join(
            f"  {expect!r}: {failure}" for expect, failure in zip(self.request.expects, self.failures)
        )
        return f"No candidate data-expect matched shaping of {self.request.text!r}:\n{attempts}"


@dataclass(frozen=True)
class TextAnswer:
    """A `check_texts` answer: each request's shaped text, in order, and the glyph table of every glyph they hold, by name, in the order they first appear."""

    texts: tuple[ShapedText, ...]
    glyphs: Mapping[str, ShapedGlyph]


def _request_line(request: TextRequest) -> str:
    """One request as the line `check-texts` reads, refusing with `ValueError` what it would refuse: an empty text, a feature named twice, and `kern` among the features or candidates beside `kern` off."""
    if not request.text:
        raise ValueError("check-texts takes no empty text")
    if len(set(request.features)) != len(request.features):
        raise ValueError(f"check-texts takes no feature twice, as {list(request.features)!r} names one")
    if not request.kern and "kern" in request.features:
        raise ValueError(f"check-texts takes no kern feature beside kern off, as {request.text!r} gives")
    if request.expects and not request.kern:
        raise ValueError(f"check-texts checks candidates with kern on, and {request.text!r} turns it off")
    return json.dumps(
        {
            "text": request.text,
            "features": list(request.features),
            "kern": request.kern,
            "expects": list(request.expects),
        }
    )


def _shaped_text(request: TextRequest, value: object, glyphs_only: bool) -> ShapedText:
    row = _object(value, TEXT_KEYS, "a text")
    names = _strings(row["names"], "glyph names")
    if not isinstance(row["clusters"], list) or not isinstance(row["positions"], list):
        raise _refuse("clusters or positions that are not lists:", value)
    clusters = tuple(_count(cluster, "cluster", 0) for cluster in row["clusters"])
    positions = []
    for position in row["positions"]:
        if (
            not isinstance(position, list)
            or len(position) != 3
            or not all(type(part) is int for part in position)
        ):
            raise _refuse("a position other than three whole numbers:", position)
        positions.append((position[0], position[1], position[2]))
    junctions = _strings(row["junctions"], "junctions")
    if not (len(names) == len(clusters) == len(positions)) or not names:
        raise _refuse("a text whose names, clusters and positions do not line up:", value)
    if any(later < earlier for earlier, later in zip(clusters, clusters[1:])) or clusters[-1] >= len(
        request.text
    ):
        raise _refuse("clusters that run backward or past the text:", value)
    if len(junctions) != len(request.text) - 1 or not all(
        JUNCTION_RE.fullmatch(junction) and not (glyphs_only and junction.startswith("y"))
        for junction in junctions
    ):
        raise _refuse("junctions other than one a pair of adjacent characters:", value)
    match = row["match"]
    if match is not None and (type(match) is not int or not 0 <= match < len(request.expects)):
        raise _refuse("a match that names no candidate:", match)
    failures = _strings(row["failures"], "failures")
    if len(failures) != (len(request.expects) if match is None else match):
        raise _refuse("failures that do not end where the match is:", value)
    return ShapedText(request, names, clusters, tuple(positions), junctions, match, failures)


def _facts(value: object) -> GlyphFacts:
    entry = _object(value, FACTS_KEYS, "glyph facts")
    traits = _strings(entry["traits"], "traits")
    if list(traits) != sorted(set(traits)):
        raise _refuse("traits that are not sorted and distinct:", value)
    return GlyphFacts(
        traits=frozenset(traits),
        bitmap=_optional(entry["bitmap"], "bitmap"),
        isolated=_boolean(entry["isolated"], "isolated flag"),
    )


def check_texts(
    font: Path,
    requests: Sequence[TextRequest],
    *,
    glyph_facts: Path | None = None,
    glyphs_only: bool = False,
) -> TextAnswer:
    """Shape each request's text in `font` with `ams sweep check-texts`, its joins read from its `curs` lookups unless `glyphs_only`, its traits, bitmaps and isolated glyphs from the sidecar `glyph_facts`, and check each request that gives candidates against them in order. An empty `requests` returns an empty answer without running the binary. Raises `ValueError` for a request the request line cannot carry (`_request_line`), `ams_program.RunError` for a failed run (a candidate the grammar refuses or whose check stops short, among others), and `PinAnswerError` for an answer the decoder refuses."""
    payload = "".join(_request_line(request) + "\n" for request in requests).encode()
    if not requests:
        return TextAnswer((), {})
    ams_program.ensure_built()
    arguments = ["check-texts", str(font), "-", f"--glyph-names={GLYPH_NAMES}"]
    if glyph_facts is not None:
        arguments.append(f"--glyph-facts={glyph_facts}")
    if glyphs_only:
        arguments.append("--glyphs-only")
    document = _object(
        _one_line(sweep_binary.run(arguments, payload), "check-texts"),
        ("format", "texts", "glyphs"),
        "an answer",
    )
    if document["format"] != TEXT_ANSWER_FORMAT:
        raise _refuse(f"a document other than {TEXT_ANSWER_FORMAT}:", document["format"])
    rows = document["texts"]
    if not isinstance(rows, list) or len(rows) != len(requests):
        raise _refuse(f"other than {len(requests)} texts:", rows)
    texts = tuple(_shaped_text(request, row, glyphs_only) for request, row in zip(requests, rows))
    order = list(dict.fromkeys(name for text in texts for name in text.names))
    table = document["glyphs"]
    if not isinstance(table, dict) or list(table) != order:
        raise _refuse("a glyph table other than the texts' glyphs in the order they first appear:", table)
    glyphs: dict[str, ShapedGlyph] = {}
    outlines = 0
    for name, value in table.items():
        entry = _object(value, GLYPH_KEYS, "a glyph")
        if (entry["facts"] is None) != (glyph_facts is None):
            raise _refuse("facts where no sidecar was given, or none where one was:", value)
        outline = _count(entry["outline"], "outline number", 0)
        if outline > outlines:
            raise _refuse("an outline numbered out of the table's order:", value)
        outlines = max(outlines, outline + 1)
        glyphs[name] = ShapedGlyph(
            name=name,
            parse=_glyph_name(name, entry["name"]),
            facts=None if entry["facts"] is None else _facts(entry["facts"]),
            outline=outline,
        )
    return TextAnswer(texts, glyphs)


@dataclass(frozen=True)
class TextChecker:
    """One font as `check_texts` reads it: its path, the glyph-facts sidecar beside it when there is one, and whether it is held to glyph identity."""

    font: Path
    glyph_facts: Path | None = None
    glyphs_only: bool = False

    def check(self, requests: Sequence[TextRequest]) -> TextAnswer:
        return check_texts(self.font, requests, glyph_facts=self.glyph_facts, glyphs_only=self.glyphs_only)

    def assert_expect_any(self, text: str, expects: Sequence[str], features: Sequence[str] = ()) -> None:
        """Pass when any of `expects` matches the shaping of `text` with `features` on, as one Senior run, trying them in order. Raises `AssertionError` with `ShapedText.any_of_failure`'s message, every attempt listed, when none does, and `ValueError` for no candidates."""
        if not expects:
            raise ValueError(f"the any-of check of {text!r} takes at least one candidate")
        (shaped,) = self.check([TextRequest(text, tuple(features), True, tuple(expects))]).texts
        failure = shaped.any_of_failure()
        if failure is not None:
            raise AssertionError(failure)
