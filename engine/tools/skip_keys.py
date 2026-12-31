"""The keys that say whether a build stage is current, and the green records they are compared with: run_build's skip key and what its moved labels mean (`run_build_skip_lines`, `kern_only_rebuild`, `only_gate_side_moved`, `stage_a_current`), gate:conform's (`conform_skip_fingerprint`), the deep sweep's (`deep_sweep_skip_lines`, `deep_sweep_status`) and the deep replay's (`ReplayDepths`, `record_deep_replay_green`, `deep_replay_status`). The artifact cycle (`engine.tools.artifact_cycle`) plans a pass with them, and run_build, its gates, the font publish (`engine.tools.build_fonts`), the snapshot's green-build check (`engine/review/settled_build.py`) and the deep sweep and replay record and read them through the same functions, so a hand run and a pass agree on what is current.

The module imports neither the cycle driver, the review server nor run_build, since run_build and its gates import it. gate:make-test's key is `engine.tools.make_test_key`, and the engine suite's is `contracts_closure.contracts_closure`. The module is under engine/tools/, outside the code `fingerprint.pipeline_code_paths` hashes, so an edit to it moves no key it computes.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from engine.tools import blood_build, cycle_paths
from engine.tools.green_record import _digest_lines, _record_outcome, artifacts_replaced, read_green_record

if TYPE_CHECKING:
    from engine.pipeline.model import ResolvedSpec

ROOT = Path(__file__).resolve().parents[2]
BEHAVIOR_CLASSES = cycle_paths.BUILD_OUT / "behavior_classes.json"
# The format the build's emission writes that file in (`BEHAVIOR_CLASSES_FORMAT` in engine/build-blood/emit_gsub.blood).
BEHAVIOR_CLASSES_FORMAT = "ams-behavior-classes/1"
CONFORM_MAX_LENGTH_DEFAULT = 4
DEEP_SWEEP_MAX_LENGTH_DEFAULT = 5
# One letter past the build's own replay (`run_build_exec.REPLAY_MAX_LENGTH`), the depth at which a text first puts a letter in the third lookahead slot behind a letter on the left. The deep replay checks that one extra letter, and `make replay-deep ARGS='--max-length 6'` goes deeper on demand.
DEEP_REPLAY_MAX_LENGTH_DEFAULT = 5
# The Python that writes what the glyph chain and the font compile read beside the spec's dump and the tables, which `deep_sweep_skip_lines` hashes beside the Blood code that makes the font and sweeps it (`SWEEP_BLOOD_ENTRIES`): the after-tables run's request, with the glyph files and the fonts' paths (`after_tables_exec`, `compile_exec`) and the choice of those files (`font_sources`), and the glyph chain's part of it, with the runes' kern, cosmetic and variation records and the namer dot's drawings, which that module also reads from their glyph file (`glyph_chain_exec`, `namer_dot_glyphs`). The Blood code holds what turns a build's plan into the font's bytes: the emission that writes the rune feature code and the compile that writes the fonts from it.
COMPILE_CODE_FILES = (
    "engine/pipeline/after_tables_exec.py",
    "engine/pipeline/compile_exec.py",
    "engine/pipeline/font_sources.py",
    "engine/pipeline/glyph_chain_exec.py",
)
# The sweep's own Python, which `deep_sweep_skip_lines` hashes beside the font-compilation code and the Blood code that makes the font and sweeps it, so an edit to any of it reruns gate:conform and makes the deep sweep and its targeted mode due, as an edit to the code that compiles the font does: what decides what the sweeps sweep and what their answers make of the font: the rosters, the maximum lengths and the plan-time check (engine/pipeline/conform.py), the deep sweep's plan, widths, green records and targeted key (engine/tools/deep_sweep.py), and the modules that write the facts' request and the driver's and read their answers (engine/tools/sweep_facts_exec.py, engine/tools/sweep_run_exec.py). The Blood code holds the facts' writer, the unit and the driver.
# What the sweeps also execute and the keys leave out: engine/pipeline/run_build_gates.py, whose sweep half hands the run to `sweep_run_exec.conform_sweep` and reads its summary's `pass` beside the defect gate, the pin gate and the command line, so keying on it would rerun gate:conform for every edit to those (engine/test_run_build_green.py holds the sweep half, and an edit to it reruns the run_build gates as a gate-side label); engine/tools/sweep_binary.py, the build-and-spawn leaf every caller of the sweep binary shares, and engine/tools/blood_build.py, which it builds through and whose `reach_lines` picks the Blood sources these lines hash, which build the binary and decide nothing a sweep finds; and the table build's modules the requests and the plan-time check are written with (`labels.features_for_config` and `labels.spec_alphabet`, `model.settlement_features`, `model.isolated_overlay_active` and `model.raw_rename_map`, `kernel_exec`'s spec dump), which the table build runs too, so an edit to one moves the tables' stamp and the table-reuse key and builds the tables and the font again, with the string replay over them; the sweep keys leave such an edit out as they leave out a rune edit, which also rebuilds both, and key on the rule shapes the build emits instead (`conform_skip_fingerprint` says why). engine/test_build_code_closure.py holds the roster to the closures it names.
SWEEP_CODE_FILES = (
    "engine/pipeline/conform.py",
    "engine/tools/deep_sweep.py",
    "engine/tools/sweep_facts_exec.py",
    "engine/tools/sweep_run_exec.py",
)
# The definitions whose reach `deep_sweep_skip_lines` hashes the Blood sources of (`blood_build.reach_lines`), beside every source of the packages `ams-kernel` is built from, which builds the tables the font is compiled from: `ams-build run`, which builds the tables, compiles Regular and Bold and reads them back (`run_command`); `ams-build after-tables`, which compiles and reads them back in a kern-only pass and in the accept's remake (`after_tables_command`); the facts the sweep reads beside the font (`sweep_facts_command`); the driver (`sweep_run`) and the unit it starts as a process of its own (`sweep_font`); and `ams-spec`, which loads the spec the build and the sweep read (`ams_spec_main.main`); and what the homes (`SWEEP_BLOOD_HOMES`) run before each command of `ams-build` and `ams-sweep`, which reads the command line (`ams_build.read_arguments`, `ams_sweep.unicode_arguments`) and opens the standard streams a parent left closed (`ams_sweep.open_missing_streams`). The review's code, `explain`, `probe`, `check-sets` and the kern recompile of the review's kerning view are outside what they reach, and engine/test_blood_code_closure.py holds that.
SWEEP_BLOOD_ENTRIES = (
    "ams_build.run_command",
    "ams_build.after_tables_command",
    "ams_build.sweep_facts_command",
    "ams_build.read_arguments",
    "ams_sweep.sweep_run",
    "ams_sweep.sweep_font",
    "ams_sweep.open_missing_streams",
    "ams_sweep.unicode_arguments",
    "ams_spec_main.main",
)
# The definitions whose own file `deep_sweep_skip_lines` hashes without what they reach: the entries of `ams-build` and `ams-sweep`, and what hands each one's command line to a command (`run`, `dispatch`). Everything else they name is reached by `SWEEP_BLOOD_ENTRIES`, runs one of the programs' other commands or is one of their usage texts, and engine/test_blood_code_closure.py lists those.
SWEEP_BLOOD_HOMES = (
    "ams_build.main",
    "ams_build.run",
    "ams_build.dispatch",
    "ams_sweep_main.main",
    "ams_sweep.run",
    "ams_sweep.dispatch",
)
# The ledger the spec loader holds the checkout's runes to (`spec_load.DEFAULT_LIGATURE_OMISSIONS_PATH`).
LIGATURE_OMISSIONS_LABEL = "engine/ligature-omissions.yaml"


def run_build_skip_lines(root: Path = ROOT) -> list[str]:
    """Return the per-file `label\\tdigest` lines behind `run_build_skip_fingerprint`: every data input and pipeline module individually (each data input by its prose-insensitive digest, `fingerprint.data_lines`, which leaves out every rune's `kern` block), one line per rune for its `kern` block alone (`fingerprint.kern_lines`, labeled `<rune label>#kern`), one line per file the full font compile reads for its non-Quikscript part (`fingerprint.font_data_lines`, labeled `<label>#font`; glyph_data/punctuation.yaml's, whose data line covers the rest of it, holds only which of its glyphs share a bitmap), the contact allow-list by its own prose-insensitive digest, and uv.lock by its dependency pins (`fingerprint.lock_digest`, which ignores the project's own version block, so a version bump leaves the line unchanged and a fontTools or uharfbuzz bump changes it). The green record stores these lines, so a skip miss can name which input changed, and the pass can check whether every changed label reaches the font alone (`kern_only_rebuild`).

    The allow-list is here and in no fingerprint component. Only the defect gate reads it, so a bless must change this key and should not change the corpus's stamp. A missing allow-list contributes no line, as `path_lines` drops a missing file.

    The ledger of right-facing ligature omissions (`LIGATURE_OMISSIONS_LABEL`) has a line of its own and is in no fingerprint component either: the spec loader refuses the runes over it and takes nothing else from it.

    While the alphabet switch is set, the lines end with its token (`spec_load.alphabet_lines`), so a green over the whole alphabet never covers a small one, nor the reverse; the label is build-side (`gate_side_label`), so a moved token rebuilds. With the switch unset no line is added. No other variable a build reads changes what it makes: the rest are widths, budgets, limits and records of the run.
    """
    from engine.pipeline import fingerprint, spec_load

    lines = fingerprint.data_lines(root)
    lines += fingerprint.kern_lines(root)
    lines += fingerprint.font_data_lines(root)
    allow = root / fingerprint.CONTACT_ALLOW_LABEL
    if allow.is_file():
        lines.append(f"{fingerprint.CONTACT_ALLOW_LABEL}\t{fingerprint.contact_allow_digest(allow)}")
    lines += fingerprint.path_lines(root, [root / LIGATURE_OMISSIONS_LABEL])
    lines += fingerprint.path_lines(root, fingerprint.pipeline_code_paths(root))
    lines.append(f"uv.lock\t{_lock_line_digest(root / 'uv.lock')}")
    lines += spec_load.alphabet_lines()
    lines += blood_build.key_lines(root)
    return lines


def _lock_line_digest(path: Path) -> str:
    """Return `fingerprint.lock_digest`, or `_sha256_path`'s `absent` for a missing lock, which is what the fake repos without one record."""
    from engine.pipeline import fingerprint

    try:
        return fingerprint.lock_digest(path)
    except OSError:
        return "absent"


def _files_of(lines: list[str]) -> dict[str, str]:
    return dict(line.split("\t", 1) for line in lines)


def run_build_skip_files(root: Path = ROOT) -> dict[str, str]:
    return _files_of(run_build_skip_lines(root))


def run_build_skip_fingerprint(root: Path = ROOT) -> str:
    """Return the content key over everything a full run_build reads: the data inputs and pipeline code per file, the contact allow-list the defect gate reads, and uv.lock's dependency pins. A key equal to the recorded green means a rerun would reproduce engine/out/build byte for byte. A different key says only that something changed; which lines changed decides whether the pass runs a full build or a kern-only rebuild (`kern_only_rebuild`)."""
    return _digest_lines(run_build_skip_lines(root))


def capped_labels(entries: list[str], limit: int = 8) -> str:
    """Return a label list for one line of a report, with the entries past `limit` counted instead of printed. The moved-inputs note and the kern-only rebuild's note share it, so both cap the list the same way."""
    shown = ", ".join(entries[:limit])
    return f"{shown} and {len(entries) - limit} more" if len(entries) > limit else shown


def _moved_inputs(record: dict | None, current: dict[str, str]) -> list[tuple[str, str]] | None:
    """Return every input that changed since a green record that stored its per-file lines, as `(label, how)` pairs: changed, then new, then gone, each group sorted. None when the record is absent, has no `files` payload, or has no stored line that differs even though the fingerprint does. `moved_inputs_note` uses the `how` and `moved_input_labels` the bare labels, so neither computes the diff itself."""
    if record is None or not isinstance(record.get("files"), dict):
        return None
    stored = {name: value for name, value in record["files"].items() if isinstance(value, str)}
    moved = [
        (name, "changed") for name in sorted(stored.keys() & current.keys()) if stored[name] != current[name]
    ]
    moved += [(name, "new") for name in sorted(current.keys() - stored.keys())]
    moved += [(name, "gone") for name in sorted(stored.keys() - current.keys())]
    return moved or None


def moved_input_labels(record: dict | None, current: dict[str, str]) -> list[str] | None:
    """Return the bare labels of the inputs that changed since a green record, in `_moved_inputs` order. They are bare because the caller matches each one against `gate_side_label`, and a label with a `(changed)` suffix would match nothing. None when there is no record to compare against or nothing differs."""
    moved = _moved_inputs(record, current)
    return None if moved is None else [name for name, _how in moved]


def gate_side_label(label: str) -> bool:
    """Return whether one `run_build_skip_lines` label names an input the run_build gates read and the build does not. When only such inputs changed since a green build, that build's font is still the one a build would make (`build_fonts.senior_staleness`), and a build of them reuses the tables on disk (`run_build.table_reuse_lines`). Three kinds qualify, and `fingerprint.tables_value` covers none of them, so an enumeration on disk stays current. The contact allow-list (`fingerprint.CONTACT_ALLOW_LABEL`) is read by the defect gate, which reads minted glyphs and mints none. The ligature-omission ledger (`LIGATURE_OMISSIONS_LABEL`) can only make the spec loader refuse the runes. The gate-side code (`fingerprint.GATE_SIDE_CODE_MODULES`, whose comment says what each is) never runs in the table build or the font compile, and engine/test_build_code_closure.py checks that the build never reaches it.

    `uv.lock` is not gate-side, although the tables' stamp does not cover it either. It pins uharfbuzz and fontTools, so a bump can change what HarfBuzz does with the compiled font and what the build's checks read of it, and this must never vouch for a font checked under a different toolchain; the font compile's own toolchain is what the Blood workspace's lock pins, in the tables' stamp. No Blood source is gate-side, one that only a check runs included, so an edit to one rebuilds. Its line covers only the dependency pins (`fingerprint.lock_digest`), so the project's own version bump leaves the line unchanged and never reaches this question.
    """
    from engine.pipeline import fingerprint

    if label in (fingerprint.CONTACT_ALLOW_LABEL, LIGATURE_OMISSIONS_LABEL):
        return True
    return label in fingerprint.GATE_SIDE_CODE_MODULES


def kern_side_label(label: str) -> bool:
    """Return whether one `run_build_skip_lines` label is a rune's kern line (`fingerprint.kern_lines`): the one input that changes the font's `kern` lookup and nothing the tables, the settlement or the review corpus reads. It is not gate-side, because the font must be compiled again."""
    from engine.pipeline import fingerprint

    return label.endswith(fingerprint.KERN_LINE_SUFFIX)


def font_data_label(label: str) -> bool:
    """Return whether one `run_build_skip_lines` label is a font-data line (`fingerprint.font_data_lines`): a file the full font compile reads for its Latin, Shavian and symbol glyphs, its metadata, its Latin kern rules or its glyph names, or which glyphs of glyph_data/punctuation.yaml share a bitmap, which no table, settlement or review unit reads. It is not gate-side, because the font must be compiled again."""
    from engine.pipeline import fingerprint

    return label.endswith(fingerprint.FONT_LINE_SUFFIX)


def font_only_label(label: str) -> bool:
    """Return whether one `run_build_skip_lines` label reaches the font alone: a kern line (`kern_side_label`) or a font-data line (`font_data_label`)."""
    return kern_side_label(label) or font_data_label(label)


def kern_only_rebuild(record: dict | None, current: dict[str, str]) -> list[str] | None:
    """Return the labels that changed since the last green build when every one reaches the font alone (`font_only_label`: a kern line or a font-data line), and None otherwise: no green record, nothing changed, or another input moved. The list is empty when nothing changed but the record is marked (`green_record.artifacts_replaced`): a later run replaced that build's font, and recompiling it over the tables on disk puts it back. The cycle then plans `run_build --kern-only`, which recompiles the font over the tables on disk, and the pass uses this to decide whether it may record a green. The kern blocks feed no table, no settlement and no review unit (`fingerprint.rune_file_digest` leaves them out), and the font data feeds only the non-Quikscript glyphs and the Latin features, which no Quikscript text reaches, so a prior green over every other input vouches for everything but the font, which the child rebuilds and reads back. The rebuild is sound only with two more checks. The build on disk must be one the pass can stand on (`build_fonts.kern_only_base_present`), its tables carrying the stamp of the sources on disk, which is checked again before and after the child (`artifact_cycle.tables_stamped`). And the Stage A record must match the sources on disk (`stage_a_current`), before the plan and before and after the child, because the child keeps the Manual-pin summary it finds, and only a matching record shows it is a passing run's. A red build or a declined Stage A record leaves none, and the cycle then runs a full build."""
    moved = moved_input_labels(record, current)
    if moved is None:
        described = record is not None and isinstance(record.get("files"), dict)
        return [] if described and artifacts_replaced(record) else None
    return moved if all(font_only_label(label) for label in moved) else None


def only_gate_side_moved(record: dict | None, current: dict[str, str]) -> bool:
    """Return whether something moved since the last green build and all of it is gate-side (`gate_side_label`), over a record no run has marked since as one whose files it replaced (`green_record.artifacts_replaced`). A build of such inputs makes the green build's files again, since the build is deterministic and reads none of what moved, so when it goes red at one of its gates, `run_build.full_run` puts back what vouches for them."""
    moved = moved_input_labels(record, current)
    return moved is not None and not artifacts_replaced(record) and all(map(gate_side_label, moved))


def moved_inputs_note(record: dict | None, current: dict[str, str], limit: int = 8) -> str | None:
    """Return which inputs changed since a green record that stored its per-file lines, for the skip-miss message. None in the cases where `_moved_inputs` returns None."""
    moved = _moved_inputs(record, current)
    if moved is None:
        return None
    return capped_labels([f"{name} ({how})" for name, how in moved], limit)


def stage_a_current(root: Path = ROOT) -> bool:
    """Return whether the Stage A record under engine/out/build matches what a pass over the sources on disk would write. A kern-only rebuild runs only over a matching record and carries it forward, since it rewrites nothing the record vouches for but the font's `kern` lookup, which the corpus does not read (`run_build.kern_only_run`). A build deletes the record before it rewrites anything there, and writes back the values it captured before reading its inputs only once its gates pass and those values still hold (`run_build_gates._settle_stage_a`). So a matching record shows that the Manual-pin summary beside it was written by a run whose gates passed over these Stage A inputs, and that the tables and Senior-Regular.otf are the ones that run built (unless an input was edited and reverted while that run ran, which `run_build_gates._settle_stage_a` cannot see: the build may have read the edit, and it records the sources without it).

    The plain run_build skip requires it, so when run_build skips it always holds. Of the inputs the run_build key names (`run_build_skip_lines`), uv.lock, the lines that reach the font alone (`font_only_label`), the contact allow-list and the ligature-omission ledger are outside every Stage A component.
    """
    from engine.pipeline import fingerprint

    recorded = fingerprint.read_stage_a(root / "engine" / "out" / "build")
    return recorded is not None and recorded == fingerprint.stage_a(root)


def conform_skip_lines(root: Path = ROOT, max_length: int = CONFORM_MAX_LENGTH_DEFAULT) -> list[str] | None:
    lines = deep_sweep_skip_lines(root)
    return None if lines is None else [*lines, f"max_length\t{max_length}"]


def conform_skip_files(
    root: Path = ROOT, max_length: int = CONFORM_MAX_LENGTH_DEFAULT
) -> dict[str, str] | None:
    lines = conform_skip_lines(root, max_length)
    return None if lines is None else _files_of(lines)


def conform_skip_fingerprint(root: Path = ROOT, max_length: int = CONFORM_MAX_LENGTH_DEFAULT) -> str | None:
    """Return the content key over what the per-edit sweep tests for, matching the deep sweep's key: the deep sweep's lines (`deep_sweep_skip_lines`: the behavior-class set the build enumerated from the emitted lookup, the font-compilation code in `COMPILE_CODE_FILES`, the glyph-name map, the sweep's own code in `SWEEP_CODE_FILES`, the uharfbuzz version, and the Blood code that makes the font and sweeps it) plus the maximum length, so a green at a shorter maximum length cannot satisfy a longer one. None when no behavior-class sidecar can be read, since what the lookup asks of the shaper is then unknown: the sweep is due and its green is neither recorded nor reused (`green_record.settle_green`).

    The key leaves out the rune digests, the tables' stamp and Senior-Regular.otf's bytes, because a rune edit changes all three on every pass. After the kernel's string replay (`replay-strings`, on every build), what the conformance sweep still checks is how HarfBuzz applies the shapes the emitted lookup gives it, which depends on a rule shape, the code that turns a plan into bytes, and the shaper. An edit that creates no new shape therefore leaves the green standing, and `deep_sweep_skip_lines` says what that green does not vouch for and which checks of every build hold it instead. The class enumeration (`behavior_classes` in `engine/build-blood/emit_gsub.blood`) refuses a formation row, a guard row or a `calt` stage of a shape it gives no token, so a new shape among those always changes the key; a field added to the emission's plan has to be given its tokens there by hand. The accepted cost is that a disagreement only HarfBuzz can see, in a text the kern inventory does not hold, waits for the next code change or deep sweep instead of the next rune edit. The set of texts the conformance sweep shapes is unchanged.
    """
    lines = conform_skip_lines(root, max_length)
    return None if lines is None else _digest_lines(lines)


def deep_sweep_skip_lines(root: Path = ROOT) -> list[str] | None:
    """Return the deep sweep's record key lines: the behavior-class set the build enumerated (engine/out/build/behavior_classes.json, which the build's emission writes: `behavior_classes` in `engine/build-blood/emit_gsub.blood`), the font-compilation code that turns a plan into bytes (`COMPILE_CODE_FILES`), the glyph-name map (postscript_glyph_names.yaml), which the compile builds the font's `cmap` from and which names the glyphs of the code points the sweep looks for, such as `uni200C` for the splitter, the sweep's own Python (`SWEEP_CODE_FILES`, which plans the sweeps and reads their answers; the comment beside it names what the sweeps execute that it leaves out, and why), the shaper version, and the Blood code that makes the font and sweeps it (`blood_build.reach_lines` over `SWEEP_BLOOD_ENTRIES` and `SWEEP_BLOOD_HOMES`, with every source of the kernel's packages, the manifests, the workspace's files, the compiler version and the HarfBuzz line), since an edit to the emission, the compile, the sweep's facts or its unit can change what the sweeps find and must make this sweep and the per-edit sweep due together. The Blood lines hash whole files (`blood_build.reached_sources` says which), so a code edit anywhere in a file that defines something those definitions reach moves a line, and one to a source that defines nothing they reach, holds no trait impl of a type or trait they reach, is outside the kernel's packages and holds none of `SWEEP_BLOOD_HOMES`, such as the review snapshot's, moves none. Where the compiler cannot say what they reach, the lines cover every program's sources (`blood_build.key_lines`). The code is hashed through `fingerprint.path_lines` and the Blood lines, so rewording a docstring or a comment leaves both sweeps' greens valid. None when no build has left a sidecar, in which case the caller should run the cycle before asking whether the deep sweep is due.

    The key leaves out the rune digests and Senior-Regular.otf's bytes, because a rune edit changes both on every pass, and the deep sweep tests HarfBuzz behavior at a depth the per-edit sweep cannot reach. It tests how HarfBuzz applies the set of shapes the emitted lookup gives it, so an edit that creates no new shape leaves its green standing.

    A recorded green, this one's or the per-edit sweep's, says that HarfBuzz applied each of these shapes as settlement does in every text swept over the build that earned it. It says nothing about the rows, the letters or the bytes of the font on disk, because a token names a rule's shape and not the letters in it or the rules around it. Rules of known shapes can still go wrong together over new letters, and other gates hold that on every build:

    - The string replay holds the stored rules to the engine over every text up to its length, and the shipped-order walk holds the order the font tries them in, but neither forms a ligature with the font's lookups.
    - The emission refuses two formations that the font's guarded and plain lookups cannot make as settlement does, as when the last letter of a plain ligature begins a guarded one (`check_formation_order` in `engine/build-blood/emit_gsub.blood`), and the loader refuses a ligature of three letters.
    - Read-back holds the compiled font to the emission's plan, row for row, and its ink to the minted drawings, and simulates no shaping.
    - The kern inventory's position check (`run_build_gates.kern_inventory_check_failure`) shapes every text of the inventory with HarfBuzz over the font just built and holds each glyph's name and place to settlement's, so it shapes the font of a rune edit that leaves both sweeps standing. It reads the texts the inventory holds and no others.

    There is no maximum-length line: a deep sweep runs at any maximum length from the per-edit sweep's 4 up (5 by default), so the depth a green covered is stored in the record's payload and compared with >=. Hashing it into the key would make a length-6 green fail a length-5 question.

    Each class is its own line label, not a shared `class` label with the token as its value, so the per-file map behind the key (`_files_of`, stored in the green record) has one entry per token and `moved_inputs_note` can name the new shape, which is all the "due" report says.
    """
    import importlib.metadata

    from engine.pipeline import fingerprint

    try:
        payload = json.loads((root / BEHAVIOR_CLASSES.relative_to(ROOT)).read_text())
    except OSError, ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("format") != BEHAVIOR_CLASSES_FORMAT:
        return None
    classes = payload.get("classes")
    if not isinstance(classes, list) or not all(isinstance(token, str) for token in classes):
        return None
    lines = [f"class:{token}\tpresent" for token in classes]
    lines += fingerprint.path_lines(
        root,
        [root / rel for rel in (*COMPILE_CODE_FILES, *SWEEP_CODE_FILES, "postscript_glyph_names.yaml")],
    )
    lines.append(f"uharfbuzz\t{importlib.metadata.version('uharfbuzz')}")
    lines += blood_build.reach_lines(
        root,
        "ams-build",
        SWEEP_BLOOD_ENTRIES,
        SWEEP_BLOOD_HOMES,
        whole=("ams-kernel",),
        also=("ams-sweep", "ams-spec"),
    )
    return lines


def deep_sweep_skip_files(root: Path = ROOT) -> dict[str, str] | None:
    lines = deep_sweep_skip_lines(root)
    return None if lines is None else _files_of(lines)


def deep_sweep_skip_fingerprint(root: Path = ROOT) -> str | None:
    lines = deep_sweep_skip_lines(root)
    return None if lines is None else _digest_lines(lines)


def record_deep_sweep_green(
    fingerprint: str, max_length: int, files: dict[str, str] | None = None, path: Path | None = None
) -> int:
    """Write the deep sweep's green record and return the maximum length it records. It stores the maximum length the run swept as well as the key, because the record key ignores depth: `deep_sweep_status` reads the maximum length back to decide whether a run went deep enough for the depth asked about. When the record on disk is a green under the same key at a greater maximum length, the new record keeps that length, so a shallower run over the same shapes (a debugging `--max-length 4`) cannot make a deeper green read as due, and the caller's green line names the length kept. A green under a different key is replaced whatever its depth."""
    path = path if path is not None else cycle_paths.DEEP_SWEEP_GREEN
    existing = read_green_record(path)
    if existing is not None and existing["fingerprint"] == fingerprint:
        recorded = recorded_max_length(existing)
        if isinstance(recorded, int) and recorded > max_length:
            max_length = recorded
    _record_outcome(path, {"fingerprint": fingerprint, "max_length": max_length, "files": files})
    return max_length


@dataclass(frozen=True)
class ReplayDepths:
    """The maximum length a deep replay record (`record_deep_replay_green`) holds each of the replay's walks at, one walk a combination of the stylistic sets (`deep_replay.walks`): `walks[config]` for a walk it names, and `base` for every walk it does not, None where the record holds no claim for the walk. The record stores `base` as `max_length` and `walks` as `walk_max_lengths`, which it leaves out when no walk differs from `base`, so a record without it holds every walk at `max_length`."""

    base: int | None
    walks: Mapping[str, int | None] = field(default_factory=dict)

    @classmethod
    def of_record(cls, record: dict | None) -> ReplayDepths:
        """Read the depths a record holds; a record without them, or with a value that is not a count, holds no claim there."""
        if record is None:
            return cls(None)
        base = recorded_max_length(record)
        stated = record.get("walk_max_lengths")
        named = stated if isinstance(stated, dict) else {}
        return cls(
            base if isinstance(base, int) else None,
            {config: depth if isinstance(depth, int) else None for config, depth in named.items()},
        )

    def of(self, config: str) -> int | None:
        """Return the depth the record holds the walk of `config` at."""
        return self.walks[config] if config in self.walks else self.base

    def claims(self) -> bool:
        """Return whether the record holds any walk at some depth."""
        return self.base is not None or any(depth is not None for depth in self.walks.values())

    def reaches(self, max_length: int) -> bool:
        """Return whether every walk, named or not, is held at `max_length` or deeper."""
        return all(depth is not None and depth >= max_length for depth in (self.base, *self.walks.values()))

    def short_of(self, configs: Iterable[str], max_length: int) -> list[str]:
        """Return the walks of `configs`, in their order, that the record holds shallower than `max_length` or at no depth."""
        return [config for config in configs if (depth := self.of(config)) is None or depth < max_length]

    def without(self, configs: Iterable[str]) -> ReplayDepths:
        """Return these depths with no claim for the walks of `configs`."""
        return ReplayDepths(self.base, {**self.walks, **dict.fromkeys(configs)})

    def describe(self) -> str:
        """Return the depths for a report line: `maximum length 6` when every walk is held at one depth, and otherwise that depth for the walks the record does not name, then each other depth with the walks it holds them at."""

        def length(depth: int | None) -> str:
            return "no maximum length" if depth is None else f"maximum length {depth}"

        by_depth: dict[int | None, list[str]] = {}
        for config, depth in self.walks.items():
            if depth != self.base:
                by_depth.setdefault(depth, []).append(config)
        parts = [length(self.base)]
        for depth, configs in sorted(by_depth.items(), key=lambda item: -1 if item[0] is None else item[0]):
            parts.append(f"{'none' if depth is None else depth} in {capped_labels(sorted(configs))}")
        return "; ".join(parts)

    def shortfall(self, max_length: int) -> str:
        """Return which walks fall short of `max_length`, for a due line that has no list of the walks: every walk, every walk but those named at `max_length` or deeper, or the named walks that are shallower."""
        deep = sorted(
            config for config, depth in self.walks.items() if depth is not None and depth >= max_length
        )
        if self.base is None or self.base < max_length:
            return f"every combination but {capped_labels(deep)}" if deep else "every combination"
        return capped_labels(sorted(config for config in self.walks if config not in deep))


def write_deep_replay_record(
    path: Path, runes: dict[str, str], depths: ReplayDepths, structure: str | None
) -> None:
    """Write the deep replay's record at `path`: the runes' digests (`files`), a fingerprint over them so `read_green_record` reads it like every other record, the depths (`ReplayDepths`), and the structure stamp."""
    lines = [f"{name}\t{digest}" for name, digest in sorted(runes.items())]
    payload: dict = {"fingerprint": _digest_lines(lines), "max_length": depths.base}
    if depths.walks:
        payload["walk_max_lengths"] = dict(sorted(depths.walks.items()))
    _record_outcome(path, {**payload, "structure": structure, "files": runes})


def record_deep_replay_green(
    walked: dict[str, str],
    max_length: int,
    structure: str | None,
    carry: Collection[str] = (),
    path: Path | None = None,
    *,
    covered: Mapping[str, Collection[str]] | None = None,
    walk_max_lengths: Mapping[str, int] | None = None,
) -> ReplayDepths:
    """Write the deep replay's green record (`engine.tools.deep_replay`) and return the depths it records (`ReplayDepths`). The record holds every rune's prose-insensitive digest as a walk covered it (under `files`, so `moved_inputs_note` can name what changed since), the maximum length it holds each walk at, the structure stamp (`structure`, `deep_replay_structure_stamp`), and a fingerprint over the rune lines so `read_green_record` reads it like every other record. A rune the record does not have counts as changed.

    `walked` holds the runes whose texts this walk settled, at the digests the walk read. Each walk took them to `max_length`, or to `walk_max_lengths[config]` for a walk named there, and over every rune of `walked`, or over `covered[config]` for a walk named there, which an empty collection names as a walk this run did not take. `carry` names runes no walk covered whose claims in the record on disk the new record keeps, at the record's digests. In each walk, a rune it covered has the depth it took it to, raised to the depth the record holds that walk at when the rune's digest matches the record's, and a rune it did not cover has the depth the record holds that walk at when the rune's digest matches the record's and no depth otherwise. The record holds each walk at the least depth over its runes, so it never claims a depth some rune lacks (a length-6 family walk beside runes walked only to 5 records 5), and never drops a depth every rune still has (a length-5 walk or deep sweep over runes the record holds at 6 records 6); one rune without a depth leaves that walk no claim. The walks are those the record on disk names and those `covered` or `walk_max_lengths` name, and the record holds every other walk at what the same rule gives a walk that took every rune of `walked` to `max_length`. The structure stamp is the record's identity beside the rune digests, so a record under another structure stamp carries no claim and lends no depth: a change to the kernel, the cross-rune structure or the capability features can change any text's answer. Nothing is carried from a record that holds no walk at any depth or has no digest map.
    """
    path = path if path is not None else cycle_paths.DEEP_REPLAY_GREEN
    existing = read_green_record(path)
    held = ReplayDepths.of_record(existing)
    prior = existing.get("files") if existing is not None else None
    if (
        existing is None
        or not isinstance(prior, dict)
        or not held.claims()
        or existing.get("structure") != structure
    ):
        held, prior = ReplayDepths(None), {}
    took = covered or {}
    lengths = walk_max_lengths or {}
    carried = {name: prior[name] for name in carry if name in prior and name not in walked}
    runes = {**carried, **walked}

    def depth(config: str | None) -> int | None:
        reached = held.base if config is None else held.of(config)
        length = max_length if config is None else lengths.get(config, max_length)
        names = None if config is None else took.get(config)
        found = []
        for name, digest in runes.items():
            same = prior.get(name) == digest
            if name in walked and (names is None or name in names):
                found.append(max(length, reached) if same and reached is not None else length)
            elif same and reached is not None:
                found.append(reached)
            else:
                return None
        return min(found, default=length)

    base = depth(None)
    named = {config: depth(config) for config in sorted({*held.walks, *took, *lengths})}
    depths = ReplayDepths(base, {config: value for config, value in named.items() if value != base})
    write_deep_replay_record(path, runes, depths, structure)
    return depths


def deep_replay_structure_stamp(root: Path | None = None, spec: ResolvedSpec | None = None) -> str:
    """Return the deep replay record's structure stamp: the hash of the kernel package's sources and the workspace's files (`blood_build.key_lines`, which drops the sources' whole-line comments but hashes the manifests and the lock as raw bytes, so a comment-only manifest edit moves the stamp), the cross-rune structure (`spec_load.spec_structure_digest`) and the capability features (`spec_load.capability_features`). `spec` is loaded from the tree at `root` when not given, and the root defaults at call time, as in `deep_replay_green_path`. It leaves out the build-side Python and the non-rune data files, which `run_build.locality_lines` hashes for the build's own replay, so an edit there leaves the deep replay current unless it moves a rune digest or something this stamp hashes. A record under another stamp carries no claim (`record_deep_replay_green`), so `deep_replay_status` reports it due and a walk without `--families` covers every text."""
    from engine.pipeline import kernel_exec, spec_load

    root = Path(ROOT if root is None else root)
    if spec is None:
        spec = spec_load.load_spec(
            root / spec_load.DEFAULT_RUNES_DIR.relative_to(spec_load.REPO_ROOT),
            root / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT),
            root / spec_load.DEFAULT_SCHEMA_DIR.relative_to(spec_load.REPO_ROOT),
        )
    lines = [
        f"structure\t{spec_load.spec_structure_digest(spec)}",
        "capabilities\t" + ",".join(spec_load.capability_features(spec)),
        *blood_build.key_lines(root, kernel_exec.PACKAGE),
    ]
    return _digest_lines(lines)


