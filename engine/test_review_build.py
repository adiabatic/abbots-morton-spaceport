"""Tests for the review-app build's Python: the corpus contract checker over engine/review/fixtures/ (the checker `check_output_dir` runs over a written corpus), the manifest's class records, the app shell and its scripts, the app copy and the assets refresh, `_write_json`, and the refusal to build into the served corpus while the review server listens.

No test here reads the live corpus. The sweep binary builds the corpus, checks the per-unit and per-shard contracts over every unit it writes before it writes the manifest, and its own tests hold the config badge, the feature descriptions, the font copies and the shard writer (`engine/sweep-blood/review_fragment_tests.blood`, `review_corpus_tests.blood`, `corpus_files_tests.blood` and `corpus_manifest_tests.blood`). A real table-diff build's corpus is checked in `engine/test_review_diff_units.py`, and the build writes its manifest last, so the currency check in `artifact_cycle.corpus_build_skippable` never takes an unfinished corpus for a finished one.
"""

import copy
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from engine.pipeline import build_lock, fingerprint
from engine.review import shards
from engine.review import build as review_build
from engine.review.build import (
    STATIC_DIR,
    _write_json,
    check_manifest,
    check_shards,
    check_unit,
)
from engine.tools import cycle_paths

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "engine" / "review" / "fixtures"
MINI = FIXTURES / "mini"


def _load_fixture_units():
    units = []
    for shard in sorted((FIXTURES / "units").glob("*.json")):
        units.extend(json.loads(shard.read_text(encoding="utf-8")))
    return units


def test_fixture_manifest_passes_the_contract_checker():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert check_manifest(manifest) == []


def test_fixture_units_pass_the_contract_checker():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    units = _load_fixture_units()
    assert len(units) == manifest["totals"]["units"]
    for unit in units:
        assert (
            check_unit(unit) == []
        ), "when an error names the content key or the id, run `uv run python engine/review/fixtures/restamp.py`"


def test_each_fixture_unit_s_key_is_the_identity_of_what_it_shows():
    """A fixture unit's `content_key` is `restamp.fixture_identity` of the fields it shows, so an edit to its kinds, row key, configurations, code points or either run's glyphs fails here until `restamp.py` gives it the key and id that edit makes."""
    from engine.review.fixtures import restamp

    stale = [
        unit["id"] for unit in _load_fixture_units() if unit["content_key"] != restamp.fixture_identity(unit)
    ]
    assert stale == [], "run `uv run python engine/review/fixtures/restamp.py`"


def test_fixture_units_exercise_the_contract_branches():
    units = _load_fixture_units()
    assert {unit["class"] for unit in units} == set(review_build.CLASS_IDS)
    assert any(len(unit["configs"]) > 1 for unit in units)
    assert any("&#x200C;" in (unit["text_entities"] or "") for unit in units)
    assert any("&#x00B7;" in (unit["text_entities"] or "") for unit in units)
    assert any(len(unit["kinds"]) > 1 for unit in units)
    assert any(unit["pair"] is None for unit in units)
    assert any(unit["codepoints"] is None for unit in units), "a fixture unit must be shown by its row alone"
    assert any(unit["config_gate"] for unit in units)
    assert any(unit["config_gate"] is None and unit["config_note"] for unit in units)
    assert any(unit["ink_identical"] for unit in units)
    assert any(unit["no_verdict"] for unit in units)
    assert any(isinstance(unit["cluster"], str) for unit in units)
    assert any(unit["cluster"] is None for unit in units)


def _fixture_unit(*, ink_identical: bool) -> dict:
    """Return a deep copy of a human or ink-identical fixture unit that passes the contract checker, so a test can break one field and restore it."""
    return copy.deepcopy(
        next(
            unit
            for unit in _load_fixture_units()
            if unit["ink_identical"] is ink_identical and not unit["no_verdict"]
        )
    )


def test_check_unit_admits_one_machine_check_at_most():
    """The machine checks are tried in precedence order, each only where the earlier ones did not approve, so a unit approved by two checks comes from no build this checker knows."""
    unit = _fixture_unit(ink_identical=True)
    assert check_unit(unit) == []
    unit["picture_identical"] = True
    assert any("at most one machine check" in error for error in check_unit(unit))


