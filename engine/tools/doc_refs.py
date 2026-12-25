"""Checks that every reference between prose and code resolves: a path names a tracked file, a section citation names a section of the doc it cites, a code symbol prose names is defined, and a `make` target exists. A doc can then be cut down, or code renamed, without leaving a dangling pointer behind.

Run it from the repository root as `uv run python -m engine.tools.doc_refs` (`make doc-refs`). It reads the files `git ls-files` lists, prints `path:line: message` for each reference that names nothing, then a line counting the references it checked by kind, and exits 1 when it printed a problem. `--unchecked` also lists the section citations that name no doc. It reads no build output. `make lint` runs the same check as its `doc-refs` rule (`engine/tools/repo_lint.py`), over the files the lint reads, and prints no counts.

What it reads as prose: Markdown outside fenced code blocks, and the whole of every Python, Rust, JavaScript, YAML and TOML file, every JSON schema, the Makefile and the workflows, with two exceptions. In a Python test module (`test_*.py`, `conftest.py`, and the fixture trees) only docstrings and comments count, since its other strings are fixtures, and a path its own code also names is a fixture it makes. In JavaScript a backtick opens a template literal, so backticked references count only in comments. A Blood file (`.blood`) is read for its comments alone, `//` and `///`, and what stands inside a string is no comment. `FONTLOG.md` is not read: its released entries are never edited. A line is the unit of context, since no prose here is hard-wrapped.

The kinds of reference, and what each accepts:

- **path**: a mention of a path under a tracked top-level directory (`doc/glyph-names.md`, `engine/pipeline/kern.py`) names a tracked file or directory, and a relative Markdown link target names one relative to the linking file. An unquoted mention with no extension and no trailing slash counts only when it exists, since it may be a pair of words. In Markdown, a bare file name with a source extension (`check.html`, `kern.py`) is the name of some tracked file, and so is a backticked bare name of a Blood file anywhere. A glob, a `<placeholder>`, a `{a,b}` alternation, a `{name}` format field or a letter variable (`qsX`, `pNN`) must match a tracked path. `GENERATED` lists the gitignored paths a mention may name, and `UNTRACKED_PATHS` the paths prose names as history or as a rejected alternative.
- **section**: a citation of a numbered section (`doc/<name>.md` §N.M, `doc/<name>.md section N`, `sections N to M`, `section N of doc/<name>.md`) names a numbered heading of that doc, and an `item N` or `item (a)` after it names an item of that section's lists. A heading citation (`HACKING.md § Cutting a release`) starts with the text of one of the doc's headings. A citation that names no doc continues the citation just before it (in `doc/<name>.md` §N.1, §N.2, both cite that doc); otherwise a bare `§N` in a doc with numbered headings cites that doc, a bare `§ Heading` in Markdown cites its own file, and a bare `§N` anywhere else cites the doc with numbered headings named most recently before it, on its line first and then earlier in its file. A bare `§N` with no doc before it is only checked to be a section some numbered doc has.
- **symbol**: a backticked `module.symbol`, `Class.attribute`, `crate::module::item`, `path.py::name`, `path.blood::name` or `engine.tools.doc_refs` names a definition, and backticked names followed by `in` and a backticked file (`` `KEY_MAP` in `static/keyboard.js` ``) are defined in that file, or for a file that is not Python occur in it. A dotted name whose head is no module, Python class or crate module of the tree (a YAML key path, a glyph name, a file name) is not a code reference, nor is a `Class.attribute` whose class Rust or Lean also declares.
  - Blood spells a definition of a package by the package's namespace, never by its file (`ams_kernel.EVERY_SET`), and a method, a field, a variant or a layer by its type (`CheckFont.outline`). In a Blood comment, a `Type.name` whose type the comment's own package declares names what that package has, whatever another language's type of that name or another package's has. Anywhere else, a `Type.name` whose type Blood declares is checked even where Python or Rust declares the type too, and is reported only when none of them has it. In a Rust file, a type that Rust declares is left alone as above, since a dot there is never Rust's own spelling.
  - In a Blood comment, a name in backticks and square brackets is a link, which names a definition of the comment's own package, or of the one whose namespace it starts with. A crate's item or another language's stands in backticks alone, where a bare word is not checked.
  - A Blood test is named as its code opens: `test` and the name in quotes, all in backticks.
- **name**: a backticked `SCREAMING_CASE` or `_private` name occurs outside backticks in some file other than Markdown, unless `EXTERNAL_NAMES` lists it.
- **make**: a backticked `make <target>` names a Makefile target.

`HELD_REFERENCES` lists the few backticked references and paths a file keeps although they name nothing, by file and reference, each with the reason the file is not edited to drop it; this module's own entries, which spell them, are left alone too.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import posixpath
import re
import subprocess
import sys
import time
import urllib.parse
from collections import Counter
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The gitignored paths prose may name, as .gitignore states them: a prefix ending in `/` or an fnmatch pattern.
GENERATED: tuple[str, ...] = (
    "tmp/",
    "var/",
    "engine/out/",
    "engine/kernel-rs/target/",
    "engine/sweep-rs/target/",
    "engine/build-rs/target/",
    "engine/spec-rs/target/",
    "engine/blood-target/",
    "engine/harfbuzz/",
    "engine/sweep-blood/harfbuzz/",
    "engine/kernel-rs/proofs/.lake/",
    ".venv/",
    ".uv-cache/",
    "__pycache__/",
    "site/AbbotsMortonSpaceport*.otf",
    "site/AbbotsMortonSpaceport*.fea",
    "site/DepartureMono-Regular.otf",
    "site/*.woff2",
    "site/print.pdf",
    "verdicts*.json",
)

# One path each `GENERATED` entry matches, so a glob that matches only generated paths (`site/**/*.otf`) resolves.
_GENERATED_SAMPLES = tuple(
    entry.replace("*", "x") + ("x" if entry.endswith("/") else "") for entry in GENERATED
)

# Paths prose names that are not in the tree, each with the reason the mention stays.
UNTRACKED_PATHS: dict[str, str] = {
    "glyph_data/quikscript.yaml": "the old font's source, which the prose cites as history",
    "glyph_data/senior_quikscript_kerning.yaml": "the old font's kerning file, which the prose cites as history",
    "site/calt-namer-test.html": "the throwaway page the namer-dot investigation used, never checked in",
    "doc/rune-schema-guide.md": "the separate guide the schema-documentation plan rejected",
}

# Backticked SCREAMING_CASE and _private names that are defined outside this tree, or that prose names on purpose although no code has them.
EXTERNAL_NAMES: dict[str, str] = {
    "EVFILT_PROC": "a constant of macOS's C library",
    "F_DUPFD": "a constant of the C library",
    "GIT_DIR": "git's environment variable",
    "HAVE_CORETEXT": "HarfBuzz's build macro",
    "HB_BUFFER_CLUSTER_LEVEL_MONOTONE_CHARACTERS": "HarfBuzz's C API",
    "HB_BUFFER_CLUSTER_LEVEL_MONOTONE_GRAPHEMES": "HarfBuzz's C API",
    "HB_NO_MT": "HarfBuzz's build macro, which uharfbuzz passes and the sweep binary's build leaves out",
    "M_ARENA_MAX": "a constant of glibc",
    "NOTE_CRITICAL": "kqueue's timer flag, which fault_kit.py binds as _NOTE_CRITICAL",
    "NOTE_EXIT": "a constant of macOS's C library",
    "PATH_MAX": "a constant of the C library",
    "POSIX_SPAWN_CLOEXEC_DEFAULT": "a constant of macOS's C library",
    "SC_AVPHYS_PAGES": "a sysconf name",
    "USE_HARFBUZZ_REPACKER": "fontTools' option",
    "XPC_SERVICE_NAME": "launchd's environment variable",
    "UNIT_COSTS": "the central mapping memory_budget.py argues against having",
    "_exit_noentry_fallback": "the old font's scorer, which the prose cites as history",
}

# Backticked references that stay in a file although they name nothing, by the file and the reference as written, each with the reason the file is not edited to drop it.
HELD_REFERENCES: dict[tuple[str, str], str] = {}

KINDS = ("path", "section", "symbol", "name", "make")
# This module's own path, whose `HELD_REFERENCES` entries spell the paths they hold.
_SELF = "engine/tools/doc_refs.py"


def _held(path: str, mention: str) -> bool:
    """Whether `HELD_REFERENCES` holds the path `mention` in the file at `path`, or `path` is this module, which spells every held path in its entries."""
    return (path, mention) in HELD_REFERENCES or (
        path == _SELF and any(reference == mention for _file, reference in HELD_REFERENCES)
    )


_SCANNED_SUFFIXES = (".md", ".py", ".rs", ".blood", ".js", ".yaml", ".yml", ".toml", ".schema.json")
_SKIPPED = ("FONTLOG.md",)
_SKIPPED_PREFIXES = ("reference/", "typings/")
# The extensions that mark a dotted name as a file name rather than a code symbol.
_FILE_EXTENSIONS = frozenset(
    "py pyi js rs blood swift md json yaml yml tsv txt toml otf ttf css html gz lock log ndjson pdf png fea bin woff woff2 ps1 lean typ svg jsonl sh csv zip patch head".split()
)
# In Markdown, a bare file name with one of these extensions names a tracked file.
_BARE_FILE_EXTENSIONS = ("py", "rs", "blood", "js", "html", "css", "ps1", "lean", "swift", "typ")
# Extensions a backticked `name in file` form can name.
_IN_FILE_EXTENSIONS = ("py", "rs", "blood", "js", "yaml", "yml", "toml", "json", "ps1", "html", "css")

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
_SECTION_NUMBER = r"\d+(?:\.\d+)*"
_DOC_RE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.md)(?![\w-])")
_CITE_RE = re.compile(
    r"(?:§\s?(?P<num>" + _SECTION_NUMBER + r")(?![\d])"
    r"|§ (?P<head>[^\s\d§][^§]*)"
    r"|(?<![\w-])[Ss]ections?\s(?P<snum>" + _SECTION_NUMBER + r")(?![\d])"
    r"(?P<srange>(?:(?:,\s|,?\sand\s|\sto\s)" + _SECTION_NUMBER + r"(?![\d]))*))"
)
_RANGE_PART_RE = re.compile(r"(,\s|,?\sand\s|\sto\s)(" + _SECTION_NUMBER + r")")
_EXPLICIT_GAP_RE = re.compile(r"[`*]*(?:'s)?\s*")
_CHAIN_GAP_RE = re.compile(r",\s*|,?\s+and\s+|\s+or\s+")
_OF_DOC_RE = re.compile(r"(?:'s table)?\s+of\s+`?((?:[\w.-]+/)*[\w.-]+\.md)`?")
_ITEM_RE = re.compile(r",?\s+item\s+(\d+|\([a-z]\))")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_NUMBERED_HEADING_RE = re.compile(r"^(" + _SECTION_NUMBER + r")\.?\s+(.*)$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_BACKTICK_RE = re.compile(r"`([^`\n]+)`")
_LINK_RE = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_REF_LINK_RE = re.compile(r"^\s*\[[^\]^][^\]]*\]:\s+(\S+)")
_BARE_FILE_RE = re.compile(
    r"(?<![\w./@<>*{}$-])([A-Za-z_][\w-]*\.(?:" + "|".join(_BARE_FILE_EXTENSIONS) + r"))(?![\w/-])"
)
_MAKE_RE = re.compile(r"^make(?:\s+-\S+)*\s+([A-Za-z0-9][\w.-]*)(?:\s|$)")
_SCREAMING_RE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_PRIVATE_RE = re.compile(r"_[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_DOTTED_RE = re.compile(_IDENT + r"(?:\." + _IDENT + r")+")
_RUST_PATH_RE = re.compile(_IDENT + r"(?:::" + _IDENT + r")+")
_FILE_SYMBOL_RE = re.compile(
    r"([\w./-]+\.(?:py|blood))::?(" + _IDENT + r"(?:(?:\.|::)" + _IDENT + r")*)(?:\[.*\])?"
)
_IN_FILE_RE = re.compile(
    r"((?:`[^`\s]+`(?:,\s+|,?\s+(?:and|or)\s+))*`[^`\s]+`)\s+in\s+`([^`\s]+\.(?:"
    + "|".join(_IN_FILE_EXTENSIONS)
    + r"))`"
)
_IN_FILE_NAME_RE = re.compile(_IDENT + r"(?:\." + _IDENT + r")*")
# A word that `_SCREAMING_RE` or `_PRIVATE_RE` can match, which is all that is asked of `Tree.code_words`.
_CODE_WORD_RE = re.compile(r"(?<![A-Za-z0-9_])(?:_[a-z]|[A-Z][A-Z0-9]*_)[A-Za-z0-9_]*")
_PLACEHOLDER_RE = re.compile(r"<[^<>]*>|(?<![A-Za-z])qs[A-Z](?![a-z])|N{2,}")
# The item keywords besides `fn`, which is matched on its own because `const fn` names a function.
_RUST_ITEM_KINDS = r"(?:struct|enum|trait|type|const|static|mod|union|macro_rules!)"
# What opens or closes something in Blood code: a comment, a string of any form, a character, and the braces an interpolation nests in.
_BLOOD_TOKEN_RE = re.compile(r"""//[^\n]*|\"{3}|(?<![A-Za-z0-9_])r#*"|"|'(?:\\[^\n]|[^'\\\n])[^'\n]*'|[{}]""")
# A string that holds no interpolation in braces, which is most of them. `$$` is a dollar sign.
_BLOOD_PLAIN_STRING_RE = re.compile(r'"(?:[^"\\$]|\\.|\$\$|\$(?![{$]))*"', re.DOTALL)
_BLOOD_STRING_STOPS = {quote: re.compile(r"\\.|\$\$|\$\{|" + quote, re.DOTALL) for quote in ('"', '"""')}
_BLOOD_NAMESPACE_RE = re.compile(r"^namespace\s+(" + _IDENT + r")", re.MULTILINE)
_BLOOD_DEFINITION_RE = re.compile(
    r"^(?:@\w+(?:\([^)\n]*\))?\s+)*(?:pub |priv )?(?:shareable |linear |extern )*(fn|struct|enum|trait|service|layer|const|type)\s+("
    + _IN_FILE_NAME_RE.pattern
    + r")",
    re.MULTILINE,
)
_BLOOD_IMPL_RE = re.compile(r"^impl\b[^{\n]*?\bfor\s+(" + _IDENT + r")", re.MULTILINE)
# What nests in a definition's body, the brackets first: a `<` or `>` in them may be a comparison or a shift, and only what is left once they are gone has type arguments alone.
_BLOOD_NESTED_RES = (re.compile(r"[(\[{][^()\[\]{}]*[)\]}]"), re.compile(r"<[^<>]*>"))
_BLOOD_MEMBER_RE = re.compile(r"(?:^|[,{\n])\s*(?:@\w+\s+)*(?:pub |priv )?(?:fn |const )?(" + _IDENT + r")")
_BLOOD_TEST_RE = re.compile(r'^test ("(?:[^"\\\n]|\\.)*")', re.MULTILINE)
_BLOOD_TEST_NAME_RE = re.compile(r'test (".+")')
_PYTHON_PACKAGES = ("engine", "tools", "test")
# Base classes whose attributes the tree does not define but that add none a doc would name; any other unknown base makes an attribute unresolvable, so it is accepted.
_PLAIN_BASES = frozenset({"object", "Protocol", "NamedTuple", "TypedDict", "Generic"})


