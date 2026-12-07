"""Regression checks on the Senior's shaping that no `data-expect` pin and no any-of check in test/test_any_of_expectations.py states: pairs the runes keep apart in every context, joins that hold in every context, and stylistic-set behavior. Most sweeps shape the letters with one symbol of context on each side, drawn from the plain Quikscript letters, a space and a ZWNJ; every check shapes through the pin checker's text check (`pins_exec.check_texts`, which runs `engine/sweep-rs/src/check_texts.rs`), one run of it a sweep, which reads joins from the font's `curs` lookups and glyph facts from the sidecar. The root conftest publishes the fonts into site/ at the start of the session (`senior_checker`)."""

from collections.abc import Callable, Iterator, Sequence
from functools import cache

import pytest
from fontTools.ttLib import TTFont

from engine.tools import pins_exec
from engine.tools.pins_exec import GlyphName, ShapedGlyph, ShapedText, TextAnswer, TextChecker, TextRequest

ZWNJ = "‌"
_CHARS = pins_exec.glyph_characters()
_LETTERS = tuple(
    sorted(
        name
        for name in _CHARS
        if name.startswith("qs")
        and "_" not in name
        and "." not in name
        and name not in {"qsAngleParenLeft", "qsAngleParenRight"}
    )
)
# The symbols a sweep draws its context from: every plain letter, a space and a ZWNJ.
_CONTEXT = tuple(_CHARS[name] for name in _LETTERS) + (" ", ZWNJ)
_FONT: dict[str, TextChecker] = {}
# Every glyph a check has shaped, by name: its parse and its sidecar facts, which are the name's whatever answer it came in. Outline numbers are an answer's own, so a check compares them within the answer it shaped.
_GLYPHS: dict[str, ShapedGlyph] = {}


@pytest.fixture(autouse=True, scope="module")
def _senior(senior_checker: TextChecker) -> None:
    _FONT["senior"] = senior_checker


def _qs_text(*parts: str) -> str:
    """Spell family names (`qsMay`) and the two boundaries (`space`, `ZWNJ`) as text."""
    return "".join(" " if part == "space" else ZWNJ if part == "ZWNJ" else _CHARS[part] for part in parts)


def _heights(junction: str) -> set[int]:
    if not junction.startswith("y"):
        return set()
    return {int(part[1:]) for part in junction.split("+")}


def _check(requests: Sequence[TextRequest]) -> TextAnswer:
    answer = _FONT["senior"].check(requests)
    _GLYPHS.update(answer.glyphs)
    return answer


def _shape_all(texts: Sequence[str], features: Sequence[str] = ()) -> list[ShapedText]:
    """Shape every text with `features` on, in one run of the checker."""
    return list(_check([TextRequest(text, tuple(features)) for text in texts]).texts)


def _parsed(glyph: str) -> GlyphName:
    parse = _GLYPHS[glyph].parse
    if isinstance(parse, str):
        raise ValueError(parse)
    return parse


def _base(glyph: str) -> str:
    return _parsed(glyph).base


def _traits(glyph: str) -> frozenset[str]:
    facts = _GLYPHS[glyph].facts
    return facts.traits if facts is not None else frozenset()


def _describe(result: ShapedText) -> str:
    return f"{result.request.text!r}: {list(result.names)} {list(result.junctions)}"


def _texts(
    core: str, before: Sequence[str] = ("", *_CONTEXT), after: Sequence[str] = ("", *_CONTEXT)
) -> Iterator[str]:
    for left in before:
        for right in after:
            yield left + core + right


def _sweep_pair(
    left: str,
    right: str,
    check: Callable[[str, int, ShapedText], str | None],
    **contexts: Sequence[str],
) -> list[str]:
    """Shape `left` `right` in every context and return a failure for each place the two letters meet where `check` returns one."""
    pair = _CHARS[left] + _CHARS[right]
    failures: list[str] = []
    for result in _shape_all(list(_texts(pair, **contexts))):
        text = result.request.text
        for k in range(len(text) - 1):
            if text[k] == pair[0] and text[k + 1] == pair[1]:
                error = check(text, k, result)
                if error:
                    failures.append(f"{error}: {_describe(result)}")
    return failures


