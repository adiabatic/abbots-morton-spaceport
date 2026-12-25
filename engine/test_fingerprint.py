"""Tests for engine/pipeline/fingerprint.py: the streamed file digest and the sweep that checks no engine/ module hashes a file read whole, the path hashes (content sensitivity, order independence, missing files), the Stage A record, the prose-insensitive rune, allow-list, code, lock, and font digests, and the gate closures that hash code raw.

`file_sha256` streams a file so that hashing it never holds the whole file in memory. That helps only if every hash in engine/ goes through it, so the read-whole sweep checks this in code; a list of callers in a docstring would go stale unnoticed. Modules that cannot import fingerprint copy the streamed read inline, and a test here checks that each copy returns the same value as `file_sha256`.
"""

import ast
import hashlib
import json
import re
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path

import pytest
import yaml

from engine.pipeline import fingerprint, row_delta, spec_exec, spec_load
from engine.tools import artifact_cycle

REPO_ROOT = Path(__file__).resolve().parent.parent


def _rust_schema_keywords() -> tuple[set[str], set[str]]:
    """The keywords the crate's schema check evaluates (`KEYWORDS` in `engine/spec-rs/src/schema.rs`) and those it reads past (`IGNORED`)."""
    text = (REPO_ROOT / "engine" / "spec-rs" / "src" / "schema.rs").read_text()

    def listed(name: str) -> set[str]:
        match = re.search(rf"const {name}: &\[&str\] = &\[(.*?)\];", text, re.S)
        assert match is not None, name
        return set(re.findall(r'"([^"]*)"', match.group(1)))

    return listed("KEYWORDS"), listed("IGNORED")


def _blood_schema_keywords() -> tuple[set[str], set[str]]:
    """The keywords the package's schema check evaluates and those it reads past, by the arms of `keyword_of` in `engine/spec-blood/schema.blood`."""
    text = (REPO_ROOT / "engine" / "spec-blood" / "schema.blood").read_text()
    body = re.search(r"^priv fn keyword_of\(.*?^}$", text, re.S | re.M)
    assert body is not None
    arms = re.findall(r'^ +("[^=]*") => \.(\w+),$', body[0], re.M)
    assert len(arms) + 1 == body[0].count("=>") and "_ => .Unknown," in body[0]
    evaluated: set[str] = set()
    ignored: set[str] = set()
    for names, keyword in arms:
        (ignored if keyword == "Ignored" else evaluated).update(
            name.replace("$$", "$") for name in re.findall(r'"([^"]*)"', names)
        )
    return evaluated, ignored


# Each language's reader of the spec loader's schema check, the authority on which schema keywords it evaluates and which it reads past, with the file that tests it and the names of the tests there that annotations change no check and that the keywords of `EVALUATED` change one.
SCHEMA_CHECKS = {
    "rust": (
        _rust_schema_keywords,
        "engine/spec-rs/src/schema.rs",
        ("fn annotations_change_no_check()", "fn an_evaluated_keyword_changes_the_check()"),
    ),
    "blood": (
        _blood_schema_keywords,
        "engine/spec-blood/schema_tests.blood",
        ('test "annotations change no check"', 'test "combinators and siblings apply standard validation"'),
    ),
}


def _fresh_read(text: str) -> list:
    """`text`'s documents as the spec loader's YAML reader reads them in a process of its own, past `spec_load.read_yaml`'s keeping."""
    spec_exec.ensure_built()
    answer = spec_exec.run(["read-yaml"], stdin=json.dumps([text]).encode())
    return json.loads(answer.stdout)["texts"][0]["documents"]


def _fake_repo(tmp_path):
    root = tmp_path / "repo"
    (root / "glyph_data" / "runes").mkdir(parents=True)
    (root / "engine" / "schema").mkdir(parents=True)
    (root / "engine" / "pipeline").mkdir(parents=True)
    (root / "engine" / "kernel-rs" / "src").mkdir(parents=True)
    (root / "engine" / "review" / "static").mkdir(parents=True)
    (root / "engine" / "out").mkdir(parents=True)
    (root / "site").mkdir(parents=True)
    (root / "tools").mkdir(parents=True)
    (root / "glyph_data" / "runes" / "qsPea.yaml").write_text("family: qsPea\n")
    (root / "glyph_data" / "runes" / "qsBay.yaml").write_text("family: qsBay\n")
    (root / "glyph_data" / "punctuation.yaml").write_text("dots: []\n")
    (root / "glyph_data" / "script.yaml").write_text("alphabet: []\n")
    (root / "engine" / "schema" / "rune.schema.json").write_text("{}\n")
    (root / "engine" / "contact-allow.yaml").write_text("[]\n")
    (root / "engine" / "pipeline" / "table.py").write_text("TABLE = 1\n")
    (root / "engine" / "pipeline" / "conform.py").write_text("CONFORM = 1\n")
    (root / "engine" / "kernel-rs" / "Cargo.toml").write_text("[package]\nname = 'kernel'\n")
    (root / "engine" / "kernel-rs" / "Cargo.lock").write_text("lock\n")
    (root / "engine" / "kernel-rs" / "src" / "guard.rs").write_text("const GUARD: bool = true;\n")
    (root / "engine" / "review" / "build.py").write_text("BUILD = 1\n")
    (root / "engine" / "sweep-rs" / "src").mkdir(parents=True)
    (root / "engine" / "sweep-rs" / "Cargo.toml").write_text("[package]\nname = 'ams-sweep'\n")
    (root / "engine" / "sweep-rs" / "Cargo.lock").write_text("sweep lock\n")
    (root / "engine" / "sweep-rs" / "build.rs").write_text("fn main() {}\n")
    (root / "engine" / "sweep-rs" / "src" / "review_scan.rs").write_text(
        "// The scan.\nconst CHUNK: usize = 2048;\n"
    )
    (root / "engine" / "sweep-rs" / "src" / "pin_check.rs").write_text("const TRAITS: usize = 2;\n")
    (root / "engine" / "tools").mkdir(parents=True, exist_ok=True)
    (root / "engine" / "tools" / "sweep_binary.py").write_text("BINARY = 1\n")
    (root / "engine" / "tools" / "pins_exec.py").write_text("PINS = 1\n")
    (root / "uv.lock").write_text(
        '[[package]]\nname = "uharfbuzz"\nversion = "0.1.0"\nsdist = { url = "https://example.invalid/u.tar.gz", hash = "sha256:aa" }\n'
    )
    (root / "engine" / "review" / "serve.py").write_text("SERVE = 1\n")
    (root / "engine" / "review" / "static" / "app.js").write_text("export const app = 1;\n")
    (root / "engine" / "build-rs" / "src").mkdir(parents=True, exist_ok=True)
    (root / "engine" / "build-rs" / "src" / "assembly.rs").write_text("const ASSEMBLY: u8 = 1;\n")
    (root / "engine" / "pipeline" / "compile_exec.py").write_text("COMPILE_EXEC = 1\n")
    (root / "site" / "AbbotsMortonSpaceportSansSenior-Regular.otf").write_bytes(b"senior-font")
    (root / "site" / "AbbotsMortonSpaceportSansJunior-Regular.otf").write_bytes(b"junior-font")
    return root


# Every component a tree's sources give without a build or a snapshot: the Stage A record's, and the table-diff corpus's `review_code`, `static` and `font_inputs`.
COMPONENTS = (*fingerprint.STAGE_A_COMPONENTS, "review_code", "static", "font_inputs")


def _components(root: Path) -> dict:
    return {
        **fingerprint.stage_a(root),
        "review_code": fingerprint.review_code_value(root),
        "static": fingerprint.hash_paths(root, fingerprint.static_paths(root)),
        "font_inputs": fingerprint.font_inputs_value(root),
    }


def test_file_sha256_matches_the_read_whole_digest(tmp_path):
    payloads = {
        "empty.bin": b"",
        "small.yaml": b"family: qsPea\n",
        "multi-chunk.bin": bytes(range(256)) * 8192,
    }
    for name, payload in payloads.items():
        path = tmp_path / name
        path.write_bytes(payload)
        assert fingerprint.file_sha256(path) == hashlib.sha256(payload).hexdigest()


READ_WHOLE_EXEMPT = {
    "engine/pipeline/fingerprint.py": frozenset({"code_file_digest"}),
    "engine/tools/lock_digest.py": frozenset({"lock_digest"}),
}
"""The functions the sweep lets read a file whole, by module: `code_file_digest` projects a source file before hashing it, and its dispatch on the suffix before the file is opened bounds what it reads to the `.py` and `.rs` sources, none of them large; `lock_digest` projects the lock's text, and the lock is tens of kilobytes."""