@dataclass(frozen=True)
class Problem:
    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


@dataclass
class Report:
    problems: list[Problem] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)
    unchecked: list[Problem] = field(default_factory=list)

    def summary(self, seconds: float) -> str:
        kinds = ", ".join(f"{kind} {self.counts[kind]}" for kind in KINDS)
        return f"doc_refs: {self.counts.total()} references checked ({kinds}); {len(self.unchecked)} bare section citations name no doc and were checked only against every numbered doc; {len(self.problems)} broken; {seconds:.2f}s"


@dataclass(frozen=True)
class Heading:
    level: int
    number: str | None
    text: str
    line: int


@dataclass
class _PyClass:
    members: set[str]
    bases: list[str]


@dataclass
class _PyModule:
    names: set[str]
    classes: dict[str, list[_PyClass]]


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return [name for name in out.decode().split("\0") if name]


def _is_test_module(path: str) -> bool:
    name = posixpath.basename(path)
    return name.startswith("test_") or name == "conftest.py" or "/fixtures/" in f"/{path}"


def _scanned(path: str) -> bool:
    if path in _SKIPPED or path.startswith(_SKIPPED_PREFIXES):
        return False
    return path == "Makefile" or path.endswith(_SCANNED_SUFFIXES)


def _generated(path: str) -> bool:
    for entry in GENERATED:
        if entry.endswith("/"):
            if path.startswith(entry) or path == entry[:-1] or f"/{entry}" in f"/{path}/":
                return True
        elif fnmatch.fnmatchcase(path, entry):
            return True
    return False


