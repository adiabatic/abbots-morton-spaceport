"""The runs of `ams` whose outputs the Blood tests hold to parts written by hand, laid from the fixtures those tests read, for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`), which runs them with the program of each of two commits and compares every byte they leave.

- `glyph-chain` over the builds of `engine/build-blood/fixtures/glyph-chain/`, with the chain's four files, and over those of `fixtures/emit/`, with the emission's six files as well, as `glyph_chain_build_tests.blood` and `emit_build_tests.blood` run them.
- `kern-inventory` over each case of `fixtures/kern-inventory/`, once for the document, with the case's canned answers where it has them, and once with `--kern-request`, as `kern_inventory_cases_tests.blood` runs them.
- `explain` of every text of one or two symbols of the checkout `fixtures/explain/sets/` under each configuration that `probe` walks, and `probe` of the same texts, as `command_line_tests.blood` reads them.
- `check-pins` over the pins of `engine/sweep-blood/fixtures/pins/` and the mini font, as `check_pins_tests.blood` runs it.
- `ams spec load` of each store of `engine/spec-blood/fixtures/cases/`, in one folder that holds the schema and every store, with the store's ledger where its `case.json` holds it to one. The command line asks for the whole registry where it names a ledger, while `case_tests.blood` loads a store held to its ledger without, so such a store that lacks a rune file of the registry is refused here and loads there.

The tables of a build are written here as the Blood tests write them: the head line gzipped, and a windows head that stamps its size and sha256. `expect` is empty, since these runs are for the comparison, and the tests state what is right of them.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

from engine.fixtures.program_runs import AT, ENGINE, ProgramRun

BUILD = ENGINE / "build-blood" / "fixtures"
PINS = ENGINE / "sweep-blood" / "fixtures" / "pins"
PIN_FONT = ENGINE / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
GLYPH_NAMES = ENGINE.parent / "postscript_glyph_names.yaml"
SPEC_CASES = ENGINE / "spec-blood" / "fixtures" / "cases"
SCHEMA = ENGINE / "schema"
# The marker that starts the head line of a windows file (`WINDOWS_LINE_MARKER` in `engine/build-blood/tables.blood`).
WINDOWS_LINE_MARKER = "# ams-windows/4\t"
# The files of the chain's own outputs and of the emission's, by the name of each output.
CHAIN_FILES = {
    "kern_tsv": "kern.tsv",
    "kern_classes": "kern-classes.json",
    "glyph_facts": "glyph-facts.json",
    "summary": "summary.json",
}
EMISSION_FILES = {
    "substitution": "substitution.json",
    "cursive": "cursive.json",
    "kern": "kern.json",
    "behavior_classes": "behavior_classes.json",
    "emitted_order": "emitted-order.tsv",
    "plan": "plan.json",
}
EMISSION_MIDWORD = ["a", "A", "eacute", "one"]
# The glyph-chain builds: the spec's dump, the request's other fields, the folder of the tables, the configurations, the tables' stamp and whether the run emits, by the run's name.
CHAIN_BUILDS = {
    "glyph-chain/letters": (
        "glyph-chain/letters/spec.json",
        "glyph-chain/letters/extras.json",
        "glyph-chain/letters",
        ["default"],
        "glyph-chain-cli",
        False,
    ),
    "glyph-chain/marked": (
        "glyph-chain/marked/spec.json",
        "glyph-chain/marked/extras.json",
        "glyph-chain/marked",
        ["default"],
        "glyph-chain-cli",
        False,
    ),
    "emit/letters": (
        "glyph-chain/letters/spec.json",
        "emit/letters/extras.json",
        "emit/letters",
        ["default", "ss03", "ss04", "ss05", "ss03+ss05"],
        "emit-cli",
        True,
    ),
    "emit/marked": (
        "glyph-chain/marked/spec.json",
        "glyph-chain/marked/extras.json",
        "glyph-chain/marked",
        ["default"],
        "glyph-chain-cli",
        True,
    ),
    "emit/narrowed": (
        "emit/narrowed/spec.json",
        "emit/narrowed/extras.json",
        "emit/narrowed",
        ["default", "ss03", "ss04"],
        "emit-cli",
        True,
    ),
    "emit/every-set": (
        "emit/every-set/spec.json",
        "emit/every-set/extras.json",
        "emit/every-set",
        ["default"],
        "emit-cli",
        True,
    ),
}
# The configurations `probe` walks, in its order (`PROBED_CONFIGS` in `command_line_tests.blood`).
PROBED_CONFIGS = ["default", "ss03", "ss05", "ss03+ss05", "ss04", "ss07", "ss10"]
EXPLAIN_SYMBOLS = ["0020", "200C", "E650", "E652", "E665", "E670"]


def _compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def table_files(head: str, joins: bytes, stamp: str) -> dict[str, bytes]:
    """The files of a table whose head line is `head`, its join table `joins` and its stamp `stamp`: the head line gzipped, the windows head that names it with its size and sha256, and the join table."""
    line = head if head.startswith(WINDOWS_LINE_MARKER) else f"{WINDOWS_LINE_MARKER}{head}\n"
    packed = gzip.compress(line.encode(), mtime=0)
    output = "windows-every-set.tsv.gz"
    windows_head = {
        "format": "ams-row-delta-head/1",
        "output": output,
        "generation": 1,
        "content": 0,
        "stamps": {
            "inputs": stamp,
            "table_digest": "unread",
            "head_file": {
                "name": "windows-every-set.head.json.gz",
                "size": len(packed),
                "sha256": hashlib.sha256(packed).hexdigest(),
            },
        },
        "base": {"name": f"{output}.1.base", "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
        "segments": [],
        "merge": "key",
    }
    return {
        "windows-every-set.head.json.gz": packed,
        f"{output}.head": _compact(windows_head).encode(),
        "joins-every-set.tsv": joins,
    }


def _table_entry() -> dict[str, str]:
    return {
        "head": f"{AT}/windows-every-set.tsv.gz.head",
        "head_file": f"{AT}/windows-every-set.head.json.gz",
        "joins": f"{AT}/joins-every-set.tsv",
    }


def _request(head: dict, extras: Path) -> bytes:
    """A request of these members, then the members of the `extras` file."""
    own = extras.read_text(encoding="utf-8").strip()[1:-1]
    return f"{_compact(head)[:-1]},{own}}}".encode()


def _run(
    name: str, program: str, arguments: list[str], files: dict[str, bytes], goes_on: bool = False
) -> ProgramRun:
    return ProgramRun(
        name=name,
        program=program,
        arguments=tuple(arguments),
        input="",
        goes_on=goes_on,
        files=files,
        made={},
        expect={},
    )


def chain_runs() -> list[ProgramRun]:
    """A `glyph-chain` run of each build of `CHAIN_BUILDS`, with a path for each of the chain's files and, where the run emits, the emission's."""
    runs = []
    for name, (dump, extras, tables, configs, stamp, emits) in CHAIN_BUILDS.items():
        folder = BUILD / tables
        head = {
            "format": "ams-glyph-chain-request/2",
            "inputs": stamp,
            "table": _table_entry(),
            "configs": configs,
            "outputs": {output: f"{AT}/{file}" for output, file in CHAIN_FILES.items()},
            "answered": [],
        }
        if emits:
            head["emit"] = {
                "midword": EMISSION_MIDWORD,
                "outputs": {output: f"{AT}/{file}" for output, file in EMISSION_FILES.items()},
                "answered": [],
                "context": True,
            }
        files = table_files(
            (folder / "head-every-set.txt").read_text(encoding="utf-8"),
            (folder / "joins-every-set.tsv").read_bytes(),
            stamp,
        )
        files["spec.json"] = (BUILD / dump).read_bytes()
        files["request.json"] = _request(head, BUILD / extras)
        runs.append(
            _run(
                f"build-blood/fixtures/{name}/run",
                "build",
                ["glyph-chain", f"{AT}/spec.json", f"{AT}/request.json"],
                files,
            )
        )
    return runs


def inventory_runs() -> list[ProgramRun]:
    """Two runs of `kern-inventory` over each case of `fixtures/kern-inventory/`: one that builds the document, with the case's canned answers where it has them, and one with `--kern-request`."""
    runs = []
    for folder in sorted(path for path in (BUILD / "kern-inventory").iterdir() if path.is_dir()):
        configs = json.loads((folder / "case.json").read_text(encoding="utf-8"))["configs"]
        head = {
            "format": "ams-kern-inventory-request/2",
            "inputs": "kern-inventory-cli",
            "table": _table_entry(),
            "configs": configs,
            "outputs": {output: None for output in CHAIN_FILES},
            "answered": [],
            "inventory": {
                "pages": [
                    {"name": page, "path": f"{AT}/{page}"}
                    for page in ("site/the-manual.html", "site/index.html")
                ],
                "glyph_names": f"{AT}/glyph-names.yaml",
                "target": f"{AT}/kern-inventory.json",
            },
        }
        files = table_files(
            (folder / "head-every-set.txt").read_text(encoding="utf-8"),
            (folder / "joins-every-set.tsv").read_bytes(),
            "kern-inventory-cli",
        )
        for name in (
            "spec.json",
            "glyph-names.yaml",
            "answers.json",
            "site/the-manual.html",
            "site/index.html",
        ):
            if (folder / name).is_file():
                files[name] = (folder / name).read_bytes()
        files["request.json"] = _request(head, folder / "extras.json")
        arguments = ["kern-inventory", f"{AT}/spec.json", f"{AT}/request.json"]
        canned = [f"--settle-answers={AT}/answers.json"] if "answers.json" in files else []
        case = f"build-blood/fixtures/kern-inventory/{folder.name}"
        runs.append(_run(f"{case}/document", "build", arguments + canned, files))
        runs.append(_run(f"{case}/kern-request", "build", arguments + canned + ["--kern-request"], files))
    return runs


