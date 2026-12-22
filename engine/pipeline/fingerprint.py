"""Content fingerprints of the build inputs, split into named components so the readiness checker can say which component is stale and what rebuilds it.

Each component is a SHA-256 over sorted lines that hold no mtimes, so two builds of the same inputs produce the same value. The lines are `label\\tdigest` pairs over file contents. The corpus manifest's `generated_at` is mtime-based and identifies a corpus build, so that exported verdicts can be matched to it. It cannot tell whether the corpus matches the sources on disk; these fingerprints can.

run_build records the Stage A components (`data`, `pipeline_code`) in `engine/out/build/inputs_fingerprint.json`, beside the alphabet token while the alphabet switch is set (`stage_a`). A build or a `--gates-only` pass deletes that record immediately before its first write there, and writes back the values it captured before reading its inputs only once its gates pass (`run_build_gates._settle_stage_a`), so a record matches the sources on disk only beside the artifacts of a passing run over them (`artifact_cycle.stage_a_current`). The review corpus carries `TABLE_DIFF_COMPONENTS` (`table_diff_values`), whose `tables` component the build copies from the windows heads of the build it compares, and whose `accept_sweep` component names the record of the accept's four-letter sweep it was built with.

`tables_value` is the source stamp a serialized window enumeration carries, so the conformance sweep can tell whether the tables on disk were built from the sources on disk. It covers only what the table fixpoint and the font compile read. Its data half, `data_value`, hashes each rune file without its `kern` block (`rune_file_digest`), which the kernel's spec dump leaves out too. Its code half, `table_code_paths`, leaves out the gate-side code (`gate_side_paths`: the modules `GATE_SIDE_CODE_MODULES` names, the pin checker's files in the sweep crate, `PIN_CHECKER_FILES`, and the build crate's facts modules, `SWEEP_FACTS_FILES`). That code runs only in the gates that check the tables and font a build has written, so editing it re-runs them over the enumeration on disk instead of discarding it. engine/test_build_code_closure.py checks that the build never reaches the gate-side modules.

The human-reviewed contact allow-list has a prose-insensitive digest, like the rune files below. It is in no component, not even `data`. Only the defect gate reads it, so its digest (`contact_allow_digest`, under `CONTACT_ALLOW_LABEL`) is only in the artifact cycle's run_build skip key. Changing a signature re-runs that gate and nothing else. Each entry's `why` is left out of the digest.

`rune_file_digest` hashes a rune's parsed document instead of its bytes, with the prose removed: YAML comments and formatting, the ductus text, `notes`, and every `why`, refuse records' included. No build step reads any of these, so editing them should not make the corpus stale or re-run a cycle. It also drops the `kern` block whole. The digest keeps every geometric and policy field, the ductus keys (motion names, which the lints check), and the presence of every prose field, because the schema requires `why` on some records.

The full font compile reads the non-Quikscript part of the font beside the runes (`font_data_paths`: the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, the Latin kern rules and the glyph-name map). No table or settlement reads them, so they are in no Stage A component and not in the tables' stamp. They reach the run_build skip key alone, one line per file (`font_data_lines`, labeled `<label>#font`), and a moved font-data line, like a moved kern line, makes the cycle recompile the font over the tables on disk (`artifact_cycle.kern_only_rebuild`). glyph_data/punctuation.yaml is the exception: the namer dot's glyphs come from it, so it keeps its data line, and an edit to it, the angle parentheses and `space` among its records, rebuilds the tables. The review corpus's `font_inputs` component holds the font-data lines, so a Latin glyph edit rebuilds the corpus.

A rune's `kern` block reaches no table, no settlement and nothing the review corpus shows, so it is in no key built from `rune_file_digest`: not the `data` component, the tables' stamp, or the string replay's and deep replay's narrowing (`rune_digests`). It reaches the run_build skip key alone, through one line per rune (`kern_lines`, `rune_kern_digest`: the records less their `why`), so a kern edit rebuilds the font and nothing else (`artifact_cycle.kern_only_rebuild`). The engine suite's input closure hashes rune files whole, kern block included (`rune_document_digest`), because a test can read any part of a file.

The other data inputs have prose-insensitive digests too, chosen by `_data_digest`. A schema under engine/schema/ is hashed by `schema_file_digest`: its parsed JSON with key order kept and every `title` and `description` annotation removed from the positions where a schema sits. The spec loader's schema check (`engine/spec-rs/src/schema.rs`) lists both among the keywords it reads past without evaluating them (`IGNORED`). A property named `description` stays, because the projection removes keywords from schemas and never names from `properties`; engine/schema/script.schema.json declares one. The `$schema` and `$id` metadata stay too, because they identify the dialect and reference scope. The registry, glyph_data/script.yaml, is hashed by `loader_data_digest`, its parsed document with key order kept, which drops comments and formatting and nothing else; glyph_data/punctuation.yaml is hashed the same way less its kern lists (`glyph_file_digest`). Key order stays because no reader of these files has been shown not to depend on it, so a pure reorder still moves the digest. The files the spec loader reads, the rune files, the registry and glyph_data/punctuation.yaml, are parsed by the loader's own YAML reader (`spec_load.read_yaml`), which reads every one of them a key hashes in one process (`_read_loader_files`), so a digest is of what the loader reads; the other YAML inputs, the font data and the contact allow-list, are parsed by PyYAML, which their readers use (`yaml_data_digest`). A file that fails to parse is hashed raw. `data_path_lines` hashes every data input this way wherever one reaches a key: the `data` component and the run_build skip key, `tables_value` and `run_build.locality_lines`. Rewording a schema hover or a comment in one of these files therefore moves none of them.

`code_file_digest` projects code files the same way. A `.py` file is hashed as its syntax tree with every docstring's text set to None, and a `.rs` file with its whole-line `//` comments removed, so rewording either moves no key built by `path_lines` or `hash_paths`. Everything the interpreter or compiler sees stays in: every identifier, every non-docstring string constant (matchers compare against error text), every annotation, default, and decorator, and every Rust code line including its trailing comment. The presence of each docstring stays too. A file that fails to parse or decode is hashed as raw bytes, as `_projected_digest` does, so the failure stays visible. Every other file type that reaches `path_lines`, such as the app's static files and the crate's manifest and lock, is hashed raw by `file_sha256`.

Three closures outside this module hash code files raw. The engine suite's closure (`artifact_cycle._closure_digest`) and gate:make-test's closure (`artifact_cycle.make_test_closure_fingerprint`) do so because test fixtures and the closure tests read source text, so gate:engine-contracts and gate:make-test still run after a prose-only edit. The pyright gate's closure (`pyright_gate.closure_fingerprint`) does so because a `# pyright: ignore` comment changes pyright's result. The first two hash data inputs raw as well. The engine suite's closure hashes the schemas and the other YAML data inputs, so a schema hover or a data-file comment still re-runs the contracts tests whose closure holds the file. gate:make-test's closure hashes glyph_data/punctuation.yaml, which the Mono and Junior builds read, so a comment edit to it still runs `make test`. engine/test_fingerprint.py checks what the projection keeps and drops.

The fonts and `uv.lock`, which a version bump rewrites, have version-blind digests too, so neither moves a component or key that hashes it this way. The bump still reruns the engine suite and pyright, whose closures hash pyproject.toml raw, and gate:make-test, whose closure hashes glyph_data/metadata.yaml raw. A build writes the new version into each font's `name` table and `head.fontRevision`, and `make bump-minor` refreshes `uv.lock`, where only the project's own `[[package]]` block changes.

- `font_content_digest` hashes a font table by table from the bytes the `sfnt` reader returns: the sorted table tags, then each table's length and digest, leaving out `head` and `name` (`FONT_VERSION_TABLES`). `head` holds the revision, the checksum adjustment, and the modification time, and `name` holds the version strings. A shaper reads neither to position a glyph. `head` also holds `unitsPerEm`, but an edit to `units_per_em` in glyph_data/metadata.yaml still reaches the digest through `CFF `: the font compile writes the matrix as 1/unitsPerEm (engine/build-rs/src/cff_write.rs), and engine/test_fingerprint.py checks that such fonts digest apart. Only a hand edit to `head.unitsPerEm` alone would go unseen, and nothing in the tree makes one. Every table that can affect a shaped run stays (`CFF `, `hmtx`, `GPOS`, `GSUB`, `cmap`), and so does the list of tables. A file fontTools cannot open, or whose table it cannot read, is hashed as raw bytes.
- `lock_digest` (in `engine.tools.lock_digest`, a separate module because the pyright gate also hashes the lock and must not import engine.pipeline) removes the project's own block from the lock and hashes the rest, so a changed dependency pin or an added or removed package still moves it.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import struct
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

import yaml

from engine.pipeline import spec_load
from engine.tools import harfbuzz_source
from engine.tools.lock_digest import lock_digest  # re-exported: callers read `fingerprint.lock_digest`

FORMAT = "ams-inputs-fingerprint/2"
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
STAGE_A_COMPONENTS = ("data", "pipeline_code")
# The inputs fingerprint of a table-diff corpus (`table_diff_values`), which compares a snapshot of the accepted build with a build and reads no site font.
TABLE_DIFF_COMPONENTS = ("snapshot", "tables", "font_inputs", "review_code", "static", "accept_sweep")
STAGE_A_FILENAME = "inputs_fingerprint.json"


def file_sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of a file's bytes, streamed so the file is never held in memory whole. engine/test_fingerprint.py checks that no engine module hashes a file it read whole, and that the inline copies in modules that cannot import this one return the same value. Each caller handles a missing file itself."""
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def rune_paths(repo_root: Path) -> list[Path]:
    return sorted((Path(repo_root) / "glyph_data" / "runes").glob("*.yaml"))


