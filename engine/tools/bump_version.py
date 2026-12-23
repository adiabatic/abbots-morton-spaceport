"""Bump the font's version, or check what a bump keeps true (`uv run python -m engine.tools.bump_version minor|major|--check|--entry`; `make bump-minor`, `make bump-major`).

The version is written in three files, and FONTLOG.md's newest entry is headed with it:

- `metadata.version` in glyph_data/metadata.yaml, as X.YYY (`17.007`), which the build writes into the fonts and which names the release tag `release/X.YYY`;
- `[project] version` in pyproject.toml, as X.Y.0, Y being YYY read as a number (`17.7.0`);
- the project's own `[[package]]` version in uv.lock, which `uv lock` copies from pyproject.toml;
- the first `### X.YYY` heading under FONTLOG.md's `## Changelog`.

One entry may stand above that heading without a version, `### Unreleased` (`UNRELEASED`), for what changed for the font's users before the next version is chosen. It is allowed only first under `## Changelog`, and never becomes a release's notes under that name.

A version is released once its `release/X.YYY` tag exists, and a released version's entry never changes.

`minor` adds .001 to the version (17.007 to 17.008) and `major` takes the next whole number (17.007 to 18.000). Either writes the new version into glyph_data/metadata.yaml and pyproject.toml, sets the metadata's `copyright_year`, the year the fonts' copyright notice names, to the year the bump runs in (`current_year`) when the metadata has one, since the build reads the year from there and never from the clock, runs `uv lock`, and gives the new version its entry: it renames the `### Unreleased` heading, keeping the text under it, or opens an empty heading directly under `## Changelog` when there is none, and keeps an entry already open for the new version. It refuses, writing nothing, while `--check` finds a problem in the files or the released entries; while the version is unreleased, since the bump would skip it; while a release tag at or past the new version exists; when the minor part would pass 999; when the newest entry with a version is headed with neither the version nor the new one; and when an entry for the new version and an `### Unreleased` one are both open.

`--check` writes nothing, prints one line per problem and exits 1 on any: the three files disagree, the newest entry with a version is not headed with the font's, an `### Unreleased` heading is not the first, or a released entry differs from its text at its release tag. The entries in `EDITED_AFTER_RELEASE` were edited after their release, before released entries were frozen, and each is held to the digest of its text at the freeze instead. `make lint` runs the same check as its `versions` rule (`engine/tools/repo_lint.py`).

`--entry` prints the heading the open entry's release notes go under and the release tag they count from, and refuses while `--check` fails or the newest entry is released.

Every `git` call is `rev-parse` or `cat-file`, which read refs and objects and never the working tree.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
import tomllib
from datetime import datetime
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
METADATA = "glyph_data/metadata.yaml"
PYPROJECT = "pyproject.toml"
LOCK = "uv.lock"
FONTLOG = "FONTLOG.md"
CHANGELOG = "## Changelog"
UNRELEASED = "Unreleased"
TAG_PREFIX = "release/"
KINDS = ("minor", "major")
MAX_MINOR = 999
VERSION_FORM = re.compile(r"(\d+)\.(\d{3})")
VERSION_LINE = re.compile(r'version\s*=\s*"([^"]*)"')
DIGEST_LENGTH = 16
# Released entries edited after their release, before released entries were frozen, each held to `entry_digest` of its text at the freeze instead of its tag's text.
EDITED_AFTER_RELEASE = {
    "1.000": "e2264385a9c9862a",
    "8.000": "2a63cf48f46361d7",
    "10.000": "31ae43152e2460fe",
    "10.001": "7098fa205ba8f7aa",
    "11.000": "ba305f598090d57a",
    "12.000": "81eef96e693cb738",
    "14.000": "b153981f43db58a5",
    "14.001": "e3d9c93347d1e7f5",
    "14.002": "b6c90f343e05ab4e",
}

type Version = tuple[int, int]
type Lock = Callable[[Path], str | None]


def parse_version(text: str) -> Version | None:
    match = VERSION_FORM.fullmatch(text)
    return (int(match[1]), int(match[2])) if match else None


def metadata_form(version: Version) -> str:
    return f"{version[0]}.{version[1]:03d}"


def pyproject_form(version: Version) -> str:
    return f"{version[0]}.{version[1]}.0"


def successor(version: Version, kind: str) -> Version:
    return (version[0], version[1] + 1) if kind == "minor" else (version[0] + 1, 0)


@dataclass(frozen=True)
class Field:
    """A version as one file writes it: its text, the 1-based line it is on, and the span of characters it takes in the file."""

    value: str
    line: int
    start: int
    end: int


@dataclass(frozen=True)
class Entry:
    """One `### ` entry of FONTLOG.md's changelog: the heading's text after `### `, the heading's 1-based line, and the entry's text from its heading to the next heading of level 1 to 3, less trailing whitespace."""

    version: str
    line: int
    text: str


def current_year() -> int:
    """The year a bump runs in, which it writes as the metadata's `copyright_year`."""
    return datetime.now().year