def _read_whole_hashes(path, exempt_functions=frozenset()):
    """Return the line of every `hashlib.<algo>(...)` call in a module whose arguments contain a `.read_bytes()` call, however it is wrapped, outside the functions named in `exempt_functions`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    exempt_spans = [
        (node.lineno, node.end_lineno or node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name in exempt_functions
    ]
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "hashlib"
        ):
            continue
        if any(start <= node.lineno <= end for start, end in exempt_spans):
            continue
        reads_whole = any(
            isinstance(inner, ast.Call)
            and isinstance(inner.func, ast.Attribute)
            and inner.func.attr == "read_bytes"
            for argument in node.args
            for inner in ast.walk(argument)
        )
        if reads_whole:
            found.append(node.lineno)
    return found


def test_the_read_whole_sweep_sees_a_wrapped_read(tmp_path):
    module = tmp_path / "module.py"
    module.write_text(
        "import hashlib\n"
        "def direct(path):\n"
        "    return hashlib.sha256(path.read_bytes()).hexdigest()\n"
        "def wrapped(path):\n"
        "    return hashlib.sha256(project(path.read_bytes()).encode()).hexdigest()\n"
        "def streamed(path):\n"
        "    return hashlib.sha256(b'').hexdigest()\n",
        encoding="utf-8",
    )
    assert _read_whole_hashes(module) == [3, 5]
    assert _read_whole_hashes(module, frozenset({"wrapped"})) == [3]


def test_no_engine_module_hashes_a_file_it_read_whole():
    closure = artifact_cycle.engine_gate_closure_files(REPO_ROOT)
    assert (
        closure is not None
    ), "the engine suite's closure needs git, and without it there is nothing to sweep"
    modules = [
        rel
        for rel in closure
        if rel.endswith(".py") and rel.startswith("engine/") and not Path(rel).name.startswith("test_")
    ]
    assert "engine/pipeline/fingerprint.py" in modules, "the sweep reached nothing; the closure moved"
    offenders = sorted(
        f"{rel}:{line}"
        for rel in modules
        for line in _read_whole_hashes(REPO_ROOT / rel, READ_WHOLE_EXEMPT.get(rel, frozenset()))
    )
    assert offenders == [], (
        "these hash a file they read whole, which costs its size in resident memory; call "
        f"fingerprint.file_sha256 instead, or name the function in READ_WHOLE_EXEMPT with its bound: {', '.join(offenders)}"
    )


def test_the_inline_streamed_reads_answer_what_the_helper_does(tmp_path):
    sample = tmp_path / "sample.otf"
    sample.write_bytes(bytes(range(256)) * 4096)
    expected = fingerprint.file_sha256(sample)
    assert artifact_cycle._sha256_path(sample) == expected
    assert row_delta.file_sha256(sample) == expected


def test_hash_paths_is_content_sensitive_and_stable(tmp_path):
    root = _fake_repo(tmp_path)
    before = fingerprint.hash_paths(root, fingerprint.data_paths(root))
    assert before == fingerprint.hash_paths(root, fingerprint.data_paths(root))
    (root / "glyph_data" / "runes" / "qsPea.yaml").write_text("family: qsPea\nedited: true\n")
    assert fingerprint.hash_paths(root, fingerprint.data_paths(root)) != before


def test_hash_paths_ignores_argument_order(tmp_path):
    root = _fake_repo(tmp_path)
    paths = fingerprint.data_paths(root)
    assert fingerprint.hash_paths(root, paths) == fingerprint.hash_paths(root, list(reversed(paths)))


def test_hash_paths_skips_missing_files(tmp_path):
    root = _fake_repo(tmp_path)
    paths = fingerprint.data_paths(root)
    with_ghost = paths + [root / "glyph_data" / "runes" / "qsGhost.yaml"]
    assert fingerprint.hash_paths(root, with_ghost) == fingerprint.hash_paths(root, paths)


def test_review_code_excludes_the_non_build_modules(tmp_path):
    """The modules in `REVIEW_NON_BUILD_MODULES` never run in the corpus build, so editing one must not change `review_code`."""
    root = _fake_repo(tmp_path)
    for name in sorted(fingerprint.REVIEW_NON_BUILD_MODULES):
        assert root / "engine" / "review" / name not in fingerprint.review_code_paths(root)
    before = fingerprint.review_code_value(root)
    for name in sorted(fingerprint.REVIEW_NON_BUILD_MODULES):
        (root / "engine" / "review" / name).write_text(f"# edited {name}\n")
    assert fingerprint.review_code_value(root) == before


def test_review_code_covers_the_sweep_crate_the_leaf_and_the_harfbuzz_pin(tmp_path):
    """The corpus is built in the sweep binary, so `review_code` moves with an edit to the crate's code, its manifest, lock or build script, the build-and-spawn leaf, and the HarfBuzz the lock pins: a whole-line comment in a crate source is prose, and the kernel crate the binary links moves `pipeline_code`, which the tables' stamp, the corpus's `tables` component, carries. The pin gate checks the pins in the same crate, so an edit to one of the checker's files there (`fingerprint.PIN_CHECKER_FILES`: the manifest, lock and build script among them) moves `pipeline_code` as well, while an edit to the scan's source moves `review_code` alone."""
    assert {
        REPO_ROOT / "engine" / "sweep-rs" / name for name in ("Cargo.toml", "Cargo.lock", "build.rs")
    } | set((REPO_ROOT / "engine" / "sweep-rs" / "src").rglob("*.rs")) | {
        REPO_ROOT / relative for relative in fingerprint.REVIEW_TOOL_MODULES
    } <= set(
        fingerprint.review_code_paths(REPO_ROOT)
    )
    root = _fake_repo(tmp_path)
    scan = root / "engine" / "sweep-rs" / "src" / "review_scan.rs"
    values = [_components(root)]

    def moved_only(*moved: str) -> None:
        after = _components(root)
        assert all(after[key] != values[-1][key] for key in moved)
        assert {key: after[key] for key in COMPONENTS if key not in moved} == {
            key: values[-1][key] for key in COMPONENTS if key not in moved
        }
        values.append(after)

    scan.write_text("// The scan, reworded.\nconst CHUNK: usize = 2048;\n")
    assert _components(root) == values[-1]
    scan.write_text("// The scan, reworded.\nconst CHUNK: usize = 1024;\n")
    moved_only("review_code")
    (root / "engine" / "sweep-rs" / "src" / "pin_check.rs").write_text("const TRAITS: usize = 3;\n")
    moved_only("review_code", "pipeline_code")
    for name in ("Cargo.toml", "Cargo.lock", "build.rs"):
        path = root / "engine" / "sweep-rs" / name
        path.write_text(path.read_text() + "\n# edited\n")
        moved_only("review_code", "pipeline_code")
    (root / "engine" / "tools" / "sweep_binary.py").write_text("BINARY = 2\n")
    moved_only("review_code")
    lock = root / "uv.lock"
    lock.write_text(lock.read_text().replace('version = "0.1.0"', 'version = "0.2.0"'))
    assert _components(root)["review_code"] != values[-1]["review_code"]
    values.append(_components(root))
    (root / "engine" / "kernel-rs" / "src" / "guard.rs").write_text("const GUARD: bool = false;\n")
    assert _components(root)["review_code"] == values[-1]["review_code"]
    lock.unlink()
    assert fingerprint.harfbuzz_pin_line(root) == "uharfbuzz\tunpinned"


def test_stage_a_round_trip(tmp_path):
    root = _fake_repo(tmp_path)
    out_dir = root / "engine" / "out" / "build"
    out_dir.mkdir(parents=True)
    record = fingerprint.write_stage_a(out_dir, fingerprint.stage_a(root))
    assert record["format"] == fingerprint.FORMAT
    values = fingerprint.read_stage_a(out_dir)
    assert values == {key: record[key] for key in fingerprint.STAGE_A_COMPONENTS}


def test_read_stage_a_tolerates_missing_and_malformed(tmp_path):
    assert fingerprint.read_stage_a(tmp_path / "nowhere") is None
    (tmp_path / fingerprint.STAGE_A_FILENAME).write_text("not json")
    assert fingerprint.read_stage_a(tmp_path) is None
    (tmp_path / fingerprint.STAGE_A_FILENAME).write_text(json.dumps({"data": "x"}))
    assert fingerprint.read_stage_a(tmp_path) is None


def test_compute_all_covers_every_component_and_isolates_edits(tmp_path):
    root = _fake_repo(tmp_path)
    before = _components(root)
    assert set(before) == set(COMPONENTS)
    assert all(isinstance(value, str) for value in before.values())
    (root / "glyph_data" / "runes" / "qsBay.yaml").write_text("family: qsBay\nedited: true\n")
    after = _components(root)
    assert after["data"] != before["data"]
    assert {key: after[key] for key in COMPONENTS if key != "data"} == {
        key: before[key] for key in COMPONENTS if key != "data"
    }


def test_data_lines_carry_one_label_per_file_and_hash_to_data_value(tmp_path):
    root = _fake_repo(tmp_path)
    lines = fingerprint.data_lines(root)
    labels = [line.split("\t", 1)[0] for line in lines]
    assert "glyph_data/runes/qsPea.yaml" in labels
    assert len(labels) == len(set(labels))
    assert fingerprint.data_value(root) == hashlib.sha256("\n".join(lines).encode()).hexdigest()


ALLOW_LIST = textwrap.dedent("""\
    # Reviewed accepted signatures for the off-anchor-contact gate.
    - signature: contact:qsOy.sole.ex-y0:qsIt.sole.en-y0:y1
      why: the off-junction contact the old font already draws on a join it also makes
    """)


def _allow_after(root, text):
    (root / fingerprint.CONTACT_ALLOW_LABEL).write_text(text)
    return (
        fingerprint.data_value(root),
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    )


def test_blessing_a_contact_signature_moves_the_run_key_alone(tmp_path):
    """The contact allow-list is in no fingerprint component and only in the run_build skip key. The defect gate is its only reader, so a signature change must re-run that gate and move no key built from `data_paths`."""
    root = _fake_repo(tmp_path)
    before = _allow_after(root, ALLOW_LIST)
    assert root / fingerprint.CONTACT_ALLOW_LABEL not in fingerprint.data_paths(root)
    assert fingerprint.CONTACT_ALLOW_LABEL not in {
        line.split("\t", 1)[0] for line in fingerprint.data_lines(root)
    }
    after = _allow_after(root, ALLOW_LIST.replace(":y1", ":y2"))
    assert after[:2] == before[:2]
    assert after[2] != before[2]


def test_wording_a_bless_or_reformatting_the_allow_list_moves_nothing(tmp_path):
    """An allow-list entry's `why` reaches no gate, so rewording it moves none of the keys. The digest is taken over the parsed document, so adding a comment or a blank line moves none of them either."""
    root = _fake_repo(tmp_path)
    before = _allow_after(root, ALLOW_LIST)
    assert _allow_after(root, ALLOW_LIST.replace("already draws on", "has always drawn on")) == before
    assert _allow_after(root, ALLOW_LIST.replace("gate.\n", "gate.\n# and a second line.\n")) == before
    assert _allow_after(root, ALLOW_LIST.replace("- signature:", "\n- signature:")) == before