def registry_path(repo_root: Path) -> Path:
    """Return the registry (`spec_load.DEFAULT_REGISTRY_PATH`) under `repo_root`. It sits in glyph_data/ beside the glyph files and holds no glyph records: it is a table-side input (`data_paths`), and `font_data_paths` leaves it out by name."""
    return Path(repo_root) / spec_load.DEFAULT_REGISTRY_PATH.relative_to(spec_load.REPO_ROOT)


def data_paths(repo_root: Path) -> list[Path]:
    root = Path(repo_root)
    paths = rune_paths(root)
    paths += sorted((root / "engine" / "schema").glob("*.json"))
    paths += [
        registry_path(root),
        root / "glyph_data" / "punctuation.yaml",
    ]
    return paths


FONT_LINE_SUFFIX = "#font"  # the suffix of a font-data line in the run_build skip key (`font_data_lines`)


def font_data_paths(repo_root: Path) -> list[Path]:
    """Return the files the full font compile reads beside the runes, in the order it merges them: every glyph_data/*.yaml but the registry (the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, and the Latin `kern` rules), then postscript_glyph_names.yaml, which maps the glyph names to code points. The compile reads exactly these (`compile_exec.font_data` names them in its requests), so the list is the one authority on what the compile reads, for Senior and for Mono and Junior (`build_family`). The registry (`registry_path`) is left out by name, because the compile refuses a document whose top-level keys are not a glyph file's (engine/build-rs/src/font_data.rs)."""
    root = Path(repo_root)
    registry = registry_path(root).name
    glyph_files = sorted(path for path in (root / "glyph_data").glob("*.yaml") if path.name != registry)
    return glyph_files + [root / "postscript_glyph_names.yaml"]


def font_data_lines(repo_root: Path) -> list[str]:
    """Return one `<label>#font\\t<digest>` line per font-compile input outside `data_paths`, sorted: each `font_data_paths` file by `_data_digest`. glyph_data/punctuation.yaml is in `data_paths` already, because the namer dot's glyphs come from it, so its line stays there. These lines are the run_build skip key's font-data lines (`artifact_cycle.run_build_skip_lines`). They are in no Stage A component and not in the tables' stamp, because no table depends on a Latin or Shavian glyph: a moved font-data line alone makes the cycle recompile the font over the tables on disk, as a moved kern line does (`artifact_cycle.kern_only_rebuild`)."""
    root = Path(repo_root)
    runes = set(rune_paths(root))
    table_side = set(data_paths(root))
    lines = [
        f"{_label(root, path)}{FONT_LINE_SUFFIX}\t{_data_digest(root, path, runes)}"
        for path in font_data_paths(root)
        if path not in table_side and path.is_file()
    ]
    return sorted(lines)


