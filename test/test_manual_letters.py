"""The Manual letter survey's word lists (`reference/manual-letters/words/`) pass `uv run tools/manual_letters.py check`: no structural fault, and no word left without a position or a note saying why it has none."""

from tools import manual_letters_words as words


def test_the_word_lists_hold_no_structural_fault():
    assert words.check(words.all_pages()) == []


def test_every_word_has_a_position_or_a_note_saying_why_it_has_none():
    assert words.unplaced(words.all_pages()) == []
