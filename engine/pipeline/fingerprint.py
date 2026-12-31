"""Content fingerprints of the build inputs, split into named components so the readiness checker can say which component is stale and what rebuilds it.

Each component is a SHA-256 over sorted lines that hold no mtimes, so two builds of the same inputs produce the same value. The lines are `label\\tdigest` pairs over file contents. The corpus manifest's `generated_at` is mtime-based and identifies a corpus build, so that exported verdicts can be matched to it. It cannot tell whether the corpus matches the sources on disk; these fingerprints can.

A build records the Stage A components (`stage_a`: the `data` its tables were made from and the program's `code`, beside the alphabet token while the alphabet switch is set) in `engine/out/build/inputs_fingerprint.json`. It deletes that record before it changes anything there, and writes the values it took before reading its inputs only once its gates pass, so a record matches the sources on disk only beside the artifacts of a passing run over them (`skip_keys.stage_a_current`). The review corpus carries `TABLE_DIFF_COMPONENTS` (`table_diff_values`), whose `tables` component the build copies from the windows heads of the build it compares, and whose `accept_sweep` component names the record of the accept's four-letter sweep it was built with.

`tables_value` is the source stamp a serialized window enumeration carries, so a reader can tell whether the tables on disk were built from the sources on disk. Its data half covers what the tables read: each rune file without its `kern` block, which the kernel's spec dump leaves out too, the schemas, the registry and glyph_data/punctuation.yaml. Its code half is the program whole, what the gates alone run of it among it, because no list here says which source reaches a build. No Python is in it or in Stage A, since none decides what a build makes. The program stamps its files itself (`BuildStamps` in `engine/build-blood/build_stamps.blood`), and engine/test_fingerprint.py holds the two to one answer.

The data files are hashed by the spec loader, `ams spec digests`, in one process for all of them (`_data_digests`), and the opening comment of `engine/spec-blood/digests.blood` specifies what each digest keeps of its file. A build takes the same digests in its own process. Each is of what the file says to its readers, so rewording a comment, a rune's prose, a `why` or a schema's hover text moves none, while a changed value, a reordered key and a prose field that comes, goes or falls blank move theirs, and a file that does not parse is hashed raw. The digests come in five kinds, and this module says which key holds which:

- `data_lines`, the rune files less their `kern` blocks, the schemas, the registry and glyph_data/punctuation.yaml less its kern records: what the tables read. They are behind the `data` component, the tables' stamp and the string replay's, and in the run_build skip key. `rune_digests` gives the rune files' alone, which the deep replay's narrowing uses.
- `kern_lines`, the kern records of the rune files and of glyph_data/punctuation.yaml. They reach no table, no settlement and nothing the review corpus shows, so of the build's keys they are in the run_build skip key alone, and a kern edit rebuilds the font and nothing else (`skip_keys.kern_only_rebuild`). gate:make-test's key has the same lines (`make_test_key.make_test_font_lines`), since the suite checks the Junior built from the records.
- `font_data_lines`, what the full font compile reads beside the runes (`font_sources.font_data_paths`: the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, the Latin kern rules and the glyph-name map). No table or settlement reads them, so they are in no Stage A component and not in the tables' stamp. Of the build's keys they reach the run_build skip key alone, and a moved one, like a moved kern line, makes the cycle recompile the font over the tables on disk. glyph_data/punctuation.yaml is the exception: the namer dot's glyphs come from it, so it keeps its data line, and an edit to what it says, the angle parentheses and `space` among its records, rebuilds the tables. Its font-data line covers the one thing its data line cannot see and no table reads, which of its glyph records share a bitmap through an alias, so writing an alias out recompiles the font and nothing else. The review corpus's `font_inputs` component holds the font-data lines and the kern lines, so a Latin glyph edit rebuilds the corpus.
- `rune_document_digest`, a rune file with its kern records, for the engine suite's input closure (`contracts_closure._closure_digest`), because a test can read any part of a file.
- `contact_allow_digest`, the human-reviewed contact allow-list. It is in no component, not even `data`: only the defect gate reads it, so its digest (under `CONTACT_ALLOW_LABEL`) is only in the artifact cycle's run_build skip key, and the build after a changed signature reuses the tables on disk and runs that gate again.

`code_file_digest` leaves a `.py` file's prose out in the same way: the file is hashed as its syntax tree with every docstring's text set to None, so rewording one moves no key built by `path_lines` or `hash_paths`. Everything the interpreter sees stays in: every identifier, every non-docstring string constant (matchers compare against error text), and every annotation, default, and decorator. The presence of each docstring stays too. A file that fails to parse or decode is hashed as raw bytes, as a data file is, so the failure stays visible. Every other file type that reaches `path_lines`, such as the app's static files, is hashed raw by `file_sha256`. The Blood packages' sources reach the keys through `blood_build.key_lines`, which leaves out their whole-line comments in the same way and hashes their manifests and lock raw.

Three closures outside this module hash code files raw. The engine suite's closure (`contracts_closure._closure_digest`) and gate:make-test's closure (`make_test_key.make_test_closure_fingerprint`) do so because test fixtures and the closure tests read source text, so gate:engine-contracts and gate:make-test still run after a prose-only edit, except that gate:make-test takes the Blood packages' sources from `blood_build.key_lines`, which leaves their whole-line comments out. The pyright gate's closure (`pyright_gate.closure_fingerprint`) does so because a `# pyright: ignore` comment changes pyright's result. The first two hash data inputs raw as well. The engine suite's closure hashes the schemas and the other YAML data inputs, so a schema hover or a data-file comment still re-runs the contracts tests whose closure holds the file. gate:make-test's closure hashes glyph_data/punctuation.yaml, which the Mono and Junior builds read, so a comment edit to it still runs `make test`. engine/test_fingerprint.py checks what the projection keeps and drops.

The fonts and `uv.lock`, which a version bump rewrites, have version-blind digests too, so neither moves a key that hashes it this way. The bump still reruns the engine suite and pyright, whose closures hash pyproject.toml raw, and gate:make-test, whose closure hashes glyph_data/metadata.yaml raw. A build writes the new version into each font's `name` table and `head.fontRevision`, and `make bump-minor` refreshes `uv.lock`, where only the project's own `[[package]]` block changes.

- `font_content_digest` hashes a font table by table from the bytes the `sfnt` reader returns: the sorted table tags, then each table's length and digest, leaving out `head` and `name` (`FONT_VERSION_TABLES`). `head` holds the revision, the checksum adjustment, and the modification time, and `name` holds the version strings. A shaper reads neither to position a glyph. `head` also holds `unitsPerEm`, but an edit to `units_per_em` in glyph_data/metadata.yaml still reaches the digest through `CFF `: the font compile writes the matrix as 1/unitsPerEm (engine/build-blood/cff_write.blood), and engine/test_fingerprint.py checks that such fonts digest apart. Only a hand edit to `head.unitsPerEm` alone would go unseen, and nothing in the tree makes one. Every table that can affect a shaped run stays (`CFF `, `hmtx`, `GPOS`, `GSUB`, `cmap`), and so does the list of tables. A file fontTools cannot open, or whose table it cannot read, is hashed as raw bytes.
- `lock_digest` (in `engine.tools.lock_digest`, a separate module because the pyright gate also hashes the lock and must not import engine.pipeline) removes the project's own block from the lock and hashes the rest, so a changed dependency pin or an added or removed package still moves it.
"""

