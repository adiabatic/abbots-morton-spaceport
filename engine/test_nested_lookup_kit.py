"""Tests for `engine/tools/nested_lookup_kit.py`. The case fonts are shaped with HarfBuzz through uharfbuzz, whose shaper is the `ot` shaper the kit's script takes as its reference, and the built font is stood in for by the frozen mini font, so no test needs a build. No test runs `windows_check.ps1`: the suite has no PowerShell, so the script is held only to the kit's file names, the marker the data files share with it, and plain ASCII."""

import dataclasses
import hashlib
import itertools
import re
import zipfile
from pathlib import Path
from typing import Any

import pytest
import uharfbuzz as hb
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.ttLib import TTFont

from engine.pipeline import conform
from engine.pipeline.alphabet import ALPHABET
from engine.pipeline.coretext_smoke import FEATURE_CONFIGURATIONS
from engine.tools import nested_lookup_kit as kit

REPO_ROOT = Path(__file__).resolve().parents[1]
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
KIT_NAME = "nested-lookup-kit"
TEXTS = 40
SEED = 11
CASES = kit.cases()
NESTING = [case for case in CASES if case.nested]
# The cases with a rule that reads the raw `p` behind the input, in the outer lookup or a nested one.
BACKTRACK = [
    case
    for case in CASES
    if any(rule.lookup == kit.S_RAW for chain in (case.outer, *case.nested) for rule in chain.rules)
]
# The tables `copy_renamed` rewrites: the two that hold names, and `head` for the file's checksum.
RENAMED_TABLES = ("name", "CFF ", "head")


@pytest.fixture(scope="module")
def written(build_once) -> Path:
    """A kit of the frozen mini font, with a short list of texts, written once a run (`build_once`)."""
    root = build_once(
        "nested-lookup-kit", lambda root: kit.write_kit(MINI_FONT, root / KIT_NAME, texts=TEXTS, seed=SEED)
    )
    return root / KIT_NAME


def _shape(font_path: Path, codepoints: list[int]) -> tuple[str, ...]:
    """Return the glyph names HarfBuzz gives the code points in the font at `font_path`, with `calt` asked for as the kit's script asks for it."""
    with TTFont(str(font_path)) as font:
        names = font.getGlyphOrder()
    hb_font = hb.Font(hb.Face(hb.Blob.from_file_path(str(font_path))))
    buffer = hb.Buffer()
    buffer.add_str("".join(chr(codepoint) for codepoint in codepoints))
    buffer.guess_segment_properties()
    hb.shape(hb_font, buffer, {"calt": True})
    return tuple(names[info.codepoint] for info in buffer.glyph_infos)


def _shape_case(case: kit.Case, directory: Path, text: str) -> tuple[str, ...]:
    """Build `case`'s font under `directory` and return the names HarfBuzz gives `text`, a string of the cases' tokens."""
    path = directory / f"{case.name}.ttf"
    if not path.exists():
        kit.build_case_font(case).save(str(path))
    return _shape(path, [kit.TOKENS[token] for token in text.split()])


def _rows(kit_dir: Path) -> list[list[str]]:
    return [line.split("\t") for line in (kit_dir / kit.CASES_FILE).read_text(encoding="utf-8").splitlines()]


def _files(kit_dir: Path) -> dict[str, bytes]:
    return {
        path.relative_to(kit_dir).as_posix(): path.read_bytes()
        for path in sorted(kit_dir.rglob("*"))
        if path.is_file()
    }


def _without_context(chain: kit.ChainLookup) -> kit.ChainLookup:
    """Return the chain as a shaper that kept the context from it would apply it: without its rules that read a backtrack or a lookahead, none of which can match where there is nothing to read."""
    return dataclasses.replace(
        chain, rules=tuple(rule for rule in chain.rules if not rule.backtrack and not rule.lookahead)
    )


def _context_free_outcome(chain: kit.ChainLookup) -> str:
    """Return the glyph the chain's rule with no context gives `a`."""
    (rule,) = [rule for rule in chain.rules if not rule.backtrack and not rule.lookahead]
    return kit.SINGLE[rule.lookup][1]


