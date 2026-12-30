"""Tests for engine/tools/repo_lint.py, `make lint`: each rule runs against a synthetic tree under `tmp_path`, never the live checkout. A rule that shells out runs its tool for real where the tool is installed, and a stub stands in for the child where a test needs a given answer. The live checkout's `.claude/settings.json` is read for the hooks that run after an edit."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools import repo_lint as rl


def _tree(root: Path, files: dict[str, str]) -> rl.Tree:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return rl.Tree(root, files)


def _found(tree: rl.Tree, rule: str) -> list[tuple[str, int]]:
    return [(violation.path, violation.line) for violation in rl.lint(tree, [rule])]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=lint",
            "-c",
            "user.email=lint@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _repo(root: Path, files: dict[str, str]) -> Path:
    _git(root, "init", "-q")
    _git(root, "config", "core.excludesFile", "/dev/null")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "start")
    return root


def test_a_violation_prints_as_path_line_rule_and_message():
    assert str(rl.Violation("doc/a.md", 3, "md-hard-wrap", "join it")) == "doc/a.md:3: md-hard-wrap: join it"


def test_the_tree_lists_tracked_and_untracked_files_but_not_ignored_or_deleted_ones(tmp_path):
    _repo(tmp_path, {".gitignore": "tmp/\n", "kept.md": "x\n", "gone.md": "x\n"})
    (tmp_path / "gone.md").unlink()
    (tmp_path / "new.md").write_text("x\n")
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp" / "scratch.md").write_text("x\n")
    assert rl.Tree(tmp_path).files() == [".gitignore", "kept.md", "new.md"]


# --- markdownlint ---


def _markdownlint_stub(monkeypatch, *, which: dict[str, str], returncode: int = 0, output: str = ""):
    spawned: list[list[str]] = []
    monkeypatch.setattr(rl.shutil, "which", lambda name: which.get(name))

    def fake_run(argv, **kwargs):
        spawned.append(argv)
        return SimpleNamespace(returncode=returncode, stdout="", stderr=output)

    monkeypatch.setattr(rl.subprocess, "run", fake_run)
    return spawned


def test_markdownlint_reads_each_markdown_file_as_a_literal_path(tmp_path, monkeypatch):
    tree = _tree(tmp_path, {"a.md": "# A\n", "doc/b.md": "# B\n", "c.py": "x = 1\n"})
    spawned = _markdownlint_stub(monkeypatch, which={"markdownlint-cli2": "/bin/markdownlint-cli2"})
    assert list(rl.rule_markdownlint(tree)) == []
    assert spawned == [["/bin/markdownlint-cli2", "--no-globs", ":a.md", ":doc/b.md"]]


def test_markdownlint_falls_back_to_npx(tmp_path, monkeypatch):
    tree = _tree(tmp_path, {"a.md": "# A\n"})
    spawned = _markdownlint_stub(monkeypatch, which={"npx": "/bin/npx"})
    assert list(rl.rule_markdownlint(tree)) == []
    assert spawned[0][:4] == ["/bin/npx", "--yes", "markdownlint-cli2", "--no-globs"]


def test_markdownlint_without_markdownlint_or_npx_says_how_to_install_it(tmp_path, monkeypatch):
    tree = _tree(tmp_path, {"a.md": "# A\n"})
    _markdownlint_stub(monkeypatch, which={})
    (violation,) = rl.rule_markdownlint(tree)
    assert violation.rule == "markdownlint"
    assert "npm install --global markdownlint-cli2" in violation.message


def test_markdownlint_output_becomes_violations_with_the_rules_documentation(tmp_path, monkeypatch):
    tree = _tree(tmp_path, {"doc/a.md": "# A\n"})
    output = (
        "markdownlint-cli2 v0.24.2 (markdownlint v0.42.2)\n"
        "Summary: 2 issues in 1 file\n"
        'doc/a.md:4:3 error MD060/table-column-style Table column style [Table pipe does not align with header for style "aligned"]\n'
        "doc/a.md:9 MD022/blanks-around-headings Headings should be surrounded by blank lines\n"
    )
    _markdownlint_stub(monkeypatch, which={"markdownlint-cli2": "mdl"}, returncode=1, output=output)
    first, second = rl.rule_markdownlint(tree)
    assert (first.path, first.line, second.line) == ("doc/a.md", 4, 9)
    assert first.message.startswith("MD060/table-column-style")
    assert "every `|` lines up" in first.message
    assert first.message.endswith("doc/md060.md")
    assert second.message.endswith("doc/md022.md")


def test_a_markdownlint_failure_that_names_no_violation_is_still_a_violation(tmp_path, monkeypatch):
    tree = _tree(tmp_path, {"a.md": "# A\n"})
    _markdownlint_stub(
        monkeypatch, which={"markdownlint-cli2": "mdl"}, returncode=2, output="Error: bad config\n"
    )
    (violation,) = rl.rule_markdownlint(tree)
    assert "exited 2" in violation.message
    assert "bad config" in violation.message


@pytest.mark.skipif(shutil.which("markdownlint-cli2") is None, reason="markdownlint-cli2 is not installed")
def test_markdownlint_runs_for_real_and_catches_an_unaligned_table(tmp_path):
    config = "config:\n  table-column-style:\n    style: aligned\n"
    table = "# Title\n\n| A | B |\n| - | - |\n| long cell | x |\n"
    tree = _tree(tmp_path, {".markdownlint-cli2.yaml": config, "a.md": table, "ok.md": "# Fine\n"})
    found = rl.lint(tree, ["markdownlint"])
    assert found and {violation.path for violation in found} == {"a.md"}
    assert all("MD060" in violation.message for violation in found)


# --- md-hard-wrap ---


@pytest.mark.parametrize(
    "text",
    [
        "One paragraph on one line.\n\nAnother.\n",
        "- an item\n- another\n  - nested\n1. numbered\n",
        "Text:\n\n```sh\nline one\nline two\n```\n",
        "~~~\na\nb\n~~~\n",
        "| a | b |\n| - | - |\n| c | d |\n",
        "# Heading\nText right under it.\n",
        "Text\n---\n",
        "---\nname: skill\ndescription: x\n---\n\nBody.\n",
        "<details>\n<summary>More</summary>\nhidden text\n</details>\n",
        "> a quoted\n> poem\n",
        "A line with a hard break  \ncontinues here.\n",
        "A line with a backslash break\\\ncontinues here.\n",
        "[ref]: https://example.com\n[other]: https://example.org\n",
        "- item\n\n  A second paragraph of the item.\n",
    ],
)
def test_markdown_with_no_wrapped_paragraph_passes(text):
    assert list(rl.hard_wrapped_lines(text)) == []


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("A paragraph that goes on\nonto a second line.\n", [2]),
        ("- an item that goes on\n  onto a second line\n- next\n", [2]),
        ("1. a step\n   that wraps\n   twice\n", [2, 3]),
        ("Intro.\n\n- item\n  - nested\n  Lazy continuation of the nested item.\n", [5]),
        ("```\ncode\n```\nText that\nwraps.\n", [5]),
    ],
)
def test_a_wrapped_paragraph_or_list_item_is_found_at_its_continuation_line(text, lines):
    assert list(rl.hard_wrapped_lines(text)) == lines


def test_the_hard_wrap_rule_names_the_line_to_join(tmp_path):
    tree = _tree(tmp_path, {"doc/a.md": "Para\ngraph.\n", "b.py": "x = 1\ny = 2\n"})
    (violation,) = rl.lint(tree, ["md-hard-wrap"])
    assert (violation.path, violation.line) == ("doc/a.md", 2)
    assert "on line 1" in violation.message


# --- black ---


def test_black_names_a_file_it_would_reformat_and_says_to_run_make_prettier(tmp_path):
    tree = _tree(tmp_path, {"good.py": "x = 1\n", "pkg/bad.py": "x=1\n"})
    (violation,) = rl.lint(tree, ["black"])
    assert (violation.path, violation.line, violation.rule) == ("pkg/bad.py", 1, "black")
    assert "make prettier" in violation.message


def test_black_names_a_file_it_cannot_parse(tmp_path):
    tree = _tree(tmp_path, {"broken.py": "def f(:\n"})
    (violation,) = rl.lint(tree, ["black"])
    assert violation.path == "broken.py"
    assert "cannot parse" in violation.message


# --- pyright-ignore ---


def test_a_pyright_suppression_must_name_its_rule(tmp_path):
    source = (
        "a = f()  # pyright: ignore[reportAttributeAccessIssue]\n"
        "b = f()  # pyright: ignore[reportArgumentType, reportCallIssue]\n"
        "c = f()  # pyright: ignore\n"
        "d = f()  # pyright: ignore[]\n"
        "e = f()  # pyright: ignore[attribute]\n"
        "f = f()  # type: ignore[attr-defined]\n"
        'g = "# type: ignore and # pyright: ignore in a string are not comments"\n'
    )
    tree = _tree(tmp_path, {"m.py": source, "stub.pyi": "def h() -> int: ...  # type: ignore\n"})
    assert _found(tree, "pyright-ignore") == [
        ("m.py", 3),
        ("m.py", 4),
        ("m.py", 5),
        ("m.py", 6),
        ("stub.pyi", 1),
    ]


def test_a_file_the_tokenizer_refuses_is_still_read_line_by_line(tmp_path):
    tree = _tree(tmp_path, {"m.py": 'x = """unterminated\n# pyright: ignore\n'})
    assert _found(tree, "pyright-ignore") == [("m.py", 2)]