# The code of `pipeline_code_paths` that the table build and the font compile never run, as repo-relative paths: the gates that check the tables and font a build has written. These are the pin gate (manual_pins.py), the module that runs and decodes the pin checker for it (engine/tools/pins_exec.py), the one that runs and decodes the kern inventory's position check (engine/tools/check_inventory_exec.py), run_build's gate half (run_build_gates.py), and the modules that write the conformance sweep's facts and run its driver for it (engine/tools/sweep_facts_exec.py, engine/tools/sweep_run_exec.py); `PIN_CHECKER_FILES` names the files of the crate the two checks themselves run in, and `SWEEP_FACTS_FILES` the build crate's facts modules, which are gate-side too (`gate_side_paths`). They stay in `pipeline_code_paths`, and `table_code_paths` leaves them out, so an edit to one re-runs the gates over the tables on disk instead of forcing a full build. A module of this kind that is missing from the set is hashed into the tables' stamp, so every edit to it forces a full build. engine/test_build_code_closure.py fails if the build reaches any module listed here.
GATE_SIDE_CODE_MODULES = frozenset(
    {
        "engine/pipeline/manual_pins.py",
        "engine/pipeline/run_build_gates.py",
        "engine/tools/check_inventory_exec.py",
        "engine/tools/pins_exec.py",
        "engine/tools/sweep_facts_exec.py",
        "engine/tools/sweep_run_exec.py",
    }
)
# The engine/tools modules of `GATE_SIDE_CODE_MODULES`, which `pipeline_code_paths` hashes beside engine/pipeline: the runners of the pin checker and the kern inventory's position check, and the conformance sweep's facts and driver runners. engine/test_build_code_closure.py checks that these are exactly the tools modules `pipeline_code_paths` hashes.
GATE_SIDE_TOOLS_MODULES = tuple(
    sorted(module for module in GATE_SIDE_CODE_MODULES if module.startswith("engine/tools/"))
)
# The sweep crate, as a repo-relative directory: the pin gate checks the pins in its binary (`ams-sweep check-pins`, `engine/sweep-rs/src/check_pins.rs`), and the build's gates check the kern inventory's positions there (`ams-sweep check-inventory`, `engine/sweep-rs/src/check_inventory.rs`).
GATE_SIDE_CRATE = "engine/sweep-rs"
# The spec loader's crate, as a repo-relative directory: every build loads the rune files through its binary (`spec_load`), so it is build-side code, in the tables' stamp (`table_code_paths`) and out of the table build's roster (`run_build.table_build_code_paths`), since it reaches the table build only through the dump, whose digest the table-reuse key holds.
SPEC_CRATE = "engine/spec-rs"
# The build crate, as a repo-relative directory: every build runs its glyph chain over the tables the table build wrote (`run_build.crate_glyph_chain`), so it is build-side code, in the tables' stamp (`table_code_paths`) and out of the table build's roster (`run_build.table_build_code_paths`), since nothing it does reaches a table.
BUILD_CRATE = "engine/build-rs"
# The build crate's facts modules, relative to it: `ams-build sweep-facts` (`engine/build-rs/src/sweep_facts.rs` and its font reader), which writes the facts the conformance sweep's units read, runs in no build, and reaches only modules the glyph chain runs. The binary's entry dispatches to it and stays build-side. They are gate-side (`gate_side_paths`), so an edit to them reruns the gates over the tables and font on disk instead of forcing a build, and the sweeps' keys hash them (`artifact_cycle.SWEEP_CODE_FILES`), so it reruns gate:conform and makes the deep sweep due. engine/test_build_code_closure.py checks that no build-side module of the crate names them.
SWEEP_FACTS_FILES = ("src/sweep_facts.rs", "src/sweep_facts/font.rs")
# The pin checker's files in that crate, relative to it, with the kern inventory's position check's, which the same gates run: the manifest, the lock and the build script, which compiles the HarfBuzz the checks shape with; `main.rs`, which dispatches the subcommands; and the modules the checks' three subcommands (`check_pins.rs`, `check_texts.rs`, `check_inventory.rs`) reach through their `crate::` references, transitively. engine/test_build_code_closure.py derives that closure from the sources and holds this list to it. The crate's other modules (the sweeps', the review scan's and the table diff's) are compiled into the same binary but run in no subcommand of the checks, so an edit to one leaves the run_build key as it was.
PIN_CHECKER_FILES = (
    "Cargo.toml",
    "Cargo.lock",
    "build.rs",
    "src/main.rs",
    "src/check_inventory.rs",
    "src/check_pins.rs",
    "src/check_texts.rs",
    "src/expect.rs",
    "src/hb.rs",
    "src/html.rs",
    "src/layout.rs",
    "src/pin_check.rs",
    "src/pins.rs",
    "src/pystr.rs",
)


def sweep_crate_paths(repo_root: Path) -> list[Path]:
    """Return the sweep crate's manifest, lock, build script and every source under src/: what `cargo build` makes its binary from in the tree, apart from the kernel crate it links, which `pipeline_code_paths` hashes on its own, and the HarfBuzz source `uv.lock` pins (`harfbuzz_pin_line`)."""
    sweep = Path(repo_root) / GATE_SIDE_CRATE
    return [sweep / "Cargo.toml", sweep / "Cargo.lock", sweep / "build.rs"] + sorted(
        (sweep / "src").rglob("*.rs")
    )


def pin_checker_paths(repo_root: Path) -> list[Path]:
    """Return the pin checker's files in the sweep crate (`PIN_CHECKER_FILES`) under `repo_root`."""
    sweep = Path(repo_root) / GATE_SIDE_CRATE
    return [sweep / relative for relative in PIN_CHECKER_FILES]


def sweep_facts_paths(repo_root: Path) -> list[Path]:
    """Return the build crate's facts modules (`SWEEP_FACTS_FILES`) under `repo_root`."""
    build = Path(repo_root) / BUILD_CRATE
    return [build / relative for relative in SWEEP_FACTS_FILES]


def gate_side_paths(repo_root: Path) -> set[Path]:
    """Return the gate-side code under `repo_root`: the modules `GATE_SIDE_CODE_MODULES` names, the pin checker's files in the sweep crate (`pin_checker_paths`) and the build crate's facts modules (`sweep_facts_paths`)."""
    root = Path(repo_root)
    return (
        {root / relative for relative in GATE_SIDE_CODE_MODULES}
        | set(pin_checker_paths(root))
        | set(sweep_facts_paths(root))
    )


def gate_side_code(label: str) -> bool:
    """Return whether a repo-relative label of `pipeline_code_paths` names gate-side code: a module `GATE_SIDE_CODE_MODULES` names, one of the pin checker's files (`PIN_CHECKER_FILES`), or one of the build crate's facts modules (`SWEEP_FACTS_FILES`)."""
    return (
        label in GATE_SIDE_CODE_MODULES
        or label in {f"{GATE_SIDE_CRATE}/{relative}" for relative in PIN_CHECKER_FILES}
        or label in {f"{BUILD_CRATE}/{relative}" for relative in SWEEP_FACTS_FILES}
    )


def spec_crate_paths(repo_root: Path) -> list[Path]:
    """Return the spec loader's crate (`SPEC_CRATE`): its manifest, lock and every source under src/, what `cargo build` makes the `ams-spec` binary from. It links no other crate of the tree, and its tests under tests/ build into no binary a build runs."""
    spec = Path(repo_root) / SPEC_CRATE
    return [spec / "Cargo.toml", spec / "Cargo.lock"] + sorted((spec / "src").rglob("*.rs"))


def build_crate_paths(repo_root: Path) -> list[Path]:
    """Return the build crate (`BUILD_CRATE`): its manifest, lock and every source under src/, what `cargo build` makes the `ams-build` binary from beside the kernel crate it links, which `pipeline_code_paths` hashes on its own. Its tests under tests/, their fixtures and expected files among them, build into no binary a build runs. The whole crate is hashed, the modules only `explain` and `probe` run included, so an edit to one of those restamps the tables: that is the price of a list nobody keeps by hand, and each port moves more of the crate into the build."""
    build = Path(repo_root) / BUILD_CRATE
    return [build / "Cargo.toml", build / "Cargo.lock"] + sorted((build / "src").rglob("*.rs"))


def pipeline_code_paths(repo_root: Path) -> list[Path]:
    """Return the code the `pipeline_code` component hashes: engine/pipeline, the kernel crate's manifest, lock, and sources, the spec loader's crate every build loads the rune files through (`spec_crate_paths`, which `spec_load` runs through `spec_exec`), the build crate whose glyph chain every build runs (`build_crate_paths`, which `run_build` runs through `glyph_chain_exec` and `build_exec`), the gates' checks the sweep crate runs, the pin checker and the kern inventory's position check, which are the modules that run and decode them (engine/tools/pins_exec.py, engine/tools/check_inventory_exec.py) and their files in the sweep crate (`pin_checker_paths`), and the modules that write the conformance sweep's facts and run its driver (engine/tools/sweep_facts_exec.py, engine/tools/sweep_run_exec.py), the tools modules among them being `GATE_SIDE_TOOLS_MODULES`. The build crate holds the font compile (`engine/build-rs/src/compile.rs`), which the glyph chain runs in its own process, and engine/pipeline the boundary that names its inputs (`compile_exec`), so an edit to either changes Senior-Regular.otf and moves this component, and `table_code_paths` keeps them as well, as it keeps the spec crate. The checks, the sweep's runners and the build crate's facts modules are gate-side (`gate_side_paths`), so `table_code_paths` leaves them out. Whole trees are hashed instead of a list of imported modules, because such a list goes stale when an import or a Rust module is added, and over-invalidating is the safe error."""
    root = Path(repo_root)
    kernel = root / "engine" / "kernel-rs"
    return (
        sorted((root / "engine" / "pipeline").glob("*.py"))
        + [kernel / "Cargo.toml", kernel / "Cargo.lock"]
        + sorted((kernel / "src").rglob("*.rs"))
        + spec_crate_paths(root)
        + build_crate_paths(root)
        + [root / relative for relative in GATE_SIDE_TOOLS_MODULES]
        + pin_checker_paths(root)
    )


