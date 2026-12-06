"""Run the `data-expect` pin checker in `ams-sweep` (`engine/sweep-rs/src/check_pins.rs`) and decode its answers strictly: `check_pins` collects the pins of the pin pages and checks each against the fonts it is given, and `parse_expects` parses expect strings with the crate's grammar (`engine/sweep-rs/src/expect.rs`). On the pin pages and the fonts the crate finds the pins, the results and the messages `engine/validation`'s collector, grammar and checker give, which `engine/test_check_pins_parity.py` holds it to; elsewhere it is stricter, as its module docs say.

Each answer is one versioned JSON document on one line. The decoders refuse anything else, and the shapes the crate never writes, with `PinAnswerError`: a document of another format, an object with a key missing or extra, a value of another type, a status the pin's failures, faults and pending mark do not give, a pin with no runs or with more runs checked and skipped than it has, a parse whose connections do not sit between its tokens, an exact-glyph assertion beside other assertions, and a height connection at a height no connector names. `check_pins` refuses with `ValueError`, before it runs anything, the arguments the command line cannot carry. The binary is built and spawned through `engine/tools/sweep_binary.py`, a leaf like this module, which imports no pipeline code; `engine/test_pins_exec.py` tests the decoders and the refusals.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from engine.tools import sweep_binary

PIN_ANSWER_FORMAT = "ams-pin-answer/1"
EXPECT_ANSWER_FORMAT = "ams-expect-answer/1"
RUN_FONTS = ("senior", "junior")
# A pin's status, `PinOutcome.status`'s values and `error` for a shaping the checker refuses.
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
TOKEN_KEYS = ("base", "lig_base", "lig_mode", "variants", "neg_variants", "exact_glyph")
CONNECTION_KINDS = ("join", "break", "break_no_isolation", "height", "maybe")
# The heights a height connection asserts: `~b~`, `~x~`, `~6~` and `~t~`'s.
HEIGHTS = (0, 5, 6, 8)
LIG_MODES = (None, "maybe", "maybe_break")

Status = Literal["pass", "fail", "pending", "pending-passes", "invalid", "error"]


class PinAnswerError(sweep_binary.SweepRunError):
    """The binary answered something other than the document its subcommand writes."""


@dataclass(frozen=True)
class PinRun:
    """One run of a pin as the collector reads it: its font (`senior` or `junior`), its text, and the features its descendants turn on, in order."""

    font: str
    text: str
    features: tuple[str, ...]


@dataclass(frozen=True)
class CheckedPin:
    """One pin and what the checker found: the fields of `corpus.Pin`, its features and its runs' as tuples of the features each turns on, and `check.PinOutcome`'s, with `status` one of `STATUSES`."""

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
        """`PinOutcome.message`: the vocabulary faults, then the failures, a line each."""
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
    """`PinOutcome.status` from its failures, its faults and its pending reason."""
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
    """Collect the pins of `pages` under `root` (the crate's `PIN_PAGES` when None) and check each with `ams-sweep check-pins`, a Senior run against `senior` (its joins read from its `curs` lookups unless `glyphs_only`, its traits, bitmaps and isolated glyphs from the sidecar `glyph_facts`) and a Junior run against `junior` (glyph identity only). A run whose font is not given is skipped with `skip_reasons`' reason for that font. Returns each pin with what the checker found, in page order and document order; an empty `pages` returns no pins without running the binary. Raises `ValueError` for arguments the command line cannot carry (`_check_arguments`), `sweep_binary.SweepRunError` for a failed run, and `PinAnswerError` for an answer the decoder refuses."""
    _check_arguments(pages, senior, glyph_facts, glyphs_only, skip_reasons or {})
    if pages is not None and not pages:
        return []
    sweep_binary.ensure_built()
    arguments = ["check-pins", str(root)]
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


def _token(value: object) -> dict[str, Any]:
    token = _object(value, TOKEN_KEYS, "a token")
    _string(token["base"], "token base")
    if token["lig_base"] is not None:
        _string(token["lig_base"], "ligature partner")
    if token["lig_mode"] not in LIG_MODES or (token["lig_mode"] is not None and token["lig_base"] is None):
        raise _refuse("a ligature mode outside the grammar's:", value)
    variants = _strings(token["variants"], "variants")
    negated = _strings(token["neg_variants"], "negated variants")
    if not isinstance(token["exact_glyph"], bool):
        raise _refuse("an exact-glyph flag that is not a boolean:", value)
    if token["exact_glyph"] and (variants or negated):
        raise _refuse("an exact-glyph assertion beside other assertions, which the grammar refuses:", value)
    return token


def _connection(value: object) -> dict[str, Any]:
    connection = _object(value, ("kind", "y"), "a connection")
    kind, y = connection["kind"], connection["y"]
    height = type(y) is int and y in HEIGHTS
    if kind not in CONNECTION_KINDS or (not height if kind == "height" else y is not None):
        raise _refuse("a connection outside the grammar's:", value)
    return connection


def parse_expects(
    expressions: Sequence[str],
) -> list[tuple[list[dict[str, Any]], list[dict[str, Any]]] | str]:
    """Parse each of `expressions` with `ams-sweep parse-expect` and return, for each, its tokens and connections as `parse_expect` returns them, or the message `parse_expect` raises. Raises `sweep_binary.SweepRunError` for a failed run, and `PinAnswerError` for an answer the decoder refuses, a count of parses other than the count of expressions among them."""
    sweep_binary.ensure_built()
    payload = "".join(json.dumps(expression) + "\n" for expression in expressions).encode()
    document = _object(
        _one_line(sweep_binary.run(["parse-expect", "-"], payload), "parse-expect"),
        ("format", "parses"),
        "an answer",
    )
    if document["format"] != EXPECT_ANSWER_FORMAT:
        raise _refuse(f"a document other than {EXPECT_ANSWER_FORMAT}:", document["format"])
    parses = document["parses"]
    if not isinstance(parses, list) or len(parses) != len(expressions):
        raise _refuse(f"other than {len(expressions)} parses:", parses)
    results: list[tuple[list[dict[str, Any]], list[dict[str, Any]]] | str] = []
    for entry in parses:
        if isinstance(entry, dict) and list(entry) == ["error"]:
            results.append(_string(entry["error"], "parse error"))
            continue
        parse = _object(entry, ("tokens", "connections"), "a parse")
        if not isinstance(parse["tokens"], list) or not isinstance(parse["connections"], list):
            raise _refuse("a parse whose tokens or connections are not lists:", entry)
        tokens = [_token(token) for token in parse["tokens"]]
        connections = [_connection(connection) for connection in parse["connections"]]
        if len(connections) != max(len(tokens) - 1, 0):
            raise _refuse("a parse whose connections do not sit between its tokens:", entry)
        results.append((tokens, connections))
    return results
