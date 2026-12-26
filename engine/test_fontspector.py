"""Tests for `engine/tools/fontspector.py`, with the download replaced by a local archive, so no test reaches the network or runs Fontspector."""

import hashlib
import io
import tarfile
import tomllib
from pathlib import Path

import pytest

from engine.tools import fontspector

REPO_ROOT = Path(__file__).resolve().parents[1]
MACHINE = ("Linux", "x86_64")


def _archive(path: Path, members: dict[str, bytes]) -> str:
    """Write a gzipped tar of `members` and return its SHA-256."""
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def release(tmp_path, monkeypatch):
    """A function that puts an archive of `members` up as the pinned release for this machine, and the list of URLs fetched."""
    fetches: list[str] = []
    archive = tmp_path / "release.tar.gz"

    def publish(members: dict[str, bytes], sha256: str | None = None) -> None:
        digest = _archive(archive, members)
        monkeypatch.setattr(fontspector, "PINS", {MACHINE: ("some-triple", sha256 or digest)})

    def fetch(url: str, destination: Path) -> None:
        fetches.append(url)
        destination.write_bytes(archive.read_bytes())

    monkeypatch.setattr(fontspector, "_fetch", fetch)
    monkeypatch.setattr(fontspector.platform, "system", lambda: MACHINE[0])
    monkeypatch.setattr(fontspector.platform, "machine", lambda: MACHINE[1])
    return publish, fetches


def _files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def test_the_binary_is_fetched_once_and_nothing_else_is_unpacked(tmp_path, release):
    publish, fetches = release
    publish({"dir/README": b"no", "../escape": b"no", "dir/fontspector": b"#!/bin/sh\n"})
    root = tmp_path / "root"
    binary = fontspector.ensure_binary(root)
    assert binary.read_bytes() == b"#!/bin/sh\n"
    assert binary.stat().st_mode & 0o111
    assert fontspector.ensure_binary(root) == binary
    assert len(fetches) == 1 and fontspector.VERSION in fetches[0]
    assert _files(root) == [binary]


def test_an_archive_with_another_hash_is_refused(tmp_path, release):
    publish, _ = release
    publish({"dir/fontspector": b"other"}, sha256="0" * 64)
    with pytest.raises(fontspector.FontspectorError, match="not the pinned"):
        fontspector.ensure_binary(tmp_path / "root")
    assert not _files(tmp_path / "root")


def test_an_archive_without_the_binary_is_refused(tmp_path, release):
    publish, _ = release
    publish({"dir/README": b"no"})
    with pytest.raises(fontspector.FontspectorError, match="holds no file"):
        fontspector.ensure_binary(tmp_path / "root")
    assert not _files(tmp_path / "root")


def test_a_platform_without_a_pin_is_refused(tmp_path, release, monkeypatch):
    publish, fetches = release
    publish({"dir/fontspector": b"x"})
    monkeypatch.setattr(fontspector.platform, "machine", lambda: "riscv64")
    with pytest.raises(fontspector.FontspectorError, match="Linux riscv64"):
        fontspector.ensure_binary(tmp_path / "root")
    assert not fetches


def test_no_arguments_give_the_short_form_of_the_repository_profile():
    assert fontspector.command(Path("fs"), [Path("a.otf"), Path("b.otf")], []) == [
        "fs",
        "--skip-network",
        "-p",
        str(fontspector.PROFILE),
        "-e",
        "fatal",
        "--succinct",
        "a.otf",
        "b.otf",
    ]


@pytest.mark.parametrize(
    "arguments, dropped",
    [
        (["-p", "monotype"], "-p"),
        (["-pmonotype"], "-p"),
        (["--profile=monotype"], "-p"),
        (["-e", "fail"], "-e"),
        (["--error-code-on", "fail"], "-e"),
    ],
)
def test_an_argument_replaces_the_default_it_names(arguments, dropped):
    """Fontspector refuses an option given twice, so the default goes when the arguments name it, and the other default stays."""
    built = fontspector.command(Path("fs"), [Path("a.otf")], arguments)
    assert built[-len(arguments) - 1 :] == [*arguments, "a.otf"]
    defaults = built[1 : -len(arguments) - 1]
    assert dropped not in defaults
    assert {"-p", "-e"} - {dropped} <= set(defaults)
    assert "--succinct" not in built


def test_a_long_option_is_not_taken_for_a_short_one():
    built = fontspector.command(Path("fs"), [Path("a.otf")], ["--exclude-checkid", "rupee"])
    assert built[1:6] == ["--skip-network", "-p", str(fontspector.PROFILE), "-e", "fatal"]


def test_missing_fonts_name_the_command_that_publishes_them(tmp_path):
    with pytest.raises(fontspector.FontspectorError, match="make all"):
        fontspector.family_fonts(tmp_path)


def test_an_excluded_check_names_the_issue_that_decided_it():
    text = (REPO_ROOT / fontspector.PROFILE).read_text()
    for check in tomllib.loads(text)["exclude_checks"]:
        (line,) = [line for line in text.splitlines() if f'"{check}"' in line]
        assert "#" in line.split(f'"{check}"', 1)[1], check
