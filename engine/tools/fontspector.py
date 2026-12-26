"""`make fontspector`: check the six fonts in site/ with Fontspector, the Rust port of Font Bakery, and print what it complains about.

The checks are the ones `PROFILE` lists. Each family is checked in a run of its own, because Fontspector takes the files of one directory for one family, so its family checks would compare Mono with the Sans fonts, which stand beside it in site/.

With no arguments, each run prints one line for each check that warns or fails on a font. Arguments go to Fontspector in place of that short form, so `make fontspector ARGS='-c rupee'` prints one check's whole message, and `ARGS='-p monotype -c monotype/unnecessary_tables'` runs a check that `PROFILE` leaves out. `--skip-network` is always passed: the check it skips, `fontdata_namecheck`, sends the family names to a web service and reports an error whenever the service does not answer.

A complaint does not fail the command, since whether to act on one is a decision that issue #654 and its sub-issues hold: it passes `-e fatal` unless the arguments name another threshold. It fails when Fontspector cannot be fetched or run, or refuses its arguments.

The binary is the release `VERSION` names, downloaded once to `STORE` and refused unless the archive has the SHA-256 that `PINS` gives. To move to another release, change `VERSION` and the hashes, which `gh release view fontspector-v<version> -R fonttools/fontspector --json assets` prints.

The module checks the fonts as they stand in site/; the make target publishes them first.

Run as: uv run python -m engine.tools.fontspector [FONTSPECTOR ARGUMENTS]
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Sequence
from pathlib import Path

from engine.pipeline import fingerprint
from engine.pipeline.build_family import font_file_name

ROOT = Path(__file__).resolve().parents[2]
SITE = Path("site")
PROFILE = Path("engine") / "tools" / "fontspector.toml"
# A cache of a download pinned by hash, so deleting it costs one fetch.
STORE = Path("var") / "fontspector"
FAMILIES = ("mono", "junior", "senior")
STYLES = ("Regular", "Bold")

VERSION = "1.9.3"
RELEASES = "https://github.com/fonttools/fontspector/releases/download"
# By `platform.system()` and `platform.machine()`: the release's name for the platform, and the SHA-256 of its archive.
PINS = {
    ("Darwin", "arm64"): (
        "aarch64-apple-darwin",
        "591189a77cf60ed364100deb7ec8bccab3701378ca975cd749b4ae6aa3dcf5c4",
    ),
    ("Linux", "x86_64"): (
        "x86_64-unknown-linux-gnu",
        "4e2c04c91ed9961786e038dca51ce793ab730596255807eeb13e8fa55ac3ca52",
    ),
}
BINARY_NAME = "fontspector"
FETCH_TIMEOUT = 120


class FontspectorError(RuntimeError):
    """Fontspector could not be fetched, verified or unpacked, or the fonts it checks are missing."""


def _fetch(url: str, destination: Path) -> None:
    try:
        with (
            urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as response,
            destination.open("wb") as out,
        ):
            while chunk := response.read(1 << 16):
                out.write(chunk)
    except OSError as error:
        raise FontspectorError(
            f"could not fetch {url} ({error}); the first run of a Fontspector version needs the network"
        ) from None


def _unpack(archive: Path, destination: Path) -> None:
    """Write the archive's one file named `BINARY_NAME` to `destination`, executable. Nothing else in the archive is written, whatever its path."""
    with tarfile.open(archive, "r:gz") as release:
        for member in release:
            if member.isfile() and Path(member.name).name == BINARY_NAME:
                source = release.extractfile(member)
                assert source is not None, member.name
                with source, destination.open("wb") as out:
                    shutil.copyfileobj(source, out)
                destination.chmod(0o755)
                return
    raise FontspectorError(f"{archive.name} holds no file named {BINARY_NAME}")


def ensure_binary(root: Path = ROOT) -> Path:
    """Return the pinned Fontspector binary under `root`'s `STORE`, fetching it when it is not there. It is unpacked in a temporary directory beside its home and renamed into place once the archive's hash is checked, so a file at that path is whole."""
    target = root / STORE / f"{BINARY_NAME}-{VERSION}"
    if target.is_file():
        return target
    machine = (platform.system(), platform.machine())
    if machine not in PINS:
        raise FontspectorError(
            f"no Fontspector binary is pinned for {' '.join(machine)}; `PINS` in engine/tools/fontspector.py lists the platforms"
        )
    triple, sha256 = PINS[machine]
    name = f"{BINARY_NAME}-{VERSION}-{triple}.tar.gz"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch.") as scratch:
        archive = Path(scratch) / name
        print(f"fontspector: fetching {name}", file=sys.stderr)
        _fetch(f"{RELEASES}/fontspector-v{VERSION}/{name}", archive)
        digest = fingerprint.file_sha256(archive)
        if digest != sha256:
            raise FontspectorError(f"{name} has SHA-256 {digest}, not the pinned {sha256}")
        unpacked = Path(scratch) / BINARY_NAME
        _unpack(archive, unpacked)
        os.replace(unpacked, target)
    return target


def _names_option(arguments: Sequence[str], short: str, long: str) -> bool:
    """Whether `arguments` give the option in any form Fontspector takes: `-e fail`, `-efail`, `--error-code-on fail` or `--error-code-on=fail`."""
    return any(
        argument == long
        or argument.startswith(f"{long}=")
        or (argument.startswith(short) and not argument.startswith("--"))
        for argument in arguments
    )


def command(binary: Path, fonts: Sequence[Path], arguments: Sequence[str]) -> list[str]:
    """The Fontspector command that checks `fonts`, one family's, with the defaults the module docstring gives for what `arguments` leave out. Fontspector refuses an option given twice, so a default is dropped when the arguments give their own."""
    options = [] if "--skip-network" in arguments else ["--skip-network"]
    if not _names_option(arguments, "-p", "--profile"):
        options += ["-p", str(PROFILE)]
    if not _names_option(arguments, "-e", "--error-code-on"):
        options += ["-e", "fatal"]
    return [str(binary), *options, *(arguments or ["--succinct"]), *map(str, fonts)]


def family_fonts(root: Path = ROOT) -> list[list[Path]]:
    """Each family's published fonts, relative to `root`. Raises `FontspectorError` when any is missing."""
    families = [[SITE / font_file_name(family, style) for style in STYLES] for family in FAMILIES]
    missing = [str(font) for fonts in families for font in fonts if not (root / font).is_file()]
    if missing:
        raise FontspectorError(f"{', '.join(missing)} not found; `make all` publishes the fonts")
    return families


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        families = family_fonts()
        binary = ensure_binary()
    except FontspectorError as error:
        print(f"fontspector: {error}", file=sys.stderr)
        return 1
    status = 0
    for fonts in families:
        sys.stdout.flush()
        returncode = subprocess.run(command(binary, fonts, arguments), cwd=ROOT, check=False).returncode
        status = status or returncode
    return status


if __name__ == "__main__":
    sys.exit(main())