from __future__ import annotations

import ast
import errno
import functools
import hashlib
import json
import os
import struct
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from engine.pipeline import spec_exec, spec_load
from engine.pipeline.font_sources import font_data_paths, registry_path
from engine.tools import ams_program, blood_build, harfbuzz_source
from engine.tools.lock_digest import lock_digest  # re-exported: callers read `fingerprint.lock_digest`

# The form of the Stage A record, which the program writes (`STAGE_A_FORMAT` in `engine/build-blood/build_stamps.blood`).
STAGE_A_FORMAT = "ams-stage-a/1"
# The inputs fingerprint of a table-diff corpus (`table_diff_values`), which compares a snapshot of the accepted build with a build and reads no site font.
TABLE_DIFF_COMPONENTS = ("snapshot", "tables", "font_inputs", "review_code", "static", "accept_sweep")
STAGE_A_FILENAME = "inputs_fingerprint.json"


def file_sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of a file's bytes, streamed so the file is never held in memory whole. engine/test_fingerprint.py checks that no engine module hashes a file it read whole, and that the inline copies in modules that cannot import this one return the same value. Each caller handles a missing file itself."""
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def rune_paths(repo_root: Path) -> list[Path]:
    return sorted((Path(repo_root) / "glyph_data" / "runes").glob("*.yaml"))


