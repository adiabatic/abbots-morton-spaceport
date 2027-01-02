"""Holds each part of the program that the fault kit's manifest names (`blood_parts` in `engine/perf/faults.yaml`) to what the compiler says its entries reach, the digests of the program's record that cover a part of its code (`driver` and `sweep`, `engine/build-blood/program_record.blood`) to what decides the tables and the font, and some code apart from what it must not run: read-back from the compile it checks, the ligature outgoing check from the font's code, and the font builder from the other packages' ways to start a process.

The files of a Blood package share one namespace and import nothing from each other, so no text names what a file depends on. `blood lint --dead` with entries of its own lists every definition those entries do not reach, and the rest of what `blood map` lists is what they do reach; a file belongs to a part when it defines any of it. Trait impls are left out on both sides, because the compiler lists none as dead. The roster is held in both directions: a file the part reaches and the roster lacks would let a change to the gate's code pass without its faults run again, and one it holds and the part does not reach would run them for nothing.
"""

from __future__ import annotations

import functools
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from engine.tools import ams_program, closure_record, fault_kit

REPO_ROOT = Path(__file__).resolve().parent.parent
PARTS: dict[str, dict[str, list[str]]] = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))[
    fault_kit.PARTS_KEY
]


def _answer(*arguments: str) -> Any:
    """What the compiler answers in JSON, whatever its exit status, which a lint's findings make nonzero."""
    finished = subprocess.run(
        [REPO_ROOT / ams_program.BOOTSTRAP, "blood", "--json", *arguments],
        cwd=REPO_ROOT / "engine",
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return json.loads(finished.stdout)
    except json.JSONDecodeError:
        pytest.fail(f"blood {arguments[0]} answered no JSON: {(finished.stderr or finished.stdout)[-2000:]}")


@pytest.fixture(scope="module")
def listed() -> list[dict[str, str]]:
    """What the compiler lists of the packages: the name, kind and file of every definition, tests and trait impls among them."""
    return _answer("map", *(f"{package}/*.blood" for package in closure_record.PACKAGES), "--names", "--all")


@pytest.fixture(scope="module")
def definitions(listed) -> dict[str, str]:
    """The file of every definition of the packages but their tests and trait impls, by name."""
    return {
        found["name"]: found["file"]
        for found in listed
        if found["kind"] not in ("test", "impl") and not found["file"].endswith(closure_record.TEST_SUFFIX)
    }


@pytest.fixture(scope="module")
def reached(definitions) -> Callable[..., set[str]]:
    """The definitions that the ones it is called with reach."""

    @functools.cache
    def reach(*entries: str) -> set[str]:
        assert set(entries) <= set(definitions)
        dead = _answer("lint", "--dead", *(f"--entry={entry}" for entry in entries))["dead"]
        unreached = {found["name"] for kind in ("dead", "test_only") for found in dead[kind]}
        assert unreached and unreached.isdisjoint(entries)
        return set(definitions) - unreached

    return reach


def _named_in_the_record(name: str) -> frozenset[str]:
    """The definitions a list of `engine/build-blood/program_record.blood` names."""
    source = (REPO_ROOT / "engine/build-blood/program_record.blood").read_text(encoding="utf-8")
    held = re.search(rf"^priv const {name}: \[str; (\d+)\] = \[(.*?)\]$", source, re.M | re.S)
    assert held is not None
    names = frozenset(re.findall(r'"([^"]+)"', held[2]))
    assert len(names) == int(held[1])
    return names


@pytest.fixture(scope="module")
def covered(definitions, reached) -> Callable[[str], set[str]]:
    """What a digest of the record covers, but for the impls, of which it covers every one: the digest of the tables' code by `TABLE`, and that of the font's and its sweep's by `SWEEP`. It is the kernel's package but for the files that only a check runs (`CHECK_ONLY_KERNEL_FILES`), what the digest's entries reach, and every definition in the file of one of its homes."""

    def of(digest: str) -> set[str]:
        homes = _named_in_the_record(f"{digest}_HOMES")
        assert homes <= set(definitions)
        whole = {definitions[name] for name in homes}
        spared = _named_in_the_record("CHECK_ONLY_KERNEL_FILES")
        held = {
            name
            for name, file in definitions.items()
            if (file.startswith("kernel-blood/") and file not in spared) or file in whole
        }
        return held | reached(*sorted(_named_in_the_record(f"{digest}_ENTRIES")))

    return of


def test_the_kernel_s_files_that_only_a_check_runs_make_no_table_and_no_font(definitions, reached, covered):
    """The digests of the tables' code, of the font's and of the kernel's leave out `CHECK_ONLY_KERNEL_FILES`, so that an edit to the deep re-settle makes no table build and no sweep due. That holds while nothing that makes a table or a font reaches them: not the kernel's command line, which a build's kernels run, nor the entries of either digest. The deep re-settle's own digest (`RESETTLE_ENTRIES`, with the whole kernel and `RESETTLE_FILES`) covers them, since its entries reach them, so its record goes stale with an edit to them."""
    spared = _named_in_the_record("CHECK_ONLY_KERNEL_FILES")
    inside = {name for name, file in definitions.items() if file in spared}
    assert spared <= set(definitions.values()) and inside
    for entries in (
        ("ams_kernel.run",),
        *(sorted(_named_in_the_record(f"{digest}_ENTRIES")) for digest in ("TABLE", "SWEEP")),
    ):
        assert reached(*entries).isdisjoint(inside), entries
    for digest in ("TABLE", "SWEEP"):
        assert covered(digest).isdisjoint(inside), digest
    assert inside <= reached(*sorted(_named_in_the_record("RESETTLE_ENTRIES")))


@pytest.mark.parametrize("part", PARTS)
def test_a_part_lists_exactly_the_files_its_entries_reach(definitions, reached, part):
    files = {f"engine/{definitions[name]}" for name in reached(*PARTS[part]["entries"])}
    assert sorted(files) == PARTS[part]["files"]


# The files of the build package whose definitions any part may use: its errors, the JSON writer and the requests' readers.
SHARED_FILES = {"build-blood/main.blood", "build-blood/pyjson.blood", "build-blood/request_fields.blood"}
# The files of the other packages that read-back and the compile may both use: the readers of a font's bytes, of YAML and of JSON, the JSON writer, and how a message quotes a text.
SHARED_READERS = {
    "kernel-blood": {"json", "main", "text", "unseen", "words"},
    "spec-blood": {"parse", "pytext", "scan", "value", "yaml"},
    "sweep-blood": {"cff", "cff_tables", "charstring", "pyform", "pystr", "reading", "sfnt"},
}


def test_read_back_runs_none_of_the_compiles_code(definitions, reached):
    """Read-back holds the font to an intent it computes by rules it restates, so a fault in the code that made the font cannot hide in the check of it. Of what the glyph chain and its compile run in the build package, read-back uses the package's common files (`SHARED_FILES`) alone, and of what they run in the other packages the readers in `SHARED_READERS`. A fault in one of those files could hide."""
    both = reached(*PARTS["read-back"]["entries"]) & reached(*PARTS["glyph-chain"]["entries"])
    allowed = SHARED_FILES | {
        f"{package}/{name}.blood" for package, names in SHARED_READERS.items() for name in names
    }
    assert {name for name in both if definitions[name] not in allowed} == set()


def test_the_outgoing_check_reaches_none_of_the_fonts_code(definitions, reached):
    """A build runs the ligature outgoing check before it makes the font. The check starts and watches its kernel by the table build's code, and of the code that makes the font or reads it back it uses the package's common files (`SHARED_FILES`) and the names of the tables' formats (`tables.blood`) alone. It reaches neither the tables' gates nor the phases after the tables."""
    outgoing = reached("ams_build.check_outgoing")
    assert "ams_build.execute_kernel" in outgoing
    font = reached(*PARTS["glyph-chain"]["entries"]) | reached(*PARTS["read-back"]["entries"])
    shared = {definitions[name] for name in outgoing & font if definitions[name].startswith("build-blood/")}
    assert shared <= SHARED_FILES | {"build-blood/tables.blood"}
    later = {
        *PARTS["table-gates"]["entries"],
        "ams_build.after_phases",
        "ams_build.kern_inventory_command",
    }
    assert later <= set(definitions) and outgoing.isdisjoint(later)


def test_the_builder_starts_a_process_of_another_package_for_the_sweep_alone(definitions, reached):
    """The kernel's package asks the system's tools for the memory a process holds, and the sweep's package starts its units. `engine/test_blood_sources.py` holds the build package's own code to one start, `start_child`, and these to the files they stand in. `ams conform` runs the sweep's driver in the builder's own process, so its units start there by the sweep's code, under the driver's limits and stops. No build and no other command of the builder reaches either."""
    starts = {"ams_kernel.resident_kb", "ams_sweep.start_on"}
    commands = {
        name for name in definitions if re.fullmatch(r"ams_build\.\w+_command|ams_build\.run_compile", name)
    }
    sweep = "ams_build.conform_command"
    assert starts <= set(definitions) and {sweep, "ams_build.build_command"} < commands
    assert "ams_build.start_child" in reached("ams_build.build_command")
    assert reached(*sorted(commands - {sweep})).isdisjoint(starts)
    assert reached(sweep) & starts == {"ams_sweep.start_on"}


def test_the_tables_digest_covers_the_table_build_and_not_the_font(definitions, reached, covered):
    """The table-reuse key's `driver` line is the record's digest of the code that makes the tables. The code that makes the font, names it, builds Mono and Junior, reads it back or takes the review snapshot is outside it, and so is the code of `ams build` before the run and after it: what it decides of a table is the spec dump, which the key names by itself."""
    tables = covered("TABLE")
    assert reached(*PARTS["table-build"]["entries"]) <= tables
    font = {
        "build-blood/after_tables.blood",
        "build-blood/build_command.blood",
        "build-blood/build_inputs.blood",
        "build-blood/build_stamps.blood",
        "build-blood/cff_write.blood",
        "build-blood/compile.blood",
        "build-blood/departure.blood",
        "build-blood/emit_gsub.blood",
        "build-blood/font_names.blood",
        "build-blood/font_tables.blood",
        "build-blood/junior.blood",
        "build-blood/readback_face.blood",
        "sweep-blood/review_corpus.blood",
        "sweep-blood/snapshot.blood",
    }
    homes = _named_in_the_record("TABLE_HOMES")
    assert font <= set(definitions.values())
    assert font.isdisjoint(definitions[name] for name in tables - homes)


# What the homes of the tables' digest (`TABLE_HOMES`) name and it does not cover: the commands that `main` and `dispatch` hand a command line to, and what hands `ams kernel`'s the descriptor of its lifeline (`run_kernel`); and, of a run, the requests of its parts but the table build's, which hold nothing the table build reads, the parts of its watch and its log that keep no table's files, the outgoing check, and the write of its summary, which comes once the tables are made. None of them writes a table file but `build`, which does so by a home, `run_stages`, whose request holds nothing that changes a table but the spec dump.
TABLE_HOMES_NAME = {
    "ams_build.AfterRequest",
    "ams_build.FileOutcome",
    "ams_build.GateLog.new",
    "ams_build.GateLog.release",
    "ams_build.GatesRequest",
    "ams_build.PlacedSummaries",
    "ams_build.PlacedSummaries.release",
    "ams_build.RunRequest",
    "ams_build.RunWatch.branch",
    "ams_build.RunWatch.parting",
    "ams_build.RunWatch.parts_with",
    "ams_build.RunWatch.put_back",
    "ams_build.build_command",
    "ams_build.check_outgoing",
    "ams_build.conform_command",
    "ams_build.draw_command",
    "ams_build.explain_command",
    "ams_build.fonts_command",
    "ams_build.glyph_chain_command",
    "ams_build.kern_check_command",
    "ams_build.kern_inventory_command",
    "ams_build.probe_command",
    "ams_build.readback_command",
    "ams_build.record_command",
    "ams_build.replace_output",
    "ams_build.replay_command",
    "ams_build.resettle_command",
    "ams_build.run_compile",
    "ams_build.run_kernel",
    "ams_build.status_command",
    "ams_build.sweep_facts_command",
    "ams_spec.run",
    "ams_spec.usage",
    "ams_sweep.Harfbuzz",
    "ams_sweep.run",
    "ams_sweep.write_err",
}
# What the homes of the digest of the font's code (`SWEEP_HOMES`) name and it does not cover: what runs commands of the builder and of `ams sweep` that make no font and sweep none, `ams build` among them, whose stages the entries hold and whose gates and stamps make nothing a sweep reads, what hands `ams kernel`'s command line the descriptor of its lifeline (`run_kernel`), and what `ams conform` finds the checkout and the program by, holds the build by while it reads it, and tells its end by.
SWEEP_HOMES_NAME = {
    "ams_build.BuildLock.reading",
    "ams_build.BuildLock.release",
    "ams_build.CheckEnd.passed",
    "ams_build.CheckEnd.tell",
    "ams_build.Checkout.at",
    "ams_build.StampedCheckout.read",
    "ams_build.build_command",
    "ams_build.build_tables_command",
    "ams_build.checkout_of",
    "ams_build.draw_command",
    "ams_build.explain_command",
    "ams_build.file_mark",
    "ams_build.fonts_command",
    "ams_build.glyph_chain_command",
    "ams_build.kern_check_command",
    "ams_build.kern_inventory_command",
    "ams_build.probe_command",
    "ams_build.readback_command",
    "ams_build.record_command",
    "ams_build.replay_command",
    "ams_build.resettle_command",
    "ams_build.run_compile",
    "ams_build.run_kernel",
    "ams_build.running_program",
    "ams_build.status_command",
    "ams_build.sweep_facts_command",
    "ams_build.switched_alphabet",
    "ams_build.told_standing",
    "ams_spec.run",
    "ams_spec.usage",
    "ams_sweep.accept_apply",
    "ams_sweep.accept_sweep",
    "ams_sweep.harfbuzz_version",
    "ams_sweep.land_command",
    "ams_sweep.review_corpus",
    "ams_sweep.review_status",
    "ams_sweep.run_check_pins",
    "ams_sweep.run_check_texts",
    "ams_sweep.snapshot_install",
    "ams_sweep.snapshot_load",
    "ams_sweep.snapshot_take",
    "ams_sweep.stop_status",
}


# What the deep re-settle's command (`RESETTLE_FILES`) names and the digest of its code does not cover: how it reads its command line and the width, finds the checkout and the program, reads the checkout with its stamps, whose dump is the one `ams_build.BuildInputs.load` makes and whose lines are the record's, says where it stands, writes and drops its record, and tells its end. None of them changes the dump the check settles or what the check finds.
RESETTLE_FILES_NAME = {
    "ams_build.BadUsage",
    "ams_build.CheckEnd",
    "ams_build.CheckEnd.passed",
    "ams_build.CheckEnd.tell",
    "ams_build.Checkout.record",
    "ams_build.FlagWords.next",
    "ams_build.FlagWords.of",
    "ams_build.FlagWords.value",
    "ams_build.GreenRecord",
    "ams_build.GreenRecord.read",
    "ams_build.GreenRecord.write",
    "ams_build.NamedText",
    "ams_build.StampedCheckout",
    "ams_build.StampedCheckout.read",
    "ams_build.StampedCheckout.resettle_standing",
    "ams_build.Standing",
    "ams_build.checkout_of",
    "ams_build.current_as",
    "ams_build.drop_contradicted",
    "ams_build.file_mark",
    "ams_build.flag_count",
    "ams_build.lapsed",
    "ams_build.moved_clause",
    "ams_build.moved_since",
    "ams_build.running_program",
    "ams_build.stated_width",
    "ams_build.switched_alphabet",
    "ams_build.told_standing",
    "ams_build.unknown_flag",
    "ams_sweep.Posix",
    "ams_sweep.write_err",
}


def test_the_deep_resettle_s_command_names_nothing_its_digest_misses_but_what_decides_no_verdict(
    definitions, reached
):
    """The deep re-settle's digest takes its command's file and not what the command reaches, so a definition the command names could change the dump it settles with no digest moving. What the command names directly is in the kernel's package, reached from `RESETTLE_ENTRIES` or in `RESETTLE_FILES`, or is one of `RESETTLE_FILES_NAME`, so a command that names anything else fails here until it is judged."""
    files = _named_in_the_record("RESETTLE_FILES")
    assert files <= set(definitions.values())
    inside = {name for name, file in definitions.items() if file in files}
    covered = {
        name for name, file in definitions.items() if file.startswith("kernel-blood/") or file in files
    }
    covered |= reached(*sorted(_named_in_the_record("RESETTLE_ENTRIES")))
    items = _answer("show", "--callers", "--kind", "all", *sorted(definitions))["items"]
    named = {item["target"] for item in items if inside & {caller["name"] for caller in item["callers"]}}
    assert named - covered == RESETTLE_FILES_NAME


@pytest.mark.parametrize(("digest", "outside"), [("TABLE", TABLE_HOMES_NAME), ("SWEEP", SWEEP_HOMES_NAME)])
def test_the_homes_name_nothing_their_digest_misses_but_what_makes_none_of_it(
    definitions, covered, digest, outside
):
    """A digest covers a home's own file and not what the home reaches, so a definition a home names could change what the program makes with no digest moving. What the homes name directly, by `blood show --callers --kind all`, is covered or is one of these lists, so a home that names anything else fails here until it is judged. What the definitions of a list reach in turn is not held."""
    items = _answer("show", "--callers", "--kind", "all", *sorted(definitions))["items"]
    assert {item["target"] for item in items} == set(definitions)
    homes = _named_in_the_record(f"{digest}_HOMES")
    named = {item["target"] for item in items if homes & {caller["name"] for caller in item["callers"]}}
    assert named - covered(digest) == outside


# The fields of a table build's request (`TableRequest` in engine/build-blood/table_request.blood) that change no table: the program and its lock, the spec dump's name, whose content the key's `spec` line hashes, where the files go and what claims a cycle's fold, the stamp, the width, the limits, the journal's record and the key itself.
REQUEST_FIELDS = {
    "kernel",
    "relink_lock",
    "spec",
    "directory",
    "claims",
    "inputs",
    "threads",
    "limits",
    "record",
    "reuse",
}


def test_a_table_build_s_request_asks_for_nothing_its_key_leaves_out():
    """`ams build` makes the request in code that the tables' digest leaves out, so a field that changes a table needs a line of the key of its own. A new field fails here until it is judged."""
    source = (REPO_ROOT / "engine/build-blood/table_request.blood").read_text(encoding="utf-8")
    held = re.search(r"^pub struct TableRequest \{\n(.*?)^\}", source, re.M | re.S)
    assert held is not None and set(re.findall(r"^    pub (\w+):", held[1], re.M)) == REQUEST_FIELDS


def test_the_fonts_digest_covers_the_parts_that_make_and_sweep_the_font_and_not_the_review(
    definitions, reached, covered
):
    """The record's `sweep` covers everything that makes the tables and the font, reads it back and sweeps it, so an edit to any of it makes the sweeps due. The review's code, the kern recompile, `explain` and `probe` are outside it, and so are the stamps, the digests and the build's gates and kern-only pass."""
    font = covered("SWEEP")
    for part in ("table-build", "glyph-chain", "read-back", "sweep"):
        assert reached(*PARTS[part]["entries"]) <= font, part
    outside = {
        "build-blood/build_command.blood",
        "build-blood/build_stamps.blood",
        "build-blood/explain.blood",
        "build-blood/kern_compile.blood",
        "build-blood/pin_gate.blood",
        "build-blood/probe.blood",
        "spec-blood/digests.blood",
        "sweep-blood/land.blood",
        "sweep-blood/review_corpus.blood",
        "sweep-blood/snapshot.blood",
        "sweep-blood/verdict_store.blood",
    }
    homes = _named_in_the_record("SWEEP_HOMES")
    assert outside <= set(definitions.values())
    assert outside.isdisjoint(definitions[name] for name in font - homes)


def test_every_part_is_named_by_a_gate():
    gates = yaml.safe_load(fault_kit.MANIFEST.read_text(encoding="utf-8"))["gates"]
    assert {part for gate in gates.values() for part in gate.get("blood", [])} == set(PARTS)
