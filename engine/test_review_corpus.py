"""Tests for the review corpus build in the sweep binary (`ams-sweep review-corpus`, `engine/tools/review_corpus_exec.py`): over the mini fixture's builds, which `engine/test_review_diff_units.py` builds and edits the same way, the crate writes the output directory `build.build_table_diff` writes, byte for byte (`engine/tools/review_corpus_parity.py`), and refuses what the Python build refuses; and the Python side reads the binary's answer strictly.

The builds are made once a run (`build_once`): the accepted mini build, the edit that removes ·Tea's x-height entry extension, and a snapshot of the accepted build. Each case copies what it edits.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from engine.pipeline import fingerprint, fixtures, spec_load
from engine.review import build, diff_units, snapshot, sweep_record, tablediff
from engine.test_review_diff_units import _edited_font, _kern_table, _mini_build, _without_tea_extension
from engine.tools import review_corpus_exec, review_corpus_parity
from engine.tools.peak_rss import ReapedPeaks


@pytest.fixture(scope="module")
def builds(build_once):
    def make(directory: Path) -> None:
        accepted = _mini_build(fixtures.mini_spec(), directory / "accepted", "fp-accepted")
        _mini_build(_without_tea_extension(fixtures.mini_spec()), directory / "edited", "fp-edited")
        snapshot.take(accepted, directory / "home", spec=fixtures.mini_spec())

    root = build_once("review-corpus-mini", make)
    taken = snapshot.current(root / "home")
    assert taken is not None
    return root / "accepted", root / "edited", taken


def _copy(source: Path, target: Path) -> Path:
    shutil.copytree(source, target)
    return target


def _agrees(work: Path, snapshot_dir: Path | None, new: Path, **arguments) -> review_corpus_parity.CaseResult:
    result = review_corpus_parity.run_case(work, snapshot_dir, new, **arguments)
    assert result.python.refusal is None, result.python.refusal
    assert result.differences == (), result.differences
    return result


def _manifest(work: Path) -> dict:
    return json.loads((work / "rust" / "manifest.json").read_text(encoding="utf-8"))


def test_the_crate_writes_the_corpus_of_an_edit(builds, tmp_path):
    """The edit's joins, cell changes and quiet letters, with their clusters, bands and ids, under every configuration, at two scan widths; the second build asks for the spec and is handed the one the Python build loads."""
    _accepted, edited, taken = builds
    spec = _without_tea_extension(fixtures.mini_spec())
    for threads in (1, 3):
        _agrees(tmp_path / str(threads), taken, edited, spec=spec, scan_threads=threads)
    manifest = _manifest(tmp_path / "1")
    assert manifest["totals"]["units"] > 0 and manifest["table_rows"]


def test_the_crate_writes_a_quiet_unit_and_a_join_row_no_text_holds(builds, tmp_path):
    """A joint flag flipped changes rows with nothing visible, a machine-approved quiet unit; a join row added under ss04 that no text holds is a unit shown by its notation."""
    accepted, _edited, taken = builds
    new = _copy(accepted, tmp_path / "new")
    path = new / "settlement-default.tsv"
    lines = path.read_text(encoding="utf-8").splitlines()
    index = next(number for number, line in enumerate(lines) if line.startswith("qsMay\t"))
    fields = lines[index].split("\t")
    fields[-2] = "-" if fields[-2] == "joint" else "joint"
    lines[index] = "\t".join(fields)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with open(new / "joins-ss04.tsv", "a", encoding="utf-8") as handle:
        handle.write("qsTea.full\tqsMay.loop.en-y9\tx-height\t0\n")
    _agrees(tmp_path / "work", taken, new, spec=fixtures.mini_spec())
    classes = {meta["id"]: meta for meta in _manifest(tmp_path / "work")["classes"]}
    assert classes["settlement"]["machine_approved_count"] == 1 and "joins" in classes


def test_the_crate_writes_the_corpus_of_an_empty_diff_and_of_no_snapshot(builds, tmp_path):
    accepted, edited, taken = builds
    _agrees(tmp_path / "empty", taken, accepted, spec=fixtures.mini_spec())
    _agrees(tmp_path / "none", None, edited)
    assert _manifest(tmp_path / "none")["baseline"] == snapshot.ABSENT_BASELINE


def test_the_crate_writes_the_glyph_units_of_a_drawing_edit(builds, tmp_path):
    """An exit anchor moved and an advance widened leave every table: glyph units over a certificate and over a code point alone, in their groups."""
    accepted, _edited, taken = builds
    new = _copy(accepted, tmp_path / "new")
    _edited_font(accepted / "Senior-Regular.otf", new / "Senior-Regular.otf")
    _agrees(tmp_path / "work", taken, new, spec=fixtures.mini_spec())
    assert _manifest(tmp_path / "work")["font_changes"]["glyphs"]


