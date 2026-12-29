"""Tests for the prose-reference check in `engine/tools/doc_refs.py`, each over a small tree written under tmp_path: which paths, section citations, code symbols, names and make targets it accepts, and which it reports."""

from pathlib import Path

import pytest

from engine.tools import doc_refs

NUMBERED_DOC = """# The model

## 3. The rune file

### 3.4 Conditions

## 10. Testing

## 15. Open questions

1. **First.**
2. **Second.**

#### Preserved outgoing strokes

- (a) one
- (b) two
"""

CODE = {
    "engine/__init__.py": "",
    "engine/pipeline/kern.py": '''"""The kern stage."""

LIMIT_BYTES = 3


class Resolution:
    member_values: dict

    def __init__(self):
        self.cached = None

    def resolve(self):
        return None


def kern_plan():
    return None
''',
    "engine/kernel-blood/grain.blood": """// The rows as the fold reads them ([`Grain`]).
namespace ams_kernel

pub const ROW_CAP: u64 = 9

/// The rows of one input.
@derive(Copy) pub struct Grain {
    priv starts: Map<str, u32>,
    pub outcome: RowOutcome,
}

pub enum RowOutcome { Kept, Refused { row: u32 } }

pub service Rows {
    fn next_row(at: u64) -> u32 = "next_row"
}

pub fn Grain.row_at(g: Grain, at: u64) -> u32 { g.starts["${at}"] }

pub fn read_grain() -> Grain { Grain { starts: Map.new(), outcome: .Kept } }
""",
    "engine/kernel-blood/grain_tests.blood": """namespace ams_kernel

test "a grain holds its rows" { assert read_grain().row_at(0) == 0 }
""",
    "engine/review/static/keyboard.js": "export const KERN_MAP = new Map([]);\n",
    "Makefile": "test:\n\tuv run pytest\n\ndoc-refs:\n\tuv run python -m engine.tools.doc_refs\n",
    "doc/model.md": NUMBERED_DOC,
    "doc/fleet.md": "# The build fleet\n\n## What is Mac-only\n",
}


def _check(tmp_path: Path, files: dict[str, str]) -> doc_refs.Report:
    tree = {**CODE, **files}
    for name, text in tree.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return doc_refs.check(tmp_path, list(tree))


def _problems(tmp_path: Path, files: dict[str, str]) -> list[str]:
    return [str(problem) for problem in _check(tmp_path, files).problems]


def _one(tmp_path: Path, text: str, name: str = "doc/note.md") -> list[str]:
    return _problems(tmp_path, {name: text})


# --- paths


def test_a_tracked_path_and_a_generated_one_resolve(tmp_path):
    assert (
        _one(tmp_path, "See `engine/pipeline/kern.py`, engine/out/build/kern.tsv and `var/keep/` and doc/.\n")
        == []
    )


def test_a_missing_path_is_reported_with_its_line(tmp_path):
    problems = _one(tmp_path, "# Note\n\nSee `engine/pipeline/gone.py`.\n")
    assert len(problems) == 1
    assert problems[0].startswith(
        "doc/note.md:3: `engine/pipeline/gone.py` names no tracked file or directory"
    )


def test_a_path_the_prose_cites_as_history_resolves(tmp_path):
    assert "glyph_data/quikscript.yaml" in doc_refs.UNTRACKED_PATHS
    assert _one(tmp_path, "The old font read `glyph_data/quikscript.yaml`.\n") == []


@pytest.mark.parametrize(
    "mention",
    [
        "engine/pipeline/*.py",
        "engine/pipeline/<module>.py",
        "engine/{pipeline,review}/",
        "glyph_data/runes/qsX.yaml",
    ],
)
def test_a_pattern_resolves_when_it_matches_a_tracked_path(tmp_path, mention):
    files = {"glyph_data/runes/qsPea.yaml": "", "doc/note.md": f"See `{mention}`.\n"}
    assert _problems(tmp_path, files) == []


