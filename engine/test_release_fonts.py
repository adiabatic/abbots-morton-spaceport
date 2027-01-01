"""Tests for `engine/tools/release_fonts.py`, the upload of the six fonts to a draft GitHub release: each refusal, over a synthetic root and a stand-in for `run_command` that answers the tool's `git` and `gh` calls from state the test sets; the call sequence `--apply` makes and the manifest and notes it uploads; the check of what the draft holds afterward; the rehearsal form's relaxed and kept refusals, its tag and its calls, and the guards of its cleanup; the currency check of the fonts in site/; the release notes read from FONTLOG.md; the workflow's `verify` of the fonts it downloads; and what .github/workflows/deploy.yml shares with the tool, the guards that keep a rehearsal from deploying or publishing among it."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import zipfile
from collections.abc import Sequence
from pathlib import Path

import pytest
import yaml
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from engine.pipeline import fingerprint
from engine.tools import (
    ams_program,
    contracts_closure,
    green_record,
    make_test_key,
    release_fonts,
)
from engine.tools.release_fonts import Completed, FontFile
from engine.tools.suite_fonts import FILE_PREFIXES, STYLES

REPO_ROOT = Path(__file__).resolve().parents[1]
VERSION = "16.001"
# The year the tests run the release in, which the root's metadata names as its `copyright_year`.
YEAR = 2031
TAG = f"release/{VERSION}"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
OTHER_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
REHEARSAL_TAG = f"rehearsal/{VERSION}-{COMMIT[:12]}"
REHEARSAL_TITLE = f"Rehearsal of {TAG} at {COMMIT[:12]} (safe to delete)"
# What the synthetic root, which has no lock, says of the program's compiler.
BUILT_BY = "blood unpinned"
RUN_COMMAND = f"gh workflow run deploy.yml --ref master -f rehearse=true -f tag={REHEARSAL_TAG}"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "deploy.yml"
FONTLOG = f"""# Fontlog

## Changelog

### {VERSION}

New letters.

#### Quikscript Senior

- A join.

### 16.000

Older letters.
"""


UNRELEASED = FONTLOG.replace("## Changelog\n\n", "## Changelog\n\n### Unreleased\n\nA later change.\n\n")


def _font(path: Path, version: float) -> None:
    """Write a one-glyph font named for its file, carrying `version` as the shipped fonts do: `head.fontRevision` and name ID 5 from the same number."""
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef"])
    builder.setupCharacterMap({})
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0)})
    builder.setupHorizontalHeader()
    builder.setupNameTable({"familyName": path.stem, "styleName": "Regular", "version": f"Version {version}"})
    builder.setupOS2()
    builder.setupPost()
    builder.font["head"].fontRevision = version  # pyright: ignore[reportAttributeAccessIssue]
    builder.save(str(path))


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    """A root that passes every file check: the metadata's version and its copyright year, the year the release runs in, a FONTLOG section for the version, and the six fonts in site/ carrying it, with the currency check and the suites' check passed, since `fonts_staleness` and `suites_unproven` have tests of their own below."""
    root = tmp_path / "root"
    (root / "glyph_data").mkdir(parents=True)
    (root / "glyph_data" / "metadata.yaml").write_text(
        f"metadata:\n  font_name: Test\n  version: {VERSION}\n  copyright: © T\n  copyright_year: {YEAR}\n  units_per_em: 550\n"
    )
    monkeypatch.setattr(release_fonts, "current_year", lambda: YEAR)
    (root / "FONTLOG.md").write_text(FONTLOG)
    (root / "site").mkdir()
    for name in release_fonts.release_font_names():
        _font(root / "site" / name, float(VERSION))
    monkeypatch.setattr(release_fonts, "fonts_staleness", lambda at: None)
    monkeypatch.setattr(release_fonts, "suites_unproven", lambda at: {})
    return root


class FakeGitHub:
    """Answers each `git` and `gh` call the tool makes from the state a test sets, and records the calls. `gh release create` reads the files it is given, as gh uploads them, and adds a draft holding them, less any name in `drop`. `branches` answers `git branch --contains` and `tips` answers `git branch --points-at`, in git's short form, where origin/HEAD reads `origin`. A read of one release by id answers from `reread` when it names the id, as when the release has changed since the listing."""

    def __init__(
        self,
        releases: Sequence[dict] = (),
        dirty: str = "",
        branches: str = "origin\norigin/master\n",
        tips: str = "origin\norigin/master\n",
        remote_tag: str = "",
        local_tag: str = "",
        failing: Sequence[str] = (),
        drop: Sequence[str] = (),
        reread: dict[int, dict] | None = None,
    ):
        self.releases = [dict(entry) for entry in releases]
        self.dirty, self.branches, self.tips = dirty, branches, tips
        self.remote_tag, self.local_tag = remote_tag, local_tag
        self.failing, self.drop, self.reread = tuple(failing), tuple(drop), dict(reread or {})
        self.calls: list[list[str]] = []
        self.uploaded: dict[str, bytes] = {}
        self.notes = ""
        self.assets: dict[int, list[dict]] = {}

    def __call__(self, argv: Sequence[str]) -> Completed:
        argv = list(argv)
        self.calls.append(argv)
        if any(" ".join(argv).startswith(prefix) for prefix in self.failing):
            return Completed(1, "", "HTTP 401: Bad credentials")
        match argv:
            case ["git", "status", *_]:
                return Completed(0, self.dirty, "")
            case ["git", "rev-parse", "--verify", "HEAD^{commit}"]:
                return Completed(0, f"{COMMIT}\n", "")
            case ["git", "branch", "--remotes", "--points-at", *_]:
                return Completed(0, self.tips, "")
            case ["git", "branch", "--remotes", "--contains", *_]:
                return Completed(0, self.branches, "")
            case ["git", "ls-remote", *_]:
                return Completed(0, f"{self.remote_tag}\trefs/tags/{TAG}\n" if self.remote_tag else "", "")
            case ["git", "rev-parse", "-q", "--verify", _]:
                return Completed(
                    0 if self.local_tag else 1, f"{self.local_tag}\n" if self.local_tag else "", ""
                )
            case ["gh", "api", "--paginate", endpoint, "--jq", _] if "/assets" in endpoint:
                release_id = int(endpoint.split("/releases/")[1].split("/")[0])
                lines = [json.dumps(asset) for asset in self.assets.get(release_id, [])]
                return Completed(0, "".join(f"{line}\n" for line in lines), "")
            case ["gh", "api", "--paginate", *_]:
                return Completed(0, "".join(f"{json.dumps(entry)}\n" for entry in self.releases), "")
            case ["gh", "api", endpoint, "--jq", _] if not endpoint.startswith("-"):
                wanted = int(endpoint.rsplit("/", 1)[1])
                listed = {entry["id"]: entry for entry in self.releases}
                entry = self.reread.get(wanted, listed.get(wanted))
                if entry is None:
                    return Completed(1, "", "HTTP 404: Not Found")
                return Completed(0, f"{json.dumps(entry)}\n", "")
            case ["gh", "api", "--method", "DELETE", endpoint]:
                gone = int(endpoint.rsplit("/", 1)[1])
                self.releases = [entry for entry in self.releases if entry["id"] != gone]
                return Completed(0, "", "")
            case ["gh", "release", "create", tag, *rest]:
                files = [Path(arg) for arg in rest[rest.index("--notes-file") + 2 :]]
                self.notes = Path(rest[rest.index("--notes-file") + 1]).read_text()
                self.uploaded = {path.name: path.read_bytes() for path in files}
                new_id = 1 + max((entry["id"] for entry in self.releases), default=100)
                self.releases.append(
                    {"id": new_id, "tag_name": tag, "draft": True, "html_url": f"draft/{new_id}"}
                )
                self.assets[new_id] = [
                    {"name": name, "size": len(data), "digest": f"sha256:{_sha256(data)}"}
                    for name, data in self.uploaded.items()
                    if name not in self.drop
                ]
                return Completed(0, f"https://github.com/o/r/releases/tag/untagged-{new_id}\n", "")
        raise AssertionError(f"unexpected call {argv}")

    def writes(self) -> list[list[str]]:
        return [call for call in self.calls if call[:3] == ["gh", "release", "create"] or "--method" in call]


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _kind(call: list[str]) -> str:
    if call[:2] == ["gh", "api"]:
        if "--method" in call:
            return f"gh api {call[call.index('--method') + 1]}"
        if call[2] != "--paginate":
            return "gh api release"
        return "gh api assets" if "/assets" in call[3] else "gh api releases"
    return " ".join(call[:3] if call[:2] == ["gh", "release"] else call[:2])


