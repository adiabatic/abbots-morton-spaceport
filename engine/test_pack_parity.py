"""The build crate's dispatch of the settlement lookup held to `pack_gsub.py`'s on generated rule sets, through `engine/tools/pack_parity.py`: a few seeds of the campaign that module's command runs, a case both compilers refuse, and the comparison held to catch a lookup packed otherwise. The compiler's cutover deletes this test with the harness."""

import re

import pytest

from engine.pipeline import pack_gsub
from engine.tools import compile_parity, pack_parity


def test_a_case_is_its_seed_and_repeats_no_rule():
    """The same seed writes the same feature code, with more families than the dispatch's minimum, and no rule of a family repeats an earlier rule's input and context, which the two compilers would hand their packers differently."""
    text = pack_parity.feature_text(7)
    assert text == pack_parity.feature_text(7) != pack_parity.feature_text(8)
    settle = text.split("lookup qs_settle useExtension {\n", 1)[1].split("} qs_settle;", 1)[0]
    families = settle.split("    subtable;\n")
    assert len(families) > pack_gsub.MIN_SUBTABLES
    for family in families:
        seen: set[tuple[str, str]] = set()
        for line in family.splitlines():
            before, marked, after = re.fullmatch(
                r"    sub (.*?)(\[[^\]]*\]|\S+)' lookup \S+?( .*)?;", line
            ).groups()  # pyright: ignore[reportOptionalMemberAccess]
            for glyph in marked.strip("[]").split():
                assert (glyph, f"{before}|{after}") not in seen, line
                seen.add((glyph, f"{before}|{after}"))


@pytest.mark.parametrize("seed", [1, 3])
def test_the_crate_dispatches_a_generated_lookup_as_the_python_packer_does(seed, tmp_path):
    """Each lookup of the two fonts parses to the same subtables in the same order, with the same Coverage and ClassDef formats in the chained-context ones, and differs nowhere but where the compiler intends. Seed 3, the smaller case, is also packed again with the Python packer's decisions counted: it reaches every branch but the byte cap, which the campaign's larger cases reach."""
    problems, counts = pack_parity.run_case(seed, tmp_path, count_branches=seed == 3)
    assert problems == []
    if seed == 3:
        assert counts["dispatched"] == 1
        for branch in ("joined", "started", "slack", "cut", "kept", "zwnj_first", "bare"):
            assert counts[branch] > 0, (branch, counts)


def test_a_group_past_one_subtable_is_refused_by_both_compilers(tmp_path):
    """Seed 66 holds a rule whose own pieces, alone in a group that no cap bounds, pass what one subtable holds: the Python compile raises `GroupTooLargeError`, and the crate refuses it naming the same lookup and subtable, with its rule sets' offsets counted beside the rules, and writes no font."""
    problems, counts = pack_parity.run_case(66, tmp_path)
    assert problems == []
    assert counts == {"both refuse": 1}
    assert not (tmp_path / "Crate.otf").exists()


def test_the_comparison_catches_a_lookup_packed_otherwise(tmp_path):
    """The Python compile's font against the same font compiled without the dispatch is a difference in the settlement lookup, so the comparison the campaign rests on reads the lookups it compares."""
    text = pack_parity.feature_text(5)
    packed, unpacked = tmp_path / "Packed.otf", tmp_path / "Unpacked.otf"
    answer = pack_parity.python_font(text, packed)
    pack_parity.unpacked_font(text, unpacked)
    assert len(answer["dispatched_lookups"]) == 1
    differences = compile_parity.compare(packed, unpacked).differences
    assert any(line.startswith("GSUB lookups: ") for line in differences), differences