def test_contact_allow_digest_ignores_prose_and_falls_back_to_bytes(tmp_path):
    """A signature change moves the digest and a `why` change does not. A malformed allow-list digests to its raw bytes, so two different broken drafts get different values; `defects.run_gates` rejects either one."""
    path = tmp_path / "contact-allow.yaml"
    path.write_text(ALLOW_LIST)
    parsed = fingerprint.contact_allow_digest(path)
    path.write_text(ALLOW_LIST.replace("already draws on", "has always drawn on"))
    assert fingerprint.contact_allow_digest(path) == parsed
    path.write_text(ALLOW_LIST.replace(":y1", ":y2"))
    assert fingerprint.contact_allow_digest(path) != parsed
    broken = "- signature: [unclosed\n"
    path.write_text(broken)
    broken_digest = fingerprint.contact_allow_digest(path)
    assert broken_digest == hashlib.sha256(broken.encode()).hexdigest()
    path.write_text("- signature: [unclosed again\n")
    assert fingerprint.contact_allow_digest(path) not in (parsed, broken_digest)


def test_the_tables_stamp_still_tracks_the_runes_and_the_pipeline_code(tmp_path):
    root = _fake_repo(tmp_path)
    before = fingerprint.tables_value(root)
    (root / "glyph_data" / "runes" / "qsPea.yaml").write_text("family: qsPea\nedited: true\n")
    moved_rune = fingerprint.tables_value(root)
    assert moved_rune != before
    (root / "glyph_data" / "script.yaml").write_text("alphabet: [edited]\n")
    moved_data = fingerprint.tables_value(root)
    assert moved_data != moved_rune
    (root / "engine" / "pipeline" / "table.py").write_text("TABLE = 2\n")
    moved_code = fingerprint.tables_value(root)
    assert moved_code != moved_data
    (root / "engine" / "kernel-rs" / "src" / "guard.rs").write_text("const GUARD: bool = false;\n")
    assert fingerprint.tables_value(root) != moved_code


KERNED_RUNE = textwrap.dedent("""\
    rune: qsPea
    stances: {}
    kern:
    - {right: {family: qsBay}, by: -2}
    """)


def test_a_kern_edit_moves_only_the_rune_s_kern_line_and_the_suite_closure(tmp_path):
    """A rune's `kern:` block reaches no table or settlement, so `rune_file_digest` leaves it out and every key built from it stays put: the tables' stamp, the `data` component and Stage A. It reaches the run_build skip key through the rune's kern line alone (`kern_lines`), which is the one label that moves, so the cycle reads the edit as a kern-only rebuild (`artifact_cycle.kern_only_rebuild`). The engine suite's closure hashes the whole document (`rune_document_digest`). Rewording a kern record's `why` moves nothing."""
    root = _fake_repo(tmp_path)
    rune = root / "glyph_data" / "runes" / "qsPea.yaml"
    rune.write_text(KERNED_RUNE)

    def keys():
        return (
            fingerprint.tables_value(root),
            fingerprint.data_value(root),
            fingerprint.rune_file_digest(rune),
            artifact_cycle.run_build_skip_fingerprint(root),
            fingerprint.rune_kern_digest(rune),
            fingerprint.rune_document_digest(rune),
        )

    before = keys()
    lines_before = artifact_cycle.run_build_skip_files(root)
    rune.write_text(KERNED_RUNE.replace("by: -2", "by: -1, why: A rationale"))
    edited = keys()
    assert edited[:3] == before[:3]
    assert all(edited[index] != before[index] for index in (3, 4, 5))
    moved = artifact_cycle.moved_input_labels(
        {"files": lines_before}, artifact_cycle.run_build_skip_files(root)
    )
    assert moved == ["glyph_data/runes/qsPea.yaml#kern"]
    assert (
        artifact_cycle.kern_only_rebuild({"files": lines_before}, artifact_cycle.run_build_skip_files(root))
        == moved
    )
    rune.write_text(KERNED_RUNE.replace("by: -2", "by: -1, why: Another rationale"))
    assert keys() == edited
    rune.write_text(KERNED_RUNE.replace("kern:\n- {right: {family: qsBay}, by: -2}\n", ""))
    assert fingerprint.tables_value(root) == before[0] and fingerprint.data_value(root) == before[1]
    rune.write_text(KERNED_RUNE.replace("stances: {}", "stances: {edited: {}}"))
    assert fingerprint.tables_value(root) != before[0]
    assert (
        artifact_cycle.kern_only_rebuild({"files": lines_before}, artifact_cycle.run_build_skip_files(root))
        is None
    )


def test_a_file_is_parsed_once_for_each_content_and_no_projection_changes_the_parse(tmp_path, monkeypatch):
    """`_parsed` keeps each file's parse by content, so a key's two lines for one rune file, and every later key of the process, share it; a file the spec loader reads is parsed by its reader (`spec_load.read_yaml`), and the contact allow-list by PyYAML. Each projection therefore has to leave the document as it found it: after every digest has been taken, the kept parse still equals a fresh one, and the digests come out as they first did. An edit is another content, so it is parsed and its digests move."""
    root = _fake_repo(tmp_path)
    rune = root / "glyph_data" / "runes" / "qsPea.yaml"
    rune.write_text(
        KERNED_RUNE.replace("kern:", "notes: A note.\nductus: {draw: Down.}\nkern:").replace(
            "by: -2", "by: -2, why: A rationale"
        )
    )
    glyphs = root / fingerprint.GLYPH_KERN_PATH
    glyphs.write_text(
        "glyphs:\n  period: {bitmap: ['#'], kern: [{right: {family: qsPea}, by: -1, why: Why.}]}\n"
    )
    allow = root / fingerprint.CONTACT_ALLOW_LABEL
    allow.write_text("- {signature: 'contact:a:b', why: Blessed.}\n")
    loads: list[str] = []
    real_load = fingerprint.yaml.load

    def counting_load(text, Loader):
        loads.append(text)
        return real_load(text, Loader=Loader)

    reads: list[list[str]] = []
    real_read = spec_load.read_yaml

    def counting_read(texts):
        reads.append(list(texts))
        return real_read(texts)

    monkeypatch.setattr(fingerprint.yaml, "load", counting_load)
    monkeypatch.setattr(spec_load, "read_yaml", counting_read)
    fingerprint._parsed.cache_clear()

    def digests():
        return (
            fingerprint.rune_file_digest(rune),
            fingerprint.rune_kern_digest(rune),
            fingerprint.rune_document_digest(rune),
            fingerprint.glyph_file_digest(glyphs),
            fingerprint.glyph_kern_digest(glyphs),
            fingerprint.loader_data_digest(glyphs),
            fingerprint.contact_allow_digest(allow),
        )

    first = digests()
    assert reads == [[rune.read_text()], [glyphs.read_text()]]
    assert loads == [allow.read_text()]
    kept = fingerprint._parsed(rune.read_bytes(), fingerprint._loader_document)
    assert [kept] == _fresh_read(rune.read_text())
    assert fingerprint._parsed(glyphs.read_bytes(), fingerprint._loader_documents) == _fresh_read(
        glyphs.read_text()
    )
    assert fingerprint._parsed(allow.read_bytes(), fingerprint._load_yaml) == real_load(
        allow.read_text(), Loader=fingerprint._SAFE_LOADER
    )
    assert digests() == first
    assert (len(reads), len(loads)) == (2, 1)
    rune.write_text(rune.read_text().replace("by: -2", "by: -1"))
    edited = digests()
    assert (len(reads), len(loads)) == (3, 1)
    assert edited[0] == first[0] and edited[1] != first[1] and edited[3:] == first[3:]
    fingerprint._parsed.cache_clear()


def test_a_font_data_edit_moves_only_its_font_line(tmp_path):
    """The full font compile reads the Latin, Shavian and symbol glyphs, the metadata, the Latin kern rules and the glyph-name map beside the runes (`font_data_paths`). No table depends on them, so an edit to one moves neither the tables' stamp nor any Stage A component, only its own font-data line in the run_build skip key, which the cycle reads as a kern-only rebuild. glyph_data/punctuation.yaml, which holds the angle parentheses, keeps its table-side data line, because the namer dot's glyphs come from it, and has a font-data line for the bitmaps its records share. The registry, glyph_data/script.yaml, which the fake repo holds beside them, is no glyph file and is not in the list."""
    root = _fake_repo(tmp_path)
    latin = root / "glyph_data" / "latin_letters.yaml"
    latin.write_text("glyphs:\n  a: {bitmap: ['#']}\n")
    (root / "postscript_glyph_names.yaml").write_text("a: 0x61\n")

    def keys():
        return (
            fingerprint.tables_value(root),
            fingerprint.stage_a(root),
            artifact_cycle.run_build_skip_files(root),
        )

    before = keys()
    labels = [label for label in before[2] if label.endswith(fingerprint.FONT_LINE_SUFFIX)]
    assert labels == [
        "glyph_data/latin_letters.yaml#font",
        "glyph_data/punctuation.yaml#font",
        "postscript_glyph_names.yaml#font",
    ]
    assert fingerprint.registry_path(root).is_file()
    assert fingerprint.font_data_paths(root) == [
        latin,
        root / "glyph_data" / "punctuation.yaml",
        root / "postscript_glyph_names.yaml",
    ]
    latin.write_text("glyphs:\n  a: {bitmap: ['##']}\n")
    edited = keys()
    assert edited[:2] == before[:2]
    moved = artifact_cycle.moved_input_labels({"files": before[2]}, edited[2])
    assert moved == ["glyph_data/latin_letters.yaml#font"]
    assert artifact_cycle.kern_only_rebuild({"files": before[2]}, edited[2]) == moved