def _label(name: str) -> str:
    return "·-ing" if name == "qsIng" else f"·{name[2:]}"


@cache
def _glyph_bases() -> frozenset[str]:
    return frozenset(name.split(".")[0] for name in TTFont(str(_FONT["senior"].font)).getGlyphOrder())


def _ligates(left: str, right: str) -> bool:
    """Whether the font has a ligature of `left` then `right`, read from its glyph names."""
    return f"{left}_{right}" in _glyph_bases()


def _either(left: str, right: str, ligated: str, apart: str) -> str:
    """The expect for text where `left` and `right` may form a ligature (`+?`), or the one for text where they cannot."""
    return ligated if _ligates(left, right) else apart


def _assert_none(failures: list[str]) -> None:
    assert not failures, f"{len(failures)} failures:\n" + "\n".join(failures[:20])


def _expect_failures(cases: Sequence[tuple[str, str]]) -> list[str]:
    """Check each text against its one expect string, in one run of the checker, and return, for each that fails, the expect string and the first line of the any-of check's attempts."""
    answer = _check([TextRequest(text, expects=(expect,)) for text, expect in cases])
    failures = []
    for (_text, expect), result in zip(cases, answer.texts):
        failure = result.any_of_failure()
        if failure is not None:
            failures.append(f"{expect!r}: {failure.splitlines()[1]}")
    return failures


_NEVER_JOINING_PAIRS = (
    ("qsPea", "qsOwe"),
    ("qsTea", "qsThaw"),
    ("qsTea", "qsCheer"),
    ("qsTea", "qsExcite"),
    ("qsTea", "qsExam"),
    ("qsTea", "qsOwe"),
    ("qsGay", "qsExcite"),
    ("qsThey", "qsJay"),
    ("qsShe", "qsThaw"),
    ("qsJay", "qsHe"),
    ("qsYe", "qsOwe"),
    ("qsWay", "qsTea"),
    ("qsWay", "qsThaw"),
    ("qsWay", "qsVie"),
    ("qsWay", "qsSee"),
    ("qsHe", "qsOwe"),
    ("qsWhy", "qsTea"),
    ("qsWhy", "qsThaw"),
    ("qsWhy", "qsVie"),
    ("qsWhy", "qsSee"),
    ("qsExam", "qsTea"),
    ("qsIt", "qsExam"),
    ("qsIt", "qsIt"),
    ("qsEat", "qsYe"),
    ("qsOwe", "qsTea"),
    ("qsOwe", "qsDay"),
)


@pytest.mark.parametrize(("left", "right"), _NEVER_JOINING_PAIRS, ids=lambda name: name[2:])
def test_pair_never_joins_in_any_context(left: str, right: str):
    """The two letters never join, whatever letter, space or ZWNJ stands on either side of them."""
    _assert_none(
        _sweep_pair(
            left,
            right,
            lambda text, k, result: result.junctions[k] if _heights(result.junctions[k]) else None,
        )
    )


@pytest.mark.parametrize(
    ("left", "right", "height"),
    [("qsIt", "qsDay", 5), ("qsYe", "qsIt", 0)],
    ids=["it-day-xheight", "ye-it-baseline"],
)
def test_pair_never_joins_at_one_height_in_any_context(left: str, right: str, height: int):
    """The two letters never join at this height, whatever stands on either side of them."""
    _assert_none(
        _sweep_pair(
            left,
            right,
            lambda text, k, result: result.junctions[k] if height in _heights(result.junctions[k]) else None,
        )
    )