def data_paths(repo_root: Path) -> list[Path]:
    root = Path(repo_root)
    paths = rune_paths(root)
    paths += sorted((root / "engine" / "schema").glob("*.json"))
    paths += [
        registry_path(root),
        root / "glyph_data" / "punctuation.yaml",
    ]
    return paths


DIGESTS_FORMAT = "ams-spec-digests/1"  # the format of the document `ams spec digests` writes
FONT_LINE_SUFFIX = "#font"  # ends the label of a font-data line (`font_data_lines`)
KERN_LINE_SUFFIX = "#kern"  # ends the label of a file's kern line (`kern_lines`)
CONTACT_ALLOW_LABEL = "engine/contact-allow.yaml"
RUNE_LABEL_PREFIX = "glyph_data/runes/"
# How old a file's last change has to be before its times tell it from a later content of the same size, in nanoseconds: more than a step of the clock the system stamps files with.
_SETTLED_AGE = 20_000_000


def _file_states(root: Path) -> tuple[tuple[str, int, int, int, int], ...]:
    """What `stat` says of every file under `root` that `ams spec digests` reads and that is there: the path, the inode, the size, and the times of the last change to the content and to the file."""
    states = []
    for path in dict.fromkeys([*data_paths(root), *font_data_paths(root), root / CONTACT_ALLOW_LABEL]):
        try:
            found = path.stat()
        except OSError:
            continue
        states.append((str(path), found.st_ino, found.st_size, found.st_mtime_ns, found.st_ctime_ns))
    return tuple(states)


@functools.lru_cache(maxsize=16)
def _digests_document(root: Path, state: object) -> dict[str, dict[str, str]]:
    """The maps of the `ams-spec-digests/1` document for the files under `root`, kept for `state`, what the files are told apart by. Raises `spec_exec.SpecRunError` when the loader gives none, as for a file that is there and does not open."""
    ams_program.ensure_built()
    answer = spec_exec.run(["digests", str(root)])
    if answer.returncode != 0:
        raise spec_exec.SpecRunError(f"ams spec digests exited {answer.returncode}: {answer.stderr.strip()}")
    document: Any = json.loads(answer.stdout)
    if not isinstance(document, dict) or document.pop("format", None) != DIGESTS_FORMAT:
        raise spec_exec.SpecRunError(
            f"ams spec digests answered something other than an {DIGESTS_FORMAT} document"
        )
    return document


def _data_digests(repo_root: Path) -> dict[str, dict[str, str]]:
    """Return the content digests of the data files under `repo_root`: `data`, `kern`, `font`, `documents` and `allow`, each a map from label to digest in the labels' order, without the files that are not there. A caller changes none of them, because the next caller gets the same maps.

    One process of the loader reads every file, and its answer is kept for as long as `stat` says the same of each (`_file_states`), so the several keys of a pass start one process. A file changed so recently that another change could leave its times as they are (`_SETTLED_AGE`) has the files read again on the next call. Every call raises `spec_load.PROGRAM_EVENT`, since what it returns is the loader's answer whether or not this call started the process that gave it.
    """
    root = Path(os.path.abspath(repo_root))
    sys.audit(spec_load.PROGRAM_EVENT, spec_exec.GROUP)
    now = time.time_ns()
    states = _file_states(root)
    settled = all(now - changed > _SETTLED_AGE for *_rest, changed in states)
    return _digests_document(root, states if settled else (states, now))