ALIASED_ACCENT = """glyphs:
  grave.prop:
    bitmap: &GRAVE
      - "#"
  uni0300.prop:
    is_mark: true
    bitmap: *GRAVE
    base_y_adjust: {U: -1}
"""


@pytest.mark.parametrize("name", ["punctuation.yaml", "latin_letters.yaml"])
def test_writing_an_aliased_bitmap_out_moves_only_its_font_line(tmp_path, name):
    """The font compile places an accented letter's accent by the combining mark whose bitmap the accent shares through an alias, so writing the alias out changes the font though the file says the same. In whichever glyph file the alias stands, and in glyph_data/punctuation.yaml though its data line cannot see it, the edit moves the file's font-data line and nothing else: no Stage A component, not the tables' stamp, and the cycle plans a recompile of the font over the tables on disk. The corpus's `font_inputs` moves with it. Renaming the anchor, a comment and another spelling of the same rows move nothing."""
    root = _fake_repo(tmp_path)
    path = root / "glyph_data" / name

    def keys(text):
        path.write_text(text)
        return (
            fingerprint.tables_value(root),
            fingerprint.stage_a(root),
            artifact_cycle.run_build_skip_files(root),
            fingerprint.font_inputs_value(root),
        )

    before = keys(ALIASED_ACCENT)
    written_out = keys(ALIASED_ACCENT.replace("*GRAVE", "['#']"))
    assert written_out[:2] == before[:2]
    assert written_out[3] != before[3]
    moved = artifact_cycle.moved_input_labels({"files": before[2]}, written_out[2])
    assert moved == [f"glyph_data/{name}#font"]
    assert artifact_cycle.kern_only_rebuild({"files": before[2]}, written_out[2]) == moved
    assert keys(ALIASED_ACCENT.replace("GRAVE", "ACCENT")) == before
    assert keys("# A comment.\n" + ALIASED_ACCENT.replace('\n      - "#"', " ['#']")) == before


def test_a_font_line_tells_which_document_shares_a_bitmap(tmp_path):
    """A record of a glyph file's later document takes the place of an earlier one's of its name, so of two documents that hold the same records, the font follows the later one's sharing. Two files that say the same, one sharing the bitmap in the first document and the other in the second, have different font-data lines, and nothing else moves between them."""
    root = _fake_repo(tmp_path)
    path = root / "glyph_data" / "numbers.yaml"
    written_out = ALIASED_ACCENT.replace("*GRAVE", "['#']")
    path.write_text(f"{ALIASED_ACCENT}---\n{written_out}")
    before = artifact_cycle.run_build_skip_files(root)
    path.write_text(f"{written_out}---\n{ALIASED_ACCENT}")
    after = artifact_cycle.run_build_skip_files(root)
    assert artifact_cycle.moved_input_labels({"files": before}, after) == ["glyph_data/numbers.yaml#font"]


def test_punctuations_font_line_holds_only_the_shared_bitmaps(tmp_path):
    """What glyph_data/punctuation.yaml says is in its data line, so an edit to it that shares no more and no fewer bitmaps leaves its font-data line where it was."""
    root = _fake_repo(tmp_path)
    path = root / "glyph_data" / "punctuation.yaml"
    path.write_text(ALIASED_ACCENT)
    before = artifact_cycle.run_build_skip_files(root)
    path.write_text(ALIASED_ACCENT.replace("U: -1", "U: -2"))
    after = artifact_cycle.run_build_skip_files(root)
    assert artifact_cycle.moved_input_labels({"files": before}, after) == ["glyph_data/punctuation.yaml"]


@pytest.mark.parametrize(
    ("name", "built", "edited", "refused"),
    [
        ("glyph_data/latin_letters.yaml", "a: 1\n", "a: 2\na: 1\n", True),
        ("glyph_data/latin_letters.yaml", "top_mark_y: 9\n", "top_mark_y: 011\n", True),
        ("glyph_data/latin_letters.yaml", "top_mark_y: 9\n", "top_mark_y: 0b1001\n", False),
        ("glyph_data/latin_letters.yaml", "y: 60\n", "y: 1:0\n", False),
        ("glyph_data/metadata.yaml", "version: 17.100\n", "version: 17.1\n", False),
        ("postscript_glyph_names.yaml", "qsTea: 58962\n", "qsTea: 0xE653\nqsTea: 58962\n", True),
        ("postscript_glyph_names.yaml", "qsTea: 58962\n", "qsTea: 58_962\n", False),
    ],
)
def test_font_data_is_read_as_the_font_compile_reads_it(tmp_path, name, built, edited, refused):
    """A font-data line is taken from what the font compile's YAML reader reads, so a file the compile refuses, or reads as another value, never has the line of the file the font was built from. In each pair here PyYAML reads one value from both spellings. A refused file's line is its raw bytes' digest."""
    root = _fake_repo(tmp_path)
    path = root / name

    def line(text):
        path.write_text(text)
        return artifact_cycle.run_build_skip_files(root)[f"{name}#font"]

    assert yaml.safe_load(built) == yaml.safe_load(edited)
    held = line(built)
    assert line(edited) != held
    assert (line(edited) == hashlib.sha256(edited.encode()).hexdigest()) is refused
    assert line(f"# A comment.\n{built}") == held


def test_a_gate_side_code_edit_moves_the_run_key_but_not_the_tables_stamp(tmp_path):
    """Editing the pin checker the Manual-pin gate runs, one of its sources in the sweep crate or the module that runs and decodes it (engine/tools/pins_exec.py), moves `pipeline_code` and the run_build skip key but not `tables_value`, so `--gates-only` can re-run the gates over the enumeration on disk while a full run still rebuilds everything. `gate_side_paths` is the only subtraction `table_code_paths` makes, so each file is checked by path. conform.py and the kernel crate stay in the tables' stamp."""
    root = _fake_repo(tmp_path)
    checker = [
        root / "engine" / "sweep-rs" / "src" / "pin_check.rs",
        root / "engine" / "tools" / "pins_exec.py",
    ]
    assert root / "engine" / "sweep-rs" / "src" / "review_scan.rs" not in fingerprint.pipeline_code_paths(
        root
    )
    for path in checker:
        assert path not in fingerprint.table_code_paths(root)
        assert path in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "pipeline" / "conform.py" in fingerprint.table_code_paths(root)
    assert root / "engine" / "kernel-rs" / "src" / "guard.rs" in fingerprint.table_code_paths(root)
    before = _code_keyed(root)
    for number, path in enumerate(checker):
        path.write_text(f"{path.read_text()}\nCHANGED = {number}\n")
        after = _code_keyed(root)
        assert after[0] != before[0]
        assert after[1] == before[1]
        assert after[2] != before[2]
        before = after
    (root / "engine" / "pipeline" / "conform.py").write_text("CONFORM = 2\n")
    assert fingerprint.tables_value(root) != before[1]


def test_a_manual_pin_gate_edit_moves_the_run_key_but_not_the_tables_stamp(tmp_path):
    """Editing manual_pins.py, the Manual-pin gate, moves `pipeline_code` and the run_build skip key but not `tables_value`, so the cycle re-runs the gates over the enumeration on disk instead of rebuilding it."""
    root = _fake_repo(tmp_path)
    pins = root / "engine" / "pipeline" / "manual_pins.py"
    pins.write_text("PINS = 1\n")
    before = _code_keyed(root)
    pins.write_text("PINS = 2\n")
    after = _code_keyed(root)
    assert after[0] != before[0]
    assert after[1] == before[1]
    assert after[2] != before[2]


def test_the_spec_crate_is_in_the_tables_stamp_and_out_of_the_table_builds_roster():
    """The spec loader's crate is build-side code: its manifest, lock and sources are in `pipeline_code_paths` and `table_code_paths`, its tests are in neither, and the table build's roster (`run_build.table_build_code_paths`) leaves it out, since it reaches the table build only through the dump, whose digest the table-reuse key holds."""
    from engine.pipeline import run_build

    spec = REPO_ROOT / fingerprint.SPEC_CRATE
    for path in (
        spec / "Cargo.toml",
        spec / "Cargo.lock",
        spec / "src" / "load.rs",
        spec / "src" / "values.rs",
    ):
        assert path in fingerprint.pipeline_code_paths(REPO_ROOT)
        assert path in fingerprint.table_code_paths(REPO_ROOT)
    assert not any(spec / "tests" in path.parents for path in fingerprint.pipeline_code_paths(REPO_ROOT))
    assert not any(spec in path.parents for path in run_build.table_build_code_paths(REPO_ROOT))


def test_rune_digests_key_by_family_name(tmp_path):
    root = _fake_repo(tmp_path)
    digests = fingerprint.rune_digests(root)
    assert set(digests) == {"qsPea", "qsBay"}
    assert digests["qsPea"] == fingerprint.rune_file_digest(root / "glyph_data" / "runes" / "qsPea.yaml")


def test_pipeline_code_covers_the_pin_checker_and_the_kernel_and_isolates_edits(tmp_path):
    root = _fake_repo(tmp_path)
    assert root / "engine" / "tools" / "pins_exec.py" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "sweep-rs" / "Cargo.lock" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "kernel-rs" / "Cargo.toml" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "kernel-rs" / "Cargo.lock" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "kernel-rs" / "src" / "guard.rs" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "build-rs" / "src" / "assembly.rs" in fingerprint.pipeline_code_paths(root)
    assert root / "engine" / "pipeline" / "compile_exec.py" in fingerprint.pipeline_code_paths(root)
    before = _components(root)
    (root / "engine" / "tools" / "pins_exec.py").write_text("PINS = 2\n")
    after = _components(root)
    assert after["pipeline_code"] != before["pipeline_code"]
    assert {key: after[key] for key in COMPONENTS if key != "pipeline_code"} == {
        key: before[key] for key in COMPONENTS if key != "pipeline_code"
    }
    (root / "engine" / "kernel-rs" / "src" / "guard.rs").write_text("const GUARD: bool = false;\n")
    after_kernel = _components(root)
    assert after_kernel["pipeline_code"] != after["pipeline_code"]
    assert {key: after_kernel[key] for key in COMPONENTS if key != "pipeline_code"} == {
        key: after[key] for key in COMPONENTS if key != "pipeline_code"
    }


