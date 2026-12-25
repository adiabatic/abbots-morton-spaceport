"""The pin gate: checks every `data-expect` pin of the pin pages against the built font through the checker the font suite uses (`pins_exec.check_pins`, one run of `ams-sweep check-pins` over the pages the sweep package's `PIN_PAGES` names), and reports each failure.

The pages are the repository's transcription of what The Manual requires letters to look like (`site/the-manual.html`, and `site/index.html`, which quotes it). The root conftest checks the same pins against the fonts it publishes under `site/` through the same call, so the suite and this gate agree on every pin they both check. `run_build` fails the build on any failure, when no pin is in scope, or when a pin in scope was not checked (`run_build_gates.manual_pin_gate_failure`). There is no waiver list. A failure means either the rune data breaks a requirement (fix the runes) or the pin mistranscribes it (fix the pin).

A pin the engine disagrees with pending the author's ruling carries `pins_exec.PENDING_ATTRIBUTE`. The gate counts such a pin in its summary and does not fail on it, whether it fails as expected or passes; the suite fails on a pending pin that passes, so the mark cannot go stale. A pin the vocabulary or the grammar rejects (status `invalid`: a modifier outside the vocabulary, a token that does not fit a run) fails the gate whether or not it is pending, and so does a pin whose shaping the checker refuses (status `error`), which the summary counts among the page's failures. A pin none of whose runs the gate checks is left out of scope without its status counted: one whose runs are all Junior runs, and one whose expect string does not fit its text, which the checker finds before it checks any run; the font suite still fails the second as `invalid`.

The build's skip key holds neither pin page, so an edit to a pin plans no build and no gates-only rerun, and the summary (`manual_pins_summary.json`) is as of the last build. `make test`, whose key holds the pages, checks the edited pin, and the pages' own attributes are the authority on which pins are pending.

What the gate leaves out, each counted in the summary with its reason (`skipped`):

- A Junior run (`force-junior`): the build compiles Senior only, and the suite checks Junior runs against the built Junior.
- A pin with a Quikscript letter the spec's alphabet leaves out, which only the alphabet switch (`spec_load.RUNES_ENV`) does. Such pins are counted per missing letter (`blocked_by`, `sole_blocker`), so a narrowed build's summary shows which letters keep which pins out.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from engine.pipeline import glyph_facts
from engine.pipeline.labels import spec_alphabet
from engine.pipeline.model import ResolvedSpec
from engine.tools import pins_exec

REPO_ROOT = Path(__file__).resolve().parents[2]
PS_NAMES_PATH = REPO_ROOT / "postscript_glyph_names.yaml"
QUIKSCRIPT_CODEPOINTS = range(0xE650, 0xE680)
JUNIOR_SKIP_REASON = "the build compiles Senior only; make test checks Junior runs against the built Junior"


@dataclass
class PageCounts:
    pins: int = 0
    checked: int = 0
    passed: int = 0
    failed: int = 0
    pending: int = 0
    pending_passing: int = 0
    invalid: int = 0
    blocked: int = 0
    junior_runs_skipped: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(vars(self))


@dataclass
class ManualPinReport:
    pins_in_scope: int = 0
    replayed: int = 0
    pages: dict[str, PageCounts] = field(default_factory=dict)
    disagreements: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    pending_passing: list[str] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    blocked_by: Counter = field(default_factory=Counter)
    sole_blocker: Counter = field(default_factory=Counter)

    @property
    def passed(self) -> bool:
        return not self.disagreements


def spec_codepoints(spec: ResolvedSpec) -> frozenset[int]:
    """Return the code points of the spec's alphabet (`labels.spec_alphabet`): its letters' and its boundary tokens'."""
    return frozenset(ord(ch) for ch in spec_alphabet(spec))


def _codepoint_display_names() -> dict[int, str]:
    names = yaml.safe_load(PS_NAMES_PATH.read_text())
    return {cp: name for name, cp in names.items()}


def missing_letters(text: str, alphabet: frozenset[int]) -> set[int]:
    """Return the Quikscript letters of a pin's text that `alphabet` lacks. Every other character is in the font whatever the alphabet."""
    return {ord(ch) for ch in text if ord(ch) in QUIKSCRIPT_CODEPOINTS and ord(ch) not in alphabet}


def _line(pin: pins_exec.CheckedPin, text: str) -> str:
    return f"{pin.source} {pin.expect!r}: {text}"


def run_gate(font_path: Path, spec: ResolvedSpec, root: Path = REPO_ROOT) -> ManualPinReport:
    """Check every pin of the pin pages under `root` against the font at `font_path` and the glyph-facts sidecar beside it (`glyph_facts.FILE_NAME`), every Junior run skipped for `JUNIOR_SKIP_REASON`, in one run of the checker, and count what the module docstring lists. A pin whose shaping the checker refuses (`error`) is a disagreement, pending or not, and has no checked or skipped run to count."""
    report = ManualPinReport()
    alphabet = spec_codepoints(spec)
    checked = pins_exec.check_pins(
        root,
        senior=font_path,
        glyph_facts=font_path.parent / glyph_facts.FILE_NAME,
        skip_reasons={"junior": JUNIOR_SKIP_REASON},
    )
    for pin in checked:
        counts = report.pages.setdefault(pin.page, PageCounts())
        counts.pins += 1
        missing = missing_letters(pin.text, alphabet)
        if missing:
            counts.blocked += 1
            report.skipped["pins with a letter the alphabet switch leaves out"] += 1
            report.blocked_by.update(missing)
            if len(missing) == 1:
                report.sole_blocker.update(missing)
            continue
        counts.junior_runs_skipped += len(pin.skipped_runs)
        if pin.skipped_runs:
            report.skipped[f"Junior runs: {JUNIOR_SKIP_REASON}"] += len(pin.skipped_runs)
        if pin.checked_runs == 0 and pin.status != "error":
            continue
        counts.checked += 1
        report.pins_in_scope += 1
        report.replayed += 1
        status = pin.status
        if status == "pass":
            counts.passed += 1
        elif status in ("fail", "error"):
            counts.failed += 1
            report.disagreements.append(_line(pin, pin.message()))
        elif status == "invalid":
            counts.invalid += 1
            report.disagreements.append(_line(pin, pin.message()))
        elif status == "pending":
            counts.pending += 1
            report.pending.append(_line(pin, f"pending ({pin.pending})"))
        elif status == "pending-passes":
            counts.pending_passing += 1
            report.pending_passing.append(
                _line(pin, f"passes, but carries {pins_exec.PENDING_ATTRIBUTE}={pin.pending!r}")
            )
        else:
            raise ValueError(
                f"{pin.source}: the checker answered a status the gate does not count: {status!r}"
            )
    return report


def summarize(report: ManualPinReport, blocker_limit: int = 10) -> dict:
    names = _codepoint_display_names()
    blockers = [
        {
            "codepoint": f"U+{cp:04X}",
            "letter": names.get(cp, "?"),
            "blocks": count,
            "sole_blocker_of": report.sole_blocker.get(cp, 0),
        }
        for cp, count in report.blocked_by.most_common(blocker_limit)
    ]
    return {
        "pins_in_scope": report.pins_in_scope,
        "replayed": report.replayed,
        "pages": {page: counts.as_dict() for page, counts in report.pages.items()},
        "skipped": dict(sorted(report.skipped.items())),
        "disagreements": list(report.disagreements),
        "pending": list(report.pending),
        "pending_passing": list(report.pending_passing),
        "top_blocking_letters": blockers,
        "pass": report.passed,
    }