@pytest.mark.parametrize("left", ["qsMay", "qsNo", "qsFoot"], ids=lambda name: name[2:])
def test_may_no_and_foot_never_join_they_utter(left: str):
    """·May, ·No and ·Foot never join a following ·They+Utter, whatever letter stands on either side."""
    plain = ("", *(_CHARS[name] for name in _LETTERS))
    cases = [
        (len(outer_left), outer_left + _qs_text(left, "qsThey", "qsUtter") + outer_right)
        for outer_left in plain
        for outer_right in plain
    ]
    failures = []
    for (k, _text), result in zip(cases, _shape_all([text for _k, text in cases])):
        if _base(result.right_glyph(k + 1)) != "qsThey_qsUtter":
            continue
        if _heights(result.junctions[k]):
            failures.append(_describe(result))
    _assert_none(failures)


def test_nothing_joins_at_before_may():
    """No letter joins an ·At that a ·May follows."""
    failures = []
    for result in _shape_all([_qs_text(name, "qsAt", "qsMay") for name in _LETTERS]):
        if _heights(result.junctions[0]):
            failures.append(_describe(result))
    _assert_none(failures)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("qsJay", "qsYe"),
        ("qsJai", "qsYe"),
        ("qsYe", "qsI"),
        ("qsIt", "qsCheer"),
        ("qsIt", "qsJai"),
        ("qsIt", "qsI"),
        ("qsIt", "qsOwe"),
    ],
    ids=lambda name: name[2:],
)
def test_joined_pair_is_one_pixel_longer(left: str, right: str):
    """Wherever the two letters join, the join carries one pixel of extension between them, whatever stands on either side."""

    def check(text: str, k: int, result: ShapedText) -> str | None:
        if not _heights(result.junctions[k]):
            return None
        pixels = sum(
            int(part.rsplit("-", 1)[1])
            for part in _parsed(result.left_glyph(k)).adjustments
            if part.startswith("ex-ext-")
        )
        pixels += sum(
            int(part.rsplit("-", 1)[1])
            for part in _parsed(result.right_glyph(k + 1)).adjustments
            if part.startswith("en-ext-")
        )
        return None if pixels == 1 else f"{pixels} pixels of extension"

    _assert_none(_sweep_pair(left, right, check))


def test_it_joins_half_day_at_the_baseline():
    """·It joins a following ·Day only through the half ·Day at the baseline, and always does so when nothing joins ·It at the baseline from the left."""

    def check(text: str, k: int, result: ShapedText) -> str | None:
        it, day = result.left_glyph(k), result.right_glyph(k + 1)
        if _base(it) != "qsIt" or _base(day) != "qsDay":
            return None
        joined = _heights(result.junctions[k])
        if joined and (joined != {0} or "half" not in _traits(day)):
            return "joined other than to the half ·Day at the baseline"
        if not joined and not (k > 0 and 0 in _heights(result.junctions[k - 1])):
            return "unjoined though ·It is free at the baseline"
        return None

    _assert_none(_sweep_pair("qsIt", "qsDay", check))


def test_utter_joins_gay_at_the_height_its_stance_leaves_from():
    """·Utter, alone or ending a ligature, always joins a following ·Gay: at the baseline from the alternate ·Utter and at the x-height otherwise."""

    def check(text: str, k: int, result: ShapedText) -> str | None:
        utter, gay = result.left_glyph(k), result.right_glyph(k + 1)
        if not (_base(utter) == "qsUtter" or _base(utter).endswith("_qsUtter")) or _base(gay) != "qsGay":
            return "·Utter or ·Gay is inside another ligature"
        height = 0 if "alt" in _traits(utter) else 5
        return None if height in _heights(result.junctions[k]) else f"expected a join at y{height}"

    _assert_none(_sweep_pair("qsUtter", "qsGay", check))