def _site_fonts(root: Path) -> list[FontFile]:
    return [
        FontFile(name, (root / "site" / name).stat().st_size, fingerprint.file_sha256(root / "site" / name))
        for name in release_fonts.release_font_names()
    ]


class TestTheUpload:
    def test_a_dry_run_prints_the_checks_the_plan_and_the_two_commands_and_writes_nothing(self, root, capsys):
        github = FakeGitHub(
            releases=[{"id": 5, "tag_name": "release/16.000", "draft": False, "html_url": "u"}]
        )
        assert release_fonts.main([], root=root, runner=github) == 0
        out = capsys.readouterr().out
        assert "REFUSE" not in out
        assert "--apply would:" in out
        assert f"  ok      the programs that built them are {BUILT_BY}\n" in out
        assert f"create the draft release {TAG}, targeting {COMMIT}" in out
        for name in release_fonts.release_font_names():
            assert f"site/{name}" in out
        assert f'"commit": "{COMMIT}"' in out and f'"version": "{VERSION}"' in out
        assert out.rstrip().endswith(f"  git tag {TAG} {COMMIT}\n  git push origin {TAG}")
        assert github.writes() == []

    def test_apply_replaces_the_draft_uploads_the_fonts_and_manifest_and_checks_the_draft(self, root, capsys):
        """`--apply` makes its checks' read-only calls, deletes the draft already made for the tag, creates the new draft targeting HEAD with the six fonts from site/ and fonts.json, and reads the draft back; it tags and pushes nothing, and prints the two commands that do."""
        github = FakeGitHub(
            releases=[
                {"id": 5, "tag_name": "release/16.000", "draft": False, "html_url": "u5"},
                {"id": 7, "tag_name": TAG, "draft": True, "html_url": "u7"},
            ]
        )
        assert release_fonts.main(["--apply"], root=root, runner=github) == 0
        assert [_kind(call) for call in github.calls] == [
            "git status",
            "git rev-parse",
            "git branch",
            "gh api releases",
            "git ls-remote",
            "git rev-parse",
            "gh api DELETE",
            "gh release create",
            "gh api releases",
            "gh api assets",
        ]
        delete, create = github.writes()
        assert delete == ["gh", "api", "--method", "DELETE", "repos/{owner}/{repo}/releases/7"]
        assert create[:10] == [
            "gh",
            "release",
            "create",
            TAG,
            "--draft",
            "--target",
            COMMIT,
            "--title",
            TAG,
            "--notes-file",
        ]
        assert create[11:-1] == [str(root / "site" / name) for name in release_fonts.release_font_names()]
        assert Path(create[-1]).name == release_fonts.MANIFEST_NAME
        assert json.loads(github.uploaded[release_fonts.MANIFEST_NAME]) == {
            "format": release_fonts.MANIFEST_FORMAT,
            "commit": COMMIT,
            "version": VERSION,
            "programs": BUILT_BY,
            "fonts": [{"file": f.name, "size": f.size, "sha256": f.sha256} for f in _site_fonts(root)],
        }
        assert github.notes == release_fonts.changelog_section(FONTLOG, VERSION)
        drafts = [entry["id"] for entry in github.releases if entry["tag_name"] == TAG]
        assert len(drafts) == 1 and drafts != [7]
        out = capsys.readouterr().out
        assert "deleting the draft release 7 (u7)" in out
        assert out.rstrip().endswith(f"  git tag {TAG} {COMMIT}\n  git push origin {TAG}")
        assert not any(call[:2] in (["git", "tag"], ["git", "push"]) for call in github.calls)

    def test_apply_fails_when_the_draft_does_not_hold_what_it_uploaded(self, root, capsys):
        github = FakeGitHub(drop=["AbbotsMortonSpaceportMono-Bold.otf"])
        assert release_fonts.main(["--apply"], root=root, runner=github) == 1
        captured = capsys.readouterr()
        assert "the draft holds no AbbotsMortonSpaceportMono-Bold.otf" in captured.err
        assert release_fonts.APPLY_COMMAND in captured.err
        assert f"  git push origin {TAG}" not in captured.out.splitlines()

    def test_a_local_tag_at_head_leaves_only_the_push(self, root, capsys):
        assert release_fonts.main([], root=root, runner=FakeGitHub(local_tag=COMMIT)) == 0
        out = capsys.readouterr().out
        assert "git tag " not in out and out.rstrip().endswith(f"  git push origin {TAG}")


