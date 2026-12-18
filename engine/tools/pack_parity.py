"""Hold the build crate's dispatch of the settlement lookup (`engine/build-rs/src/pack_gsub.rs`) to `engine/pipeline/pack_gsub.py`'s on generated rule sets: the same feature text compiled by the Python compile (feaLib, then `pack_gsub.pack_font` with `dispatch`, then fontTools' save) and by the crate (`ams-build compile`: `fea-rs`, then the crate's dispatch, then write-fonts), and the two fonts compared through the parity harness (`compile_parity.compare`), which holds every lookup's subtables equal as fontTools parses them, in order, and every chained-context subtable's Coverage and ClassDef formats equal as the bytes give them. The dispatch is deterministic, so any difference is a defect in the port.

A case is a seed. `feature_text` writes its feature code over `GLYPHS`, a font of rune records alone: one settlement lookup of more families than `pack_gsub.MIN_SUBTABLES`, a `subtable;` between two families as the emitter writes them, so both compilers give the lookup at least that many subtables and both packers dispatch it. No rule repeats the input and context of an earlier rule of its family, as no row of the emitter does: such a rule can never match, feaLib keeps it and `fea-rs` merges it into the rule before it, so the two packers would be handed different rules. Each family's rules draw their slot sets from a small pool of its own, so they overlap without being equal, and the generator aims at the packer's branch points:

- a first lookahead slot that holds `uni200C` (a glyph's first bucket), rules with no lookahead (its last bucket), and first slots that overlap (a rule in several buckets);
- a slot short of the farthest on its side that holds `uni200C` beside glyphs other rules cut it by (a rule sent to another group) or that its own later slot holds (a rule kept whole in format 3);
- families of many rules over broad classes at several slots, which pass `pack_gsub.REFINE_SLACK`;
- a rule on several input glyphs, which the dispatch narrows to each;
- with `big`, one family of more rule bytes than `pack_gsub.GROUP_RULE_BYTES_CAP` in one bucket, which the cap splits.

`branch_counts` runs the Python packer over a case's compiled lookup with its group's `cost` and `take` counted, and says how many rules joined a group, started one, were refused by the slack, by the cap or by a cut that may not be made, and were kept whole, so a campaign's report shows the branch points it reached.

The engine suite runs a few seeds (`engine/test_pack_parity.py`); a campaign is this module's command, run by hand, one case at a time, every child that reads a font the crate wrote under the parity harness's watchdog: `uv run python -m engine.tools.pack_parity --out <dir> --seeds 0-199 --big 3`. It exits 1 on any difference. This module and its test are part of the parity harness of the compiler's layout step, which the compiler's cutover deletes.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from engine.pipeline import pack_gsub
from engine.tools import compile_parity

SIX = ("#  ", "#  ", "#  ", "###", "  #", "  #")
FAMILIES = 80
CONTEXT = 64


def _family(index: int) -> str:
    return f"qsF{index:02d}"


def _glyph_names() -> tuple[str, ...]:
    names = [f"qsC{index:02d}" for index in range(CONTEXT)]
    for family in range(FAMILIES):
        base = _family(family)
        names += [base, f"{base}.a", f"{base}.x", f"{base}.y"]
    return tuple(names)


# The glyphs every case's font holds beside `space` and `uni200C`, which the compile adds: the context pool, and each family's two inputs and two outcomes.
GLYPHS = _glyph_names()


def glyph_records() -> dict[int, Any]:
    """The rune records of `GLYPHS`, each the same six-row drawing."""
    from engine.pipeline.model import GlyphRecord

    return {
        index: GlyphRecord(name=name, bitmap=SIX, y_offset=0, advance_width=None)
        for index, name in enumerate(GLYPHS)
    }


def _class(glyphs: list[str]) -> str:
    return glyphs[0] if len(glyphs) == 1 else "[" + " ".join(glyphs) + "]"


def feature_text(seed: int, *, big: bool = False) -> str:
    """The feature code of the case `seed` names (the module docstring says what it aims at)."""
    generator = random.Random(seed)
    lines: list[str] = []
    for family in range(FAMILIES):
        base = _family(family)
        for outcome in "xy":
            lines.append(
                f"lookup out_{family:02d}_{outcome} {{\n    sub {base} by {base}.{outcome};\n    sub {base}.a by {base}.{outcome};\n}} out_{family:02d}_{outcome};"
            )
    lines.append("lookup qs_settle useExtension {")
    families = generator.randint(pack_gsub.MIN_SUBTABLES + 2, FAMILIES)
    for family in range(families):
        if family:
            lines.append("    subtable;")
        base = _family(family)
        pool = generator.sample([f"qsC{index:02d}" for index in range(CONTEXT)], generator.randint(4, 9))
        if generator.random() < 0.5:
            pool.append("uni200C")
        if generator.random() < 0.2:
            pool.append("space")
        broad = generator.random() < 0.25

        def subset(pool: list[str] = pool, broad: bool = broad) -> list[str]:
            size = generator.randint(max(1, len(pool) - 3), len(pool)) if broad else generator.randint(1, 4)
            return sorted(generator.sample(pool, min(size, len(pool))))

        rules = generator.randint(12, 40) if broad else generator.randint(1, 10)
        written: list[tuple[list[list[str]], str, list[list[str]], str]] = []
        seen: set[tuple[str, str]] = set()

        def add(
            backtrack: list[list[str]], inputs: list[str], lookahead: list[list[str]], outcome: str
        ) -> None:
            # The emitter folds the rules of one input and one context into one row, so no rule repeats an earlier one's; a compiler may drop a rule that does, since it can never match (`fea-rs` merges it into the rule before it).
            context = repr((backtrack, lookahead))
            if any((glyph, context) in seen for glyph in inputs):
                return
            seen.update((glyph, context) for glyph in inputs)
            written.append((backtrack, _class(inputs), lookahead, outcome))

        for _rule in range(rules):
            roll = generator.random()
            inputs = [base, f"{base}.a"] if roll < 0.15 else [base] if roll < 0.7 else [f"{base}.a"]
            backtrack = [subset() for _slot in range(generator.choice((0, 0, 0, 1, 1, 2)))]
            lookahead = [subset() for _slot in range(generator.choice((0, 1, 1, 2, 2, 3, 4)))]
            add(backtrack, inputs, lookahead, generator.choice("xy"))
        if all(
            len(slot) == 1
            for backtrack, _marked, lookahead, _outcome in written
            for slot in backtrack + lookahead
        ):
            # A group of glyph sequences alone could be written in format 1, which neither packer dispatches.
            written.clear()
            seen.clear()
            add([], [base], [sorted(pool[:2])], "x")
        for backtrack, marked, lookahead, outcome in written:
            # FEA writes a backtrack farthest first.
            before = "".join(_class(slot) + " " for slot in reversed(backtrack))
            after = "".join(" " + _class(slot) for slot in lookahead)
            lines.append(f"    sub {before}{marked}' lookup out_{family:02d}_{outcome}{after};")
    if big:
        # One bucket (every rule's first slot is one class) of 52 x 52 rules of 18 bytes each, past the cap of one group and short of what one format-2 subtable holds, which feaLib writes the group as.
        base = _family(FAMILIES - 1)
        first = _class([f"qsC{index:02d}" for index in range(60, 64)])
        lines.append("    subtable;")
        for behind in range(52):
            for beyond in range(52):
                lines.append(
                    f"    sub qsC{behind:02d} {base}' lookup out_{FAMILIES - 1:02d}_x {first} qsC{beyond:02d};"
                )
    lines += ["} qs_settle;", "feature calt {\n    lookup qs_settle;\n} calt;", ""]
    return "\n".join(lines)


def python_font(text: str, path: Path) -> dict[str, Any]:
    """Compile the case through the Python compile into `path`, and return what `pack_gsub.pack_font` answered."""
    from engine.pipeline import compile_font

    answered: list[dict[str, Any]] = []
    packer = pack_gsub.pack_font

    def recording(font: Any, **keywords: Any) -> dict[str, Any]:
        answered.append(packer(font, **keywords))
        return answered[-1]

    pack_gsub.pack_font = recording  # pyright: ignore[reportAttributeAccessIssue]
    try:
        compile_font.build_font(glyph_records(), text, path)
    finally:
        pack_gsub.pack_font = packer
    return answered[0]


def crate_font(text: str, directory: Path, path: Path) -> compile_parity.CompileRun:
    """Compile the case through the crate into `path`, its feature code written under `directory`."""
    from engine.pipeline import compile_font

    features = directory / "features.fea"
    features.write_text(text)
    _glyph_files, names = compile_parity.font_data(compile_font.REPO_ROOT)
    request = compile_parity.request_document(
        "senior",
        compile_parity.glyph_entries(glyph_records().values()),
        variation_sequences=None,
        glyph_files=None,
        glyph_names=names,
        layout=compile_parity.compiled_layout(features, None),
        regular=path,
        bold=None,
    )
    return compile_parity.run_compile(request)


def branch_counts(path: Path) -> Counter[str]:
    """How the Python packer's groups answered each rule of the dispatched lookups of the font at `path`, a font compiled without the dispatch being read as compiled: `joined` an existing group, `started` one, refused by the `slack`, by the `cap` or because a `cut` may not be made, and `kept` whole; and how many buckets came first for holding `uni200C` (`zwnj_first`) and last for holding the rules with no lookahead (`bare`)."""
    from fontTools.ttLib import TTFont

    counts: Counter[str] = Counter()
    cost, take = pack_gsub._RefiningGroup.cost, pack_gsub._RefiningGroup.take
    alone: list[Any] = [None]

    def counted_cost(self: Any, rule: Any) -> Any:
        result = cost(self, rule)
        if not self.held:
            alone[0] = result
            if result is None:
                counts["uncuttable alone"] += 1
        elif result is None:
            counts["cut"] += 1
        elif result[0] > alone[0][0] + pack_gsub.REFINE_SLACK:
            counts["slack"] += 1
        elif self.rule_bytes + result[1] > pack_gsub.GROUP_RULE_BYTES_CAP:
            counts["cap"] += 1
        return result

    def counted_take(self: Any, rule: Any, cost_: Any) -> None:
        counts["joined" if self.held else "started"] += 1
        take(self, rule, cost_)

    buckets = pack_gsub._buckets

    def counted_buckets(rules: Any) -> Any:
        found = buckets(rules)
        if found and found[0][0] is not None and pack_gsub.ZWNJ in found[0][0] and len(found) > 1:
            counts["zwnj_first"] += 1
        if found and found[-1][0] is None:
            counts["bare"] += 1
        return found

    pack_gsub._RefiningGroup.cost = counted_cost  # pyright: ignore[reportAttributeAccessIssue]
    pack_gsub._RefiningGroup.take = counted_take  # pyright: ignore[reportAttributeAccessIssue]
    pack_gsub._buckets = counted_buckets  # pyright: ignore[reportAttributeAccessIssue]
    try:
        with TTFont(str(path)) as font:
            answer = pack_gsub.pack_font(font, dispatch=True)
    finally:
        pack_gsub._RefiningGroup.cost = cost
        pack_gsub._RefiningGroup.take = take
        pack_gsub._buckets = buckets
    for lookup in answer["dispatched_lookups"]:
        counts["kept"] += lookup["kept_format3"]
        counts["rules"] += lookup["rules"]
        counts["pieces"] += lookup["nested_packed_rules"]
        counts["nested lookups"] += len(lookup["nested_lookups"])
    counts["dispatched"] += len(answer["dispatched_lookups"])
    return counts