def test_middle_pea_joins_left_at_the_xheight_only_after_may_and_utter():
    """Where ·Pea joins the next letter at the x-height, it also joins the letter before at the x-height exactly when that letter is ·May or ·Utter."""
    failures, seen = [], set()
    cases = [(left, _qs_text(left, "qsPea", right)) for left in _LETTERS for right in _LETTERS]
    for (left, _text), result in zip(cases, _shape_all([text for _left, text in cases])):
        junctions = result.junctions
        if 5 not in _heights(junctions[1]) or "lig" in junctions:
            continue
        joined_left = 5 in _heights(junctions[0])
        if left in ("qsMay", "qsUtter"):
            seen.add(left)
        if joined_left != (left in ("qsMay", "qsUtter")):
            failures.append(_describe(result))
    assert seen == {"qsMay", "qsUtter"}
    _assert_none(failures)


def test_baseline_join_into_no_takes_the_alternate_no():
    """A letter that joins ·No at the baseline always meets the alternate ·No."""
    failures = []
    texts = [_qs_text(left, "qsNo", right) for left in _LETTERS for right in _LETTERS]
    for result in _shape_all(texts):
        no = result.right_glyph(1)
        if _base(no) == "qsNo" and 0 in _heights(result.junctions[0]) and "alt" not in _traits(no):
            failures.append(_describe(result))
    _assert_none(failures)


# The letters before which ·Way and ·Why keep their full stance.
_FULL_BEFORE = {
    "qsWay": (
        "qsDay",
        "qsEat",
        "qsExcite",
        "qsIt",
        "qsNo",
        "qsOoze",
        "qsPea",
        "qsSee",
        "qsTea",
        "qsThaw",
        "qsUtter",
        "qsVie",
        "qsYe",
        "qsZoo",
    ),
    "qsWhy": (
        "qsAh",
        "qsAt",
        "qsEat",
        "qsExam",
        "qsExcite",
        "qsI",
        "qsIng",
        "qsIt",
        "qsLow",
        "qsMay",
        "qsOoze",
        "qsOut",
        "qsOwe",
        "qsSee",
        "qsTea",
        "qsThaw",
        "qsUtter",
        "qsVie",
    ),
}


@pytest.mark.parametrize("left", ["qsWay", "qsWhy"], ids=lambda name: name[2:])
def test_way_and_why_stay_full_before_letters_their_half_does_not_reach(left: str):
    """·Way and ·Why draw their full stance before each of these letters, whatever letter stands on either side."""
    plain = ("", *(_CHARS[name] for name in _LETTERS))

    def check(text: str, k: int, result: ShapedText) -> str | None:
        glyph = result.left_glyph(k)
        return "half" if _base(glyph) == left and "half" in _traits(glyph) else None

    failures = []
    for right in _FULL_BEFORE[left]:
        failures += _sweep_pair(left, right, check, before=plain, after=plain)
    _assert_none(failures)


@pytest.mark.parametrize("left", ["qsWay", "qsWhy"], ids=lambda name: name[2:])
def test_half_way_and_why_never_meet_the_alternate_utter(left: str):
    """A half ·Way or ·Why never stands right before an alternate ·Utter."""

    def check(text: str, k: int, result: ShapedText) -> str | None:
        if result.junctions[k] == "lig":
            return None
        if "half" in _traits(result.left_glyph(k)) and "alt" in _traits(result.right_glyph(k + 1)):
            return "half before alternate"
        return None

    _assert_none(_sweep_pair(left, "qsUtter", check))


@pytest.mark.parametrize(
    ("left", "right"),
    [("qsWay", "qsVie"), ("qsWay", "qsSee"), ("qsWhy", "qsVie"), ("qsWhy", "qsSee")],
    ids=lambda name: name[2:],
)
def test_vie_and_see_shape_the_same_after_way_and_why(left: str, right: str):
    """·Vie and ·See draw and sit the same after ·Way or ·Why as they do without it, before any letter or none."""
    followers = ("", *(_CHARS[name] for name in _LETTERS))
    requests = [TextRequest(_CHARS[left] + _CHARS[right] + follower, kern=False) for follower in followers]
    requests += [TextRequest(_CHARS[right] + follower, kern=False) for follower in followers]
    answer = _check(requests)
    shaped = list(answer.texts)
    failures = []
    for follower, with_left, alone in zip(followers, shaped, shaped[len(followers) :]):
        got = [
            (answer.glyphs[name].outline, pos)
            for name, cluster, pos in zip(with_left.names, with_left.clusters, with_left.positions)
            if cluster == 1
        ]
        want = [
            (answer.glyphs[name].outline, pos)
            for name, cluster, pos in zip(alone.names, alone.clusters, alone.positions)
            if cluster == 0
        ]
        if got != want:
            failures.append(f"{follower!r}: {list(with_left.names)} against {list(alone.names)}")
    _assert_none(failures)