def _set_version(root: Path, version: str | None) -> None:
    line = f"  version: {version}\n" if version is not None else ""
    (root / "glyph_data" / "metadata.yaml").write_text(f"metadata:\n  font_name: Test\n{line}")


REFUSALS = {
    "no version": (lambda root, mp: _set_version(root, None), {}, "version is None, not of the form X.YYY"),
    "a version not of the form X.YYY": (
        lambda root, mp: _set_version(root, "16.0"),
        {},
        "version is '16.0', not of the form X.YYY",
    ),
    "a dirty tree": (
        None,
        {"dirty": " M glyph_data/runes/qsPea.yaml\n?? new.yaml\n"},
        "the working tree is not clean (glyph_data/runes/qsPea.yaml, new.yaml)",
    ),
    "an unpushed HEAD": (None, {"branches": "origin/HEAD\n"}, "is on no branch of origin"),
    "stale fonts": (
        lambda root, mp: mp.setattr(
            release_fonts, "fonts_staleness", lambda at: "the build's Senior is not current: x"
        ),
        {},
        "the build's Senior is not current: x; run `make all`",
    ),
    "a font of another version": (
        lambda root, mp: _font(root / "site" / "AbbotsMortonSpaceportSansJunior-Bold.otf", 16.0),
        {},
        "AbbotsMortonSpaceportSansJunior-Bold.otf carries 16.000",
    ),
    "a suite that has not passed": (
        lambda root, mp: mp.setattr(
            release_fonts, "suites_unproven", lambda at: {"make test": "x", "make test-engine": "y"}
        ),
        {},
        "`make test` has not passed over this tree: x; `make test-engine` has not passed over this tree: y; run `make test` and `make test-engine`",
    ),
    "a copyright year other than the release's": (
        lambda root, mp: mp.setattr(release_fonts, "current_year", lambda: YEAR + 1),
        {},
        f"glyph_data/metadata.yaml's copyright_year is '{YEAR}', not {YEAR + 1}, the year this release is cut in",
    ),
    "no FONTLOG heading": (
        lambda root, mp: (root / "FONTLOG.md").write_text(FONTLOG.replace(f"### {VERSION}", "### 16.002")),
        {},
        f"FONTLOG.md has no `### {VERSION}` heading",
    ),
    "an empty FONTLOG section": (
        lambda root, mp: (root / "FONTLOG.md").write_text(
            f"## Changelog\n\n### {VERSION}\n\n### 16.000\n\nOld.\n"
        ),
        {},
        f"FONTLOG.md's `### {VERSION}` section is empty",
    ),
    "text under Unreleased": (
        lambda root, mp: (root / "FONTLOG.md").write_text(UNRELEASED),
        {},
        f"FONTLOG.md has text under `### Unreleased`, which is not in the release notes though the fonts may hold those changes; move it under `### {VERSION}`",
    ),
    "a published release": (
        None,
        {"releases": [{"id": 9, "tag_name": TAG, "draft": False, "html_url": "u9"}]},
        f"{TAG} is already a published release (u9)",
    ),
    "a pushed tag": (
        None,
        {"remote_tag": OTHER_COMMIT},
        f"the tag {TAG} is already on origin and its release is not published",
    ),
    "a local tag at another commit": (
        None,
        {"local_tag": OTHER_COMMIT},
        f"the local tag {TAG} names {OTHER_COMMIT[:12]}, not HEAD",
    ),
    "gh unable to list the releases": (
        None,
        {"failing": ["gh api --paginate"]},
        "`gh api` could not list the releases (HTTP 401: Bad credentials)",
    ),
}


@pytest.mark.parametrize("case", sorted(REFUSALS))
def test_each_refusal_stops_apply_before_any_write_and_fails_the_dry_run(case, root, monkeypatch, capsys):
    """Every refusal is printed beside the checks that passed, fails the dry run, and leaves `--apply` with no call that writes."""
    edit, state, refusal = REFUSALS[case]
    if edit is not None:
        edit(root, monkeypatch)
    for argv in ([], ["--apply"]):
        github = FakeGitHub(**state)
        assert release_fonts.main(argv, root=root, runner=github) == 1
        out = capsys.readouterr().out
        assert any(line.startswith("  REFUSE  ") and refusal in line for line in out.splitlines()), out
        assert "nothing was written" in out
        assert github.writes() == []
        assert f"  git push origin {TAG}" not in out.splitlines()