def test_a_font_compile_edit_moves_the_run_key_and_the_tables_stamp(tmp_path):
    """The build crate's compile (engine/build-rs/src/compile.rs) assembles the glyph records into Senior-Regular.otf (engine/build-rs/src/assembly.rs), and engine/pipeline/compile_exec.py writes its requests, so an edit to either changes the fonts. It must move `pipeline_code` (and with it the Stage A record), the run_build skip key, and `tables_value` (and with it the conform sweep's check and the review corpus's `tables` component)."""
    root = _fake_repo(tmp_path)
    for path in (
        root / "engine" / "build-rs" / "src" / "assembly.rs",
        root / "engine" / "pipeline" / "compile_exec.py",
    ):
        assert path in fingerprint.pipeline_code_paths(root)
        assert path in fingerprint.table_code_paths(root)
    before = _components(root)
    before_tables = fingerprint.tables_value(root)
    before_run = artifact_cycle.run_build_skip_fingerprint(root)
    (root / "engine" / "build-rs" / "src" / "assembly.rs").write_text("const ASSEMBLY: u8 = 2;\n")
    after = _components(root)
    moved = ("pipeline_code",)
    assert all(after[key] != before[key] for key in moved)
    assert {key: after[key] for key in COMPONENTS if key not in moved} == {
        key: before[key] for key in COMPONENTS if key not in moved
    }
    assert fingerprint.tables_value(root) != before_tables
    assert artifact_cycle.run_build_skip_fingerprint(root) != before_run


PROSE_RUNE = textwrap.dedent("""\
    rune: qsPea
    codepoint: 0xE650
    ductus:
      sole: |
        A deep stroke, drawn downward.
    notes: |
      Cannot join at the x-height twice.
    stances:
      sole:
        motion: sole
        bitmap: ["#", "#"]
        surface:
          unlocks:
          - {feature: ss03, why: original unlock rationale}
    policy:
      refuse:
      - {exit: baseline, why: two verticals render thick}
      prefer:
      - {stance: sole, why: nicer to write}
    """)


def _data_after(root, text):
    (root / "glyph_data" / "runes" / "qsPea.yaml").write_text(text)
    return fingerprint.data_value(root)


def test_data_value_ignores_comments_and_formatting(tmp_path):
    root = _fake_repo(tmp_path)
    before = _data_after(root, PROSE_RUNE)
    assert _data_after(root, PROSE_RUNE.replace("ductus:", "ductus: # DRAFT")) == before
    assert _data_after(root, PROSE_RUNE.replace('bitmap: ["#", "#"]', 'bitmap: [ "#",   "#" ]')) == before


def test_data_value_ignores_ductus_prose_but_not_motion_names(tmp_path):
    root = _fake_repo(tmp_path)
    before = _data_after(root, PROSE_RUNE)
    assert _data_after(root, PROSE_RUNE.replace("drawn downward", "drawn upward")) == before
    assert _data_after(root, PROSE_RUNE.replace("ductus:\n  sole:", "ductus:\n  pole:")) != before


def test_data_value_ignores_notes_prose_but_not_notes_presence(tmp_path):
    root = _fake_repo(tmp_path)
    before = _data_after(root, PROSE_RUNE)
    assert _data_after(root, PROSE_RUNE.replace("Cannot join", "Must not join")) == before
    without_notes = PROSE_RUNE.replace("notes: |\n  Cannot join at the x-height twice.\n", "")
    assert _data_after(root, without_notes) != before


def test_data_value_ignores_every_why_but_not_why_presence(tmp_path):
    """No `why` in a rune changes `data_value` or `tables_value`, a refusal's included: the crate uses a refuse `why` only in rankings, which the fixpoint never requests. Removing a `why` still moves `data_value`, because the schema requires a `why` on an absolute prefer and a missing one is a load failure. Blanking one moves it too, because the loader refuses a resolve with a blank `why`."""
    root = _fake_repo(tmp_path)
    before = _data_after(root, PROSE_RUNE)
    tables = fingerprint.tables_value(root)
    assert _data_after(root, PROSE_RUNE.replace("nicer to write", "easier to write")) == before
    assert _data_after(root, PROSE_RUNE.replace("original unlock rationale", "reworded rationale")) == before
    assert _data_after(root, PROSE_RUNE.replace("render thick", "render thin")) == before
    assert fingerprint.tables_value(root) == tables
    assert _data_after(root, PROSE_RUNE.replace(", why: nicer to write}", "}")) != before
    assert _data_after(root, PROSE_RUNE.replace(", why: two verticals render thick}", "}")) != before
    blank = _data_after(root, PROSE_RUNE.replace("why: nicer to write", 'why: ""'))
    assert blank != before
    assert _data_after(root, PROSE_RUNE.replace("why: nicer to write", 'why: "  "')) == blank


def test_data_value_tracks_semantic_edits(tmp_path):
    root = _fake_repo(tmp_path)
    before = _data_after(root, PROSE_RUNE)
    assert _data_after(root, PROSE_RUNE.replace('bitmap: ["#", "#"]', 'bitmap: ["#", "##"]')) != before


def test_data_value_falls_back_to_bytes_on_unparseable_rune(tmp_path):
    root = _fake_repo(tmp_path)
    before = _data_after(root, "rune: qsPea\n\t: [broken")
    assert _data_after(root, "rune: qsPea\n\t: [broken again") != before


SCHEMA = textwrap.dedent("""\
    {
      "title": "Rune file",
      "description": "One rune per file.",
      "type": "object",
      "properties": {
        "rune": {"type": "string", "description": "The family name."},
        "stances": {"type": "array", "items": {"$ref": "#/$defs/stance"}, "minItems": 1}
      },
      "anyOf": [{"required": ["rune"], "description": "A named rune."}],
      "$defs": {"stance": {"type": "object", "title": "Stance", "description": "One stance.", "minProperties": 0}}
    }
    """)
DATA_FILES = {
    "engine/schema/rune.schema.json": SCHEMA,
    "glyph_data/script.yaml": "heights: {baseline: 0, x-height: 5}\n",
    "glyph_data/punctuation.yaml": "glyphs:\n  exclam.prop:\n    y_offset: -1\n  colon.prop:\n    y_offset: 0\n",
}


def _write_data(root, files):
    for label, text in files.items():
        (root / label).write_text(text)


def test_a_schema_annotation_or_a_data_file_comment_moves_no_data_key(tmp_path):
    """Rewording a schema's `title` or `description` wherever a schema sits (the root, under `properties`, inside `anyOf`, under `$defs`), or the comments and formatting of a YAML data input, leaves `data_value`, `tables_value` and the run_build skip key unchanged. Dropping the annotations is sound only while the spec loader's schema check reads them past without evaluating them, which `test_the_schema_check_reads_past_the_annotations_and_evaluates_the_rest` holds it to."""
    projected = fingerprint._projected_schema(json.loads(SCHEMA))
    assert isinstance(projected, dict) and "title" not in projected and "description" not in projected
    root = _fake_repo(tmp_path)
    _write_data(root, DATA_FILES)
    before = (
        fingerprint.data_value(root),
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    )
    _write_data(
        root,
        {
            "engine/schema/rune.schema.json": SCHEMA.replace("One rune per file.", "One rune to a file.")
            .replace("The family name.", "The PostScript family name.")
            .replace("A named rune.", "Named.")
            .replace('"title": "Stance"', '"title": "A stance"')
            .replace('"minItems": 1', '"minItems":   1'),
            "glyph_data/script.yaml": "# Registries only.\nheights: {baseline: 0,   x-height: 5}  # in pixels\n",
            "glyph_data/punctuation.yaml": "# Hand-written.\nglyphs:\n  exclam.prop:  # ! U+0021\n    y_offset: -1\n\n  colon.prop: {y_offset: 0}\n",
        },
    )
    assert (
        fingerprint.data_value(root),
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    ) == before


@pytest.mark.parametrize(
    ("label", "old", "new"),
    [
        ("engine/schema/rune.schema.json", '"minItems": 1', '"minItems": 2'),
        ("engine/schema/rune.schema.json", '"minProperties": 0', '"maxProperties": 0'),
        (
            "engine/schema/rune.schema.json",
            '"type": "object", "title": "Stance", "description": "One stance.", "minProperties": 0',
            '"minProperties": 0, "type": "object", "title": "Stance", "description": "One stance."',
        ),
        ("glyph_data/script.yaml", "x-height: 5", "x-height: 4"),
        ("glyph_data/punctuation.yaml", "y_offset: -1", "y_offset: -2"),
        (
            "glyph_data/punctuation.yaml",
            "  exclam.prop:\n    y_offset: -1\n  colon.prop:\n    y_offset: 0\n",
            "  colon.prop:\n    y_offset: 0\n  exclam.prop:\n    y_offset: -1\n",
        ),
    ],
)
def test_a_keyword_a_value_or_an_order_moves_the_data_value(tmp_path, label, old, new):
    """The data projections drop annotations, comments and formatting and nothing else: a changed or renamed schema keyword, a changed YAML value, and a reorder of keys each move `data_value`. Order is kept because no reader has been shown not to depend on it."""
    root = _fake_repo(tmp_path)
    _write_data(root, DATA_FILES)
    before = fingerprint.data_value(root)
    assert DATA_FILES[label].count(old) == 1
    (root / label).write_text(DATA_FILES[label].replace(old, new))
    assert fingerprint.data_value(root) != before


