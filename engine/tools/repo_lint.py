"""`make lint`: the repository's text rules, checked in a few seconds over every tracked or untracked-unignored file.

Each rule in `RULES` takes a `Tree` and yields `Violation`s, which print as `path:line: rule-id: message`, where the message says what to do instead. `make test` runs the lint before the suite, so its failures show even when the suite skips on its green record.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


class Tree:
    """The files one run reads, repo-relative: the ones `files` names, or every tracked or untracked-unignored file that exists in the checkout at `root`. Texts are read once and cached; a file that is not UTF-8 has no text."""

    def __init__(self, root: Path, files: Iterable[str] | None = None) -> None:
        self.root = root
        self._files = sorted(files) if files is not None else None
        self._texts: dict[str, str | None] = {}

    def files(self) -> list[str]:
        if self._files is None:
            listed = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                cwd=self.root,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self._files = sorted({rel for rel in listed.split("\0") if rel and (self.root / rel).is_file()})
        return self._files

    def matching(self, *patterns: str) -> list[str]:
        """The files whose repo-relative path matches one of the `fnmatch` patterns, in which `*` also matches `/`."""
        return [rel for rel in self.files() if any(fnmatch.fnmatchcase(rel, pattern) for pattern in patterns)]

    def text(self, rel: str) -> str | None:
        if rel not in self._texts:
            try:
                self._texts[rel] = (self.root / rel).read_text(encoding="utf-8")
            except OSError, UnicodeDecodeError:
                self._texts[rel] = None
        return self._texts[rel]


# --- markdownlint ---------------------------------------------------------------------------------

MARKDOWNLINT_LINE = re.compile(
    r"^(?P<path>[^\s:][^:]*):(?P<line>\d+)(?::\d+)?\s+(?:(?:error|warning)\s+)?(?P<message>(?P<rule>MD\d{3})/\S+.*)$"
)
MARKDOWNLINT_HINTS = {
    "MD060": "pad the cells with spaces so that every `|` lines up with the header row's; ",
}


def markdownlint_command() -> list[str] | None:
    """The markdownlint-cli2 on PATH, else `npx --yes markdownlint-cli2`, else None."""
    if (installed := shutil.which("markdownlint-cli2")) is not None:
        return [installed]
    if (npx := shutil.which("npx")) is not None:
        return [npx, "--yes", "markdownlint-cli2"]
    return None


def rule_markdownlint(tree: Tree) -> Iterator[Violation]:
    """markdownlint-cli2 passes on every Markdown file, with `.markdownlint-cli2.yaml` as the config. The files are passed as literal paths (`:` prefix) under `--no-globs`, so the run reads the same files as the other rules."""
    files = tree.matching("*.md")
    if not files:
        return
    command = markdownlint_command()
    if command is None:
        yield Violation(
            ".markdownlint-cli2.yaml",
            1,
            "markdownlint",
            "neither markdownlint-cli2 nor npx is on PATH; install markdownlint-cli2 (`brew install markdownlint-cli2` or `npm install --global markdownlint-cli2`), or Node.js, whose npx runs it",
        )
        return
    result = subprocess.run(
        [*command, "--no-globs", *(f":{rel}" for rel in files)], cwd=tree.root, capture_output=True, text=True
    )
    if result.returncode == 0:
        return
    found = False
    for line in (result.stdout + result.stderr).splitlines():
        match = MARKDOWNLINT_LINE.match(line)
        if match is None:
            continue
        found = True
        rule = match["rule"]
        hint = MARKDOWNLINT_HINTS.get(rule, "")
        yield Violation(
            match["path"],
            int(match["line"]),
            "markdownlint",
            f"{match['message']}; {hint}https://github.com/DavidAnson/markdownlint/blob/main/doc/{rule.lower()}.md",
        )
    if not found:
        output = " | ".join(line for line in (result.stderr or result.stdout).splitlines() if line.strip())
        yield Violation(
            ".markdownlint-cli2.yaml",
            1,
            "markdownlint",
            f"`{' '.join(command)}` exited {result.returncode} without naming a violation: {output[:500]}",
        )


RULES: dict[str, Callable[[Tree], Iterable[Violation]]] = {
    "markdownlint": rule_markdownlint,
}


def lint(tree: Tree, names: Iterable[str] = RULES) -> list[Violation]:
    """Run the named rules over the tree and return their violations, rule by rule in `RULES` order and by path and line within a rule. The rules run on threads, so a rule that waits on a child process overlaps the rest."""
    tree.files()
    names = [name for name in RULES if name in set(names)]
    with ThreadPoolExecutor(max_workers=len(names) or 1) as pool:
        results = list(pool.map(lambda name: sorted(set(RULES[name](tree))), names))
    return [violation for result in results for violation in result]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the repository's text rules over every tracked or untracked-unignored file."
    )
    parser.add_argument(
        "--rule", action="append", choices=list(RULES), help="run only this rule; repeat for several"
    )
    args = parser.parse_args(argv)
    started = time.perf_counter()
    tree = Tree(ROOT)
    violations = lint(tree, args.rule or RULES)
    elapsed = time.perf_counter() - started
    for violation in violations:
        print(violation)
    if violations:
        print(f"make lint: {len(violations)} violation(s) in {elapsed:.1f}s", file=sys.stderr)
        return 1
    print(f"make lint: clean ({len(tree.files())} files in {elapsed:.1f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