def metadata_field(text: str, name: str = "version") -> Field | None:
    """The `metadata.<name>` scalar as written, `metadata.version` by default, or None when the key is missing. YAML reads `16.000` as the float 16.0, so the node's text is read instead of its value."""
    try:
        node: yaml.Node | None = yaml.compose(text)
    except yaml.YAMLError:
        return None
    for key in ("metadata", name):
        if not isinstance(node, yaml.MappingNode):
            return None
        node = next(
            (value for name, value in node.value if isinstance(name, yaml.ScalarNode) and name.value == key),
            None,
        )
    if not isinstance(node, yaml.ScalarNode):
        return None
    return Field(node.value, node.start_mark.line + 1, node.start_mark.index, node.end_mark.index)


def metadata_version(root: Path) -> str | None:
    """glyph_data/metadata.yaml's `metadata.version` as written, or None when the file or the key is missing."""
    try:
        found = metadata_field((root / METADATA).read_text(encoding="utf-8"))
    except OSError:
        return None
    return found.value if found else None


def toml_version(text: str, table: str, name: str | None = None) -> Field | None:
    """The first `version = "..."` line in a TOML table headed `table` (`[project]`, `[[package]]`), in the first such table whose `name = "<name>"` line comes before it when `name` is given."""
    inside = named = False
    offset = 0
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        stripped = line.strip()
        if stripped.startswith("["):
            inside, named = stripped == table, name is None
        elif inside and name is not None and stripped == f'name = "{name}"':
            named = True
        elif inside and named and (match := VERSION_LINE.fullmatch(stripped)):
            start = offset + line.index(stripped) + match.start(1)
            return Field(match[1], number, start, start + len(match[1]))
        offset += len(line)
    return None


def changelog_entries(text: str) -> tuple[int, list[Entry]] | None:
    """The 1-based line of the `## Changelog` heading and the `### ` entries under it in file order, or None when the text has no such heading."""
    lines = text.splitlines()
    heading = next((index for index, line in enumerate(lines) if line.rstrip() == CHANGELOG), None)
    if heading is None:
        return None
    starts: list[int] = []
    end = len(lines)
    for index in range(heading + 1, len(lines)):
        if lines[index].startswith("### "):
            starts.append(index)
        elif lines[index].startswith(("# ", "## ")):
            end = index
            break
    bounds = zip(starts, [*starts[1:], end])
    return heading + 1, [
        Entry(lines[a][4:].strip(), a + 1, "\n".join(lines[a:b]).rstrip()) for a, b in bounds
    ]


def entry_digest(entry: Entry) -> str:
    return hashlib.sha256(entry.text.encode("utf-8")).hexdigest()[:DIGEST_LENGTH]


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes | str:
    """A `git` command's output, or why it failed."""
    try:
        completed = subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, check=False)
    except OSError as error:
        return f"git could not run ({error})"
    if completed.returncode:
        message = completed.stderr.decode("utf-8", "replace").strip().splitlines()
        return f"`git {args[0]}` failed ({message[0] if message else f'exit {completed.returncode}'})"
    return completed.stdout


def released_versions(root: Path) -> list[str] | str:
    """The versions whose release tag exists, oldest first, or why git could not list them."""
    out = _git(root, "rev-parse", "--symbolic-full-name", f"--tags={TAG_PREFIX}*")
    if isinstance(out, str):
        return out
    found: dict[Version, str] = {}
    for ref in out.decode("utf-8").split():
        name = ref.removeprefix(f"refs/tags/{TAG_PREFIX}")
        if parsed := parse_version(name):
            found[parsed] = name
    return [found[version] for version in sorted(found)]


