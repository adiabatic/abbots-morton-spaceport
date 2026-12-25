"""Tests for the snapshot of the accepted build (`engine/review/snapshot.py`) at its boundary with the sweep binary, which takes, checks and installs it (`ams-sweep snapshot-take`, `snapshot-load` and `snapshot-install`, run through `engine/review/snapshot_exec.py`): what a take writes from a build directory, its windows rows, placed as links and read back as the build's, its certificates against the witness stage's spelling of the same token streams, the guard certificates, the digest and the directory it names, the `current` file and how many snapshots are kept, what a take and a load refuse, a head `table.read_windows_head` refuses, `install`, `find` and `make_current`, a caller that dies under each signal, a binary stopped after its commit, waited for while it finishes, the failures of the binary itself, the tables' stamp, and the tracked pointer: its record, the commit it stands for in a git tree, and the checked-in pointer's format, which must be the reader's, so a format bump takes the snapshot again in the same commit. The sweep package's own tests (`engine/sweep-blood/snapshot_tests.blood` and the `snapshot` answers of `engine/sweep-blood/kept_answers_tests.blood`) cover the format and what a take, a load and an install refuse.

The build directory is a real table build of the pipeline's mini fixture spec (`table_build_exec.build_tables`, which writes the tables and each configuration's windows head and rows), with the frozen mini bundle's font and a small kern table copied beside it: a snapshot copies the font and the kern table and reads neither.
"""

import gzip
import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from engine.fixtures import make_snapshot
from engine.pipeline import conform, every_set, fixtures, table_build_exec, witness
from engine.pipeline import table as table_module
from engine.review import snapshot, snapshot_exec
from engine.tools import sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent
MINI_FONT = REPO_ROOT / "engine" / "review" / "fixtures" / "mini" / "Senior-Regular.otf"
SPEC = fixtures.mini_spec()
CONFIGS = snapshot.SETTLED_CONFIGS
TAKEN = (*CONFIGS, snapshot.EVERY_SET)
# What a home's `current` names, case by case, which the sweep binary's reader is held to as well (`engine/sweep-blood/snapshot_tests.blood`).
CURRENT_CASES = REPO_ROOT / "engine" / "sweep-blood" / "fixtures" / "current-cases.json"


def content(path: Path) -> tuple[str, int]:
    """The sha256 and length of a snapshot file's content, its unpacked bytes for a name ending in `.gz`, as the snapshot format records them (`engine/sweep-blood/snapshot.blood`); computed here apart from the binary."""
    data = path.read_bytes()
    if path.name.endswith(".gz"):
        data = gzip.decompress(data)
    return hashlib.sha256(data).hexdigest(), len(data)