# --- js-foreach and css-range-query ---


def test_for_each_calls_are_found_in_scripts_and_pages(tmp_path):
    tree = _tree(
        tmp_path,
        {
            "site/a.js": "for (const x of xs) {}\nxs.forEach((x) => x);\n",
            "site/b.html": "<script>\nitems .forEach (f);\n</script>\n",
            "notes.md": "Never `.forEach(`.\n",
        },
    )
    found = rl.lint(tree, ["js-foreach"])
    assert [(violation.path, violation.line) for violation in found] == [("site/a.js", 2), ("site/b.html", 2)]
    assert "for-of" in found[0].message


def test_a_query_condition_must_use_range_syntax(tmp_path):
    css = (
        ".card { max-width: 40em; min-height: 3em; }\n"
        "@media (width > 40em) { a { color: red; } }\n"
        "@media screen and (max-width: 600px) { a {} }\n"
        "@container sidebar (min-width: 30ch) { a {} }\n"
        "@supports (min-width: fit-content) { a {} }\n"
    )
    script = "const q = window.matchMedia('(min-resolution: 2dppx)');\nconst r = matchMedia('(prefers-color-scheme: dark)');\n"
    tree = _tree(tmp_path, {"site/a.css": css, "site/b.js": script})
    found = rl.lint(tree, ["css-range-query"])
    assert [(violation.path, violation.line) for violation in found] == [
        ("site/a.css", 3),
        ("site/a.css", 4),
        ("site/b.js", 1),
    ]
    assert "`(width <= 600px)`" in found[0].message
    assert "`(width >= 30ch)`" in found[1].message
    assert "`(resolution >= 2dppx)`" in found[2].message