def _status_lines(out: str, status: str) -> list[str]:
    prefix = f"  {status:<8}"
    return [line[len(prefix) :] for line in out.splitlines() if line.startswith(prefix)]


class TestTheRehearsal:
    def test_a_dry_run_relaxes_each_release_only_refusal_and_prints_the_run_command(self, root, capsys):
        """The state of a version already released, with its FONTLOG section gone, refuses a release four times; a rehearsal prints each of the four as relaxed, plans the rehearsal draft, ends with the `gh workflow run` command, and writes nothing."""
        (root / "FONTLOG.md").write_text(FONTLOG.replace(f"### {VERSION}", "### 16.002"))
        state = {
            "releases": [{"id": 9, "tag_name": TAG, "draft": False, "html_url": "u9"}],
            "remote_tag": OTHER_COMMIT,
            "local_tag": OTHER_COMMIT,
        }
        assert release_fonts.main([], root=root, runner=FakeGitHub(**state)) == 1
        assert len(_status_lines(capsys.readouterr().out, "REFUSE")) == 4
        github = FakeGitHub(**state)
        assert release_fonts.main(["--rehearse"], root=root, runner=github) == 0
        out = capsys.readouterr().out
        assert _status_lines(out, "REFUSE") == []
        relaxed = _status_lines(out, "relaxed")
        assert [line.split(";")[0] for line in relaxed] == [
            f"FONTLOG.md has no `### {VERSION}` heading",
            f"{TAG} is already a published release (u9)",
            f"the tag {TAG} is on origin",
            f"the local tag {TAG} names {OTHER_COMMIT[:12]}, not HEAD",
        ]
        assert "HEAD is the tip of origin/master, the branch the rehearsal run checks out" in out
        assert out.startswith("release_fonts: a rehearsal's dry run, which writes nothing; ")
        assert f"version {VERSION}, tag {REHEARSAL_TAG}, commit {COMMIT}" in out
        assert (
            f"create the draft release {REHEARSAL_TAG}, targeting {COMMIT}, titled {REHEARSAL_TITLE}," in out
        )
        assert out.rstrip().endswith(f"\n  {RUN_COMMAND}")
        assert github.writes() == []

    def test_it_warns_of_text_under_unreleased_and_goes_on(self, root, capsys):
        (root / "FONTLOG.md").write_text(UNRELEASED)
        assert release_fonts.main(["--rehearse"], root=root, runner=FakeGitHub()) == 0
        (line,) = _status_lines(capsys.readouterr().out, "relaxed")
        assert line.startswith("FONTLOG.md has text under `### Unreleased`")

    def test_it_warns_of_a_suite_that_has_not_passed_and_goes_on(self, root, monkeypatch, capsys):
        monkeypatch.setattr(release_fonts, "suites_unproven", lambda at: {"make test-engine": "y"})
        assert release_fonts.main(["--rehearse"], root=root, runner=FakeGitHub()) == 0
        [line] = _status_lines(capsys.readouterr().out, "relaxed")
        assert line.startswith("`make test-engine` has not passed over this tree: y; run `make test-engine`")

    def test_apply_uploads_the_release_files_to_a_rehearsal_draft_through_the_release_calls(
        self, root, capsys
    ):
        """`--rehearse --apply` makes the release's calls plus the branch-tip check, replaces only the draft for its own tag, and uploads the six fonts and the same manifest a release uploads to a draft titled and noted as a rehearsal; it tags, pushes and starts nothing, and prints the command that starts the run."""
        github = FakeGitHub(
            releases=[
                {"id": 5, "tag_name": TAG, "draft": False, "html_url": "u5"},
                {"id": 7, "tag_name": TAG, "draft": True, "html_url": "u7"},
                {"id": 8, "tag_name": REHEARSAL_TAG, "draft": True, "html_url": "u8"},
            ],
            remote_tag=OTHER_COMMIT,
        )
        assert release_fonts.main(["--rehearse", "--apply"], root=root, runner=github) == 0
        assert [_kind(call) for call in github.calls] == [
            "git status",
            "git rev-parse",
            "git branch",
            "git branch",
            "gh api releases",
            "git ls-remote",
            "git rev-parse",
            "gh api DELETE",
            "gh release create",
            "gh api releases",
            "gh api assets",
        ]
        delete, create = github.writes()
        assert delete == ["gh", "api", "--method", "DELETE", "repos/{owner}/{repo}/releases/8"]
        assert create[:10] == [
            "gh",
            "release",
            "create",
            REHEARSAL_TAG,
            "--draft",
            "--target",
            COMMIT,
            "--title",
            REHEARSAL_TITLE,
            "--notes-file",
        ]
        assert create[11:-1] == [str(root / "site" / name) for name in release_fonts.release_font_names()]
        assert github.uploaded[release_fonts.MANIFEST_NAME].decode() == release_fonts.manifest_text(
            COMMIT, VERSION, _site_fonts(root), BUILT_BY
        )
        assert "rehearsal" in github.notes and "safe to delete" in github.notes
        assert release_fonts.REHEARSE_DELETE_COMMAND in github.notes
        assert {entry["id"] for entry in github.releases if entry["tag_name"] == TAG} == {5, 7}
        out = capsys.readouterr().out
        assert out.rstrip().endswith(f"\n  {RUN_COMMAND}")
        assert not any(
            call[:2] in (["git", "tag"], ["git", "push"], ["gh", "workflow"]) for call in github.calls
        )

    def test_the_rehearsal_tag_is_never_a_release_tag(self, root):
        release = release_fonts.prepare(root, FakeGitHub(), rehearsal=True)
        assert re.fullmatch(rf"rehearsal/{re.escape(VERSION)}-[0-9a-f]{{12}}", release.tag)
        assert release.tag == REHEARSAL_TAG and release.release_tag == TAG
        assert not fnmatch.fnmatch(release.tag, f"{release_fonts.TAG_PREFIX}*")
        assert not release_fonts.REHEARSAL_PREFIX.startswith(release_fonts.TAG_PREFIX)
        assert not release_fonts.TAG_PREFIX.startswith(release_fonts.REHEARSAL_PREFIX)

    def test_a_draft_for_the_release_tag_is_left_alone(self, root):
        github = FakeGitHub(releases=[{"id": 7, "tag_name": TAG, "draft": True, "html_url": "u7"}])
        release = release_fonts.prepare(root, github, rehearsal=True)
        assert release.drafts == [] and release.refusals == []


