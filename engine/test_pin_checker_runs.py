"""Tests that run the pin checker's binary through `engine/tools/pins_exec.py`: the pins the collector finds on each live pin page against a plain count of the pages' expect attributes, the default pages against `pins_exec.PIN_PAGES`, and the any-of check against the mini bundle's Senior. Each test hands the binary copies it makes of the files it reads, so those files are among the inputs the test reads."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from engine.tools import pins_exec

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
# What the plain count leaves out of a page, as the pin checker's scanner skips it: a comment, and a script's or a style's content.
SKIPPED = re.compile(r"<!--.*?-->|<script\b.*?</script>|<style\b.*?</style>", re.S | re.I)
# A start tag of an element the collector reads a pin from.
COLLECTIBLE = re.compile(r"<(?:td|span|dd)\b([^>]*)>")
# An expect attribute whose value holds more than whitespace.
EXPECT = re.compile(r'\sdata-expect(?:-noncanonically)?="\s*[^"\s]')


def _copy_pages(root: Path) -> None:
    for page in pins_exec.PIN_PAGES:
        (root / page).parent.mkdir(parents=True, exist_ok=True)
        (root / page).write_bytes((REPO_ROOT / page).read_bytes())


def test_each_pin_page_holds_as_many_pins_as_expect_attributes(tmp_path):
    """Every collectible element with a non-empty expect attribute on a live pin page is a pin the collector finds, counted by a plain text search that reads the pages without the pin checker's scanner, so a pin the scanner drops fails here. No live pin sits inside another, which the collector reads as part of the outer pin's text."""
    _copy_pages(tmp_path)
    found: dict[str, int] = {}
    for pin in pins_exec.check_pins(tmp_path):
        found[pin.page] = found.get(pin.page, 0) + 1
    counted = {}
    for page in pins_exec.PIN_PAGES:
        text = SKIPPED.sub("", (tmp_path / page).read_text(encoding="utf-8"))
        counted[page] = sum(1 for attributes in COLLECTIBLE.findall(text) if EXPECT.search(attributes))
    assert found == counted
    assert all(counted.values())


def test_the_binary_checks_the_pin_pages_pins_exec_names_by_default(tmp_path):
    """`check_pins` given no pages reads the pin checker's own `PIN_PAGES`, which must be `pins_exec.PIN_PAGES` in order, the pages the root conftest collects: a page in one list and not the other fails, the pin checker's missing page as a run that does not read."""
    for number, page in enumerate(pins_exec.PIN_PAGES, start=1):
        (tmp_path / page).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / page).write_text(f'<span data-expect="·Pea">{chr(0xE650) * number}</span>\n')
    assert [pin.page for pin in pins_exec.check_pins(tmp_path)] == list(pins_exec.PIN_PAGES)


def test_the_any_of_check_passes_on_any_candidate_and_lists_every_attempt(tmp_path):
    """The any-of check passes when a later candidate matches, and when none does it raises one message that lists each candidate with the checker's failure for it, in order."""
    font = tmp_path / MINI_FONT.name
    font.write_bytes(MINI_FONT.read_bytes())
    checker = pins_exec.TextChecker(font)
    text = "\ue652\ue67a"
    checker.assert_expect_any(text, ["·Tea | ·Utter", "·Tea ~b~ ·Utter"])
    shaped = "(shaped: ['qsTea.full.ex-y0', 'qsUtter.mono.en-y0']; junctions: ['y0'])"
    between = "between qsTea.full.ex-y0 and qsUtter.mono.en-y0, got 'y0'"
    expected = (
        "No candidate data-expect matched shaping of '\\ue652\\ue67a':\n"
        f"  '·Tea | ·Utter': [Senior-Regular.otf] No interpretation matched for run '\\ue652\\ue67a' in '·Tea | ·Utter' {shaped}.\n"
        f"  Interpretation 1: Connection 0: expected break {between}\n"
        f"  '·Tea ~x~ ·Utter': [Senior-Regular.otf] No interpretation matched for run '\\ue652\\ue67a' in '·Tea ~x~ ·Utter' {shaped}.\n"
        f"  Interpretation 1: Connection 0: expected join at y=5 {between}"
    )
    with pytest.raises(AssertionError) as raised:
        checker.assert_expect_any(text, ["·Tea | ·Utter", "·Tea ~x~ ·Utter"])
    assert str(raised.value) == expected
