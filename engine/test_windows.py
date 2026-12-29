"""Tests for the window rows the build writes, which later steps load instead of recomputing the fixpoint: the table's head file (`windows-every-set.head.json.gz`) and its rows, held as a base and segments under a windows head (`windows-every-set.tsv.gz.head`, `table`'s module docstring). `run_build.serialized_tables` reads the head file through the one reader, `table.read_windows_head`, to give the conformance sweep and `--gates-only` their glyph inventory. The tests cover what the readers read back, the fingerprint guard that decides whether the files on disk can be loaded, the rows that differ written as segments and their materialized form against a from-scratch build's (#618's decision 48), the routes decisions 74 and 75 settle, among them the `first` route a table with no head takes whatever single file stands at its output's name, and the contract that every reader of a table's head goes through the one reader.

Every fixture is a real build's artifact, because the kernel writes the payload (`write_windows` in `engine/kernel-blood/windows.blood`) and the build binary packs it. A fixture that needs a different stamp rewrites the build's head file and commits its head over it through `restamp`.
"""

import ast
import gzip
import json
import shutil
from pathlib import Path

import pytest

from engine.pipeline import (
    conform,
    fixtures,
    kernel_exec,
    output_sink,
    row_delta,
    run_build,
    spec_load,
    table_build_exec,
)
from engine.pipeline import table as table_module

SPEC = fixtures.mini_spec()
NARROW = spec_load.narrowed(SPEC, ("qsTea", "qsMay", "qsIt"))
REPO_ROOT = Path(__file__).resolve().parent.parent
TABLE = table_module.TABLE