REHEARSAL_REFUSALS = {
    "a dirty tree": (None, {"dirty": "?? new.yaml\n"}, "the working tree is not clean (new.yaml)"),
    "an unpushed HEAD": (
        None,
        {"branches": "origin\n", "tips": "origin\n"},
        "is on no branch of origin",
    ),
    "a HEAD behind its branch": (
        None,
        {"tips": ""},
        "is the tip of no branch of origin as last fetched, and the rehearsal run checks fonts.json's commit",
    ),
    "stale fonts": (
        lambda root, mp: mp.setattr(
            release_fonts, "fonts_staleness", lambda at: "Mono and Junior do not build: x"
        ),
        {},
        "Mono and Junior do not build: x; run `make all`",
    ),
    "a font of another version": (
        lambda root, mp: _font(root / "site" / "AbbotsMortonSpaceportMono-Regular.otf", 16.0),
        {},
        "AbbotsMortonSpaceportMono-Regular.otf carries 16.000",
    ),
    "a version not of the form X.YYY": (
        lambda root, mp: _set_version(root, "16.0"),
        {},
        "version is '16.0', not of the form X.YYY",
    ),
    "gh unable to list the releases": (
        None,
        {"failing": ["gh api --paginate"]},
        "`gh api` could not list the releases (HTTP 401: Bad credentials)",
    ),
    "a published release for the rehearsal tag": (
        None,
        {"releases": [{"id": 9, "tag_name": REHEARSAL_TAG, "draft": False, "html_url": "u9"}]},
        f"{REHEARSAL_TAG} is a published release (u9), and a rehearsal's release is a draft",
    ),
}


@pytest.mark.parametrize("case", sorted(REHEARSAL_REFUSALS))
def test_a_rehearsal_keeps_each_refusal_that_keeps_it_faithful(case, root, monkeypatch, capsys):
    """The refusals that make the rehearsal run the release's own run stay refusals, before any write, in the dry run and under `--apply` alike."""
    edit, state, refusal = REHEARSAL_REFUSALS[case]
    if edit is not None:
        edit(root, monkeypatch)
    for argv in (["--rehearse"], ["--rehearse", "--apply"]):
        github = FakeGitHub(**state)
        assert release_fonts.main(argv, root=root, runner=github) == 1
        out = capsys.readouterr().out
        assert any(refusal in line for line in _status_lines(out, "REFUSE")), out
        assert "nothing was written" in out
        assert github.writes() == []
        assert "gh workflow run" not in out


class TestTheRehearsalCleanup:
    RELEASES = (
        {"id": 5, "tag_name": TAG, "draft": False, "html_url": "u5"},
        {"id": 7, "tag_name": TAG, "draft": True, "html_url": "u7"},
        {"id": 8, "tag_name": REHEARSAL_TAG, "draft": True, "html_url": "u8"},
        {"id": 9, "tag_name": f"rehearsal/{VERSION}-{OTHER_COMMIT[:12]}", "draft": True, "html_url": "u9"},
        {"id": 11, "tag_name": "v1", "draft": True, "html_url": "u11"},
    )

    def test_a_dry_run_lists_the_rehearsal_drafts_and_deletes_nothing(self, capsys):
        github = FakeGitHub(releases=self.RELEASES)
        assert release_fonts.main(["--rehearse", "--delete"], runner=github) == 0
        assert _status_lines(capsys.readouterr().out, "delete") == [
            f"{REHEARSAL_TAG} (u8)",
            f"rehearsal/{VERSION}-{OTHER_COMMIT[:12]} (u9)",
        ]
        assert github.writes() == [] and [_kind(call) for call in github.calls] == ["gh api releases"]

    def test_apply_deletes_each_rehearsal_draft_after_reading_it_back(self, capsys):
        github = FakeGitHub(releases=self.RELEASES)
        assert release_fonts.main(["--rehearse", "--delete", "--apply"], runner=github) == 0
        assert [_kind(call) for call in github.calls] == [
            "gh api releases",
            "gh api release",
            "gh api DELETE",
            "gh api release",
            "gh api DELETE",
        ]
        assert [call[-1] for call in github.writes()] == [
            "repos/{owner}/{repo}/releases/8",
            "repos/{owner}/{repo}/releases/9",
        ]
        assert {entry["id"] for entry in github.releases} == {5, 7, 11}
        assert len(_status_lines(capsys.readouterr().out, "deleted")) == 2

    def test_a_published_rehearsal_and_one_published_since_the_listing_are_kept(self, capsys):
        published = {"id": 10, "tag_name": "rehearsal/16.000-aaaaaaaaaaaa", "draft": False, "html_url": "u10"}
        github = FakeGitHub(
            releases=[*self.RELEASES, published],
            reread={9: {**self.RELEASES[3], "draft": False}},
        )
        assert release_fonts.main(["--rehearse", "--delete", "--apply"], runner=github) == 1
        assert [call[-1] for call in github.writes()] == ["repos/{owner}/{repo}/releases/8"]
        kept = _status_lines(capsys.readouterr().out, "keep")
        assert [line.split(":")[0] for line in kept] == [
            f"rehearsal/{VERSION}-{OTHER_COMMIT[:12]} (u9)",
            "rehearsal/16.000-aaaaaaaaaaaa (u10)",
        ]
        assert all("is a published release" in line for line in kept)

    @pytest.mark.parametrize(
        "entry, problem",
        [
            ({"tag_name": TAG, "draft": True}, f"its tag {TAG} is a release tag"),
            ({"tag_name": "v1", "draft": True}, "its tag v1 does not start with rehearsal/"),
            ({"tag_name": REHEARSAL_TAG, "draft": False}, f"{REHEARSAL_TAG} is a published release"),
            ({"tag_name": REHEARSAL_TAG}, f"{REHEARSAL_TAG} is a published release"),
            ({"tag_name": REHEARSAL_TAG, "draft": True}, None),
        ],
    )
    def test_only_a_draft_under_the_rehearsal_prefix_may_be_deleted(self, entry, problem):
        assert release_fonts.rehearsal_problem(entry) == problem

    def test_a_failed_listing_or_reread_deletes_nothing(self, capsys):
        for failing in (["gh api --paginate"], ["gh api repos/"]):
            github = FakeGitHub(releases=self.RELEASES, failing=failing)
            assert release_fonts.main(["--rehearse", "--delete", "--apply"], runner=github) == 1
            assert github.writes() == []
        capsys.readouterr()

    def test_delete_needs_rehearse(self, capsys):
        github = FakeGitHub(releases=self.RELEASES)
        with pytest.raises(SystemExit):
            release_fonts.main(["--delete", "--apply"], runner=github)
        assert github.calls == []
        assert "--delete deletes only rehearsal drafts" in capsys.readouterr().err