@pytest.mark.parametrize("mention", ["engine/pipeline/*.js", "engine/{pipeline,gone}/"])
def test_a_pattern_that_matches_nothing_is_reported(tmp_path, mention):
    assert [p.split(": ", 1)[1] for p in _one(tmp_path, f"See `{mention}`.\n")] == [
        f"`{mention}` matches no tracked path; correct the pattern, or drop it if what it matched is gone"
    ]


def test_a_format_field_in_code_is_a_placeholder(tmp_path):
    assert _one(tmp_path, 'path = f"engine/pipeline/{name}.py"\n', name="engine/tools/tool.py") == []


def test_an_unquoted_word_pair_is_not_a_path(tmp_path):
    assert _one(tmp_path, "## The engine/explanation split\n") == []
    assert len(_one(tmp_path, "## The `engine/explanation` split\n")) == 1


def test_a_markdown_link_resolves_against_the_linking_file(tmp_path):
    assert _one(tmp_path, "[fleet](fleet.md#what-is-mac-only) and [kern](../engine/pipeline/kern.py)\n") == []
    assert len(_one(tmp_path, "[gone](gone.md)\n")) == 1


def test_a_bare_file_name_in_markdown_names_a_tracked_file(tmp_path):
    assert _one(tmp_path, "kern.py and keyboard.js\n") == []
    problems = _one(tmp_path, "check.html's checker\n")
    assert [p.split(": ", 1)[1] for p in problems] == [
        "`check.html` is the name of no tracked file; name the file that exists, by its path, or drop the mention"
    ]


def test_a_test_module_reads_only_its_docstrings_and_comments(tmp_path):
    text = '''"""Tests for `engine/pipeline/gone.py`."""

FIXTURE = "engine/pipeline/also_gone.py"


def test_it(tmp_path):
    """The tree makes `tools/outside.py` itself."""
    (tmp_path / "tools/outside.py").write_text("")
    path = "tools/outside.py"  # unlike `engine/pipeline/third.py`
'''
    problems = _one(tmp_path, text, name="engine/test_thing.py")
    assert [p.split(":")[1] for p in problems] == ["1", "9"]


def test_a_comment_inside_a_test_modules_fixture_string_is_not_read(tmp_path):
    text = 'SOURCE = """\nx = 1  # see `engine/pipeline/gone.py`\n"""\n'
    assert _one(tmp_path, text, name="engine/test_thing.py") == []


def test_fenced_code_and_the_fontlog_are_not_read(tmp_path):
    fenced = "```sh\ncat engine/pipeline/gone.py\n```\n"
    assert (
        _problems(tmp_path, {"doc/note.md": fenced, "FONTLOG.md": "Moved `engine/pipeline/gone.py`.\n"}) == []
    )


def test_the_blood_skill_is_not_read(tmp_path):
    skill = {".claude/skills/blood/SKILL.md": "Run `tools/gone.py` on `gone.blood`.\n"}
    assert _problems(tmp_path, skill) == []


# --- section citations


@pytest.mark.parametrize(
    "citation",
    [
        "`doc/model.md` §3.4",
        "doc/model.md §10",
        "`doc/model.md` §3 and §3.4",
        "section 10 of `doc/model.md`",
        "`doc/model.md` sections 3 and 10",
        "`doc/model.md` §15, item 2",
        "`doc/model.md` § Preserved outgoing strokes",
        "`doc/fleet.md` § What is Mac-only says",
        "HACKING.md § Cutting a release",
    ],
)
def test_a_citation_of_a_section_that_exists_resolves(tmp_path, citation):
    files = {"HACKING.md": "# Guide\n\n## Cutting a release\n", "doc/note.md": f"As {citation} says.\n"}
    assert _problems(tmp_path, files) == []