@pytest.mark.parametrize("name", fingerprint.SCHEMA_ANNOTATIONS)
def test_a_schema_member_named_like_an_annotation_stays_in_the_digest(tmp_path, name):
    """Under `properties` and `$defs`, `title` and `description` name members, so their schemas are hashed and a change to them moves the digest, while those schemas' own annotations are dropped. Keyword values are kept whole, even an annotation's name inside `const`, `enum`, or `required`."""
    path = tmp_path / "script.schema.json"

    def digest(schema):
        path.write_text(json.dumps(schema))
        return fingerprint.schema_file_digest(path)

    def feature(prop):
        return {"type": "object", "required": [name], "properties": {name: prop}}

    base = digest(feature({"type": "string", "description": "What the set does."}))
    assert digest(feature({"type": "string", "description": "What the stylistic set does."})) == base
    assert digest(feature({"type": "string"})) == base
    assert digest(feature({"type": "integer", "description": "What the set does."})) != base
    assert digest(feature({"type": "string", "description": "What the set does."})) != digest(
        {"type": "object", "required": [name], "properties": {}}
    )
    definitions = {"$defs": {name: {"type": "string", "description": "A definition."}}}
    assert digest(definitions) == digest({"$defs": {name: {"type": "string"}}})
    assert digest(definitions) != digest({"$defs": {name: {"type": "integer"}}})
    assert digest(definitions) != digest({"$defs": {}})
    assert digest({"const": {name: "one"}}) != digest({"const": {name: "two"}})
    assert digest({"enum": [{name: "one"}]}) != digest({"enum": [{name: "two"}]})
    assert digest({"required": [name]}) != digest({"required": []})


# Schemas, each with a keyword the spec loader's schema check evaluates and another value for it.
EVALUATED = [
    ({"type": "array", "minItems": 1}, "minItems", 2),
    ({"type": "string", "pattern": "^qs"}, "pattern", "^other$"),
    ({"type": "integer", "minimum": 0}, "minimum", 1),
    ({"type": "object", "required": ["rune"]}, "required", ["stances"]),
]


@pytest.mark.parametrize("language", SCHEMA_CHECKS)
def test_the_schema_check_reads_past_the_annotations_and_evaluates_the_rest(language):
    """What the data keys take for granted of the spec loader: it reads past the annotations they drop, and evaluates the keywords of `EVALUATED`, which they keep. The loader's own tests, named here, show that annotations change no check and that those keywords do."""
    keywords, path, tests = SCHEMA_CHECKS[language]
    evaluated, ignored = keywords()
    annotations = set(fingerprint.SCHEMA_ANNOTATIONS)
    assert annotations <= ignored and ignored.isdisjoint(evaluated)
    assert {keyword for _schema, keyword, _changed in EVALUATED} <= evaluated
    source = (REPO_ROOT / path).read_text()
    assert [name for name in tests if name not in source] == []


@pytest.mark.parametrize(("schema", "keyword", "changed"), EVALUATED)
def test_an_evaluated_schema_keyword_moves_every_behavioral_data_key(tmp_path, schema, keyword, changed):
    """A keyword the spec loader's schema check evaluates moves the data, tables, and run_build skip keys. With the test above this pins the distinction between hover annotations and constraints against the check that loads the rune files."""
    edited = {**schema, keyword: changed}
    root = _fake_repo(tmp_path)
    path = root / "engine" / "schema" / "rune.schema.json"
    path.write_text(json.dumps(schema))
    before = (
        fingerprint.data_value(root),
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    )
    path.write_text(json.dumps(edited))
    after = (
        fingerprint.data_value(root),
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    )
    assert all(new != old for old, new in zip(before, after, strict=True))


def test_an_unparseable_data_file_hashes_raw(tmp_path):
    """A schema that is not JSON, a schema whose parsed text cannot be encoded (a lone surrogate escape), and a YAML input that does not parse are hashed by their bytes, as an unparseable rune is, so the load failure stays visible and two broken drafts do not share a value."""
    root = _fake_repo(tmp_path)
    broken = {
        "engine/schema/rune.schema.json": '{"type": "object",',
        "engine/schema/script.schema.json": '{"type": "string", "pattern": "[\\ud800-\\udfff]"}',
        "glyph_data/script.yaml": "heights: [unclosed\n",
    }
    _write_data(root, broken)
    digests = dict(line.split("\t", 1) for line in fingerprint.data_lines(root))
    for label in broken:
        assert digests[label] == fingerprint.file_sha256(root / label)


def test_stage_a_data_component_is_the_prose_insensitive_value(tmp_path):
    root = _fake_repo(tmp_path)
    assert fingerprint.stage_a(root)["data"] == fingerprint.data_value(root)


PYTHON_MODULE = textwrap.dedent('''\
    """The module's own account of itself."""

    import hashlib


    class Stamp:
        """A stamp over a roster."""

        def digest(self, lines: list[str], salt: str = "seed") -> str:
            """One digest for one roster."""
            return hashlib.sha256("\\n".join(lines).encode()).hexdigest() + salt


    def label(path):
        """The label a line carries."""
        if path is None:
            raise ValueError("a line needs a path")
        return str(path)
    ''')


def _code_digest(path, text):
    path.write_text(text, encoding="utf-8")
    return fingerprint.code_file_digest(path)


def test_code_digest_ignores_docstrings_for_python(tmp_path):
    """Rewording a module, class, method, or function docstring, adding a `#` comment, or changing blank lines leaves the digest unchanged. Changing an identifier, a non-docstring string (error text a matcher compares against), an annotation, a default, or a decorator moves it. Removing a docstring moves it too, because the projection keeps each docstring's presence, as the rune projection keeps each `why`'s."""
    path = tmp_path / "module.py"
    parsed = _code_digest(path, PYTHON_MODULE)
    assert _code_digest(path, PYTHON_MODULE.replace("own account of itself", "own story")) == parsed
    assert _code_digest(path, PYTHON_MODULE.replace("A stamp over a roster", "A roster's stamp")) == parsed
    assert _code_digest(path, PYTHON_MODULE.replace("One digest for one roster", "One digest")) == parsed
    assert _code_digest(path, PYTHON_MODULE.replace("The label a line carries", "The line's label")) == parsed
    assert (
        _code_digest(path, PYTHON_MODULE.replace("import hashlib", "# a comment\nimport hashlib")) == parsed
    )
    assert (
        _code_digest(path, PYTHON_MODULE.replace("    def digest", "    # trailing\n    def digest"))
        == parsed
    )
    assert _code_digest(path, PYTHON_MODULE.replace("\n\n\nclass", "\nclass")) == parsed
    assert _code_digest(path, PYTHON_MODULE.replace("\n\n\ndef label", "\n\n\n\n\ndef label")) == parsed
    assert _code_digest(path, PYTHON_MODULE.replace("def label(path)", "def name(path)")) != parsed
    assert _code_digest(path, PYTHON_MODULE.replace("a line needs a path", "a path is needed")) != parsed
    assert _code_digest(path, PYTHON_MODULE.replace("lines: list[str]", "lines: tuple[str]")) != parsed
    assert _code_digest(path, PYTHON_MODULE.replace('salt: str = "seed"', 'salt: str = "salt"')) != parsed
    assert (
        _code_digest(path, PYTHON_MODULE.replace("    def digest", "    @staticmethod\n    def digest"))
        != parsed
    )
    assert _code_digest(path, PYTHON_MODULE.replace('    """A stamp over a roster."""\n\n', "")) != parsed
    assert _code_digest(path, "") != _code_digest(path, '"""Only a docstring."""\n')


def test_code_digest_falls_back_to_bytes_on_unparseable_python(tmp_path):
    """A module that fails to parse or decode digests to its raw bytes, so two differently broken drafts get different values."""
    path = tmp_path / "module.py"
    parsed = _code_digest(path, PYTHON_MODULE)
    broken = "def label(path:\n"
    broken_digest = _code_digest(path, broken)
    assert broken_digest == fingerprint.file_sha256(path) == hashlib.sha256(broken.encode()).hexdigest()
    assert _code_digest(path, broken.replace("path", "path, salt")) not in (parsed, broken_digest)
    undecodable = tmp_path / "latin.py"
    undecodable.write_bytes(b"# -*- coding: utf-8 -*-\nNAME = '\xff'\n")
    assert fingerprint.code_file_digest(undecodable) == fingerprint.file_sha256(undecodable)


def test_the_running_python_is_the_minor_version_the_checkout_pins():
    """The Python projection is the running Python's AST dump, whose text differs between minor versions, so a machine on another one stamps the same tables differently and remakes no snapshot another machine accepted. `.python-version` pins the minor version: `uv run` makes the checkout's environment with it, and the remake makes the environment of the tree it exports with this process's Python (`accept.remake_environment`). The pin must satisfy `requires-python`."""
    pinned = (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"3\.\d+", pinned), f".python-version pins {pinned!r}, not a minor version"
    assert (
        f"{sys.version_info.major}.{sys.version_info.minor}" == pinned
    ), f"this Python is {sys.version.split()[0]}, not the {pinned} that .python-version pins"
    with open(REPO_ROOT / "pyproject.toml", "rb") as handle:
        requires = tomllib.load(handle)["project"]["requires-python"]
    floor = re.fullmatch(r">=(\d+)\.(\d+)", requires)
    assert floor is not None, f"requires-python is {requires!r}, not a >= bound"
    assert (int(floor[1]), int(floor[2])) <= sys.version_info[:2]


