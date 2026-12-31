"""Tests for `engine/tools/build_fonts.py`, the six-font publish: the Senior currency check and copy over a synthetic root whose run_build records each test writes, the build it runs first under `--build`, its run of `ams fonts`, and the fonts' and the glyph-facts sidecar's homes, which `engine/tools/suite_fonts.py` restates for the font suite."""

from __future__ import annotations

import fcntl
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.pipeline import (
    build_exec,
    build_lock,
    compile_exec,
    fingerprint,
    glyph_facts,
    run_build,
    spec_exec,
    table,
)
from engine.tools import ams_program, build_fonts, cycle_paths, skip_keys, suite_fonts
from engine.tools.skip_keys import run_build_skip_files, run_build_skip_fingerprint
from engine.tools.build_fonts import StaleSeniorError
from engine.tools.green_record import mark_artifacts_replaced, record_green

REPO_ROOT = Path(__file__).resolve().parents[1]


def _fake_build(root: Path) -> None:
    """Lay out a synthetic root that holds a passing build: the two fonts, a Stage A record, and a green record over the root's run_build skip key."""
    build_out = root / build_fonts.BUILD_OUT
    build_out.mkdir(parents=True)
    for style, name in build_fonts.SENIOR_SOURCES.items():
        (build_out / name).write_bytes(f"senior {style}".encode())
    (build_out / glyph_facts.FILE_NAME).write_text('{"format": "ams-glyph-facts/1", "glyphs": {}}\n')
    (root / "glyph_data").mkdir()
    (root / "glyph_data" / "script.yaml").write_text("heights: {baseline: 0}\n")
    (root / fingerprint.CONTACT_ALLOW_LABEL).write_text("[]\n")
    stage_a = {"format": fingerprint.STAGE_A_FORMAT, **fingerprint.stage_a(root)}
    (build_out / fingerprint.STAGE_A_FILENAME).write_text(json.dumps(stage_a))
    record_green(cycle_paths.BUILD_GREEN, run_build_skip_fingerprint(root), files=run_build_skip_files(root))