def test_the_crate_writes_a_kern_unit_over_its_witness(builds, tmp_path):
    accepted, _edited, taken = builds
    new = _copy(accepted, tmp_path / "new")
    every = ",".join(tablediff.SETTLED_CONFIGS)
    (new / "kern.tsv").write_text(
        _kern_table(
            [
                (
                    "qsTea",
                    "qsTea",
                    "qsMay",
                    "qsMay[loop]",
                    -1,
                    "glyph_data/runes/qsTea.yaml:kern[0]",
                    every,
                    "",
                ),
                ("qsIt", "qsIt", "qsTea", "qsTea", 2, "", "ss04", ""),
            ]
        ),
        encoding="utf-8",
    )
    inventory = {
        "sides": [{"name": "qsTea"}, {"name": "qsMay[loop]"}, {"name": "qsIt"}],
        "pairs": [{"lead": 0, "follow": 1, "witness": 0, "at": 1}, {"lead": 2, "follow": 0, "witness": None}],
        "texts": [{"cp": [0xE670, 0xE652, 0xE665], "config": 0, "glyphs": [0, 1]}],
        "configs": ["default"],
        "glyphs": [{"name": "qsTea.full"}, {"name": "qsMay.loop"}],
    }
    (new / "kern-inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    _agrees(tmp_path / "work", taken, new, spec=fixtures.mini_spec())
    assert _manifest(tmp_path / "work")["font_changes"]["kern"] == {"added": 2}


def _sweep(path: Path, taken: Path, new: Path, method: str, finds: dict[str, list[str]]) -> Path:
    key = sweep_record.key_for(
        snapshot.load(taken).digest,
        snapshot.tables_stamp(new),
        fingerprint.file_sha256(new / "Senior-Regular.otf"),
        diff_units.SWEEP_CONTEXT,
        method,
    )
    assert key is not None
    sweep_record.write(
        path,
        key,
        ran_at="2026-12-01T00:00:00Z",
        cost={"configs": len(finds)},
        configs=tablediff.SETTLED_CONFIGS,
        finds={config: [(text, "a change") for text in texts] for config, texts in finds.items()},
    )
    return path


def test_the_crate_takes_the_texts_of_the_accept_sweep_that_applies(builds, tmp_path):
    """A record of these inputs with finds adds its texts as candidates and its digest as the `accept_sweep` component; one of another method adds nothing."""
    _accepted, edited, taken = builds
    spec = _without_tea_extension(fixtures.mini_spec())
    texts = ["", "", " "]
    applies = _sweep(
        tmp_path / "applies.json", taken, edited, sweep_record.METHOD, {"default": texts, "ss05": texts[:1]}
    )
    _agrees(tmp_path / "applies", taken, edited, spec=spec, sweep_path=applies)
    assert _manifest(tmp_path / "applies")["inputs_fingerprint"]["accept_sweep"] != sweep_record.NO_FINDS
    other = _sweep(tmp_path / "other.json", taken, edited, "window-diff/0", {"default": texts})
    _agrees(tmp_path / "other", taken, edited, spec=spec, sweep_path=other)
    assert _manifest(tmp_path / "other")["inputs_fingerprint"]["accept_sweep"] == sweep_record.NO_FINDS


def test_the_crate_writes_over_a_corpus_already_there(builds, tmp_path):
    """Over a directory a build left: shards of classes that are gone are pruned, a font copy of other bytes is replaced, and with no static app files the placeholder page is written."""
    _accepted, edited, taken = builds

    def seed(out: Path) -> None:
        (out / "units").mkdir()
        for name in ("glyphs.json", ".stale.json", "notes.txt"):
            (out / "units" / name).write_text("[]\n", encoding="utf-8")
        (out / "fonts").mkdir()
        (out / "fonts" / "before.otf").write_bytes(b"not a font")
        (out / "index.html").write_text("an older page\n", encoding="utf-8")

    empty = tmp_path / "static"
    empty.mkdir()
    _agrees(
        tmp_path / "work",
        taken,
        edited,
        spec=_without_tea_extension(fixtures.mini_spec()),
        seed=seed,
        static_dir=empty,
        batch_size=2,
    )
    assert not (tmp_path / "work" / "rust" / "units" / "glyphs.json").exists()
    assert (tmp_path / "work" / "rust" / "units" / "notes.txt").exists()


def test_an_input_one_build_refuses_the_other_refuses(builds, tmp_path):
    """A build table with a blank line among its rows, which the table diff refuses, and a snapshot whose record does not match its files, which `snapshot.load` refuses."""
    _accepted, edited, taken = builds
    new = _copy(edited, tmp_path / "new")
    with open(new / "joins-ss07.tsv", "a", encoding="utf-8") as handle:
        handle.write("\n")
    result = review_corpus_parity.run_case(tmp_path / "blank", taken, new, spec=fixtures.mini_spec())
    assert result.python.refusal and result.rust.refusal and result.agrees
    broken = _copy(taken, tmp_path / "snapshot")
    (broken / "kern.tsv.gz").write_bytes(b"")
    result = review_corpus_parity.run_case(tmp_path / "broken", broken, edited, spec=fixtures.mini_spec())
    assert result.python.refusal and result.rust.refusal and result.agrees


_PEAKS = ReapedPeaks(None, None)


def _line(record: dict) -> bytes:
    return (json.dumps(record) + "\n").encode()


def test_the_answer_is_read_strictly():
    built = {
        "format": review_corpus_exec.ANSWER_FORMAT,
        "state": "built",
        "units": 3,
        "rows": 9,
        "batches": 1,
        "snapshot": None,
        "texts": 40,
        "scan_ms": 12,
        "threads": 2,
        "sweep_texts": 0,
        "pruned": ["a.json", "b.json"],
    }
    answer = review_corpus_exec.read_answer(_line(built), _PEAKS, 4)
    assert answer is not None and (answer.units, answer.threads, answer.threads_asked) == (3, 2, 4)
    unspelled = {"format": review_corpus_exec.ANSWER_FORMAT, "state": "unspelled"}
    assert review_corpus_exec.read_answer(_line(unspelled), _PEAKS, 1) is None
    for wrong in (
        _line({**built, "units": -1}),
        _line({**built, "pruned": ["b.json", "a.json"]}),
        _line({**built, "extra": 1}),
        _line({**unspelled, "units": 0}),
        _line({**built, "format": "ams-review-corpus-answer/0"}),
        _line(built) * 2,
        json.dumps(built).encode(),
    ):
        with pytest.raises(review_corpus_exec.CorpusAnswerError):
            review_corpus_exec.read_answer(wrong, _PEAKS, 1)


GOLDEN = Path(__file__).resolve().parent / "sweep-rs" / "tests" / "fixtures" / "review-corpus"
# The fingerprint components the crate's golden request names in place of the ones Python computes from a checkout (`engine/sweep-rs/tests/review_corpus.rs`).
GOLDEN_COMPONENTS = {"font_inputs": "font-inputs", "review_code": "review-code", "static": "static"}


def test_the_python_build_writes_the_crates_golden_corpus(tmp_path):
    """The golden corpus the crate's command-line test holds its build to (`engine/sweep-rs/tests/review_corpus.rs`) is the Python build's of the same inputs, given the request's fingerprint components, which Python computes from the checkout: its glyph units, its kern units and its manifest."""
    root = tmp_path.resolve()
    for part in ("snapshot", "new", "static"):
        shutil.copytree(GOLDEN / part, root / part)
    when = 1_767_225_600
    for name in (
        "snapshot/snapshot.json",
        "new/Senior-Regular.otf",
        "new/kern.tsv",
        "new/kern-inventory.json",
    ):
        os.utime(root / name, (when, when))
    out = root / "out"
    build.build_table_diff(out, root / "snapshot", root / "new", repo_root=root, static_dir=root / "static")
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    manifest["inputs_fingerprint"].update(GOLDEN_COMPONENTS)
    golden = (GOLDEN / "golden" / "manifest.json").read_text(encoding="utf-8")
    assert json.dumps(manifest, indent=1, ensure_ascii=True) + "\n" == golden
    shards = sorted(path.name for path in (out / "units").iterdir())
    assert shards == sorted(path.name for path in (GOLDEN / "golden" / "units").iterdir())
    assert shards == ["glyphs.json", "kerning.json"]
    for name in shards:
        assert (out / "units" / name).read_bytes() == (GOLDEN / "golden" / "units" / name).read_bytes(), name


def test_a_checkout_named_in_another_case_names_its_paths_as_python_does(tmp_path):
    """On a file system that folds case, a checkout named in another case than the disk's: the crate names the manifest's paths relative to it as `Path.resolve()` keeps their spelling, as the Python build does."""
    real = tmp_path.resolve() / "CaseRepo"
    for part in ("snapshot", "new", "static"):
        shutil.copytree(GOLDEN / part, real / part)
    typed = real.with_name("caserepo")
    if not typed.exists():
        pytest.skip("this file system tells names apart by case")
    _agrees(
        tmp_path / "work", typed / "snapshot", typed / "new", repo_root=typed, static_dir=typed / "static"
    )
    assert _manifest(tmp_path / "work")["source"] == {"snapshot": "snapshot", "new": "new"}


def test_the_command_line_refuses_while_the_alphabet_switch_is_set(monkeypatch, tmp_path):
    monkeypatch.setenv(spec_load.RUNES_ENV, "qsPea")
    monkeypatch.delenv(spec_load.CYCLE_RUN_ENV, raising=False)
    with pytest.raises(SystemExit, match="refuses"):
        review_corpus_exec.main(["--out", str(tmp_path / "out")])