class Tree:
    """The tracked files of one checkout, with the indexes the checks read, each built on first use."""

    def __init__(self, root: Path, files: Sequence[str]):
        self.root = root
        self.files = sorted(files)
        self.file_set = frozenset(self.files)
        dirs: set[str] = set()
        for name in self.files:
            parent = posixpath.dirname(name)
            while parent and parent not in dirs:
                dirs.add(parent)
                parent = posixpath.dirname(parent)
        self.dirs = frozenset(dirs)
        self.tops = sorted({name.split("/", 1)[0] for name in self.files if "/" in name} | {"tmp", "var"})
        self.basenames: dict[str, list[str]] = {}
        for name in self.files:
            self.basenames.setdefault(posixpath.basename(name), []).append(name)
        self.spaced = [name for name in self.files if " " in name]
        self._text: dict[str, str] = {}
        self._headings: dict[str, list[Heading]] = {}
        self._py: dict[str, _PyModule | None] = {}
        self._code_words: frozenset[str] | None = None
        self._make_targets: frozenset[str] | None = None
        self._rust_types: dict[str, list[str]] | None = None
        self._class_index: dict[str, list[str]] | None = None
        self._lean_names: frozenset[str] | None = None
        self._all_numbers: frozenset[str] | None = None
        self._words: dict[str, frozenset[str]] = {}
        self._rust: dict[str, _RustFile] = {}
        self._blood_sources: dict[str, _BloodSource] = {}
        self._blood: dict[str, _BloodPackage] | None = None
        alternation = "|".join(re.escape(top) for top in self.tops)
        self.path_re = re.compile(
            r"(?<![\w./~@$%-])(?:\./)?((?:" + alternation + r")/(?:[\w./*?<>+@%-]|\{[^}\s]*\})*)"
        )
        self.stems: dict[str, list[str]] = {}
        for name in self.files:
            if name.endswith((".py", ".js")) and not name.startswith(_SKIPPED_PREFIXES):
                self.stems.setdefault(posixpath.splitext(posixpath.basename(name))[0], []).append(name)
        self.rust_modules: dict[str, list[str]] = {}
        for name in self.files:
            if name.endswith(".rs") and "/src/" in name:
                self.rust_modules.setdefault(posixpath.splitext(posixpath.basename(name))[0], []).append(name)
        self.rust_crates = {"crate", "self", "super", "ams_kernel", "ams_sweep"}

    def text(self, path: str) -> str:
        if path not in self._text:
            try:
                self._text[path] = (self.root / path).read_text(encoding="utf-8")
            except UnicodeDecodeError, FileNotFoundError, IsADirectoryError:
                self._text[path] = ""
        return self._text[path]

    def exists(self, path: str) -> bool:
        path = path.rstrip("/")
        return path in self.file_set or path in self.dirs

    def headings(self, doc: str) -> list[Heading]:
        if doc not in self._headings:
            found: list[Heading] = []
            for lineno, line in enumerate(_markdown_prose(self.text(doc)), 1):
                match = _HEADING_RE.match(line)
                if not match:
                    continue
                text = match.group(2)
                numbered = _NUMBERED_HEADING_RE.match(text)
                if numbered:
                    found.append(Heading(len(match.group(1)), numbered.group(1), numbered.group(2), lineno))
                else:
                    found.append(Heading(len(match.group(1)), None, text, lineno))
            self._headings[doc] = found
        return self._headings[doc]

    def all_section_numbers(self) -> frozenset[str]:
        """Every section number some tracked Markdown file's headings give."""
        if self._all_numbers is None:
            self._all_numbers = frozenset(
                heading.number
                for path in self.files
                if path.endswith(".md") and _scanned(path)
                for heading in self.headings(path)
                if heading.number is not None
            )
        return self._all_numbers

    def numbered(self, doc: str) -> bool:
        return any(heading.number is not None for heading in self.headings(doc))

    def section_items(self, doc: str, number: str) -> set[str] | None:
        """The item labels (`3`, `(a)`) of the lists in a numbered section's own text, before any subheading, or None when the doc has no such section."""
        headings = self.headings(doc)
        for index, heading in enumerate(headings):
            if heading.number != number:
                continue
            end = headings[index + 1].line if index + 1 < len(headings) else None
            lines = _markdown_prose(self.text(doc))[heading.line : (end - 1) if end else None]
            items: set[str] = set()
            for line in lines:
                if match := re.match(r"(\d+)\.\s", line):
                    items.add(match.group(1))
                elif match := re.match(r"\s*(?:[-*]\s+)?(\([a-z]\))\s", line):
                    items.add(match.group(1))
            return items
        return None

    def resolve(self, mention: str, source: str) -> str | None:
        """The tracked file a mention in `source` names: a root-relative path, a path relative to `source`'s directory, a root file, or a unique base name."""
        if "/" in mention:
            for candidate in (
                mention,
                posixpath.normpath(posixpath.join(posixpath.dirname(source), mention)),
            ):
                if candidate in self.file_set:
                    return candidate
            return None
        if mention in self.file_set:
            return mention
        sibling = posixpath.join(posixpath.dirname(source), mention)
        if sibling in self.file_set:
            return sibling
        matches = self.basenames.get(mention, [])
        return matches[0] if len(matches) == 1 else None

    def make_targets(self) -> frozenset[str]:
        if self._make_targets is None:
            self._make_targets = frozenset(
                re.findall(r"^([A-Za-z0-9][\w.-]*)\s*:(?!=)", self.text("Makefile"), re.MULTILINE)
            )
        return self._make_targets

    def code_words(self) -> frozenset[str]:
        """Every word of the form of a constant's name or a private one's that occurs outside backticks in a tracked text file other than Markdown."""
        if self._code_words is None:
            words: set[str] = set()
            for name in self.files:
                if name.endswith(".md") or not (
                    _scanned(name)
                    or name.endswith(
                        (".html", ".css", ".json", ".txt", ".ps1", ".sh", ".lean", ".swift", ".pyi")
                    )
                ):
                    continue
                words.update(_CODE_WORD_RE.findall(_BACKTICK_RE.sub(" ", self.text(name))))
            self._code_words = frozenset(words)
        return self._code_words

    def py_module(self, path: str) -> _PyModule | None:
        if path not in self._py:
            try:
                tree = ast.parse(self.text(path))
            except SyntaxError:
                self._py[path] = None
            else:
                self._py[path] = _index_python(tree)
        return self._py[path]

    def py_module_path(self, parts: Sequence[str]) -> tuple[str, int] | None:
        """The tracked module the longest prefix of a dotted name names (`engine.tools.doc_refs`), with the prefix's length."""
        for length in range(len(parts), 0, -1):
            base = "/".join(parts[:length])
            for candidate in (f"{base}.py", f"{base}/__init__.py"):
                if candidate in self.file_set:
                    return candidate, length
            if base in self.dirs:
                # A package directory whose next part names no module in it.
                return (base, length) if length == len(parts) else None
        return None

    def py_classes(self, name: str) -> list[_PyClass]:
        if self._class_index is None:
            index: dict[str, list[str]] = {}
            pattern = re.compile(r"^\s*class\s+(" + _IDENT + r")", re.MULTILINE)
            for path in self.files:
                if path.endswith(".py") and not path.startswith(_SKIPPED_PREFIXES):
                    for found in set(pattern.findall(self.text(path))):
                        index.setdefault(found, []).append(path)
            self._class_index = index
        classes: list[_PyClass] = []
        for path in self._class_index.get(name, []):
            module = self.py_module(path)
            if module:
                classes.extend(module.classes.get(name, []))
        return classes

    def declared_in_lean(self, name: str) -> bool:
        """Whether a Lean file declares `name` too, which leaves a `Name.member` in prose ambiguous."""
        if self._lean_names is None:
            pattern = re.compile(
                r"\b(?:structure|inductive|class|def|abbrev|theorem|lemma)\s+(" + _IDENT + r")"
            )
            self._lean_names = frozenset(
                found
                for path in self.files
                if path.endswith(".lean")
                for found in pattern.findall(self.text(path))
            )
        return name in self._lean_names

    def words(self, path: str) -> frozenset[str]:
        if path not in self._words:
            self._words[path] = frozenset(re.findall(r"[A-Za-z_$][\w$]*", self.text(path)))
        return self._words[path]

    def rust_file(self, path: str) -> _RustFile:
        if path not in self._rust:
            text = self.text(path)
            self._rust[path] = _RustFile(
                items=frozenset(re.findall(r"\b" + _RUST_ITEM_KINDS + r"\s+(" + _IDENT + r")", text))
                | frozenset(re.findall(r"\bfn\s+(" + _IDENT + r")", text)),
                members=frozenset(
                    re.findall(
                        r"^\s*(?:pub(?:\([\w:]+\))?\s+)?(" + _IDENT + r")\s*(?::|[,({]|=\s)",
                        text,
                        re.MULTILINE,
                    )
                ),
                types=frozenset(
                    re.findall(r"\b(?:struct|enum|trait|type|union|mod)\s+(" + _IDENT + r")", text)
                ),
                impls=frozenset(
                    name
                    for header in re.findall(r"\bimpl\b([^{;]*)\{", text)
                    for name in re.findall(_IDENT, header)
                ),
            )
        return self._rust[path]

    def rust_types(self) -> dict[str, list[str]]:
        if self._rust_types is None:
            types: dict[str, list[str]] = {}
            for paths in self.rust_modules.values():
                for path in paths:
                    for name in self.rust_file(path).types:
                        types.setdefault(name, []).append(path)
            self._rust_types = types
        return self._rust_types

    def blood_source(self, path: str) -> _BloodSource:
        if path not in self._blood_sources:
            self._blood_sources[path] = _read_blood(self.text(path))
        return self._blood_sources[path]

    def blood_packages(self) -> dict[str, _BloodPackage]:
        """The Blood packages of the tree by namespace, each with what its files define."""
        if self._blood is None:
            self._blood = {}
            for path in self.files:
                if path.endswith(".blood") and (source := self.blood_source(path)).namespace:
                    package = self._blood.setdefault(source.namespace, _BloodPackage())
                    _index_blood(source.code, package)
                    package.tests.update(_BLOOD_TEST_RE.findall(self.text(path)))
        return self._blood

    def blood_package_of(self, path: str) -> _BloodPackage | None:
        """The Blood package the file at `path` belongs to, or None for a file of another kind."""
        if not path.endswith(".blood"):
            return None
        return self.blood_packages().get(self.blood_source(path).namespace or "")