@pytest.mark.parametrize(
    ("citation", "message"),
    [
        ("`doc/model.md` §16", "`doc/model.md` has no §16 (its sections run §3–§15)"),
        ("`doc/model.md` §3.4 and §3.5", "`doc/model.md` has no §3.5"),
        ("`doc/model.md` sections 3 to 10", "`doc/model.md` has no §4"),
        (
            "`doc/model.md` §15, item 3",
            "§15 of `doc/model.md` has no item 3 (its items: 1, 2)",
        ),
        (
            "`doc/fleet.md` § What is Linux-only",
            "`doc/fleet.md` has no heading that “What is Linux-only says.” starts with",
        ),
        ("`doc/fleet.md` §2", "`doc/fleet.md` numbers no sections, so §2 cites nothing"),
    ],
)
def test_a_citation_of_a_section_that_does_not_exist_is_reported(tmp_path, citation, message):
    problems = _one(tmp_path, f"As {citation} says.\n")
    assert problems and problems[0].startswith(f"doc/note.md:1: {message}")


def test_a_bare_citation_in_a_numbered_doc_cites_its_own_sections(tmp_path):
    numbered = (
        "# Kerning\n\n## 1. Rulings\n\nAs §1 says, and `doc/model.md` §3.4.\n\n## 2. The record\n\nNot §3.\n"
    )
    problems = _one(tmp_path, numbered, name="doc/kerning-design.md")
    assert len(problems) == 1
    assert problems[0].startswith("doc/kerning-design.md:9: `doc/kerning-design.md` has no §3")
    assert "so name the doc it means" in problems[0]


def test_a_bare_citation_in_code_cites_the_numbered_doc_named_before_it(tmp_path):
    text = '"""The stage (`doc/model.md` §10)."""\n\n# The §3.4 window, and §3.9.\n'
    problems = _one(tmp_path, text, name="engine/pipeline/stage.py")
    assert [p.split(": ", 1)[1].split(" (")[0] for p in problems] == ["`doc/model.md` has no §3.9"]


def test_a_bare_citation_with_no_doc_before_it_is_checked_only_against_every_numbered_doc(tmp_path):
    report = _check(tmp_path, {"engine/pipeline/stage.py": "# The section 3.4 guard, and the §99 one.\n"})
    assert [str(p) for p in report.unchecked] == [
        "engine/pipeline/stage.py:1: `section 3.4` names no doc",
        "engine/pipeline/stage.py:1: `§99` names no doc",
    ]
    assert [p.message.split(";")[0] for p in report.problems] == [
        "no numbered doc has a §99, and this citation names no doc"
    ]


def test_a_section_sign_before_a_word_in_code_is_not_a_citation(tmp_path):
    assert _one(tmp_path, "section.prop:  # § U+00A7\n", name="glyph_data/punctuation.yaml") == []


# --- code symbols


@pytest.mark.parametrize(
    "symbol",
    [
        "kern.kern_plan",
        "kern.LIMIT_BYTES",
        "kern.Resolution.member_values",
        "kern.Resolution.cached",
        "Resolution.resolve",
        "engine.pipeline.kern",
        "engine.pipeline.kern.kern_plan",
        "engine/pipeline/kern.py::kern_plan",
        "right.family",
        "kern.tsv",
    ],
)
def test_a_symbol_that_is_defined_or_is_no_code_reference_resolves(tmp_path, symbol):
    assert _one(tmp_path, f"See `{symbol}`.\n") == []


@pytest.mark.parametrize(
    ("symbol", "message"),
    [
        ("kern.gone", "`kern.gone`: engine/pipeline/kern.py defines no `gone`"),
        (
            "kern.Resolution.gone",
            "`kern.Resolution.gone`: engine/pipeline/kern.py defines no `Resolution.gone`",
        ),
        ("Resolution.gone", "`Resolution.gone`: class `Resolution` defines no `gone`"),
        ("engine.pipeline.gone", "`engine.pipeline.gone` names no module of the tree"),
        (
            "engine/pipeline/kern.py::gone",
            "`engine/pipeline/kern.py::gone`: engine/pipeline/kern.py defines no `gone`",
        ),
    ],
)
def test_a_symbol_that_is_not_defined_is_reported(tmp_path, symbol, message):
    problems = _one(tmp_path, f"See `{symbol}`.\n")
    assert len(problems) == 1 and problems[0].startswith(f"doc/note.md:1: {message}")


