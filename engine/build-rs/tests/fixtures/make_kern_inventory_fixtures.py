"""Write the kern inventory's command-line fixtures and their goldens (`engine/build-rs/tests/kern_inventory.rs`), the goldens from the Python the subcommand stands beside, so the expected documents and refusals are what `kern_inventory.build_inventory` gives over the same inputs, not only what the crate gives.

Each case (`cases`) is one of `engine/test_kern_inventory.py`'s, over its hand-written alphabet (`engine/test_kern.py`'s, or `engine/test_kern_glyphs.py`'s with its marks), its join rows and the cells its heads list beside a boundary, with its canned answers; or a kernel build of a fixture alphabet, settled through the kernel. A case writes, under `kern-inventory/<case>/`: the spec's dump (`spec.json`), the request's fields the dump leaves out (`extras.json`, as `glyph_chain_exec.request_document` writes them), each configuration's head line (`head-<config>.txt`, the cells the case's glyphs are minted from and the beside lists) and join table (`joins-<config>.tsv`), the Manual pages its words come from (`site/the-manual.html`, `site/index.html`, either absent for a missing page), the glyph-name map that types its marks (`glyph-names.yaml`), the canned answers when it has them (`answers.json`, `kernel_io.settle_answers_json`) and `case.json` (its configurations). Its goldens, under `golden/kern-inventory/<case>/`, are the answer line the subcommand gives (`answer.json`), from the Python's outcome or refusal, the document when one is built (`kern-inventory.json`), and the kern request the Python hands the kernel (`kern-request.json`, `kern_inventory_parity.python_request`, each table's join path its configuration's name) unless the case refuses before it would build one.

Beside them, `kern-inventory/shapes.json` holds a document a case built, the ways the shape cases break it (`apply`), and the errors `kern_inventory.check_document` gives for each, which the crate's port of the check is held to (`engine/build-rs/src/kern_inventory/inventory_shape.rs`).

Run it from the repository root: `uv run python engine/build-rs/tests/fixtures/make_kern_inventory_fixtures.py` writes every fixture and golden; with `--check` it writes them into a scratch directory instead and exits 1, naming each file, where they differ from the checked-in ones, which `engine/test_kern_inventory_parity.py` runs.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from engine.pipeline import (
    fixtures,
    glyph_chain_exec,
    kern,
    kern_inventory,
    kernel_io,
    run_build,
)  # noqa: E402
from engine.pipeline import table as table_module  # noqa: E402
from engine.pipeline.model import ResolvedSpec  # noqa: E402
from engine.pipeline.table import DecisionTable, JoinTable  # noqa: E402
from engine.tools import kern_inventory_parity as parity  # noqa: E402

FIXTURES = HERE / "kern-inventory"
GOLDEN = HERE.parent / "golden" / "kern-inventory"
STAMP = "kern-inventory-cli"
EXTRAS_KEYS = ("kern", "cosmetic", "variation_sequences", "namer_dots", "allow")
ANSWER_FORMAT = "ams-kern-inventory-answer/1"

NO, TEA, IT, UTTER, DAY = 0xE666, 0xE652, 0xE670, 0xE67A, 0xE653


@dataclasses.dataclass
class Case:
    """One case: its spec, its tables (each configuration's decision table, whose reachable cells the glyphs are minted from, and join table) or the directory a kernel build left them in, its configurations, its Manual pages by name, the glyph-name map, and its canned answers or None to settle through the kernel."""

    name: str
    spec: ResolvedSpec
    tables: dict[str, tuple[DecisionTable, JoinTable]] | None = None
    built: Path | None = None
    configs: tuple[str, ...] = ("default",)
    pages: dict[str, str] = dataclasses.field(default_factory=dict)
    glyph_names: dict[str, int] = dataclasses.field(default_factory=dict)
    answers: list | None = None
    unlisted: str = "refused"


def _page(*words: str) -> dict[str, str]:
    return {kern_inventory.MANUAL_PAGES[0]: "<p>" + " ".join(words) + "</p>\n"}


def _with_cells(tables: dict, cells) -> dict:
    """The tables with every configuration's head listing `cells` as reachable."""
    return {
        config: (dataclasses.replace(decision, _cells=frozenset(cells)), joins)
        for config, (decision, joins) in tables.items()
    }


def _world_cases(scratch: Path) -> list[Case]:
    from engine import test_kern
    from engine import test_kern_inventory as tests

    found: list[Case] = []

    def world(name: str, answers: dict, *, extra_breaks=(), kerns=None, pages=None) -> Case:
        (scratch / name).mkdir()
        spec = test_kern.load(scratch / name, kerns)
        rows = {
            "default": [
                (test_kern.NO_LOOP, test_kern.TEA_FULL, "break"),
                (tests.NO_IN, test_kern.TEA_FULL, "break"),
                (tests.NO_FLIPPED_IN, test_kern.TEA_HALF, "break"),
                (tests.IT_OUT, tests.NO_IN, "baseline"),
                (tests.IT_OUT, tests.NO_FLIPPED_IN, "baseline"),
                *((left, right, "break") for left, right in extra_breaks),
            ]
        }
        built = test_kern.zwnj_tables(
            spec, rows, {"default": [test_kern.TEA_FULL]}, {"default": [test_kern.IT]}
        )
        cells = {one for left, right, _junction in rows["default"] for one in (left, right)} | {test_kern.IT}
        return Case(name, spec, _with_cells(built, cells), pages=pages or {}, answers=tests.canned(answers))

    found.append(
        world(
            "world-manual",
            {(NO, TEA): [test_kern.NO_LOOP, test_kern.TEA_FULL], (IT,): [test_kern.IT], **tests.ZWNJ_ANSWERS},
            pages=_page("&#xE670;", "&#xE666;&#xE652;"),
        )
    )
    found.append(world("world-context", tests.full_answers()))
    found.append(world("world-zwnj", tests.ZWNJ_ANSWERS))
    found.append(
        world(
            "world-extra-break",
            {(TEA, IT): [test_kern.TEA_FULL, test_kern.IT], **tests.ZWNJ_ANSWERS},
            extra_breaks=((test_kern.TEA_FULL, test_kern.IT),),
        )
    )
    found.append(world("world-overlay", {}))
    found.append(
        world(
            "world-refused", {(NO, TEA): [test_kern.NO_LOOP, test_kern.TEA_HALF]}, pages=_page("\ue666\ue652")
        )
    )
    found.append(
        world(
            "world-rep-member",
            {**tests.full_answers(), (IT, NO, TEA): [tests.IT_OUT, tests.NO_IN, test_kern.TEA_FULL]},
            pages={
                kern_inventory.MANUAL_PAGES[0]: "<p>\ue670\ue666\ue652 &amp; &#59012;</p>\n",
                kern_inventory.MANUAL_PAGES[1]: "<b title='&#xE666;'>&#xE670;&zwnj;&#xE666;</b>\n",
            },
        )
    )
    found.append(
        world(
            "world-issues",
            tests.full_answers(),
            kerns={
                "qsIt": [
                    {"right": {"family": ["qsTea", "qsNo"]}, "by": -1},
                    {"right": {"family": ["qsTea", "qsIt"]}, "by": -2},
                ]
            },
        )
    )
    (scratch / "mixed").mkdir()
    spec = test_kern.load(scratch / "mixed")
    entered = test_kern.cell("qsIt", "sole", "baseline")
    trimmed = test_kern.cell("qsIt", "sole", "baseline", None, "en-trim-1")
    rows = {
        "default": [
            (test_kern.IT, test_kern.TEA_FULL, "break"),
            (entered, test_kern.TEA_FULL, "break"),
            (trimmed, test_kern.TEA_FULL, "break"),
        ]
    }
    listed = DecisionTable(config="default", zwnj_before=frozenset(), zwnj_after=frozenset())
    built = {"default": (listed, test_kern.tables(spec, rows)["default"])}
    cells = {one for left, right, _junction in rows["default"] for one in (left, right)}
    found.append(Case("mixed", spec, _with_cells(built, cells), answers=[]))
    alphabet = {
        **test_kern._alphabet(),
        "qsUtter_qsIt": test_kern._rune(
            "qsUtter_qsIt",
            None,
            {
                "sole": {
                    "outgoing": {"exception": "The ligature ends without ·It's trailing stroke."},
                    "bitmap": ["####"] * 6,
                }
            },
        ),
    }
    registry = test_kern.REGISTRY.replace(
        "  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}\n",
        "  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}\n  qsUtter_qsIt: {sequence: [qsUtter, qsIt]}\n",
    )
    (scratch / "two-rune-pairs").mkdir()
    spec = test_kern.load(scratch / "two-rune-pairs", alphabet=alphabet, registry_text=registry)
    day, utter_it, day_utter = (
        test_kern.cell("qsDay", "sole"),
        test_kern.cell("qsUtter_qsIt", "sole"),
        test_kern.cell("qsDay_qsUtter", "full"),
    )
    rows = {"default": [(day, utter_it, "break"), (day_utter, test_kern.IT, "break")]}
    built = test_kern.zwnj_tables(spec, rows, {"default": []}, {"default": []})
    found.append(
        Case(
            "two-rune-pairs",
            spec,
            _with_cells(built, {day, utter_it, day_utter, test_kern.IT}),
            answers=tests.canned({(DAY, UTTER, IT): [day, utter_it]}),
        )
    )
    return found


def _marked_cases(scratch: Path) -> list[Case]:
    from engine import test_kern, test_kern_glyphs
    from engine.test_kern_inventory import TestAMarkedSpec

    marked = TestAMarkedSpec()
    page = _page(
        "\u201c\ue670\ue652.",
        "\ue670\u00b7\ue670",
        "\ue652&zwnj;\ue666\ue66e",
        "\ue666\u00b7&zwnj;\ue670",
    )
    names = {"period": 0x2E, "periodcentered": 0xB7, "quotedblleft": 0x201C, "qsAngleParenLeft": 0xE66E}
    found: list[Case] = []
    for name, answers, unlisted, pages in (
        ("marked", marked.by_codepoint(), "error", page),
        ("marked-refuses-everything", [], "refused", page),
        (
            "marked-refused",
            [(None, (TEA, NO), [test_kern.TEA_FULL, test_kern.NO_FLIPPED])],
            "refused",
            _page("\ue652\ue666"),
        ),
    ):
        (scratch / name).mkdir()
        spec, built, records, _letters = marked.marked(scratch / name)
        found.append(
            Case(
                name,
                spec,
                _with_cells(built, set(records)),
                pages=pages,
                glyph_names=names,
                answers=list(answers),
                unlisted=unlisted,
            )
        )
    (scratch / "marked-sources").mkdir()
    spec = test_kern_glyphs.load(scratch / "marked-sources")
    directory = scratch / "marked-kernel-build"
    run_build.build_tables(spec, directory, inputs=STAMP, configs=("default",))
    found.append(Case("marked-kernel", spec, built=directory, pages=page, glyph_names=names))
    found.append(Case("marked-unnamed", spec, built=directory, pages=page, glyph_names={"period": 0x2E}))
    return found


def _mini_cases(scratch: Path) -> list[Case]:
    from engine.test_glyph_chain_exec import kernable_spec

    page = _page(
        "\ue650&zwnj;\ue652\ue679",
        "\ue650&#x200C;&#xE652;",
        "\ue652\ue679\ue650",
        "\ue665\ue670",
        "\ue670\ue650\ue652",
    )
    found: list[Case] = []
    for name, spec, configs in (
        ("mini-kernable", kernable_spec(), ("default", "ss03")),
        ("mini", fixtures.mini_spec(), ("default",)),
    ):
        directory = scratch / f"{name}-build"
        run_build.build_tables(spec, directory, inputs=STAMP, configs=configs)
        found.append(Case(name, spec, built=directory, configs=configs, pages=page))
    return found


def cases(scratch: Path) -> list[Case]:
    """Every case, its sources and kernel builds under `scratch`."""
    return [*_world_cases(scratch), *_marked_cases(scratch), *_mini_cases(scratch)]


def _head_lines(case: Case) -> dict[str, tuple[str, str]]:
    """Each configuration's head line and join table text."""
    if case.built is not None:
        return {
            config: (
                table_module.read_head_line(case.built, config)[1].decode(),
                (case.built / f"joins-{config}.tsv").read_text(),
            )
            for config in case.configs
        }
    assert case.tables is not None
    return {
        config: (parity.head_line(config, decision, STAMP), table_module.join_tsv(config, joins.rows))
        for config, (decision, joins) in case.tables.items()
    }


def _answer(fields: dict[str, Any]) -> str:
    return json.dumps({"format": ANSWER_FORMAT, **fields}, separators=(",", ":")) + "\n"


def write_case(case: Case, fixtures_dir: Path, golden_dir: Path, scratch: Path) -> dict | None:
    """Write the case's fixture files under `fixtures_dir` and its goldens under `golden_dir`, and return its document, parsed, when it builds one."""
    fixtures_dir.mkdir(parents=True)
    golden_dir.mkdir(parents=True)
    kernel_io.write_spec(case.spec, fixtures_dir / "spec.json")
    request = glyph_chain_exec.request_document(
        case.spec, Path("."), case.configs, STAMP, namer_dots=run_build.namer_dot_glyphs(), allow=()
    )
    extras = {key: request[key] for key in EXTRAS_KEYS}
    (fixtures_dir / "extras.json").write_text(json.dumps(extras, indent=1) + "\n")
    tables_dir = scratch / f"{case.name}-tables"
    for config, (line, joins) in _head_lines(case).items():
        (fixtures_dir / f"head-{config}.txt").write_text(line)
        (fixtures_dir / f"joins-{config}.tsv").write_text(joins)
        parity.write_head(tables_dir, config, line, STAMP)
        (tables_dir / f"joins-{config}.tsv").write_text(joins)
    for name, text in case.pages.items():
        (fixtures_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (fixtures_dir / name).write_text(text)
    (fixtures_dir / "glyph-names.yaml").write_text(
        "".join(f"{name}: 0x{codepoint:04X}\n" for name, codepoint in case.glyph_names.items()) or "{}\n"
    )
    if case.answers is not None:
        (fixtures_dir / "answers.json").write_text(
            kernel_io.settle_answers_json(case.answers, unlisted=case.unlisted) + "\n"
        )
    (fixtures_dir / "case.json").write_text(json.dumps({"configs": list(case.configs)}) + "\n")
    inputs = parity.Inputs(
        tables=tables_dir,
        configs=case.configs,
        stamp=STAMP,
        root=fixtures_dir,
        glyph_names=fixtures_dir / "glyph-names.yaml",
        answers=None if case.answers is None else tuple(case.answers),
        unlisted=case.unlisted,
    )
    try:
        echoed = parity.python_request(case.spec, inputs)
    except kern_inventory.KernInventoryError:
        echoed = None
    if echoed is not None:
        for entry in echoed["tables"]:
            entry["joins"] = entry["config"]
        (golden_dir / "kern-request.json").write_text(json.dumps(echoed, indent=1) + "\n")
    try:
        data, outcome = parity.python_inventory(case.spec, inputs)
    except kern_inventory.KernInventoryError as error:
        (golden_dir / "answer.json").write_text(_answer({"inventory_error": str(error)}))
        return None
    except kern.KernInternalError as error:
        (golden_dir / "answer.json").write_text(_answer({"internal": str(error)}))
        return None
    except kern.KernError as error:
        configs = list(dict.fromkeys([*case.configs, *kern.overlay_configs(case.spec)]))
        (golden_dir / "answer.json").write_text(
            _answer({"issues": [list(issue) for issue in error.issues], "configs": configs})
        )
        return None
    (golden_dir / "kern-inventory.json").write_bytes(data)
    (golden_dir / "answer.json").write_text(
        _answer(
            {
                "state": "built",
                "texts": outcome.texts,
                "pairs": outcome.pairs,
                "settled": outcome.settled,
                "sources": dict(sorted(outcome.sources.items())),
                "file": "changed",
            }
        )
    )
    return json.loads(data)


def _breakages(document: dict) -> list[tuple[str, list]]:
    """Each way `shapes` breaks a document, by name, as the change `apply` makes: `["set", path, value]`, `["remove", path]` or `["replace", value]`, a path a list of keys and list indexes."""

    def setting(path: tuple, value: Any) -> list:
        return ["set", list(path), value]

    def removing(path: tuple) -> list:
        return ["remove", list(path)]

    multi = next(at for at, text in enumerate(document["texts"]) if len(text["glyphs"]) >= 2)
    witnessed = next(at for at, pair in enumerate(document["pairs"]) if pair["witness"] is not None)
    held = document["pairs"][witnessed]
    joined = (
        setting(("joined", 0, "height"), 3) if document["joined"] else setting(("joined",), [{"height": 3}])
    )
    return [
        ("a list", ["replace", []]),
        ("another format and nothing else", ["replace", {"format": "other"}]),
        ("no format", removing(("format",))),
        ("a float format", setting(("format",), 1.5)),
        ("a quoted format", setting(("format",), "it's")),
        ("a stamp without the Manual", removing(("stamp", "manual"))),
        ("a float ink_x", setting(("ink_x",), 1.5)),
        ("a boolean ink_x", setting(("ink_x",), True)),
        ("runes not a list", setting(("runes",), {})),
        ("a null glyph flag", setting(("runes", 0, "glyph"), None)),
        ("a false glyph flag", setting(("runes", 0, "glyph"), False)),
        ("a glyph not an object", setting(("glyphs", 0), 3)),
        ("a glyph naming no rune", setting(("glyphs", 0, "rune"), 999)),
        ("a boolean glyph rune", setting(("glyphs", 0, "rune"), True)),
        ("a glyph row of other marks", setting(("glyphs", 0, "rows"), ["#x"])),
        ("a float glyph y", setting(("glyphs", 0, "y"), 0.5)),
        ("a side facing up", setting(("sides", 0, "facing"), "up")),
        ("a side with no cells", setting(("sides", 0, "cells"), [])),
        ("a side naming no glyph", setting(("sides", 0, "cells"), [999])),
        ("a pair not an object", setting(("pairs", 0), [])),
        (
            "a pair leading with a following side",
            setting(("pairs", 0, "lead"), document["pairs"][0]["follow"]),
        ),
        ("a pair with no configurations", setting(("pairs", 0, "configs"), [])),
        ("a pair reaching far", setting(("pairs", 0, "reach"), ["far"])),
        ("a pair of no members", setting(("pairs", 0, "members"), 0)),
        ("a pair of one true member", setting(("pairs", 0, "members"), True)),
        ("a member of one glyph", setting(("pairs", 0, "member"), [0])),
        ("a gap with no witness", setting(("pairs", witnessed, "witness"), None)),
        ("a witness naming no text", setting(("pairs", witnessed, "witness"), 999)),
        ("a gap past the witness", setting(("pairs", witnessed, "at"), 999)),
        ("a true gap", setting(("pairs", witnessed, "at"), True)),
        ("a witness holding another pair", setting(("texts", held["witness"], "gaps", held["at"]), -1)),
        ("drawings with no mixed side", setting(("pairs", 0, "drawings"), [document["pairs"][0]["member"]])),
        ("a joined group of a numbered height", joined),
        ("a text of no glyphs", setting(("texts", 0, "glyphs"), [])),
        ("a text short of positions", setting(("texts", multi, "x"), [0])),
        ("a text short of gaps", setting(("texts", multi, "gaps"), [])),
        ("a gap naming no pair", setting(("texts", multi, "gaps", 0), -2)),
        ("a text with no joins", setting(("texts", multi, "joins"), None)),
        ("a ZWNJ past the gaps", setting(("texts", multi, "zwnj"), [99])),
        ("a text under no configuration", setting(("texts", 0, "config"), 99)),
        ("a text with no notation", removing(("texts", 0, "notation"))),
        ("a rune pair naming no rune", setting(("rune_pairs", 0, "lead"), 999)),
        ("a rune pair naming no pair", setting(("rune_pairs", 0, "pairs"), [999])),
        ("a rune pair's representative not its own", setting(("rune_pairs", 0, "rep"), 999)),
        ("a representative member of one glyph", setting(("rune_pairs", 0, "rep_member"), [0])),
        ("a rune pair naming no joined group", setting(("rune_pairs", 0, "joined"), [999])),
        ("a rune pair naming a text not the Manual's", setting(("rune_pairs", 0, "manual"), [999])),
    ]


def apply(document: dict, change: list) -> Any:
    """The document `change` makes of a copy of `document`, as `_breakages` gives it."""
    if change[0] == "replace":
        return copy.deepcopy(change[1])
    changed = copy.deepcopy(document)
    target: Any = changed
    for key in change[1][:-1]:
        target = target[key]
    if change[0] == "set":
        target[change[1][-1]] = copy.deepcopy(change[2])
    else:
        del target[change[1][-1]]
    return changed


def shapes(document: dict) -> dict:
    """The shape cases: the document every case breaks, and each breakage of it with the errors `check_document` gives for it, a breakage it raises on left out."""
    found = []
    for name, change in _breakages(document):
        try:
            errors = kern_inventory.check_document(apply(document, change))
        except (TypeError, AttributeError, KeyError, IndexError) as error:
            print(f"the shape case {name!r} is left out: check_document raises {error!r}", file=sys.stderr)
            continue
        found.append({"name": name, "change": change, "errors": errors})
    return {"document": document, "cases": found}


def write_all(fixtures_root: Path, golden_root: Path) -> None:
    """Write every fixture and golden under the two roots, which must not exist and must be absolute."""
    documents: dict[str, dict] = {}
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as scratch:
        # The sources load from paths relative to the scratch directory, so every provenance the dumps and the messages carry is the same from one run to the next.
        os.chdir(scratch)
        try:
            for case in cases(Path(".")):
                built = write_case(case, fixtures_root / case.name, golden_root / case.name, Path("."))
                if built is not None:
                    documents[case.name] = built
        finally:
            os.chdir(previous)
    (fixtures_root / "shapes.json").write_text(
        json.dumps(shapes(documents["world-rep-member"]), ensure_ascii=False, separators=(",", ":")) + "\n"
    )


def differences(left: Path, right: Path) -> list[str]:
    """The files under either root that the other lacks or holds otherwise."""
    names = {path.relative_to(left) for path in left.rglob("*") if path.is_file()} | {
        path.relative_to(right) for path in right.rglob("*") if path.is_file()
    }
    return sorted(
        str(name)
        for name in names
        if not (left / name).is_file()
        or not (right / name).is_file()
        or (left / name).read_bytes() != (right / name).read_bytes()
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="write into a scratch directory and compare")
    args = parser.parse_args(argv)
    if args.check:
        with tempfile.TemporaryDirectory() as scratch:
            fixtures_root, golden_root = Path(scratch) / "fixtures", Path(scratch) / "golden"
            write_all(fixtures_root, golden_root)
            found = differences(fixtures_root, FIXTURES) + [
                f"golden/{name}" for name in differences(golden_root, GOLDEN)
            ]
        for name in found:
            print(f"differs: {name}")
        sys.exit(1 if found else 0)
    for root in (FIXTURES, GOLDEN):
        if root.exists():
            shutil.rmtree(root)
    write_all(FIXTURES, GOLDEN)


if __name__ == "__main__":
    main()
