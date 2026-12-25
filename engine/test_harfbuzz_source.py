"""Tests for `engine/tools/harfbuzz_source.py` over a synthetic lock and sdist, with the download replaced by a local copy, so no test reaches the network."""

import hashlib
import io
import shutil
import tarfile
from pathlib import Path

import pytest

from engine.tools import harfbuzz_source

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sdist(path: Path, version: str, members: dict[str, bytes]) -> str:
    """Write a gzipped tar of `members` under `uharfbuzz-<version>/` and return its SHA-256."""
    with tarfile.open(path, "w:gz") as archive:
        for name, content in members.items():
            info = tarfile.TarInfo(f"uharfbuzz-{version}/{name}")
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lock(root: Path, version: str, digest: str) -> None:
    (root / "uv.lock").write_text(f"""version = 1

[[package]]
name = "other"
version = "9.9.9"
sdist = {{ url = "https://example.invalid/other.tar.gz", hash = "sha256:{'0' * 64}", size = 1 }}

[[package]]
name = "uharfbuzz"
version = "{version}"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "https://example.invalid/uharfbuzz-{version}.tar.gz", hash = "sha256:{digest}", size = 1 }}
""")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A root with a lock that pins a synthetic sdist, and `_fetch` replaced by a hash-checked copy of that sdist that counts its calls."""
    root = tmp_path / "root"
    root.mkdir()
    sdist = tmp_path / "sdist.tar.gz"
    digest = _sdist(
        sdist,
        "1.2.3",
        {
            "harfbuzz/src/harfbuzz.cc": b"// amalgamation\n",
            "harfbuzz/src/OT/glyf.hh": b"// nested\n",
            "src/uharfbuzz/_harfbuzz.pyx": b"# not HarfBuzz\n",
            "setup.py": b"# not HarfBuzz\n",
        },
    )
    _lock(root, "1.2.3", digest)
    fetches: list[str] = []

    def fetch(pin: harfbuzz_source.SdistPin, destination: Path) -> None:
        fetches.append(pin.url)
        shutil.copyfile(sdist, destination)
        if hashlib.sha256(destination.read_bytes()).hexdigest() != pin.sha256:
            raise harfbuzz_source.HarfBuzzSourceError("hash mismatch")

    monkeypatch.setattr(harfbuzz_source, "_fetch", fetch)
    return root, digest, fetches


def test_the_live_lock_pins_a_uharfbuzz_sdist():
    """The checkout's own `uv.lock` names what the build script needs: a version, an sdist URL and a SHA-256."""
    pin = harfbuzz_source.locked_pin(REPO_ROOT / "uv.lock")
    assert pin.url.endswith(f"uharfbuzz-{pin.version}.tar.gz")
    assert len(pin.sha256) == 64 and set(pin.sha256) <= set("0123456789abcdef")


def test_the_tree_is_the_sdists_harfbuzz_sources_and_nothing_else(checkout):
    root, digest, fetches = checkout
    source = harfbuzz_source.ensure_source(root)
    assert source == root / harfbuzz_source.STORE / "uharfbuzz-1.2.3" / "src"
    assert sorted(str(path.relative_to(source)) for path in source.rglob("*") if path.is_file()) == [
        "OT/glyf.hh",
        "harfbuzz.cc",
    ]
    assert (source.parent / harfbuzz_source.STAMP_NAME).read_text().strip() == digest
    assert len(fetches) == 1
    assert [path.name for path in (root / harfbuzz_source.STORE).iterdir()] == ["uharfbuzz-1.2.3"]


def test_a_stamped_tree_is_not_fetched_again(checkout):
    root, _digest, fetches = checkout
    first = harfbuzz_source.ensure_source(root)
    assert harfbuzz_source.ensure_source(root) == first
    assert len(fetches) == 1


def test_a_tree_in_the_crates_target_is_copied_without_a_fetch(checkout):
    """A checkout whose download stands in the sweep crate's `target`, where older commits keep it, needs no network. A tree there of another sdist is not taken."""
    root, digest, fetches = checkout
    source = harfbuzz_source.ensure_source(root)
    crates = root / "engine" / "sweep-rs" / "target" / "harfbuzz" / "uharfbuzz-1.2.3"
    crates.parent.mkdir(parents=True)
    source.parent.rename(crates)
    assert harfbuzz_source.ensure_source(root) == source
    assert (source / "OT" / "glyf.hh").read_bytes() == b"// nested\n"
    assert (source.parent / harfbuzz_source.STAMP_NAME).read_text().strip() == digest
    assert (crates / harfbuzz_source.STAMP_NAME).read_text().strip() == digest
    assert len(fetches) == 1
    shutil.rmtree(source.parent)
    (crates / harfbuzz_source.STAMP_NAME).write_text("f" * 64 + "\n")
    assert harfbuzz_source.ensure_source(root) == source
    assert len(fetches) == 2


