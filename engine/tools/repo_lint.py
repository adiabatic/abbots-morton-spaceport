"""`make lint`: the repository's text rules, checked in a few seconds over every tracked or untracked-unignored file.

Each rule in `RULES` takes a `Tree` and yields `Violation`s, which print as `path:line: rule-id: message`, where the message says what to do instead. `make test` runs the lint before the suite, so its failures show even when the suite skips on its green record, and `.github/workflows/lint.yml` runs it on every push and pull request.

`--hook` is the Claude Code PostToolUse hook in `.claude/settings.json`, which runs it after every Edit or Write and leaves it to decide from the path which files it checks. It reads the hook's JSON on stdin, formats the edited file (black on Python, the reflow on a rune), runs every other rule on that file alone, and exits 2 with the violations on stderr, which the agent reads.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import posixpath
import re
import shutil
import subprocess
import sys
import time
import tokenize

# `lint` runs the rules on threads, and some import a module that declares a dataclass. `dataclass` looks `typing` up without waiting for it to load, so it fails while another thread is importing it; loaded here, it is whole before a thread starts.
import typing  # noqa: F401
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BLOOD_SKILL = ".claude/skills/blood/"
# The folders whose files are copied unmodified from another project, which no text rule reads.
VENDORED_PREFIXES = (BLOOD_SKILL,)


@dataclass(frozen=True, order=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


class Tree:
    """The files one run reads, repo-relative: the ones `files` names, or every file of the checkout at `root` (`checkout`), in which case `whole` is true, less those under `VENDORED_PREFIXES` either way. Texts are read once and cached; a file that is not UTF-8 has no text."""

    def __init__(self, root: Path, files: Iterable[str] | None = None) -> None:
        self.root = root
        self.whole = files is None
        self._files = (
            sorted(rel for rel in files if not rel.startswith(VENDORED_PREFIXES))
            if files is not None
            else None
        )
        self._checkout: list[str] | None = None
        self._texts: dict[str, str | None] = {}

    def checkout(self) -> list[str]:
        """Every tracked or untracked-unignored file that exists in the checkout, whichever files the run reads: what a reference in them may name."""
        if self._checkout is None:
            listed = subprocess.run(
                ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                cwd=self.root,
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self._checkout = sorted(
                {rel for rel in listed.split("\0") if rel and (self.root / rel).is_file()}
            )
        return self._checkout

    def files(self) -> list[str]:
        if self._files is None:
            self._files = [rel for rel in self.checkout() if not rel.startswith(VENDORED_PREFIXES)]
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


# --- prose: iso-abbrev, bare-tilde, dated-stamp, british-spelling ---------------------------------

# The lint's own source and tests spell out what the prose rules forbid, so those rules skip them.
SELF = frozenset(("engine/tools/repo_lint.py", "engine/test_repo_lint.py"))
# Text the prose rules read: code, comments, docs and data an agent writes. reference/ holds third-party material.
PROSE_SUFFIXES = (
    ".md",
    ".py",
    ".pyi",
    ".js",
    ".mjs",
    ".css",
    ".html",
    ".yaml",
    ".yml",
    ".toml",
    ".swift",
    ".ps1",
    ".sh",
    ".typ",
    ".txt",
)
PROSE_NAMES = ("Makefile",)
PROSE_EXEMPT_PREFIXES = ("reference/", "LICENSE")
# `iso` or `Iso` as a word or as one part of a snake_case or camelCase identifier, not followed by a number (ISO 8601). The pattern starts with a character class so the regex engine skips ahead quickly; `_iso_part` checks the character before. The uppercase `ISO` is the standard's name and is left alone.
_ISO = re.compile(r"[Ii]so(?![a-z])(?![-_ ]?\d)")
# A `~` after a letter name and before another that is not a data-expect height operator (`~b~`, `~x~`, `~t~`, `~6~`).
_BARE_TILDE = re.compile(r"·[^\s·~]+\s*~(?![xbt6]~)\s*·")
_UPDATE_STAMP = re.compile(r"\bUpdated?\s*\([^)\n]*\d{4}")
_DATE_STAMP = re.compile(r"\(20\d\d-\d\d")
# British spellings as whole words, matched case-insensitively against each word or camelCase part, and the substitutions that give the American spelling, tried in order.
_BRITISH = re.compile(
    r"(?:col|behavi|fav|hon|neighb|lab|flav|hum|harb|rum|arm|sav|endeav|vap)our(?:s|ed|ing|ite|ites|able|ful|hood|less|ly|er|ers)?"
    r"|(?:cent|met|lit|fib|theat|calib|lust|spect)re[sd]?"
    r"|(?:organi|recogni|normali|initiali|seriali|deseriali|optimi|minimi|maximi|prioriti|summari|reali|utili|emphasi|categori|customi|visuali|tokeni|standardi|speciali|synchroni|parametri|parameteri|authori|finali|generali|memori|stabili|centrali|canonicali|penali|saniti|randomi|materiali|characteri|capitali|apologi|critici|legitimi|modulari|vectori|locali)s(?:e|es|ed|ing|ation|ations|er|ers)"
    r"|analys(?:e|ed|ing|er|ers)|catalogues?|artefacts?|whilst|amongst|licence[sd]?|defence|offence|pretence|programmes?|grey(?:s|ed|ish)?"
    r"|(?:travel|label|model|signal|level|fuel|total|counsel|channel|tunnel|marshal|funnel|dial)l(?:ed|ing|er|ers)",
    re.IGNORECASE,
)
_AMERICANIZE = (
    (re.compile(r"our"), "or"),
    (re.compile(r"tred$"), "tered"),
    (re.compile(r"tre(s?)$"), r"ter\1"),
    (re.compile(r"ys(e|ed|ing|er|ers)$"), r"yz\1"),
    (re.compile(r"is(e|es|ed|ing|ation|ations|er|ers)$"), r"iz\1"),
    (re.compile(r"ll(ed|ing|er|ers)$"), r"l\1"),
    (re.compile(r"^grey"), "gray"),
    (re.compile(r"^whilst$"), "while"),
    (re.compile(r"^amongst$"), "among"),
    (re.compile(r"^artefact"), "artifact"),
    (re.compile(r"^catalogue"), "catalog"),
    (re.compile(r"ence"), "ense"),
    (re.compile(r"^programme"), "program"),
)
_WORD = re.compile(r"[A-Za-z]+")
_WORD_PART = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")
# The pages under site/ are written for readers, The Manual's British among them, FONTLOG.md is the users' changelog, and a rune's `why:` is the user's own voice.
BRITISH_EXEMPT = ("site/*.html", "FONTLOG.md", "glyph_data/runes/*")


def prose_files(tree: Tree, *, exempt: tuple[str, ...] = ()) -> list[str]:
    """The files the prose rules read, less the lint's own and those matching an `exempt` pattern."""
    return [
        rel
        for rel in tree.files()
        if (rel.endswith(PROSE_SUFFIXES) or posixpath.basename(rel) in PROSE_NAMES)
        and rel not in SELF
        and not rel.startswith(PROSE_EXEMPT_PREFIXES)
        and not any(fnmatch.fnmatchcase(rel, pattern) for pattern in exempt)
    ]