REVIEW_NON_BUILD_MODULES = frozenset(
    {
        "accept.py",
        "accept_sweep.py",
        "serve.py",
        "verdict_store.py",
        "status.py",
        "store_lock.py",
        "landing.py",
        "kern_routes.py",
        "kern_writer.py",
    }
)


# The engine/tools modules the corpus build runs that build or spawn the sweep binary, whose `review-corpus` builds the corpus, as repo-relative paths: the build-and-spawn leaf, and the fetch of the HarfBuzz source the binary compiles, which `review_code_lines` also pins by the lock's hash. engine/test_review_code_closure.py checks that the build reaches each, and that every module it reaches outside engine/review and engine/pipeline is one of these or a width or telemetry module.
REVIEW_TOOL_MODULES = frozenset({"engine/tools/sweep_binary.py", "engine/tools/harfbuzz_source.py"})


def review_code_paths(repo_root: Path) -> list[Path]:
    """Return the code the corpus build runs that no other component of its fingerprint covers: engine/review/*.py without `REVIEW_NON_BUILD_MODULES`, the modules the corpus build never imports, so an edit the build cannot execute does not make the corpus stale: the command line, the binary's caller and the contract checker; the engine/tools modules `REVIEW_TOOL_MODULES` names, which build and spawn the sweep binary; and the sweep crate (`sweep_crate_paths`) the binary is built from, its manifest, lock, build script and every source under src/, since the corpus is built in it (`ams-sweep review-corpus`) and the crate is whole-tree hashed like the kernel in `pipeline_code_paths`. The kernel crate the binary links is not listed: it is in the tables' stamp (`table_code_paths`), which the corpus carries as its `tables` component and the readiness check recomputes from the sources, and the corpus build settles nothing. serve.py is the dev server and verdict_store.py the store it keeps; status.py is the readiness check, store_lock.py the lock every writer of the verdict store holds, and landing.py writes the command line of the land, which moves a pass's corpus into place and carries the store onto it in the sweep binary. accept.py accepts a table-diff corpus's changes by taking a new snapshot of the accepted build, and remakes a missing snapshot, and accept_sweep.py runs the accept's sweep in a process of the sweep binary, which writes its record, which the build reads through sweep_record.py. kern_routes.py is the server's kerning routes and kern_writer.py the block writer and journal they write through, which read `engine/out/build` and the rune files, write the rune files' `kern:` blocks and `var/kern/`, and touch nothing of the corpus. engine/test_review_code_closure.py checks this set in both directions against the import graph of build.py."""
    root = Path(repo_root)
    return (
        sorted(
            path
            for path in (root / "engine" / "review").glob("*.py")
            if path.name not in REVIEW_NON_BUILD_MODULES
        )
        + sorted(root / relative for relative in REVIEW_TOOL_MODULES)
        + sweep_crate_paths(root)
    )


def harfbuzz_pin_line(repo_root: Path) -> str:
    """Return the line that names the HarfBuzz the sweep binary compiles: the uharfbuzz sdist `uv.lock` pins, by version and SHA-256 (`harfbuzz_source.locked_pin`), which the crate's build script compiles and the Python `Shaper` runs as a wheel of the same version. A lock that does not read, or pins no such sdist, gives a line saying so, so the value stays computable over a tree without a lock."""
    try:
        pin = harfbuzz_source.locked_pin(Path(repo_root) / "uv.lock")
    except harfbuzz_source.HarfBuzzSourceError:
        return f"{harfbuzz_source.PACKAGE}\tunpinned"
    return f"{harfbuzz_source.PACKAGE}\t{pin.version}\tsha256:{pin.sha256}"


def review_code_lines(repo_root: Path) -> list[str]:
    """Return the sorted lines the `review_code` component hashes: `path_lines` over `review_code_paths`, each code file projected by `code_file_digest` as every component's is, and `harfbuzz_pin_line`."""
    root = Path(repo_root)
    return sorted([*path_lines(root, review_code_paths(root)), harfbuzz_pin_line(root)])


def review_code_value(repo_root: Path) -> str:
    """Return the `review_code` component: the digest of `review_code_lines`."""
    return digest_lines(review_code_lines(repo_root))


def static_files(static_dir: Path) -> list[Path]:
    """Return the review app's files under `static_dir`, sorted, leaving out any path with a dot-prefixed part below that directory: the `.uv-cache/` a `uv run` started there leaves behind, or a `.DS_Store`. No tracked app asset is a dotfile. `table_diff_values` and `engine.review.build.refresh_assets` hash this list, through `static_paths`, into the manifest's `static` component, and `engine.review.build.copy_static` copies the same list, so the recorded value and the copied files name one set. Path parts are judged relative to `static_dir`, so a checkout under a dot directory keeps its files."""
    static_dir = Path(static_dir)
    return sorted(
        path
        for path in static_dir.rglob("*")
        if not any(part.startswith(".") for part in path.relative_to(static_dir).parts) and path.is_file()
    )


def static_paths(repo_root: Path) -> list[Path]:
    return static_files(Path(repo_root) / "engine" / "review" / "static")


