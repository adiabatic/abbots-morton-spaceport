"""The rules the hand-written contract fixture is stamped by (`engine/review/fixtures/restamp.py`): the machine checks (`machine_approved`), which units take no verdict (`needs_no_verdict`), the order a corpus pages its human units in (`triage_key`), and each Quikscript code point's family (`LETTERS`), by which that order ranks a unit's group (`family_ranks`). `ams sweep review-corpus` states the same rules over every corpus it writes (`engine/sweep-blood/review_check.blood`, and `engine/sweep-blood/review_letters.blood` for the letters), and its tests hold the fixture to them."""

from __future__ import annotations

from collections.abc import Mapping

MACHINE_CHECKS = ("ink_identical", "picture_identical")

LETTERS: dict[int, str] = {
    0xE650: "qsPea",
    0xE651: "qsBay",
    0xE652: "qsTea",
    0xE653: "qsDay",
    0xE654: "qsKey",
    0xE655: "qsGay",
    0xE656: "qsThaw",
    0xE657: "qsThey",
    0xE658: "qsFee",
    0xE659: "qsVie",
    0xE65A: "qsSee",
    0xE65B: "qsZoo",
    0xE65C: "qsShe",
    0xE65D: "qsJai",
    0xE65E: "qsCheer",
    0xE65F: "qsJay",
    0xE660: "qsYe",
    0xE661: "qsWay",
    0xE662: "qsHe",
    0xE663: "qsWhy",
    0xE664: "qsIng",
    0xE665: "qsMay",
    0xE666: "qsNo",
    0xE667: "qsLow",
    0xE668: "qsRoe",
    0xE669: "qsLoch",
    0xE66A: "qsLlan",
    0xE66B: "qsExcite",
    0xE66C: "qsExam",
    0xE670: "qsIt",
    0xE671: "qsEat",
    0xE672: "qsEt",
    0xE673: "qsEight",
    0xE674: "qsAt",
    0xE675: "qsI",
    0xE676: "qsAh",
    0xE677: "qsAwe",
    0xE678: "qsOx",
    0xE679: "qsOy",
    0xE67A: "qsUtter",
    0xE67B: "qsOut",
    0xE67C: "qsOwe",
    0xE67D: "qsFoot",
    0xE67E: "qsOoze",
}


def machine_approved(fragment) -> bool:
    """Whether a unit's JSON fragment has any machine-approval flag set. The build tries the checks in `MACHINE_CHECKS` order (picture identity only where ink identity fails), so at most one is true."""
    return any(fragment.get(check_id) is True for check_id in MACHINE_CHECKS)


def needs_no_verdict(fragment) -> bool:
    """Whether a unit's JSON fragment takes no verdict: it is machine-approved, or its class takes none (`no_verdict`). Such a unit is outside the manifest's triage index, so it is never paged to a human; `needsNoVerdict` in engine/review/static/render.js is the app's form of the rule."""
    return machine_approved(fragment) or fragment.get("no_verdict") is True


def parse_codepoints(codepoints: str) -> tuple[int, ...]:
    return tuple(int(part, 16) for part in codepoints.split(":"))


def family_ranks(family_of: Mapping[int, str]) -> dict[str, int]:
    """Map each family name to its code point, the key a group's two families sort by."""
    return {name: value for value, name in family_of.items()}


def triage_key(
    class_index: int,
    group: str,
    codepoint_values: tuple[int, ...],
    unit_id: str,
    family_rank: Mapping[str, int],
) -> tuple:
    """The sort key for the order a corpus pages its human units in (the manifest's `human_unit_ids`): the class's index in the manifest's class list, the group's families by code point, the window's length and codepoints, and last the unit's id. The id breaks ties between sibling units of one window by content. Every term depends only on the unit and its class, so the same units sort the same way on every corpus. `TriageKey` in `engine/sweep-blood/review_check.blood` is the build's form of it, which the contract check holds every manifest's index to."""
    return (
        class_index,
        tuple(family_rank.get(name, 10**6) for name in group.split(":")),
        len(codepoint_values),
        codepoint_values,
        unit_id,
    )