def tagged_fontlogs(root: Path, versions: Sequence[str]) -> dict[str, str | None] | str:
    """FONTLOG.md as each version's release tag holds it, None where the tag's tree has none, read through one `git cat-file --batch`."""
    if not versions:
        return {}
    request = "".join(f"{TAG_PREFIX}{version}:{FONTLOG}\n" for version in versions).encode("utf-8")
    out = _git(root, "cat-file", "--batch", stdin=request)
    if isinstance(out, str):
        return out
    texts: dict[str, str | None] = {}
    at = 0
    for version in versions:
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        texts[version] = None
        if len(header) == 3 and header[1] == b"blob":
            size = int(header[2])
            texts[version] = out[at : at + size].decode("utf-8")
            at += size + 1
    return texts


@dataclass
class Tree:
    """What the tool reads: the three version fields, FONTLOG.md and its entries, the release tags, and the problems found reading them."""

    root: Path
    version: Version | None = None
    metadata: Field | None = None
    pyproject: Field | None = None
    project: str | None = None
    lock: Field | None = None
    fontlog: str | None = None
    changelog: tuple[int, list[Entry]] | None = None
    released: list[str] | None = None
    file_problems: list[str] = field(default_factory=list)
    released_problems: list[str] = field(default_factory=list)

    @property
    def unreleased(self) -> Entry | None:
        """The `### Unreleased` entry, when it is the first."""
        entries = self.changelog[1] if self.changelog else []
        return entries[0] if entries and entries[0].version == UNRELEASED else None

    @property
    def newest(self) -> Entry | None:
        """The first entry under the changelog heading, past an `### Unreleased` one."""
        entries = self.changelog[1] if self.changelog else []
        return next(iter(entries[1:] if self.unreleased else entries), None)


def _read(tree: Tree, rel: str) -> str | None:
    try:
        return (tree.root / rel).read_text(encoding="utf-8")
    except OSError as error:
        tree.file_problems.append(f"{rel}: cannot be read ({error.strerror or error})")
        return None


def load(root: Path) -> Tree:
    """Read the tree, finding every problem in the three files, in FONTLOG.md's changelog heading, and in the released entries."""
    tree = Tree(root)
    problems = tree.file_problems
    if (text := _read(tree, METADATA)) is not None:
        tree.metadata = metadata_field(text)
        if tree.metadata is None:
            problems.append(
                f"{METADATA}: has no `metadata.version` scalar, the font's version as X.YYY (17.007)"
            )
        elif (version := parse_version(tree.metadata.value)) is None:
            problems.append(
                f"{METADATA}:{tree.metadata.line}: version `{tree.metadata.value}` is not X.YYY, a whole number and three decimals (17.007)"
            )
        else:
            tree.version = version
    if (text := _read(tree, PYPROJECT)) is not None:
        tree.pyproject = toml_version(text, "[project]")
        try:
            name = tomllib.loads(text).get("project", {}).get("name")
            tree.project = name if isinstance(name, str) else None
        except tomllib.TOMLDecodeError:
            pass
        if tree.pyproject is None:
            problems.append(f'{PYPROJECT}: has no `version = "X.Y.0"` line in its [project] table')
        elif tree.version and tree.pyproject.value != pyproject_form(tree.version):
            problems.append(
                f"{PYPROJECT}:{tree.pyproject.line}: version {tree.pyproject.value} disagrees with {METADATA}'s {metadata_form(tree.version)}, which it writes as {pyproject_form(tree.version)} (X.YYY as X.Y.0, Y being YYY as a number); make the two name one version, then run `uv lock`"
            )
    if (text := _read(tree, LOCK)) is not None and tree.pyproject is not None:
        tree.lock = toml_version(text, "[[package]]", tree.project)
        if tree.lock is None:
            problems.append(
                f"{LOCK}: has no [[package]] block with a version for {tree.project}; run `uv lock`"
            )
        elif tree.lock.value != tree.pyproject.value:
            problems.append(
                f"{LOCK}:{tree.lock.line}: the project's version {tree.lock.value} is not {PYPROJECT}'s {tree.pyproject.value}; run `uv lock`"
            )
    if (text := _read(tree, FONTLOG)) is not None:
        tree.fontlog = text
        tree.changelog = changelog_entries(text)
        if tree.changelog is None:
            problems.append(
                f"{FONTLOG}: has no `{CHANGELOG}` heading, which the `### X.YYY` entries go under"
            )
        else:
            problems.extend(
                f"{FONTLOG}:{entry.line}: `### {UNRELEASED}` stands under another entry, and only the first entry may be headed so; move its text to the top"
                for entry in tree.changelog[1][1:]
                if entry.version == UNRELEASED
            )
    released = released_versions(root)
    if isinstance(released, str):
        tree.released_problems.append(f"cannot list the release tags: {released}")
    else:
        tree.released = released
        tree.released_problems.extend(released_entry_problems(root, tree.changelog, released))
    return tree


