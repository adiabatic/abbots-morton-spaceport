"""The Rust crates hold copies of fixtures that the engine suite and the Blood packages read elsewhere, and their own tests read them: this holds each copy to the fixture it is a copy of. This file goes when the crates do; a test is skipped where its crate is not."""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import make_compile_readings

ENGINE = Path(__file__).resolve().parent
BUILD_CRATE = ENGINE / "build-rs"
SWEEP_CRATE = ENGINE / "sweep-rs"
SWEEP_FIXTURES = ENGINE / "sweep-blood" / "fixtures"
# Each copy in the build crate, a file or a folder under its `tests/`, with the fixture under `engine/build-blood/fixtures/` it is a copy of and patterns for the names either folder may hold alone. Left out, since they are not equal: `table-build/kernel.sh` and `table-gates/kernel.sh`, the stand-ins for the kernel, of which the package's start fewer processes, and `sweep-facts/`, where each language's tests have their own cases.
BUILD_COPIES: dict[str, tuple[str, ...]] = {
    "fixtures/check-sets": ("check-sets", "altered.json", "altered-tables.json"),
    "fixtures/compile/glyph_data/metadata.yaml": ("compile/glyph_data/metadata.yaml",),
    "fixtures/emit/every-set": ("emit/every-set",),
    "fixtures/emit/letters": ("emit/letters",),
    "fixtures/emit/narrowed": ("emit/narrowed",),
    "fixtures/glyph-chain": ("glyph-chain", "golden"),
    "fixtures/intent": ("intent", "golden"),
    "fixtures/kern-inventory": ("kern-inventory", "*/golden"),
    "fixtures/mini-spec.json": ("mini-spec.json",),
    "fixtures/outgoing": ("outgoing", "spec.json"),
    "fixtures/readback": ("whole-read-backs", "golden", "wrong-fonts.json.gz"),
    "fixtures/windows-parts": ("windows-parts", "packed"),
    "golden/after-tables": ("mini-build-golden", "kern-inventory.json"),
    "golden/emit": ("emit/golden",),
    "golden/glyph-chain": ("glyph-chain/golden",),
    "golden/intent": ("intent/golden",),
    **{
        f"golden/kern-inventory/{world.name}": (f"kern-inventory/{world.name}/golden",)
        for world in sorted((ENGINE / "build-blood/fixtures/kern-inventory").iterdir())
        if world.is_dir()
    },
    "golden/mini-explain.golden": ("explain/mini-explain.golden",),
    "golden/mini-probe.golden": ("explain/mini-probe.golden",),
    "golden/readback": ("whole-read-backs/golden",),
    "golden/windows-parts": ("windows-parts/packed",),
}
# The same for the sweep crate, each fixture under `engine/`. The names held alone are the crate's own goldens, and the pins' answer, which the package keeps gzipped, with its hand-written verdicts.
SWEEP_COPIES: dict[str, tuple[str, ...]] = {
    "fixtures/control-plane/py-float-repr.txt": ("sweep-blood/fixtures/py-float-repr.txt",),
    "fixtures/golden": ("sweep-blood/fixtures/pins", "answer.json", "answer.json.gz", "verdicts.txt"),
    "fixtures/grammar/corpus.txt": ("sweep-blood/fixtures/expect-strings.txt",),
    "fixtures/review-corpus": ("fixtures/review-corpus", "outlines/shapes.json"),
    "fixtures/review-units/spec.json": ("build-blood/fixtures/mini-spec.json",),
    "fixtures/snapshot": ("fixtures/snapshot", "golden"),
    "fixtures/sweep-mini": ("fixtures/sweep-mini",),
    "golden/sweep-run": ("fixtures/sweep-runs", "targeted-plan-toy.json"),
}
COPIES = [
    *(
        (BUILD_CRATE, copy, f"build-blood/fixtures/{held}", alone)
        for copy, (held, *alone) in BUILD_COPIES.items()
    ),
    *((SWEEP_CRATE, copy, held, alone) for copy, (held, *alone) in SWEEP_COPIES.items()),
]


def _tests(crate: Path) -> Path:
    """The crate's `tests/`; a tree without the crate skips the test."""
    if not crate.is_dir():
        pytest.skip(f"{crate.name} is not in this tree")
    return crate / "tests"


def _files(root: Path, alone: Sequence[str]) -> dict[str, bytes]:
    """Every file under `root` by its path there, or `root` itself when it is a file, less what matches a pattern of `alone` and what lies under it."""
    if root.is_file():
        return {"": root.read_bytes()}
    found = {path.relative_to(root).as_posix(): path for path in root.rglob("*") if path.is_file()}
    return {
        name: path.read_bytes()
        for name, path in found.items()
        if not any(fnmatchcase(name, one) or fnmatchcase(name, f"{one}/*") for one in alone)
    }