def test_a_held_reference_is_left_alone_in_its_own_file_only(tmp_path, monkeypatch):
    """A reference `HELD_REFERENCES` holds is not reported in the file it names, and is in any other."""
    monkeypatch.setattr(doc_refs, "HELD_REFERENCES", {("doc/held.md", "kern.gone"): "a test's reason"})
    problems = _problems(
        tmp_path, {"doc/held.md": "See `kern.gone`.\n", "doc/other.md": "See `kern.gone`.\n"}
    )
    assert len(problems) == 1 and problems[0].startswith("doc/other.md:1: ")


def test_a_held_path_is_left_alone_in_its_own_file_only(tmp_path, monkeypatch):
    """A path `HELD_REFERENCES` holds is not reported in the file it names, and is in any other."""
    monkeypatch.setattr(doc_refs, "HELD_REFERENCES", {("doc/held.md", "engine/gone.py"): "a test's reason"})
    problems = _problems(
        tmp_path, {"doc/held.md": "See `engine/gone.py`.\n", "doc/other.md": "See `engine/gone.py`.\n"}
    )
    assert len(problems) == 1 and problems[0].startswith("doc/other.md:1: ")


def test_every_held_reference_is_still_in_its_file():
    """Each reference `HELD_REFERENCES` holds is still written in its file, in backticks or, as a string of code or of a workflow, in quotes, so an entry goes once its file is edited to drop the reference."""
    root = Path(__file__).resolve().parents[1]
    for (path, reference), reason in doc_refs.HELD_REFERENCES.items():
        assert reason
        text = (root / path).read_text()
        assert any(f"{mark}{reference}{mark}" in text for mark in "`'\""), (path, reference)


def test_a_docstring_reference_is_checked_like_a_doc(tmp_path):
    problems = _one(tmp_path, '"""Reads `kern.gone`."""\n', name="engine/pipeline/reader.py")
    assert len(problems) == 1 and problems[0].startswith("engine/pipeline/reader.py:1: `kern.gone`")


def test_names_before_in_and_a_file_are_looked_up_in_that_file(tmp_path):
    assert (
        _one(
            tmp_path,
            "`KERN_MAP` in `engine/review/static/keyboard.js`; `kern_plan` in `engine/pipeline/kern.py`\n",
        )
        == []
    )
    problems = _one(tmp_path, "`resolve` and `kern_gone` in `engine/pipeline/kern.py`\n")
    assert [p.split(": ", 1)[1].split(";")[0] for p in problems] == [
        "`kern_gone` is not in engine/pipeline/kern.py"
    ]


def test_a_javascript_template_literal_is_not_prose(tmp_path):
    script = "const a = `${kern.gone}`;\n// See `kern.gone_too`.\n"
    problems = _one(tmp_path, script, name="engine/review/static/view.js")
    assert len(problems) == 1 and problems[0].startswith("engine/review/static/view.js:2: `kern.gone_too`")


# --- Blood


