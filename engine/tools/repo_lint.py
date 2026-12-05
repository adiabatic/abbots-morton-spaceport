"""`make lint`: the repository's text rules, checked in a few seconds over every tracked or untracked-unignored file.

Each rule in `RULES` takes a `Tree` and yields `Violation`s, which print as `path:line: rule-id: message`, where the message says what to do instead. `make test` runs the lint before the suite, so its failures show even when the suite skips on its green record.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import re
import shutil
import subprocess
import sys
import time
import tokenize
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


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _grep(
    tree: Tree,
    files: Iterable[str],
    pattern: re.Pattern[str],
    rule: str,
    message: Callable[[re.Match[str]], str],
    *,
    needle: str | None = None,
) -> Iterator[Violation]:
    """Yield a violation for each match of `pattern` in each file, located by the line it starts on. `needle`, a lowercase substring every match contains, skips a file without it before the regex runs."""
    for rel in files:
        text = tree.text(rel)
        if text is None or (needle is not None and needle not in text.lower()):
            continue
        for match in pattern.finditer(text):
            yield Violation(rel, _line_of(text, match.start()), rule, message(match))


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


# --- md-hard-wrap ---------------------------------------------------------------------------------

_FENCE = re.compile(r"^ *(`{3,}|~{3,})")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])(?:\s|$)")
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
_RULE_LINE = re.compile(r"^ {0,3}(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,}|=+\s*)$")
_LINK_DEFINITION = re.compile(r"^ {0,3}\[[^\]]+\]:")


def hard_wrapped_lines(text: str) -> Iterator[int]:
    """Yield the 1-based number of each line that continues the paragraph or list item on the line before it. A line ending in a hard break (two spaces or a backslash) is a deliberate break, not a wrap. Fenced code, HTML blocks, tables, headings, link definitions and YAML front matter hold no paragraph text, and a blockquote keeps the lines of what it quotes."""
    lines = text.split("\n")
    start = 0
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() in ("---", "..."):
                start = index + 1
                break
    fence: str | None = None
    in_html = False
    open_paragraph = False
    for index in range(start, len(lines)):
        line = lines[index]
        stripped = line.strip()
        if fence is not None:
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = None
            continue
        if not stripped:
            open_paragraph = in_html = False
            continue
        if in_html:
            continue
        if (opened := _FENCE.match(line)) is not None:
            fence = opened.group(1)
            open_paragraph = False
        elif stripped.startswith("<"):
            in_html = True
            open_paragraph = False
        elif (
            stripped.startswith(("|", ">"))
            or _HEADING.match(line)
            or _RULE_LINE.match(line)
            or _LINK_DEFINITION.match(line)
        ):
            open_paragraph = False
        else:
            if open_paragraph and not _LIST_ITEM.match(line):
                yield index + 1
            open_paragraph = not line.endswith(("  ", "\\"))


def rule_md_hard_wrap(tree: Tree) -> Iterator[Violation]:
    for rel in tree.matching("*.md"):
        text = tree.text(rel)
        if text is None:
            continue
        for number in hard_wrapped_lines(text):
            yield Violation(
                rel,
                number,
                "md-hard-wrap",
                f"this line continues the paragraph or list item on line {number - 1}; join the two lines with a space, since every Markdown paragraph and list item here is one line",
            )


# --- black ----------------------------------------------------------------------------------------

_WOULD_REFORMAT = re.compile(r"^would reformat (?P<path>.+)$")
_CANNOT_FORMAT = re.compile(r"^error: cannot format (?P<path>[^:]+): (?P<reason>.*)$")


def rule_black(tree: Tree) -> Iterator[Violation]:
    """`black --check` passes on every Python file, with the settings in `[tool.black]`."""
    files = tree.matching("*.py", "*.pyi")
    if not files:
        return
    result = subprocess.run(
        [sys.executable, "-m", "black", "--check", *files], cwd=tree.root, capture_output=True, text=True
    )
    if result.returncode == 0:
        return
    found = False
    for line in result.stderr.splitlines():
        if (match := _WOULD_REFORMAT.match(line)) is not None:
            found = True
            yield Violation(match["path"], 1, "black", "black would reformat this file; run `make prettier`")
        elif (match := _CANNOT_FORMAT.match(line)) is not None:
            found = True
            yield Violation(
                match["path"], 1, "black", f"black cannot parse this file ({match['reason']}); fix the syntax"
            )
    if not found:
        yield Violation(
            "pyproject.toml",
            1,
            "black",
            f"`black --check` exited {result.returncode}: {result.stderr.strip()[:500]}",
        )


# --- pyright-ignore -------------------------------------------------------------------------------

_PYRIGHT_IGNORE = re.compile(r"#\s*pyright:\s*ignore(?P<bracket>\[(?P<rules>[^\]]*)\])?")
_PYRIGHT_RULES = re.compile(r"report[A-Z]\w*(?:\s*,\s*report[A-Z]\w*)*")
_TYPE_IGNORE = re.compile(r"#\s*type:\s*ignore\b")


def _comments(text: str) -> Iterator[tuple[int, str]]:
    """Yield each comment's line number and text. A file the tokenizer refuses yields every line instead, so a check still sees the comment it holds."""
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                yield token.start[0], token.string
    except tokenize.TokenError, SyntaxError:
        yield from enumerate(text.splitlines(), 1)


