"""Tests for `engine/tools/bump_version.py`, over synthetic git trees: the X.YYY and X.Y.0 forms, what `--check` finds wrong in the version files and FONTLOG.md's newest entry, and what a bump writes and each refusal. `uv lock` is replaced by a stand-in that copies pyproject.toml's version into uv.lock."""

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
    """A tree at 17.007, released, as is 17.006."""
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