def test_the_crates_build_finds_a_copy_where_its_build_script_reads_it(checkout):
    """`ensure_source` leaves the crate's `target` alone, and `ensure_crate_source` puts the stamped tree there, over one of another sdist too."""
    root, digest, fetches = checkout
    kept = harfbuzz_source.ensure_source(root)
    assert not (root / "engine" / "sweep-rs").exists()
    source = harfbuzz_source.ensure_crate_source(root)
    assert source == root / "engine" / "sweep-rs" / "target" / "harfbuzz" / "uharfbuzz-1.2.3" / "src"
    assert (source.parent / "sdist.sha256").read_text().strip() == digest
    (source / "stale.cc").write_text("// from another sdist\n")
    (source.parent / harfbuzz_source.STAMP_NAME).write_text("f" * 64 + "\n")
    assert harfbuzz_source.ensure_crate_source(root) == source
    assert sorted(path.name for path in source.iterdir()) == sorted(path.name for path in kept.iterdir())
    assert len(fetches) == 1


def test_a_tree_stamped_with_another_hash_is_replaced(checkout):
    root, digest, fetches = checkout
    source = harfbuzz_source.ensure_source(root)
    (source / "stale.cc").write_text("// from another sdist\n")
    (source.parent / harfbuzz_source.STAMP_NAME).write_text("f" * 64 + "\n")
    assert harfbuzz_source.ensure_source(root) == source
    assert not (source / "stale.cc").exists()
    assert (source.parent / harfbuzz_source.STAMP_NAME).read_text().strip() == digest
    assert len(fetches) == 2


def test_an_sdist_with_another_hash_is_refused_and_leaves_no_tree(checkout):
    root, _digest, _fetches = checkout
    _lock(root, "1.2.3", "a" * 64)
    with pytest.raises(harfbuzz_source.HarfBuzzSourceError, match="hash mismatch"):
        harfbuzz_source.ensure_source(root)
    assert not (root / harfbuzz_source.STORE / "uharfbuzz-1.2.3").exists()
    assert list((root / harfbuzz_source.STORE).iterdir()) == []


def test_an_sdist_without_the_amalgamation_is_refused(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    sdist = tmp_path / "sdist.tar.gz"
    digest = _sdist(sdist, "1.2.3", {"harfbuzz/src/hb.h": b"// header\n"})
    _lock(root, "1.2.3", digest)
    monkeypatch.setattr(
        harfbuzz_source, "_fetch", lambda pin, destination: shutil.copyfile(sdist, destination) and None
    )
    with pytest.raises(harfbuzz_source.HarfBuzzSourceError, match="no harfbuzz.cc"):
        harfbuzz_source.ensure_source(root)
    assert not (root / harfbuzz_source.STORE / "uharfbuzz-1.2.3").exists()


def test_a_lock_without_the_package_is_an_error(tmp_path):
    (tmp_path / "uv.lock").write_text('version = 1\n\n[[package]]\nname = "other"\nversion = "1"\n')
    with pytest.raises(harfbuzz_source.HarfBuzzSourceError, match="pins no uharfbuzz"):
        harfbuzz_source.locked_pin(tmp_path / "uv.lock")


@pytest.mark.parametrize("crate", [True, False], ids=["with-the-crate", "without-it"])
def test_the_command_fills_the_crate_s_place_only_in_a_checkout_that_has_the_crate(
    crate, tmp_path, monkeypatch, capsys
):
    if crate:
        (tmp_path / harfbuzz_source.CRATE).mkdir(parents=True)
    filled = []
    monkeypatch.setattr(harfbuzz_source, "ROOT", tmp_path)
    monkeypatch.setattr(harfbuzz_source, "ensure_source", lambda: tmp_path / "tree")
    monkeypatch.setattr(harfbuzz_source, "ensure_crate_source", lambda: filled.append(True))
    assert harfbuzz_source.main() == 0
    assert capsys.readouterr().out == f"{tmp_path / 'tree'}\n"
    assert filled == [True] * crate