def released_entry_problems(
    root: Path, changelog: tuple[int, list[Entry]] | None, released: Sequence[str]
) -> list[str]:
    """A line for each released version whose entry differs from its text at its release tag or, for a version in `EDITED_AFTER_RELEASE`, from the digest recorded there."""
    if changelog is None:
        return []
    tagged = tagged_fontlogs(root, [version for version in released if version not in EDITED_AFTER_RELEASE])
    if isinstance(tagged, str):
        return [f"cannot read {FONTLOG} at the release tags: {tagged}"]
    entries = {entry.version: entry for entry in reversed(changelog[1])}
    keep = "a released entry never changes, since it records what was true of that release"
    instead = f"put what changed for the font's users in the commit message, or in the open entry or `### {UNRELEASED}` if there is one"
    problems: list[str] = []
    for version in released:
        tag = f"{TAG_PREFIX}{version}"
        entry = entries.get(version)
        if version in EDITED_AFTER_RELEASE:
            if entry is None:
                problems.append(
                    f"{FONTLOG}: the {version} entry is missing, and {keep}; restore it (`git log -p {FONTLOG}`)"
                )
            elif entry_digest(entry) != EDITED_AFTER_RELEASE[version]:
                problems.append(
                    f"{FONTLOG}:{entry.line}: the {version} entry has changed, and {keep}; restore it (`git log -p {FONTLOG}`) and {instead}"
                )
            continue
        text = tagged[version]
        then = changelog_entries(text) if text is not None else None
        before = next((item.text for item in then[1] if item.version == version), None) if then else None
        if (entry.text if entry else None) == before:
            continue
        if entry is None:
            problems.append(
                f"{FONTLOG}: the {version} entry is missing, and {keep}; restore it from `git show {tag}:{FONTLOG}`"
            )
        else:
            problems.append(
                f"{FONTLOG}:{entry.line}: the {version} entry differs from its text at {tag}, and {keep}; restore it (`git diff {tag} -- {FONTLOG}` shows the edit) and {instead}"
            )
    return problems


def newest_entry_problem(tree: Tree) -> str | None:
    """Why the newest entry is not headed with the version, or None when it is or the version is unknown."""
    if tree.changelog is None or tree.version is None:
        return None
    version = metadata_form(tree.version)
    newest = tree.newest
    if newest is None:
        return f"{FONTLOG}:{tree.changelog[0]}: has no `### X.YYY` entry under `{CHANGELOG}`; open `### {version}` there"
    if newest.version == version:
        return None
    head = f"{FONTLOG}:{newest.line}: the newest entry is `### {newest.version}`, but {METADATA}'s version is {version}"
    found = parse_version(newest.version)
    if found is None:
        return f"{head}; an entry's heading is its version as X.YYY, so rename it, or open `### {version}` above it"
    if found < tree.version:
        return f"{head}; open `### {version}` directly under `{CHANGELOG}`"
    return f"{head}, and an entry opens only with its version's bump (`make bump-minor`, `make bump-major`, which keep an entry already open), when the user wants a release; unless the user asked for one, take the heading out and put what changed for the font's users in the commit message"


def check(tree: Tree) -> list[str]:
    newest = newest_entry_problem(tree)
    return [*tree.file_problems, *([newest] if newest else []), *tree.released_problems]