class TestTheFontsCurrency:
    @pytest.fixture
    def font(self) -> dict[str, str]:
        """What the program says of the build's Senior."""
        return {"told": ""}

    @pytest.fixture
    def build_root(self, tmp_path, monkeypatch, font) -> Path:
        """A root whose site/ holds the six fonts as the stand-in for the program publishes them, each as bytes named for its file."""
        root = tmp_path / "build-root"

        def publish(arguments):
            command, where, out = arguments
            assert (command, where) == ("fonts", f"--root={root}")
            for name in release_fonts.release_font_names():
                (Path(out.removeprefix("--out=")) / name).write_bytes(name.encode())
            return subprocess.CompletedProcess(arguments, 0, "", "")

        monkeypatch.setattr(ams_program, "run", publish)
        monkeypatch.setattr(ams_program, "status", lambda at: {"font": font})
        site = root / "site"
        site.mkdir(parents=True)
        publish(["fonts", f"--root={root}", f"--out={site}"])
        return root

    def test_site_fonts_that_make_all_would_publish_are_current(self, build_root):
        assert release_fonts.fonts_staleness(build_root) is None

    def test_a_junior_that_differs_from_its_build_is_named(self, build_root):
        (build_root / "site" / "AbbotsMortonSpaceportSansJunior-Regular.otf").write_bytes(b"older")
        assert release_fonts.fonts_staleness(build_root) == (
            "site/AbbotsMortonSpaceportSansJunior-Regular.otf is not what `make all` publishes for this tree"
        )

    def test_a_senior_that_is_not_the_builds_copy_is_named(self, build_root):
        (build_root / "site" / "AbbotsMortonSpaceportSansSenior-Bold.otf").unlink()
        assert release_fonts.fonts_staleness(build_root) == (
            "site/AbbotsMortonSpaceportSansSenior-Bold.otf is not what `make all` publishes for this tree"
        )

    def test_a_program_that_fails_is_the_reason_and_named_as_its_failure(self, build_root, monkeypatch):
        """A program that does not build, as it is asked of the Senior or for the fonts, is the reason, named as the program's failure and not as sources it refuses, which are told as such."""

        def fails(*_arguments, **_rest):
            raise ams_program.BuildError("no blood on PATH")

        def refuses(arguments):
            return subprocess.CompletedProcess(arguments, 1, "", "[warn] a line\nams: qsPea has no drawing\n")

        monkeypatch.setattr(ams_program, "run", refuses)
        assert release_fonts.fonts_staleness(build_root) == "the fonts do not build: qsPea has no drawing"
        monkeypatch.setattr(ams_program, "run", fails)
        assert release_fonts.fonts_staleness(build_root) == "ams failed: no blood on PATH"
        monkeypatch.setattr(ams_program, "status", fails)
        assert release_fonts.fonts_staleness(build_root) == "ams failed: no blood on PATH"

    def test_a_stale_senior_build_is_the_reason(self, build_root, font):
        font["told"] = "there is no green build on record"
        assert release_fonts.fonts_staleness(build_root) == (
            "the build's Senior is not current: there is no green build on record"
        )


class TestTheReleaseNotes:
    def test_the_section_runs_from_its_heading_to_the_next_level_3_heading(self):
        section = release_fonts.changelog_section(FONTLOG, VERSION)
        assert section == "\nNew letters.\n\n#### Quikscript Senior\n\n- A join.\n"

    def test_an_unreleased_heading_is_no_part_of_the_notes_and_an_empty_one_refuses_nothing(self, root):
        assert release_fonts.changelog_section(UNRELEASED, VERSION) == release_fonts.changelog_section(
            FONTLOG, VERSION
        )
        (root / "FONTLOG.md").write_text(UNRELEASED.replace("A later change.\n\n", ""))
        github = FakeGitHub()
        assert release_fonts.main(["--apply"], root=root, runner=github) == 0
        assert github.notes == release_fonts.changelog_section(FONTLOG, VERSION)

    def test_a_version_without_a_heading_has_no_section(self):
        assert release_fonts.changelog_section(FONTLOG, "16.002") is None

    def test_the_metadata_version_is_read_as_written(self, tmp_path):
        (tmp_path / "glyph_data").mkdir()
        (tmp_path / "glyph_data" / "metadata.yaml").write_text("metadata:\n  version: 16.000\n")
        assert release_fonts.metadata_version(tmp_path) == "16.000"

    def test_a_fonts_version_is_read_to_three_decimals(self, tmp_path):
        _font(tmp_path / "a.otf", 16.0)
        _font(tmp_path / "b.otf", 16.001)
        assert [release_fonts.font_version(tmp_path / name) for name in ("a.otf", "b.otf")] == [
            "16.000",
            "16.001",
        ]