def _lines(digests: Mapping[str, str]) -> list[str]:
    return [f"{label}\t{digest}" for label, digest in digests.items()]


def font_data_lines(repo_root: Path) -> list[str]:
    """Return one `<label>#font\\t<digest>` line per file of `font_data_paths`, sorted: what the file says to the font compile and which of its glyph records share a bitmap. glyph_data/punctuation.yaml is in `data_paths`, because the namer dot's glyphs come from it, so its data line covers what it says and its line here only which records share a bitmap, which no table reads. These lines are the run_build skip key's font-data lines (`skip_keys.run_build_skip_lines`). They are in no Stage A component and not in the tables' stamp, because no table depends on a Latin or Shavian glyph: a moved font-data line alone makes the cycle recompile the font over the tables on disk, as a moved kern line does (`skip_keys.kern_only_rebuild`)."""
    return _lines(_data_digests(repo_root)["font"])


def kern_lines(repo_root: Path) -> list[str]:
    """Return one `<label>#kern\\t<digest>` line per rune file and one for glyph_data/punctuation.yaml, the file the kern glyphs are drawn in, sorted: its kern records, each less the text of its `why`. They are the kern lines of the run_build skip key (`skip_keys.run_build_skip_lines`), where a kern edit moves only its file's line, which the cycle reads as a kern-only rebuild (`skip_keys.kern_only_rebuild`), and of gate:make-test's key (`make_test_key.make_test_font_lines`)."""
    return _lines(_data_digests(repo_root)["kern"])


def data_lines(repo_root: Path) -> list[str]:
    """Return the sorted `label\\tdigest` lines behind the `data` component, one per existing file of `data_paths`, so that a caller can name the file that changed."""
    return _lines(_data_digests(repo_root)["data"])


def data_path_lines(repo_root: Path, paths: Iterable[Path]) -> list[str]:
    """Return the lines of `data_lines` for `paths`, files of `data_paths`."""
    root = Path(repo_root)
    labels = {Path(path).relative_to(root).as_posix() for path in paths}
    return [line for line in data_lines(root) if line.split("\t", 1)[0] in labels]


def data_value(repo_root: Path) -> str:
    """Return the `data` component: the hash of `data_lines`."""
    return digest_lines(data_lines(repo_root))


def rune_digests(repo_root: Path) -> dict[str, str]:
    """Return every rune file's digest of `data_lines`, keyed by family name (the file stem, which the spec loader checks against the `rune:` field). The deep replay's record holds them (`skip_keys.record_deep_replay_green`)."""
    digests = _data_digests(repo_root)["data"]
    return {
        Path(label).stem: digest for label, digest in digests.items() if label.startswith(RUNE_LABEL_PREFIX)
    }


def _file_digest(path: Path, kind: str, root: Path) -> str:
    """The digest of one file under `root` in the map `kind`. Raises `FileNotFoundError` for a file that is not there."""
    digest = _data_digests(root)[kind].get(path.relative_to(root).as_posix())
    if digest is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    return digest


def rune_document_digest(path: Path) -> str:
    """Return the digest of the rune file at `path`, in the glyph_data/runes/ of its checkout, with its `kern` records, each less the text of its `why`: the whole document a reader of the file sees, which the engine suite's input closure hashes (`contracts_closure._closure_digest`), since a test may read any part of a rune file."""
    return _file_digest(path, "documents", path.parents[2])


def contact_allow_digest(path: Path) -> str:
    """Return the digest of the contact allow-list at `path`, the `CONTACT_ALLOW_LABEL` of its checkout. Only the artifact cycle's run_build skip key uses it. Adding or changing a signature moves it; rewording a `why` does not."""
    return _file_digest(path, "allow", path.parents[1])


REVIEW_NON_BUILD_MODULES = frozenset(
    {
        "accept.py",
        "accept_sweep.py",
        "serve.py",
        "verdict_store.py",
        "status.py",
        "store_lock.py",
        "landing.py",
        "kern_changes.py",
        "kern_routes.py",
        "kern_writer.py",
    }
)