def record_digest(record: dict) -> str:
    """A snapshot record's digest, as the snapshot format defines it, computed here apart from the binary: the sha256 of the canonical JSON of its format, tables' stamp, configurations, files' content sha256 and windows' `table_digest`."""
    canonical = {
        "format": record.get("format"),
        "tables_stamp": record.get("tables_stamp"),
        "configs": record.get("configs"),
        "files": {name: entry.get("sha256") for name, entry in sorted((record.get("files") or {}).items())},
        "windows": {
            config: entry.get("table_digest") if isinstance(entry, dict) else None
            for config, entry in sorted((record.get("windows") or {}).items())
        },
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def certificates(directory: Path, config: str) -> list[dict]:
    """The certificates file of `config` in the snapshot at `directory`, one record a rule."""
    with gzip.open(directory / f"certificates-{config}.ndjson.gz", "rt", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("snapshot-build")
    table_build_exec.build_tables(SPEC, out, inputs="fp-snapshot")
    shutil.copyfile(MINI_FONT, out / "Senior-Regular.otf")
    (out / "kern.tsv").write_text("# kern table\nleading\tleading_side\n", encoding="utf-8")
    return out


@pytest.fixture
def taken(built, tmp_path):
    return snapshot.take(built, tmp_path / "home", spec=SPEC)


def test_take_writes_every_configurations_tables_and_certificates_and_the_record_checks_them(taken, built):
    record = taken.record
    assert record["format"] == snapshot.SNAPSHOT_FORMAT
    assert taken.configs == TAKEN
    assert taken.directory.name == taken.digest[: snapshot.DIGEST_NAME_LENGTH]
    assert taken.tables_stamp == "fp-snapshot"
    assert record["source"] == str(built)
    assert taken.python == platform.python_version()
    expected = {snapshot.FONT_NAME, snapshot.KERN_NAME} | {
        f"{kind}-{config}.{suffix}.gz"
        for config in TAKEN
        for kind, suffix in (("settlement", "tsv"), ("joins", "tsv"), ("certificates", "ndjson"))
    }
    assert set(record["files"]) == expected
    assert sorted(path.name for path in taken.directory.iterdir()) == sorted(
        expected | {snapshot.RECORD_NAME, snapshot.WINDOWS_DIR}
    )
    assert record["files"] == {
        name: dict(zip(("sha256", "bytes"), content(taken.directory / name))) for name in expected
    }
    assert record["digest"] == record_digest(record)
    assert record["windows"] == {
        config: {
            "table_digest": table_module.windows_head(built, config).stamps[table_module.TABLE_DIGEST_STAMP]
        }
        for config in TAKEN
    }
    assert snapshot.current(taken.directory.parent) == taken.directory
    assert snapshot.load(taken.directory).record == record
    assert json.loads((taken.directory / snapshot.RECORD_NAME).read_text()) == record


def test_the_windows_rows_are_the_builds_placed_as_links(taken, built):
    """Every configuration's windows output reads back from the snapshot as the build's, row for row, and each part is a hard link to the build's file, so it costs no space beside it."""
    for config in TAKEN:
        assert list(table_module.materialized_windows(taken.windows, config)) == list(
            table_module.materialized_windows(built, config)
        )
        for part in table_module.windows_head(built, config).parts:
            assert os.stat(taken.windows / part.name).st_ino == os.stat(built / part.name).st_ino


def test_a_later_build_leaves_the_snapshots_windows_rows_as_they_were_taken(built, tmp_path):
    """A build replaces its windows parts and head by renaming new files into place, so a snapshot linked to the old ones keeps reading them."""
    moving = tmp_path / "moving"
    shutil.copytree(built, moving)
    taken = snapshot.take(moving, tmp_path / "home", spec=SPEC)
    rows = list(table_module.materialized_windows(taken.windows, "ss04"))
    table_build_exec.build_tables(fixtures.mini_spec(), moving, inputs="fp-later")
    assert table_module.windows_head(moving, "ss04").stamps[table_module.INPUTS_STAMP] == "fp-later"
    assert snapshot.load(taken.directory).record == taken.record
    assert list(table_module.materialized_windows(taken.windows, "ss04")) == rows


def test_the_snapshot_tables_are_the_builds_gzipped(taken, built):
    """The snapshot holds each configuration's settlement and join tables as the build wrote them, gzipped."""
    for config in TAKEN:
        for kind in ("settlement", "joins"):
            held = taken.directory / f"{kind}-{config}.tsv.gz"
            assert (
                gzip.decompress(held.read_bytes()) == (built / f"{kind}-{config}.tsv").read_bytes()
            ), held.name


def _rules(build: Path, config: str) -> list[str]:
    """The inputs of a settlement table's rules, in rule order."""
    lines = (build / f"settlement-{config}.tsv").read_text(encoding="utf-8").splitlines()
    return [line.split("\t", 1)[0] for line in lines if line and not line.startswith(("#", "input\t"))]


def _spelled(tokens) -> list[int] | None:
    """The code points the witness stage spells a certificate's token stream as, a guard certificate's after its marker and configuration, each letter without the sets the table for every combination names it with, or None for one with no tokens."""
    stream = [
        token.split("@", 1)[0]
        for token in (tokens[2:] if tokens and tokens[0] == witness.GUARD_MARKER else tokens)
    ]
    return [ord(point) for point in witness._token_text(SPEC, stream)] if stream else None


def test_the_certificates_spell_what_the_witness_stage_settles(taken, built):
    """Every certificate the binary writes is `witness._token_text` of the token stream its windows head holds for the rule, with the configuration a guard certificate settles under, and the snapshot holds one certificate per rule in rule order."""
    for config in TAKEN:
        _stamp, decision = table_module.read_windows_head(built, config)
        held = certificates(taken.directory, config)
        assert [entry["rule"] for entry in held] == list(range(len(decision.rules)))
        assert len(held) == len(_rules(built, config))
        for tokens, entry in zip(decision.certificates, held):
            guard = bool(tokens) and tokens[0] == witness.GUARD_MARKER
            assert entry == {
                "rule": entry["rule"],
                "text": _spelled(tokens),
                "under": tokens[1] if guard else None,
            }


def _rewrite_certificates(build: Path, config: str, change) -> None:
    """Rewrite `config`'s head line with `change` applied to its certificates, and commit it under the head, as a build commits a head file."""
    head_file = table_module.windows_head_file(build, config)
    marker, document = gzip.decompress(head_file.read_bytes()).rstrip(b"\n").split(b"\t", 1)
    payload = json.loads(document)
    change(payload["certificates"])
    raw = gzip.compress(marker + b"\t" + json.dumps(payload, separators=(",", ":")).encode() + b"\n", mtime=0)
    head_file.unlink()
    head_file.write_bytes(raw)
    path = table_module.windows_head_path(build, config)
    head = json.loads(path.read_text())
    head["stamps"][table_module.HEAD_FILE_STAMP].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    path.unlink()
    path.write_text(json.dumps(head, indent=1) + "\n")


def test_a_certificate_spells_boundaries_ligatures_and_guards_as_the_witness_stage_does(built, tmp_path):
    """A certificate of boundaries around ligatures and letters spells as `witness._token_text` spells it, a guard certificate drops its marker and configuration and names the configuration, and a certificate with no tokens has no text; a token that names no rune is refused, naming the rule, and the home stays as it was."""
    tokens = ["uni200C", "qsTea_qsOy", "space", "qsDay_qsUtter", "periodcentered", "qsMay"]
    guard = [witness.GUARD_MARKER, "ss03", "qsTea", "qsMay"]
    build = tmp_path / "build"
    shutil.copytree(built, build)

    def crafted(held: list) -> None:
        held[0], held[1], held[2] = tokens, guard, []

    _rewrite_certificates(build, "default", crafted)
    taken = snapshot.take(build, tmp_path / "home", spec=SPEC)
    first, second, third = certificates(taken.directory, "default")[:3]
    assert first == {
        "rule": 0,
        "text": [ord(point) for point in witness._token_text(SPEC, tokens)],
        "under": None,
    }
    assert second == {"rule": 1, "text": [0xE652, 0xE665], "under": "ss03"}
    assert third == {"rule": 2, "text": None, "under": None}
    _rewrite_certificates(build, "ss04", lambda held: held.__setitem__(0, ["qsNowhere"]))
    before = sorted(path.name for path in (tmp_path / "home").iterdir())
    with pytest.raises(
        snapshot.SnapshotError, match="ss04: rule 0's certificate .*qsNowhere.* does not spell out"
    ):
        snapshot.take(build, tmp_path / "home", spec=SPEC)
    assert sorted(path.name for path in (tmp_path / "home").iterdir()) == before


def test_a_build_taken_again_names_the_same_directory_and_a_new_one_keeps_the_previous(built, tmp_path):
    home = tmp_path / "home"
    first = snapshot.take(built, home, spec=SPEC)
    again = snapshot.take(built, home, spec=SPEC)
    assert again.directory == first.directory and again.digest == first.digest
    names = []
    for number in range(3):
        moved = tmp_path / f"build-{number}"
        shutil.copytree(built, moved)
        (moved / "kern.tsv").write_text(f"# kern table {number}\n", encoding="utf-8")
        names.append(snapshot.take(moved, home, spec=SPEC).directory.name)
    assert len(set(names) | {first.directory.name}) == 4
    kept = sorted(path.name for path in home.iterdir() if path.is_dir())
    assert kept == sorted(names[1:])
    assert snapshot.current(home) == home / names[2]
    assert not [path for path in home.iterdir() if path.name.startswith(".")]


def _tree(home: Path) -> list[str]:
    return sorted(path.relative_to(home).as_posix() for path in home.rglob("*")) if home.exists() else []


def test_take_refuses_a_build_missing_a_head_or_holding_two_builds_heads_or_a_home_whose_current_names_nothing(
    built, tmp_path
):
    """Each refusal leaves the home as it was: a build missing a windows head, one whose heads carry two builds' stamps, one stamped as a scratch build is (`table.UNNAMED_INPUTS`), one with no font, and a home whose `current` names no snapshot directory's name, which a take that read it as none would answer by deleting every snapshot the home holds. A `current` that names a snapshot that is gone is no refusal: the take goes ahead, makes its snapshot current and deletes nothing, since nothing says what the lost name kept."""
    home = tmp_path / "home"
    missing = tmp_path / "missing"
    shutil.copytree(built, missing)
    table_module.windows_head_file(missing, "ss05").unlink()
    with pytest.raises(snapshot.SnapshotError, match="ss05 windows head does not read"):
        snapshot.take(missing, home, spec=SPEC)
    assert _tree(home) == []
    mixed = tmp_path / "mixed"
    shutil.copytree(built, mixed)
    table_build_exec.build_tables(SPEC, mixed, inputs="fp-other", configs=["ss04"])
    with pytest.raises(snapshot.SnapshotError, match="2 tables' stamps"):
        snapshot.take(mixed, home, spec=SPEC, configs=CONFIGS)
    unnamed = tmp_path / "unnamed"
    shutil.copytree(built, unnamed)
    table_build_exec.build_tables(SPEC, unnamed)
    with pytest.raises(snapshot.SnapshotError, match="sources no fingerprint names"):
        snapshot.take(unnamed, home, spec=SPEC)
    no_font = tmp_path / "no-font"
    shutil.copytree(built, no_font)
    (no_font / "Senior-Regular.otf").unlink()
    with pytest.raises(snapshot.SnapshotError, match="has no Senior-Regular.otf"):
        snapshot.take(no_font, home, spec=SPEC)
    assert _tree(home) == []
    accepted = snapshot.take(built, home, spec=SPEC)
    for garbage in (b"not a name\n", b"0123456789ab\xff\n", b"../0123456789ab\n"):
        (home / snapshot.CURRENT_NAME).write_bytes(garbage)
        before = _tree(home)
        with pytest.raises(
            snapshot.SnapshotError, match="point it at a snapshot directory under .* or delete it$"
        ):
            snapshot.take(built, home, spec=SPEC)
        assert _tree(home) == before and accepted.directory.is_dir()
        with pytest.raises(snapshot.SnapshotError):
            snapshot.current(home)
    (home / "0123456789ab").mkdir()
    (home / snapshot.CURRENT_NAME).write_text("fedcba987654\n", encoding="utf-8")
    assert snapshot.read_current(home) == snapshot.Current("fedcba987654", None)
    other = tmp_path / "other"
    shutil.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    second = snapshot.take(other, home, spec=SPEC)
    assert snapshot.current(home) == second.directory
    assert accepted.directory.is_dir() and (home / "0123456789ab").is_dir()


def _restamp(build: Path, config: str, raw: bytes) -> None:
    """Write `raw` as the head file of `config` and record its size and sha256 in the head, as a build commits a head file."""
    table_module.windows_head_file(build, config).write_bytes(raw)
    path = table_module.windows_head_path(build, config)
    head = json.loads(path.read_text())
    head["stamps"][table_module.HEAD_FILE_STAMP].update(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    path.write_text(json.dumps(head, indent=1) + "\n")


def _edit_head(build: Path, config: str, edit) -> None:
    path = table_module.windows_head_path(build, config)
    head = json.loads(path.read_text())
    edit(head["stamps"])
    path.write_text(json.dumps(head, indent=1) + "\n")


def _flip_byte(build: Path, config: str) -> None:
    path = table_module.windows_head_file(build, config)
    raw = bytearray(path.read_bytes())
    raw[-1] ^= 1
    path.write_bytes(bytes(raw))


# Each tamper, and the words of the check that refuses it, which `table.read_windows_head` and the binary share; the binary quotes a stamp as JSON and Python as `repr`, so quotation marks are left out of the comparison.
TAMPERS = {
    "head-file-bytes": (_flip_byte, "is not the head file its head records"),
    "head-file-size": (
        lambda build, config: _edit_head(
            build, config, lambda stamps: stamps[table_module.HEAD_FILE_STAMP].update(size=1)
        ),
        "is not the head file its head records",
    ),
    "head-file-sha256": (
        lambda build, config: _edit_head(
            build, config, lambda stamps: stamps[table_module.HEAD_FILE_STAMP].update(sha256="0" * 64)
        ),
        "is not the head file its head records",
    ),
    "inputs-stamp": (
        lambda build, config: _edit_head(
            build, config, lambda stamps: stamps.update({table_module.INPUTS_STAMP: "fp-another-build"})
        ),
        "is stamped fp-snapshot where its head records fp-another-build",
    ),
}


@pytest.mark.parametrize("tamper", sorted(TAMPERS))
def test_a_head_read_windows_head_refuses_is_one_the_take_refuses(built, tmp_path, tamper):
    """The head file's bytes, its size or sha256 as the head records them, or the head's inputs stamp, each changed after the build committed them: `table.read_windows_head` refuses the head by the check the change fails, and the take, which reads the build's certificates from it, refuses the build by the same check, naming the rebuild."""
    build = tmp_path / "build"
    shutil.copytree(built, build)
    change, check = TAMPERS[tamper]
    change(build, "default")
    with pytest.raises(ValueError) as python:
        table_module.read_windows_head(build, "default")
    assert check in str(python.value).replace("'", ""), str(python.value)
    with pytest.raises(snapshot.SnapshotError) as refused:
        snapshot.take(build, tmp_path / "home", spec=SPEC)
    message = str(refused.value)
    assert message.startswith(f"{build}'s default windows head does not read (")
    assert check in message.replace('"', ""), message
    assert message.endswith("run `uv run python -m engine.pipeline.run_build`")
    assert _tree(tmp_path / "home") == []


def test_load_refuses_another_format_a_changed_file_and_a_digest_that_is_not_its_own(taken, tmp_path):
    def broken(edit) -> Path:
        copy = tmp_path / f"copy-{len(list(tmp_path.iterdir()))}"
        shutil.copytree(taken.directory, copy)
        edit(copy)
        return copy

    def record_edit(change):
        def edit(directory: Path) -> None:
            path = directory / snapshot.RECORD_NAME
            record = json.loads(path.read_text(encoding="utf-8"))
            change(record)
            path.write_text(json.dumps(record), encoding="utf-8")

        return edit

    with pytest.raises(snapshot.SnapshotError, match=f"reads only {' and '.join(snapshot.READABLE_FORMATS)}"):
        snapshot.load(broken(record_edit(lambda record: record.update(format="ams-review-snapshot/2"))))
    with pytest.raises(snapshot.SnapshotError, match="is not the file"):
        snapshot.load(broken(lambda directory: (directory / snapshot.KERN_NAME).write_bytes(b"other")))
    with pytest.raises(snapshot.SnapshotError, match="digest is not the digest"):
        snapshot.load(broken(record_edit(lambda record: record.update(tables_stamp="fp-other"))))
    with pytest.raises(snapshot.SnapshotError, match="names none of"):
        snapshot.load(broken(record_edit(lambda record: record["files"].pop(snapshot.FONT_NAME))))
    with pytest.raises(snapshot.SnapshotError, match="every configuration's windows rows"):
        snapshot.load(broken(record_edit(lambda record: record["windows"].pop("ss04"))))

    def another_builds_windows(record: dict) -> None:
        record["windows"]["ss04"] = {"table_digest": "0" * 64}
        record["digest"] = record_digest(record)

    with pytest.raises(snapshot.SnapshotError, match="not the ones snapshot.json records"):
        snapshot.load(broken(record_edit(another_builds_windows)))
    base = table_module.windows_head(taken.windows, "ss04").base.name

    def cut_base(directory: Path) -> None:
        path = directory / snapshot.WINDOWS_DIR / base
        path.write_bytes(path.read_bytes()[:-1])

    with pytest.raises(snapshot.SnapshotError, match="not the ones their head records"):
        snapshot.load(broken(cut_base))


def test_a_snapshot_another_zlib_packed_reads_and_has_the_same_digest(taken, tmp_path):
    """The record and the digest rest on each file's unpacked bytes, so a snapshot whose gzipped files another zlib packed, here the system's zlib, where the binary packs with `miniz_oxide`, is the same snapshot. A gzipped file that unpacks to other bytes is not the file the record names."""
    copy = tmp_path / "repacked"
    shutil.copytree(taken.directory, copy)
    repacked = 0
    for path in copy.glob("*.gz"):
        packed = path.read_bytes()
        again = gzip.compress(gzip.decompress(packed), compresslevel=1, mtime=0)
        repacked += again != packed
        path.write_bytes(again)
    assert repacked
    assert snapshot.load(copy).record == taken.record
    kern = copy / snapshot.KERN_NAME
    kern.write_bytes(gzip.compress(gzip.decompress(kern.read_bytes()) + b"\n", mtime=0))
    with pytest.raises(snapshot.SnapshotError, match="is not the file"):
        snapshot.load(copy)


def test_current_answers_each_case_of_the_table_the_binary_is_held_to(tmp_path):
    """Python reads a home's `current` as the binary does before a take or an install: the one table of cases both are held to, a missing file being none current, a snapshot directory's name with a record under it the current snapshot, one without a record dangling, and anything else refused with the binary's own message, naming the file and what mends it; and a take or an install over it prunes, as the binary's does, only when it names a snapshot that is there."""
    table = json.loads(CURRENT_CASES.read_text(encoding="utf-8"))
    name = table["name"]
    for number, case in enumerate(table["cases"]):
        home = tmp_path / str(number)
        home.mkdir()
        if case["holds"] in ("record", "directory"):
            (home / name).mkdir()
        if case["holds"] == "record":
            (home / name / snapshot.RECORD_NAME).write_text("{}", encoding="utf-8")
        if case["current"] == "directory":
            (home / snapshot.CURRENT_NAME).mkdir()
        elif case["current"] is not None:
            (home / snapshot.CURRENT_NAME).write_bytes(bytes.fromhex(case["current"]))
        if case["answer"] == "refused":
            message = (
                case["message"]
                .replace("{file}", str(home / snapshot.CURRENT_NAME))
                .replace("{home}", str(home))
            )
            with pytest.raises(snapshot.SnapshotError) as raised:
                snapshot.read_current(home)
            assert str(raised.value) == message, case["case"]
            with pytest.raises(snapshot.SnapshotError):
                snapshot.current(home)
            continue
        expected = {
            "missing": snapshot.Current(None, None),
            "snapshot": snapshot.Current(name, home / name),
            "dangling": snapshot.Current(name, None),
        }[case["answer"]]
        assert snapshot.read_current(home) == expected, case["case"]
        assert snapshot.current(home) == expected.directory, case["case"]
        assert snapshot.read_current(home).dangling == (case["answer"] == "dangling"), case["case"]
        assert snapshot.read_current(home).prunes == case["prunes"], case["case"]


def test_show_describes_the_current_snapshot(taken, capsys):
    snapshot.main(["show", "--home", str(taken.directory.parent)])
    out = capsys.readouterr().out
    assert taken.digest in out and "default, ss03" in out
    with pytest.raises(SystemExit, match="has no current snapshot"):
        snapshot.main(["show", "--home", str(taken.directory)])


def test_the_tracked_pointer_names_a_snapshot_in_the_readers_format():
    """`engine/review-snapshot.json` names the accepted snapshot in a format this checkout reads (`READABLE_FORMATS`); a commit that stops reading a format takes the snapshot again (`make review-accept ARGS='--apply --retake'`) and writes the pointer beside the change."""
    pointer = snapshot.read_pointer(REPO_ROOT / snapshot.POINTER_RELATIVE)
    assert pointer is not None
    assert pointer["snapshot_format"] in snapshot.READABLE_FORMATS
    required = {"format", "snapshot_format", "digest", "taken_at"}
    assert required <= set(pointer) <= required | {"python"}


def test_the_digest_leaves_out_where_and_when_a_build_was_taken_and_under_which_python(built, tmp_path):
    """A build taken in another directory, as the remake takes one in an exported tree, at another time, names the same digest, and so does a record naming another Python that took it."""
    first = snapshot.take(built, tmp_path / "one", spec=SPEC)
    moved = tmp_path / "elsewhere"
    shutil.copytree(built, moved)
    second = snapshot.take(moved, tmp_path / "two", spec=SPEC)
    assert first.digest == second.digest and first.record["source"] != second.record["source"]
    assert "commit" not in first.record
    assert record_digest({**first.record, "python": "3.0.0"}) == first.digest


def test_install_find_and_make_current_move_a_snapshot_taken_elsewhere_into_the_home(built, tmp_path):
    scratch = snapshot.take(built, tmp_path / "scratch", spec=SPEC)
    home = tmp_path / "home"
    other = tmp_path / "build-other"
    shutil.copytree(built, other)
    (other / "kern.tsv").write_text("# another kern table\n", encoding="utf-8")
    earlier = snapshot.take(other, home, spec=SPEC)
    installed = snapshot.install(scratch.directory, home)
    assert installed.digest == scratch.digest and not scratch.directory.exists()
    assert installed.directory == home / scratch.directory.name and installed.record == scratch.record
    assert snapshot.current(home) == installed.directory
    assert snapshot.find(home, earlier.digest) is not None
    assert snapshot.find(home, "0" * 64) is None
    found = snapshot.find(home, earlier.digest)
    assert found is not None
    snapshot.make_current(found, home)
    assert snapshot.current(home) == earlier.directory
    with pytest.raises(snapshot.SnapshotError, match="does not read"):
        snapshot.install(tmp_path / "nothing-here", home)
    assert snapshot.current(home) == earlier.directory


def test_make_current_keeps_the_previous_snapshot_and_deletes_nothing_without_a_current_snapshot(
    built, tmp_path
):
    """`make_current` is an install of a directory the home holds, in the binary, the one place a snapshot directory is deleted: it keeps the snapshot current before and deletes the rest, and with `current` naming a snapshot that is gone it deletes nothing. A `current` that names nothing is refused with the home as it was; deleted, as the refusal says, it leaves no snapshot current, so the next install deletes nothing either, and the one after it, over a current snapshot, prunes as usual."""
    home = tmp_path / "home"
    takes = []
    for number in range(3):
        moved = tmp_path / f"build-{number}"
        shutil.copytree(built, moved)
        (moved / "kern.tsv").write_text(f"# kern table {number}\n", encoding="utf-8")
        takes.append(snapshot.take(moved, home, spec=SPEC))
    assert not takes[0].directory.exists()
    (home / "0123456789ab").mkdir()
    first = snapshot.find(home, takes[1].digest)
    assert first is not None and not hasattr(snapshot, "_prune")
    snapshot.make_current(first, home)
    assert snapshot.current(home) == takes[1].directory
    assert sorted(path.name for path in home.iterdir() if path.is_dir()) == sorted(
        [takes[1].directory.name, takes[2].directory.name]
    )
    (home / "0123456789ab").mkdir()
    (home / snapshot.CURRENT_NAME).write_text("fedcba987654\n", encoding="utf-8")
    found = snapshot.find(home, takes[2].digest)
    assert found is not None
    snapshot.make_current(found, home)
    assert snapshot.current(home) == takes[2].directory
    assert (home / "0123456789ab").is_dir() and takes[1].directory.is_dir()
    (home / snapshot.CURRENT_NAME).write_text("not a name\n", encoding="utf-8")
    before = _tree(home)
    with pytest.raises(snapshot.SnapshotError, match="names no snapshot directory"):
        snapshot.make_current(found, home)
    assert _tree(home) == before
    (home / snapshot.CURRENT_NAME).unlink()
    snapshot.make_current(found, home)
    assert snapshot.current(home) == takes[2].directory
    assert (home / "0123456789ab").is_dir() and takes[1].directory.is_dir()
    first = snapshot.find(home, takes[1].digest)
    assert first is not None
    snapshot.make_current(first, home)
    assert not (home / "0123456789ab").exists() and takes[2].directory.is_dir()


def test_tables_stamp_is_the_stamp_every_head_records_or_none(built, tmp_path):
    assert snapshot.tables_stamp(built) == "fp-snapshot"
    mixed = tmp_path / "mixed"
    shutil.copytree(built, mixed)
    table_build_exec.build_tables(SPEC, mixed, inputs="fp-other", configs=["ss04"])
    assert snapshot.tables_stamp(mixed) is None
    assert snapshot.tables_stamp(tmp_path / "nothing") is None
    table_build_exec.build_tables(SPEC, mixed)
    assert (
        table_module.windows_head(mixed, "default").stamps[table_module.INPUTS_STAMP]
        == table_module.UNNAMED_INPUTS
    )
    assert snapshot.tables_stamp(mixed) is None
    stopped = tmp_path / "stopped"
    shutil.copytree(built, stopped)
    table_module.windows_head_file(stopped, "ss05").unlink()
    assert snapshot.tables_stamp(stopped) is None


def test_the_settled_configurations_match_the_builds():
    """The review package cannot import `conform`, so `snapshot.SETTLED_CONFIGS` restates the build's settled configurations, `snapshot.EVERY_SET` the name of its table for every combination of the stylistic sets, and `snapshot.EVERY_SET_ASKED` whether a build makes it; this ties them together."""
    assert snapshot.SETTLED_CONFIGS == conform.SETTLEMENT_CONFIGS
    assert snapshot.EVERY_SET == every_set.TABLE
    assert snapshot.EVERY_SET_ASKED == every_set.asked(conform.SETTLEMENT_CONFIGS)


def test_a_take_covers_the_table_for_every_combination_where_the_build_has_it(built, taken, tmp_path):
    """The mini build has the table, so the snapshot does, with its rules' certificates spelled as a configuration's are, the sets a letter is under being no part of a text; a build without it, which a build that makes every table never is, is refused with the build that makes it, and gives a snapshot of the settled configurations alone, which loads, to a caller that names them."""
    assert taken.configs == (*CONFIGS, snapshot.EVERY_SET)
    letters = {rune.codepoint for rune in SPEC.runes.values()}
    texts = [record["text"] for record in certificates(taken.directory, snapshot.EVERY_SET) if record["text"]]
    assert texts and all(letters & set(text) for text in texts)
    bare = Path(shutil.copytree(built, tmp_path / "bare"))
    for path in bare.glob(f"*{snapshot.EVERY_SET}*"):
        path.unlink()
    with pytest.raises(snapshot.SnapshotError, match="has no every-set table.*engine.pipeline.run_build"):
        snapshot.take(bare, tmp_path / "bare-home", spec=SPEC)
    assert not (tmp_path / "bare-home").exists()
    without = snapshot.take(bare, tmp_path / "bare-home", spec=SPEC, configs=CONFIGS)
    assert without.configs == CONFIGS
    assert snapshot.load(without.directory).configs == CONFIGS
    assert snapshot.tables_stamp(bare) == snapshot.tables_stamp(built) == "fp-snapshot"


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_the_commit_a_snapshot_stands_for_is_the_last_one_that_changed_the_pointer(taken, tmp_path):
    root = tmp_path / "repo"
    pointer = root / snapshot.POINTER_RELATIVE
    pointer.parent.mkdir(parents=True)
    _git(root, "init", "-q")
    assert snapshot.last_pointer_commit(root) is None
    record = snapshot.write_pointer(taken, pointer)
    assert snapshot.read_pointer(pointer) == record
    assert record == {
        "format": snapshot.POINTER_FORMAT,
        "snapshot_format": snapshot.SNAPSHOT_FORMAT,
        "digest": taken.digest,
        "taken_at": taken.taken_at,
        "python": platform.python_version(),
    }
    assert (
        snapshot.pointer_commit(taken.digest, root) is None
    ), "an accept not yet committed stands for no commit"
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "accept")
    commit = _git(root, "rev-parse", "HEAD")
    (root / "other.txt").write_text("a later edit\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "later")
    assert snapshot.last_pointer_commit(root) == commit
    assert snapshot.pointer_commit(taken.digest, root) == commit
    assert snapshot.pointer_commit("0" * 64, root) is None
    assert snapshot.pointer_at(commit, root)["digest"] == taken.digest
    with pytest.raises(snapshot.SnapshotError, match="holds no"):
        snapshot.pointer_at(_git(root, "rev-parse", "HEAD~1^{tree}") + "x", root)
    pointer.write_text("{}", encoding="utf-8")
    with pytest.raises(snapshot.SnapshotError, match="is not an"):
        snapshot.read_pointer(pointer)
    assert snapshot.read_pointer(root / "missing.json") is None


# --- the boundary with the binary ------------------------------------------------------


def test_a_spec_that_does_not_load_is_a_refusal_on_one_line(built, tmp_path, monkeypatch):
    """A take spells its certificates over the store's spec; a store the loader refuses ends the take with `SnapshotError`, the loader's message on one line, before the binary runs, and leaves no home behind."""

    def refuse(*_arguments, **_keywords):
        raise ValueError("glyph_data/runes/qsPea.yaml: a bad rune\n  and its detail")

    monkeypatch.setattr(snapshot_exec, "load_spec", refuse)
    with pytest.raises(snapshot.SnapshotError) as refused:
        snapshot.take(built, tmp_path / "home", repo_root=tmp_path)
    assert (
        str(refused.value)
        == "the spec does not load: glyph_data/runes/qsPea.yaml: a bad rune; and its detail"
    )
    assert not (tmp_path / "home").exists()


@pytest.mark.usefixtures("default_programs")
def test_an_answer_the_binary_does_not_write_and_a_failure_of_the_binary_are_its_own_errors(
    built, tmp_path, monkeypatch
):
    """A refusal, an exit of 1, is the snapshot's own error with the binary's message; any other exit, a clean exit with an error line, and an answer that is not one line of the specified record are `SnapshotAnswerError`, and a binary that does not build is `SweepBuildError`, each of which the command line prints as one line."""
    stand_in = tmp_path / "ams-sweep"
    monkeypatch.setattr(sweep_binary, "BINARY", stand_in)
    monkeypatch.setattr(sweep_binary, "ensure_built", lambda: None)
    directory = tmp_path / "snapshot"

    def answering(script: str) -> None:
        stand_in.write_text("#!/bin/sh\n" + script)
        stand_in.chmod(0o755)

    answering("echo 'ams-sweep: refused for a reason' >&2\nexit 1\n")
    with pytest.raises(snapshot.SnapshotError, match="^refused for a reason$"):
        snapshot.load(directory)
    for script, expected in (
        ("kill -KILL $$\n", "exited -9 on snapshot-load"),
        ("echo 'ams-sweep: odd' >&2\necho '{}'\n", "wrote an error on a clean snapshot-load exit"),
        ("printf '{}\\n{}\\n'\n", "answered other than one line"),
        (
            'echo \'{"format":"ams-snapshot-load/1","record":{"format":"other"}}\'\n',
            "not an ams-review-snapshot/6 or ams-review-snapshot/7 record",
        ),
        ('echo \'{"format":"ams-snapshot-load/1"}\'\n', "snapshot-load answered"),
    ):
        answering(script)
        with pytest.raises(snapshot_exec.SnapshotAnswerError, match=expected):
            snapshot.load(directory)
    home = tmp_path / "home"
    home.mkdir()
    (home / "0123456789ab").mkdir()
    (home / "0123456789ab" / snapshot.RECORD_NAME).write_text("{}")
    (home / snapshot.CURRENT_NAME).write_text("0123456789ab\n")
    answering("kill -KILL $$\n")
    with pytest.raises(
        SystemExit, match="^the sweep binary failed: the sweep binary exited -9 on snapshot-load"
    ):
        snapshot.main(["show", "--home", str(home)])

    def no_build():
        raise sweep_binary.SweepBuildError("the sweep binary did not build (cargo exited 101):\nerror[E0308]")

    monkeypatch.setattr(sweep_binary, "ensure_built", no_build)
    with pytest.raises(SystemExit, match="^the sweep binary failed: the sweep binary did not build"):
        snapshot.main(["take", "--tables", str(built), "--home", str(tmp_path / "taken")])
    assert not (tmp_path / "taken").exists() or _tree(tmp_path / "taken") == []


# A caller of the take or the install, a process of its own, held at the point the module's argument names: the take of a build whose ss03 head file is a FIFO no one writes, so the binary waits on it with the default configuration staged; the install of a staged directory whose record is such a FIFO. It starts from the dispositions a run started from a terminal inherits, because a suite run inside a detached pass inherits SIGHUP ignored from its `nohup`, and a caller that ignored the test's SIGHUP would never die, and one that started with SIGINT ignored, as a shell script's background job does, would pass it on ignored to the binary.
_CALLER = """
import signal
import sys
from pathlib import Path
from engine.pipeline import fixtures
from engine.review import snapshot
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)
signal.signal(signal.SIGINT, signal.default_int_handler)
what, source, home = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
if what == "take":
    snapshot.take(source, home, spec=fixtures.mini_spec())
else:
    snapshot.install(source, home)
"""


def _running(pid: int) -> bool:
    """Whether the process `pid` is running: neither gone nor a zombie its new parent has not reaped yet."""
    state = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return bool(state) and not state.startswith("Z")


@pytest.mark.parametrize("what", ["take", "install"])
@pytest.mark.parametrize(
    "stop",
    [signal.SIGTERM, signal.SIGHUP, signal.SIGKILL, signal.SIGINT, "group-sigint"],
    ids=["sigterm", "sighup", "sigkill", "sigint", "group-sigint"],
)
def test_a_caller_that_dies_leaves_no_writer_in_the_home(built, tmp_path, what, stop):
    """A caller stopped by SIGTERM, SIGHUP or SIGKILL, as a stopped pass or remake stops it, takes the binary down with it: the binary's lifeline closes with the caller (`snapshot_exec.run`), and it exits within seconds, a take deleting its staging directory and the lock file beside it, so the home holds what it held before and nothing half written, and no writer is left in it. A SIGINT to the caller alone raises `KeyboardInterrupt` in it, which closes the lifeline and waits for the binary to clean up before the caller ends; a terminal's Ctrl-C, a SIGINT to the whole group, reaches the binary too, which takes it as its lifeline closing."""
    home = tmp_path / "home"
    accepted = snapshot.take(built, home, spec=SPEC)
    before = _tree(home)
    if what == "take":
        source = tmp_path / "build"
        shutil.copytree(built, source)
        held = table_module.windows_head_file(source, "ss03")
        held.unlink()
        os.mkfifo(held)
        reached = lambda: any(
            (path / "certificates-default.ndjson.gz").exists() for path in home.glob(".taking-*")
        )  # noqa: E731
    else:
        source = tmp_path / "staged"
        source.mkdir()
        os.mkfifo(source / snapshot.RECORD_NAME)
        reached = lambda: True  # noqa: E731
    caller = subprocess.Popen(
        [sys.executable, "-c", _CALLER, what, str(source), str(home)],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    binary: int | None = None
    try:
        deadline = time.monotonic() + 120
        while binary is None or not reached():
            assert caller.poll() is None, "the caller ended before the binary held"
            assert time.monotonic() < deadline, "the binary never held"
            found = subprocess.run(
                ["pgrep", "-P", str(caller.pid), "-f", f"ams-sweep snapshot-{what}"],
                capture_output=True,
                text=True,
            ).stdout.split()
            binary = int(found[0]) if found else None
            time.sleep(0.05)
        time.sleep(0.3)
        assert _running(binary)
        if stop == "group-sigint":
            os.killpg(caller.pid, signal.SIGINT)
        else:
            os.kill(caller.pid, stop)
        try:
            caller.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail("the caller outlived its stop signal")
        deadline = time.monotonic() + 10
        while _running(binary):
            assert time.monotonic() < deadline, "the binary outlived its caller"
            time.sleep(0.05)
        assert _tree(home) == before and snapshot.current(home) == accepted.directory
    finally:
        if caller.poll() is None:
            caller.kill()
            caller.wait()
        if binary is not None and _running(binary):
            os.kill(binary, signal.SIGKILL)


def test_the_snapshot_builds_are_what_their_writer_writes(tmp_path):
    """Every file checked in under the two small builds of `engine/fixtures/snapshot/` is what `engine/fixtures/make_snapshot.py` writes, byte for byte."""
    make_snapshot.main(tmp_path)
    for build in ("before", "after"):
        written = {
            p.relative_to(tmp_path / build).as_posix(): p.read_bytes() for p in (tmp_path / build).rglob("*")
        }
        held = {
            p.relative_to(make_snapshot.OUT / build).as_posix(): p.read_bytes()
            for p in (make_snapshot.OUT / build).rglob("*")
        }
        assert written == held, build


@pytest.mark.parametrize("build", make_snapshot.FONTS)
def test_the_snapshot_builds_writer_stops_without_a_font_it_copies(build, tmp_path, monkeypatch):
    """Without either of the review corpus fixtures' fonts, the writer names the command that writes them and leaves the builds that are there as they are."""
    monkeypatch.setitem(make_snapshot.FONTS, build, tmp_path / "absent.otf")
    kept = tmp_path / "out" / "before" / "kern.tsv"
    kept.parent.mkdir(parents=True)
    kept.write_text("kept\n")
    with pytest.raises(SystemExit, match="absent.otf is missing: .*engine.fixtures.make_review_corpus"):
        make_snapshot.main(tmp_path / "out")
    assert [path for path in (tmp_path / "out").rglob("*") if path.is_file()] == [kept]
    assert kept.read_text() == "kept\n"


STOPPED_STUB = """
import os, sys, time
lifeline = next(argument for argument in sys.argv if argument.startswith("--lifeline=")).split("=", 1)[1]
sys.stderr.write("go\\n")
sys.stderr.flush()
descriptor = os.open(lifeline, os.O_RDONLY)
while os.read(descriptor, 64):
    pass
if "--finishing" in sys.argv:
    sys.stderr.write("finishing: stub: the lifeline closed; it writes the rest before it ends\\n")
    sys.stderr.flush()
time.sleep(1.5)
open(sys.argv[1], "w").write("done")
sys.stdout.write("{}\\n")
"""


@pytest.mark.parametrize("finishing", [False, True], ids=["before-its-commit", "after-its-commit"])
def test_a_stopped_binary_that_finishes_after_its_commit_is_waited_for(
    finishing, tmp_path, monkeypatch, capsys
):
    """An interrupt closes the binary's lifeline and waits `STOP_GRACE_SECONDS` before it kills the binary, unless the binary says it was stopped after its commit and finishes what follows it (`snapshot_exec.FINISHING_PREFIX`): that one is waited for to its end, and the terminal says why. A stub stands in for the binary: it waits for its lifeline to close, says it finishes or not, and ends after three times the grace given here."""
    stub = tmp_path / "stub.py"
    stub.write_text(STOPPED_STUB, encoding="utf-8")
    done = tmp_path / "done"
    monkeypatch.setattr(snapshot_exec, "STOP_GRACE_SECONDS", 0.5)
    monkeypatch.setattr(sweep_binary, "require_current", lambda: None)
    # A build of the binary itself, by another worker of the suite, holds the real lock for as long as the compiler takes.
    monkeypatch.setattr(sweep_binary, "LOCK_PATH", tmp_path / "relink.lock")
    spawned: list[subprocess.Popen] = []

    def spawn(arguments, *, stdin, stderr=subprocess.PIPE, pass_fds=(), lock_timeout=None):
        process = subprocess.Popen(
            [sys.executable, str(stub), *arguments],
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=stderr,
            pass_fds=tuple(pass_fds),
        )
        spawned.append(process)
        return process

    monkeypatch.setattr(sweep_binary, "spawn", spawn)

    def say(line: str) -> None:
        if line == "go":
            raise KeyboardInterrupt

    arguments = [str(done), *(["--finishing"] if finishing else [])]
    with pytest.raises(KeyboardInterrupt):
        snapshot_exec.run(arguments, None, lifeline=True, say=say, build=False)
    assert spawned and spawned[0].returncode == (0 if finishing else -9)
    assert done.exists() == finishing
    told = capsys.readouterr().err
    assert ("finishes first: finishing: stub" in told) == finishing