def entry(tree: Tree) -> tuple[bool, list[str]]:
    """The open entry's heading and the release tag its notes count from, or the problems and the refusal. Once the version is released, the open entry is the `### Unreleased` one, if there is one."""
    problems = check(tree)
    if problems:
        return False, problems
    newest = tree.newest
    assert newest is not None and tree.version is not None and tree.released is not None
    if newest.version in tree.released and tree.unreleased:
        return True, [
            f"{FONTLOG}:{tree.unreleased.line}: `### {UNRELEASED}` is open; write what changed for the font's users since {TAG_PREFIX}{newest.version} under it. `make bump-minor` and `make bump-major` rename it to the version they bump to, and it becomes that release's notes."
        ]
    if newest.version in tree.released:
        return False, [
            f"{FONTLOG}:{newest.line}: the newest entry, `### {newest.version}`, is released ({TAG_PREFIX}{newest.version}), and a released entry never changes. Put what changed for the font's users in the commit message, or, when the user wants a release, open the next entry with `make bump-minor` or `make bump-major`"
        ]
    earlier = [name for name in tree.released if (parse_version(name) or (0, 0)) < tree.version]
    since = f" since {TAG_PREFIX}{earlier[-1]}" if earlier else ""
    return True, [
        f"{FONTLOG}:{newest.line}: `### {newest.version}` is unreleased; write what changed for the font's users{since} under it. The entry becomes the release's notes; HACKING.md § Cutting a release gives the steps after it."
    ]


def run_uv_lock(root: Path) -> str | None:
    """Refresh uv.lock with `uv lock` in the root, returning its error output when it fails."""
    try:
        completed = subprocess.run(["uv", "lock"], cwd=root, capture_output=True, text=True, check=False)
    except OSError as error:
        return str(error)
    return None if completed.returncode == 0 else completed.stderr.strip() or f"exit {completed.returncode}"


def _replace(text: str, found: Field, value: str) -> str:
    return text[: found.start] + value + text[found.end :]


def open_entry(text: str, heading_line: int, version: str) -> tuple[str, int]:
    """FONTLOG.md's text with an empty `### <version>` entry directly under the `## Changelog` heading on 1-based line `heading_line`, a blank line on each side, and the new heading's 1-based line."""
    lines = (text if text.endswith("\n") else text + "\n").splitlines(keepends=True)
    at = heading_line
    while at < len(lines) and not lines[at].strip():
        at += 1
    blank_before = at == heading_line
    added = ["\n"] * blank_before + [f"### {version}\n"] + ["\n"] * (at < len(lines))
    lines[at:at] = added
    return "".join(lines), at + blank_before + 1


def rename_entry(text: str, entry: Entry, version: str) -> str:
    """FONTLOG.md's text with `entry`'s heading naming `version` and everything under it kept."""
    lines = text.splitlines(keepends=True)
    at = entry.line - 1
    lines[at] = lines[at].replace(entry.version, version, 1)
    return "".join(lines)