def test_check_unit_takes_picture_identical_units_out_of_the_human_units():
    """A picture-identical unit stops being a human unit as an ink-identical one does: it carries no cluster, since no pixel it shows changes."""
    unit = _fixture_unit(ink_identical=False)
    assert check_unit(unit) == []
    unit["picture_identical"] = True
    assert any("cluster null" in error for error in check_unit(unit))
    unit["cluster"] = None
    assert check_unit(unit) == []


def test_check_manifest_requires_the_machine_checks():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert not any("machine checks" in error for error in check_manifest(manifest))
    del manifest["machine_approved"]["checks"]["picture_identical"]
    assert any("machine checks" in error for error in check_manifest(manifest))


def test_check_manifest_requires_each_class_s_copy_and_section():
    """A class needs a nonempty title and summary, the section `audit.class_section` gives its exemption and human units, and the classes must be listed by section. Each break below is made on a fresh copy of a manifest that passes."""
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert check_manifest(manifest) == []
    open_question = next(meta["id"] for meta in manifest["classes"] if meta["section"] == "open-questions")

    def class_of(edited: dict) -> dict:
        return next(meta for meta in edited["classes"] if meta["id"] == open_question)

    breaks = [
        (lambda edited: class_of(edited).pop("title"), "title must be a nonempty string"),
        (lambda edited: class_of(edited).update(summary=" "), "summary must be a nonempty string"),
        (lambda edited: class_of(edited).update(section="elsewhere"), "section must be one of"),
        (lambda edited: class_of(edited).update(section="no-review-needed"), "section must be the one"),
        (lambda edited: edited["classes"].reverse(), "classes must be listed by section"),
    ]
    for change, message in breaks:
        edited = copy.deepcopy(manifest)
        change(edited)
        assert any(message in error for error in check_manifest(edited)), message


def test_check_manifest_flags_a_malformed_inputs_fingerprint():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    manifest["inputs_fingerprint"] = {"snapshot": "x"}
    assert any("inputs_fingerprint" in error for error in check_manifest(manifest))
    manifest["inputs_fingerprint"] = {key: 7 for key in fingerprint.TABLE_DIFF_COMPONENTS}
    assert any("inputs_fingerprint" in error for error in check_manifest(manifest))


@pytest.mark.parametrize(
    "human_unit_ids",
    (
        "u-0000",
        ["u-MHckzMuQQVX", ["u-MG7BYctpZgY"]],
        ["not-a-unit"],
        ["u-0000"],
        ["u-MHckzMuQQVX", "u-MHckzMuQQVX"],
    ),
)
def test_check_manifest_flags_malformed_human_unit_ids(human_unit_ids):
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    manifest["human_unit_ids"] = human_unit_ids
    assert any("human_unit_ids" in error for error in check_manifest(manifest))


def test_check_shards_flags_human_unit_ids_that_do_not_match_batches():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    by_class = {meta["id"]: list(shards.iter_class_fragments(FIXTURES, meta)) for meta in manifest["classes"]}
    manifest["human_unit_ids"].pop()
    assert any("human_unit_ids" in error for error in check_shards(manifest, by_class))


class _HtmlSanity(HTMLParser):
    VOID = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.counts = {"main": 0, "h1": 0}
        self.references: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.counts:
            self.counts[tag] += 1
        attr_dict = dict(attrs)
        for key in ("href", "src"):
            value = attr_dict.get(key)
            if value:
                self.references.append(value)
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack:
            self.errors.append(f"close </{tag}> with empty stack")
            return
        if self.stack[-1] != tag:
            self.errors.append(f"close </{tag}> but open is <{self.stack[-1]}>")
        else:
            self.stack.pop()