@pytest.mark.parametrize(
    "reference",
    [
        "[`Grain`], [`read_grain()`], [`ROW_CAP`]",
        "[`Grain.starts`], [`Grain.row_at`], [`RowOutcome.Refused`], [`Rows.next_row`]",
        "[`ams_kernel.read_grain`] and `ams_kernel.Grain.outcome`",
        "`Grain.outcome`, `ROW_CAP`, `grain.blood` and `grain.blood::Grain.row_at`",
        "`engine/kernel-blood/grain.blood` and `ROW_CAP` in `grain.blood`",
        '`test "a grain holds its rows"`',
        "`kern.kern_plan`, `Resolution.resolve` and engine/pipeline/kern.py, the Python's",
        "[`std.sys.Host`], `std.os.Errno`, `row.at` and `gone_word`, which nothing here can judge",
    ],
)
def test_a_reference_of_a_blood_comment_that_names_something_resolves(tmp_path, reference):
    text = f"/// See {reference}.\nnamespace ams_kernel\n"
    assert _one(tmp_path, text, name="engine/kernel-blood/reader.blood") == []


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("[`Gone`]", "[`Gone`]: the Blood package ams_kernel defines no `Gone`"),
        ("[`gone_grain()`]", "[`gone_grain`]: the Blood package ams_kernel defines no `gone_grain`"),
        ("[`GONE_CAP`]", "[`GONE_CAP`]: the Blood package ams_kernel defines no `GONE_CAP`"),
        ("[`Grain.gone`]", "[`Grain.gone`]: the Blood package ams_kernel defines no `Grain.gone`"),
        ("[`Prepared.rows`]", "[`Prepared.rows`]: the Blood package ams_kernel defines no `Prepared.rows`"),
        ("`Grain.gone`", "`Grain.gone`: type `Grain` defines no `gone`"),
        ("`RowOutcome.Gone`", "`RowOutcome.Gone`: type `RowOutcome` defines no `Gone`"),
        ("`ams_kernel.gone`", "`ams_kernel.gone`: the Blood package ams_kernel defines no `gone`"),
        ("`grain.blood::gone`", "`grain.blood::gone`: engine/kernel-blood/grain.blood defines no `gone`"),
        ("`gone.blood`", "`gone.blood` is the name of no tracked file"),
        ("engine/kernel-blood/gone.blood", "`engine/kernel-blood/gone.blood` names no tracked file"),
        ("`GONE_CAP`", "`GONE_CAP` occurs in no code"),
        ("`gone` in `grain.blood`", "`gone` is not in engine/kernel-blood/grain.blood"),
        ('`test "a grain is gone"`', '`test "a grain is gone"` names no test of a Blood package'),
        ("`kern.gone`", "`kern.gone`: engine/pipeline/kern.py defines no `gone`"),
        ("`make gone`", "`make gone` names no target of the Makefile"),
    ],
)
def test_a_stale_reference_of_a_blood_comment_is_reported(tmp_path, reference, message):
    text = f"namespace ams_kernel\n\npub const ONE: u64 = 1  // See {reference}.\n"
    problems = _one(tmp_path, text, name="engine/kernel-blood/reader.blood")
    assert len(problems) == 1 and problems[0].startswith(f"engine/kernel-blood/reader.blood:3: {message}")


def test_text_inside_a_blood_string_is_not_read(tmp_path):
    """Neither what a string of any form holds nor what follows a `//` inside it is a comment, and the line numbers after a string of several lines still hold."""
    text = r'''namespace ams_kernel
priv const PLAIN: str = "\" // `Grain.gone` // `kern.gone`"
priv const OPEN: str = """
    // `engine/pipeline/gone.py`
    """
priv const RAW: str = r#"
// "quoted" `kern.gone`
"#
priv fn told(n: u64) -> str { "$$${n} ${if n == 0 { "// `kern.gone`" } else { "}" }} // `kern.gone`" }
priv fn quote(c: u32) -> bool { c == '"' || c == '\'' }  // `kern.gone_too`
pub fn code() -> u64 { kern.gone }
'''
    problems = _one(tmp_path, text, name="engine/kernel-blood/reader.blood")
    assert len(problems) == 1
    assert problems[0].startswith("engine/kernel-blood/reader.blood:10: `kern.gone_too`")


def test_a_blood_link_names_a_definition_of_its_own_package(tmp_path):
    """A link to another package's definition needs its namespace, so an unqualified one is reported."""
    text = "// [`ams_kernel.read_grain`], then [`read_grain`].\nnamespace ams_sweep\n"
    problems = _one(tmp_path, text, name="engine/sweep-blood/reader.blood")
    assert [p.split(": ", 1)[1].split(";")[0] for p in problems] == [
        "[`read_grain`]: the Blood package ams_sweep defines no `read_grain`"
    ]


@pytest.mark.parametrize("name", ["doc/note.md", "engine/tools/tool.py"])
def test_blood_definitions_are_checked_from_every_scanned_file(tmp_path, name):
    good = (
        "`Grain.row_at` `ams_kernel.ROW_CAP` `ROW_CAP` `grain.blood` `engine/kernel-blood/grain.blood::Grain`"
    )
    bad = "`Grain.gone` `ams_kernel.GONE` `gone.blood` `engine/kernel-blood/grain.blood::Gone`"
    assert _one(tmp_path / "good", f"# {good}\n", name=name) == []
    assert len(_one(tmp_path / "bad", f"# {bad}\n", name=name)) == 4


