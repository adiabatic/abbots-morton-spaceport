"""The integration driver: runs the full pipeline over the real rune files and writes its artifacts under engine/out/build/.

A bare run is a shell around one process of the build binary, `ams-build run` (engine/build-blood/run_build.blood, which specifies it; engine/pipeline/run_build_exec.py, which writes its request and reads its answer). `full_run` takes the stamps and the keys of the sources, takes back what vouches for the build on disk (`_take_back`), runs the process, and then runs the gates that stay its own over what the process made: the defect gate over the findings its summary lists, the Manual-pin gate and the kern inventory's position check (engine/pipeline/run_build_gates.py). Once those pass it records the Stage A record, the table-reuse record and the green.

The process checks that each ligature stance keeps its outgoing joins, then builds the one decision and join table, `every-set` (`table.TABLE`), which covers every combination of the settlement sets, in one kernel process. That one enumerates and folds it, re-settles every row it reaches over the spec as a check, checks first-match-wins against the rows, writes the TSVs, writes one certificate per rule built from the table's row chains, and writes the window enumeration stamped with the fingerprint of its sources, as the rows that differ from the previous build's where there is one. `--conform-only` takes its glyph inventory from that enumeration's head file and stops with an error when it is stale or missing. The kernel runs only when its input has moved since the last green run: when the table-reuse record a green run leaves under engine/out/build holds the same key (`table_reuse_lines`) and every table file still has the raw digest it records, the build re-stamps the head file with this run's sources instead, and its tables are byte for byte what the kernel would write. Every later stage runs over them as over a build's, the string replay and the shipped-order walk included.

Two branches then run over the tables. The checks of the tables alone (engine/build-blood/table_gates.blood) are the string replay, recorded in `replay_summary.json`, which walks the table's stored rules over every text up to `run_build_exec.REPLAY_MAX_LENGTH` under every combination of the settlement sets (the default over every text, each other over the texts that hold a letter of each of its sets) against the kernel's own settlement; then the witness stage, recorded in `witness_summary.json`, which settles every certificate and checks that its rule fires; beside those two the set-table check (`check_set_table` in engine/build-blood/set_table.blood), which proves that every window a text reaches under each combination has a row that its rules answer and every rule a certificate; and the shipped-order walk, recorded in `emitted_order_summary.json`, over the shipped order and the label context the emission hands it in memory. The other branch makes the fonts (engine/build-blood/after_tables.blood), starting once the windows head is committed. It mints the glyphs (settled cells named by their cell labels, the raw cmap glyphs, the marker, locked and ss10 copies, the glyphs the variation sequences select, and the namer dot pair), runs the kern stage, whose table is `kern.tsv`, runs the defect gates under the reviewed allow-list with every kerned break at its kerned offset (engine/build-blood/glyph_chain.blood), and emits GSUB, whose settlement rules are `every-set`'s, and GPOS (engine/build-blood/emit.blood): the rune feature code, the kern lookup among it, `behavior_classes.json`, the record key `engine/tools/deep_sweep.py` reads, the shipped order and context, and the plan read-back checks the font against. It compiles the font from what it minted and emitted (engine/build-blood/compile.blood): the whole Senior Regular, as `make all` ships it (the rune glyphs with the Latin, Shavian, punctuation and symbol glyphs, the metadata, the variation sequences and the Latin `kern`, `ccmp` and `mark` features of glyph_data/), and Bold beside it as `BOLD_FONT`, which shares Regular's layout tables but for a GPOS of its own where a Latin kern rule names one weight. The gates below shape Regular alone; read-back, over both written fonts, is what holds Bold to the plan and to its own kern rules. It computes the build's intent for the font from the glyph files (engine/build-blood/readback_senior.blood) and reads both written fonts back from their files (engine/build-blood/readback.blood): against the emission's plan, against that intent for its glyphs, advances, cmap and GDEF glyph classes, and the glyph-facts sidecar against its glyph order, with the GSUB's uint16 subtable-offset headroom held to its floor and the settlement lookup's largest packed group to its ceiling in the same parse. Once read-back passes it writes `kern-classes.json`, the kern lookup's classes the conformance sweep checks shaped breaks against, and the sidecar, and then keeps or builds `kern-inventory.json`, the review app's kerning view's data (engine/pipeline/kern_inventory.py). Its `[t] readback` line ends with HEAD's short commit id, the settlement lookup's size figures and the process's resident peak so far, so the timings journal keeps them for every build and `make cycle-timings ARGS='--by-commit'` lists them.

The process answers the first red in serial order (the outgoing check, the tables, their commits, the replay, the witnesses, the set-table check, the shipped order, the glyph chain), whichever of its branches ended first, so a failing build reports what a serial build would.

Settlement-lookup outcomes are `settle.cell_label` names, so the decision-table rules and the compiled glyph set use the same names. The raw cmap glyph for each rune is the bare rune name, drawn as the isolated cell with no curs anchors. Marker, locked, and ss10 copies reuse that drawing. Under ss10 the ss10 input substitution replaces every letter's cmap glyph with its anchor-free `.ss10` copy before formation, so no ligature forms, nothing settles, each letter keeps its own cluster, and every junction is a break. That is why the overlay configuration (`conform.OVERLAY_CONFIGS`) has no table: read-back checks that the ss10 input substitution covers every letter cmap glyph and that the copies appear in no other stage, and the conformance sweep (gate:conform's exhaustive HarfBuzz sweep) sweeps the overlay at `conform.OVERLAY_MAX_LENGTH`.

The split-buffer check runs inside gate:conform's sweep, at maximum length 4 on every build and at maximum length 5 or more through `make conform-deep`. Read-back's boundary-glyphs stage checks the ZWNJ glyph's zero advance and empty outline on the written font bytes, so the conformance sweep does not check them at every shaped slot.

Run as `uv run python -m engine.pipeline.run_build`. The entry (`cli`) refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit, and otherwise hands the command line to `run_build_gates.main`, which parses it and calls `full_run` for a bare run. A bare run by hand reuses the tables on disk as the artifact cycle's build step does whenever the table-reuse record allows it; `--fresh-tables` runs the kernel whatever the record says, and the cycle passes it under its own `--fresh`. `--conform-only` runs only the conformance sweep against the Senior-Regular.otf on disk. `--gates-only` re-runs the defect gate and the Manual-pin gate over the tables and font already on disk, without rebuilding anything. It is the fast way to re-check an edit to a gate-side input: the contact allow-list the defect gate reads, or the gate-side code (`fingerprint.gate_side_paths`: the modules `fingerprint.GATE_SIDE_CODE_MODULES` names). The tables' stamp leaves all of these out (`fingerprint.table_code_paths`; engine/test_build_code_closure.py checks that the build never reaches that code). A `--gates-only` pass records run_build's green when a prior green exists and everything that changed since is gate-side, so the artifact cycle plans this gates-only rerun itself and the pass after it skips run_build.
"""