def american(word: str) -> str:
    """The American spelling of a word `_BRITISH` matches, in lowercase."""
    lower = word.lower()
    for pattern, replacement in _AMERICANIZE:
        changed = pattern.sub(replacement, lower, count=1)
        if changed != lower:
            return changed
    return lower


def _iso_part(text: str, match: re.Match[str]) -> bool:
    """Whether a `_ISO` match starts a word or a part of one: `iso` after anything but a letter, `Iso` after anything but an uppercase letter (`leftIso`)."""
    before = text[match.start() - 1] if match.start() else " "
    return not before.isalpha() if match.group()[0] == "i" else not before.isupper()


def rule_iso_abbrev(tree: Tree) -> Iterator[Violation]:
    for rel in prose_files(tree):
        text = tree.text(rel)
        if text is None:
            continue
        for match in _ISO.finditer(text):
            if _iso_part(text, match):
                yield Violation(
                    rel,
                    _line_of(text, match.start()),
                    "iso-abbrev",
                    "`iso` abbreviates “isolated” or “isolation”; spell the word out, in identifiers and keys too (`isolated_form`, `isolated_left`, “in isolation”)",
                )


def rule_bare_tilde(tree: Tree) -> Iterator[Violation]:
    yield from _grep(
        tree,
        prose_files(tree),
        _BARE_TILDE,
        "bare-tilde",
        lambda match: f"`{match.group()}`: a bare `~` is not a data-expect operator; spell the height (`·Tea ~b~ ·Utter`, `~x~`), or when the sentence means only the pair, say so in prose (“the ·Tea·Utter junction”)",
        needle="~",
    )