def test_she_draws_its_isolated_shape_before_thaw():
    """·She before ·Thaw draws the shape it has standing alone, whatever stands on either side."""
    pair = _CHARS["qsShe"] + _CHARS["qsThaw"]
    answer = _check([TextRequest(_CHARS["qsShe"]), *(TextRequest(text) for text in _texts(pair))])
    alone, *swept = answer.texts
    isolated = answer.glyphs[alone.names[0]].outline
    failures = []
    for result in swept:
        text = result.request.text
        for k in range(len(text) - 1):
            if text[k] == pair[0] and text[k + 1] == pair[1]:
                if answer.glyphs[result.left_glyph(k)].outline != isolated:
                    failures.append(f"not the isolated ·She: {_describe(result)}")
    _assert_none(failures)


@pytest.mark.parametrize("center", ["qsHe", "qsYe"], ids=lambda name: name[2:])
def test_he_and_ye_join_at_the_baseline_on_one_side_at_most(center: str):
    """·He and ·Ye never join both neighbors at the baseline, and where each neighbor alone would take a baseline join, the following one gets it."""
    char = _CHARS[center]
    pairs = _shape_all(
        [_CHARS[name] + char for name in _LETTERS] + [char + _CHARS[name] for name in _LETTERS]
    )
    back = {name: 0 in _heights(result.junctions[0]) for name, result in zip(_LETTERS, pairs)}
    forward = {
        name: 0 in _heights(result.junctions[0]) for name, result in zip(_LETTERS, pairs[len(_LETTERS) :])
    }
    cases = [(left, right) for left in (None, *_LETTERS) for right in (None, *_LETTERS)]
    texts = [
        (_CHARS[left] if left else "") + char + (_CHARS[right] if right else "") for left, right in cases
    ]
    failures = []
    for (left, right), result in zip(cases, _shape_all(texts)):
        k = 1 if left else 0
        joins_back = left is not None and 0 in _heights(result.junctions[k - 1])
        joins_forward = right is not None and 0 in _heights(result.junctions[k])
        if joins_back and joins_forward:
            failures.append("both sides: " + _describe(result))
        if left and right and back[left] and forward[right] and not (joins_forward and not joins_back):
            failures.append("not the follower: " + _describe(result))
    _assert_none(failures)


@pytest.mark.parametrize(
    ("middle", "height"),
    [("qsIt", 5), ("qsIt", 0), ("qsPea", 0)],
    ids=["it-xheight", "it-baseline", "pea-baseline"],
)
def test_letter_never_joins_both_neighbors_at_one_height(middle: str, height: int):
    """The letter never joins the letters on both sides of it at this height."""
    char = _CHARS[middle]
    failures = []
    for result in _shape_all(list(_texts(char))):
        text, junctions = result.request.text, result.junctions
        for k in range(1, len(text) - 1):
            if text[k] == char and height in _heights(junctions[k - 1]) and height in _heights(junctions[k]):
                failures.append(_describe(result))
    _assert_none(failures)


_GAY_NEIGHBORS = (
    "qsPea",
    "qsBay",
    "qsTea",
    "qsDay",
    "qsKey",
    "qsFee",
    "qsVie",
    "qsSee",
    "qsZoo",
    "qsShe",
    "qsMay",
    "qsNo",
    "qsLow",
    "qsRoe",
    "qsEat",
    "qsAt",
    "qsAh",
    "qsOx",
    "qsOwe",
    "qsOoze",
)


