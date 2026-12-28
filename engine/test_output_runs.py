"""Tests for the runs `make blood-compare ARGS=--runs` makes from the Blood tests' fixtures, `engine/fixtures/output_runs.py`: a table's files stamp their head file, each run names only files it lays, and every case folder of the kern inventory and the spec loader has its runs."""

import gzip
import hashlib
import json

from engine.fixtures import output_runs, program_runs


def test_a_table_holds_its_head_line_gzipped_and_a_windows_head_that_stamps_it():
    files = output_runs.table_files('{"config":"every-set"}', b"left\tright\n", "a-stamp")
    packed = files["windows-every-set.head.json.gz"]
    assert gzip.decompress(packed) == f'{output_runs.WINDOWS_LINE_MARKER}{{"config":"every-set"}}\n'.encode()
    head = json.loads(files["windows-every-set.tsv.gz.head"])
    assert head["stamps"]["inputs"] == "a-stamp"
    assert head["stamps"]["head_file"] == {
        "name": "windows-every-set.head.json.gz",
        "size": len(packed),
        "sha256": hashlib.sha256(packed).hexdigest(),
    }
    assert files["joins-every-set.tsv"] == b"left\tright\n"
    marked = output_runs.table_files(
        f'{output_runs.WINDOWS_LINE_MARKER}{{"config":"every-set"}}\n', b"", "a-stamp"
    )
    assert marked["windows-every-set.head.json.gz"] == packed


def test_every_run_names_only_files_and_folders_it_or_a_run_before_it_in_its_folder_lays(tmp_path):
    runs = output_runs.program_runs(tmp_path)
    assert len({run.name for run in runs}) == len(runs)
    laid: set[str] = set()
    for run in runs:
        laid = (laid if run.goes_on else set()) | set(run.files)
        named = [
            word.partition("=")[2] if word.startswith("--") else word
            for word in run.arguments
            if program_runs.AT in word
        ]
        for path in named:
            name = path.removeprefix(f"{program_runs.AT}/")
            # The Manual's pages and the kern glyphs' file are read only where a case has them.
            if name == program_runs.AT or name.startswith("site/") or name.endswith("punctuation.yaml"):
                continue
            assert name in laid or any(
                file.startswith(f"{name}/") for file in laid
            ), f"{run.name} names {name}, which it does not lay"
        if run.program == "ams-build" and "request.json" in run.files:
            request = json.loads(run.files["request.json"])
            assert request["table"]["head"] == f"{program_runs.AT}/windows-every-set.tsv.gz.head"


def test_every_kern_inventory_case_and_every_spec_store_has_its_runs(tmp_path):
    names = {run.name for run in output_runs.program_runs(tmp_path)}
    for folder in (output_runs.BUILD / "kern-inventory").iterdir():
        if folder.is_dir():
            case = f"build-blood/fixtures/kern-inventory/{folder.name}"
            assert {f"{case}/document", f"{case}/kern-request"} <= names
    stores = {folder.name for folder in output_runs.SPEC_CASES.iterdir() if folder.is_dir()}
    assert {f"spec-blood/fixtures/cases/{store}" for store in stores} <= names
    for config in output_runs.PROBED_CONFIGS:
        assert f"build-blood/fixtures/explain/sets/explain-{config}" in names