@pytest.fixture(scope="module")
def build_a(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("windows-a")
    tables, digest = table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
    return out_dir, tables, digest


@pytest.fixture(scope="module")
def build_b(tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("windows-b")
    table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
    return out_dir


@pytest.fixture(scope="module")
def narrow_scratch(tmp_path_factory):
    """`NARROW` built from scratch into an empty directory, the reference a build over earlier rows must materialize to."""
    out_dir = tmp_path_factory.mktemp("windows-narrow")
    table_build_exec.build_tables(NARROW, out_dir, inputs="fp-narrow")
    return out_dir


@pytest.fixture(scope="module")
def built():
    """The table built in memory with its rows, which the build's parent never holds, so the artifact is compared with a separate kernel run instead of with itself."""
    return kernel_exec.build_every_set(SPEC)[0]


@pytest.fixture
def written(build_a):
    out_dir, _tables, _digest = build_a
    return out_dir


def _materialized(out_dir) -> bytes:
    return b"".join(table_module.materialized_windows(out_dir, sha256=True))


def _windows_files(out_dir) -> list[str]:
    return sorted(path.name for path in Path(out_dir).glob("windows-*"))


def _head(out_dir) -> row_delta.Head:
    return table_module.windows_head(out_dir)


def restamp(source, dest, inputs, *, commit=True):
    """Copy the table's windows output from `source` to `dest`, its head file rewritten with the head's `inputs` stamp replaced, and, with `commit`, its head committed over it with the new stamps; without, the head stays as it was, as a build that wrote the head file and never committed leaves it."""
    head = _head(source)
    dest.mkdir(parents=True, exist_ok=True)
    for part in head.parts:
        shutil.copyfile(source / part.name, dest / part.name)
    marker, _, record = gzip.decompress(table_module.windows_head_file(source).read_bytes()).partition(b"\t")
    document = json.loads(record)
    document["inputs"] = inputs
    line = marker + b"\t" + json.dumps(document, separators=(",", ":")).encode() + b"\n"
    head_file = table_module.windows_head_file(dest)
    head_file.write_bytes(gzip.compress(line, 1, mtime=0))
    if commit:
        stamps = {
            **head.stamps,
            table_module.INPUTS_STAMP: inputs,
            table_module.HEAD_FILE_STAMP: {
                "name": head_file.name,
                "size": head_file.stat().st_size,
                "sha256": row_delta.file_sha256(head_file),
            },
        }
        fixtures.put_head(
            dest,
            row_delta.Head(
                head.output, head.generation, head.content, stamps, head.base, head.segments, head.merge
            ),
        )
    return dest


class TestRoundTrip:
    def test_the_loaded_table_replays_what_the_fixpoint_enumerated(self, built, written):
        inputs, loaded = table_module.read_materialized_windows(written)
        assert inputs == "fp-sources"
        assert loaded.config == built.config == TABLE
        assert loaded.rules == built.rules
        assert loaded.reachable_cells() == built.reachable_cells()
        assert loaded.identity_guard_rules == built.identity_guard_rules
        assert loaded.cited_provenance == built.cited_provenance
        assert loaded.deep_classes == built.deep_classes
        assert loaded.combinations == built.combinations
        assert [(row.key, row.outcome) for row in loaded.transitions] == [
            (row.key, row.outcome) for row in built.transitions
        ]
        assert [(row.key, row.outcome) for row in loaded.expanded_transitions()] == [
            (row.key, row.outcome) for row in built.expanded_transitions()
        ]

    def test_the_head_alone_answers_which_cells_are_reachable(self, built, written):
        inputs, head = table_module.read_windows_head(written)
        assert inputs == "fp-sources"
        assert head.transitions == ()
        assert head.rules == built.rules
        assert head.reachable_cells() == built.reachable_cells()
        assert table_module.read_windows(table_module.windows_head_file(written), windows=False)[0] == inputs

    def test_the_cells_only_read_keeps_the_cells_and_what_stands_beside_a_boundary_and_nothing_else(
        self, written
    ):
        """The review server's kern routes read the head with `cells_only`: the reachable cells, the cells beside each boundary and the combinations each stands there under, which are all the kern stage reads, the same as the full read gives, with no rule or certificate held beside them."""
        inputs, full = table_module.read_windows_head(written)
        light_inputs, light = table_module.read_windows_head(written, cells_only=True)
        assert light_inputs == inputs
        assert light.reachable_cells() == full.reachable_cells()
        for key in table_module.BESIDE_KEYS:
            assert getattr(light, key) == getattr(full, key), key
        assert light.zwnj_before is not None and light.zwnj_after is not None
        assert light.combinations == full.combinations and light.combinations.sets
        assert (light.rules, light.certificates, light.deep_classes) == ((), (), {})

    def test_the_head_carries_one_certificate_per_rule(self, built, written):
        """The head carries one certificate per rule, in rule order. Each certificate is a token list of rune names, a copy's among them, and the three boundary glyph labels, with no edge or `#NA` token, and contains its rule's input."""
        _inputs, head = table_module.read_windows_head(written)
        assert head.certificates == built.certificates
        assert len(head.certificates) == len(head.rules)
        boundaries = {"space", "uni200C", "periodcentered"}
        for rule, certificate in zip(head.rules, head.certificates):
            assert certificate
            assert all(
                token in boundaries or token.partition("@")[0] in SPEC.runes for token in certificate
            ), certificate
            assert rule.input_glyph.split(".")[0] in certificate, (rule, certificate)

    def test_the_certificates_are_outside_both_digests(self, built):
        from dataclasses import replace

        stripped = replace(built, certificates=())
        assert table_module.windows_digest(stripped) == table_module.windows_digest(built)

    def test_two_builds_of_one_spec_write_the_same_bytes(self, build_a, build_b):
        """Two whole builds of one spec write byte-identical settlement TSVs, join TSVs, head files, windows heads and bases. The check runs over whole builds because the kernel writes the TSVs and the windows payload, and the Python side adds only the gzip wrapper with a zeroed timestamp and the head."""
        first, _tables, _digest = build_a
        assert _windows_files(first) == _windows_files(build_b)
        for path in (table_module.settlement_path(first), table_module.joins_path(first)):
            assert path.read_bytes() == (build_b / path.name).read_bytes(), path.name
        for name in _windows_files(first):
            assert (first / name).read_bytes() == (build_b / name).read_bytes(), name

    def test_the_pack_level_is_outside_what_the_artifact_claims(self, written, tmp_path):
        """Identity is defined on the decompressed bytes, so the compression level can change freely. The base, a whole payload, packed at levels 1 and 9 gives two different files, and both read back to the artifact's stamp and digest."""
        base = written / _head(written).base.name
        repacked = {}
        for level in (1, 9):
            repacked[level] = tmp_path / f"repacked-{level}.tsv.gz"
            with (
                gzip.GzipFile(base, "rb") as source,
                repacked[level].open("wb") as raw,
                gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=level) as packed,
            ):
                shutil.copyfileobj(source, packed)
        assert repacked[1].read_bytes() != repacked[9].read_bytes()
        for path in repacked.values():
            assert table_module.read_windows(path, windows=False)[0] == "fp-sources"
        digests = {
            table_module.windows_digest(table_module.read_windows(path)[1])
            for path in (base, *repacked.values())
        }
        assert len(digests) == 1

    def test_a_file_that_is_not_an_enumeration_is_refused(self, tmp_path):
        path = tmp_path / "not-an-enumeration.tsv.gz"
        with gzip.open(path, "wt") as handle:
            handle.write("# settlement table, config default\n")
        with pytest.raises(ValueError):
            table_module.read_windows(path)


class TestWindowsDigest:
    """`windows_digest` ignores the inputs stamp, which changes with any edit to the fixpoint's inputs, and changes with the rules, the windows, and the deep-class map."""

    def test_the_loaded_table_digests_like_the_built_one(self, built, written):
        _inputs, loaded = table_module.read_materialized_windows(written)
        assert table_module.windows_digest(loaded) == table_module.windows_digest(built)

    def test_the_inputs_stamp_is_outside_the_digest(self, written, tmp_path):
        moved = restamp(written, tmp_path / "moved", "fp-moved")
        assert table_module.read_windows_head(moved)[0] == "fp-moved"
        digests = {
            table_module.windows_digest(table_module.read_materialized_windows(out_dir)[1])
            for out_dir in (written, moved)
        }
        assert len(digests) == 1

    def test_a_moved_window_or_rule_moves_the_digest(self, built):
        from dataclasses import replace

        fewer_windows = replace(built, transitions=built.transitions[:-1])
        fewer_rules = replace(built, rules=built.rules[:-1])
        digests = {table_module.windows_digest(table) for table in (built, fewer_windows, fewer_rules)}
        assert len(digests) == 3

    def test_a_moved_class_map_moves_the_digest(self, built):
        from dataclasses import replace

        assert built.deep_classes
        token, members = next(iter(built.deep_classes.items()))
        moved = replace(built, deep_classes={**built.deep_classes, token: members[:-1]})
        assert table_module.windows_digest(moved) != table_module.windows_digest(built)


class TestFingerprintGuard:
    @pytest.fixture
    def stamped(self, build_a, tmp_path):
        source, _tables, _digest = build_a

        def write(inputs, *, commit=True):
            restamp(source, tmp_path, inputs, commit=commit)
            return tmp_path

        return write

    def test_a_matching_table_loads(self, stamped):
        out_dir = stamped("fp-sources")
        decision = run_build.serialized_tables(out_dir, "fp-sources")
        assert decision is not None and decision.config == TABLE

    def test_a_table_written_from_other_sources_is_refused(self, stamped):
        out_dir = stamped("fp-moved")
        assert run_build.serialized_tables(out_dir, "fp-sources") is None

    def test_a_missing_head_or_head_file_is_refused(self, stamped):
        out_dir = stamped("fp-sources")
        table_module.windows_head_path(out_dir).unlink()
        assert run_build.serialized_tables(out_dir, "fp-sources") is None
        out_dir = stamped("fp-sources")
        table_module.windows_head_file(out_dir).unlink()
        assert run_build.serialized_tables(out_dir, "fp-sources") is None

    def test_an_unreadable_head_or_head_file_is_refused(self, stamped):
        out_dir = stamped("fp-sources")
        table_module.windows_head_file(out_dir).write_bytes(b"not an enumeration")
        assert run_build.serialized_tables(out_dir, "fp-sources") is None
        out_dir = stamped("fp-sources")
        table_module.windows_head_path(out_dir).write_bytes(b"not a head")
        assert run_build.serialized_tables(out_dir, "fp-sources") is None

    def test_a_head_file_its_head_does_not_record_reads_as_a_missing_build(self, stamped):
        """A head file a build wrote and never committed a head over, here one stamped with the very inputs asked for, is not what its head records, so the reader refuses it, and the table reads as a missing build rather than as a current stamp over old rows."""
        out_dir = stamped("fp-old")
        stamped("fp-sources", commit=False)
        head_file = table_module.windows_head_file(out_dir)
        assert table_module.read_windows(head_file, windows=False)[0] == "fp-sources"
        with pytest.raises(ValueError, match="never committed"):
            table_module.read_windows_head(out_dir)
        assert run_build.serialized_tables(out_dir, "fp-sources") is None

    def test_an_empty_directory_rejects_rather_than_raises(self, tmp_path):
        assert run_build.serialized_tables(tmp_path, "fp-sources") is None


class TestBuildStageHandoff:
    """`table_build_exec.build_tables` returns the table's enumeration head and join rows, and the build it runs writes the full enumeration to disk under the stamp of its sources. The window rows never enter this process, which holds only what `read_windows(windows=False)` returns."""

    def test_a_stamped_build_serializes_the_table_and_keeps_no_row(self, build_a):
        out_dir, (decision, joins), digest = build_a
        assert decision.transitions == ()
        assert decision.rules
        assert joins.rows and joins.config == TABLE and joins.sets
        inputs, loaded = table_module.read_materialized_windows(out_dir)
        assert inputs == "fp-sources"
        assert loaded.rules == decision.rules
        assert loaded.transitions
        assert _head(out_dir).stamps[table_module.TABLE_DIGEST_STAMP] == digest

    @pytest.mark.parametrize(
        "other", [conform.OVERLAY_CONFIGS[0], conform.SETTLEMENT_CONFIGS[0], "ss02+ss03"]
    )
    def test_files_named_for_another_table_are_swept(self, build_a, tmp_path, other):
        """The build makes one table, so it removes every file an earlier build left under the name of another, an overlay's, a configuration's or one no configuration is: its tables, its windows head and head file, its parts, and the staging files a killed build left of its head file and its parts, so a snapshot or table diff of the directory never picks them up."""
        out_dir, _tables, _digest = build_a
        output = f"windows-{other}.tsv.gz"
        head_file = tmp_path / f"windows-{other}.head.json.gz"
        stale = [
            tmp_path / f"settlement-{other}.tsv",
            tmp_path / f"joins-{other}.tsv",
            tmp_path / f"{output}.head",
            head_file,
            head_file.with_name(f"{head_file.name}.tmp"),
            tmp_path / row_delta.base_name(output, 0),
            tmp_path / row_delta.segment_name(output, 0, 1),
            tmp_path / f"{row_delta.segment_name(output, 0, 2)}{output_sink.STAGING_SUFFIX}",
        ]
        for path in stale:
            path.write_bytes(b"a table an earlier build left behind\n")
        table_build_exec.build_tables(SPEC, tmp_path, inputs="fp-sources")
        assert not any(path.exists() for path in stale)
        assert _windows_files(tmp_path) == _windows_files(out_dir)

    def test_the_binarys_artifacts_are_what_this_sides_writers_write_back(self, build_a, tmp_path):
        """The kernel writes both TSVs, and the Python writers and `table_digest` must reproduce them. The test reads the enumeration and the join rows back, writes them again, and requires the same bytes and the digest the kernel reported. A difference in rule order between the two sides shows up in the settlement TSV, whose order is the shipped GSUB order."""
        out_dir, _tables, digest = build_a
        _inputs, decision = table_module.read_materialized_windows(out_dir)
        joins = table_module.read_join_tsv(table_module.joins_path(out_dir))
        decision.write_tsv(table_module.settlement_path(tmp_path))
        joins.write_tsv(table_module.joins_path(tmp_path))
        for path in (table_module.settlement_path(tmp_path), table_module.joins_path(tmp_path)):
            assert path.read_bytes() == (out_dir / path.name).read_bytes(), path.name
        assert digest == table_module.table_digest(decision, joins)


class TestTheSegments:
    """A build over earlier rows writes only the rows that differ, as a segment, and its materialized form is the payload a from-scratch build writes, byte for byte, decompressed and packed (#618's decision 48)."""

    def test_a_segment_build_materializes_to_a_from_scratch_payload(self, build_a, narrow_scratch, tmp_path):
        """A build of the whole fixture, a build narrowed to three runes over it, which moves most rows, and a build of the whole fixture again each materialize to what the same spec builds from scratch: the head file's line, the column line and the merged rows, which are the from-scratch base's bytes, decompressed."""
        whole, _tables, _digest = build_a
        out_dir = tmp_path / "tables"
        table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
        for spec, reference, segments in ((NARROW, narrow_scratch, 1), (SPEC, whole, 2)):
            inputs = _head(reference).stamps[table_module.INPUTS_STAMP]
            table_build_exec.build_tables(spec, out_dir, inputs=inputs)
            head = _head(out_dir)
            assert (head.generation, len(head.segments)) == (0, segments)
            materialized = _materialized(out_dir)
            assert materialized == _materialized(reference)
            base = _head(reference).base
            assert materialized == gzip.decompress((reference / base.name).read_bytes())
            assert (
                head.stamps[table_module.TABLE_DIGEST_STAMP]
                == _head(reference).stamps[table_module.TABLE_DIGEST_STAMP]
            )

    def test_an_alphabet_move_writes_a_segment_whatever_its_size_and_the_next_build_folds(
        self, build_a, tmp_path, capsys
    ):
        """An alphabet change re-derives every row, and the windows rows still take a segment (#618's decision 74): a build of the whole fixture over the narrowed one's rows writes a segment whose row bytes pass its base's, with no size test (decision 75). Those row bytes make the fold due, so the next build, of the same spec, folds, and the base is then the materialized form, the from-scratch base's bytes decompressed."""
        out_dir = tmp_path / "tables"
        table_build_exec.build_tables(NARROW, out_dir, inputs="fp-narrow")
        capsys.readouterr()
        table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
        assert "wrote=segment" in capsys.readouterr().out
        head = _head(out_dir)
        (segment,) = head.segments
        assert segment.rows_bytes > head.base.rows_bytes
        before = _materialized(out_dir)
        table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
        output = capsys.readouterr().out
        assert f"pack_windows[{TABLE}]" in output and "wrote=base reason=fold" in output
        folded = _head(out_dir)
        assert (folded.generation, folded.segments) == (1, ())
        whole, _tables, _digest = build_a
        assert gzip.decompress((out_dir / folded.base.name).read_bytes()) == gzip.decompress(
            (whole / _head(whole).base.name).read_bytes()
        )
        assert not list(out_dir.glob(f"{table_module.WINDOWS_OUTPUT}.0.*"))
        assert _materialized(out_dir) == before

    def test_a_single_file_with_no_head_is_left_unread_and_the_build_writes_a_first_base(
        self, build_a, tmp_path, capsys
    ):
        """A single file at the table's output name and no head, as a tree from before the segment format holds one: nothing reads it. The table takes the `first` route and writes its whole payload afresh as generation 0's base, as a build into an empty directory does, and the single file, which no head lists and which is not a part, is left as it was."""
        whole, _tables, _digest = build_a
        out_dir = tmp_path / "tables"
        out_dir.mkdir()
        single = out_dir / table_module.WINDOWS_OUTPUT
        single.write_bytes(gzip.compress(_materialized(whole), 1))
        kept = (single.read_bytes(), single.stat().st_ino, single.stat().st_mtime_ns)
        capsys.readouterr()
        table_build_exec.build_tables(SPEC, out_dir, inputs="fp-sources")
        output = capsys.readouterr().out
        assert "segment_routes=0 base_routes=1" in output
        assert output.count("wrote=base reason=first") == 1
        assert (single.read_bytes(), single.stat().st_ino, single.stat().st_mtime_ns) == kept
        head = _head(out_dir)
        assert (head.generation, head.segments) == (0, ())
        assert (out_dir / head.base.name).stat().st_ino != kept[1]
        assert _materialized(out_dir) == _materialized(whole)
        assert run_build.serialized_tables(out_dir, "fp-sources") is not None


# The functions outside engine/pipeline/table.py, the one Python reader of the table's head (`table.read_windows_head`), allowed to name `read_windows`, `windows_head_file` or `_head_file_bytes`, each with what it reads or names them for. None of them reads the table's head from the disk in Python: that is `read_windows_head`'s, which checks the head file against the windows head. The sweep binary reads a build's head file in a reader of its own (`engine/sweep-blood/table_diff.blood`), which makes the same checks and names its own paths, so no Python names the head file to it; its package's own tests hold it to those checks, and `engine/test_review_snapshot.py` holds the snapshot take's refusals to `read_windows_head`'s. `glyph_chain_exec.table_paths` names it to the build binary's glyph chain, whose reader (`engine/build-blood/tables.blood`) makes those checks too and is held to them by that package's tests.
HEAD_NAME_READERS = {
    (
        "engine/pipeline/kernel_exec.py",
        "_built_in_memory",
    ): "the plain payloads of a build into its own scratch directory",
    ("engine/tools/artifact_cycle.py", "table_head_names"): "the head file whose existence it checks",
    (
        "engine/review/kern_routes.py",
        "KernRoutes._table_paths",
    ): "the head file whose signature says whether to read the tables again",
    (
        "engine/pipeline/glyph_chain_exec.py",
        "table_paths",
    ): "the head file it names to the build binary's glyph chain, which checks it against its head's stamps as `_head_file_bytes` does",
    (
        "engine/tools/sweep_facts_exec.py",
        "table_field",
    ): "the head file it names to the build binary's sweep facts, which reads it as the glyph chain does, checked against its head's stamps as `_head_file_bytes` checks it",
    (
        "engine/fixtures/sweep_commands.py",
        "write_without_rules",
    ): "the head file of a copied build that it writes again without some rules, to make a table that does not read as one for every combination of the sets",
}


def _head_reader_uses(path: Path) -> set[str]:
    """Return the qualified names of the functions in `path` that name `read_windows`, `windows_head_file` or `_head_file_bytes`, other than by defining them, as a name, an attribute or an import, aliased or not."""
    names = {"read_windows", "windows_head_file", "_head_file_bytes"}
    found: set[str] = set()

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, (*scope, child.name))
                continue
            named = (
                child.id
                if isinstance(child, ast.Name)
                else (
                    child.attr
                    if isinstance(child, ast.Attribute)
                    else child.name if isinstance(child, ast.alias) else None
                )
            )
            if named in names:
                found.add(".".join(scope) or "<module>")
            visit(child, scope)

    visit(ast.parse(path.read_text(encoding="utf-8")), ())
    return found


def test_every_reader_of_a_tables_head_goes_through_the_one_reader():
    """The contract the head file stands on: outside engine/pipeline/table.py, no engine/ module but the tests names `read_windows`, `windows_head_file` or `_head_file_bytes`, by a use or an import under any alias, except the readers `HEAD_NAME_READERS` lists with their reasons, and each of those still does, so the list cannot go stale. Every other reader of the table's head reads it through `table.read_windows_head`."""
    from engine.tools import artifact_cycle

    closure = artifact_cycle.engine_gate_closure_files(REPO_ROOT)
    assert (
        closure is not None
    ), "the engine suite's closure needs git, and without it there is nothing to sweep"
    modules = [
        relative
        for relative in closure
        if relative.endswith(".py")
        and relative.startswith("engine/")
        and not Path(relative).name.startswith("test_")
        and Path(relative).name != "conftest.py"
        and relative != "engine/pipeline/table.py"
    ]
    assert "engine/pipeline/run_build.py" in modules, "the sweep reached nothing; the closure moved"
    found = {(relative, scope) for relative in modules for scope in _head_reader_uses(REPO_ROOT / relative)}
    assert found == set(HEAD_NAME_READERS)