def rule_dated_stamp(tree: Tree) -> Iterator[Violation]:
    """No note carries a dated `Update (…)` stamp, and no Markdown note a `(2026-…)` one: a note states what exists, and the before-and-after goes in the commit message. FONTLOG.md, a changelog by design, is exempt."""
    message = "a dated stamp narrates history; rewrite the note in place to state what exists now, and put the before-and-after in the commit message"
    yield from _grep(
        tree,
        prose_files(tree, exempt=("FONTLOG.md",)),
        _UPDATE_STAMP,
        "dated-stamp",
        lambda match: message,
        needle="update",
    )
    yield from _grep(
        tree,
        [rel for rel in prose_files(tree, exempt=("FONTLOG.md",)) if rel.endswith(".md")],
        _DATE_STAMP,
        "dated-stamp",
        lambda match: message,
        needle="(20",
    )


def rule_british_spelling(tree: Tree) -> Iterator[Violation]:
    """Code, comments and agent-written docs use American spelling, checked against `_BRITISH`'s word list. Each file's distinct words are matched first, since a regex over every position of the tree's text would take seconds."""
    for rel in prose_files(tree, exempt=BRITISH_EXEMPT):
        text = tree.text(rel)
        if text is None:
            continue
        words = set(_WORD.findall(text))
        found = {
            part.lower() for word in words for part in _WORD_PART.findall(word) if _BRITISH.fullmatch(part)
        }
        if not found:
            continue
        for match in _WORD_PART.finditer(text):
            if match.group().lower() in found:
                yield Violation(
                    rel,
                    _line_of(text, match.start()),
                    "british-spelling",
                    f"`{match.group()}` is British; write American English in code, comments and docs (`{american(match.group())}`)",
                )


# --- note-files -----------------------------------------------------------------------------------


def rule_note_files(tree: Tree) -> Iterator[Violation]:
    """A milestone's forward plan is a `*-PLAN.md` under engine/, and nothing is a `*-REPORT.md`."""
    for rel in tree.files():
        name = posixpath.basename(rel)
        if name.upper().endswith("-REPORT.MD"):
            yield Violation(
                rel,
                1,
                "note-files",
                "a milestone's record on landing is the commit history and the runes' `why:` fields, never a report; delete this file and put what it says that git lacks in the commit message",
            )
        elif name.upper().endswith("-PLAN.MD") and not rel.startswith("engine/"):
            yield Violation(
                rel,
                1,
                "note-files",
                "a milestone's forward plan lives under engine/; `git mv` this file there",
            )


# --- doc-refs -------------------------------------------------------------------------------------


def rule_doc_refs(tree: Tree) -> Iterator[Violation]:
    """Every path, section citation, code symbol, name and make target that prose names resolves, as engine/tools/doc_refs.py (`make doc-refs`) checks it: the references written in the files the run reads, against every file of the checkout. A run over every file (`Tree.whole`) also reports each `UNTRACKED_PATHS` or `EXTERNAL_NAMES` entry of that module that no reference uses; a run over some files (the hook's) cannot tell, and does not. The check is CPU-bound Python, so it runs in a process of its own; on a thread it would hold the interpreter lock against the other rules."""
    from engine.tools import doc_refs

    with ProcessPoolExecutor(max_workers=1) as pool:
        report = pool.submit(
            doc_refs.check, tree.root, tree.checkout(), None if tree.whole else tree.files()
        ).result()
    for problem in (*report.problems, *report.unused):
        yield Violation(problem.path, problem.line, "doc-refs", problem.message)