def bump(tree: Tree, kind: str, lock: Lock = run_uv_lock) -> tuple[bool, list[str]]:
    """Bump the version by `kind` and give it its entry, or refuse; either way, the lines to print."""
    if problems := [*tree.file_problems, *tree.released_problems]:
        return False, problems
    assert (
        tree.version
        and tree.metadata
        and tree.pyproject
        and tree.lock
        and tree.changelog
        and tree.fontlog is not None
    )
    assert tree.released is not None
    current = metadata_form(tree.version)
    where = f"{METADATA}:{tree.metadata.line}"
    tag = f"{TAG_PREFIX}{current}"
    if current not in tree.released:
        return False, [
            f"{where}: version {current} has no {tag} tag, so it is unreleased and a bump would skip it; release it first (HACKING.md § Cutting a release), or ask the user which version its entry ships under. If origin has {tag}, run `git fetch --tags`"
        ]
    target = successor(tree.version, kind)
    if target[1] > MAX_MINOR:
        return False, [
            f"{where}: version {current} has no minor successor in the X.YYY form; run `make bump-major`"
        ]
    new, new_pyproject = metadata_form(target), pyproject_form(target)
    newest_release = tree.released[-1]
    if (parse_version(newest_release) or (0, 0)) >= target:
        return False, [
            f"{where}: version {current} is behind the newest release, {TAG_PREFIX}{newest_release}, so the {kind} bump to {new} would not follow it; set the version to {newest_release} first"
        ]
    newest, unreleased = tree.newest, tree.unreleased
    if newest is not None and newest.version == new and unreleased is not None:
        return False, [
            f"{FONTLOG}:{unreleased.line}: `### {UNRELEASED}` and `### {new}` are both open, and the bump gives {new} one entry; put both texts under one of the headings and take the other out"
        ]
    if newest is not None and newest.version == new:
        fontlog, opened = tree.fontlog, f"{FONTLOG}:{newest.line}: kept the open `### {new}` entry"
    elif unreleased is not None and (newest is None or newest.version == current):
        fontlog = rename_entry(tree.fontlog, unreleased, new)
        opened = f"{FONTLOG}:{unreleased.line}: renamed `### {UNRELEASED}` to `### {new}`"
    elif newest is None or newest.version == current:
        fontlog, line = open_entry(tree.fontlog, tree.changelog[0], new)
        opened = f"{FONTLOG}:{line}: opened `### {new}`"
    else:
        return False, [
            newest_entry_problem(tree)
            or f"{FONTLOG}:{newest.line}: the newest entry is neither {current} nor {new}"
        ]
    root = tree.root
    metadata_text = (root / METADATA).read_text(encoding="utf-8")
    year_field, year = metadata_field(metadata_text, "copyright_year"), str(current_year())
    edits = [(tree.metadata, new)] + ([(year_field, year)] if year_field and year_field.value != year else [])
    for found, value in sorted(edits, key=lambda edit: edit[0].start, reverse=True):
        metadata_text = _replace(metadata_text, found, value)
    (root / METADATA).write_text(metadata_text, encoding="utf-8")
    (root / PYPROJECT).write_text(
        _replace((root / PYPROJECT).read_text(encoding="utf-8"), tree.pyproject, new_pyproject),
        encoding="utf-8",
    )
    if fontlog != tree.fontlog:
        (root / FONTLOG).write_text(fontlog, encoding="utf-8")
    lines = [f"{METADATA}: {current} -> {new}"]
    if year_field and year_field.value != year:
        lines.append(f"{METADATA}: copyright_year {year_field.value} -> {year}")
    lines.append(f"{PYPROJECT}: {tree.pyproject.value} -> {new_pyproject}")
    failure = lock(root)
    try:
        locked = toml_version((root / LOCK).read_text(encoding="utf-8"), "[[package]]", tree.project)
    except OSError:
        locked = None
    if failure or locked is None or locked.value != new_pyproject:
        return False, [
            *lines,
            opened,
            f"{LOCK}: `uv lock` did not bring the project's version to {new_pyproject}{f' ({failure})' if failure else ''}; fix that and run `uv lock`, then `uv run python -m engine.tools.bump_version --check`",
        ]
    return True, [
        *lines,
        f"{LOCK}: {tree.lock.value} -> {locked.value}",
        opened,
        f"Next: see that the {new} entry says what changed for the font's users since {tag}; HACKING.md § Cutting a release gives the rest of the release.",
    ]


def main(argv: Sequence[str] | None = None, root: Path = REPO_ROOT, lock: Lock = run_uv_lock) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.bump_version",
        description="Bump the font's version and open its FONTLOG.md entry, or check what a bump keeps true.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("kind", nargs="?", choices=KINDS, help="the part of the version to bump")
    mode.add_argument(
        "--check",
        action="store_true",
        help="check the version files, FONTLOG.md's newest entry and the released entries",
    )
    mode.add_argument(
        "--entry",
        action="store_true",
        help="name the FONTLOG.md entry the release notes go under, or refuse when it is released",
    )
    args = parser.parse_args(argv)
    tree = load(root)
    if args.check:
        lines = check(tree)
        ok = not lines
        if ok and tree.version:
            lines = [
                f"{metadata_form(tree.version)}: the version files and {FONTLOG}'s newest entry agree, and every released entry is as released"
            ]
    elif args.entry:
        ok, lines = entry(tree)
    else:
        ok, lines = bump(tree, args.kind, lock)
    for line in lines:
        print(line, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