def explain_runs() -> list[ProgramRun]:
    """`explain` of every text of one or two of `EXPLAIN_SYMBOLS` over the checkout `sets/`, laid with the schemas, under each of `PROBED_CONFIGS`, and `probe` of the same texts."""
    texts = [
        *EXPLAIN_SYMBOLS,
        *(f"{first}:{second}" for first in EXPLAIN_SYMBOLS for second in EXPLAIN_SYMBOLS),
    ]
    store = BUILD / "explain" / "sets"
    files = {
        f"checkout/{path.relative_to(store).as_posix()}": path.read_bytes()
        for path in sorted(store.rglob("*.yaml"))
    }
    files.update({f"checkout/engine/schema/{path.name}": path.read_bytes() for path in SCHEMA.glob("*.json")})
    root = f"--root={AT}/checkout"
    case = "build-blood/fixtures/explain/sets"
    runs = []
    for config in PROBED_CONFIGS:
        flags = [] if config == "default" else ["--features", config.replace("+", ",")]
        runs.append(_run(f"{case}/explain-{config}", "build", ["explain", root, *texts, *flags], files))
    runs.append(_run(f"{case}/probe", "build", ["probe", root, *texts], files))
    return runs


def pin_runs() -> list[ProgramRun]:
    """`check-pins` over both pin pages of `fixtures/pins/` and the checkout's glyph-name map, with the mini font as the Senior and the Junior."""
    files = {
        name: (PINS / name).read_bytes()
        for name in ("pins.html", "pins-mutated.html", "mini.glyph-facts.json")
    }
    files["Senior-Regular.otf"] = PIN_FONT.read_bytes()
    files["glyph-names.yaml"] = GLYPH_NAMES.read_bytes()
    arguments = [
        "check-pins",
        AT,
        f"--glyph-names={AT}/glyph-names.yaml",
        "--pages=pins.html,pins-mutated.html",
        f"--senior={AT}/Senior-Regular.otf",
        f"--glyph-facts={AT}/mini.glyph-facts.json",
        f"--junior={AT}/Senior-Regular.otf",
    ]
    return [_run("sweep-blood/fixtures/pins/check-pins", "sweep", arguments, files)]