@pytest.mark.parametrize("target", ["qsIt", "qsI", "qsExam"], ids=lambda name: name[2:])
def test_gay_joins_it_i_and_exam_at_the_baseline_one_pixel_longer(target: str):
    """After each of these letters ·Gay joins ·It, ·I or ·Exam at the baseline with its exit a pixel longer, and wherever ·Gay joins one of them before another letter it joins the same way."""
    cases = [
        (k, required, _qs_text(*parts))
        for neighbor in _GAY_NEIGHBORS
        for parts, k, required in (
            ((neighbor, "qsGay", target), 1, True),
            (("qsGay", target, neighbor), 0, False),
        )
    ]
    failures = []
    for (k, required, _text), result in zip(cases, _shape_all([text for _k, _required, text in cases])):
        if not _heights(result.junctions[k]) and not required:
            continue
        if result.junctions[k] != "y0" or "ex-ext-1" not in _parsed(result.left_glyph(k)).adjustments:
            failures.append(_describe(result))
    _assert_none(failures)


def test_unjoined_left_letter_leaves_excite_joined_to_the_right():
    """Where a letter does not join ·Excite and ·Excite joins the next letter, putting the three together keeps both."""
    excite = _CHARS["qsExcite"]
    pairs = _shape_all(
        [excite + _CHARS[name] for name in _LETTERS] + [_CHARS[name] + excite for name in _LETTERS]
    )
    joins_right = {}
    for name, result in zip(_LETTERS, pairs):
        if len(result.names) == 2 and _heights(result.junctions[0]):
            joins_right[name] = _heights(result.junctions[0])
    unjoined_left = [
        name for name, result in zip(_LETTERS, pairs[len(_LETTERS) :]) if result.junctions[0] == "break"
    ]
    cases = [(left, heights) for left in unjoined_left for _right, heights in joins_right.items()]
    texts = [_CHARS[left] + excite + _CHARS[right] for left in unjoined_left for right in joins_right]
    failures = []
    for (_left, heights), result in zip(cases, _shape_all(texts)):
        if len(result.names) != 3:
            continue
        if _heights(result.junctions[0]) or not heights <= _heights(result.junctions[1]):
            failures.append(_describe(result))
    _assert_none(failures)


def test_out_tea_never_joins_onward_unligated():
    """Before any letter, ·Out·Tea either forms ·Out+Tea or leaves ·Tea unjoined to that letter."""
    failures = []
    for result in _shape_all([_qs_text("qsOut", "qsTea", name) for name in _LETTERS]):
        if result.junctions[0] != "lig" and _heights(result.junctions[1]):
            failures.append(_describe(result))
    _assert_none(failures)


def test_et_tea_joins_left_and_breaks_before_any_letter():
    """·Et joins ·Tea at the baseline and ·Tea breaks before any letter after it but ·Oy, which shapes there as it does alone."""
    cases = [
        (_qs_text("qsEt", "qsTea", name), f"·Et ~b~ ·Tea | {_label(name)}")
        for name in _LETTERS
        if name != "qsOy"
    ]
    _assert_none(_expect_failures(cases))


def test_excite_keeps_its_tea_join_before_a_second_tea():
    """In ·Excite·Tea·Tea, ·Excite joins the first ·Tea at the baseline and the second ·Tea stands apart."""
    _FONT["senior"].assert_expect_any(_qs_text("qsExcite", "qsTea", "qsTea"), ["·Excite ~b~ ·Tea | ·Tea"])


def test_excite_lets_go_of_tea_when_tea_joins_out():
    """In ·Excite·Tea·Out, ·Tea joins ·Out at the baseline and ·Excite, unjoined, draws no exit."""
    _FONT["senior"].assert_expect_any(
        _qs_text("qsExcite", "qsTea", "qsOut"), ["·Excite.!exit | ·Tea ~b~ ·Out"]
    )