# The engine/tools modules the corpus build runs that build or start the program, whose `ams sweep review-corpus` builds the corpus, as repo-relative paths: the module that builds it, the one that starts its sweep commands, and the fetch of the HarfBuzz source the binary's HarfBuzz library is compiled from, which `review_code_lines` also pins by the lock's hash. engine/test_review_code_closure.py checks that the build reaches each, and that every module it reaches outside engine/review and engine/pipeline is one of these or a width or telemetry module.
REVIEW_TOOL_MODULES = frozenset(
    {
        "engine/tools/ams_program.py",
        "engine/tools/sweep_binary.py",
        "engine/tools/harfbuzz_source.py",
    }
)


# The modules of engine/pipeline that decide something of the corpus, as repo-relative paths: the alphabet the request names (`alphabet.py`, and `labels.py`, by which it reads a narrowed one), and the spec's dump, which `spec_load.py` takes from the loader and `kernel_io.py` writes for a spec in memory, with the fields `model.py` declares. No stamp of a build holds them, since no build runs them. engine/test_review_code_closure.py holds every module of engine/pipeline that the corpus build reaches to this list or to its own of the ones that decide nothing.
REVIEW_PIPELINE_MODULES = frozenset(
    {
        "engine/pipeline/alphabet.py",
        "engine/pipeline/kernel_io.py",
        "engine/pipeline/labels.py",
        "engine/pipeline/model.py",
        "engine/pipeline/spec_load.py",
    }
)


def review_code_paths(repo_root: Path) -> list[Path]:
    """Return the code the corpus build runs that no other component of its fingerprint covers: engine/review/*.py without `REVIEW_NON_BUILD_MODULES`, the modules the corpus build never imports, so an edit the build cannot execute does not make the corpus stale: the command line and the binary's caller; the modules `REVIEW_PIPELINE_MODULES` names, which give the caller the alphabet and the spec; and the engine/tools modules `REVIEW_TOOL_MODULES` names, which build the program and start its sweep commands. The program's sources, which build the corpus (`ams sweep review-corpus`), are in the component through `blood_build.key_lines` (`review_code_lines`). serve.py is the dev server and verdict_store.py the store it keeps; status.py is the readiness check, store_lock.py the lock every writer of the verdict store holds, and landing.py writes the command line of the land, which moves a pass's corpus into place and carries the store onto it (`ams sweep land`). accept.py accepts a table-diff corpus's changes by taking a new snapshot of the accepted build, and remakes a missing snapshot, and accept_sweep.py runs the accept's sweep, `ams sweep accept-sweep`, which writes its record, which the build reads through sweep_record.py. kern_routes.py is the server's kerning routes and kern_writer.py the block writer and journal they write through, which read `engine/out/build` and the rune files, write the rune files' `kern:` blocks and `var/kern/`, and touch nothing of the corpus; kern_changes.py reads which kern values differ from the accepted build's and which of those are approved, for those routes, the readiness check and the accept. engine/test_review_code_closure.py checks this set in both directions against the import graph of build.py."""
    root = Path(repo_root)
    return sorted(
        path
        for path in (root / "engine" / "review").glob("*.py")
        if path.name not in REVIEW_NON_BUILD_MODULES
    ) + sorted(root / relative for relative in REVIEW_PIPELINE_MODULES | REVIEW_TOOL_MODULES)


def harfbuzz_pin_line(repo_root: Path) -> str:
    """Return the line that names the HarfBuzz the program links: the uharfbuzz sdist `uv.lock` pins, by version and SHA-256 (`harfbuzz_source.locked_pin`), whose source the sweep package's library is compiled from and which the Python `Shaper` runs as a wheel of the same version. A lock that does not read, or pins no such sdist, gives a line saying so, so the value stays computable over a tree without a lock."""
    try:
        pin = harfbuzz_source.locked_pin(Path(repo_root) / "uv.lock")
    except harfbuzz_source.HarfBuzzSourceError:
        return f"{harfbuzz_source.PACKAGE}\tunpinned"
    return f"{harfbuzz_source.PACKAGE}\t{pin.version}\tsha256:{pin.sha256}"