def spec_runs() -> list[ProgramRun]:
    """`ams spec load` of each store of `fixtures/cases/`, each laid under its own name in one folder, which the first run lays with the schema."""
    runs = []
    for folder in sorted(path for path in SPEC_CASES.iterdir() if path.is_dir()):
        files = {
            f"{folder.name}/{path.relative_to(folder).as_posix()}": path.read_bytes()
            for path in sorted(folder.rglob("*"))
            if path.is_file() and path.name not in ("case.json", "expected.json")
        }
        if not runs:
            files.update({f"schema/{path.name}": path.read_bytes() for path in sorted(SCHEMA.glob("*.json"))})
        case = json.loads((folder / "case.json").read_text(encoding="utf-8"))
        store = f"{AT}/{folder.name}"
        omissions = (
            f"--omissions={store}/ligature-omissions.yaml" if case.get("omissions") else "--no-omissions"
        )
        arguments = [
            "load",
            f"{store}/runes",
            f"{store}/script.yaml",
            f"{AT}/schema",
            f"--glyphs={store}/punctuation.yaml",
            omissions,
            f"--root={store}",
        ]
        runs.append(
            _run(f"spec-blood/fixtures/cases/{folder.name}", "spec", arguments, files, goes_on=bool(runs))
        )
    return runs


def program_runs(scratch: Path) -> list[ProgramRun]:
    """Every run this module lays, command by command. `scratch` is unused: these runs need no build."""
    del scratch
    return [*chain_runs(), *inventory_runs(), *explain_runs(), *pin_runs(), *spec_runs()]