def _label(repo_root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(Path(repo_root).resolve()).as_posix()
    except ValueError:
        return path.name


def _without_docstrings(tree: ast.Module) -> ast.Module:
    """Set the text of every docstring in `tree` to None, in place, and return the tree. A docstring is the leading string expression of a module, class, or function body, the one `ast.get_docstring` reads. The expression itself stays, so adding or removing a docstring still changes the digest, and a module holding only a docstring does not hash like an empty one."""
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
            if isinstance(first.value.value, str):
                first.value.value = None
    return tree


def _projected_python(raw: bytes) -> str:
    """Return the AST dump of a Python source with its docstrings blanked. The dump has no line positions, so comments, blank lines, and shifted line numbers don't change it; identifiers, constants, annotations, defaults, and decorators do. The dump's text is the running Python's, and it differs between minor versions (3.15's leaves out the default `ctx=Load()` that 3.14's prints), so every stamp over Python code depends on the minor version; `.python-version` pins it for every checkout and every tree a remake exports, and engine/test_fingerprint.py checks that the running Python is the pinned one."""
    return ast.dump(_without_docstrings(ast.parse(raw)))


def _projected_rust(raw: bytes) -> str:
    """Return a Rust source with every whole-line comment removed: each line whose left-stripped text starts with `//`, which covers `///` and `//!`. A trailing comment after code stays with its line."""
    return "\n".join(line for line in raw.decode().splitlines() if not line.lstrip().startswith("//"))


_CODE_PROJECTIONS: dict[str, Callable[[bytes], str]] = {".py": _projected_python, ".rs": _projected_rust}
_CODE_DIGESTS: dict[tuple[str, str], str] = {}


def code_file_digest(path: Path) -> str:
    """Return a prose-insensitive digest for a `.py` or `.rs` file (the module docstring says what the projection drops), and `file_sha256` for any other suffix. The suffix is checked before the file is opened, so a font reaching `path_lines` is streamed and never read whole. A file that fails to parse or decode digests to its raw bytes, so two broken drafts don't share a value.

    Results are memoized per process on the suffix and the raw content digest. The stamp functions ask for the same files many times in one cycle, and the projection costs far more than the raw hash. A key on size and mtime could return a stale projection for a file rewritten to the same size within one clock tick, which the tests do.
    """
    project = _CODE_PROJECTIONS.get(path.suffix)
    if project is None:
        return file_sha256(path)
    raw_digest = file_sha256(path)
    key = (path.suffix, raw_digest)
    digest = _CODE_DIGESTS.get(key)
    if digest is None:
        try:
            digest = hashlib.sha256(project(path.read_bytes()).encode()).hexdigest()
        except SyntaxError, ValueError, RecursionError:
            digest = raw_digest
        _CODE_DIGESTS[key] = digest
    return digest


def path_lines(repo_root: Path, paths: list[Path]) -> list[str]:
    """Return the sorted `label\\tdigest` lines that `hash_paths` hashes, one per existing file, each digest from `code_file_digest`. A green record can store them so that a skip miss names the file that changed."""
    return sorted(f"{_label(repo_root, path)}\t{code_file_digest(path)}" for path in paths if path.is_file())


def digest_lines(lines: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def hash_paths(repo_root: Path, paths: list[Path]) -> str:
    return digest_lines(path_lines(repo_root, paths))


FONT_VERSION_TABLES = frozenset({"head", "name"})
_FONT_DIGESTS: dict[str, str] = {}


def _font_content_lines(path: Path) -> list[str] | None:
    """Return the lines `font_content_digest` hashes: the sorted table tags, then the length and digest of each table outside `FONT_VERSION_TABLES`. Each table is read from the reader as the bytes in the file, without decompiling, so fontTools' normalization on save cannot hide a difference. Returns None for a file that is not an `sfnt`, has no tables, or has a truncated table; the caller then hashes it raw."""
    from fontTools.ttLib import TTFont, TTLibError

    try:
        font = TTFont(str(path), lazy=True)
    except TTLibError, OSError, ValueError, struct.error:
        return None
    try:
        reader = font.reader
        tags = sorted(reader.keys()) if reader is not None else []
        if not tags or reader is None:
            return None
        lines = ["tables\t" + " ".join(tags)]
        for tag in tags:
            if tag in FONT_VERSION_TABLES:
                continue
            data = reader[tag]
            lines.append(f"{tag}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
    except TTLibError, OSError, ValueError, AssertionError, struct.error:
        return None
    finally:
        font.close()
    return lines


def font_content_digest(path: Path) -> str:
    """Return a font's digest without its `head` and `name` tables (the module docstring says what is kept), or `file_sha256` for a file fontTools cannot read as an `sfnt`, so a fake fixture font and a truncated font each get a value of their own. Memoized per process on the raw content digest, for the same reason as `code_file_digest`."""
    raw_digest = file_sha256(path)
    digest = _FONT_DIGESTS.get(raw_digest)
    if digest is None:
        lines = _font_content_lines(path)
        digest = raw_digest if lines is None else digest_lines(lines)
        _FONT_DIGESTS[raw_digest] = digest
    return digest


KERN_FEATURE_TAG = "kern"


def _referenced_lookups(lookup: Any) -> list[int]:
    """The lookup indices a contextual lookup's rules invoke, in any of the three formats of a (chained) contextual GSUB or GPOS subtable."""
    found: list[int] = []
    for subtable in lookup.SubTable or []:
        subtable = getattr(subtable, "ExtSubTable", subtable)
        holders: list[Any] = [subtable]
        for set_name, rule_name in (
            ("ChainPosRuleSet", "ChainPosRule"),
            ("ChainPosClassSet", "ChainPosClassRule"),
            ("PosRuleSet", "PosRule"),
            ("PosClassSet", "PosClassRule"),
            ("ChainSubRuleSet", "ChainSubRule"),
            ("ChainSubClassSet", "ChainSubClassRule"),
            ("SubRuleSet", "SubRule"),
            ("SubClassSet", "SubClassRule"),
        ):
            for rule_set in getattr(subtable, set_name, None) or []:
                if rule_set is not None:
                    holders.extend(getattr(rule_set, rule_name, None) or [])
        for holder in holders:
            for records in (
                getattr(holder, "PosLookupRecord", None),
                getattr(holder, "SubstLookupRecord", None),
            ):
                found.extend(record.LookupListIndex for record in records or [])
    return found


def kern_only_lookups(table: Any) -> frozenset[int]:
    """The GPOS lookups only the `kern` feature reaches, directly or through the value lookups its contextual rules invoke: what a shaper with `kern` off never applies."""
    lookups: list[Any] = list(table.LookupList.Lookup if table.LookupList else ())
    records: list[Any] = list(table.FeatureList.FeatureRecord if table.FeatureList else ())

    def reached(roots: list[int]) -> set[int]:
        seen: set[int] = set()
        queue = list(roots)
        while queue:
            index = queue.pop()
            if index in seen or not 0 <= index < len(lookups):
                continue
            seen.add(index)
            queue.extend(_referenced_lookups(lookups[index]))
        return seen

    kern_roots = [
        i
        for record in records
        if record.FeatureTag == KERN_FEATURE_TAG
        for i in record.Feature.LookupListIndex
    ]
    other_roots = [
        i
        for record in records
        if record.FeatureTag != KERN_FEATURE_TAG
        for i in record.Feature.LookupListIndex
    ]
    return frozenset(reached(kern_roots) - reached(other_roots))


def cursive_anchor_map(font) -> dict[str, list]:
    """Return, per glyph, one (lookup index, entry, exit) triple for each GPOS cursive-attachment record that names it, with anchors as [x, y] or None. Outside its charstring and advance, GPOS is the only table that changes how a compiled glyph renders, so the per-glyph digest includes it. The lookup index counts only the lookups outside the `kern` feature's reach (`kern_only_lookups`), so where the kern lookups sit in the lookup list moves no glyph's facts."""
    anchors: dict[str, list] = {}
    if "GPOS" not in font:
        return anchors
    table = font["GPOS"].table  # pyright: ignore[reportAttributeAccessIssue]
    lookup_list = table.LookupList
    if lookup_list is None:
        return anchors
    dropped = kern_only_lookups(table)
    kept = [
        (position, lookup) for position, lookup in enumerate(lookup_list.Lookup) if position not in dropped
    ]
    for index, (_position, lookup) in enumerate(kept):
        for subtable in lookup.SubTable:
            if lookup.LookupType == 9:
                subtable = subtable.ExtSubTable
            if getattr(subtable, "LookupType", lookup.LookupType) != 3:
                continue
            glyphs = subtable.Coverage.glyphs
            for name, record in zip(glyphs, subtable.EntryExitRecord):
                entry = record.EntryAnchor
                exit_anchor = record.ExitAnchor
                anchors.setdefault(name, []).append(
                    (
                        index,
                        None if entry is None else [entry.XCoordinate, entry.YCoordinate],
                        None if exit_anchor is None else [exit_anchor.XCoordinate, exit_anchor.YCoordinate],
                    )
                )
    return anchors


def glyph_facts(font, names: Iterable[str] | None = None) -> dict[str, tuple]:
    """Return, for each glyph `names` lists (every glyph of the font, sorted, when it is None), what decides how the compiled glyph renders apart from GSUB: its decomposed outline (`DecomposingRecordingPen`, so a change inside a subroutine still shows), its `hmtx` advance and left sidebearing, and its cursive-attachment records (`cursive_anchor_map`, None for a glyph none names), as one (outline, metrics, anchors) tuple. The review corpus build compares the same facts between the accepted font and an edit's in the sweep binary (`glyph_changes` in `engine/sweep-rs/src/review_ink.rs`)."""
    from fontTools.pens.recordingPen import DecomposingRecordingPen

    glyph_set = font.getGlyphSet()
    metrics = font["hmtx"].metrics
    anchors = cursive_anchor_map(font)
    facts: dict[str, tuple] = {}
    for name in sorted(glyph_set.keys()) if names is None else names:
        pen = DecomposingRecordingPen(glyph_set)
        glyph_set[name].draw(pen)
        facts[name] = (tuple(pen.value), metrics.get(name), anchors.get(name))
    return facts


KERN_KEY = "kern"  # the rune file's kern block, which `rune_file_digest` leaves out and `rune_kern_digest` hashes alone
KERN_LINE_SUFFIX = "#kern"  # the suffix of a rune's kern line in the run_build skip key (`kern_lines`)

# Policy record kinds whose records carry an author `why`, which `rune_file_digest` drops.
POLICY_PROSE_KINDS = ("prefer", "extend", "contract", "pad_left", "resolve", "refuse")


def _without_prose(record: object, key: str) -> object:
    if isinstance(record, dict) and isinstance(record.get(key), str):
        return {**record, key: None}
    return record


def _without_why(record: object) -> object:
    return _without_prose(record, "why")


def _projected_stance(stance: object) -> object:
    if not isinstance(stance, dict):
        return stance
    surface = stance.get("surface")
    if not isinstance(surface, dict):
        return stance
    unlocks = surface.get("unlocks")
    if not isinstance(unlocks, list):
        return stance
    return {**stance, "surface": {**surface, "unlocks": [_without_why(unlock) for unlock in unlocks]}}


def _projected_rune(document: object, *, kern: bool = False) -> object:
    """Return the prose-insensitive view of a parsed rune document (the module docstring says what it drops). A value shaped in a way the schema rejects, such as a non-string prose value or a non-dict ductus, passes through unchanged, so the digest still moves and the load failure stays visible. The `kern` key is dropped whole unless `kern` is set, which keeps its records without their `why` (`rune_document_digest`)."""
    if not isinstance(document, dict):
        return document
    projected = {key: value for key, value in document.items() if kern or key != KERN_KEY}
    ductus = projected.get("ductus")
    if isinstance(ductus, dict):
        projected["ductus"] = {
            key: None if isinstance(value, str) else value for key, value in ductus.items()
        }
    if isinstance(projected.get("notes"), str):
        projected["notes"] = None
    policy = projected.get("policy")
    if isinstance(policy, dict):
        projected["policy"] = {
            kind: (
                [_without_why(record) for record in records]
                if kind in POLICY_PROSE_KINDS and isinstance(records, list)
                else records
            )
            for kind, records in policy.items()
        }
    stances = projected.get("stances")
    if isinstance(stances, dict):
        projected["stances"] = {name: _projected_stance(stance) for name, stance in stances.items()}
    records = projected.get(KERN_KEY)
    if isinstance(records, list):
        projected[KERN_KEY] = [_without_why(record) for record in records]
    return projected


def _load_yaml(text: str) -> object:
    return yaml.load(text, Loader=_SAFE_LOADER)


def _load_yaml_stream(text: str) -> object:
    return list(yaml.load_all(text, Loader=_SAFE_LOADER))


def _loader_documents(text: str) -> list[object]:
    """The documents of a file the spec loader reads, as its YAML reader reads them (`spec_load.read_yaml`): none, or one. Raises `spec_load.YamlRefused`, a ValueError, for a text the reader refuses."""
    (read,) = spec_load.read_yaml([text])
    if isinstance(read, spec_load.YamlRefused):
        raise read
    return read


def _loader_document(text: str) -> object:
    """The one document of a file the spec loader reads, or None for a file that holds none (`_loader_documents`)."""
    documents = _loader_documents(text)
    return documents[0] if documents else None


def _read_loader_files(paths: Iterable[Path]) -> None:
    """Read every file of `paths` that exists and decodes with the spec loader's YAML reader in one process (`spec_load.read_yaml`, which keeps each text's reading for the process), so the digests taken after it read none of them again. A file that does not read here is left to the digest, which hashes it raw."""
    texts = []
    for path in paths:
        try:
            texts.append(path.read_bytes().decode())
        except OSError, UnicodeDecodeError:
            continue
    spec_load.read_yaml(texts)


@functools.lru_cache(maxsize=1024)
def _parsed(raw: bytes, load: Callable[[str], object]) -> object:
    """Parse one file's bytes with `load`, once per process for each content. One key reads every rune file twice, for its data line and its kern line, and one pass computes several keys, each reading the files again, so the parse, which is most of a key's cost, is kept by content. Every caller's projection builds new containers and leaves what it is given as it was, which engine/test_fingerprint.py holds them to, so the parsed document is shared."""
    return load(raw.decode())


def _projected_digest(
    path: Path, project: Callable[[object], object], load: Callable[[str], object] = _loader_document
) -> str:
    """Return the SHA-256 of a file's parsed content after `project`, so comments, formatting, and whatever `project` drops don't affect it. `load` parses the text, one document as the spec loader's YAML reader reads it by default (`_parsed`, which keeps the parse by content, so every call still reads the file). A file that fails to parse or serialize digests to its raw bytes, so a malformed file still changes the digest and two broken drafts don't share a value."""
    raw = path.read_bytes()
    try:
        payload = json.dumps(project(_parsed(raw, load)), ensure_ascii=False).encode()
    except yaml.YAMLError, UnicodeDecodeError, TypeError, ValueError:
        return hashlib.sha256(raw).hexdigest()
    return hashlib.sha256(payload).hexdigest()


def rune_file_digest(path: Path) -> str:
    """One rune file's prose-insensitive content digest without its `kern` block (the module docstring holds the contract for what the projection drops)."""
    return _projected_digest(path, _projected_rune)


def _projected_rune_with_kern(document: object) -> object:
    return _projected_rune(document, kern=True)


def rune_document_digest(path: Path) -> str:
    """Return `rune_file_digest`'s projection with the rune's `kern` records kept, less their `why`: the whole document a reader of the file sees, which the engine suite's input closure hashes (`artifact_cycle._closure_digest`), since a test may read any part of a rune file."""
    return _projected_digest(path, _projected_rune_with_kern)


def _projected_kern(document: object) -> object:
    if not isinstance(document, dict):
        return document
    records = document.get(KERN_KEY)
    if isinstance(records, list):
        return [_without_why(record) for record in records]
    return records


def rune_kern_digest(path: Path) -> str:
    """Return the digest of a rune file's `kern` block alone, its records less their `why`: the one part of a rune file `rune_file_digest` leaves out, which `kern_lines` puts in the run_build skip key."""
    return _projected_digest(path, _projected_kern)


def kern_lines(repo_root: Path) -> list[str]:
    """Return one `<rune label>#kern\t<rune_kern_digest>` line per rune file and one for the kern glyphs' file (`GLYPH_KERN_PATH`, `glyph_kern_digest`), sorted. They are the run_build skip key's kern lines (`artifact_cycle.run_build_skip_lines`), the one place a kern record reaches a key: a kern edit moves only its file's line, which the cycle reads as a kern-only rebuild (`artifact_cycle.kern_only_rebuild`)."""
    root = Path(repo_root)
    _read_loader_files([*rune_paths(root), root / GLYPH_KERN_PATH])
    lines = [
        f"{_label(root, path)}{KERN_LINE_SUFFIX}\t{rune_kern_digest(path)}"
        for path in rune_paths(root)
        if path.is_file()
    ]
    glyph_file = root / GLYPH_KERN_PATH
    if glyph_file.is_file():
        lines.append(f"{_label(root, glyph_file)}{KERN_LINE_SUFFIX}\t{glyph_kern_digest(glyph_file)}")
    return sorted(lines)


CONTACT_ALLOW_LABEL = "engine/contact-allow.yaml"


def _projected_allow_list(document: object) -> object:
    """Return the parsed contact allow-list with each entry's `why` set to None; the signature stays. A document `defects.run_gates` would reject passes through unchanged, so its load failure stays visible in the digest."""
    if not isinstance(document, list):
        return document
    return [_without_why(entry) for entry in document]


def contact_allow_digest(path: Path) -> str:
    """Return the contact allow-list's prose-insensitive digest. Only the artifact cycle's run_build skip key uses it, under `CONTACT_ALLOW_LABEL`. Adding or changing a signature moves it; rewording a `why` does not."""
    return _projected_digest(path, _projected_allow_list, _load_yaml)


SCHEMA_ANNOTATIONS = ("title", "description")
_SUBSCHEMA_KEYWORDS = frozenset({"items", "additionalProperties", "propertyNames", "not", "if", "then"})
_SUBSCHEMA_LIST_KEYWORDS = frozenset({"allOf", "anyOf", "oneOf"})
_SUBSCHEMA_MAP_KEYWORDS = frozenset({"properties", "patternProperties", "$defs"})


def _projected_schema(schema: object) -> object:
    """Return a parsed JSON Schema with every string-valued `title` and `description` keyword removed, key order kept. It descends only through the keywords whose values are schemas: one schema, a list of them, or a map from a name to one. So the names under `properties` stay, a property named `description` among them, and a `const`, `enum`, or `required` value is kept whole. A keyword it does not descend into keeps its annotations, which can only make the digest move more often."""
    if not isinstance(schema, dict):
        return schema
    projected: dict[object, object] = {}
    for keyword, value in schema.items():
        if keyword in SCHEMA_ANNOTATIONS and isinstance(value, str):
            continue
        if keyword in _SUBSCHEMA_KEYWORDS:
            value = _projected_schema(value)
        elif keyword in _SUBSCHEMA_LIST_KEYWORDS and isinstance(value, list):
            value = [_projected_schema(item) for item in value]
        elif keyword in _SUBSCHEMA_MAP_KEYWORDS and isinstance(value, dict):
            value = {name: _projected_schema(item) for name, item in value.items()}
        projected[keyword] = value
    return projected


def schema_file_digest(path: Path) -> str:
    """Return a schema's digest without its `title` and `description` annotations (`_projected_schema`). The spec loader's schema check reads past both without evaluating them (`IGNORED` in `engine/spec-rs/src/schema.rs`, whose tests show a schema and its projection checking alike), and engine/test_fingerprint.py holds `SCHEMA_ANNOTATIONS` to that list."""
    return _projected_digest(path, _projected_schema, json.loads)


GLYPH_KERN_PATH = (
    Path("glyph_data") / "punctuation.yaml"
)  # the glyph file whose records carry kern lists (`spec_load.DEFAULT_KERN_GLYPHS_PATH`)


def _glyph_file_parts(documents: object) -> tuple[object, dict[str, object]]:
    """Split a glyph file's parsed documents into the documents without any record's `kern` list or the kern groups (`spec_load.KERN_GROUPS_KEY`), and the kern part: the lists by record name, each less its records' `why`, and, when a document has kern groups, every document's groups under that key, which names no glyph record, each group with its members and its list less the records' `why`. A document shaped in a way no build reads passes through unchanged."""
    lists: dict[str, object] = {}
    if not isinstance(documents, list):
        return documents, lists
    stripped: list[object] = []
    groups: list[object] = []
    for document in documents:
        if isinstance(document, dict) and spec_load.KERN_GROUPS_KEY in document:
            groups.append(_groups_without_why(document[spec_load.KERN_GROUPS_KEY]))
            document = {key: value for key, value in document.items() if key != spec_load.KERN_GROUPS_KEY}
        glyphs = document.get("glyphs") if isinstance(document, dict) else None
        if not isinstance(glyphs, dict):
            stripped.append(document)
            continue
        kept: dict[object, object] = {}
        for name, record in glyphs.items():
            if isinstance(record, dict) and KERN_KEY in record:
                records = record[KERN_KEY]
                lists[str(name)] = (
                    [_without_why(item) for item in records] if isinstance(records, list) else records
                )
                record = {key: value for key, value in record.items() if key != KERN_KEY}
            kept[name] = record
        stripped.append({**document, "glyphs": kept})
    if groups:
        lists[spec_load.KERN_GROUPS_KEY] = groups
    return stripped, lists


def _groups_without_why(groups: object) -> object:
    """Return a glyph file's `kern_groups` value with each group's records less their `why`; a value shaped in a way the loader refuses passes through unchanged."""
    if not isinstance(groups, dict):
        return groups
    return {
        name: (
            {
                key: (
                    [_without_why(item) for item in value]
                    if key == KERN_KEY and isinstance(value, list)
                    else value
                )
                for key, value in group.items()
            }
            if isinstance(group, dict)
            else group
        )
        for name, group in groups.items()
    }


def glyph_file_digest(path: Path) -> str:
    """Return a glyph file's `loader_data_digest` without any record's `kern` list or its kern groups: what the tables and the kern inventory read of the file the kern glyphs are drawn in, so a kern edit there moves no data line."""
    return _projected_digest(path, lambda documents: _glyph_file_parts(documents)[0], _loader_documents)


def glyph_kern_digest(path: Path) -> str:
    """Return the digest of a glyph file's `kern` lists and kern groups alone, the lists by record name, each record less its `why`: the part `glyph_file_digest` leaves out, which `kern_lines` puts in the run_build skip key."""
    return _projected_digest(path, lambda documents: _glyph_file_parts(documents)[1], _loader_documents)


def loader_data_digest(path: Path) -> str:
    """Return the digest of the documents of a file the spec loader reads, as its YAML reader reads them (`_loader_documents`), key order kept, so only comments and formatting leave it: the registry's data line."""
    return _projected_digest(path, lambda documents: documents, _loader_documents)


def yaml_data_digest(path: Path) -> str:
    """Return the digest of a YAML file's parsed documents in order as PyYAML reads them, key order kept, so only comments and formatting leave it: the font data's lines, which the build's intent reads through PyYAML (`font_intent.load_sources`) and the compile through the spec crate's YAML reader. Each file is parsed as a stream, so a file of several documents hashes each in order."""
    return _projected_digest(path, lambda documents: documents, _load_yaml_stream)


def _data_digest(root: Path, path: Path, runes: set[Path]) -> str:
    """Return one data input's digest for `data_path_lines`: the prose-insensitive, kern-blind digest for rune files (`rune_file_digest`), the kern-blind `glyph_file_digest` for the glyph file the kern glyphs are drawn in (`GLYPH_KERN_PATH`), `loader_data_digest` for the registry, `schema_file_digest` for a schema, and `yaml_data_digest` for the other YAML inputs."""
    if path in runes:
        return rune_file_digest(path)
    if path == root / GLYPH_KERN_PATH:
        return glyph_file_digest(path)
    if path == registry_path(root):
        return loader_data_digest(path)
    if path.suffix == ".json":
        return schema_file_digest(path)
    if path.suffix == ".yaml":
        return yaml_data_digest(path)
    return file_sha256(path)


def data_path_lines(repo_root: Path, paths: Iterable[Path]) -> list[str]:
    """Return the sorted `label\\tdigest` lines for `paths`, one per existing file, each hashed as `_data_digest` says. `data_lines` passes every data input."""
    root = Path(repo_root)
    runes = set(rune_paths(root))
    paths = list(paths)
    _read_loader_files(
        path for path in paths if path in runes or path in (root / GLYPH_KERN_PATH, registry_path(root))
    )
    return sorted(
        f"{_label(root, path)}\t{_data_digest(root, path, runes)}" for path in paths if path.is_file()
    )


def data_lines(repo_root: Path) -> list[str]:
    """Return the sorted `label\\tdigest` lines behind the `data` component, one per existing data input (`data_path_lines`). Exposed for the same reason as `path_lines`."""
    root = Path(repo_root)
    return data_path_lines(root, data_paths(root))


def data_value(repo_root: Path) -> str:
    """Return the `data` component: the hash of `data_lines`."""
    return hashlib.sha256("\n".join(data_lines(repo_root)).encode()).hexdigest()


def rune_digests(repo_root: Path) -> dict[str, str]:
    """Return every rune file's `rune_file_digest`, keyed by family name (the file stem, which spec_load checks against the `rune:` field). The string replay narrows its walk on these (`run_build.replay_families`)."""
    paths = rune_paths(Path(repo_root))
    _read_loader_files(paths)
    return {path.stem: rune_file_digest(path) for path in paths if path.is_file()}


def table_code_paths(repo_root: Path) -> list[Path]:
    """Return `pipeline_code_paths` without the gate-side code (`gate_side_paths`): the code half of `tables_value`. Everything that can change a table or the font stays, including the kernel crate, the spec loader and its crate, the emitters, the compiler, and the gates that run inside the build. A file leaves only when it is gate-side, and engine/test_build_code_closure.py checks that the build never reaches one."""
    root = Path(repo_root)
    gate_side = gate_side_paths(root)
    return [path for path in pipeline_code_paths(root) if path not in gate_side]


def tables_value(repo_root: Path) -> str:
    """Return the content key over everything the decision-table fixpoint and the font compile read: `data_value` and the hash of `table_code_paths`. A serialized window enumeration carries it, and the conformance sweep stops with an error when it no longer matches. It is narrower than the Stage A record: the gate-side code (`gate_side_paths`) feeds no table, so editing it keeps the enumeration. The contact allow-list is in neither, and a rune's kern block is in no data line at all (`rune_file_digest` leaves it out): the kernel's spec dump leaves it out (`model.KERNEL_FIELD`), and only the kern stage, which runs after the tables exist, reads it: the build crate's glyph chain and kern inventory (`engine/build-rs/src/kern_stage.rs`), and `engine/pipeline/kern.py` and the kernel's kern resolution through the kern request (`kernel_io.kern_request_json`) for the review server, none of which a table key reads."""
    root = Path(repo_root)
    lines = (
        f"table_data\t{data_value(root)}",
        f"pipeline_code\t{hash_paths(root, table_code_paths(root))}",
    )
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def stage_a(repo_root: Path) -> dict:
    """Return the Stage A components over the sources under `repo_root`, and, while the alphabet switch is set, its token under `spec_load.ALPHABET_LABEL` (`spec_load.alphabet_token`), so a record a small-alphabet run wrote never matches a whole-alphabet one, nor the reverse. With the switch unset the record holds the two components alone."""
    root = Path(repo_root)
    values = {
        "data": data_value(root),
        "pipeline_code": hash_paths(root, pipeline_code_paths(root)),
    }
    alphabet = spec_load.alphabet_token()
    if alphabet is not None:
        values[spec_load.ALPHABET_LABEL] = alphabet
    return values


def font_inputs_value(repo_root: Path) -> str:
    """Return the digest of what reaches the Regular font without moving the tables' stamp: the non-Quikscript font data (`font_data_lines`) and the runes' `kern` blocks (`kern_lines`), the two kinds of line a kern-only rebuild answers for."""
    root = Path(repo_root)
    return digest_lines(font_data_lines(root) + kern_lines(root))


def table_diff_values(
    repo_root: Path, snapshot_record: Path | None, tables: str | None, *, accept_sweep: str
) -> dict:
    """Return the table-diff corpus's inputs fingerprint (`TABLE_DIFF_COMPONENTS`): `snapshot`, the sha256 of the record of the snapshot it compares against (`engine/review/snapshot.py`), None with no snapshot; `tables`, the tables' stamp, which the build copies from the windows heads of the build it compares and the readiness check recomputes from the sources (`run_build.tables_inputs`); `font_inputs` (`font_inputs_value`); `review_code`, the review code the build runs and the sweep crate it scans with (`review_code_value`); `static`, the app's files (`static_paths`); and `accept_sweep`, which the caller gives: the digest of the accept's four-letter sweep record that applies to these inputs, or its fixed value when none applies or the one that applies found nothing (`engine/review/sweep_record.py`'s `component`)."""
    root = Path(repo_root)
    record = Path(snapshot_record) if snapshot_record is not None else None
    return {
        "snapshot": file_sha256(record) if record is not None and record.is_file() else None,
        "tables": tables,
        "font_inputs": font_inputs_value(root),
        "review_code": review_code_value(root),
        "static": hash_paths(root, static_paths(root)),
        "accept_sweep": accept_sweep,
    }


def write_stage_a(out_dir: Path, values: Mapping[str, str]) -> dict:
    """Write `values`, which `stage_a` returned, as the Stage A record under `out_dir`, and return the record. It takes the values instead of computing them, so a run writes the ones it captured before it read its inputs; `run_build_gates._settle_stage_a` says when a run writes them."""
    record = {"format": FORMAT, **values}
    (Path(out_dir) / STAGE_A_FILENAME).write_text(json.dumps(record, indent=2) + "\n")
    return record


def read_stage_a(out_dir: Path) -> dict | None:
    """Return the Stage A record under `out_dir` as `stage_a` returns its values, the alphabet token included when the record holds one, or None when it is missing, unreadable or incomplete."""
    try:
        record = json.loads((Path(out_dir) / STAGE_A_FILENAME).read_text())
    except OSError, ValueError:
        return None
    if not isinstance(record, dict):
        return None
    keys = STAGE_A_COMPONENTS + ((spec_load.ALPHABET_LABEL,) if spec_load.ALPHABET_LABEL in record else ())
    values = {key: record.get(key) for key in keys}
    if not all(isinstance(value, str) for value in values.values()):
        return None
    return values