def rule_pyright_ignore(tree: Tree) -> Iterator[Violation]:
    """Every pyright suppression names the rules it suppresses, and no `# type: ignore` stands in for one. `enableTypeIgnoreComments = false` in `[tool.pyright]` makes pyright ignore a `# type: ignore`."""
    for rel in tree.matching("*.py", "*.pyi"):
        text = tree.text(rel)
        if text is None or ("pyright:" not in text and "type:" not in text):
            continue
        for number, comment in _comments(text):
            for match in _PYRIGHT_IGNORE.finditer(comment):
                if match["bracket"] is None:
                    yield Violation(
                        rel,
                        number,
                        "pyright-ignore",
                        "a bare `# pyright: ignore` suppresses every rule on the line; name the one pyright reports, as in `# pyright: ignore[reportAttributeAccessIssue]`",
                    )
                elif not _PYRIGHT_RULES.fullmatch(match["rules"].strip()):
                    yield Violation(
                        rel,
                        number,
                        "pyright-ignore",
                        f"`{match.group()}` names no pyright rule; write the rule pyright reports, as in `# pyright: ignore[reportAttributeAccessIssue]`",
                    )
            if _TYPE_IGNORE.search(comment):
                yield Violation(
                    rel,
                    number,
                    "pyright-ignore",
                    "pyright does not honor `# type: ignore` here (`enableTypeIgnoreComments = false`); suppress with `# pyright: ignore[<rule>]`, naming the rule pyright reports",
                )


# --- js-foreach and css-range-query ---------------------------------------------------------------

_FOREACH = re.compile(r"\.forEach\s*\(")
_QUERY_PRELUDE = re.compile(r"@(?:media|container)\b(?P<prelude>[^{;]*)")
_MATCH_MEDIA = re.compile(r"matchMedia\(\s*(?P<quote>['\"`])(?P<prelude>.*?)(?P=quote)")
_LEGACY_FEATURE = re.compile(
    r"\b(?P<bound>min|max)-(?P<feature>width|height|inline-size|block-size|aspect-ratio|resolution)\s*:\s*(?P<value>[^)]*)"
)


def rule_js_foreach(tree: Tree) -> Iterator[Violation]:
    yield from _grep(
        tree,
        tree.matching("*.js", "*.mjs", "*.html"),
        _FOREACH,
        "js-foreach",
        lambda match: "`.forEach()` call; use a for-of loop (`for (const item of items) { … }`)",
        needle="foreach",
    )


def rule_css_range_query(tree: Tree) -> Iterator[Violation]:
    """Media and container queries use range syntax. Only a query's condition is read: `@media`/`@container` preludes and `matchMedia` arguments, never a `max-width:` declaration."""
    for rel in tree.matching("*.css", "*.html", "*.js", "*.mjs"):
        text = tree.text(rel)
        if text is None or ("min-" not in text and "max-" not in text):
            continue
        for query in (*_QUERY_PRELUDE.finditer(text), *_MATCH_MEDIA.finditer(text)):
            for legacy in _LEGACY_FEATURE.finditer(query["prelude"]):
                operator = ">=" if legacy["bound"] == "min" else "<="
                yield Violation(
                    rel,
                    _line_of(text, query.start("prelude") + legacy.start()),
                    "css-range-query",
                    f"`{legacy['bound']}-{legacy['feature']}:` in a query condition; use range syntax: `({legacy['feature']} {operator} {legacy['value'].strip()})`",
                )


RULES: dict[str, Callable[[Tree], Iterable[Violation]]] = {
    "markdownlint": rule_markdownlint,
    "md-hard-wrap": rule_md_hard_wrap,
    "black": rule_black,
    "pyright-ignore": rule_pyright_ignore,
    "js-foreach": rule_js_foreach,
    "css-range-query": rule_css_range_query,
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