class TestTheSenior:
    def test_the_sources_are_the_files_run_build_writes(self):
        assert REPO_ROOT / build_fonts.BUILD_OUT == run_build.OUT_DIR
        assert list(build_fonts.SENIOR_SOURCES.values()) == [path.name for path in cycle_paths.BUILD_FONTS]

    def test_a_senior_its_green_build_covers_is_copied_under_the_shipped_names_without_its_sidecar(
        self, tmp_path
    ):
        """The fonts alone go to the published directory; the glyph-facts sidecar stays beside the build, where the font suite reads it."""
        root = tmp_path / "root"
        _fake_build(root)
        out = tmp_path / "fonts"
        written = build_fonts.build(out, ("senior",), root)
        assert [path.name for path in written] == [
            "AbbotsMortonSpaceportSansSenior-Regular.otf",
            "AbbotsMortonSpaceportSansSenior-Bold.otf",
        ]
        assert [path.read_bytes() for path in written] == [b"senior Regular", b"senior Bold"]
        assert sorted(path.name for path in out.iterdir()) == sorted(path.name for path in written)

    def test_build_runs_the_senior_build_only_while_the_senior_is_stale(self, tmp_path, monkeypatch):
        """`--build` runs the build command once when the Senior is stale and not at all when it is current, and refuses, naming the command, when the build fails."""
        root = tmp_path / "root"
        _fake_build(root)
        spawned: list[list[str]] = []
        returncodes = [0]

        def fake_run(argv, cwd, check):
            spawned.append(list(argv))
            return SimpleNamespace(returncode=returncodes[0])

        monkeypatch.setattr(build_fonts.subprocess, "run", fake_run)
        build_fonts.build_stale_senior(root)
        assert spawned == []
        staleness = ["its inputs moved"]
        monkeypatch.setattr(
            build_fonts, "senior_staleness", lambda at: staleness.pop(0) if staleness else None
        )
        build_fonts.build_stale_senior(root)
        assert [argv[-2:] for argv in spawned] == [["-m", build_fonts.RUN_BUILD_MODULE]]
        staleness[:] = ["its inputs moved"]
        returncodes[0] = 1
        with pytest.raises(StaleSeniorError, match="failed"):
            build_fonts.build_stale_senior(root)

    def test_build_recompiles_the_font_alone_when_only_a_kern_block_moved(self, tmp_path, monkeypatch):
        """After a kern edit over a build the kern-only pass stands on, `--build` runs that pass, as a cycle plans it, and not the whole build. An edit to anything else a table reads, or a build on disk the pass would refuse, takes the whole build."""

        root = tmp_path / "root"
        _fake_build(root)
        rune = root / "glyph_data" / "runes" / "qsPea.yaml"
        rune.parent.mkdir()
        rune.write_text("rune: qsPea\nstances: {}\nkern:\n- {right: {family: qsBay}, by: -2}\n")
        record_green(
            cycle_paths.BUILD_GREEN, run_build_skip_fingerprint(root), files=run_build_skip_files(root)
        )
        standing = {"base": True, "stage_a": True}
        monkeypatch.setattr(build_fonts, "REPO_ROOT", root)
        monkeypatch.setattr(build_fonts, "kern_only_base_present", lambda: standing["base"])
        monkeypatch.setattr(skip_keys, "stage_a_current", lambda at: standing["stage_a"])
        assert not build_fonts.kern_only_suffices(root)
        rune.write_text(rune.read_text().replace("by: -2", "by: -1"))
        assert build_fonts.kern_only_suffices(root)
        assert not build_fonts.kern_only_suffices(tmp_path / "another-root")
        spawned: list[list[str]] = []

        def fake_run(argv, cwd, check):
            spawned.append(list(argv))
            record_green(
                cycle_paths.BUILD_GREEN, run_build_skip_fingerprint(root), files=run_build_skip_files(root)
            )
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(build_fonts.subprocess, "run", fake_run)
        build_fonts.build_stale_senior(root)
        assert [argv[-3:] for argv in spawned] == [
            ["-m", build_fonts.RUN_BUILD_MODULE, build_fonts.KERN_ONLY_FLAG]
        ]
        rune.write_text(rune.read_text().replace("by: -1", "by: -3"))
        for name in standing:
            standing[name] = False
            assert not build_fonts.kern_only_suffices(root)
            standing[name] = True
        rune.write_text(rune.read_text().replace("stances: {}", "stances: {edited: {}}"))
        assert not build_fonts.kern_only_suffices(root)
        del spawned[:]
        build_fonts.build_stale_senior(root)
        assert [argv[-2:] for argv in spawned] == [["-m", build_fonts.RUN_BUILD_MODULE]]

    @pytest.mark.parametrize("lacking", [None, "stamp", "joins", "joins cut short", "pins", "pins cut short"])
    def test_a_kern_only_pass_is_planned_only_over_a_build_that_holds_what_it_reads(
        self, tmp_path, monkeypatch, lacking
    ):
        """The program refuses a build without its tables' join table or its Manual-pin summary, and a cycle that planned the pass over one would plan it again on every pass."""
        joins, pins = table.joins_path(tmp_path), cycle_paths.BUILD_SUMMARY_FILES["manual_pins"]
        table.JoinTable(table.TABLE).write_tsv(joins)
        pins.write_text('{"pass": true}')
        if lacking == "joins":
            joins.unlink()
        elif lacking == "joins cut short":
            joins.write_text("")
        elif lacking == "pins":
            pins.unlink()
        elif lacking == "pins cut short":
            pins.write_text('{"pass": tr')
        monkeypatch.setattr(run_build, "OUT_DIR", tmp_path)
        monkeypatch.setattr(run_build, "tables_inputs", lambda: "the sources'")
        monkeypatch.setattr(
            run_build, "serialized_tables", lambda out, inputs: None if lacking == "stamp" else "decision"
        )
        assert build_fonts.kern_only_base_present() is (lacking is None)

    def test_fonts_a_later_run_replaced_are_not_the_green_build_s(self, tmp_path):
        """With a rejected kern edit reverted, nothing has moved since the last green build, but the fonts on disk are the rejected ones, so they are not published."""
        root = tmp_path / "root"
        _fake_build(root)
        assert build_fonts.senior_staleness(root) is None
        mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
        assert "replaced that build's fonts" in (build_fonts.senior_staleness(root) or "")
        with pytest.raises(StaleSeniorError, match="replaced that build's fonts"):
            build_fonts.build(tmp_path / "fonts", ("senior",), root)

    def test_a_senior_replaced_while_mono_and_junior_build_is_not_published(self, monkeypatch, tmp_path):
        """The Senior is current when the command starts, and a kern-only pass publishes a rejected font while Mono and Junior compile. The command looks again before it copies, and stops."""
        root = tmp_path / "root"
        _fake_build(root)

        def overtaken(out_dir, fonts, at):
            mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
            (root / build_fonts.BUILD_OUT / "Senior-Regular.otf").write_bytes(b"rejected")
            return []

        monkeypatch.setattr(build_fonts, "build_mono_and_junior", overtaken)
        with pytest.raises(StaleSeniorError, match="replaced that build's fonts"):
            build_fonts.build(tmp_path / "fonts", root=root)
        assert list((tmp_path / "fonts").iterdir()) == []

    def test_the_senior_is_checked_and_copied_under_the_build_directory_s_lock(self, monkeypatch, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        build_out = root / build_fonts.BUILD_OUT
        lock = build_lock.lock_path(build_out)

        def held():
            if not lock.exists():
                return False
            with lock.open("a") as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
            return False

        seen: list[tuple[str, bool]] = []
        check, copy = build_fonts.require_current_senior, build_fonts._copy_if_changed
        monkeypatch.setattr(
            build_fonts, "require_current_senior", lambda at: seen.append(("check", held())) or check(at)
        )
        monkeypatch.setattr(
            build_fonts, "_copy_if_changed", lambda *paths: seen.append(("copy", held())) or copy(*paths)
        )
        build_fonts.build(tmp_path / "fonts", ("senior",), root)
        assert seen == [("check", False), ("check", True), ("copy", True), ("copy", True)]
        assert not held()

    def test_a_missing_glyph_facts_sidecar_is_named(self, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        (root / build_fonts.BUILD_OUT / glyph_facts.FILE_NAME).unlink()
        assert build_fonts.senior_staleness(root) == f"engine/out/build/{glyph_facts.FILE_NAME} is missing"

    def test_a_program_that_fails_ends_the_command_with_its_message(self, monkeypatch, capsys):
        """A program that does not answer ends the command with exit 1 and its failure, not a traceback and not a refusal of the fonts' sources."""

        def fails(*_arguments, **_rest):
            raise spec_exec.SpecRunError("the spec binary gave no answer")

        monkeypatch.setattr(build_fonts, "build", fails)
        assert build_fonts.main([]) == 1
        assert capsys.readouterr().err == "build_fonts: ams failed: the spec binary gave no answer\n"

    def test_a_moved_gate_side_input_leaves_it_current(self, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        (root / fingerprint.CONTACT_ALLOW_LABEL).write_text("- signature: moved\n")
        assert build_fonts.senior_staleness(root) is None

    def test_a_moved_build_input_refuses_before_anything_is_written_and_names_the_build_command(
        self, tmp_path
    ):
        root = tmp_path / "root"
        _fake_build(root)
        (root / "glyph_data" / "script.yaml").write_text("heights: {baseline: 0, x-height: 5}\n")
        out = tmp_path / "fonts"
        with pytest.raises(StaleSeniorError) as raised:
            build_fonts.build(out, build_fonts.FONTS, root)
        message = str(raised.value)
        assert "glyph_data/script.yaml" in message
        assert build_fonts.RUN_BUILD_COMMAND in message
        assert not out.exists()

    def test_a_missing_font_is_named(self, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        (root / build_fonts.BUILD_OUT / build_fonts.SENIOR_SOURCES["Bold"]).unlink()
        assert build_fonts.senior_staleness(root) == "engine/out/build/Senior-Bold.otf is missing"

    def test_a_build_that_stopped_after_the_green_one_leaves_it_stale(self, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        (root / build_fonts.BUILD_OUT / fingerprint.STAGE_A_FILENAME).unlink()
        assert "holds no Stage A record" in (build_fonts.senior_staleness(root) or "")

    @pytest.mark.parametrize("component", ["code", "data"])
    def test_a_build_of_an_edit_that_was_undone_is_stale(self, tmp_path, component):
        """The key is the sources' again, and the program that made the font was not."""
        root = tmp_path / "root"
        _fake_build(root)
        path = root / build_fonts.BUILD_OUT / fingerprint.STAGE_A_FILENAME
        path.write_text(json.dumps({**json.loads(path.read_text()), component: "the edit's"}))
        assert "an edit that has been undone" in (build_fonts.senior_staleness(root) or "")

    def test_without_a_green_build_on_record_it_is_stale(self, tmp_path):
        root = tmp_path / "root"
        _fake_build(root)
        cycle_paths.BUILD_GREEN.unlink()
        assert build_fonts.senior_staleness(root) == "run_build has no green build on record"


class TestMonoAndJunior:
    """What the command makes of a run of `ams fonts`, over a stand-in for the program; engine/test_build_family.py runs the program itself."""

    @pytest.fixture
    def answers(self, monkeypatch):
        """Give the program's exit status, stdout and stderr, and take the command lines it was run with."""
        ran: list[list[str]] = []

        def answer(status: int, stdout: str, stderr: str) -> list[list[str]]:
            def invoke(arguments):
                ran.append(list(arguments))
                return SimpleNamespace(returncode=status, stdout=stdout.encode(), stderr=stderr.encode())

            monkeypatch.setattr(build_exec, "invoke", invoke)
            return ran

        monkeypatch.setattr(ams_program, "ensure_built", lambda: None)
        return answer

    def test_the_program_reads_the_checkout_and_its_warnings_are_passed_on(self, answers, capsys):
        font = {"style": "Regular", "path": "out/Junior.otf", "glyphs": 1, "bytes": 2, "tables": []}
        ran = answers(
            0, json.dumps({"format": "ams-compile/1", "fonts": [font]}) + "\n", "[warn] one\n[warn] two\n"
        )
        assert build_fonts.build_mono_and_junior(Path("out"), ("junior",), Path("root")) == [
            Path("out/Junior.otf")
        ]
        assert ran == [["fonts", "--root=root", "--out=out", "--only=junior"]]
        assert capsys.readouterr().err == "[warn] one\n[warn] two\n"
        assert build_fonts.build_mono_and_junior(Path("out"), (), Path("root")) == [] and len(ran) == 1

    def test_a_refusal_is_told_from_a_program_that_fails(self, answers, capsys):
        answers(1, "", "[warn] one\nams: the rune files do not load: a.yaml: one\nb.yaml: two\n")
        with pytest.raises(compile_exec.FontCompileError) as refused:
            build_fonts.build_mono_and_junior(Path("out"))
        assert str(refused.value) == "the rune files do not load: a.yaml: one\nb.yaml: two"
        assert capsys.readouterr().err == "[warn] one\n"
        answers(-9, "", "")
        with pytest.raises(ams_program.RunError, match="^the build binary exited -9 on fonts: $"):
            build_fonts.build_mono_and_junior(Path("out"))


def test_the_font_suite_reads_where_this_command_and_run_build_write():
    """The root conftest and gate:make-test's key find the pin fonts through `suite_fonts`, which imports nothing; its directory is the one this command writes into, and its sidecar is the one run_build writes beside the Senior under engine/out/build."""
    assert suite_fonts.fonts_dir(REPO_ROOT) == build_fonts.SITE_DIR
    assert suite_fonts.glyph_facts_path(REPO_ROOT) == run_build.OUT_DIR / glyph_facts.FILE_NAME