def recorded_max_length(record: dict) -> object:
    """Return the maximum length a deep sweep or deep replay green record reached: its `max_length` field."""
    return record.get("max_length")


def deep_replay_moved(record: dict | None, runes: dict[str, str]) -> list[str]:
    """Return the runes whose texts the next deep replay has to walk, sorted: every rune whose current prose-insensitive digest differs from the record's, including runes the record never walked. Every rune when there is no record. A rune in the record that no longer exists is ignored, since no text names it."""
    if record is None or not isinstance(record.get("files"), dict):
        return sorted(runes)
    recorded = record["files"]
    return sorted(name for name, digest in runes.items() if recorded.get(name) != digest)


def deep_replay_green_path(root: Path | None = None) -> Path:
    """Return where a tree keeps the deep replay's record: `cycle_paths.DEEP_REPLAY_GREEN` for the live repo, and the same relative place under any other root, so a status for an invented tree never opens the live record. The root defaults at call time, so a test that re-roots the module re-roots this too."""
    live = cycle_paths.DEEP_REPLAY_GREEN
    if root is None or Path(root).resolve() == ROOT.resolve():
        return live
    return Path(root) / "engine" / "out" / live.name


def _deep_replay_command(max_length: int) -> str:
    """Return the bare `make replay-deep` invocation that brings the deep replay current at `max_length`, with `--max-length` when `max_length` is past the walk's default."""
    if max_length > DEEP_REPLAY_MAX_LENGTH_DEFAULT:
        return f"`make replay-deep ARGS='--max-length {max_length}'`"
    return "`make replay-deep`"


