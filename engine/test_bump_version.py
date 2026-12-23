"""Tests for `engine/tools/bump_version.py`, over synthetic git trees: the X.YYY and X.Y.0 forms, what `--check` finds wrong in the version files, FONTLOG.md's newest entry and the released entries, what a bump writes and each refusal, and what `--entry` names or refuses. `uv lock` is replaced by a stand-in that copies pyproject.toml's version into uv.lock."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from engine.tools import bump_version

METADATA = "metadata:\n  font_name: Test\n  version: {version}\n  units_per_em: 550\n"
PYPROJECT = '[project]\nname = "ams"\nversion = "{version}"\nrequires-python = ">=3.14"\n\n[tool.black]\ntarget-version = ["py314"]\n'
LOCK = 'version = 1\n\n[[package]]\nname = "pyyaml"\nversion = "6.0.3"\n\n[[package]]\nname = "ams"\nversion = "{version}"\nsource = {{ virtual = "." }}\n'
FONTLOG = """# Fontlog

Much of it is in the README.

## Changelog

### 17.007

Newest.

### 17.006

Older.

#### Quikscript Senior

- A join.
"""


UNRELEASED = FONTLOG.replace("## Changelog\n\n", "## Changelog\n\n### Unreleased\n\n- Something.\n\n")


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        check=True,
        capture_output=True,
    )


def _write(
    root: Path,
    version: str = "17.007",
    pyproject: str | None = None,
    lock: str | None = None,
    fontlog: str = FONTLOG,
) -> None:
    parsed = bump_version.parse_version(version)
    form = bump_version.pyproject_form(parsed) if parsed else version
    (root / "glyph_data").mkdir(parents=True, exist_ok=True)
    (root / "glyph_data" / "metadata.yaml").write_text(METADATA.format(version=version))
    (root / "pyproject.toml").write_text(PYPROJECT.format(version=pyproject or form))
    (root / "uv.lock").write_text(LOCK.format(version=lock or pyproject or form))
    (root / "FONTLOG.md").write_text(fontlog)


def _commit(root: Path, *tags: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--no-verify", "--allow-empty", "-m", "commit")
    for tag in tags:
        _git(root, "tag", f"release/{tag}")


@pytest.fixture
def root(tmp_path) -> Path:
    """A tree at 17.007, released, whose release tag holds the FONTLOG.md it has, as does 17.006's."""
    root = tmp_path / "root"
    root.mkdir()
    _git(root, "init", "-q")
    _write(root)
    _commit(root, "17.006", "17.007")
    return root


def _lock(root: Path) -> str | None:
    """`uv lock` as far as the tool relies on it: uv.lock's copy of the project's version follows pyproject.toml's."""
    version = bump_version.toml_version((root / "pyproject.toml").read_text(), "[project]")
    lock = root / "uv.lock"
    found = bump_version.toml_version(lock.read_text(), "[[package]]", "ams")
    assert version and found
    lock.write_text(lock.read_text()[: found.start] + version.value + lock.read_text()[found.end :])
    return None