# --- versions -------------------------------------------------------------------------------------

_VERSION_PROBLEM = re.compile(r"(?P<path>[^\s:]+)(?::(?P<line>\d+))?: (?P<message>.*)", re.DOTALL)


def version_violation(problem: str, files: Iterable[str]) -> Violation:
    """A problem `bump_version`'s check prints, `path:line: message` or `path: message` with the path one of the `files` it reads, as a violation at that line, or at the file's first. A problem that names none of them (the release tags could not be listed or read) is FONTLOG.md's, whose released entries it leaves unchecked."""
    match = _VERSION_PROBLEM.fullmatch(problem)
    if match is None or match["path"] not in set(files):
        return Violation("FONTLOG.md", 1, "versions", problem)
    return Violation(match["path"], int(match["line"] or 1), "versions", match["message"])


def rule_versions(tree: Tree) -> Iterator[Violation]:
    """The version files name one version, FONTLOG.md's newest entry is headed with it (an `### Unreleased` one may stand above), and every released entry is its text at its `release/X.YYY` tag, as `uv run python -m engine.tools.bump_version --check` checks them (engine/tools/bump_version.py, whose module docstring gives the rules). A checkout with no release tags has no released entry to compare. A run over some files (the hook's) runs the check only when one of them is a file it reads, and reports its problems in all of them, since an edit to one version file can leave another disagreeing."""
    from engine.tools import bump_version

    files = (bump_version.METADATA, bump_version.PYPROJECT, bump_version.LOCK, bump_version.FONTLOG)
    if not set(files) & set(tree.files()):
        return
    for problem in bump_version.check(bump_version.load(tree.root)):
        yield version_violation(problem, files)


# --- blood-skill ----------------------------------------------------------------------------------


def rule_blood_skill(tree: Tree) -> Iterator[Violation]:
    """The Blood skill is the copy that ships with the Blood version `engine/package.lock` pins, by the `.version` file the toolchain keeps beside it. A run over some files checks it only when it includes the lock."""
    from engine.tools import blood_build

    lock = blood_build.LOCK_FILE.as_posix()
    if lock not in tree.files():
        return
    try:
        pinned = blood_build.locked_version(tree.text(lock) or "", lock)
    except blood_build.BloodError as error:
        yield Violation(lock, 1, "blood-skill", str(error))
        return
    stamp = f"{BLOOD_SKILL}.version"
    copied = (tree.text(stamp) or "").strip()
    if copied != pinned:
        yield Violation(
            stamp,
            1,
            "blood-skill",
            f"the Blood skill here is {f'of Blood {copied}' if copied else 'of no stated version'}, and {lock} pins {pinned}; replace `{BLOOD_SKILL}` with the skill in that version's toolchain, as HACKING.md says",
        )


# --- rune-reflow ----------------------------------------------------------------------------------


def rule_rune_reflow(tree: Tree) -> Iterator[Violation]:
    """Every rune file is a fixed point of `tools/reflow_yaml.py`, the authority on the runes' flow-vs-block style."""
    runes = [
        rel
        for rel in tree.matching("glyph_data/runes/*.yaml")
        if "/" not in rel.removeprefix("glyph_data/runes/")
    ]
    if not runes:
        return
    from tools import reflow_yaml

    for rel in runes:
        text = tree.text(rel)
        if text is not None and reflow_yaml.reflowed(text) != text:
            yield Violation(
                rel,
                1,
                "rune-reflow",
                f"this rune is not in the reflowed layout; run `uv run python tools/reflow_yaml.py {rel}`",
            )


RULES: dict[str, Callable[[Tree], Iterable[Violation]]] = {
    "markdownlint": rule_markdownlint,
    "md-hard-wrap": rule_md_hard_wrap,
    "black": rule_black,
    "pyright-ignore": rule_pyright_ignore,
    "js-foreach": rule_js_foreach,
    "css-range-query": rule_css_range_query,
    "iso-abbrev": rule_iso_abbrev,
    "bare-tilde": rule_bare_tilde,
    "dated-stamp": rule_dated_stamp,
    "british-spelling": rule_british_spelling,
    "note-files": rule_note_files,
    "doc-refs": rule_doc_refs,
    "versions": rule_versions,
    "blood-skill": rule_blood_skill,
    "rune-reflow": rule_rune_reflow,
}