RUST_MODULE = textwrap.dedent("""\
    //! The crate's own account of itself.

    /// A guard over a transition.
    pub const GUARD: bool = true; // trailing note

    // Whether the wave claims heavy deltas first.
    pub fn heavy_first() -> bool {
        true
    }
    """)


def test_code_digest_drops_whole_line_rust_comments_only(tmp_path):
    """Rewording a `//`, `///`, or `//!` line leaves the digest unchanged, including an indented one. Changing a code line moves it, and so does changing the trailing comment on a code line, because the projection keeps the whole line. A non-UTF-8 file digests to its raw bytes."""
    path = tmp_path / "guard.rs"
    parsed = _code_digest(path, RUST_MODULE)
    assert _code_digest(path, RUST_MODULE.replace("own account of itself", "own story")) == parsed
    assert (
        _code_digest(path, RUST_MODULE.replace("A guard over a transition", "A transition's guard")) == parsed
    )
    assert (
        _code_digest(path, RUST_MODULE.replace("claims heavy deltas first", "claims the heavy deltas"))
        == parsed
    )
    assert _code_digest(path, RUST_MODULE.replace("// Whether", "    // Whether")) == parsed
    assert _code_digest(path, RUST_MODULE.replace("GUARD: bool = true", "GUARD: bool = false")) != parsed
    assert _code_digest(path, RUST_MODULE.replace("// trailing note", "// reworded note")) != parsed
    assert _code_digest(path, RUST_MODULE.replace("    true\n", "    false\n")) != parsed
    undecodable = tmp_path / "latin.rs"
    undecodable.write_bytes(b'pub const NAME: &str = "\xff";\n')
    assert fingerprint.code_file_digest(undecodable) == fingerprint.file_sha256(undecodable)


def test_path_lines_hash_everything_but_code_raw(tmp_path):
    """Only Python and Rust sources are projected. YAML, the app's JavaScript, the crate's manifest and lock, and fonts get `file_sha256`'s value in `path_lines`."""
    root = _fake_repo(tmp_path)
    raw = {
        root / "glyph_data" / "punctuation.yaml",
        root / "engine" / "review" / "static" / "app.js",
        root / "engine" / "kernel-rs" / "Cargo.toml",
        root / "engine" / "kernel-rs" / "Cargo.lock",
        root / "site" / "AbbotsMortonSpaceportSansSenior-Regular.otf",
    }
    projected = {
        root / "engine" / "pipeline" / "table.py",
        root / "engine" / "kernel-rs" / "src" / "guard.rs",
    }
    digests = dict(line.split("\t", 1) for line in fingerprint.path_lines(root, sorted(raw | projected)))
    assert set(digests) == {fingerprint._label(root, path) for path in raw | projected}
    for path in raw:
        assert digests[fingerprint._label(root, path)] == fingerprint.file_sha256(path)
        assert fingerprint.code_file_digest(path) == fingerprint.file_sha256(path)
    for path in projected:
        assert digests[fingerprint._label(root, path)] == fingerprint.code_file_digest(path)
        assert digests[fingerprint._label(root, path)] != fingerprint.file_sha256(path)


def _code_keyed(root):
    return (
        _components(root)["pipeline_code"],
        fingerprint.tables_value(root),
        artifact_cycle.run_build_skip_fingerprint(root),
    )


def test_a_docstring_edit_moves_no_code_keyed_component(tmp_path):
    """Adding and then rewording a docstring in a pipeline module and `//` lines in the crate leaves `pipeline_code`, `tables_value`, and the run_build skip key unchanged. A statement edit in either file moves all three."""
    root = _fake_repo(tmp_path)
    table = root / "engine" / "pipeline" / "table.py"
    guard = root / "engine" / "kernel-rs" / "src" / "guard.rs"
    table.write_text('"""The table."""\n\nTABLE = 1\n')
    guard.write_text("// The guard.\nconst GUARD: bool = true;\n")
    before = _code_keyed(root)
    table.write_text('"""The table, reworded."""\n\n\nTABLE = 1  # noted\n')
    guard.write_text("// The guard, reworded.\n// And a second line.\nconst GUARD: bool = true;\n")
    assert _code_keyed(root) == before
    table.write_text('"""The table, reworded."""\n\n\nTABLE = 2  # noted\n')
    moved = _code_keyed(root)
    assert all(after != earlier for after, earlier in zip(moved, before))
    guard.write_text("// The guard, reworded.\nconst GUARD: bool = false;\n")
    assert all(after != earlier for after, earlier in zip(_code_keyed(root), moved))


def test_the_gate_closures_stay_raw_through_a_docstring_edit(tmp_path):
    """The engine suite's closure and gate:make-test's closure hash files raw, because test fixtures and the closure tests read source text. So a docstring-only edit that moves no fingerprint component still moves each lane key and the make-test key. One edited file is in each closure: a pipeline module is in the lane closure but not in gate:make-test's (`make_test_exempt` excludes engine/), and a tools/ module is in gate:make-test's closure. The fake repo is a git repo because both closures are listed with `git ls-files`."""
    root = _fake_repo(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "Makefile").write_text("all:\n\t@true\ntest:\n\t@true\n")
    (root / "conftest.py").write_text("")
    (root / "pyproject.toml").write_text("[project]\nname = 'fake'\n")
    (root / "uv.lock").write_text("lock\n")
    table = root / "engine" / "pipeline" / "table.py"
    reflow = root / "tools" / "reflow_yaml.py"
    table.write_text('"""The table."""\n\nTABLE = 1\n')
    reflow.write_text('"""The reflow."""\n\nREFLOW = 1\n')
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    contracts = artifact_cycle.contracts_closure(root)[0]
    make_test = artifact_cycle.make_test_closure_fingerprint(root)
    assert contracts is not None and make_test is not None
    components = _components(root)
    table.write_text('"""The table, reworded."""\n\nTABLE = 1\n')
    reflow.write_text('"""The reflow, reworded."""\n\nREFLOW = 1\n')
    assert _components(root) == components
    assert artifact_cycle.contracts_closure(root)[0] != contracts
    assert artifact_cycle.make_test_closure_fingerprint(root) != make_test


def test_the_projection_is_memoized_and_reprojects_when_the_file_moves(tmp_path, monkeypatch):
    """Repeated `hash_paths` calls over the same paths parse each Python file once per distinct content. A file rewritten with different content in the same instant still gets a new digest, which a key on size and mtime could miss."""
    root = _fake_repo(tmp_path)
    table = root / "engine" / "pipeline" / "table.py"
    table.write_text(f'"""Unique to this run."""\n\nTOKEN = "{tmp_path.name}-a"\n')
    parsed: list[object] = []
    real_parse = ast.parse

    def counting_parse(source, *args, **kwargs):
        parsed.append(source)
        return real_parse(source, *args, **kwargs)

    monkeypatch.setattr(ast, "parse", counting_parse)
    paths = fingerprint.table_code_paths(root)
    first = fingerprint.hash_paths(root, paths)
    assert parsed.count(table.read_bytes()) == 1
    cold = len(parsed)
    assert fingerprint.hash_paths(root, paths) == first
    assert fingerprint.hash_paths(root, paths) == first
    assert len(parsed) == cold
    table.write_text(f'"""Unique to this run."""\n\nTOKEN = "{tmp_path.name}-b"\n')
    assert fingerprint.hash_paths(root, paths) != first
    assert len(parsed) == cold + 1
    assert parsed.count(table.read_bytes()) == 1


MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"

LOCK = textwrap.dedent("""\
    version = 1
    revision = 3
    requires-python = ">=3.14"

    [[package]]
    name = "abbots-morton-spaceport"
    version = "16.0.0"
    source = { virtual = "." }
    dependencies = [
        { name = "fonttools" },
    ]

    [package.dev-dependencies]
    dev = [
        { name = "uharfbuzz" },
    ]

    [package.metadata]
    requires-dist = [
        { name = "fonttools", specifier = ">=4.61.1" },
    ]

    [[package]]
    name = "fonttools"
    version = "4.61.1"
    source = { registry = "https://pypi.org/simple" }

    [[package]]
    name = "uharfbuzz"
    version = "0.50.2"
    source = { registry = "https://pypi.org/simple" }
    """)
LOCK_BUMPED = LOCK.replace('version = "16.0.0"', 'version = "16.1.0"').replace(
    'name = "fonttools", specifier = ">=4.61.1"', 'name = "fonttools", specifier = ">=4.61.2"'
)
LOCK_PIN_MOVED = LOCK.replace('version = "4.61.1"', 'version = "4.62.0"')
LOCK_PACKAGE_ADDED = (
    LOCK
    + '\n[[package]]\nname = "pyyaml"\nversion = "6.0.3"\nsource = { registry = "https://pypi.org/simple" }\n'
)
LOCK_PACKAGE_REMOVED = LOCK[: LOCK.index('\n[[package]]\nname = "uharfbuzz"')] + "\n"


def _lock_digest(path, text):
    path.write_text(text, encoding="utf-8")
    return fingerprint.lock_digest(path)


def test_lock_digest_is_blind_to_the_projects_own_block_and_to_nothing_else(tmp_path):
    """A version bump rewrites the project's own `[[package]]` block, including the specifiers in its `[package.metadata]` sub-table, and the digest ignores that block. A changed dependency pin, an added package, and a removed package each move it, because each changes the environment the build and the tests run in."""
    path = tmp_path / "uv.lock"
    base = _lock_digest(path, LOCK)
    assert _lock_digest(path, LOCK_BUMPED) == base
    assert _lock_digest(path, LOCK_PIN_MOVED) != base
    assert _lock_digest(path, LOCK_PACKAGE_ADDED) != base
    assert _lock_digest(path, LOCK_PACKAGE_REMOVED) != base
    assert len({base, _lock_digest(path, LOCK_PIN_MOVED), _lock_digest(path, LOCK_PACKAGE_ADDED)}) == 3
    assert base != fingerprint.file_sha256(path)