def unpacked_font(text: str, path: Path) -> None:
    """Compile the case through feaLib into `path` without the dispatch, for `branch_counts` to pack again."""
    from engine.pipeline import compile_font

    packer = pack_gsub.pack_font
    pack_gsub.pack_font = lambda font, **keywords: {}  # pyright: ignore[reportAttributeAccessIssue]
    try:
        compile_font.build_font(glyph_records(), text, path)
    finally:
        pack_gsub.pack_font = packer


_PYTHON_REFUSAL = re.compile(
    r"GSUB lookup (\d+) subtable (\d+) holds ([\d,]+) bytes of format-2 rules and ([\d,]+) bytes of context ClassDef arrays"
)
_CRATE_REFUSAL = re.compile(
    r"ams-build: GSUB lookup (\d+) subtable (\d+) holds ([\d,]+) bytes, over the [\d,]+ bytes one chained-context subtable is held to, whose 16-bit offsets no serializer can split: ([\d,]+) bytes of format-2 rules, ([\d,]+) bytes of rule sets \(([\d,]+) rules? in ([\d,]+) sets?\), ([\d,]+) bytes of context ClassDef arrays and ([\d,]+) bytes of its header, Coverage and other ClassDefs"
)


def _same_refusal(python: str, crate: str) -> bool:
    """Whether the crate's refusal of a group names the lookup and subtable the Python compile's names, the same bytes of rule tables and of context ClassDef arrays, rule sets of exactly 2 bytes a set and 2 a rule, and a total that is the sum of its parts (`pack_gsub.rs`'s `check_group_sizes`, which counts the rule sets, the header, the Coverage and the other ClassDefs beside what Python counts)."""
    ours, theirs = _PYTHON_REFUSAL.fullmatch(python), _CRATE_REFUSAL.fullmatch(crate)
    if ours is None or theirs is None:
        return False
    number = lambda text: int(text.replace(",", ""))  # noqa: E731
    total, rules, sets, rule_count, set_count, arrays, rest = (
        number(theirs.group(at)) for at in range(3, 10)
    )
    return (
        ours.group(1, 2) == theirs.group(1, 2)
        and number(ours.group(3)) == rules
        and number(ours.group(4)) == arrays
        and sets == 2 * set_count + 2 * rule_count
        and total == rules + sets + arrays + rest
    )