def lint(tree: Tree, names: Iterable[str] = RULES) -> list[Violation]:
    """Run the named rules over the tree and return their violations, rule by rule in `RULES` order and by path and line within a rule. The rules run on threads, so a rule that waits on a child process overlaps the rest."""
    tree.files()
    names = [name for name in RULES if name in set(names)]
    with ThreadPoolExecutor(max_workers=len(names) or 1) as pool:
        results = list(pool.map(lambda name: sorted(set(RULES[name](tree))), names))
    return [violation for result in results for violation in result]


# --- the PostToolUse hook -------------------------------------------------------------------------


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], cwd=root, capture_output=True)


def _worktree_of(path: Path, root: Path) -> Path | None:
    """The top of the git worktree that holds `path` when that worktree is `root` or another worktree of `root`'s repository, such as one an agent session has entered; None for a file in no repository or in another one."""

    def located(directory: Path, *flags: str) -> list[Path] | None:
        found = _git(directory, "rev-parse", "--path-format=absolute", *flags)
        if found.returncode != 0:
            return None
        return [Path(line).resolve() for line in found.stdout.decode().splitlines()]

    own = located(path.parent, "--show-toplevel", "--git-common-dir")
    checkout = located(root, "--git-common-dir")
    if own is None or checkout is None or len(own) != 2 or own[1:] != checkout:
        return None
    return own[0]


def run_hook(payload: str, root: Path = ROOT) -> int:
    """Format the file an Edit or Write named and lint it alone: black on a Python file, the reflow on a rune, then every rule but `black`. Returns 2 with the violations on stderr, which Claude Code shows the agent, and 0, silently, otherwise. The file is linted in the worktree that holds it, so an edit in another worktree of this repository is checked against that worktree's files, by this checkout's rules. A file in no worktree of this repository, or ignored by git, is left alone."""
    try:
        file_path = json.loads(payload).get("tool_input", {}).get("file_path")
    except ValueError, AttributeError:
        return 0
    if not isinstance(file_path, str) or not file_path:
        return 0
    path = Path(file_path)
    path = (path if path.is_absolute() else root / path).resolve()
    if not path.is_file():
        return 0
    worktree = _worktree_of(path, root)
    if worktree is None:
        return 0
    try:
        rel = path.relative_to(worktree).as_posix()
    except ValueError:
        return 0
    root = worktree
    if _git(root, "check-ignore", "--quiet", rel).returncode == 0:
        return 0
    problems: list[str] = []
    if rel.endswith((".py", ".pyi")):
        formatted = subprocess.run(
            [sys.executable, "-m", "black", "--quiet", rel], cwd=root, capture_output=True, text=True
        )
        if formatted.returncode != 0:
            problems.append(f"{rel}:1: black: {formatted.stderr.strip() or 'black failed'}")
    if fnmatch.fnmatchcase(rel, "glyph_data/runes/*.yaml"):
        from tools import reflow_yaml

        try:
            reflow_yaml.reflow(path)
        except Exception as error:  # a rune mid-edit may not parse; the agent sees why
            problems.append(f"{rel}:1: rune-reflow: the reflow failed: {error}")
    problems += [
        str(violation) for violation in lint(Tree(root, [rel]), [name for name in RULES if name != "black"])
    ]
    if not problems:
        return 0
    print("\n".join(problems), file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the repository's text rules over every tracked or untracked-unignored file."
    )
    parser.add_argument(
        "--rule", action="append", choices=list(RULES), help="run only this rule; repeat for several"
    )
    parser.add_argument(
        "--hook",
        action="store_true",
        help="act as the Claude Code PostToolUse hook: read the hook's JSON on stdin, format the edited file and lint it alone",
    )
    args = parser.parse_args(argv)
    if args.hook:
        return run_hook(sys.stdin.read())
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
