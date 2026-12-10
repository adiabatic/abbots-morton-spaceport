"""Tests for what `engine/review/tablediff.py` holds beside the row diff's entries: the settled configurations the diff reads, a table opened gzipped or plain, the outcomes a snapshot's settlement table reads as, and a key's label. The diff itself is the sweep crate's (`engine/sweep-rs/src/table_diff.rs`), whose own tests pin its buckets, pairing, order and refusals, and `engine/test_review_table_diff.py` runs it over the tables written inline here, which ·Pea regroups in, ·It changes, ·May leaves and ·Oy joins. `engine/test_review_diff_units.py` covers the units the corpus build makes of the rows, and `engine/test_review_snapshot.py` the snapshot."""

import gzip

from engine.pipeline import conform
from engine.review import tablediff

SETTLEMENT_OLD = """# settlement table, config default
input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance
qsIt\tqsTea.half.ex-y5\t-\t-\t-\t-\tqsIt.sole.en-y5\t-\tglyph_data/runes/qsIt.yaml:policy.extend[0]
qsMay\tqsPea.full.ex-y0\tqsIt\t-\t-\t-\tqsMay.loop.en-y0\t-\t
qsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\t-\told-pointer
qsTea\tqsOy.sole.ex-y0\t-\t-\t-\t-\tqsTea.full.en-y0\t-\t
"""

SETTLEMENT_NEW = """# settlement table, config default
input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance
qsIt\tqsTea.half.ex-y5\t-\t-\t-\t-\tqsIt.sole.en-y5.en-ext-1\t-\tglyph_data/runes/qsIt.yaml:policy.extend[0]
qsOy\t-\t-\t-\t-\t-\tqsOy.sole\t-\t
qsPea\tspace\t-\t-\t-\t-\tqsPea.full\t-\tnew-pointer
qsPea\tuni200C\t-\t-\t-\t-\tqsPea.full.locked\t-\tnew-pointer
qsTea\tqsOy.sole.ex-y0\t-\t-\t-\t-\tqsTea.full.en-y0\t-\t
"""

JOINS_OLD = """# join table, config default
left\tright\tjunction\textension
qsIt.sole\tqsIt.sole\tbreak\t0
qsTea.half.ex-y5\tqsIt.sole.en-y5\ty5\t0
"""

JOINS_NEW = """# join table, config default
left\tright\tjunction\textension
qsIt.sole\tqsIt.sole\tbreak\t0
qsTea.half.ex-y5\tqsIt.sole.en-y5\ty5\t1
qsOy.sole.ex-y0\tqsTea.full.en-y0\ty0\t0
"""


def test_a_gzipped_table_opens_as_the_plain_one_and_its_outcomes_read_in_rule_order(tmp_path):
    """A snapshot holds its tables gzipped and a build writes them plain; `open_table` reads both as the same text, and `load_outcomes` reads each rule's outcome from either, in rule order, past the comment and the column line."""
    plain = tmp_path / "settlement-default.tsv"
    plain.write_text(SETTLEMENT_NEW)
    packed = tmp_path / "settlement-default.tsv.gz"
    packed.write_bytes(gzip.compress(SETTLEMENT_NEW.encode(), mtime=0))
    with tablediff.open_table(packed) as left, tablediff.open_table(plain) as right:
        assert left.read() == right.read() == SETTLEMENT_NEW
    outcomes = [
        "qsIt.sole.en-y5.en-ext-1",
        "qsOy.sole",
        "qsPea.full",
        "qsPea.full.locked",
        "qsTea.full.en-y0",
    ]
    assert tablediff.load_outcomes(packed) == tablediff.load_outcomes(plain) == outcomes


def test_a_key_labels_its_slots_in_byte_order_and_each_deep_slot_only_when_set():
    key = tablediff.SettlementKey(
        "default", "qsPea", frozenset({"uni200C", "space"}), None, frozenset({"qsIt"})
    )
    assert key.label() == "qsPea / space uni200C / - / qsIt"
    deep = tablediff.SettlementKey("default", "qsPea", None, None, None, None, frozenset({"qsLow"}))
    assert deep.label() == "qsPea / - / - / - / qsLow"
    assert tablediff.JoinKey("default", "qsIt.sole", "qsTea.full").label() == "qsIt.sole + qsTea.full"


def test_the_settled_configurations_match_the_builds():
    """The review package cannot import `conform`, so `tablediff.SETTLED_CONFIGS` restates the build's settled configurations; this ties the two lists together."""
    assert tablediff.SETTLED_CONFIGS == conform.SETTLEMENT_CONFIGS