def deep_replay_status(
    root: Path | None = None, max_length: int = DEEP_REPLAY_MAX_LENGTH_DEFAULT
) -> tuple[str, str]:
    """Return whether the deep replay is current for the runes and table on disk, as (status, note) for the cycle's one-line report beside the deep sweep's, from its record (`deep_replay_green_path`). `current` means the record has every rune at its current digest, was walked under the current structure stamp (`deep_replay_structure_stamp`), and holds every walk at this depth or deeper (`ReplayDepths`), and the note gives the depths it holds. `due` names what moved since the recorded walk: what the structure stamp hashes, the runes whose content changed, or the walks it holds shallower, and the `make replay-deep` that clears it at this depth. That is the bare walk at this depth, which walks every text when the structure stamp moved, since the record then carries no claim, and every text of each walk the record holds shallower than it, since a walk over the moved runes alone carries the rest at the depth the record holds that walk at (`record_deep_replay_green`). `never-run` means there is no record `read_green_record` can read, and names the same bare walk at this depth, which walks every text because there is no last walk to cut a delta against. This only reports: the deep replay is never a cycle gate, for the cost `engine/tools/deep_replay.py` states."""
    from engine.pipeline import fingerprint

    root = ROOT if root is None else root
    record = read_green_record(deep_replay_green_path(root))
    if record is None:
        return (
            "never-run",
            f"no deep replay has been recorded; run {_deep_replay_command(max_length)}, which walks every text",
        )
    moved = deep_replay_moved(record, fingerprint.rune_digests(root))
    depths = ReplayDepths.of_record(record)
    held = depths.describe()
    command = _deep_replay_command(max_length)
    if record.get("structure") != deep_replay_structure_stamp(root):
        return (
            "due",
            f"the kernel, the cross-rune structure or the capability features moved since the last walk, at {held}; run {command}, which walks every text",
        )
    if moved:
        return (
            "due",
            f"{capped_labels(moved)} moved since the last walk, at {held}; run {command}",
        )
    if not depths.reaches(max_length):
        return (
            "due",
            f"the recorded deep replay reached {held}, shorter than {max_length} in {depths.shortfall(max_length)}, which only a walk over every text of those raises; run {command}",
        )
    return "current", held