def run_case(
    seed: int, out: Path, *, big: bool = False, count_branches: bool = False
) -> tuple[list[str], Counter[str]]:
    """Compile the case through both compilers under `out` and return the differences between the two fonts, with the branch counts when asked. A case either packer does not dispatch is a difference, since it exercises nothing. A case the Python compile refuses for a group past what one subtable holds (`compile_font.GroupTooLargeError`: a rule alone in its group, whose own pieces no cap bounds) is equal when the crate refuses it naming the same lookup and subtable and the same bytes of rule tables and of context ClassDef arrays, beside its rule sets at exactly 2 bytes a set and 2 a rule and the rest of the subtable (`_same_refusal`), and is counted under `both refuse`."""
    from engine.pipeline import compile_font

    out.mkdir(parents=True, exist_ok=True)
    text = feature_text(seed, big=big)
    python, crate = out / "Python.otf", out / "Crate.otf"
    crate.unlink(missing_ok=True)
    problems: list[str] = []
    try:
        answer = python_font(text, python)
    except compile_font.GroupTooLargeError as refusal:
        ran = crate_font(text, out, crate)
        named = str(refusal).split(", over the")[0]
        message = ran.child.stderr.decode(errors="replace").strip()
        if ran.answer is not None or ran.child.killed or not _same_refusal(named, message):
            problems.append(
                f"the Python compile refuses ({named}) and the crate answers: {message or 'a font'}"
            )
        return problems, Counter({"both refuse": 1})
    if len(answer["dispatched_lookups"]) != 1:
        problems.append(f"the Python packer dispatched {len(answer['dispatched_lookups'])} lookups, not one")
    ran = crate_font(text, out, crate)
    if ran.answer is None:
        problems.append(f"the crate's compile failed: {ran.child.failure()}")
        return problems, Counter()
    comparison, _rendered = compile_parity._compare_child(python, crate)
    problems.extend(comparison.differences)
    counts: Counter[str] = Counter()
    if count_branches:
        unpacked_font(text, out / "Unpacked.otf")
        counts = branch_counts(out / "Unpacked.otf")
    return problems, counts


def _seeds(text: str) -> list[int]:
    first, _dash, last = text.partition("-")
    return list(range(int(first), int(last or first) + 1))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seeds", type=_seeds, default=_seeds("0-19"), help="the seeds to run, `first-last`")
    parser.add_argument(
        "--big",
        type=int,
        default=0,
        help="how many of the first seeds run again with the family past the cap",
    )
    args = parser.parse_args(argv)
    total: Counter[str] = Counter()
    failed = 0
    cases = [(seed, False) for seed in args.seeds] + [(seed, True) for seed in args.seeds[: args.big]]
    for seed, big in cases:
        problems, counts = run_case(seed, args.out, big=big, count_branches=True)
        total.update(counts)
        name = f"seed {seed}{' big' if big else ''}"
        if problems:
            failed += 1
            for line in problems:
                print(f"DIFFERENT: {name}: {line}")
        print(f"{name}: {'DIFFERENT' if problems else 'equal'}; {dict(sorted(counts.items()))}")
        sys.stdout.flush()
    print(f"{len(cases)} cases, {failed} different; branches: {dict(sorted(total.items()))}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