class TestTheCases:
    def test_every_row_of_cases_tsv_is_what_harfbuzz_gives_the_kits_font(self, written):
        """The expectations the Windows shapers are held to are HarfBuzz's own: every row of the written `cases.tsv` that has one, shaped from its code-point column in the font the row names, gives the row's names. The code points are the text's tokens, so the text a result line prints is the text shaped."""
        rows = _rows(written)
        wrong = []
        for name, _group, text, unicodes, want in rows:
            codepoints = [int(item.removeprefix("U+"), 16) for item in unicodes.split(",")]
            assert codepoints == [kit.TOKENS[token] for token in text.split()], (name, text)
            got = "|".join(_shape(written / kit.CASE_FONTS_DIR / f"{name}.ttf", codepoints))
            if want != kit.NONE and got != want:
                wrong.append((name, text, want, got))
        assert not wrong
        assert sum(want != kit.NONE for *_, want in rows) > len(CASES)

    def test_the_kit_has_one_font_a_case_and_the_rows_of_every_case_in_order(self, written):
        assert len({case.name for case in CASES}) == len(CASES)
        assert sorted(path.name for path in (written / kit.CASE_FONTS_DIR).iterdir()) == sorted(
            f"{case.name}.ttf" for case in CASES
        )
        assert _rows(written) == [list(row) for case in CASES for row in kit.case_rows(case)]
        assert all(case.tests for case in CASES)

    def test_only_the_zwnj_controls_have_no_expectation(self):
        """A row without an expectation checks nothing in any shaper, so only the rows with a ZWNJ inside the context, where shapers differ, go without one, and they sit in the control group, which the README tells the reader to set aside."""
        for case in CASES:
            for text, names in case.tests:
                assert (names is None) == ("zwnj" in text.split()), (case.name, text)
                assert names is not None or case.group == "control", (case.name, text)

    @pytest.mark.parametrize("case", NESTING, ids=lambda case: case.name)
    def test_a_nesting_case_gives_another_name_when_a_nested_lookup_reads_no_context(self, case, tmp_path):
        """A case's `a.hit` rows cannot pass in a shaper that keeps the context from a nested lookup. The twin fonts say what such a shaper gives: for each depth, a twin whose nested lookups from that depth on have lost their rules that read a backtrack or a lookahead gives, on every row that expects `a.hit`, the name that depth's rule with no context gives instead, which is another name. The last twin, which cuts only the deepest nested lookup, the one whose context rule gives `a.hit`, gives every other row the names the case expects, so no other row turns on the rule under test. Each case has an `a.hit` row, and each outside the controls a row that expects another name, which a font that gave `a.hit` everywhere would fail."""
        hits = [(text, names) for text, names in case.tests if names is not None and "a.hit" in names]
        others = [(text, names) for text, names in case.tests if names is not None and "a.hit" not in names]
        assert hits
        assert others or case.group == "control"
        for depth in range(len(case.nested)):
            blind = dataclasses.replace(
                case,
                name=f"{case.name}_blind{depth}",
                nested=(*case.nested[:depth], *map(_without_context, case.nested[depth:])),
            )
            fallback = _context_free_outcome(case.nested[depth])
            assert fallback != "a.hit"
            for text, names in hits:
                expected = tuple(fallback if name == "a.hit" else name for name in names)
                assert _shape_case(blind, tmp_path, text) == expected, (depth, text)
            if depth == len(case.nested) - 1:
                for text, names in others:
                    assert _shape_case(blind, tmp_path, text) == names, text

    @pytest.mark.parametrize("case", BACKTRACK, ids=lambda case: case.name)
    def test_a_backtrack_case_gives_another_name_when_the_backtrack_is_read_unsubstituted(
        self, case, tmp_path
    ):
        """A case that reads `p.set` behind the input cannot pass in a shaper that shows a lookup the backtrack as it stood before the pass. In a twin whose outer lookup has no rule for `p`, so that the `p` stays raw, every row that expects `a.hit` gives `a.raw` after a raw `p`."""
        raw = dataclasses.replace(
            case,
            name=f"{case.name}_raw",
            outer=dataclasses.replace(
                case.outer, rules=tuple(rule for rule in case.outer.rules if rule.input != "p")
            ),
        )
        hits = [(text, names) for text, names in case.tests if names is not None and "a.hit" in names]
        assert hits
        for text, names in hits:
            assert "p.set" in names
            expected = tuple({"a.hit": "a.raw", "p.set": "p"}.get(name, name) for name in names)
            assert _shape_case(raw, tmp_path, text) == expected, text

    @pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
    def test_a_saved_case_font_has_the_formats_and_wrapping_its_case_names(self, case, tmp_path):
        """The groups claim lookup shapes, and shaping alone cannot tell one chained-context format from another. Read back from the saved font, each chained-context lookup of a case is Extension-wrapped only where the case says so, every subtable of it has the case's format, and `calt` holds the outer lookup alone, so nothing but the outer lookup's records reaches a nested one."""
        path = tmp_path / f"{case.name}.ttf"
        kit.build_case_font(case).save(str(path))
        with TTFont(str(path)) as font:
            gsub = font["GSUB"].table  # pyright: ignore[reportAttributeAccessIssue]
            lookups = gsub.LookupList.Lookup
            assert len(lookups) == kit.FIRST_NESTED + len(case.nested)
            assert [
                (record.FeatureTag, record.Feature.LookupListIndex)
                for record in gsub.FeatureList.FeatureRecord
            ] == [("calt", [kit.OUTER])]
            chains = [(kit.OUTER, case.outer), *enumerate(case.nested, start=kit.FIRST_NESTED)]
            for index, chain in chains:
                lookup = lookups[index]
                assert lookup.LookupType == (7 if chain.extension else 6), index
                inner = [
                    subtable.ExtSubTable if chain.extension else subtable for subtable in lookup.SubTable
                ]
                assert inner and all(
                    type(subtable).__name__ == "ChainContextSubst" for subtable in inner
                ), index
                assert {subtable.Format for subtable in inner} == {chain.format}, index

    def test_the_cases_cover_what_the_kit_asks(self):
        """The kit asks about lookahead of one to four glyphs in each nested format, backtrack in each nested format, the outer lookup in each format, Extension on either or both lookups, and nesting two and three levels deep. One control has no nesting."""
        by_group: dict[str, list[kit.Case]] = {}
        for case in CASES:
            by_group.setdefault(case.group, []).append(case)
        assert set(by_group) == {"lookahead", "backtrack", "outer format", "extension", "depth", "control"}
        assert {
            (case.nested[0].format, len(case.nested[0].rules[0].lookahead)) for case in by_group["lookahead"]
        } == set(itertools.product((1, 2, 3), (1, 2, 3, 4)))
        assert {case.nested[0].format for case in by_group["backtrack"]} == {1, 2, 3}
        assert all(case.nested[0].rules[0].backtrack == ("p.set",) for case in by_group["backtrack"])
        assert {case.outer.format for case in CASES if case.nested} == {1, 2, 3}
        assert {(case.outer.extension, case.nested[0].extension) for case in by_group["extension"]} == {
            (False, True),
            (True, False),
            (True, True),
        }
        assert {len(case.nested) for case in by_group["depth"]} == {2, 3}
        assert [case.name for case in CASES if not case.nested] == ["direct_bkL4"]