# --- iso-abbrev ---


@pytest.mark.parametrize(
    "line",
    [
        "iso_form = 1",
        "left_iso = 2",
        "isoForm = 3",
        "leftIso = 4",
        "class IsoCell: ...",
        "# the iso cell",
        "iso: true",
        "an iso-form glyph",
    ],
)
def test_iso_as_an_abbreviation_is_found(tmp_path, line):
    tree = _tree(tmp_path, {"a.py": f"{line}\n"})
    (violation,) = rl.lint(tree, ["iso-abbrev"])
    assert violation.line == 1
    assert "isolated_form" in violation.message


@pytest.mark.parametrize(
    "line",
    [
        "stamp = now.isoformat()",
        "datetime.fromisoformat(text)",
        "new Date().toISOString()",
        "an ISO 8601 time",
        "the ISO-Z stamp",
        "iso8601 and iso-8601",
        "the isolated form, in isolation",
        "isometric isotopes",
    ],
)
def test_iso_that_is_not_an_abbreviation_passes(tmp_path, line):
    tree = _tree(tmp_path, {"a.py": f"{line}\n"})
    assert rl.lint(tree, ["iso-abbrev"]) == []


def test_the_prose_rules_skip_reference_material_and_the_lints_own_files(tmp_path):
    tree = _tree(
        tmp_path,
        {
            "reference/csur/x.html": "iso\n",
            "engine/tools/repo_lint.py": "iso\n",
            "doc/a.md": "iso\n",
            "a.png": "iso\n",
        },
    )
    assert _found(tree, "iso-abbrev") == [("doc/a.md", 1)]