def review_code_lines(repo_root: Path) -> list[str]:
    """Return the sorted lines the `review_code` component hashes: `path_lines` over `review_code_paths`, each code file projected by `code_file_digest` as every component's is, `harfbuzz_pin_line`, and the program's lines (`blood_build.key_lines`)."""
    root = Path(repo_root)
    return sorted(
        [
            *path_lines(root, review_code_paths(root)),
            harfbuzz_pin_line(root),
            *blood_build.key_lines(root),
        ]
    )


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
    """Return the AST dump of a Python source with its docstrings blanked. The dump has no line positions, so comments, blank lines, and shifted line numbers don't change it; identifiers, constants, annotations, defaults, and decorators do. The dump's text is the running Python's, and it differs between minor versions (3.15's leaves out the default `ctx=Load()` that 3.14's prints), so every key over Python code depends on the minor version; `.python-version` pins it for every checkout and every tree a remake exports, and engine/test_fingerprint.py checks that the running Python is the pinned one."""
    return ast.dump(_without_docstrings(ast.parse(raw)))


_CODE_PROJECTIONS: dict[str, Callable[[bytes], str]] = {".py": _projected_python}
_CODE_DIGESTS: dict[tuple[str, str], str] = {}


def code_file_digest(path: Path) -> str:
    """Return a prose-insensitive digest for a `.py` file (the module docstring says what the projection drops), and `file_sha256` for any other suffix. The suffix is checked before the file is opened, so a font reaching `path_lines` is streamed and never read whole. A file that fails to parse or decode digests to its raw bytes, so two broken drafts don't share a value.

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


def tables_value(repo_root: Path) -> str:
    """Return the stamp of the tables the sources under `repo_root` make (the tables' windows head, the kern inventory and the corpus carry it): the hash of `data_lines` and of the program's code (`blood_build.code_digest`). A build writes the same value (`BuildStamps.of` in `engine/build-blood/build_stamps.blood`), its program's code as the program's own record gives it, so a build on disk is the sources' when the two agree. No Python is in it, since none decides what a build makes."""
    root = Path(repo_root)
    return digest_lines([*data_lines(root), f"code\t{blood_build.code_digest(root)}"])


def stage_a(repo_root: Path) -> dict[str, str]:
    """Return what the Stage A record of a passing build of the sources under `repo_root` holds (`BuildStamps.stage_a_text`): the `data` component, the program's `code`, and, while the alphabet switch is set, its token under `spec_load.ALPHABET_LABEL`, so a record a small-alphabet run wrote never matches a whole-alphabet one."""
    root = Path(repo_root)
    values = {"data": data_value(root), "code": blood_build.code_digest(root)}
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
    """Return the table-diff corpus's inputs fingerprint (`TABLE_DIFF_COMPONENTS`): `snapshot`, the sha256 of the record of the snapshot it compares against (`engine/review/snapshot.py`), None with no snapshot; `tables`, the tables' stamp, which the build copies from the windows heads of the build it compares and the readiness check recomputes from the sources (`run_build.tables_inputs`); `font_inputs` (`font_inputs_value`); `review_code`, the review code the build runs and the program it scans with (`review_code_value`); `static`, the app's files (`static_paths`); and `accept_sweep`, which the caller gives: the digest of the accept's four-letter sweep record that applies to these inputs, or its fixed value when none applies or the one that applies found nothing (`engine/review/sweep_record.py`'s `component`)."""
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


def read_stage_a(out_dir: Path) -> dict[str, str] | None:
    """Return the Stage A record a build left under `out_dir` as `stage_a` returns its values, or None when it is missing or does not read as one."""
    try:
        record = json.loads((Path(out_dir) / STAGE_A_FILENAME).read_text())
    except OSError, ValueError:
        return None
    if not isinstance(record, dict) or record.pop("format", None) != STAGE_A_FORMAT:
        return None
    return record if all(isinstance(value, str) for value in record.values()) else None