class TestTheKit:
    def test_the_kit_holds_what_its_readme_lists(self, written):
        """The README's "What is in the kit" section names one path a line, and the kit holds those and nothing else but the README: every file it names, and the case fonts under the directory it names."""
        readme = (written / kit.README_NAME).read_text(encoding="ascii")
        section = readme.split("What is in the kit\n", 1)[1].split("Reading the output\n", 1)[0]
        listed = {
            match.group(1).replace("\\", "/").rstrip("/")
            for match in re.finditer(r"^(\S+): ", section, flags=re.MULTILINE)
        }
        fonts = f"{kit.CASE_FONTS_DIR}/"
        held = {fonts.rstrip("/") if name.startswith(fonts) else name for name in _files(written)}
        assert listed == held - {kit.README_NAME}
        assert held == {
            kit.SCRIPT_NAME,
            kit.README_NAME,
            kit.CASE_FONTS_DIR,
            kit.CASES_FILE,
            kit.REAL_FONT,
            kit.SOURCE_FILE,
            kit.TEXTS_FILE,
            kit.FEATURES_FILE,
        }

    def test_the_script_and_the_readme_are_the_files_beside_the_tool(self, written):
        assert (written / kit.SCRIPT_NAME).read_bytes() == kit.SCRIPT_SOURCE.read_bytes()
        assert (written / kit.README_NAME).read_bytes() == kit.README_SOURCE.read_bytes()

    def test_the_script_reads_the_kits_files_by_their_names(self, written):
        """The script cannot be run here, so this holds it to the kit as text. The names it joins into paths are the path parts of the kit's data files and the `results.txt` it writes, so it reads no file the kit lacks and leaves none unread, it finds a case font by the `.ttf` suffix the kit's fonts have, and it tests the two data files' empty marker as the tool writes it."""
        script = (written / kit.SCRIPT_NAME).read_text(encoding="ascii")
        joined = set(re.findall(r'Join-Path \$\w+ "([^"]+)"', script))
        data_files = (kit.CASES_FILE, kit.REAL_FONT, kit.SOURCE_FILE, kit.TEXTS_FILE, kit.FEATURES_FILE)
        parts = {part for name in (*data_files, kit.CASE_FONTS_DIR) for part in name.split("/")}
        assert joined == parts | {"results.txt"}
        assert '($name + ".ttf")' in script
        assert all(path.suffix == ".ttf" for path in (written / kit.CASE_FONTS_DIR).iterdir())
        assert f'$want -eq "{kit.NONE}"' in script
        assert f'$features -ne "{kit.NONE}"' in script

    @pytest.mark.parametrize("source", [kit.SCRIPT_SOURCE, kit.README_SOURCE], ids=lambda path: path.name)
    def test_the_script_and_the_readme_are_ascii_with_bare_line_feeds(self, source):
        """Windows PowerShell reads a script with no byte-order mark in the system's code page, so a character outside ASCII in it would be read as another."""
        content = source.read_bytes()
        assert content.isascii()
        assert b"\r" not in content
        assert content.endswith(b"\n")

    def test_the_feature_settings_are_the_smoke_configurations(self, written):
        """`features.tsv` is `coretext_smoke.FEATURE_CONFIGURATIONS` and no list of the tool's own: one row a configuration, in order, the configuration with no features asking for none, and every other naming the font's standing features ahead of its own. The configurations are every one the font is accepted under (`conform.ACCEPTANCE_CONFIGS`)."""
        rows = [
            tuple(line.split("\t"))
            for line in (written / kit.FEATURES_FILE).read_text(encoding="ascii").splitlines()
        ]
        standing = kit.standing_features(MINI_FONT)
        assert standing == ("calt",)
        assert rows == [
            (label, ",".join((*standing, *tags)) if tags else kit.NONE)
            for label, tags in FEATURE_CONFIGURATIONS
        ]
        assert sorted(label for label, _ in rows) == sorted(conform.ACCEPTANCE_CONFIGS)
        assert [features for label, features in rows if label == "default"] == [kit.NONE]

    def test_a_stylistic_set_is_never_asked_for_alone(self, tmp_path):
        """DirectWrite applies only the features it is handed once it is handed any. So the features a shaper applies unasked, which are a font's GSUB features that no configuration asks for, go beside every stylistic set a setting asks for: `calt` and `ccmp` in a font that has both, as the built font does."""
        font = kit.build_case_font(CASES[0])
        del font["GSUB"]
        addOpenTypeFeaturesFromString(
            font,
            "feature ccmp { sub a by b; } ccmp;\nfeature calt { sub b by c; } calt;\n"
            "feature ss03 { sub c by d; } ss03;\nfeature ss10 { sub d by e; } ss10;\n",
        )
        path = tmp_path / "features.ttf"
        font.save(str(path))
        standing = kit.standing_features(path)
        assert standing == ("calt", "ccmp")
        settings = dict(kit.feature_settings(standing))
        assert settings["default"] == kit.NONE
        assert settings["ss03"] == "calt,ccmp,ss03"
        assert settings["ss03+ss05"] == "calt,ccmp,ss03,ss05"
        assert all(value.startswith("calt,ccmp,") for label, value in settings.items() if label != "default")

    def test_the_texts_are_the_seeds_and_stay_inside_the_alphabet(self, written):
        """The same count and seed give the same texts and another seed gives others. Every text has one to `MAX_SYMBOLS` symbols of the build's alphabet, and a long list has every length and every symbol, ZWNJ among them. The kit's `texts.txt` is those texts in UTF-8, one a line, with no byte-order mark and no carriage return, either of which `hb-shape --text-file` would shape."""
        texts = kit.random_texts(4000, SEED)
        assert texts == kit.random_texts(4000, SEED)
        assert texts != kit.random_texts(4000, SEED + 1)
        assert texts[:TEXTS] == kit.random_texts(TEXTS, SEED)
        assert {len(text) for text in texts} == set(range(1, kit.MAX_SYMBOLS + 1))
        assert {ord(symbol) for text in texts for symbol in text} == set(ALPHABET)
        assert kit.ZWNJ in ALPHABET
        assert kit.random_texts(50, SEED, alphabet=(0x61, 0x62)) == kit.random_texts(
            50, SEED, alphabet=(0x62, 0x61)
        )
        assert {symbol for text in kit.random_texts(50, SEED, alphabet=(0x61, 0x62)) for symbol in text} == {
            "a",
            "b",
        }
        written_texts = (written / kit.TEXTS_FILE).read_bytes()
        assert written_texts == "".join(f"{text}\n" for text in kit.random_texts(TEXTS, SEED)).encode("utf-8")
        assert b"\r" not in written_texts and not written_texts.startswith(b"\xef\xbb\xbf")

    def test_the_copied_font_keeps_its_gsub_bytes_and_every_table_but_its_names(self, written):
        """The font part 2 shapes is the build's: every table of the copy but the two that hold names is the source's byte for byte, GSUB among them, and `head` differs only in the file's checksum."""
        with TTFont(str(MINI_FONT)) as source, TTFont(str(written / kit.REAL_FONT)) as copy:
            assert copy.getTableData("GSUB") == source.getTableData("GSUB")
            assert sorted(copy.keys()) == sorted(source.keys())
            assert copy.getGlyphOrder() == source.getGlyphOrder()
            for tag in source.keys():
                if tag not in (*RENAMED_TABLES, "GlyphOrder"):
                    assert copy.getTableData(tag) == source.getTableData(tag), tag
            # Bytes 8 to 12 of `head` are checkSumAdjustment.
            head, source_head = copy.getTableData("head"), source.getTableData("head")
            assert head[:8] + head[12:] == source_head[:8] + source_head[12:]

    def test_the_copied_font_carries_names_no_other_font_has(self, written):
        """A shaper that resolves a font by name could draw from an installed copy of the released font, whose names the build shares. No family, full, unique or PostScript name of the copy is the source's, on any platform's records or in the `CFF ` table, and each is the kit's."""
        with TTFont(str(MINI_FONT)) as source, TTFont(str(written / kit.REAL_FONT)) as copy:
            postscript = f"{kit.KIT_FAMILY}-Regular"
            wanted = {1: kit.KIT_FAMILY, 3: postscript, 4: f"{kit.KIT_FAMILY} Regular", 6: postscript}
            records = copy["name"].names  # pyright: ignore[reportAttributeAccessIssue]
            source_records = source["name"].names  # pyright: ignore[reportAttributeAccessIssue]
            assert len(records) == len(source_records)
            assert {record.nameID for record in records} >= set(wanted)
            for record, source_record in zip(records, source_records):
                if record.nameID in wanted:
                    assert record.toUnicode() == wanted[record.nameID]
                    assert record.toUnicode() != source_record.toUnicode()
                else:
                    assert record.toUnicode() == source_record.toUnicode()
            cff = copy["CFF "].cff  # pyright: ignore[reportAttributeAccessIssue]
            source_cff = source["CFF "].cff  # pyright: ignore[reportAttributeAccessIssue]
            assert cff.fontNames == [postscript] != source_cff.fontNames
            assert (cff.topDictIndex[0].FullName, cff.topDictIndex[0].FamilyName) == (
                wanted[4],
                kit.KIT_FAMILY,
            )

    def test_source_txt_names_the_build_the_font_is_a_copy_of(self, written):
        digest = hashlib.sha256(MINI_FONT.read_bytes()).hexdigest()
        with TTFont(str(MINI_FONT)) as source:
            names: Any = source["name"]
            full, version = names.getDebugName(4), names.getDebugName(5)
        assert (written / kit.SOURCE_FILE).read_text(
            encoding="utf-8"
        ) == f"{full}, {version}, sha256 {digest}\n"

    def test_a_kit_and_its_zip_are_the_same_bytes_on_a_second_run(self, written, tmp_path):
        """The same font, text count and seed give the same kit and the same archive, so a kit on an issue can be held to the tree and build it came from. The archive holds the kit's files under the directory's name and nothing else."""
        again = kit.write_kit(MINI_FONT, tmp_path / "again" / KIT_NAME, texts=TEXTS, seed=SEED)
        first = kit.write_kit(MINI_FONT, tmp_path / "first" / KIT_NAME, texts=TEXTS, seed=SEED)
        assert _files(again) == _files(first) == _files(written)
        archive = kit.zip_kit(again)
        assert archive == again.parent / f"{KIT_NAME}.zip"
        assert archive.read_bytes() == kit.zip_kit(first).read_bytes()
        with zipfile.ZipFile(archive) as held:
            assert {name: held.read(name) for name in held.namelist()} == {
                f"{KIT_NAME}/{name}": content for name, content in _files(again).items()
            }

    def test_a_second_run_replaces_a_kit_and_leaves_no_staging_directory(self, tmp_path):
        out = kit.write_kit(MINI_FONT, tmp_path / KIT_NAME, texts=3, seed=SEED)
        (out / "results.txt").write_text("an earlier run's results\n")
        kit.write_kit(MINI_FONT, out, texts=5, seed=SEED)
        assert not (out / "results.txt").exists()
        assert len((out / kit.TEXTS_FILE).read_text(encoding="utf-8").splitlines()) == 5
        assert [path.name for path in tmp_path.iterdir()] == [KIT_NAME]

    def test_a_directory_that_is_no_kit_is_refused_and_left_alone(self, tmp_path):
        """`write_kit` deletes what is at its output directory, so it takes only a missing path, an empty directory or a kit."""
        out = tmp_path / "notes"
        out.mkdir()
        kit.write_kit(MINI_FONT, out, texts=3, seed=SEED)
        assert (out / kit.SCRIPT_NAME).is_file()
        foreign = tmp_path / "foreign"
        foreign.mkdir()
        (foreign / "keep.txt").write_text("not a kit\n")
        with pytest.raises(kit.KitError, match="not a kit"):
            kit.write_kit(MINI_FONT, foreign, texts=3, seed=SEED)
        assert [path.name for path in foreign.iterdir()] == ["keep.txt"]
        with pytest.raises(kit.KitError, match="not a kit"):
            kit.write_kit(MINI_FONT, foreign / "keep.txt", texts=3, seed=SEED)
        assert (foreign / "keep.txt").read_text() == "not a kit\n"

    def test_a_missing_font_is_refused_before_anything_is_written(self, tmp_path):
        """The tool copies a built font and builds none, so a missing one stops it with the path and the build's command, and an earlier kit at the output directory stays."""
        out = kit.write_kit(MINI_FONT, tmp_path / KIT_NAME, texts=3, seed=SEED)
        before = _files(out)
        with pytest.raises(kit.KitError, match="Missing.otf.*engine.pipeline.run_build"):
            kit.write_kit(tmp_path / "Missing.otf", out, texts=3, seed=SEED)
        assert _files(out) == before
        with pytest.raises(SystemExit, match="nested-lookup kit: no font at"):
            kit.main(["--font", str(tmp_path / "Missing.otf"), "--out", str(tmp_path / "other")])
        assert not (tmp_path / "other").exists()

    def test_the_command_writes_the_kit_and_its_zip_and_prints_both(self, tmp_path, capsys):
        out = tmp_path / KIT_NAME
        assert kit.main(["--font", str(MINI_FONT), "--out", str(out), "--texts", "7", "--seed", "5"]) == 0
        assert (out / kit.TEXTS_FILE).read_text(encoding="utf-8").splitlines() == kit.random_texts(7, 5)
        archive = tmp_path / f"{KIT_NAME}.zip"
        with zipfile.ZipFile(archive) as held:
            assert f"{KIT_NAME}/{kit.SCRIPT_NAME}" in held.namelist()
        first, second = capsys.readouterr().out.splitlines()
        assert first.startswith(f"{out}: {len(CASES)} case fonts, 7 texts, a copy of ")
        assert second == str(archive)