def test_no_rule_reads_the_blood_skill(tmp_path):
    files = {".claude/skills/blood/references/a.md": "iso\n", "doc/a.md": "iso\n"}
    _repo(tmp_path, files)
    assert rl.Tree(tmp_path).files() == ["doc/a.md"]
    assert rl.Tree(tmp_path, files).files() == ["doc/a.md"]
    assert rl.Tree(tmp_path).checkout() == sorted(files)


# --- bare-tilde ---


def test_a_bare_tilde_between_letter_names_is_found(tmp_path):
    text = (
        "·Tea~·Utter\n"
        "the ·Tea ~ ·Utter pair\n"
        "·Day.half~·Utter\n"
        "·Tea ~b~ ·Utter and ·Tea~x~·Utter\n"
        "·It ~t~ ·Eat, ·May ~6~ ·No\n"
        "~/path and a~b\n"
    )
    tree = _tree(tmp_path, {"doc/a.md": text})
    found = rl.lint(tree, ["bare-tilde"])
    assert [violation.line for violation in found] == [1, 2, 3]
    assert "~b~" in found[0].message


# --- dated-stamp ---


def test_a_dated_update_stamp_is_found(tmp_path):
    tree = _tree(
        tmp_path,
        {
            "doc/a.md": "Update (2026-12-01): the sweep is exact.\nSee (2026-11-04) above.\nAn Update (to the doc) without a year.\n",
            "engine/x.py": "# Updated (Dec 2026): faster\nprint('green run (2026-09-04T12:00:00Z)')\n",
            "FONTLOG.md": "Update (2026-12-01)\n",
        },
    )
    assert _found(tree, "dated-stamp") == [("doc/a.md", 1), ("doc/a.md", 2), ("engine/x.py", 1)]


# --- british-spelling ---


def test_british_spellings_are_found_with_their_american_form(tmp_path):
    text = "colour = 1\nbgColour = 2\n# normalised and centred\nwhilst = 3\nthe programme was modelled\n"
    tree = _tree(tmp_path, {"engine/a.py": text})
    found = rl.lint(tree, ["british-spelling"])
    assert [(violation.line, violation.message.split("`")[1]) for violation in found] == [
        (1, "colour"),
        (2, "Colour"),
        (3, "centred"),
        (3, "normalised"),
        (4, "whilst"),
        (5, "modelled"),
        (5, "programme"),
    ]
    assert [violation.message.split("`")[3] for violation in found] == [
        "color",
        "color",
        "centered",
        "normalized",
        "while",
        "modeled",
        "program",
    ]


@pytest.mark.parametrize(
    "word",
    [
        "color",
        "behavior",
        "emphasis",
        "analyses",
        "analysis",
        "hour",
        "genre",
        "cancelled",
        "licensed",
        "theory",
    ],
)
def test_american_and_neutral_words_pass(tmp_path, word):
    tree = _tree(tmp_path, {"a.py": f"{word}\n"})
    assert rl.lint(tree, ["british-spelling"]) == []


def test_reader_facing_pages_the_changelog_and_rune_rationales_may_be_british(tmp_path):
    tree = _tree(
        tmp_path,
        {
            "site/the-manual.html": "colour\n",
            "site/shared.js": "// colour\n",
            "FONTLOG.md": "colour\n",
            "glyph_data/runes/qsNo.yaml": "why: colour\n",
        },
    )
    assert _found(tree, "british-spelling") == [("site/shared.js", 1)]


# --- note-files ---


def test_a_report_anywhere_and_a_plan_outside_engine_are_found(tmp_path):
    tree = _tree(
        tmp_path,
        {
            "engine/SETTLE-PLAN.md": "x\n",
            "engine/SETTLE-REPORT.md": "x\n",
            "doc/SWEEP-PLAN.md": "x\n",
            "doc/sweep-report.md": "x\n",
            "doc/plan.md": "x\n",
        },
    )
    found = rl.lint(tree, ["note-files"])
    assert [violation.path for violation in found] == [
        "doc/SWEEP-PLAN.md",
        "doc/sweep-report.md",
        "engine/SETTLE-REPORT.md",
    ]
    assert "under engine/" in found[0].message
    assert "commit message" in found[1].message