def test_lock_digest_falls_back_to_the_raw_bytes_without_a_project_block(tmp_path):
    """A lock without a `source = { virtual = "." }` block, such as `lock-1` or `version = 1`, and a lock that cannot be decoded each digest to their raw bytes. The suite's fake repos depend on this: two different fake locks must get different values, so an edit from `lock-1` to `lock-2` still shows."""
    path = tmp_path / "uv.lock"
    for text in ("lock-1\n", "lock-2\n", "version = 1\n", ""):
        assert _lock_digest(path, text) == hashlib.sha256(text.encode()).hexdigest()
    assert _lock_digest(path, "lock-1\n") != _lock_digest(path, "lock-2\n")
    path.write_bytes(b"\xff\xfe not text")
    assert fingerprint.lock_digest(path) == fingerprint.file_sha256(path)
    assert fingerprint.lock_digest(path) != _lock_digest(path, "lock-1\n")


def _font(source, target, edit):
    from fontTools.ttLib import TTFont

    font = TTFont(str(source))
    edit(font)
    font.save(str(target))
    return target


def _bump_version(font):
    font["head"].fontRevision = (
        font["head"].fontRevision + 0.001
    )  # pyright: ignore[reportAttributeAccessIssue]
    for record in font["name"].names:  # pyright: ignore[reportAttributeAccessIssue]
        record.string = record.toUnicode() + " bumped"


def _widen_a_glyph(font):
    metrics = font["hmtx"].metrics  # pyright: ignore[reportAttributeAccessIssue]
    name = sorted(name for name in metrics if name.startswith("qs"))[0]
    advance, lsb = metrics[name]
    metrics[name] = (advance + 10, lsb)


def _move_an_anchor(font):
    for lookup in font["GPOS"].table.LookupList.Lookup:  # pyright: ignore[reportAttributeAccessIssue]
        for subtable in lookup.SubTable:
            if lookup.LookupType == 9:
                subtable = subtable.ExtSubTable
            if getattr(subtable, "LookupType", lookup.LookupType) != 3:
                continue
            for record in subtable.EntryExitRecord:
                anchor = record.ExitAnchor or record.EntryAnchor
                if anchor is not None:
                    anchor.XCoordinate += 1
                    return
    raise AssertionError("the mini font carries no cursive anchor to move")


def _drop_a_table(font):
    del font["gasp"]


def _add_a_table(font):
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    table = DefaultTable("ZZZZ")
    table.data = b"\0\0\0\1"
    font["ZZZZ"] = table


def test_font_content_digest_is_blind_to_head_and_name_and_to_nothing_else(tmp_path):
    """Rewriting `head.fontRevision` and every `name` record of the checked-in mini font, as a build does to every font on a version bump (the save also updates `head.modified` and the checksum adjustment), leaves the digest unchanged. Changing a glyph's advance or a cursive anchor's coordinate, dropping a table, or adding one each moves it. Every case goes through a fontTools save, so the test uses fonts a shaper would read, not patched bytes."""
    base = fingerprint.font_content_digest(MINI_FONT)
    bumped = _font(MINI_FONT, tmp_path / "bumped.otf", _bump_version)
    assert fingerprint.file_sha256(bumped) != fingerprint.file_sha256(MINI_FONT)
    assert fingerprint.font_content_digest(bumped) == base
    moved = {
        name: fingerprint.font_content_digest(_font(MINI_FONT, tmp_path / f"{name}.otf", edit))
        for name, edit in (
            ("widened", _widen_a_glyph),
            ("anchor", _move_an_anchor),
            ("dropped", _drop_a_table),
            ("added", _add_a_table),
        )
    }
    assert all(digest != base for digest in moved.values()), moved
    assert len(set(moved.values())) == len(moved)


def _builder_font(target, units_per_em):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    builder = FontBuilder(units_per_em, isTTF=False)
    names = [".notdef", "square"]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({0xE650: "square"})
    charstrings = {}
    for name in names:
        pen = T2CharStringPen(100, None)
        pen.moveTo((0, 0))
        pen.lineTo((0, 100))
        pen.lineTo((100, 100))
        pen.lineTo((100, 0))
        pen.closePath()
        charstrings[name] = pen.getCharString()
    builder.setupCFF(
        psName="Square-Regular",
        fontInfo={"FamilyName": "Square", "FullName": "Square Regular"},
        charStringsDict=charstrings,
        privateDict={},
    )
    builder.setupHorizontalMetrics({name: (100, 0) for name in names})
    builder.setupHorizontalHeader(ascent=450, descent=-100)
    builder.setupNameTable({"familyName": "Square", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(str(target))
    return target


def test_a_units_per_em_edit_moves_the_font_content_digest_through_the_cff_font_matrix(tmp_path):
    """The font compile writes the `CFF ` top dict's FontMatrix as 1/unitsPerEm for a font whose units per em are not 1000 (engine/build-rs/src/cff_write.rs), as fontTools does for a `fontInfo` with no FontMatrix, which the fonts here are built with. Two fonts that differ only in unitsPerEm therefore differ in `CFF ` as well as `head`, and the content digest, which keeps `CFF `, tells them apart, so a unitsPerEm edit in glyph_data/metadata.yaml cannot go unseen by every font key."""
    from fontTools.ttLib import TTFont

    fonts = {upem: _builder_font(tmp_path / f"upem-{upem}.otf", upem) for upem in (550, 1100)}
    tables = {}
    for upem, path in fonts.items():
        font = TTFont(str(path))
        matrix = font["CFF "].cff.topDictIndex[0].FontMatrix  # pyright: ignore[reportAttributeAccessIssue]
        assert matrix == pytest.approx([1 / upem, 0, 0, 1 / upem, 0, 0])
        assert font.reader is not None
        tables[upem] = {tag: font.reader[tag] for tag in font.reader.keys()}
    narrow, wide = tables[550], tables[1100]
    assert narrow.keys() == wide.keys()
    assert {tag for tag in narrow if narrow[tag] != wide[tag]} == {"head", "CFF "}
    assert fingerprint.font_content_digest(fonts[550]) != fingerprint.font_content_digest(fonts[1100])


def test_font_content_digest_falls_back_to_the_raw_bytes_for_a_file_that_is_no_sfnt(tmp_path):
    """A fake font, an empty file, and a truncated real font each digest to their raw bytes instead of raising or sharing a value."""
    fake = tmp_path / "fake.otf"
    fake.write_bytes(b"not really an otf")
    empty = tmp_path / "empty.otf"
    empty.write_bytes(b"")
    truncated = tmp_path / "truncated.otf"
    truncated.write_bytes(MINI_FONT.read_bytes()[:3000])
    for path in (fake, empty, truncated):
        assert fingerprint.font_content_digest(path) == fingerprint.file_sha256(path)
    assert len({fingerprint.font_content_digest(path) for path in (fake, empty, truncated)}) == 3
    assert fingerprint.font_content_digest(MINI_FONT) != fingerprint.file_sha256(MINI_FONT)


def test_the_font_content_digest_is_memoized_on_the_bytes_and_recomputed_when_they_move(
    tmp_path, monkeypatch
):
    """The memo is keyed on the raw digest, as in `code_file_digest`: the same bytes are digested once however many times they are asked for, and a file rewritten with different bytes is digested again."""
    digested: list[Path] = []
    real = fingerprint._font_content_lines

    def counting(path):
        digested.append(path)
        return real(path)

    monkeypatch.setattr(fingerprint, "_font_content_lines", counting)
    monkeypatch.setattr(fingerprint, "_FONT_DIGESTS", {})
    font = tmp_path / "font.otf"
    font.write_bytes(MINI_FONT.read_bytes())
    first = fingerprint.font_content_digest(font)
    assert fingerprint.font_content_digest(font) == first
    assert fingerprint.font_content_digest(MINI_FONT) == first
    assert len(digested) == 1
    _font(MINI_FONT, font, _widen_a_glyph)
    assert fingerprint.font_content_digest(font) != first
    assert len(digested) == 2


def _version_bump_keys(root, font):
    return (fingerprint.font_content_digest(font), artifact_cycle.run_build_skip_files(root)["uv.lock"])


def test_a_version_bump_moves_no_key_while_a_glyph_an_anchor_and_a_pin_move_each(tmp_path):
    """Checks two keys together: a font's content digest (`font_content_digest`, which gate:make-test's key takes of the Senior) and the run_build skip key's `uv.lock` line. Rewriting only `head` and `name` in the font and only the project version in the lock moves neither. A glyph edit and a GPOS change each move the font's digest, and a dependency-pin change moves the lock line."""
    root = _fake_repo(tmp_path)
    lock = root / "uv.lock"
    lock.write_text(LOCK)
    senior = root / "engine" / "out" / "build" / "Senior-Regular.otf"
    senior.parent.mkdir(parents=True)
    senior.write_bytes(MINI_FONT.read_bytes())
    base = _version_bump_keys(root, senior)
    assert all(value is not None for value in base)

    _font(MINI_FONT, senior, _bump_version)
    lock.write_text(LOCK_BUMPED)
    assert _version_bump_keys(root, senior) == base

    _font(MINI_FONT, senior, _widen_a_glyph)
    glyph = _version_bump_keys(root, senior)
    assert glyph[0] != base[0] and glyph[1] == base[1]
    _font(MINI_FONT, senior, _move_an_anchor)
    anchor = _version_bump_keys(root, senior)
    assert anchor[0] != base[0] and anchor[1] == base[1]
    assert anchor[0] != glyph[0]

    senior.write_bytes(MINI_FONT.read_bytes())
    lock.write_text(LOCK_PIN_MOVED)
    pin = _version_bump_keys(root, senior)
    assert pin[0] == base[0] and pin[1] != base[1]