class TestTheWorkflowsCheck:
    @pytest.fixture
    def downloaded(self, root) -> Path:
        """The six fonts and the manifest `--apply` uploads, as the workflow downloads them."""
        directory = root / "site"
        text = release_fonts.manifest_text(COMMIT, VERSION, _site_fonts(root), BUILT_BY)
        (directory / release_fonts.MANIFEST_NAME).write_text(text)
        return directory

    def test_the_uploaded_fonts_check_out(self, downloaded):
        assert release_fonts.verify_fonts(downloaded, VERSION, COMMIT) == []

    def test_another_commit_or_version_fails(self, downloaded):
        assert release_fonts.verify_fonts(downloaded, "16.002", OTHER_COMMIT) == [
            f"fonts.json is for version '{VERSION}', not '16.002'",
            f"fonts.json is for the commit '{COMMIT}', not '{OTHER_COMMIT}'",
        ]

    def test_a_changed_or_missing_or_extra_font_fails(self, downloaded):
        _font(downloaded / "AbbotsMortonSpaceportMono-Regular.otf", 16.002)
        (downloaded / "AbbotsMortonSpaceportSansSenior-Bold.otf").unlink()
        (downloaded / "Extra.otf").write_bytes(b"extra")
        problems = release_fonts.verify_fonts(downloaded, VERSION, COMMIT)
        assert problems[:2] == [
            "AbbotsMortonSpaceportSansSenior-Bold.otf is missing",
            "Extra.otf is not one of the six fonts",
        ]
        assert any(problem.startswith("AbbotsMortonSpaceportMono-Regular.otf") for problem in problems[2:])

    def test_the_manifest_names_the_programs_and_an_older_one_without_them_checks_out(self, downloaded):
        path = downloaded / release_fonts.MANIFEST_NAME
        manifest = json.loads(path.read_text())
        assert manifest.pop("programs") == BUILT_BY
        path.write_text(json.dumps(manifest))
        assert release_fonts.verify_fonts(downloaded, VERSION, COMMIT) == []

    def test_a_manifest_that_lists_other_fonts_fails(self, downloaded):
        manifest = json.loads((downloaded / release_fonts.MANIFEST_NAME).read_text())
        manifest["fonts"] = manifest["fonts"][:5]
        (downloaded / release_fonts.MANIFEST_NAME).write_text(json.dumps(manifest))
        assert release_fonts.verify_fonts(downloaded, VERSION, COMMIT)[0].endswith("not the six fonts")

    def test_a_tag_push_needs_the_manifest_and_a_redeploy_from_an_older_release_does_not(
        self, downloaded, capsys
    ):
        (downloaded / release_fonts.MANIFEST_NAME).unlink()
        assert release_fonts.verify_fonts(downloaded, VERSION, COMMIT) == ["fonts.json is missing"]
        assert release_fonts.verify_fonts(downloaded, VERSION) == []
        assert release_fonts.main(["verify", str(downloaded), "--version", VERSION, "--commit", COMMIT]) == 1
        err = capsys.readouterr().err
        assert release_fonts.APPLY_COMMAND in err and release_fonts.REHEARSE_APPLY_COMMAND in err

    def test_the_workflow_runs_this_check_and_names_the_upload_target(self):
        """.github/workflows/deploy.yml cannot run here, so this holds the names it shares with the tool: the tag pattern, the manifest's name, the `verify` call against the tagged commit, and the make target its errors name."""
        workflow = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text()
        assert f"- '{release_fonts.TAG_PREFIX}*'" in workflow
        assert (
            'uv run python -m engine.tools.release_fonts verify fonts --version "$VERSION" --commit "$GITHUB_SHA"'
            in workflow
        )
        assert release_fonts.MANIFEST_NAME in workflow
        assert release_fonts.APPLY_COMMAND in workflow


def _workflow() -> dict:
    document = yaml.safe_load(WORKFLOW.read_text())
    # YAML 1.1 reads the bare key `on` as the boolean true.
    document["on"] = document.pop(True, document.get("on"))
    return document


class TestTheSuitesCheck:
    """The check over the records `make test` and `make test-engine` keep, with each suite's inputs a stand-in the test moves; `engine/conftest.py` points the records under the test's directory."""

    @pytest.fixture
    def inputs(self, monkeypatch) -> dict[str, str | None]:
        inputs: dict[str, str | None] = {"make test": "f1", "make test-engine": "e1"}
        monkeypatch.setattr(make_test_key, "make_test_closure_fingerprint", lambda root: inputs["make test"])

        def closure(root):
            key = inputs["make test-engine"]
            return key, None if key is None else {}

        monkeypatch.setattr(contracts_closure, "contracts_closure", closure)
        return inputs

    def test_a_suite_has_passed_only_while_its_command_would_skip(self, tmp_path, inputs):
        none = "it has no green run on record"
        assert release_fonts.suites_unproven(tmp_path) == {"make test": none, "make test-engine": none}
        make_test_key.record_make_test_green("f1")
        assert release_fonts.suites_unproven(tmp_path) == {"make test-engine": none}
        green_record.record_green(contracts_closure.contracts_green(), "e1", files={})
        assert release_fonts.suites_unproven(tmp_path) == {}
        for command in ("make test", "make test-engine"):
            before = inputs[command]
            for moved in ("other", None):
                inputs[command] = moved
                assert list(release_fonts.suites_unproven(tmp_path)) == [command]
                assert "was over other files" in release_fonts.suites_unproven(tmp_path)[command]
            inputs[command] = before