def test_index_html_sanity():
    """Checks the app shell at its source: `copy_static` copies the `fingerprint.static_files` listing of engine/review/static/ byte for byte, so the page a reviewer loads is this file, and its local references must resolve within that listing."""
    parser = _HtmlSanity()
    parser.feed((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
    assert parser.errors == []
    assert parser.stack == []
    assert parser.counts["main"] == 1
    assert parser.counts["h1"] == 1
    served = fingerprint.static_files(STATIC_DIR)
    for reference in parser.references:
        if "//" in reference or reference.startswith(("#", "mailto:", "data:")):
            continue
        target = STATIC_DIR / reference.split("#")[0].split("?")[0]
        assert target in served, f"dangling reference {reference}"


def test_node_check_passes_on_every_shipped_script():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed on this machine")
    scripts = [path for path in fingerprint.static_files(STATIC_DIR) if path.suffix == ".js"]
    assert scripts
    for script in scripts:
        result = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
        assert result.returncode == 0, f"{script.name}: {result.stderr}"


def _seed_refreshable_corpus(
    corpus: Path, inputs_fingerprint: dict, root: Path, mode: str | None = None
) -> dict:
    """Build a corpus holding only the files `_check_output_files` requires: an empty manifest, of `mode` when one is given, and the copied after font, whose bytes match both the sha the manifest records and the Senior-Regular.otf under `root`. `refresh_assets` writes index.html itself from the static tree it copies. The font record names no `source`, so the check compares the copy with the manifest only and resolves no path inside the fixture tree."""
    corpus.mkdir(parents=True, exist_ok=True)
    font_bytes = b"OTTO-fixture"
    (root / "engine" / "out" / "build").mkdir(parents=True, exist_ok=True)
    (root / "engine" / "out" / "build" / "Senior-Regular.otf").write_bytes(font_bytes)
    (corpus / "fonts").mkdir(parents=True, exist_ok=True)
    (corpus / "fonts" / "after.otf").write_bytes(font_bytes)
    manifest = {
        **({"format": review_build.MANIFEST_FORMAT, "mode": mode} if mode is not None else {}),
        "generated_at": "2026-01-01T00:00:00Z",
        "repo_head": "0" * 40,
        "inputs_fingerprint": dict(inputs_fingerprint),
        "classes": [],
        "fonts": {"after": {"file": "fonts/after.otf", "sha256": hashlib.sha256(font_bytes).hexdigest()}},
    }
    (corpus / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def _fake_static_tree(root: Path) -> Path:
    static = root / "engine" / "review" / "static"
    static.mkdir(parents=True)
    (static / "index.html").write_text("<!DOCTYPE html>\n<html><body><main></main></body></html>\n")
    (static / "app.js").write_text("export const app = 1;\n")
    return static


def test_refresh_assets_restamps_only_the_static_component(tmp_path):
    """Checks everything an assets refresh does: it copies the app shell onto the corpus, rewrites the `static` fingerprint component in place, and changes nothing else. `generated_at` stays, so an open review session keeps its verdict store. A table-diff corpus, the one the cycle builds, that `corpus_build_skippable` reported as stale before the refresh reports as current after it, so the next pass skips the build."""
    from engine.review import status
    from engine.tools.artifact_cycle import corpus_build_skippable

    root = tmp_path / "repo"
    static = _fake_static_tree(root)
    build_out = root / "engine" / "out" / "build"
    build_out.mkdir(parents=True)
    corpus = root / "engine" / "out" / "review"
    before = _seed_refreshable_corpus(
        corpus,
        {**status.table_diff_inputs(root, build_out=build_out), "static": "OLD"},
        root,
        mode="table-diff",
    )
    assert not corpus_build_skippable(root, corpus)

    copied = review_build.refresh_assets(corpus, root)

    assert sorted(copied) == ["app.js", "index.html"]
    assert (corpus / "app.js").read_text() == (static / "app.js").read_text()
    assert (corpus / "index.html").read_text() == (static / "index.html").read_text()
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    recorded = manifest["inputs_fingerprint"]
    assert recorded["static"] == fingerprint.hash_paths(root, fingerprint.static_paths(root))
    assert recorded["static"] != "OLD"
    assert {name: value for name, value in recorded.items() if name != "static"} == {
        name: value for name, value in before["inputs_fingerprint"].items() if name != "static"
    }
    assert manifest["generated_at"] == before["generated_at"]
    assert corpus_build_skippable(root, corpus)


def test_refresh_assets_refuses_a_corpus_it_cannot_restamp(tmp_path):
    """A corpus built before input fingerprinting has no component to rewrite, so the refresh exits instead of adding one; that corpus needs a full rebuild."""
    root = tmp_path / "repo"
    _fake_static_tree(root)
    corpus = root / "engine" / "out" / "review"
    corpus.mkdir(parents=True)
    with pytest.raises(SystemExit):
        review_build.refresh_assets(corpus, root)
    (corpus / "manifest.json").write_text(json.dumps({"generated_at": "x", "classes": []}))
    with pytest.raises(SystemExit):
        review_build.refresh_assets(corpus, root)


def test_refresh_assets_puts_the_manifest_back_when_the_corpus_is_broken(tmp_path):
    """The restamp makes the corpus read as current, so a failed contract check must undo it. A manifest left claiming freshness over a corpus missing a file it names would make the next cycle skip the rebuild, which is the only repair."""
    root = tmp_path / "repo"
    _fake_static_tree(root)
    corpus = root / "engine" / "out" / "review"
    _seed_refreshable_corpus(corpus, {"static": "OLD"}, root)
    (corpus / "fonts" / "after.otf").unlink()
    with pytest.raises(SystemExit):
        review_build.refresh_assets(corpus, root)
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["inputs_fingerprint"]["static"] == "OLD"


def test_the_refresh_assets_verb_copies_the_shipped_app(tmp_path):
    """Runs the `refresh-assets` subcommand the artifact cycle calls, over the real engine/review/static/: the shipped shell is copied onto the corpus, and the `static` component carries the value `fingerprint.table_diff_values` computes."""
    corpus = tmp_path / "corpus"
    _seed_refreshable_corpus(corpus, {"static": "OLD"}, tmp_path)
    review_build.main(["refresh-assets", "--out", str(corpus)])
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["inputs_fingerprint"]["static"] == fingerprint.hash_paths(
        REPO_ROOT, fingerprint.static_paths(REPO_ROOT)
    )
    assert (corpus / "index.html").read_text(encoding="utf-8") == (STATIC_DIR / "index.html").read_text(
        encoding="utf-8"
    )


def test_the_app_copy_and_the_static_component_leave_out_dotfiles(tmp_path):
    """A `uv run` started in the app directory, or a `.DS_Store`, neither moves the `static` component nor reaches the served corpus, because `static_paths` and `copy_static` share one listing."""
    root = tmp_path / "repo"
    static = _fake_static_tree(root)
    clean = fingerprint.hash_paths(root, fingerprint.static_paths(root))
    (static / ".DS_Store").write_bytes(b"finder")
    (static / ".uv-cache" / "sdists-v9").mkdir(parents=True)
    (static / ".uv-cache" / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
    (static / ".uv-cache" / "sdists-v9" / ".git").write_bytes(b"")

    assert [path.relative_to(static).as_posix() for path in fingerprint.static_paths(root)] == [
        "app.js",
        "index.html",
    ]
    assert fingerprint.hash_paths(root, fingerprint.static_paths(root)) == clean
    corpus = tmp_path / "corpus"
    assert sorted(review_build.copy_static(corpus, static)) == ["app.js", "index.html"]
    assert sorted(path.relative_to(corpus).as_posix() for path in corpus.rglob("*")) == [
        "app.js",
        "index.html",
    ]


def test_the_app_copy_never_leaves_a_truncated_file_in_place(tmp_path, monkeypatch):
    """`copy_static` writes the running app's files, which a tab can fetch mid-copy, so each copy goes to a `.partial` file that is renamed into place. A copy that fails halfway leaves the served file as it was and no staging file behind."""
    static = tmp_path / "static"
    static.mkdir()
    (static / "app.js").write_text("new app\n")
    (static / "index.html").write_text("new index\n")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "app.js").write_text("old app\n")
    (corpus / "index.html").write_text("old index\n")
    real_copyfile = shutil.copyfile

    def copy_half_of_the_index(source, target):
        if Path(source).name != "index.html":
            return real_copyfile(source, target)
        Path(target).write_bytes(Path(source).read_bytes()[:3])
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copyfile", copy_half_of_the_index)
    with pytest.raises(OSError):
        review_build.copy_static(corpus, static)
    assert (corpus / "app.js").read_text() == "new app\n"
    assert (corpus / "index.html").read_text() == "old index\n"
    assert not list(corpus.rglob("*.partial"))


def test_a_second_copy_into_the_same_corpus_leaves_the_unchanged_app_files_in_place(tmp_path):
    """`copy_static` leaves a copy that already holds the bytes it would put there in place, so an assets refresh over an unchanged app rewrites none of them, and each keeps its inode and modification time, here set long ago so that any write would move it. A changed app file is copied into place, and the fallback index.html a tree without one gets is kept the same way."""
    static = tmp_path / "static"
    static.mkdir()
    (static / "app.js").write_text("app\n")
    corpus = tmp_path / "corpus"
    copies = [corpus / "app.js", corpus / "index.html"]

    def copy() -> list[str]:
        return review_build.copy_static(corpus, static)

    first = copy()
    for path in copies:
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    before = {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in copies}
    assert copy() == first
    assert {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in copies} == before
    (static / "app.js").write_text("new\n")
    copy()
    assert (corpus / "app.js").read_text() == "new\n"
    assert (corpus / "app.js").stat().st_mtime_ns != 1_000_000_000


@pytest.mark.parametrize(
    "payload",
    (
        [],
        {},
        [{}, [], [{}]],
        [1, -2, 3.5, True, False, None, "x"],
        [{"a": {"b": [1, {"c": [[]]}]}}, {"a": []}],
        [{"letter": "·Pea", "raw": 'line\nbreak\ttab "quote" back\\slash \x1f'}],
        {"format": 3, "classes": [{"id": "a", "shards": ["units/a.json"]}], "why": None},
    ),
)
def test_write_json_matches_one_shot_dumps_byte_for_byte(tmp_path, payload):
    """`_write_json` writes a list one element at a time instead of building the whole string, so it assembles around per-element calls the framing and depth-1 indent that one `json.dumps` call would produce. The bytes must match so that two builds of the same inputs write the same shards and manifest. This test compares against the one-call form over the shapes a shard or manifest can hold, including empty collections and escaped non-ASCII, where hand-built framing is most likely to differ."""
    target = tmp_path / "payload.json"
    _write_json(target, payload)
    assert target.read_bytes() == (json.dumps(payload, indent=1, ensure_ascii=True) + "\n").encode("utf-8")
    assert json.loads(target.read_text(encoding="utf-8")) == payload


def test_write_json_reproduces_the_checked_in_fixture_shards(tmp_path):
    """The same comparison over the checked-in fixture shards and manifest: re-serializing them with `_write_json` reproduces them byte for byte."""
    sources = (FIXTURES / "manifest.json", *sorted((FIXTURES / "units").glob("*.json")))
    assert len(sources) > 1
    for source in sources:
        target = tmp_path / source.name
        _write_json(target, json.loads(source.read_text(encoding="utf-8")))
        assert target.read_bytes() == source.read_bytes(), source.name


def test_write_json_leaves_the_previous_file_alone_when_serializing_fails(tmp_path):
    """Because `_write_json` writes element by element, the encoder can fail after the file is started, so the write goes to a staging file that is renamed into place. Nothing downstream tolerates a half-written corpus file (`check_output_dir` and every manifest reader parse the files on disk, and the shards are written before the manifest that stamps them), so a failed write must leave the last good file in place and no staging file behind."""
    shard, manifest = tmp_path / "shard.json", tmp_path / "manifest.json"
    _write_json(shard, [{"id": "u-0000"}])
    _write_json(manifest, {"at": "old"})
    intact = {path: path.read_bytes() for path in (shard, manifest)}
    with pytest.raises(TypeError):
        _write_json(shard, [{"id": "u-0000"}, {"id": object()}])
    with pytest.raises(TypeError):
        _write_json(manifest, {"at": object()})
    assert {path: path.read_bytes() for path in (shard, manifest)} == intact
    assert sorted(path.name for path in tmp_path.iterdir()) == ["manifest.json", "shard.json"]


def test_a_build_into_the_served_corpus_refuses_while_the_review_server_listens(tmp_path, monkeypatch):
    """A build rewrites the files the open tabs read in place, so it refuses to write the served corpus while the review server's port answers, and says to run the cycle, which builds beside it. The refusal holds for a server that names this checkout as its root and for one that names none. A build elsewhere, one with no server up, one beside a server that names another checkout (a worktree's first pass beside the main checkout's server), and one into a served corpus with no manifest (the cycle's first run, which has nothing to land beside) go ahead. The port it checks is the server's."""
    from engine.review.serve import PORT

    assert review_build.REVIEW_SERVER_PORT == PORT
    served = tmp_path / "engine" / "out" / "review"
    served.mkdir(parents=True)
    monkeypatch.setattr(review_build, "DEFAULT_OUT", served)
    monkeypatch.setattr(review_build, "review_server_root", lambda port=PORT: None)
    monkeypatch.setattr(review_build, "review_server_listening", lambda port=PORT: True)
    review_build.refuse_the_served_corpus(served)
    (served / "manifest.json").write_text("{}")
    monkeypatch.setattr(
        review_build, "build_table_diff", lambda *a, **k: pytest.fail("built under a live server")
    )
    for root in (None, str(review_build.REPO_ROOT)):
        monkeypatch.setattr(review_build, "review_server_root", lambda port=PORT, root=root: root)
        with pytest.raises(SystemExit, match="REFUSING TO BUILD.*make artifact-cycle"):
            review_build.main([])
    monkeypatch.setattr(
        review_build, "review_server_root", lambda port=PORT: str(tmp_path / "other-checkout")
    )
    review_build.refuse_the_served_corpus(review_build.DEFAULT_OUT)
    review_build.refuse_the_served_corpus(tmp_path / "elsewhere")
    monkeypatch.setattr(review_build, "review_server_listening", lambda port=PORT: False)
    review_build.refuse_the_served_corpus(review_build.DEFAULT_OUT)


def test_a_build_against_the_current_snapshot_ends_on_one_line_when_current_names_nothing(
    tmp_path, monkeypatch
):
    """A build that compares with the current snapshot reads `current` as the binary does (`snapshot.read_current`): one that names no snapshot directory ends the build with the refusal on one line before anything is built, and one that names a snapshot that is gone builds against none and says so."""
    from engine.review import snapshot

    def garbage(*_arguments):
        raise snapshot.SnapshotError(
            "var/keep/review-snapshot/current is not UTF-8; point it at a snapshot directory under var/keep/review-snapshot or delete it"
        )

    monkeypatch.setattr(review_build, "review_server_listening", lambda port=None: False)
    monkeypatch.setattr(snapshot, "read_current", garbage)
    monkeypatch.setattr(review_build, "build_table_diff", lambda *a, **k: pytest.fail("built"))
    with pytest.raises(
        SystemExit, match="^review.build: var/keep/review-snapshot/current is not UTF-8; point it at"
    ):
        review_build.main(["--out", str(tmp_path / "out")])
    built: list = []
    monkeypatch.setattr(snapshot, "read_current", lambda *_: snapshot.Current("fedcba987654", None))
    monkeypatch.setattr(
        review_build,
        "build_table_diff",
        lambda out, accepted, *a, **k: built.append(accepted)
        or {"totals": {"units": 0, "rows": 0, "batches": 0}},
    )
    review_build.main(["--out", str(tmp_path / "out")])
    assert built == [None]


def test_the_corpus_is_built_while_no_run_can_write_the_build(monkeypatch, tmp_path):
    from engine.review import snapshot

    held: list[bool] = []
    monkeypatch.setattr(cycle_paths, "BUILD_OUT", tmp_path / "build")
    monkeypatch.setattr(snapshot, "read_current", lambda *_: snapshot.Current(None, None))

    def built(*_args, **_named):
        with build_lock.lock_path(tmp_path / "build").open("a") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held.append(False)
            except BlockingIOError:
                held.append(True)
        # The conformance sweep of the same cycle reads beside it.
        with build_lock.reading(tmp_path / "build"):
            return {"totals": {"units": 0, "rows": 0, "batches": 0}}

    monkeypatch.setattr(review_build, "build_table_diff", built)
    review_build.main(["--out", str(tmp_path / "out"), "--new", str(tmp_path / "build")])
    review_build.main(["--out", str(tmp_path / "out"), "--new", str(tmp_path / "elsewhere")])
    assert held[0] is True and not build_lock.lock_path(tmp_path / "elsewhere").exists()