def _run(root: Path, *argv: str, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = bump_version.main(list(argv), root=root, lock=_lock)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def _files(root: Path) -> dict[str, str]:
    return {
        rel: (root / rel).read_text()
        for rel in ("glyph_data/metadata.yaml", "pyproject.toml", "uv.lock", "FONTLOG.md")
    }


class TestTheForms:
    @pytest.mark.parametrize(
        ("metadata", "pyproject"),
        [("17.007", "17.7.0"), ("10.000", "10.0.0"), ("9.010", "9.10.0"), ("1.999", "1.999.0")],
    )
    def test_pyproject_writes_x_yyy_as_x_y_0(self, metadata, pyproject):
        version = bump_version.parse_version(metadata)
        assert version is not None
        assert bump_version.pyproject_form(version) == pyproject
        assert bump_version.metadata_form(version) == metadata

    @pytest.mark.parametrize("text", ["17.7", "17.0070", "v17.007", "17.007.0", ""])
    def test_only_a_whole_number_and_three_decimals_is_a_version(self, text):
        assert bump_version.parse_version(text) is None

    def test_minor_adds_a_thousandth_and_major_takes_the_next_whole_number(self):
        assert bump_version.successor((17, 7), "minor") == (17, 8)
        assert bump_version.successor((17, 7), "major") == (18, 0)

    def test_the_metadata_version_is_read_as_written(self, root):
        assert bump_version.metadata_version(root) == "17.007"


class TestCheck:
    def test_an_agreeing_tree_passes(self, root, capsys):
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 0
        assert out.startswith("17.007: ")

    def test_a_pyproject_version_that_disagrees_is_named_with_its_line_and_the_form_it_should_take(
        self, root, capsys
    ):
        _write(root, pyproject="17.6.0")
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert (
            "pyproject.toml:3: version 17.6.0 disagrees with glyph_data/metadata.yaml's 17.007, which it writes as 17.7.0"
            in out
        )

    def test_a_lock_behind_pyproject_asks_for_uv_lock(self, root, capsys):
        _write(root, lock="17.6.0")
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "uv.lock:9: the project's version 17.6.0 is not pyproject.toml's 17.7.0; run `uv lock`" in out

    def test_another_package_in_the_lock_is_not_the_project(self, root, capsys):
        (root / "uv.lock").write_text('version = 1\n\n[[package]]\nname = "pyyaml"\nversion = "17.7.0"\n')
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "uv.lock: has no [[package]] block with a version for ams" in out

    def test_a_metadata_version_not_of_the_x_yyy_form_is_named(self, root, capsys):
        _write(root, version="17.7", pyproject="17.7.0")
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "glyph_data/metadata.yaml:3: version `17.7` is not X.YYY" in out

    def test_a_newest_entry_behind_the_version_asks_for_the_version_s_heading(self, root, capsys):
        _write(root, version="17.008")
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert (
            "FONTLOG.md:7: the newest entry is `### 17.007`, but glyph_data/metadata.yaml's version is 17.008; open `### 17.008`"
            in out
        )

    def test_a_newest_entry_ahead_of_the_version_points_at_the_bump(self, root, capsys):
        _write(root, fontlog=FONTLOG.replace("## Changelog\n", "## Changelog\n\n### 17.008\n"))
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert (
            "the newest entry is `### 17.008`, but glyph_data/metadata.yaml's version is 17.007, and an entry opens only with its version's bump"
            in out
        )

    def test_an_unreleased_entry_may_stand_above_the_version_s(self, root, capsys):
        _write(root, fontlog=UNRELEASED)
        assert _run(root, "--check", capsys=capsys)[0] == 0
        _write(root, version="17.008", fontlog=UNRELEASED)
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "FONTLOG.md:11: the newest entry is `### 17.007`, but" in out

    @pytest.mark.parametrize("above", ["", "### Unreleased\n\n- First.\n\n"])
    def test_an_unreleased_entry_under_another_is_named(self, root, capsys, above):
        fontlog = FONTLOG.replace("### 17.007", f"{above}### 17.007").replace(
            "### 17.006", "### Unreleased\n\n- Lost.\n\n### 17.006"
        )
        _write(root, fontlog=fontlog)
        line = fontlog[: fontlog.rindex("### Unreleased")].count("\n") + 1
        for argv in ("--check", "minor"):
            code, out = _run(root, argv, capsys=capsys)
            assert code == 1
            assert f"FONTLOG.md:{line}: `### Unreleased` stands under another entry" in out
        assert _files(root)["FONTLOG.md"] == fontlog

    def test_a_fontlog_without_a_changelog_heading_is_named(self, root, capsys):
        _write(root, fontlog="# Fontlog\n\n### 17.007\n")
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "FONTLOG.md: has no `## Changelog` heading" in out

    def test_a_tree_outside_git_cannot_list_its_releases(self, tmp_path, capsys):
        _write(tmp_path)
        code, out = _run(tmp_path, "--check", capsys=capsys)
        assert code == 1
        assert "cannot list the release tags" in out


class TestReleasedEntries:
    def test_a_line_added_to_a_released_entry_is_named_with_its_line_and_tag(self, root, capsys):
        _write(root, fontlog=FONTLOG.replace("Older.\n", "Older.\n\nA later thought.\n"))
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert (
            "FONTLOG.md:11: the 17.006 entry differs from its text at release/17.006, and a released entry never changes"
            in out
        )
        assert "put what changed for the font's users in the commit message" in out

    def test_a_removed_released_entry_is_named(self, root, capsys):
        _write(root, fontlog=FONTLOG.split("### 17.006")[0])
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "FONTLOG.md: the 17.006 entry is missing" in out
        assert "`git show release/17.006:FONTLOG.md`" in out

    def test_the_text_outside_the_entries_and_the_blank_lines_after_one_may_change(self, root, capsys):
        _write(root, fontlog=FONTLOG.replace("Much of it", "Most of it") + "\n\n")
        assert _run(root, "--check", capsys=capsys)[0] == 0

    def test_an_entry_is_compared_with_its_text_at_its_own_tag(self, root, capsys):
        """17.006's tag holds an older FONTLOG.md, without the 17.007 entry, and the 17.007 entry is held to its own tag."""
        _git(root, "tag", "-d", "release/17.006", "release/17.007")
        _write(
            root,
            version="17.006",
            fontlog=FONTLOG.split("### 17.007\n\nNewest.\n\n")[0] + FONTLOG.split("Newest.\n\n")[1],
        )
        _commit(root, "17.006")
        _write(root)
        _commit(root, "17.007")
        assert _run(root, "--check", capsys=capsys)[0] == 0
        _write(root, fontlog=FONTLOG.replace("Newest.", "Newest, edited."))
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "the 17.007 entry differs from its text at release/17.007" in out
        assert "17.006" not in out

    def test_an_entry_edited_after_its_release_is_held_to_its_recorded_digest(
        self, root, capsys, monkeypatch
    ):
        _write(root, fontlog=FONTLOG.replace("Older.", "Older, edited before the freeze."))
        changelog = bump_version.changelog_entries((root / "FONTLOG.md").read_text())
        assert changelog is not None
        edited = next(entry for entry in changelog[1] if entry.version == "17.006")
        monkeypatch.setattr(
            bump_version, "EDITED_AFTER_RELEASE", {"17.006": bump_version.entry_digest(edited)}
        )
        assert _run(root, "--check", capsys=capsys)[0] == 0
        _write(root, fontlog=FONTLOG.replace("Older.", "Older, edited again."))
        code, out = _run(root, "--check", capsys=capsys)
        assert code == 1
        assert "FONTLOG.md:11: the 17.006 entry has changed, and a released entry never changes" in out

    def test_a_released_version_the_tag_logged_nowhere_needs_no_entry(self, root, capsys):
        _git(root, "tag", "release/16.000")
        assert _run(root, "--check", capsys=capsys)[0] == 0


class TestBump:
    def test_minor_writes_the_three_files_and_opens_an_empty_entry_under_the_changelog_heading(
        self, root, capsys
    ):
        before = _files(root)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 0, out
        after = _files(root)
        assert after["glyph_data/metadata.yaml"] == before["glyph_data/metadata.yaml"].replace(
            "17.007", "17.008"
        )
        assert after["pyproject.toml"] == before["pyproject.toml"].replace('"17.7.0"', '"17.8.0"')
        assert after["uv.lock"] == before["uv.lock"].replace('"17.7.0"', '"17.8.0"')
        assert after["FONTLOG.md"] == FONTLOG.replace("## Changelog\n\n", "## Changelog\n\n### 17.008\n\n")
        assert "FONTLOG.md:7: opened `### 17.008`" in out
        assert "since release/17.007" in out
        assert _run(root, "--check", capsys=capsys)[0] == 0

    def test_a_bump_sets_the_copyright_year_to_the_year_it_runs_in(self, root, capsys, monkeypatch):
        """The metadata's `copyright_year`, which the build writes into the fonts' copyright notice, becomes the year the bump runs in, beside the version, and is left as it is when it names that year already."""
        text = METADATA.format(version="17.007") + "  copyright: © T\n  copyright_year: 2025\n"
        (root / "glyph_data" / "metadata.yaml").write_text(text)
        monkeypatch.setattr(bump_version, "current_year", lambda: 2027)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 0, out
        assert _files(root)["glyph_data/metadata.yaml"] == text.replace("17.007", "17.008").replace(
            "2025", "2027"
        )
        assert "glyph_data/metadata.yaml: copyright_year 2025 -> 2027" in out
        _commit(root, "17.008")
        code, out = _run(root, "major", capsys=capsys)
        assert code == 0, out
        assert "copyright_year" not in out
        assert "copyright_year: 2027\n" in _files(root)["glyph_data/metadata.yaml"]

    def test_major_takes_the_next_whole_number(self, root, capsys):
        assert _run(root, "major", capsys=capsys)[0] == 0
        files = _files(root)
        assert "version: 18.000\n" in files["glyph_data/metadata.yaml"]
        assert 'version = "18.0.0"' in files["pyproject.toml"]
        assert "## Changelog\n\n### 18.000\n\n### 17.007\n" in files["FONTLOG.md"]

    def test_an_entry_already_open_for_the_new_version_is_kept(self, root, capsys):
        fontlog = FONTLOG.replace("## Changelog\n\n", "## Changelog\n\n### 17.008\n\nWritten early.\n\n")
        _write(root, fontlog=fontlog)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 0, out
        assert "kept the open `### 17.008` entry" in out
        assert _files(root)["FONTLOG.md"] == fontlog

    @pytest.mark.parametrize(("kind", "version"), [("minor", "17.008"), ("major", "18.000")])
    def test_an_unreleased_entry_becomes_the_new_version_s(self, root, capsys, kind, version):
        _write(root, fontlog=UNRELEASED)
        code, out = _run(root, kind, capsys=capsys)
        assert code == 0, out
        assert f"FONTLOG.md:7: renamed `### Unreleased` to `### {version}`" in out
        assert _files(root)["FONTLOG.md"] == UNRELEASED.replace("### Unreleased", f"### {version}")
        assert _run(root, "--check", capsys=capsys)[0] == 0

    def test_an_unreleased_entry_beside_one_for_the_new_version_refuses(self, root, capsys):
        _write(root, fontlog=UNRELEASED.replace("### 17.007", "### 17.008\n\n- Early.\n\n### 17.007"))
        before = _files(root)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 1
        assert "FONTLOG.md:7: `### Unreleased` and `### 17.008` are both open" in out
        assert _files(root) == before

    def test_an_unreleased_version_is_not_bumped_past(self, root, capsys):
        _run(root, "minor", capsys=capsys)
        before = _files(root)
        code, out = _run(root, "major", capsys=capsys)
        assert code == 1
        assert (
            "glyph_data/metadata.yaml:3: version 17.008 has no release/17.008 tag, so it is unreleased and a bump would skip it"
            in out
        )
        assert _files(root) == before

    def test_a_newest_entry_that_is_neither_the_version_nor_the_new_one_refuses(self, root, capsys):
        _write(root, fontlog=FONTLOG.replace("## Changelog\n\n", "## Changelog\n\n### 17.009\n\n"))
        before = _files(root)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 1
        assert "the newest entry is `### 17.009`" in out
        assert _files(root) == before

    def test_a_version_behind_the_newest_release_refuses(self, root, capsys):
        _git(root, "tag", "release/17.008")
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 1
        assert "behind the newest release, release/17.008" in out

    def test_the_minor_part_stops_at_999(self, root, capsys):
        _git(root, "tag", "-d", "release/17.007")
        _write(root, version="17.999", fontlog=FONTLOG.replace("17.007", "17.999"))
        _commit(root, "17.999")
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 1
        assert "no minor successor in the X.YYY form; run `make bump-major`" in out
        assert _run(root, "major", capsys=capsys)[0] == 0

    def test_a_check_problem_refuses_and_writes_nothing(self, root, capsys):
        _write(root, lock="17.6.0")
        before = _files(root)
        code, out = _run(root, "minor", capsys=capsys)
        assert code == 1
        assert "run `uv lock`" in out
        assert _files(root) == before

    def test_a_failed_lock_is_reported(self, root, capsys):
        code = bump_version.main(["minor"], root=root, lock=lambda at: "no network")
        out = capsys.readouterr().err
        assert code == 1
        assert "uv.lock: `uv lock` did not bring the project's version to 17.8.0 (no network)" in out


class TestEntry:
    def test_a_released_newest_entry_is_refused_with_what_to_do_instead(self, root, capsys):
        code, out = _run(root, "--entry", capsys=capsys)
        assert code == 1
        assert (
            "FONTLOG.md:7: the newest entry, `### 17.007`, is released (release/17.007), and a released entry never changes"
            in out
        )
        assert "`make bump-minor`" in out

    def test_an_unreleased_newest_entry_is_named_with_the_release_it_follows(self, root, capsys):
        _run(root, "minor", capsys=capsys)
        code, out = _run(root, "--entry", capsys=capsys)
        assert code == 0
        assert out.startswith(
            "FONTLOG.md:7: `### 17.008` is unreleased; write what changed for the font's users since release/17.007 under it."
        )

    def test_the_unreleased_entry_is_named_once_the_version_is_released(self, root, capsys):
        _write(root, fontlog=UNRELEASED)
        code, out = _run(root, "--entry", capsys=capsys)
        assert code == 0
        assert out.startswith(
            "FONTLOG.md:7: `### Unreleased` is open; write what changed for the font's users since release/17.007 under it."
        )

    def test_a_check_problem_refuses(self, root, capsys):
        _run(root, "minor", capsys=capsys)
        _write(root, version="17.008", lock="17.7.0", fontlog=(root / "FONTLOG.md").read_text())
        code, out = _run(root, "--entry", capsys=capsys)
        assert code == 1
        assert "run `uv lock`" in out


class TestOpenEntry:
    @pytest.mark.parametrize(
        ("text", "expected", "line"),
        [
            ("## Changelog\n\n### 1.000\n", "## Changelog\n\n### 1.001\n\n### 1.000\n", 3),
            ("## Changelog\n### 1.000\n", "## Changelog\n\n### 1.001\n\n### 1.000\n", 3),
            ("## Changelog\n", "## Changelog\n\n### 1.001\n", 3),
            ("## Changelog", "## Changelog\n\n### 1.001\n", 3),
            (
                "# Log\n\n## Changelog\n\n\n### 1.000\n",
                "# Log\n\n## Changelog\n\n\n### 1.001\n\n### 1.000\n",
                6,
            ),
        ],
    )
    def test_the_heading_goes_directly_under_the_changelog_heading_between_blank_lines(
        self, text, expected, line
    ):
        changelog = bump_version.changelog_entries(text)
        assert changelog is not None
        assert bump_version.open_entry(text, changelog[0], "1.001") == (expected, line)