@dataclass(frozen=True)
class _RustFile:
    items: frozenset[str]
    members: frozenset[str]
    types: frozenset[str]
    impls: frozenset[str]

    def defines(self, name: str) -> bool:
        return name in self.items or name in self.members


@dataclass(frozen=True)
class _BloodSource:
    """One Blood file taken apart: the package it belongs to, its comments with the number of the line each is on, and its code, without comments and with the text of its strings left out."""

    namespace: str | None
    comments: list[tuple[int, str]]
    code: str


@dataclass
class _BloodPackage:
    """What a Blood package, or one file of it, defines: `items` under a name of their own, `members` by the type they belong to, and the `tests`' names in their quotes."""

    items: set[str] = field(default_factory=set)
    members: dict[str, set[str]] = field(default_factory=dict)
    tests: set[str] = field(default_factory=set)

    def defines(self, parts: Sequence[str]) -> bool:
        if len(parts) == 1:
            return parts[0] in self.items
        return parts[1] in self.members.get(parts[0], ())


def _read_blood(text: str) -> _BloodSource:
    """Tell a Blood file's comments from its code and its strings. An interpolation in a string is code, which can hold strings of its own."""
    comments: list[tuple[int, str]] = []
    code: list[str] = []
    # The string each open interpolation returns to, and how many braces are open in it.
    interpolations: list[tuple[str, int]] = []
    line, position, kept = 1, 0, 0

    def string_end(quote: str, start: int) -> int:
        """Where the part of a string from `start` on ends, which is after its closing quote or after the `${` that opens an interpolation."""
        at = start
        while stop := _BLOOD_STRING_STOPS[quote].search(text, at):
            at = stop.end()
            if stop.group() == quote:
                return at
            if stop.group() == "${":
                interpolations.append((quote, 1))
                return at
        return len(text)

    while token := _BLOOD_TOKEN_RE.search(text, position):
        found, start, position = token.group(), token.start(), token.end()
        if found == "{":
            if interpolations:
                quote, depth = interpolations.pop()
                interpolations.append((quote, depth + 1))
            continue
        if found == "}":
            if not interpolations:
                continue
            quote, depth = interpolations.pop()
            if depth > 1:
                interpolations.append((quote, depth - 1))
                continue
            position = string_end(quote, position)
        elif found[0] == "r":
            closing = '"' + "#" * (len(found) - 2)
            end = text.find(closing, position)
            position = len(text) if end < 0 else end + len(closing)
        elif found == '"' and (plain := _BLOOD_PLAIN_STRING_RE.match(text, start)):
            position = plain.end()
        elif found in _BLOOD_STRING_STOPS:
            position = string_end(found, position)
        code.append(text[kept:start])
        line += text.count("\n", kept, start)
        if found.startswith("//"):
            comments.append((line, found))
        inside = text.count("\n", start, position)
        code.append("\n" * inside)
        line += inside
        kept = position
    code.append(text[kept:])
    joined = "".join(code)
    namespace = _BLOOD_NAMESPACE_RE.search(joined)
    return _BloodSource(namespace.group(1) if namespace else None, comments, joined)


