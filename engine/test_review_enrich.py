"""Tests for the review corpus's letter table against doc/glyph-names.md and the order of the content-derived unit ids. The sweep package writes a text's letter-name notation from its own copy of the table, which the package's tests hold to the same document (`engine/sweep-blood/review_letters_tests.blood`)."""

import random
import re
from pathlib import Path

from engine.fixtures.contract_stamps import LETTERS
from engine.fixtures.unit_ids import BASE58_ALPHABET, unit_id_for

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_letter_table_matches_glyph_names_doc():
    doc = (REPO_ROOT / "doc" / "glyph-names.md").read_text(encoding="utf-8")
    rows = re.findall(r"\|\s*(·\S+)\s*\|\s*U\+([0-9A-F]{4})\s*\|\s*(qs\w+)\s*\|", doc)
    assert len(rows) == len(LETTERS)
    for _display, hex_value, family in rows:
        assert LETTERS[int(hex_value, 16)] == family


def test_a_unit_ids_string_order_is_the_integer_order_of_the_word_it_encodes():
    """`unit_ids.base58_64` writes a fixed `ID_SYMBOLS` symbols from an alphabet in ascending ASCII order, so the base58 form of a content key's first 64 bits sorts as the word does. With the constant `u-` prefix and that fixed width, the whole id string also sorts as its bytes read as a big-endian integer."""
    draws = random.Random(299)
    boundaries = {0, 1, 57, 58, 58**10 - 1, 58**10, 2**63, 2**64 - 1}
    words = sorted(boundaries | {draws.getrandbits(64) for _ in range(4096)})
    ids = [unit_id_for(f"{word:016x}" + "0" * 48) for word in words]
    assert list(BASE58_ALPHABET) == sorted(BASE58_ALPHABET)
    assert ids == sorted(ids)
    assert len(set(ids)) == len(words)
    assert len(set(len(unit_id) for unit_id in ids)) == 1
    assert [int.from_bytes(unit_id.encode(), "big") for unit_id in ids] == sorted(
        int.from_bytes(unit_id.encode(), "big") for unit_id in ids
    )