def deep_sweep_status(root: Path = ROOT, max_length: int = DEEP_SWEEP_MAX_LENGTH_DEFAULT) -> tuple[str, str]:
    """Return whether the periodic deep sweep is current for what the build emits, as (status, note) for the cycle's one-line report. `current` means a green record matches the record key at this depth or deeper. `due` means something the deep sweep tests for has changed (a new rule shape, the compilation path, the shaper) or the recorded run was shallower than asked, and `make conform-deep` is the fix. `never-run` means there is no record, and `unknown` means no build has left a behavior-class sidecar to key on. This only reports: the deep sweep is never a cycle gate."""
    fingerprint = deep_sweep_skip_fingerprint(root)
    if fingerprint is None:
        return "unknown", "no behavior-class sidecar yet; it lands with the next build"
    record = read_green_record(cycle_paths.DEEP_SWEEP_GREEN)
    if record is None:
        return "never-run", "no deep sweep has been recorded; run `make conform-deep`"
    if record["fingerprint"] != fingerprint:
        files = deep_sweep_skip_files(root)
        moved = moved_inputs_note(record, files) if files is not None else None
        detail = f"{moved}; " if moved else ""
        return (
            "due",
            f"{detail}the build emits shapes the last deep sweep never saw; run `make conform-deep`",
        )
    recorded = recorded_max_length(record)
    if not isinstance(recorded, int) or recorded < max_length:
        return (
            "due",
            f"the recorded deep sweep reached maximum length {recorded}, shorter than {max_length}; run `make conform-deep`",
        )
    return "current", f"maximum length {recorded}"