def _blood_members(code: str, start: int) -> list[str]:
    """The names that the braces after `start` hold at their own level: a type's fields or variants, or the functions of a trait, a service or an impl. A definition that does not close on its own line closes at the next line that starts with a brace."""
    end = code.find("\n", start)
    head = code[start : end if end >= 0 else len(code)]
    opening = head.find("{")
    if opening < 0:
        return []
    if head.count("{") > head.count("}"):
        close = code.find("\n}", start)
        body = code[start + opening + 1 : close if close >= 0 else len(code)]
    else:
        body = head[opening + 1 : head.rfind("}")]
    for nested in _BLOOD_NESTED_RES:
        changed = 1
        while changed:
            body, changed = nested.subn("", body)
    return _BLOOD_MEMBER_RE.findall(body)


def _index_blood(code: str, package: _BloodPackage) -> None:
    """Add to `package` what the code of one Blood file defines."""
    for match in _BLOOD_DEFINITION_RE.finditer(code):
        kind, parts = match.group(1), match.group(2).split(".")
        if len(parts) == 1:
            package.items.add(parts[0])
        else:
            package.members.setdefault(parts[-2], set()).add(parts[-1])
        if kind in ("struct", "enum", "trait", "service"):
            package.members.setdefault(parts[-1], set()).update(_blood_members(code, match.end()))
    for match in _BLOOD_IMPL_RE.finditer(code):
        package.members.setdefault(match.group(1), set()).update(_blood_members(code, match.start()))


_BODY_FIELDS = ("body", "orelse", "finalbody", "handlers", "cases")


def _statements(nodes: Sequence[ast.AST]) -> Iterator[ast.AST]:
    """Every statement under `nodes`, nested blocks included, without descending into expressions."""
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        yield node
        for name in _BODY_FIELDS:
            children = getattr(node, name, None)
            if children:
                stack.extend(reversed(children))


def _bind(target: ast.expr, into: set[str]) -> None:
    if isinstance(target, ast.Name):
        into.add(target.id)
    elif isinstance(target, ast.Attribute):
        into.add(target.attr)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            _bind(element, into)
    elif isinstance(target, ast.Starred):
        _bind(target.value, into)


def _index_python(tree: ast.Module) -> _PyModule:
    names: set[str] = set()
    classes: dict[str, list[_PyClass]] = {}
    for node in _statements(tree.body):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                _bind(target, names)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            _bind(node.target, names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.TypeAlias):
            _bind(node.name, names)
        if isinstance(node, ast.ClassDef):
            members: set[str] = set()
            for statement in node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    members.add(statement.name)
                elif isinstance(statement, ast.Assign):
                    for target in statement.targets:
                        _bind(target, members)
                elif isinstance(statement, ast.AnnAssign):
                    _bind(statement.target, members)
            for inner in _statements(node.body):
                targets = (
                    inner.targets
                    if isinstance(inner, ast.Assign)
                    else [inner.target] if isinstance(inner, ast.AnnAssign) else []
                )
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        members.add(target.attr)
            classes.setdefault(node.name, []).append(
                _PyClass(members, [ast.unparse(base) for base in node.bases])
            )
    return _PyModule(names, classes)


def _markdown_prose(text: str) -> list[str]:
    """A Markdown file's lines with its fenced code blocks blanked."""
    lines = text.split("\n")
    fence: str | None = None
    out: list[str] = []
    for line in lines:
        match = _FENCE_RE.match(line)
        if fence is None and match:
            fence = match.group(1)
            out.append("")
        elif fence is not None:
            if line.strip().startswith(fence):
                fence = None
            out.append("")
        else:
            out.append(line)
    return out


def _python_test_prose(text: str) -> list[str]:
    """A test module's lines, keeping only its docstrings and comments: a comment on a line of its own, or after code where black puts one, two spaces and `# `."""
    lines = text.split("\n")
    keep: list[str] = [""] * len(lines)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return keep
    for node in (tree, *_statements(tree.body)):
        body = getattr(node, "body", None)
        if (
            not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            or not body
        ):
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            for index in range(first.lineno - 1, first.end_lineno or first.lineno):
                keep[index] = lines[index]
    quote: str | None = None
    for index, line in enumerate(lines):
        # A line inside a triple-quoted string that is not a docstring is fixture text, whatever it holds.
        inside = quote is not None
        for found in re.finditer(r'"""|\'\'\'', line):
            if quote is None:
                quote = found.group(0)
            elif found.group(0) == quote:
                quote = None
        if keep[index] or inside:
            continue
        stripped = line.lstrip()
        if stripped.startswith("#"):
            keep[index] = line
        elif (column := line.find("  # ")) > 0:
            keep[index] = " " * column + line[column:]
    return keep


def prose_lines(tree: Tree, path: str) -> list[str]:
    text = tree.text(path)
    if path.endswith(".md"):
        return _markdown_prose(text)
    if path.endswith(".py") and _is_test_module(path):
        return _python_test_prose(text)
    if path.endswith(".blood"):
        lines = [""] * (text.count("\n") + 1)
        for lineno, comment in tree.blood_source(path).comments:
            lines[lineno - 1] = comment
        return lines
    return text.split("\n")