from __future__ import annotations

import filecmp
import gc
import hashlib
import json
import os
import shutil
import subprocess
import time
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping, NoReturn


from engine.pipeline import (
    after_tables_exec,
    build_exec,
    build_lock,
    compile_exec,
    conform,
    defects,
    fingerprint,
    glyph_chain_exec,
    kern_inventory,
    kernel_exec,
    kernel_io,
    output_sink,
    readback_exec,
    row_delta,
    run_build_exec,
    spec_load,
    table_build_exec,
)
from engine.pipeline import table as table_module
from engine.pipeline.after_tables_exec import BOLD_FONT, REGULAR_FONT
from engine.pipeline.model import (
    ResolvedSpec,
)
from engine.pipeline.spec_load import load_default_spec
from engine.pipeline.table import DecisionTable
from engine.tools import blood_build, console
from engine.tools.peak_rss import process_peak_rss_bytes, rss_token

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "engine" / "out" / "build"
CONTACT_ALLOW_YAML = REPO_ROOT / "engine" / "contact-allow.yaml"


def memo_structure_stamp(spec: ResolvedSpec, root: Path = REPO_ROOT) -> str:
    """Return the table build's structure stamp, the `structure` its `TableBuildRecord` carries: what the kernel reads apart from each rune's content and each predicate class's membership. The kernel reads nothing but the spec dump and its command line (`engine/build-blood/kernel_run.blood` starts it). The lines are the kernel's code (`blood_build.key_lines`), the dumped registry with each class reduced to its name (`_registry_digest`), the rune order, the alphabet with its ligature sequences and the resolved rune-local groups, and the capability features. Every other file of the build reaches the kernel, if at all, only through the dump, or through command-line values that change no table: the width, which the kernel's own tests (engine/kernel-blood/table_build_tests.blood) show changes no table; the schedule flags, which the identity tests in engine/test_kernel_exec.py show change no table; and `--inputs` and `--timings`, which only label or time what the kernel writes. So an edit to the spec loader, to an emitter, to read-back or to run_build.py moves none of these code lines, and it moves the stamp only where it changes the dump or what the stamp's own code in run_build.py and `spec_load.capability_features` compute from it; `replay_structure_stamp` hashes that code instead. The table-reuse record's key holds it beside the dump's own digest and the driver's (`table_reuse_lines`)."""
    from engine.pipeline import spec_load

    lines = [
        f"registry\t{_registry_digest(spec)}",
        "rune_order\t" + ",".join(spec.runes),
        f"structure\t{_classless_structure_digest(spec)}",
        "capabilities\t" + ",".join(spec_load.capability_features(spec)),
        *blood_build.key_lines(root, kernel_exec.PACKAGE),
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _registry_digest(spec: ResolvedSpec) -> str:
    """The SHA-256 of the registry's part of the spec dump (`kernel_io.registry_payload`) with each predicate class reduced to its name, in dump order. Membership stays out, so a rune joining a class leaves the structure stamp where it was. The keys keep the dump's order, because the kernel stores every mapping in that order (engine/kernel-blood/model.blood)."""
    registry = kernel_io.registry_payload(spec.registry)
    payload = {**registry, "predicate_classes": list(registry["predicate_classes"])}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _classless_structure_digest(spec: ResolvedSpec) -> str:
    """`spec_load.spec_structure_digest` less the predicate classes: the alphabet with its ligature sequences and the resolved rune-local groups."""
    payload = {
        "runes": {name: list(rune.sequence) if rune.sequence else None for name, rune in spec.runes.items()},
        "groups": {
            name: {group: sorted(members) for group, members in rune.policy.groups.items()}
            for name, rune in spec.runes.items()
            if rune.policy.groups
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


# The definitions of `ams-build` whose reach decides what a table build leaves in its directory (`table_build_code_digest`): `build_telling`, which builds the table or re-stamps the one on disk (the `table-build` part in engine/perf/faults.yaml); `build_tables_command`, which reads a table build's request and the spec dump, runs one, and writes the table-reuse record (`--settle`); and `parse_run_request`, which reads `ams-build run`'s request, its `tables` section among it.
TABLE_DRIVER_ENTRIES = (
    "ams_build.build_telling",
    "ams_build.build_tables_command",
    "ams_build.parse_run_request",
)
# The definitions of `ams-build` whose own file the digest covers without what they reach, which is the whole build: the program's entry, which provides the services the table build runs under, `run`, which hands the command line on and reports a failure, and `dispatch`, which picks the command, and the path of `ams-build run` from its request to `build_telling`, which reads the spec dump, makes the `TableRun` and runs it.
TABLE_DRIVER_HOMES = (
    "ams_build.main",
    "ams_build.run",
    "ams_build.dispatch",
    "ams_build.run_command",
    "ams_build.run_whole_build",
    "ams_build.run_stages",
    "ams_build.run_branches",
)


def table_build_code_digest(root: Path = REPO_ROOT) -> str:
    """Return the digest of the code that makes the tables (`blood_build.reach_lines`): the sources of `ams-build` that `TABLE_DRIVER_ENTRIES` reach and that define `TABLE_DRIVER_HOMES`, every source of the packages `ams-kernel` is built from, the manifests of the packages `ams-build` and `ams-kernel` are built from, the workspace's files, the compiler version and the HarfBuzz line, the pin and the library's command lines. Where the compiler cannot say what the entries reach, it covers every program's sources, as `blood_build.key_lines` gives them. Code the entries do not reach is left out, and none of it writes a table's files. Senior's compile (`engine/build-blood/compile.blood`), its naming tables (`font_names.blood`), read-back and the review code run once the tables are made, over them or the font made from them. `explain`, `probe`, `check-sets` and the builds of Mono and Junior run with no table or only read one. The spec loader, which `ams-spec` alone runs, decides what goes into a table only through the spec dump, which the `spec` line of `table_reuse_lines` hashes. The table-reuse record also holds each table file's SHA-256, which `ams-build build-tables` checks before it reuses them. A home's own file counts and not what it reaches, so an edit to a file the entries do not reach moves no line even where a home's code leads to it. engine/test_blood_code_closure.py holds what the homes name directly outside the files the line hashes to a list of code that writes no table file; what that code reaches in turn is not held. No Python is in it. What Python decides of a table build is in its request, and `table_reuse_lines` says how each part of that is keyed."""
    lines = blood_build.reach_lines(
        root, build_exec.PACKAGE, TABLE_DRIVER_ENTRIES, TABLE_DRIVER_HOMES, whole=(kernel_exec.PACKAGE,)
    )
    return fingerprint.digest_lines(lines)


@dataclass(frozen=True)
class TableBuildRecord:
    """What the timings journal records of a table build into an `out_dir`, so that two builds with the same code and a different alphabet can be paired across an alphabet change: the structure stamp (`memo_structure_stamp`, which hashes the kernel's code, which `code` covers too, beside the dumped registry, the rune order, the alphabet and the capability features, so under one `code` it moves with the spec or with an edit to its own code in run_build.py or to `spec_load.capability_features`, which `code` does not cover), the digest of the code the table build runs (`table_build_code_digest`), the table build's width, and the number of runes in the alphabet. Every build enumerates cold, since none reads a memo an earlier build wrote. `tokens` writes the record as the `key=value` tail of the `[t] kernel_build_tables` line, and `cycle_timings.parse_inner_timings` reads each token back under its key. A run that reuses the tables prints none."""

    structure: str
    code: str
    width: int
    runes: int

    def tokens(self) -> str:
        return " ".join(
            [
                f"structure={self.structure}",
                f"code={self.code}",
                f"width={self.width}",
                f"runes={self.runes}",
            ]
        )


def table_build_record(spec: ResolvedSpec, width: int, root: Path = REPO_ROOT) -> TableBuildRecord:
    """Return the `TableBuildRecord` of a build of `spec` at `width`. `run_request` takes the record before the run starts, so an edit made while the kernel runs cannot give `structure` or `code` a tree the build did not run."""
    return TableBuildRecord(
        structure=memo_structure_stamp(spec, root),
        code=table_build_code_digest(root),
        width=width,
        runes=len(spec.runes),
    )


# The phase lines of the build this invocation ran, for its check line: the kernel's `[t]` lines, the `kernel_build_tables` line with its `TableBuildRecord` tokens and that process's resident peak and peak footprint, then the `readback` line with the settlement lookup's figures and the commit. A cycle's build step parses the same lines from the output it captured, but a standalone check line has none, so `full_run` keeps the ones the run answers here, and `_run_glyph_chain` its own; `run_build_gates.main` empties the list when an invocation starts, and `run_build_gates._record_cli_check` parses it.
_build_phase_lines: list[str] = []


def head_commit(root: Path = REPO_ROOT) -> str | None:
    """Return HEAD's short commit id, or None when git cannot name one. It names the commit the working tree was at, not the tree itself: a build of uncommitted edits, such as the pass made before a commit, records the commit those edits sit on."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True, text=True, check=True
        )
    except OSError, subprocess.CalledProcessError:
        return None
    return result.stdout.strip() or None


TABLE_REUSE_FILENAME = "table-reuse.json"
TABLE_REUSE_FORMAT = "ams-table-reuse/2"


def table_reuse_lines(
    spec_digest: str,
    structure: str,
    root: Path = REPO_ROOT,
    *,
    driver: str | None = None,
) -> dict[str, str]:
    """The table-reuse record's key, one line a component. The rule, stated here alone: the key hashes everything that decides what a table build leaves in its directory, and nothing that does not, so a build whose key is the last green build's may re-stamp the tables on disk, and an edit elsewhere costs no table build. What decides it is the kernel, `ams-build`'s driver of it, and what the request tells them:

    - `format`, the record's form.
    - `spec`, the SHA-256 of the spec dump (`kernel_io.spec_bytes`), which is all the kernel reads beside its command line. An edit to the dump's writer or the spec loader counts by what it changes there.
    - `binary`, the kernel's built binary (`kernel_exec.binary_sha256`), since the C compiler that Blood links with is not pinned.
    - `structure`, the structure stamp (`memo_structure_stamp`), which hashes the kernel package's sources and manifest and the workspace's lock.
    - `driver`, the code of `ams-build`'s table driver and of the kernel, by the sources the compiler says the driver reaches (`table_build_code_digest`), so an edit to code the driver does not reach, such as the font's compile or read-back, moves no line. `driver` gives the line as a build took it before it compiled that binary (`BuildSources`); without it the line is taken here.

    It leaves out the widths, the schedule and the stamp, which change no table (`memo_structure_stamp` names the tests that show it), and the prior parts the kernel merges against, which change only how the rows that differ are written, never the materialized table. `ams-build build-tables` compares the lines with the record's, and `--settle` takes them again once the run is green (engine/build-blood/table_build.blood).
    """
    return {
        "format": TABLE_REUSE_FORMAT,
        "spec": spec_digest,
        "binary": kernel_exec.binary_sha256(),
        "structure": structure,
        "driver": table_build_code_digest(root) if driver is None else driver,
    }


@dataclass(frozen=True)
class BuildSources:
    """What a build records of sources it reads through something else, taken before that reads them: the table driver's digest, before the build binary is compiled, and each rune's, before the spec is loaded. An edit saved in between is then in what the build makes and not in what it records, so the next build takes the source for moved and makes its part again. Taken after, the edit would be recorded as what made tables and texts it never reached, and the next build would reuse them."""

    driver: str
    runes: Mapping[str, str]

    @classmethod
    def on_disk(cls) -> BuildSources:
        return cls(table_build_code_digest(REPO_ROOT), fingerprint.rune_digests(REPO_ROOT))


def glyph_chain_alone(spec: ResolvedSpec, tables_dir: Path, inputs: str) -> glyph_chain_exec.Ran:
    """Run the glyph chain alone in the build binary (`ams-build glyph-chain`, through `glyph_chain_exec.run`) over the table under `tables_dir`, whose windows head carries the stamp `inputs`, as a `--gates-only` pass runs it for its defect gates: the glyph minting, the kern stage and the defect gates under the reviewed allow-list (`CONTACT_ALLOW_YAML`, read here, so an allow-list that does not read fails before the binary runs) with every kerned break at its kerned offset, with the namer dot's drawings (`glyph_chain_exec.namer_dot_glyphs`). It writes no file. A build and a `--kern-only` pass run the same chain inside the after-tables run (`_run_glyph_chain`). The allow-list is in no stamp and no fingerprint component, so blessing a signature re-runs the gates without a rebuild."""
    request = glyph_chain_exec.request_document(
        spec,
        tables_dir,
        inputs,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=defects.read_allow(CONTACT_ALLOW_YAML),
    )
    return glyph_chain_exec.run(spec, request)


def _run_glyph_chain(
    spec: ResolvedSpec,
    out_dir: Path,
    commit: str | None,
    inputs: str,
    *,
    tables_dir: Path | None = None,
    inventory: bool = False,
) -> after_tables_exec.Answer:
    """Run everything a build does once its table is written, over the one under `tables_dir` (`out_dir` when None), whose windows head carries the stamp `inputs`, writing what it makes under `out_dir`: one process of the build binary (`ams-build after-tables`, through `after_tables_exec.run`; engine/build-blood/after_tables.blood specifies each phase, the order of the writes and which of them each refusal comes before). It is handed the namer dot's drawings (`glyph_chain_exec.namer_dot_glyphs`) and the reviewed contact allow-list (`CONTACT_ALLOW_YAML`, read here, so an allow-list that does not read fails before the binary runs). Its phases are the glyph chain with its emission and its compile of Regular and Bold; read-back of the two fonts against the emission's plan and the build's intent, which gives `readback_summary.json`, `kern-classes.json` and the glyph-facts sidecar; and, with `inventory`, the kern inventory, kept or built (engine/pipeline/kern_inventory.py). A whole build makes the same run in its own process (`run_build_exec`), with the shipped-order walks beside it; `kern_only_run` makes it over the tables on disk into a directory of its own, and the accept's remake over the tables it has just written.

    The process's `[phase]`, `[t]` and `[warn]` lines are printed as it writes them, and its `[t] readback` line is kept for run_build's check line (`_build_phase_lines`): it carries `commit` and the settlement lookup's figures, and comes before a failed read-back raises, so a pass that falls through the headroom floor still records its figures. Raises the exception of each class the binary refuses with (`after_tables_exec.REFUSED`), and `after_tables_exec.AfterTablesRunError` for a run that gives no answer.
    """
    allow = defects.read_allow(CONTACT_ALLOW_YAML)

    def say(line: str) -> None:
        console.say(line)
        if line.startswith(f"{console.TIMING}readback "):
            _build_phase_lines.append(line)

    return after_tables_exec.run(
        spec,
        out_dir if tables_dir is None else tables_dir,
        inputs,
        out_dir,
        namer_dots=glyph_chain_exec.namer_dot_glyphs(),
        allow=allow,
        commit=commit,
        inventory=inventory,
        say=say,
    )


REPLAY_SUMMARY = "replay_summary.json"
RUNE_LABEL_PREFIX = "glyph_data/runes/"


def locality_lines(spec: ResolvedSpec, root: Path = REPO_ROOT) -> list[str]:
    """Return the whole-store half of the window-locality key as lines: the non-rune data the tables' stamp covers (the script registry, the schemas, the punctuation), the build side of the pipeline code and the kernel, the cross-rune structure `spec_load.spec_structure_digest` covers (the alphabet and its ligature sequences, the predicate classes' membership, the resolved rune-local groups), and the capability features. While these are unchanged, a window's result depends only on the runes it names. The string replay's stamp is built from these lines. The table build's structure stamp hashes less: the kernel, beside what reaches it through the dump (`memo_structure_stamp`)."""
    from engine.pipeline import spec_load

    lines = [line for line in fingerprint.data_lines(root) if not line.startswith(RUNE_LABEL_PREFIX)]
    lines += fingerprint.path_lines(root, fingerprint.table_code_paths(root))
    lines += blood_build.key_lines(root)
    lines.append(f"structure\t{spec_load.spec_structure_digest(spec)}")
    lines.append("capabilities\t" + ",".join(spec_load.capability_features(spec)))
    return lines


def replay_structure_stamp(spec: ResolvedSpec, root: Path = REPO_ROOT) -> str:
    """Return the hash of everything the string replay's result depends on apart from the rune files: `locality_lines` and the maximum length. While it matches the last passing record's, a build walks only the texts naming a rune whose digest changed, closed under `spec_load.rune_closure`. When it differs, the build walks every text."""
    lines = [*locality_lines(spec, root), f"max_length\t{run_build_exec.REPLAY_MAX_LENGTH}"]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def serialized_tables(out_dir: Path, inputs: str) -> DecisionTable | None:
    """Return the decision table as the build left it under `out_dir`, without the window rows, read from its head file through its windows head (`table.read_windows_head`), or None if the head or head file is missing, unreadable, not what the head records, or was written from sources other than the ones `inputs` names."""
    try:
        stamp, decision = table_module.read_windows_head(out_dir)
    except OSError, ValueError:
        return None
    return decision if stamp == inputs else None


def tables_inputs() -> str:
    """Return the stamp serialized windows carry: `fingerprint.tables_value`, then, while the alphabet switch is set, `alphabet=` and its token (`spec_load.alphabet_token`). The switch changes the alphabet without changing any hashed source, so without the token an enumeration over a small alphabet would look current to a process over the whole one, and the reverse, and the sweep would replay tables the kernel does not produce from that alphabet.

    The stamp covers what the fixpoint reads. The contact allow-list, which is in no fingerprint component, is the defect gate's input, read against tables that are already built, so editing it leaves every enumeration on disk as current as it was, and `--gates-only` can re-check over the tables and font on disk. The same holds for the gate-side code (`fingerprint.gate_side_paths`): the stamp's code half is `fingerprint.table_code_paths`, the pipeline code without it, and engine/test_build_code_closure.py checks that the build never reaches it. These edits are still checked: every one of those labels is in the artifact cycle's run_build key (`artifact_cycle.run_build_skip_lines`), so the green record no longer matches and the gates they feed, the defect gate included, re-run over the artifacts on disk.
    """
    inputs = fingerprint.tables_value(REPO_ROOT)
    alphabet = spec_load.alphabet_token()
    if alphabet is not None:
        inputs = f"{inputs}+{spec_load.ALPHABET_LABEL}={alphabet}"
    return inputs


def _printed_summary(summary: Mapping) -> dict:
    """The `pipeline_summary.json` a run prints: the file's fields but `unmatched_allows`, which lists every allow-list signature no finding matched and which `notes` counts."""
    return {key: value for key, value in summary.items() if key != "unmatched_allows"}


@dataclass(frozen=True)
class _TakenBack:
    """What a full build took back before it started its run (`_take_back`): whether it put the mark on the green record, and the Stage A record's bytes, or None where there was none."""

    marked: bool
    stage_a: bytes | None


def _take_back(out_dir: Path) -> _TakenBack:
    """Take back what vouches for the files under `out_dir` before a run that may replace them: mark the green record as one whose files are being replaced (`green_record.mark_artifacts_replaced`), and delete the Stage A record (`run_build_gates._retract_stage_a`). It comes before the run starts, because the run may end with no answer, killed outright, over files it had begun to replace. Return what `_put_back` needs."""
    from engine.pipeline import run_build_gates
    from engine.tools import cycle_paths
    from engine.tools.green_record import REPLACED_KEY, mark_artifacts_replaced, read_green_record

    record = read_green_record(cycle_paths.BUILD_GREEN)
    try:
        stage_a = (Path(out_dir) / fingerprint.STAGE_A_FILENAME).read_bytes()
    except FileNotFoundError:
        stage_a = None
    mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    run_build_gates._retract_stage_a(out_dir)
    return _TakenBack(record is not None and REPLACED_KEY not in record, stage_a)


def _put_back(out_dir: Path, taken: _TakenBack) -> None:
    """Put back what `_take_back` took, for a run that answered that it changed nothing under `out_dir`: the mark off the green record, unless an earlier run had put it there, and the Stage A record as it was, which is then no other run's to the red this run settles (`run_build_gates._withdraw_overwritten_green`)."""
    from engine.pipeline import run_build_gates
    from engine.tools import cycle_paths
    from engine.tools.green_record import restore_artifacts

    if taken.stage_a is not None:
        output_sink.replace_output(Path(out_dir) / fingerprint.STAGE_A_FILENAME, taken.stage_a.decode())
    if taken.marked:
        restore_artifacts(cycle_paths.BUILD_GREEN)
    run_build_gates._writing_under = None


def _settle_table_reuse(out_dir: Path, spec: ResolvedSpec, lines: Mapping[str, str], pending: object) -> None:
    """Have the build binary write the table-reuse record of the run that answered `pending`, once every gate has passed (`table_build_exec.settle`), under the key as it is now but for the dump's line, which is the run's own `lines`. A run with nothing to settle, and one whose code moved while it ran, leaves no record. A settle that fails leaves none either, with a warning, and never turns the green run red: a missing record costs one run of the kernel."""
    if pending is None:
        return
    current = table_reuse_lines(lines["spec"], memo_structure_stamp(spec))
    try:
        table_build_exec.settle(out_dir, current, pending)
    except build_exec.RunError as error:
        console.warn(f"run_build: green, but the table-reuse record was not written: {error}")


def full_run(
    *,
    started: float,
    lock: build_lock.Held,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    fresh_tables: bool = False,
) -> None:
    """Run a bare `python -m engine.pipeline.run_build` once `run_build_gates.main` has parsed its command line. The build itself is one process of the build binary (`ams-build run`, through `run_build_exec.run`); what surrounds it is here, in this order, all of it while `main` holds the lock on `OUT_DIR` (`lock`; engine/pipeline/build_lock.py), so no other run writes there between the first look at the sources and the last record:

    1. The run_build key, the Stage A values and the digests the tables and the replay are recorded under (`BuildSources`), all taken before the run reads any of what they cover, so an edit saved while it reads or compiles moves the key by the time the green is settled and is never recorded as built.
    2. The spec, both binaries (`table_build_exec.ensure_built`, so a compile after an edit to a program runs beside no process of the build and fails before anything is touched), and the request, whose table-reuse key and record are written here. `fresh_tables` (`--fresh-tables`) asks for the kernel whatever the table-reuse record says.
    3. The mark on the green record and the deletion of the Stage A record (`_take_back`), before the binary starts, in a cycle's child too. A run may be killed outright once it has begun to replace files, and then nothing else says so.
    4. The run, which is handed the lock's descriptor, so that a run this process did not live to stop keeps every other away until it ends. One that answers that it changed nothing, a red of the outgoing check, has both put back (`_put_back`). One that gives no answer, an exit other than 0, leaves both as they are, and its `RunBuildError` propagates with its traceback for `run_build_gates.main` to record, as does a stage that failed without finding anything. Any other red is recorded with its message and exits with it.
    5. Over a run that passed, the gates that stay here: the defect gate over its summary, the Manual-pin gate and the kern inventory's position check (`run_build_gates.kern_inventory_check_failure`), then the build gate (`artifact_cycle.evaluate_run_build_gate`).
    6. Once they pass, the Stage A record (`run_build_gates._settle_stage_a`), the table-reuse record (`_settle_table_reuse`), unless the key has moved, the green record and the check line, timed from `started`.

    A red of the gates here, over inputs that differ from an unmarked green's only on the gate side, takes the mark back: every stage of the run passed and the build is deterministic, so the files on disk are that green's again. A red of the run's own never does, since a run that does not pass has removed summaries, and perhaps `kern-classes.json`, that the green's build left. A run that goes red anywhere writes no table-reuse record, so the run after it, a fix's or a revert's, runs the kernel. The gates it calls are in engine/pipeline/run_build_gates.py, outside the tables' stamp, but this function stays here, inside it: `--gates-only` never runs it, so a build-side check added here must restamp the tables rather than earn a green without running.
    """
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
        _defect_gate_failure,
        evaluate_run_build_gate,
        gates_only_rerun,
        read_green_record,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_GREEN
    from engine.tools.green_record import restore_artifacts

    def run_build_key() -> str:
        return run_build_skip_fingerprint(REPO_ROOT)

    before = run_build_key()
    rebuilds_green = (
        gates_only_rerun(read_green_record(BUILD_GREEN), run_build_skip_files(REPO_ROOT)) is not None
    )

    def stop_red(failure: str, see: str = "") -> NoReturn:
        run_build_gates._settle_build_red(before, run_build_key)
        run_build_gates._record_cli_check(run_build_gates._failed_check("build", failure), started)
        raise SystemExit(f"{failure}{see}")

    def stop_gate_red(failure: str, see: str = "") -> NoReturn:
        if rebuilds_green and run_build_key() == before:
            restore_artifacts(BUILD_GREEN)
        stop_red(failure, see)

    stage = fingerprint.stage_a(REPO_ROOT)
    inputs = tables_inputs()
    sources = BuildSources.on_disk()
    commit = head_commit()
    console.phase("spec_load")
    start = time.perf_counter()
    spec = load_default_spec()
    console.timing("spec_load", time.perf_counter() - start)
    table_build_exec.ensure_built()
    request = run_request(
        spec,
        OUT_DIR,
        inputs,
        commit=commit,
        sources=sources,
        kernel_threads=kernel_threads,
        replay_threads=replay_threads,
        fresh_tables=fresh_tables,
    )
    taken = _take_back(OUT_DIR)
    console.phase("run_total")
    start = time.perf_counter()
    answer = run_build_exec.run(request, lock=lock.descriptor)
    console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
    _build_phase_lines.extend(answer.lines)
    if not answer.replaced:
        try:
            _put_back(OUT_DIR, taken)
        except OSError as error:
            console.warn(
                f"the records of the build under {OUT_DIR} could not be put back, so the next pass builds: {error}"
            )
    red = answer.red
    if red is not None:
        if not red.finding:
            raise run_build_exec.RunBuildError(red.message)
        stop_red(red.text)
    summary = answer.summary
    assert summary is not None
    console.say(json.dumps(_printed_summary(summary), indent=2))
    defect_failure = _defect_gate_failure(summary)
    if defect_failure is not None:
        stop_gate_red(defect_failure, "; see pipeline_summary.json")
    console.phase("run_manual_pin_gate")
    start = time.perf_counter()
    pin_gate = run_build_gates.run_manual_pin_gate(spec=spec)
    console.timing("run_manual_pin_gate", time.perf_counter() - start)
    console.say(json.dumps(pin_gate, indent=2))
    pin_failure = run_build_gates.manual_pin_gate_failure(pin_gate)
    if pin_failure is not None:
        stop_gate_red(f"{pin_failure}; see manual_pins_summary.json")
    console.phase("kern_inventory_check")
    start = time.perf_counter()
    inventory_failure = run_build_gates.kern_inventory_check_failure(OUT_DIR, inputs, spec)
    console.timing("kern_inventory_check", time.perf_counter() - start)
    if inventory_failure is not None:
        stop_gate_red(inventory_failure)
    gate = evaluate_run_build_gate(summary, pin_gate)
    if not gate.ok:
        stop_gate_red("; ".join(gate.failures), "; see pipeline_summary.json and manual_pins_summary.json")
    run_build_gates._settle_stage_a(OUT_DIR, stage)
    if run_build_key() == before:
        _settle_table_reuse(OUT_DIR, spec, request["tables"]["reuse"]["lines"], answer.pending)
    run_build_gates._settle_green(
        BUILD_GREEN,
        before,
        True,
        run_build_key,
        "build",
        files_of=lambda: run_build_skip_files(REPO_ROOT),
    )
    run_build_gates._record_cli_check(gate, started)


def run_request(
    spec: ResolvedSpec,
    out_dir: Path,
    inputs: str,
    *,
    commit: str | None,
    sources: BuildSources | None = None,
    kernel_threads: int | None = None,
    replay_threads: int | None = None,
    fresh_tables: bool = False,
) -> dict:
    """The request of a full build of `spec` into `out_dir`, stamped `inputs` (`run_build_exec.request_document`), with the stamps, the digests and the reviewed allow-list (`CONTACT_ALLOW_YAML`) of the sources on disk. The table-reuse key and the build's record are computed here, before the run starts, so an edit made while the kernel runs cannot give either a tree the build did not run. `sources` is what the caller took before it loaded `spec` and compiled the build binary, without which it is taken here."""
    if sources is None:
        sources = BuildSources.on_disk()
    dump = kernel_exec._spec_dump(spec)
    width = table_build_exec.table_build_threads(kernel_threads)
    record = table_build_record(spec, width)
    lines = table_reuse_lines(
        row_delta.file_sha256(dump),
        record.structure,
        driver=sources.driver,
    )
    return run_build_exec.request_document(
        spec,
        dump,
        out_dir,
        inputs,
        record=asdict(record),
        reuse=table_build_exec.Reuse(lines, force=fresh_tables),
        structure=replay_structure_stamp(spec),
        runes=sources.runes,
        allow=defects.read_allow(CONTACT_ALLOW_YAML),
        commit=commit,
        kernel_threads=kernel_threads,
        replay_width=replay_threads,
    )


def failure_text(error: BaseException) -> str:
    """The text a run records on its check line and exits with for `error`: for the build binary's refusal of its input or of a stage (`glyph_chain_exec.GlyphChainError`, the binary's exit 1 with its message), of the compile (`compile_exec.FontCompileError`), of the compiled font read-back reads (`readback_exec.ReadbackRunError`) or of the kern inventory's input or witnesses (`kern_inventory.KernInventoryRefusal`, `kern_inventory.KernInventoryError`), the class's name and the message, in the form `run_build_gates._recording_failure` gives an exception no handler catches; for any other failure, its own message."""
    if isinstance(
        error,
        (
            glyph_chain_exec.GlyphChainError,
            compile_exec.FontCompileError,
            readback_exec.ReadbackRunError,
            kern_inventory.KernInventoryRefusal,
            kern_inventory.KernInventoryError,
        ),
    ):
        return f"{type(error).__name__}: {error}"
    return str(error)


def kern_only_staging() -> Path:
    """The directory this process's `--kern-only` pass runs the glyph chain into: one named by the process id, in a directory beside `OUT_DIR` that holds every such pass's (`kern_only_run` says why the chain runs apart from the build)."""
    return OUT_DIR.with_name(OUT_DIR.name + "-kern-only") / str(os.getpid())


def _empty_kern_only_staging() -> Path:
    """Make `kern_only_staging()` an empty directory and return it. What a failed pass wrote stays until here, its read-back summary included: the directory of every process that has ended is deleted, and one whose process still runs is another pass's and is left alone."""
    staging = kern_only_staging()
    staging.parent.mkdir(parents=True, exist_ok=True)
    for left in staging.parent.iterdir():
        if left.name.isdigit() and not build_lock.process_runs(int(left.name)):
            shutil.rmtree(left, ignore_errors=True)
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    return staging


def _readback_report_at_home(staging: Path) -> None:
    """Rewrite the staged read-back report to name the font at its place under `OUT_DIR`, as a full build's report does, in the form the build binary writes it. A report that is missing or does not read as one naming the staged font is left as it is."""
    path = staging / after_tables_exec.READBACK_SUMMARY
    try:
        report = json.loads(path.read_text())
    except OSError, ValueError:
        return
    if isinstance(report, dict) and report.get("font") == str(staging / REGULAR_FONT):
        path.write_text(json.dumps({**report, "font": str(OUT_DIR / REGULAR_FONT)}, indent=2) + "\n")


def _publish_kern_only(staging: Path, summary: dict) -> dict:
    """Move what a kern-only glyph chain wrote under `staging` into `OUT_DIR`, and return the summary as published. The published summary and read-back report name the fonts at their places there. When any file's bytes change, or the summary's do, the green record is marked first (`green_record.mark_artifacts_replaced`), under a cycle too, so the green of the files being replaced vouches for none of the new ones, whatever the pass or the cycle then makes of its gate. When a file other than the summary changes, the Stage A record and pipeline_summary.json are deleted next, and both are written last, the record as it was after the summary, so a pass killed partway leaves no record over files of two builds and no summary beside a font it does not describe, and the next cycle refuses the build as a gates-only rerun's base (`run_build_gates.gates_only_base`) and rebuilds. A file whose bytes are unchanged is left in place, and a pass that changes none leaves the green as it was."""
    from engine.tools import cycle_paths
    from engine.tools.green_record import mark_artifacts_replaced

    published = {**summary, "font": str(OUT_DIR / REGULAR_FONT)}
    if "bold_font" in summary:
        published["bold_font"] = str(OUT_DIR / BOLD_FONT)
    text = json.dumps(published, indent=2) + "\n"
    _readback_report_at_home(staging)
    summary_path = OUT_DIR / "pipeline_summary.json"
    staged = sorted(path for path in staging.iterdir() if path.is_file() and path.name != summary_path.name)
    # `filecmp.cmp` answers from its cache for a file rewritten at the same size within one tick of the file system's clock.
    filecmp.clear_cache()
    changed = [
        path
        for path in staged
        if not (OUT_DIR / path.name).is_file() or not filecmp.cmp(path, OUT_DIR / path.name, shallow=False)
    ]
    if changed or not summary_path.is_file() or summary_path.read_bytes() != text.encode():
        mark_artifacts_replaced(cycle_paths.BUILD_GREEN)
    if changed:
        stage_a = OUT_DIR / fingerprint.STAGE_A_FILENAME
        vouched = stage_a.read_text() if stage_a.exists() else None
        stage_a.unlink(missing_ok=True)
        summary_path.unlink(missing_ok=True)
        for path in changed:
            output_sink.replace_output(OUT_DIR / path.name, source=path)
        output_sink.replace_output(summary_path, text)
        if vouched is not None:
            output_sink.replace_output(stage_a, vouched)
    else:
        output_sink.replace_output(summary_path, text, keep_if_equal=True)
    shutil.rmtree(staging, ignore_errors=True)
    return published


def kern_only_run(*, started: float) -> None:
    """Run `python -m engine.pipeline.run_build --kern-only`: recompile the font over the tables on disk after an edit that moved only runes' `kern` blocks or the font's non-Quikscript data (`artifact_cycle.kern_only_rebuild`, `fingerprint.font_data_lines`). A kern block reaches no table (the spec dump leaves it out), no settlement and no review unit, and the font data reaches only the glyphs and features no Quikscript text reaches, so this runs the glyph chain alone (`_run_glyph_chain`): the kern stage, the defect gates at the kerned offsets, the emission, the compile and read-back, which give `kern.tsv`, `kern-classes.json`, the glyph-facts sidecar (`glyph_facts.FILE_NAME`), `behavior_classes.json`, Senior-Regular.otf, Senior-Bold.otf and `pipeline_summary.json`, and the kern inventory after them. The inventory depends on no `kern` block, so the run keeps the build's, which is copied beside the staged files first, unless the glyph-name map or a Manual page has moved since it was written or it does not hold what the run resolved (`kern_inventory`), and then writes it anew. The inventory's position check then runs over the staged font and inventory (`run_build_gates.kern_inventory_check_failure`). The string replay, the witness stage, the shipped-order walk and the Manual-pin gate do not run: their summaries stand beside the new font. Once the refusals below have passed, the build binary is built (`build_exec.ensure_built`) before the chain starts.

    It stands on the Stage A record, which it carries forward: it deletes it while it replaces files and then puts it back as it was. It refuses unless the record under `OUT_DIR` matches the sources on disk before it reads anything else (`artifact_cycle.stage_a_current`): a run writes that record only once its gates pass, and every run that rewrites the gate summaries deletes it first, so a matching record shows that the Manual-pin summary beside it is a passing run's over these Stage A inputs. Without it that summary may be a red rerun's, and only a full build can say. It also reads the build a `--gates-only` pass reads and refuses the same way (`run_build_gates.gates_only_base`), and refuses when the Manual-pin summary does not read. The chain compiles the font whole, its layout among it, as a build's does.

    The glyph chain runs into `kern_only_staging()`, a directory of this pass's own, and its files replace the build's only once read-back and the kern inventory's position check have passed (`_publish_kern_only`). So a kern error, an emission or compile error, a read-back divergence, a sidecar that does not cover the font, or any other refusal of the build binary's (`after_tables_exec.REFUSED`), or an inventory the position check refuses, is recorded red, with a message and no traceback, and leaves `OUT_DIR` as it was: the prior font beside the summaries that describe it, and the Stage A record still matching, so the next cycle plans a kern-only rebuild again once the edit is fixed. Nothing the record vouches for changes: the font's `kern` lookup is outside Stage A, and the rest of the font comes from the same tables, runes and code. The run_build key is taken before the pass reads anything it covers and again under the lock the pass publishes under (`build_lock.writing`, which it holds until its green is settled), and when it has moved, the staged font may be of neither state of the sources, so the pass publishes nothing and stops red, naming what moved; it does the same when the Stage A record no longer stands, as when a full build has begun meanwhile. Neither stop says anything against a green, so its red is recorded as `OVERTAKEN_STATUS` and leaves the record, the marked one the pass was restoring included: after a moved kern line the next pass is a kern-only rebuild again. An input edited and put back between the two looks is not seen.

    The defect gates' findings do not hold the publish back: a kern edit that makes two letters overlap or touch, or carries one's stroke past the other's, is published with its red, as a full build leaves the font its gates reject, so whoever is kerning can look at it. The publish marks the green record first, so no later pass takes the rejected font for the last green build's: with the edit reverted the next cycle plans a kern-only rebuild, which puts that build's font back. Once published, the gate is evaluated over the new summary and the standing Manual-pin summary; run_build's green is recorded only when no input but kern lines and font-data lines moved since the last green, or none did and the pass replaced files (`artifact_cycle.kern_only_rebuild`), and otherwise the pass says which input kept it from recording one. It lives here, inside the tables' stamp like `full_run`, because it writes build artifacts.
    """
    from engine.pipeline import run_build_gates
    from engine.tools.artifact_cycle import (
        capped_labels,
        evaluate_run_build_gate,
        font_only_label,
        kern_only_rebuild,
        moved_input_labels,
        read_green_record,
        run_build_skip_files,
        run_build_skip_fingerprint,
    )
    from engine.tools.cycle_paths import BUILD_SUMMARY_FILES, BUILD_GREEN

    def run_build_key() -> str:
        return run_build_skip_fingerprint(REPO_ROOT)

    before = run_build_key()
    current = run_build_skip_files(REPO_ROOT)
    stage = fingerprint.stage_a(REPO_ROOT)
    if fingerprint.read_stage_a(OUT_DIR) != stage:
        run_build_gates._exit_red(
            f"--kern-only carries the Stage A record under {OUT_DIR} forward, and that record is missing or names other sources than the ones on disk, so the Manual-pin summary beside it is not known to be a passing run's over these inputs; run a full build (`uv run python -m engine.pipeline.run_build`)",
            started,
            key=before,
        )
    inputs = tables_inputs()
    base = run_build_gates.gates_only_base(OUT_DIR, inputs)
    if isinstance(base, str):
        run_build_gates._exit_red(
            f"--kern-only recompiles the font over the build on disk, and refuses this one: {base}",
            started,
            key=before,
        )
    path = BUILD_SUMMARY_FILES["manual_pins"]
    try:
        prior_pins = json.loads(path.read_text())
    except OSError, ValueError:
        prior_pins = None
    if not isinstance(prior_pins, dict):
        run_build_gates._exit_red(
            f"no readable {path} — a kern-only rebuild keeps the prior green build's Manual-pin summary, and this build has none; run `uv run python -m engine.pipeline.run_build` first",
            started,
            key=before,
        )
    spec = load_default_spec()
    build_exec.ensure_built()
    staging = _empty_kern_only_staging()
    # The build's inventory, which the staged run keeps when it still holds for these tables, pages and glyph-name map, so the publish leaves the build's in place.
    with suppress(FileNotFoundError):
        shutil.copyfile(
            OUT_DIR / kern_inventory.KERN_INVENTORY_JSON, staging / kern_inventory.KERN_INVENTORY_JSON
        )
    console.phase("run_total")
    start = time.perf_counter()
    try:
        staged = _run_glyph_chain(
            spec,
            staging,
            head_commit(),
            inputs,
            tables_dir=OUT_DIR,
            inventory=True,
        ).summary
    except after_tables_exec.REFUSED as error:
        run_build_gates._exit_red(
            f"{failure_text(error)} (nothing under {OUT_DIR} changed; the chain's output is under {staging})",
            started,
            status="FAILED",
            key=before,
        )
    console.phase("kern_inventory_check")
    checked = time.perf_counter()
    inventory_failure = run_build_gates.kern_inventory_check_failure(staging, inputs, spec)
    console.timing("kern_inventory_check", time.perf_counter() - checked)
    if inventory_failure is not None:
        run_build_gates._exit_red(
            f"{inventory_failure} (nothing under {OUT_DIR} changed; the chain's output is under {staging})",
            started,
            status="FAILED",
            key=before,
        )
    with build_lock.writing(OUT_DIR, "a --kern-only pass"):
        if run_build_key() != before:
            moved = moved_input_labels({"files": current}, run_build_skip_files(REPO_ROOT)) or []
            run_build_gates._exit_red(
                f"an input changed while --kern-only ran{f' ({capped_labels(moved)})' if moved else ''}, so the font under {staging} may not be the sources'; nothing under {OUT_DIR} changed; run it again",
                started,
                status=run_build_gates.OVERTAKEN_STATUS,
                key=None,
            )
        if fingerprint.read_stage_a(OUT_DIR) != stage:
            run_build_gates._exit_red(
                f"the Stage A record under {OUT_DIR} changed while --kern-only ran, so another run_build has written there since this pass read its tables; this pass published nothing",
                started,
                status=run_build_gates.OVERTAKEN_STATUS,
                key=None,
            )
        summary = _publish_kern_only(staging, staged)
        console.timing("run_total", time.perf_counter() - start, rss_token(process_peak_rss_bytes()))
        console.say(json.dumps(_printed_summary(summary), indent=2))
        gate = evaluate_run_build_gate(summary, prior_pins)
        run_build_gates._record_cli_check(gate, started)
        if not gate.ok:
            run_build_gates._settle_build_red(before, run_build_key)
            raise SystemExit("; ".join(gate.failures) + "; see pipeline_summary.json")
        # Read after the publish, so a record the publish marked counts as one to stand on even when no input moved.
        record = read_green_record(BUILD_GREEN)
        if kern_only_rebuild(record, current) is not None:
            run_build_gates._settle_green(
                BUILD_GREEN,
                before,
                True,
                run_build_key,
                "build",
                files_of=lambda: run_build_skip_files(REPO_ROOT),
            )
            return
    labels = moved_input_labels(record, current) or []
    offenders = [label for label in labels if not font_only_label(label)]
    if offenders:
        why = f"these inputs other than kern blocks and font data moved since the last green build, so only a full build can record a green over them: {', '.join(offenders)}"
    elif record is None:
        why = "there is no prior green build for this pass to stand on"
    elif not isinstance(record.get("files"), dict):
        why = "the last green build predates the per-file record this decision is taken over"
    else:
        why = "nothing has moved since the last green build, so that green already stands"
    console.warn(f"run_build: green, but this pass recorded no green — {why}")


def cli() -> None:
    """Run `python -m engine.pipeline.run_build`: refuse while the alphabet switch is set outside the fault kit (`spec_load.small_alphabet_refusal`), before anything is read or written, and otherwise hand the command line to `run_build_gates`, so a bare run, `--gates-only` and `--conform-only` all refuse."""
    from engine.pipeline import run_build_gates

    refusal = spec_load.small_alphabet_refusal("run_build")
    if refusal is not None:
        raise SystemExit(refusal)
    # The batch's large live heap is mostly acyclic, so the collector stays frozen and off for the whole run.
    gc.freeze()
    gc.disable()
    run_build_gates._run_cli()


if __name__ == "__main__":
    cli()