def test_a_type_both_languages_declare_is_reported_only_when_neither_has_the_member(tmp_path):
    """`Shared` is a Python class and a Blood type here."""
    files = {
        "engine/pipeline/shared.py": "class Shared:\n    of_python = 1\n",
        "engine/kernel-blood/shared.blood": "namespace ams_kernel\n\npub struct Shared { of_blood: u32 }\n",
    }
    note = "`Shared.of_python` `Shared.of_blood` `Shared.of_none`\n"
    problems = _problems(tmp_path, {**files, "doc/note.md": note})
    assert [p.split(";")[0] for p in problems] == [
        "doc/note.md:1: `Shared.of_none`: type `Shared` defines no `of_none`"
    ]


def test_a_blood_comment_s_type_is_its_own_package_s(tmp_path):
    """A member that only a Python class or another package's type of the same name has does not excuse a comment of the package that declares the type."""
    files = {
        "engine/pipeline/shared.py": "class Shared:\n    of_python = 1\n",
        "engine/sweep-blood/shared.blood": "namespace ams_sweep\n\npub struct Shared { of_sweep: u32 }\n",
        "engine/kernel-blood/shared.blood": "// `Shared.of_blood` `Shared.of_python` `Shared.of_sweep`\nnamespace ams_kernel\n\npub struct Shared { of_blood: u32 }\n",
        "engine/build-blood/note.blood": "// `Shared.of_python` `Shared.of_sweep`\nnamespace ams_build\n",
    }
    assert [p.split(";")[0] for p in _problems(tmp_path, files)] == [
        f"engine/kernel-blood/shared.blood:1: `Shared.{name}`: type `Shared` defines no `{name}` in this Blood package"
        for name in ("of_python", "of_sweep")
    ]


def test_a_local_name_in_a_blood_method_is_no_member(tmp_path):
    """The body of an impl's function holds no members, a comparison or a shift in it included."""
    text = """namespace ams_kernel

impl Word for Grain {
    fn word(v: Map<str, Vec<u32>>) -> u64 {
        let local = 1 << 3
        if local < 4 {
            let deeper = local
        }
        local
    }
    fn after(v: Self) -> u64 { 0 }
}

// `Grain.word` `Grain.after` `Grain.local` `Grain.deeper`
"""
    problems = _one(tmp_path, text, name="engine/kernel-blood/words.blood")
    assert [p.split(": ")[1] for p in problems] == ["`Grain.local`", "`Grain.deeper`"]


# --- names and make targets


def test_an_exempt_list_entry_no_reference_uses_is_reported(tmp_path, monkeypatch):
    """A run over every file reports each `UNTRACKED_PATHS` and `EXTERNAL_NAMES` entry that no reference used, and not one that a reference did; a run over some of the files reports none."""
    monkeypatch.setattr(
        doc_refs,
        "UNTRACKED_PATHS",
        {"engine/old.yaml": "a test's reason", "doc/gone.html": "a test's reason"},
    )
    monkeypatch.setattr(
        doc_refs, "EXTERNAL_NAMES", {"USED_MACRO": "a test's reason", "GONE_MACRO": "a test's reason"}
    )
    files = {"doc/note.md": "The old font read `engine/old.yaml` and `USED_MACRO`.\n"}
    report = _check(tmp_path, files)
    assert report.problems == []
    assert [problem.message for problem in report.unused] == [
        "the UNTRACKED_PATHS entry `doc/gone.html` exempts no reference; drop the entry",
        "the EXTERNAL_NAMES entry `GONE_MACRO` exempts no reference; drop the entry",
    ]
    assert {problem.path for problem in report.unused} == {"engine/tools/doc_refs.py"}
    assert doc_refs.check(tmp_path, [*CODE, *files], scan=["doc/note.md"]).unused == []


def test_a_bare_file_name_uses_the_untracked_path_it_names(tmp_path, monkeypatch):
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {"doc/gone.html": "a test's reason"})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {})
    report = _check(tmp_path, {"doc/note.md": "gone.html's checker\n"})
    assert report.problems == [] and report.unused == []