def _step(job: str, name: str) -> dict:
    return next(step for step in _workflow()["jobs"][job]["steps"] if step.get("name") == name)


def test_each_job_of_the_workflow_may_do_only_its_own_part():
    """Only the deploy job may publish to GitHub Pages, and it may not touch the repository or its releases."""
    workflow = _workflow()
    assert workflow["permissions"] == {}
    assert {name: job["permissions"] for name, job in workflow["jobs"].items()} == {
        "build": {"contents": "write"},
        "deploy": {"pages": "write", "id-token": "write"},
        "release": {"contents": "write"},
    }


class TestTheReleaseZip:
    def test_the_zip_holds_the_fonts_in_folders_and_the_notes_and_both_licenses_beside_them(self, tmp_path):
        """Runs the workflow's zip step over the files its upload step names, laid out as the download step leaves them. The fonts are in folders by format, then family. The Open Font License asks that each copy of the fonts carry its text, and Mono bundles Departure Mono, whose copyright notice is its own."""
        fonts = [
            name
            for otf in release_fonts.release_font_names()
            for name in (otf, Path(otf).with_suffix(".woff2").name)
        ]
        contents = tmp_path / "release-contents"
        for pattern in _step("build", "Upload font files for release")["with"]["path"].split():
            matches = fnmatch.filter([f"fonts/{name}" for name in fonts], pattern)
            if not matches:
                assert (REPO_ROOT / pattern).is_file(), pattern
            for name in matches or [pattern]:
                (contents / name).parent.mkdir(parents=True, exist_ok=True)
                (contents / name).write_text(name)
        subprocess.run(
            ["bash", "-e", "-c", _step("release", "Create release zip")["run"]],
            cwd=tmp_path,
            env={**os.environ, "VERSION": VERSION},
            check=True,
            capture_output=True,
        )
        with zipfile.ZipFile(tmp_path / f"abbots-morton-spaceport-{VERSION}.zip") as archive:
            held = [name for name in archive.namelist() if not name.endswith("/")]
        folders = {"mono": "mono", "junior": "sans/junior", "senior": "sans/senior"}
        filed = [
            f"{extension}/{folders[font]}/{prefix}-{style}.{extension}"
            for extension in ("otf", "woff2")
            for font, prefix in FILE_PREFIXES.items()
            for style in STYLES
        ]
        assert sorted(held) == sorted(
            [*filed, "README.md", "FONTLOG.md", "LICENSE-OFL-1.1.txt", "LICENSE.DepartureMono.txt"]
        )


class TestTheWorkflowsRehearsal:
    def test_the_run_command_names_the_workflow_and_its_inputs(self, root):
        """The command the rehearsal prints starts this workflow with inputs it declares, and the workflow reads the version out of the tag the tool makes as the tool wrote it."""
        github = FakeGitHub()
        release = release_fonts.prepare(root, github, rehearsal=True)
        command = release_fonts.rehearsal_run_command(release)
        assert command == RUN_COMMAND
        assert (WORKFLOW.parent / release_fonts.WORKFLOW_FILE) == WORKFLOW
        inputs = _workflow()["on"]["workflow_dispatch"]["inputs"]
        assert inputs["rehearse"] == {
            "description": inputs["rehearse"]["description"],
            "type": "boolean",
            "required": False,
            "default": False,
        }
        words = command.split()
        fields = dict(pair.split("=", 1) for flag, pair in zip(words, words[1:]) if flag == "-f")
        assert fields == {"rehearse": "true", "tag": REHEARSAL_TAG} and set(fields) <= set(inputs)
        text = WORKFLOW.read_text()
        assert f"{release_fonts.REHEARSAL_PREFIX}*) ;;" in text
        assert 'rest="${tag#rehearsal/}"' in text and 'version="${rest%%-*}"' in text
        assert REHEARSAL_TAG.removeprefix(release_fonts.REHEARSAL_PREFIX).split("-")[0] == VERSION
        assert release_fonts.REHEARSE_APPLY_COMMAND in text

    def test_a_rehearsal_can_neither_deploy_nor_publish(self):
        """A rehearsal is a manual run with `rehearse` true: the deploy job and the publish step each require `rehearse` false, the publish step a tag push too, nothing else deploys or publishes, and a release tag is refused."""
        workflow = _workflow()
        jobs = workflow["jobs"]
        assert jobs["deploy"]["if"] == "inputs.rehearse != true"
        deploying = [
            name
            for name, job in jobs.items()
            for step in job["steps"]
            if "deploy-pages" in step.get("uses", "")
        ]
        assert deploying == ["deploy"]
        publishing = [
            step
            for job in jobs.values()
            for step in job["steps"]
            if "draft=false" in step.get("run", "") or "PATCH" in step.get("run", "")
        ]
        assert [step["if"] for step in publishing] == [
            "github.event_name == 'push' && inputs.rehearse != true"
        ]
        release_if = " ".join(jobs["release"]["if"].split())
        assert "(github.event_name == 'push' && needs.deploy.result == 'success')" in release_if
        assert (
            "(inputs.rehearse == true && startsWith(inputs.tag, 'rehearsal/') && needs.deploy.result == 'skipped')"
            in release_if
        )
        assert (
            "'rehearsal'" in workflow["concurrency"]["group"]
            and "'pages'" in workflow["concurrency"]["group"]
        )
        find = next(step["run"] for step in jobs["build"]["steps"] if step.get("id") == "release")
        assert find.index("release/*)") < find.index("rehearsal/*) ;;") < find.index('tag="$INPUT_TAG"')