class _Checker:
    def __init__(self, tree: Tree, scan: frozenset[str] | None = None):
        self.tree = tree
        self.scan = scan
        self.report = Report()
        self.fixture_text: tuple[str, str] | None = None
        self.reported: set[tuple[str, int, str]] = set()

    def problem(self, path: str, line: int, message: str) -> None:
        self.report.problems.append(Problem(path, line, message))

    def run(self) -> Report:
        for path in self.tree.files:
            if not _scanned(path) or (self.scan is not None and path not in self.scan):
                continue
            lines = prose_lines(self.tree, path)
            markdown = path.endswith(".md")
            self.fixture_text = None
            if path.endswith(".py") and _is_test_module(path):
                # A test module's own code makes the fixture paths its docstrings describe.
                self.fixture_text = (self.tree.text(path), "\n".join(lines))
            last_numbered_doc: str | None = None
            for lineno, line in enumerate(lines, 1):
                if not line:
                    continue
                self.check_paths(path, lineno, line, markdown)
                last_numbered_doc = self.check_sections(path, lineno, line, markdown, last_numbered_doc)
                # A backtick in JavaScript code opens a template literal, so only its comments hold backticked references.
                if "`" in line and (not path.endswith(".js") or line.lstrip().startswith(("//", "*", "/*"))):
                    self.check_backticks(path, lineno, line)
        return self.report

    # --- paths

    def check_paths(self, path: str, lineno: int, line: str, markdown: bool) -> None:
        tree = self.tree
        for match in tree.path_re.finditer(line) if "/" in line else ():
            mention = urllib.parse.unquote(match.group(1).rstrip(".,:;"))
            for spaced in tree.spaced:
                if line.startswith(spaced, match.start(1)):
                    mention = spaced
                    break
            if not mention or mention.endswith(("-", "_")):
                continue
            backticked = line[: match.start()].endswith("`")
            if not (backticked or mention.endswith("/") or "." in posixpath.basename(mention)):
                # An unquoted mention with no extension may be a pair of words rather than a path.
                if not (self.tree.exists(mention) or _generated(mention)):
                    continue
            self.report.counts["path"] += 1
            if self.path_resolves(mention) or _held(path, mention):
                continue
            if self.fixture_text and self.fixture_text[0].count(mention) > self.fixture_text[1].count(
                mention
            ):
                continue
            self.problem(path, lineno, self.path_message(mention))
        if not markdown:
            return
        targets = [m.group(1) for m in _LINK_RE.finditer(line)] + [
            m.group(1) for m in _REF_LINK_RE.finditer(line)
        ]
        for target in targets:
            if "://" in target or target.startswith(("#", "mailto:")):
                continue
            target = urllib.parse.unquote(target.split("#", 1)[0])
            if not target:
                continue
            self.report.counts["path"] += 1
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if not (self.tree.exists(resolved) or _generated(resolved)):
                self.problem(
                    path,
                    lineno,
                    f"the link target `{target}` names no tracked file relative to {path}; point it at the file as it is now, or drop the link",
                )
        for match in _BARE_FILE_RE.finditer(line):
            name = match.group(1)
            self.report.counts["path"] += 1
            if name not in tree.basenames and not any(
                posixpath.basename(untracked) == name for untracked in UNTRACKED_PATHS
            ):
                self.problem(
                    path,
                    lineno,
                    f"`{name}` is the name of no tracked file; name the file that exists, by its path, or drop the mention",
                )

    def path_resolves(self, mention: str) -> bool:
        tree = self.tree
        if mention in UNTRACKED_PATHS or _generated(mention):
            return True
        if tree.exists(mention):
            return True
        alternatives = [a.replace("**/", "*") for a in _expand_braces(_PLACEHOLDER_RE.sub("*", mention))]
        if alternatives == [mention] and not any(c in mention for c in "*?"):
            return False
        for alternative in alternatives:
            stripped = alternative.rstrip("/")
            if _generated(alternative) or any(
                fnmatch.fnmatchcase(sample, stripped) for sample in _GENERATED_SAMPLES
            ):
                continue
            if not any(fnmatch.fnmatchcase(name, stripped) for name in (*tree.files, *tree.dirs)):
                return False
        return True

    @staticmethod
    def path_message(mention: str) -> str:
        if any(c in mention for c in "*?<>{}") or _PLACEHOLDER_RE.search(mention):
            return f"`{mention}` matches no tracked path; correct the pattern, or drop it if what it matched is gone"
        return f"`{mention}` names no tracked file or directory; correct the path, or drop the mention if the file is gone (a generated path belongs in doc_refs.GENERATED)"

    # --- section citations

    def check_sections(
        self, path: str, lineno: int, line: str, markdown: bool, last_numbered_doc: str | None
    ) -> str | None:
        tree = self.tree
        docs = (
            [(m.start(1), m.end(1), tree.resolve(m.group(1), path)) for m in _DOC_RE.finditer(line)]
            if ".md" in line
            else []
        )
        if "§" not in line and "ection" not in line:
            for _start, _end, doc in docs:
                if doc and tree.numbered(doc):
                    last_numbered_doc = doc
            return last_numbered_doc
        previous: tuple[int, str | None] | None = None
        own_numbered = markdown and tree.numbered(path)
        for match in _CITE_RE.finditer(line):
            start = match.start()
            doc: str | None = None
            explicit = False
            before = [d for d in docs if d[1] <= start]
            if before and _EXPLICIT_GAP_RE.fullmatch(line[before[-1][1] : start]):
                doc, explicit = before[-1][2], True
                if doc is None:
                    previous = (match.end(), None)
                    continue
            elif match.group("snum") and (after := _OF_DOC_RE.match(line, match.end())):
                doc, explicit = tree.resolve(after.group(1), path), True
                if doc is None:
                    continue
            elif previous is not None and _CHAIN_GAP_RE.fullmatch(line[previous[0] : start]):
                doc, explicit = previous[1], True
                if doc is None:
                    previous = (match.end(), None)
                    continue
            elif match.group("head") is not None:
                doc = path if markdown else None
            elif own_numbered:
                doc = path
            else:
                numbered_before = [d[2] for d in before if d[2] and tree.numbered(d[2])]
                doc = numbered_before[-1] if numbered_before else last_numbered_doc
            if doc is None:
                number = match.group("num") or match.group("snum")
                if number is not None:
                    # Which doc is meant is unknown, so only a number no numbered doc has is certainly wrong.
                    self.report.unchecked.append(
                        Problem(path, lineno, f"`{match.group(0).strip()}` names no doc")
                    )
                    if number not in tree.all_section_numbers():
                        self.problem(
                            path,
                            lineno,
                            f"no numbered doc has a §{number}, and this citation names no doc; name the doc and the section it means (`doc/<name>.md` §N)",
                        )
                previous = (match.end(), None)
                continue
            previous = (match.end(), doc)
            if match.group("head") is not None:
                self.report.counts["section"] += 1
                self.check_heading(path, lineno, doc, match.group("head"))
                continue
            numbers = [match.group("num") or match.group("snum")]
            if match.group("srange"):
                parts = _RANGE_PART_RE.findall(match.group("srange"))
                for joiner, number in parts:
                    if joiner.strip() == "to" and numbers[-1].isdigit() and number.isdigit():
                        numbers.extend(str(n) for n in range(int(numbers[-1]) + 1, int(number) + 1))
                    else:
                        numbers.append(number)
            for number in numbers:
                self.report.counts["section"] += 1
                self.check_number(
                    path, lineno, doc, number, explicit, bare_in_own=(doc == path and not explicit)
                )
            item = _ITEM_RE.match(line, match.end())
            if item and len(numbers) == 1:
                self.report.counts["section"] += 1
                items = tree.section_items(doc, numbers[0])
                if items is not None and item.group(1) not in items:
                    shown = ", ".join(sorted(items, key=lambda s: (len(s), s))) or "none"
                    self.problem(
                        path,
                        lineno,
                        f"§{numbers[0]} of `{doc}` has no item {item.group(1)} (its items: {shown}); cite the item that holds the point",
                    )
        for start, end, doc in docs:
            if doc and tree.numbered(doc):
                last_numbered_doc = doc
        return last_numbered_doc

    def check_number(
        self, path: str, lineno: int, doc: str, number: str, explicit: bool, bare_in_own: bool
    ) -> None:
        tree = self.tree
        headings = tree.headings(doc)
        numbers = [h.number for h in headings if h.number is not None]
        if not numbers:
            if explicit:
                self.problem(
                    path,
                    lineno,
                    f"`{doc}` numbers no sections, so §{number} cites nothing; cite a heading by its text (`{doc}` § Heading)",
                )
            return
        if number in numbers:
            return
        top = sorted({n.split(".")[0] for n in numbers}, key=int)
        span = f"§{top[0]}–§{top[-1]}" if len(top) > 1 else f"§{top[0]}"
        if bare_in_own:
            self.problem(
                path,
                lineno,
                f"`{doc}` has no §{number} (its sections run {span}); a bare § in a numbered doc cites its own sections, so name the doc it means",
            )
        else:
            self.problem(
                path,
                lineno,
                f"`{doc}` has no §{number} (its sections run {span}); cite the section that holds the point, or drop the citation",
            )

    def check_heading(self, path: str, lineno: int, doc: str, cited: str) -> None:
        for heading in self.tree.headings(doc):
            for text in (heading.text, f"{heading.number} {heading.text}" if heading.number else None):
                if (
                    text
                    and cited.startswith(text)
                    and (len(cited) == len(text) or not cited[len(text)].isalnum())
                ):
                    return
        snippet = " ".join(cited.split()[:6])
        self.problem(
            path,
            lineno,
            f"`{doc}` has no heading that “{snippet}” starts with; after `§ `, quote one of its headings verbatim",
        )

    # --- backticked symbols, names and make targets

    def check_backticks(self, path: str, lineno: int, line: str) -> None:
        for match in _BACKTICK_RE.finditer(line):
            span = match.group(1).strip()
            make = _MAKE_RE.match(span)
            if make and "=" not in make.group(1):
                self.report.counts["make"] += 1
                if make.group(1) not in self.tree.make_targets():
                    self.problem(
                        path,
                        lineno,
                        f"`make {make.group(1)}` names no target of the Makefile; name a target that exists, or drop the mention",
                    )
                continue
            name = span[:-2] if span.endswith("()") else span
            if (path, name) in HELD_REFERENCES:
                continue
            if (
                path.endswith(".blood")
                and line[: match.start()].endswith("[")
                and line.startswith("]", match.end())
                and _IN_FILE_NAME_RE.fullmatch(name)
            ):
                self.check_blood_link(path, lineno, name)
                continue
            if test := _BLOOD_TEST_NAME_RE.fullmatch(name):
                self.report.counts["name"] += 1
                if not any(test.group(1) in package.tests for package in self.tree.blood_packages().values()):
                    self.problem(
                        path,
                        lineno,
                        f"`{name}` names no test of a Blood package; name a test that exists, or drop the mention",
                    )
                continue
            if _SCREAMING_RE.fullmatch(name) or _PRIVATE_RE.fullmatch(name):
                self.report.counts["name"] += 1
                if name not in EXTERNAL_NAMES and name not in self.tree.code_words():
                    self.reported.add((path, lineno, name))
                    self.problem(
                        path,
                        lineno,
                        f"`{name}` occurs in no code, only in backticked prose; name the symbol that exists, or drop the mention (a name defined outside this tree belongs in doc_refs.EXTERNAL_NAMES with its reason)",
                    )
                continue
            self.check_symbol(path, lineno, name)
        for match in _IN_FILE_RE.finditer(line):
            self.check_in_file(path, lineno, match.group(1), match.group(2))

    def check_blood_link(self, path: str, lineno: int, name: str) -> None:
        """Check a link of a Blood comment, whose name the comment's own package defines, or the one whose namespace it starts with. A name of Blood's own library is not checked."""
        parts = name.split(".")
        if parts[0] == "std":
            return
        packages = self.tree.blood_packages()
        namespace = self.tree.blood_source(path).namespace
        if parts[0] in packages and len(parts) > 1:
            namespace, parts = parts[0], parts[1:]
        if namespace is None:
            return
        self.report.counts["symbol"] += 1
        if not packages[namespace].defines(parts):
            self.problem(
                path,
                lineno,
                f"[`{name}`]: the Blood package {namespace} defines no `{'.'.join(parts)}`; link the definition by the name the code gives it, or drop the brackets when it is another package's or language's",
            )

    def check_symbol(self, path: str, lineno: int, name: str) -> None:
        tree = self.tree
        if in_file := _FILE_SYMBOL_RE.fullmatch(name):
            target = tree.resolve(in_file.group(1), path)
            if target is None:
                return
            self.report.counts["symbol"] += 1
            parts = re.split(r"\.|::", in_file.group(2))
            if target.endswith(".blood"):
                defined = _BloodPackage()
                _index_blood(tree.blood_source(target).code, defined)
                resolved = defined.defines(parts)
            else:
                module = tree.py_module(target)
                resolved = module is None or _py_resolves(tree, module, parts)
            if not resolved:
                self.problem(
                    path, lineno, f"`{name}`: {target} defines no `{in_file.group(2)}`; {_SYMBOL_ADVICE}"
                )
            return
        if _RUST_PATH_RE.fullmatch(name):
            verdict = self.rust_resolves(name.split("::"))
            if verdict is not None:
                self.report.counts["symbol"] += 1
                if verdict:
                    self.problem(path, lineno, f"`{name}` names nothing: {verdict}; {_SYMBOL_ADVICE}")
            return
        if not _DOTTED_RE.fullmatch(name):
            return
        parts = name.split(".")
        if parts[-1].lower() in _FILE_EXTENSIONS:
            # Markdown's bare file names are `check_paths`' to check.
            if parts[-1] == "blood" and len(parts) == 2 and not path.endswith(".md"):
                self.report.counts["path"] += 1
                if name not in tree.basenames:
                    self.problem(
                        path,
                        lineno,
                        f"`{name}` is the name of no tracked file; name the file that exists, or drop the mention",
                    )
            return
        if blood := tree.blood_packages().get(parts[0]):
            self.report.counts["symbol"] += 1
            if not blood.defines(parts[1:]):
                self.problem(
                    path,
                    lineno,
                    f"`{name}`: the Blood package {parts[0]} defines no `{'.'.join(parts[1:])}`; {_SYMBOL_ADVICE}",
                )
            return
        if parts[0] in _PYTHON_PACKAGES:
            self.report.counts["symbol"] += 1
            located = tree.py_module_path(parts)
            if located is None:
                self.problem(path, lineno, f"`{name}` names no module of the tree; {_SYMBOL_ADVICE}")
                return
            module_path, length = located
            if length < len(parts):
                module = tree.py_module(module_path) if module_path.endswith(".py") else None
                if module is None or not _py_resolves(tree, module, parts[length:]):
                    self.problem(
                        path,
                        lineno,
                        f"`{name}`: {module_path} defines no `{'.'.join(parts[length:])}`; {_SYMBOL_ADVICE}",
                    )
            return
        candidates = tree.stems.get(parts[0])
        if candidates:
            self.report.counts["symbol"] += 1
            for candidate in candidates:
                if candidate.endswith(".py"):
                    module = tree.py_module(candidate)
                    if module is None or _py_resolves(tree, module, parts[1:]):
                        return
                elif parts[1] in tree.words(candidate):
                    return
            shown = " or ".join(candidates)
            self.problem(
                path, lineno, f"`{name}`: {shown} defines no `{'.'.join(parts[1:])}`; {_SYMBOL_ADVICE}"
            )
            return
        if parts[0][0].isupper():
            own = tree.blood_package_of(path)
            if own and parts[0] in own.members:
                self.report.counts["symbol"] += 1
                if not own.defines(parts):
                    self.problem(
                        path,
                        lineno,
                        f"`{name}`: type `{parts[0]}` defines no `{parts[1]}` in this Blood package; {_SYMBOL_ADVICE}",
                    )
                return
            classes = tree.py_classes(parts[0])
            packages = [package for package in tree.blood_packages().values() if parts[0] in package.members]
            in_rust = parts[0] in tree.rust_types()
            if (
                not (classes or packages)
                or (in_rust and (not packages or path.endswith(".rs")))
                or tree.declared_in_lean(parts[0])
            ):
                return
            self.report.counts["symbol"] += 1
            if (
                any(_class_has(tree, cls, parts[1]) for cls in classes)
                or any(package.defines(parts) for package in packages)
                or (in_rust and self.rust_resolves(parts[:2]) == "")
            ):
                return
            kind = "type" if packages else "class"
            self.problem(
                path, lineno, f"`{name}`: {kind} `{parts[0]}` defines no `{parts[1]}`; {_SYMBOL_ADVICE}"
            )

    def rust_resolves(self, parts: list[str]) -> str | None:
        """None when the path names no crate module or type of the tree (an external crate), "" when it resolves, else what is missing."""
        tree = self.tree
        while parts and parts[0] in tree.rust_crates:
            parts = parts[1:]
        if len(parts) < 2:
            return None
        types = tree.rust_types()
        if parts[0] in tree.rust_modules:
            files = tree.rust_modules[parts[0]]
            if parts[0] == "tests":
                files = [*files, *types.get("tests", ())]
            rest = parts[1:]
        elif parts[0] in types:
            files = types[parts[0]]
            rest = parts
        else:
            return None
        for part in rest[:-1]:
            if part == "tests":
                # Many modules have one, so it is the tests of the module before it: a file of its own under that module's, or a block in that module's file.
                under = {file: f"{posixpath.splitext(file)[0]}/tests.rs" for file in files}
                held = tree.rust_modules.get("tests", ())
                own = [
                    under[file] if under[file] in held else file
                    for file in files
                    if under[file] in held or "tests" in tree.rust_file(file).types
                ]
                if not own:
                    return f"{' or '.join(files)} defines no `tests`"
                files = own
                continue
            if part in tree.rust_modules:
                files = tree.rust_modules[part]
                continue
            if not any(part in tree.rust_file(f).types for f in files):
                return f"{' or '.join(files)} defines no `{part}`"
        last = rest[-1]
        if any(tree.rust_file(f).defines(last) for f in files):
            return ""
        if len(rest) >= 2:
            owner = rest[-2]
            for paths in tree.rust_modules.values():
                for candidate in paths:
                    info = tree.rust_file(candidate)
                    if owner in info.impls and info.defines(last):
                        return ""
        return f"{' or '.join(files)} defines no `{last}`"

    def check_in_file(self, path: str, lineno: int, names_text: str, file_mention: str) -> None:
        tree = self.tree
        if _generated(file_mention):
            return
        target = tree.resolve(file_mention, path)
        if target is None:
            return
        names = [n[:-2] if n.endswith("()") else n for n in _BACKTICK_RE.findall(names_text)]
        for name in names:
            if not _IN_FILE_NAME_RE.fullmatch(name) or (path, lineno, name) in self.reported:
                continue
            self.report.counts["symbol"] += 1
            if (path, name) in HELD_REFERENCES:
                continue
            if target.endswith(".py"):
                module = tree.py_module(target)
                if module is None or _py_resolves(tree, module, name.split(".")):
                    continue
                if "." in name and name.split(".")[-1] in tree.words(target):
                    continue
            elif name.split(".")[-1] in tree.words(target):
                continue
            self.problem(
                path,
                lineno,
                f"`{name}` is not in {target}; name what that file defines, or the file that defines `{name}`",
            )