@pytest.mark.parametrize(
    ("parts", "expect"),
    [
        (("qsSee", "qsOut"), "·See ~b~ ·Out.!exit"),
        (("qsSee", "qsOut", "qsOy"), "·See ~b~ ·Out.!extended ~x~ ·Oy"),
        (("qsSee", "qsOut", "qsFee"), "·See ~b~ ·Out.ex-ext-1 ~x~ ·Fee"),
    ],
    ids=["word-end", "before-oy", "before-fee"],
)
def test_see_out_reaches_fee_a_pixel_farther(parts: tuple[str, ...], expect: str):
    """After ·See, ·Out leaves at the x-height only toward a letter that joins it there, and reaches a pixel farther toward ·Fee than toward ·Oy."""
    _FONT["senior"].assert_expect_any(_qs_text(*parts), [expect])


def test_way_does_not_join_tea_under_ss03():
    """·Way and ·Tea stay apart with ss03 on."""
    _FONT["senior"].assert_expect_any(_qs_text("qsWay", "qsTea"), ["·Way | ·Tea"], ["ss03"])


def test_et_tea_i_extends_tea_under_ss05():
    """With ss05 on, ·Tea joins ·Et and ·I at the baseline, its exit a pixel longer."""
    _FONT["senior"].assert_expect_any(
        _qs_text("qsEt", "qsTea", "qsI"), ["·Et ~b~ ·Tea.ex-ext-1 ~b~ ·I"], ["ss05"]
    )


@pytest.mark.parametrize(
    ("parts", "expect"),
    [
        (("qsOwe", "qsDay"), "·Owe ~x~ ·Day"),
        (("qsOwe", "qsDay", "qsUtter"), "·Owe ~x~ ·Day+Utter"),
        (("qsOwe", "qsDay", "qsEat"), "·Owe ~x~ ·Day+Eat"),
    ],
    ids=["day", "day-utter", "day-eat"],
)
def test_owe_joins_day_and_its_ligatures_under_ss07(parts: tuple[str, ...], expect: str):
    """With ss07 on, ·Owe joins ·Day, ·Day+Utter and ·Day+Eat at the x-height."""
    _FONT["senior"].assert_expect_any(_qs_text(*parts), [expect], ["ss07"])


def test_owe_joins_day_under_ss07_beside_any_letter():
    """With ss07 on, ·Owe joins a following ·Day, or the ligature it starts, at the x-height whatever letter comes before ·Owe or after ·Day."""
    failures = []
    owe_day = _qs_text("qsOwe", "qsDay")
    texts = [text for name in _LETTERS for text in (owe_day + _CHARS[name], _CHARS[name] + owe_day)]
    for result in _shape_all(texts, ["ss07"]):
        k = result.request.text.index(owe_day)
        if 5 not in _heights(result.junctions[k]):
            failures.append(_describe(result))
    _assert_none(failures)


def test_ss06_regaps_only_an_owe_that_joins_neither_neighbor():
    """ss06 swaps an ·Owe that joins neither neighbor for the gapped ·Owe and changes nothing else, with or without ss07."""
    owe = _CHARS["qsOwe"]
    # The contexts are nothing, a space, a ZWNJ, the namer dot and each letter.
    contexts = ("", " ", ZWNJ, "·", *(_CHARS[name] for name in _LETTERS))
    texts = [left + owe + right for left in contexts for right in contexts]
    failures = []
    for base in ((), ("ss07",)):
        plains = _shape_all(texts, base)
        regappeds = _shape_all(texts, (*base, "ss06"))
        for text, plain_result, regapped_result in zip(texts, plains, regappeds):
            plain, regapped = plain_result.names, regapped_result.names
            expected_ok = len(plain) == len(regapped)
            for before, after in zip(plain, regapped):
                glyph = _parsed(before)
                if glyph.base == "qsOwe" and glyph.entry is None and glyph.exit is None:
                    expected_ok &= _parsed(after).base == "qsOwe" and "ss06" in _parsed(after).features
                else:
                    expected_ok &= before == after
            if not expected_ok:
                failures.append(f"{list(base)} {text!r}: {list(plain)} then {list(regapped)}")
    _assert_none(failures)