# --- doc-refs ---


@pytest.fixture
def exempt_lists(monkeypatch):
    """Run doc_refs's check on a thread, so that the exempt lists a test sets reach it, and start both lists empty."""
    from concurrent.futures import ThreadPoolExecutor

    from engine.tools import doc_refs

    monkeypatch.setattr(rl, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {})
    return doc_refs


def test_a_reference_that_names_nothing_is_found_where_it_is_written(tmp_path, exempt_lists):
    root = _repo(
        tmp_path,
        {
            "Makefile": "lint:\n\ttrue\n",
            "doc/a.md": "# A\n\nSee `doc/b.md` and `make lint`.\n\nSee `doc/gone.md` and `make nothing`.\n",
            "doc/b.md": "# B\n\n## Usage\n\nSee doc/a.md § A, and doc/b.md § Nowhere.\n",
        },
    )
    found = rl.lint(rl.Tree(root), ["doc-refs"])
    assert [(violation.path, violation.line) for violation in found] == [
        ("doc/a.md", 5),
        ("doc/a.md", 5),
        ("doc/b.md", 5),
    ]
    assert {violation.rule for violation in found} == {"doc-refs"}
    assert any("`make nothing` names no target of the Makefile" in violation.message for violation in found)


def test_a_run_over_some_files_resolves_their_references_against_the_whole_checkout(tmp_path):
    root = _repo(tmp_path, {"doc/a.md": "See `doc/b.md`.\n", "doc/b.md": "See `doc/gone.md`.\n"})
    assert rl.lint(rl.Tree(root, ["doc/a.md"]), ["doc-refs"]) == []
    assert _found(rl.Tree(root, ["doc/b.md"]), "doc-refs") == [("doc/b.md", 1)]


def test_a_run_over_every_file_reports_an_exempt_list_entry_no_reference_uses(
    tmp_path, exempt_lists, monkeypatch
):
    """A run over some files cannot tell whether the others use an entry, so only a run over every file reports one."""
    monkeypatch.setattr(
        exempt_lists, "EXTERNAL_NAMES", {"USED_MACRO": "a test's reason", "GONE_MACRO": "a test's reason"}
    )
    root = _repo(tmp_path, {"doc/a.md": "See `USED_MACRO`.\n", "doc/b.md": "Nothing.\n"})
    found = rl.lint(rl.Tree(root), ["doc-refs"])
    assert [(violation.path, violation.rule) for violation in found] == [
        ("engine/tools/doc_refs.py", "doc-refs")
    ]
    assert "`GONE_MACRO` exempts no reference" in found[0].message
    assert rl.lint(rl.Tree(root, ["doc/b.md"]), ["doc-refs"]) == []


# --- versions ---

FONTLOG = (
    "# Fontlog\n\n## Changelog\n\n### 2.007\n\n- Newer\n\n### 2.006\n\n- First\n\n#### Detail\n\n- More\n"
)
VERSIONS = {
    "glyph_data/metadata.yaml": "metadata:\n  version: 2.007\n",
    "pyproject.toml": '[project]\nname = "ams"\nversion = "2.7.0"\n',
    "uv.lock": 'version = 1\n\n[[package]]\nname = "ams"\nversion = "2.7.0"\n',
    "FONTLOG.md": FONTLOG,
}


@pytest.fixture
def versions_repo(tmp_path):
    """A tree at 2.007, whose entry is open, and 2.006 released."""
    root = _repo(tmp_path, VERSIONS)
    _git(root, "tag", "release/2.006")
    return root


def test_an_edit_to_the_open_entry_passes(versions_repo):
    (versions_repo / "FONTLOG.md").write_text(FONTLOG.replace("- Newer\n", "- Newer\n- And more\n"))
    assert rl.lint(rl.Tree(versions_repo), ["versions"]) == []


def test_an_unreleased_entry_passes_only_at_the_top(versions_repo):
    entry = "### Unreleased\n\n- Newest\n\n"
    (versions_repo / "FONTLOG.md").write_text(FONTLOG.replace("### 2.007", f"{entry}### 2.007"))
    assert rl.lint(rl.Tree(versions_repo), ["versions"]) == []
    (versions_repo / "FONTLOG.md").write_text(FONTLOG.replace("### 2.006", f"{entry}### 2.006"))
    (violation,) = rl.lint(rl.Tree(versions_repo), ["versions"])
    assert (violation.path, violation.line, violation.rule) == ("FONTLOG.md", 9, "versions")