@pytest.mark.parametrize(
    "crate, copy, fixture, alone", COPIES, ids=[f"{crate.name}-{copy}" for crate, copy, _, _ in COPIES]
)
def test_a_crates_copy_is_the_fixture(crate, copy, fixture, alone):
    held, copied = _files(ENGINE / fixture, alone), _files(_tests(crate) / copy, alone)
    assert held
    assert sorted(held) == sorted(copied)
    assert [file for file in held if held[file] != copied[file]] == []


def test_the_crates_table_of_current_cases_is_the_packages():
    """The two tables differ only in `about`, which names each language's own reader."""
    tables = [
        json.loads((root / "current-cases.json").read_text(encoding="utf-8"))
        for root in (SWEEP_FIXTURES, _tests(SWEEP_CRATE) / "fixtures")
    ]
    for table in tables:
        del table["about"]
    assert tables[0] == tables[1]


def _registrations(table: dict[str, Any] | None) -> dict[str, Any] | None:
    """Each feature of a read GSUB or GPOS with its lookups, and each lookup's type and how many subtables it has."""
    return table and {
        "features": [
            [record["FeatureTag"], record["Feature"]["LookupListIndex"]]
            for record in table["FeatureList"]["FeatureRecord"]
        ],
        "lookups": [
            [lookup["LookupType"], len(lookup["SubTable"])] for lookup in table["LookupList"]["Lookup"]
        ],
    }


@pytest.mark.parametrize("case", make_compile_readings.CASES)
def test_the_crates_readings_agree_with_the_compile_readings(case):
    """The build crate's `golden/compile/<case>.json` is what fontTools read in a fontTools build of the case's inputs, and `engine/fixtures/compile/<case>.json` what it reads in the program's font, so the two differ where `compile.rs` holds a difference as intended: the version and `fsSelection` bit 7 of `OS/2`, no name ID 19 under (0, 4), and Mono's `usMaxContext`. The glyphs and the layout that Mono takes from Departure Mono are in the crate's reading alone."""
    crate = json.loads((_tests(BUILD_CRATE) / "golden" / "compile" / f"{case}.json").read_text("utf-8"))
    held = json.loads((make_compile_readings.OUT / f"{case}.json").read_text("utf-8"))
    for style, theirs in crate.items():
        ours = held["both"] | held[style]
        assert ours["glyph_order"] == theirs["glyph_order"]
        for name, glyph in ours["glyphs"].items():
            assert {key: glyph[key] for key in ("advance", "lsb", "contours")} == theirs["glyphs"][name]
        assert (ours["glyphs"].keys() == theirs["glyphs"].keys()) == (case != "mono")
        assert ours["cmap"]["mapping"] == {
            f"{int(code, 16):04X}": name for code, name in theirs["cmap"].items()
        }
        assert [[int(at, 16), int(code, 16), name] for at, code, name in ours["cmap"]["sequences"]] == theirs[
            "uvs"
        ]
        assert ours["names"] == [record for record in theirs["names"] if record[:4] != [0, 4, 0, 19]]

        ours["head"]["fontRevision"] = round(ours["head"]["fontRevision"] * 65536)
        theirs["os2"] |= {"version": 4, "fsSelection": theirs["os2"]["fsSelection"] | 0x80}
        if case == "mono":
            theirs["os2"]["usMaxContext"] = theirs["layout_max_context"]
        for table, fields in (("head", "head"), ("hhea", "hhea"), ("OS/2", "os2"), ("post", "post")):
            assert {key: ours[table][key] for key in theirs[fields]} == theirs[fields]
        top = ours["CFF"]["top"]
        assert theirs["cff"] == {
            "font_name": ours["CFF"]["names"][0],
            "full_name": top["FullName"],
            "family_name": top["FamilyName"],
            "font_bbox": top["FontBBox"],
        }
        if case != "mono":
            classes = ours["GDEF"]["GlyphClassDef"] if "GDEF" in ours else None
            assert theirs["layout"] == {
                "GSUB": _registrations(ours.get("GSUB")),
                "GPOS": _registrations(ours.get("GPOS")),
                "GDEF": classes
                and {name: int(one) for one, names in classes.items() for name in names.split(" ")},
            }


def test_the_crates_finder_fixtures_are_what_their_writer_writes():
    """The sweep crate's own fixtures of the corpus build's finder and the accept's sweep are what its `make_review_units.py` writes, beside `letters.json`, which is written by hand."""
    path = _tests(SWEEP_CRATE) / "fixtures" / "make_review_units.py"
    loader = importlib.util.spec_from_file_location(path.stem, path)
    assert loader is not None and loader.loader is not None
    writer = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(writer)
    written = writer.files()
    held = _files(path.parent / "review-units", ["letters.json"])
    assert held == written