_SYMBOL_ADVICE = "name the symbol as the code spells it now, or drop the reference"


def _py_resolves(tree: Tree, module: _PyModule, parts: Sequence[str]) -> bool:
    if not parts:
        return True
    if parts[0] not in module.names:
        return False
    if len(parts) == 1:
        return True
    classes = module.classes.get(parts[0])
    if not classes:
        return True
    return any(_class_has(tree, cls, parts[1]) for cls in classes)


def _class_has(tree: Tree, cls: _PyClass, attribute: str, depth: int = 0) -> bool:
    if attribute in cls.members:
        return True
    if depth > 4:
        return True
    for base in cls.bases:
        simple = re.sub(r"\[.*$", "", base).split(".")[-1]
        if simple in _PLAIN_BASES:
            continue
        bases = tree.py_classes(simple)
        if not bases or any(_class_has(tree, inner, attribute, depth + 1) for inner in bases):
            return True
    return False


def _expand_braces(pattern: str) -> list[str]:
    match = re.search(r"\{([^{}]*)\}", pattern)
    if not match:
        return [pattern]
    if "," not in match.group(1):
        # A format placeholder (`site/{name}`), not an alternation.
        return _expand_braces(pattern[: match.start()] + "*" + pattern[match.end() :])
    out: list[str] = []
    for choice in match.group(1).split(","):
        out.extend(_expand_braces(pattern[: match.start()] + choice + pattern[match.end() :]))
    return out


def check(root: Path, files: Sequence[str] | None = None, scan: Collection[str] | None = None) -> Report:
    """Check every reference in the tracked files under `root`; `files` overrides `git ls-files`. `scan` limits the check to the references written in the files it names, which still resolve against every file."""
    tree = Tree(root, tracked_files(root) if files is None else files)
    return _Checker(tree, None if scan is None else frozenset(scan)).run()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m engine.tools.doc_refs",
        description="Check that every reference between prose and code resolves.",
    )
    parser.add_argument(
        "--unchecked",
        action="store_true",
        help="also list the bare section citations that name no doc, which only a number no doc has fails",
    )
    args = parser.parse_args(argv)
    started = time.perf_counter()
    report = check(ROOT)
    for problem in report.problems:
        print(problem)
    if args.unchecked:
        for unchecked in report.unchecked:
            print(f"{unchecked} (checked only against every numbered doc)")
    print(report.summary(time.perf_counter() - started), file=sys.stderr)
    return 1 if report.problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