def test_an_edit_to_a_released_entry_is_found_at_its_heading(versions_repo):
    (versions_repo / "FONTLOG.md").write_text(FONTLOG.replace("- More\n", "- More, added later\n"))
    (violation,) = rl.lint(rl.Tree(versions_repo), ["versions"])
    assert (violation.path, violation.line, violation.rule) == ("FONTLOG.md", 9, "versions")
    assert violation.message.startswith("the 2.006 entry differs from its text at release/2.006")
    assert "commit message" in violation.message


def test_a_version_the_other_files_do_not_follow_is_found_in_each(versions_repo):
    (versions_repo / "glyph_data" / "metadata.yaml").write_text("metadata:\n  version: 2.008\n")
    found = rl.lint(rl.Tree(versions_repo), ["versions"])
    assert [(violation.path, violation.line) for violation in found] == [
        ("FONTLOG.md", 5),
        ("pyproject.toml", 3),
    ]
    assert "open `### 2.008`" in found[0].message
    assert "run `uv lock`" in found[1].message


def test_a_checkout_without_release_tags_has_no_released_entry_to_compare(tmp_path):
    root = _repo(tmp_path, VERSIONS)
    (root / "FONTLOG.md").write_text(FONTLOG.replace("- First\n", "- First, reworded\n"))
    assert rl.lint(rl.Tree(root), ["versions"]) == []


def test_a_run_over_some_files_checks_the_versions_only_when_it_includes_a_version_file(versions_repo):
    (versions_repo / "glyph_data" / "metadata.yaml").write_text("metadata:\n  version: 2.008\n")
    assert rl.lint(rl.Tree(versions_repo, ["doc/a.md"]), ["versions"]) == []
    assert _found(rl.Tree(versions_repo, ["glyph_data/metadata.yaml"]), "versions") == [
        ("FONTLOG.md", 5),
        ("pyproject.toml", 3),
    ]


def test_a_version_problem_that_names_no_file_is_fontlogs():
    files = ("glyph_data/metadata.yaml", "FONTLOG.md")
    assert rl.version_violation(
        "cannot list the release tags: `git rev-parse` failed", files
    ) == rl.Violation("FONTLOG.md", 1, "versions", "cannot list the release tags: `git rev-parse` failed")
    assert rl.version_violation(
        "glyph_data/metadata.yaml: has no `metadata.version` scalar", files
    ) == rl.Violation("glyph_data/metadata.yaml", 1, "versions", "has no `metadata.version` scalar")


# --- rune-reflow ---


def test_a_rune_that_is_not_in_the_reflowed_layout_is_found(tmp_path):
    reflowed = "rune: qsNo\npolicy:\n  refuse:\n  - right: {family: qsBay}\n    at: [1, 2]\n"
    tree = _tree(
        tmp_path,
        {
            "glyph_data/runes/qsNo.yaml": "rune: qsNo\npolicy: {refuse: [{right: {family: qsBay}, at: [1, 2]}]}\n",
            "glyph_data/runes/qsBay.yaml": reflowed.replace("qsNo", "qsBay"),
            "glyph_data/latin.yaml": "glyphs: {a: {bitmap: ['#']}}\n",
        },
    )
    (violation,) = rl.lint(tree, ["rune-reflow"])
    assert violation.path == "glyph_data/runes/qsNo.yaml"
    assert "uv run python tools/reflow_yaml.py glyph_data/runes/qsNo.yaml" in violation.message


# --- blood-skill ---


def _blood_lock(version: str) -> str:
    return f'url: "https://github.com/anomalyco/blood.git"\n      ref: "refs/tags/v{version}"\n'


def test_a_blood_skill_of_the_pinned_version_passes(tmp_path):
    root = _repo(
        tmp_path,
        {"engine/package.lock": _blood_lock("0.0.26"), ".claude/skills/blood/.version": "0.0.26\n"},
    )
    assert rl.lint(rl.Tree(root), ["blood-skill"]) == []