def test_this_modules_own_spelling_of_an_entry_is_no_use_of_it(tmp_path, monkeypatch):
    """The exempt lists in engine/tools/doc_refs.py spell each path they hold, which does not count as a reference to it."""
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {"engine/old.yaml": "a test's reason"})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {})
    files = {"engine/tools/doc_refs.py": 'UNTRACKED_PATHS = {"engine/old.yaml": "a reason"}\n'}
    assert [problem.message.split(";")[0] for problem in _check(tmp_path, files).unused] == [
        "the UNTRACKED_PATHS entry `engine/old.yaml` exempts no reference"
    ]


def test_a_backticked_constant_must_occur_in_code(tmp_path):
    assert _one(tmp_path, "`LIMIT_BYTES` and `XPC_SERVICE_NAME` and `make doc-refs`\n") == []
    problems = _one(tmp_path, "`GONE_BYTES` and `_gone_helper()`\n")
    assert [p.split(": ", 1)[1].split(" occurs")[0] for p in problems] == ["`GONE_BYTES`", "`_gone_helper`"]


def test_a_name_only_prose_mentions_is_reported_even_in_a_docstring(tmp_path):
    problems = _one(tmp_path, '"""Sized by `GONE_BYTES`."""\n', name="engine/tools/sizer.py")
    assert len(problems) == 1 and problems[0].startswith(
        "engine/tools/sizer.py:1: `GONE_BYTES` occurs in no code"
    )


def test_a_make_target_must_exist(tmp_path):
    assert _one(tmp_path, "Run `make test` or `make -n test`, and `make FORCE=1 test`.\n") == []
    assert [p.split(": ", 1)[1].split(";")[0] for p in _one(tmp_path, "Run `make lint`.\n")] == [
        "`make lint` names no target of the Makefile"
    ]


# --- the command


def test_the_command_prints_each_problem_and_fails(tmp_path, monkeypatch, capsys):
    files = {**CODE, "doc/note.md": "See `engine/pipeline/gone.py` and §99.\n"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(doc_refs, "ROOT", tmp_path)
    monkeypatch.setattr(doc_refs, "tracked_files", lambda root: list(files))
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {})
    assert doc_refs.main(["--unchecked"]) == 1
    out, err = capsys.readouterr()
    assert out.splitlines()[0].startswith("doc/note.md:1: `engine/pipeline/gone.py` names no tracked file")
    assert (
        out.splitlines()[-1] == "doc/note.md:1: `§99` names no doc (checked only against every numbered doc)"
    )
    assert "references checked (path " in err and "; 2 broken; 0 exempt-list entries unused;" in err


def test_the_command_prints_each_unused_exempt_list_entry_and_fails(tmp_path, monkeypatch, capsys):
    for name, text in CODE.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(doc_refs, "ROOT", tmp_path)
    monkeypatch.setattr(doc_refs, "tracked_files", lambda root: list(CODE))
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {"GONE_MACRO": "a test's reason"})
    assert doc_refs.main([]) == 1
    out, err = capsys.readouterr()
    assert out.splitlines() == [
        "engine/tools/doc_refs.py:{}: the EXTERNAL_NAMES entry `GONE_MACRO` exempts no reference; drop the entry".format(
            next(
                n
                for n, line in enumerate(Path(doc_refs.__file__).read_text().split("\n"), 1)
                if line.startswith("EXTERNAL_NAMES:")
            )
        )
    ]
    assert "; 0 broken; 1 exempt-list entries unused;" in err


def test_the_command_passes_a_clean_tree(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(doc_refs, "UNTRACKED_PATHS", {})
    monkeypatch.setattr(doc_refs, "EXTERNAL_NAMES", {})
    for name, text in CODE.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    monkeypatch.setattr(doc_refs, "ROOT", tmp_path)
    monkeypatch.setattr(doc_refs, "tracked_files", lambda root: list(CODE))
    assert doc_refs.main([]) == 0
    assert capsys.readouterr().out == ""