# Each pair's expect alone, with a letter `L` before it, and with a letter `R` after it, where the letter may join the pair or form a ligature with its neighbor in it.
_FAMILIES: dict[str, tuple[str, str, Callable[[str], str], Callable[[str], str]]] = {
    "tea-tea": (
        "qsTea qsTea",
        "·Tea.!half ? ·Tea.!half",
        lambda L: _either(
            L, "qsTea", f"{_label(L)}+?Tea ? ·Tea.!half", f"{_label(L)} ? ·Tea.!half ? ·Tea.!half"
        ),
        lambda R: _either(
            "qsTea", R, f"·Tea.!half ? ·Tea+?{_label(R)[1:]}", f"·Tea.!half ? ·Tea ? {_label(R)}"
        ),
    ),
    "tea-cheer": (
        "qsTea qsCheer",
        "·Tea.!half | ·Cheer",
        lambda L: _either(L, "qsTea", f"{_label(L)}+?Tea | ·Cheer", f"{_label(L)} ? ·Tea | ·Cheer"),
        lambda R: f"·Tea.!half | ·Cheer ? {_label(R)}",
    ),
    "he-day": (
        "qsHe qsDay",
        "·He.!half ~b~ ·Day.half",
        lambda L: f"{_label(L)} ? ·He.!half ~b~ ·Day.half",
        lambda R: _either(
            "qsDay", R, f"·He.!half ~b~ ·Day+?{_label(R)[1:]}.half", f"·He.!half ~b~ ·Day.half ? {_label(R)}"
        ),
    ),
    "way-day": (
        "qsWay qsDay",
        "·Way.!half ~x~ ·Day.!half",
        lambda L: f"{_label(L)} ? ·Way.!half ~x~ ·Day.!half",
        lambda R: _either(
            "qsDay", R, f"·Way.!half ? ·Day+?{_label(R)[1:]}", f"·Way.!half ~x~ ·Day.!half ? {_label(R)}"
        ),
    ),
    "way-thaw": (
        "qsWay qsThaw",
        "·Way.!half | ·Thaw",
        lambda L: f"{_label(L)} ? ·Way.!half | ·Thaw",
        lambda R: f"·Way.!half | ·Thaw ? {_label(R)}",
    ),
    "owe-day": (
        "qsOwe qsDay",
        "·Owe | ·Day",
        lambda L: f"{_label(L)} ? ·Owe | ·Day",
        lambda R: _either("qsDay", R, f"·Owe | ·Day+?{_label(R)[1:]}", f"·Owe | ·Day ? {_label(R)}"),
    ),
    # ·Utter leaves at the x-height, where ·They takes it.
    "they-jay": (
        "qsThey qsJay",
        "·They | ·Jay",
        lambda L: f"{_label(L)} {'~x~' if L == 'qsUtter' else '?'} ·They | ·Jay",
        lambda R: _either("qsJay", R, f"·They | ·Jay+?{_label(R)[1:]}", f"·They | ·Jay ? {_label(R)}"),
    ),
}


@pytest.mark.parametrize("family", list(_FAMILIES))
def test_pair_keeps_its_shapes_beside_any_letter(family: str):
    """The pair keeps its stances and its join or break with any letter before or after it: never two half ·Teas in a row, ·Tea·Cheer, ·Way·Thaw, ·Owe·Day and ·They·Jay apart, ·He joined to the half ·Day at the baseline, and the full ·Way joined to the full ·Day at the x-height."""
    pair, alone, before, after = _FAMILIES[family]
    letters = pair.split()
    cases = [(_qs_text(*letters), alone)]
    cases += [(_qs_text(name, *letters), before(name)) for name in _LETTERS]
    cases += [(_qs_text(*letters, name), after(name)) for name in _LETTERS]
    _assert_none(_expect_failures(cases))