@pytest.mark.parametrize(
    ("skill", "said"),
    [
        ({".claude/skills/blood/.version": "0.0.24\n"}, "of Blood 0.0.24"),
        ({}, "of no stated version"),
    ],
)
def test_a_blood_skill_of_another_version_is_found(tmp_path, skill, said):
    root = _repo(tmp_path, {"engine/package.lock": _blood_lock("0.0.26"), "doc/a.md": "A.\n", **skill})
    for tree in (rl.Tree(root), rl.Tree(root, ["engine/package.lock"])):
        (violation,) = rl.lint(tree, ["blood-skill"])
        assert violation.path == ".claude/skills/blood/.version"
        assert said in violation.message
        assert "engine/package.lock pins 0.0.26" in violation.message
    assert rl.lint(rl.Tree(root, ["doc/a.md"]), ["blood-skill"]) == []


def test_a_lock_that_pins_no_blood_release_is_found_in_the_lock(tmp_path):
    root = _repo(tmp_path, {"engine/package.lock": "packages: []\n"})
    (violation,) = rl.lint(rl.Tree(root), ["blood-skill"])
    assert violation.path == "engine/package.lock"


# --- lint, main and the hook ---


def test_lint_returns_the_rules_in_order(tmp_path):
    tree = _tree(tmp_path, {"doc/a.md": "Para\ngraph about iso.\n", "doc/X-REPORT.md": "x\n"})
    found = rl.lint(tree, ["note-files", "md-hard-wrap", "iso-abbrev"])
    assert [violation.rule for violation in found] == ["md-hard-wrap", "iso-abbrev", "note-files"]


def test_typing_is_loaded_before_a_rule_runs():
    """A rule's import of a module that declares a dataclass fails while another rule's thread is still loading `typing`."""
    code = "import sys, engine.tools.repo_lint; print('typing' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], cwd=rl.ROOT, capture_output=True, text=True)
    assert result.stdout == "True\n", result.stderr


def test_main_exits_1_and_prints_each_violation(tmp_path, monkeypatch, capsys):
    _repo(tmp_path, {"doc/a.md": "Para\ngraph.\n"})
    monkeypatch.setattr(rl, "ROOT", tmp_path)
    assert rl.main(["--rule", "md-hard-wrap"]) == 1
    assert "doc/a.md:2: md-hard-wrap:" in capsys.readouterr().out
    (tmp_path / "doc" / "a.md").write_text("Paragraph.\n")
    assert rl.main(["--rule", "md-hard-wrap"]) == 0
    assert "make lint: clean" in capsys.readouterr().out


def _hook(root: Path, rel: str) -> str:
    return json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(root / rel)}})


def test_the_hook_formats_an_edited_python_file_quietly(tmp_path, capsys):
    _repo(tmp_path, {"engine/a.py": "x = 1\n"})
    (tmp_path / "engine" / "a.py").write_text("x=1\n")
    assert rl.run_hook(_hook(tmp_path, "engine/a.py"), tmp_path) == 0
    assert (tmp_path / "engine" / "a.py").read_text() == "x = 1\n"
    assert capsys.readouterr().err == ""


def test_the_hook_reflows_an_edited_rune(tmp_path):
    _repo(tmp_path, {"glyph_data/runes/qsNo.yaml": "rune: qsNo\n"})
    rune = tmp_path / "glyph_data" / "runes" / "qsNo.yaml"
    rune.write_text("rune: qsNo\npolicy: {order: [loop, flipped]}\n")
    assert rl.run_hook(_hook(tmp_path, "glyph_data/runes/qsNo.yaml"), tmp_path) == 0
    assert rune.read_text() == "rune: qsNo\npolicy:\n  order:\n  - loop\n  - flipped\n"


def test_the_hook_reports_what_it_cannot_fix_on_stderr_with_exit_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rl.shutil, "which", lambda name: None)
    _repo(tmp_path, {"doc/a.md": "# A\n"})
    (tmp_path / "doc" / "a.md").write_text("# A\n\nPara\ngraph.\n")
    assert rl.run_hook(_hook(tmp_path, "doc/a.md"), tmp_path) == 2
    err = capsys.readouterr().err
    assert "doc/a.md:4: md-hard-wrap:" in err
    assert "markdownlint" in err


def test_the_hook_leaves_ignored_files_and_files_outside_the_checkout_alone(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _repo(root, {".gitignore": "tmp/\n"})
    (root / "tmp").mkdir()
    (root / "tmp" / "a.py").write_text("x=1\n")
    (tmp_path / "outside.py").write_text("x=1\n")
    assert rl.run_hook(_hook(root, "tmp/a.py"), root) == 0
    assert rl.run_hook(json.dumps({"tool_input": {"file_path": str(tmp_path / "outside.py")}}), root) == 0
    assert rl.run_hook("not json", root) == 0
    assert (root / "tmp" / "a.py").read_text() == "x=1\n"
    assert (tmp_path / "outside.py").read_text() == "x=1\n"


def test_the_hook_lints_a_file_in_another_worktree_against_that_worktree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rl.shutil, "which", lambda name: None)
    root = tmp_path / "repo"
    root.mkdir()
    _repo(root, {"doc/a.md": "# A\n"})
    worktree = root / ".claude" / "worktrees" / "w"
    _git(root, "worktree", "add", "-q", "--detach", str(worktree))
    (worktree / "doc" / "a.md").write_text("# A\n\nPara\ngraph.\n")
    assert rl.run_hook(_hook(worktree, "doc/a.md"), root) == 2
    err = capsys.readouterr().err
    assert "doc/a.md:4: md-hard-wrap:" in err
    assert ".claude/worktrees" not in err
    assert (root / "doc" / "a.md").read_text() == "# A\n"


def test_the_hook_leaves_a_file_in_another_repository_alone(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _repo(root, {"engine/a.py": "x = 1\n"})
    other = root / "other"
    other.mkdir()
    _repo(other, {"b.py": "x = 1\n"})
    (other / "b.py").write_text("x=1\n")
    assert rl.run_hook(_hook(other, "b.py"), root) == 0
    assert (other / "b.py").read_text() == "x=1\n"


SETTINGS = json.loads((rl.ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
HANDLERS = [
    (event, group.get("matcher"), handler)
    for event, groups in SETTINGS["hooks"].items()
    for group in groups
    for handler in group["hooks"]
]


def test_the_project_settings_run_the_lint_hook_after_every_edit_and_write():
    """The hook decides from the path which files it checks, so no `if` narrows which edits start it."""
    (found,) = [
        (matcher, handler)
        for event, matcher, handler in HANDLERS
        if event == "PostToolUse" and "engine.tools.repo_lint --hook" in handler.get("command", "")
    ]
    matcher, handler = found
    assert matcher == "Edit|Write"
    assert "if" not in handler


# One permission rule: a tool name, and an optional parenthesized specifier with no parenthesis in it.
ONE_PERMISSION_RULE = re.compile(r"[A-Za-z_][\w-]*(\([^()]*\))?")


@pytest.mark.parametrize(
    "handler",
    [
        pytest.param(
            handler,
            id=handler["command"][:40],
            marks=(
                [pytest.mark.xfail(strict=True, reason="#728 decides the pyright hook")]
                if "pyright" in handler["command"]
                else []
            ),
        )
        for _, _, handler in HANDLERS
        if "if" in handler
    ]
    or [pytest.param(None, marks=pytest.mark.skip(reason="no hook has an `if`"))],
)
def test_each_hook_if_holds_one_permission_rule(handler):
    """Claude Code's hook reference: the `if` field holds exactly one permission rule, with no `|`, `&&` or list syntax to combine rules."""
    assert ONE_PERMISSION_RULE.fullmatch(handler["if"]), handler["if"]


def test_one_permission_rule_is_told_from_several():
    assert ONE_PERMISSION_RULE.fullmatch("Edit(*.py)")
    assert ONE_PERMISSION_RULE.fullmatch("Bash(git log | head)")
    assert ONE_PERMISSION_RULE.fullmatch("Write")
    assert not ONE_PERMISSION_RULE.fullmatch("Edit(*.py)|Write(*.py)")
    assert not ONE_PERMISSION_RULE.fullmatch("Edit|Write")


def test_the_module_runs_as_a_script_entry_point():
    result = subprocess.run(
        [sys.executable, "-m", "engine.tools.repo_lint", "--help"],
        cwd=rl.ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "--rule" in result.stdout
