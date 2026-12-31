"""Content fingerprints of the build inputs, split into named components so the readiness checker can say which component is stale and what rebuilds it.

Each component is a SHA-256 over sorted lines that hold no mtimes, so two builds of the same inputs produce the same value. The lines are `label\\tdigest` pairs over file contents. The corpus manifest's `generated_at` is mtime-based and identifies a corpus build, so that exported verdicts can be matched to it. It cannot tell whether the corpus matches the sources on disk; these fingerprints can.

The review corpus carries `TABLE_DIFF_COMPONENTS` (`table_diff_values`), whose `tables` component the build copies from the windows heads of the build it compares, and whose `accept_sweep` component names the record of the accept's four-letter sweep it was built with. The stamp of the tables that the sources on disk make, which a build on disk carries when it is theirs, and what of a build is current are the program's to say (`ams_program.status`); no Python hashes a build's inputs.

The data files are hashed by the spec loader, `ams spec digests`, in one process for all of them (`_data_digests`), and the opening comment of `engine/spec-blood/digests.blood` specifies what each digest keeps of its file. A build and `ams status` take the same digests in their own processes. Each is of what the file says to its readers, so rewording a comment, a rune's prose, a `why` or a schema's hover text moves none, while a changed value, a reordered key and a prose field that comes, goes or falls blank move theirs, and a file that does not parse is hashed raw. The digests come in kinds, and this module says which key holds which:

- `data_lines`, the rune files less their `kern` blocks, the schemas, the registry and glyph_data/punctuation.yaml less its kern records: what the tables read. gate:make-test's key has the lines of the files Mono and Junior are built from (`data_path_lines`).
- `kern_lines`, the kern records of the rune files and of glyph_data/punctuation.yaml. They reach no table, no settlement and no unit of the review corpus but its kerning. gate:make-test's key has them (`make_test_key.make_test_font_lines`), since the suite checks the Junior built from the records.
- `font_data_lines`, what the full font compile reads beside the runes (`font_sources.font_data_paths`: the Latin, numeral, punctuation, composite, symbol and Shavian glyphs, the metadata, the Latin kern rules and the glyph-name map). glyph_data/punctuation.yaml, whose namer dot the tables read, has a data line too, and its line here covers the one thing its data line cannot see and no table reads, which of its glyph records share a bitmap through an alias. The review corpus's `font_inputs` component holds these lines and the kern lines, so a Latin glyph edit rebuilds the corpus.
- `rune_document_digest`, a rune file with its kern records, for the engine suite's input closure (`contracts_closure._closure_digest`), because a test can read any part of a file.

`code_file_digest` leaves a `.py` file's prose out in the same way: the file is hashed as its syntax tree with every docstring's text set to None, so rewording one moves no key built by `path_lines` or `hash_paths`. Everything the interpreter sees stays in: every identifier, every non-docstring string constant (matchers compare against error text), and every annotation, default, and decorator. The presence of each docstring stays too. A file that fails to parse or decode is hashed as raw bytes, as a data file is, so the failure stays visible. Every other file type that reaches `path_lines`, such as the app's static files, is hashed raw by `file_sha256`. The program reaches the keys by the digest of its code (`ams_program.record`), which an edit to a comment in the Blood packages leaves alone.

Three closures outside this module hash code files raw. The engine suite's closure (`contracts_closure._closure_digest`) and gate:make-test's closure (`make_test_key.make_test_closure_fingerprint`) do so because test fixtures and the closure tests read source text, so gate:engine-contracts and gate:make-test still run after a prose-only edit, except that gate:make-test takes the program by the digest of its code. The pyright gate's closure (`pyright_gate.closure_fingerprint`) does so because a `# pyright: ignore` comment changes pyright's result. The first two hash data inputs raw as well. The engine suite's closure hashes the schemas and the other YAML data inputs, so a schema hover or a data-file comment still re-runs the contracts tests whose closure holds the file. gate:make-test's closure hashes glyph_data/punctuation.yaml, which the Mono and Junior builds read, so a comment edit to it still runs `make test`. engine/test_fingerprint.py checks what the projection keeps and drops.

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
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from engine.pipeline import spec_exec, spec_load
from engine.pipeline.font_sources import font_data_paths, registry_path
from engine.tools import ams_program
from engine.tools.lock_digest import lock_digest  # re-exported: callers read `fingerprint.lock_digest`

# The inputs fingerprint of a table-diff corpus (`table_diff_values`), which compares a snapshot of the accepted build with a build and reads no site font.
TABLE_DIFF_COMPONENTS = ("snapshot", "tables", "font_inputs", "review_code", "static", "accept_sweep")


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


@functools.lru_cache(maxsize=16)
def _digests_document(root: Path, _files: object) -> dict[str, dict[str, str]]:
    """The maps of the `ams-spec-digests/1` document for the files under `root`, kept for `_files`, what the files are told apart by. Raises `spec_exec.SpecRunError` when the loader gives none, as for a file that is there and does not open."""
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

    One process of the loader reads every file, and its answer is kept for as long as `stat` says the same of each and of the program, which may be built again under a server that runs for days (`ams_program.files_key`), so the several keys of a pass start one process. Every call raises `spec_load.PROGRAM_EVENT`, since what it returns is the loader's answer whether or not this call started the process that gave it.
    """
    root = Path(os.path.abspath(repo_root))
    sys.audit(spec_load.PROGRAM_EVENT, spec_exec.GROUP)
    read = dict.fromkeys(
        [
            *data_paths(root),
            *font_data_paths(root),
            root / "engine" / "contact-allow.yaml",
            ams_program.BINARY,
        ]
    )
    return _digests_document(root, ams_program.files_key(read))


def _lines(digests: Mapping[str, str]) -> list[str]:
    return [f"{label}\t{digest}" for label, digest in digests.items()]


def font_data_lines(repo_root: Path) -> list[str]:
    """Return one `<label>#font\\t<digest>` line per file of `font_data_paths`, sorted: what the file says to the font compile and which of its glyph records share a bitmap. glyph_data/punctuation.yaml is in `data_paths`, because the namer dot's glyphs come from it, so its data line covers what it says and its line here only which records share a bitmap, which no table reads. A build makes the font alone when nothing but these files and the kern records has moved (`BuildState.need` in `engine/build-blood/build_state.blood`)."""
    return _lines(_data_digests(repo_root)["font"])


def kern_lines(repo_root: Path) -> list[str]:
    """Return one `<label>#kern\\t<digest>` line per rune file and one for glyph_data/punctuation.yaml, the file the kern glyphs are drawn in, sorted: its kern records, each less the text of its `why`. gate:make-test's key holds them (`make_test_key.make_test_font_lines`)."""
    return _lines(_data_digests(repo_root)["kern"])


def data_lines(repo_root: Path) -> list[str]:
    """Return one sorted `label\\tdigest` line per existing file of `data_paths`, so that a caller can name the file that changed."""
    return _lines(_data_digests(repo_root)["data"])


def data_path_lines(repo_root: Path, paths: Iterable[Path]) -> list[str]:
    """Return the lines of `data_lines` for `paths`, files of `data_paths`."""
    root = Path(repo_root)
    labels = {Path(path).relative_to(root).as_posix() for path in paths}
    return [line for line in data_lines(root) if line.split("\t", 1)[0] in labels]


def rune_document_digest(path: Path) -> str:
    """Return the digest of the rune file at `path`, in the glyph_data/runes/ of its checkout, with its `kern` records, each less the text of its `why`: the whole document a reader of the file sees, which the engine suite's input closure hashes (`contracts_closure._closure_digest`), since a test may read any part of a rune file."""
    root = path.parents[2]
    digest = _data_digests(root)["documents"].get(path.relative_to(root).as_posix())
    if digest is None:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
    return digest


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


# The engine/tools modules the corpus build runs that have the program compiled or start it, whose `ams sweep review-corpus` builds the corpus, as repo-relative paths. engine/test_review_code_closure.py checks that the build reaches each, and that every module it reaches outside engine/review and engine/pipeline is one of these or a width or telemetry module.
REVIEW_TOOL_MODULES = frozenset(
    {
        "engine/tools/ams_program.py",
        "engine/tools/sweep_binary.py",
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
    """Return the code the corpus build runs that no other component of its fingerprint covers: engine/review/*.py without `REVIEW_NON_BUILD_MODULES`, the modules the corpus build never imports, so an edit the build cannot execute does not make the corpus stale: the command line and the binary's caller; the modules `REVIEW_PIPELINE_MODULES` names, which give the caller the alphabet and the spec; and the engine/tools modules `REVIEW_TOOL_MODULES` names, which have the program compiled and start its sweep commands. The program, which builds the corpus (`ams sweep review-corpus`), is in the component by the digest of its code (`review_code_lines`). serve.py is the dev server and verdict_store.py the store it keeps; status.py is the readiness check, store_lock.py the lock every writer of the verdict store holds, and landing.py writes the command line of the land, which moves a pass's corpus into place and carries the store onto it (`ams sweep land`). accept.py accepts a table-diff corpus's changes by taking a new snapshot of the accepted build, and remakes a missing snapshot, and accept_sweep.py runs the accept's sweep, `ams sweep accept-sweep`, which writes its record, which the build reads through sweep_record.py. kern_routes.py is the server's kerning routes and kern_writer.py the block writer and journal they write through, which read `engine/out/build` and the rune files, write the rune files' `kern:` blocks and `var/kern/`, and touch nothing of the corpus; kern_changes.py reads which kern values differ from the accepted build's and which of those are approved, for those routes, the readiness check and the accept. engine/test_review_code_closure.py checks this set in both directions against the import graph of build.py."""
    root = Path(repo_root)
    return sorted(
        path
        for path in (root / "engine" / "review").glob("*.py")
        if path.name not in REVIEW_NON_BUILD_MODULES
    ) + sorted(root / relative for relative in REVIEW_PIPELINE_MODULES | REVIEW_TOOL_MODULES)


def review_code_lines(repo_root: Path) -> list[str]:
    """Return the lines the `review_code` component hashes: `path_lines` over `review_code_paths`, each code file projected by `code_file_digest` as every component's is, and the digest of the program's code (`ams_program.record`), which covers the HarfBuzz it links."""
    root = Path(repo_root)
    return [*path_lines(root, review_code_paths(root)), f"program\t{ams_program.record()['code']}"]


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


def font_inputs_value(repo_root: Path) -> str:
    """Return the digest of what reaches the Regular font without moving the tables' stamp: the non-Quikscript font data (`font_data_lines`) and the runes' `kern` blocks (`kern_lines`), the two kinds of input that a build makes the font alone for."""
    root = Path(repo_root)
    return digest_lines(font_data_lines(root) + kern_lines(root))


def table_diff_values(
    repo_root: Path, snapshot_record: Path | None, tables: str | None, *, accept_sweep: str
) -> dict:
    """Return the table-diff corpus's inputs fingerprint (`TABLE_DIFF_COMPONENTS`): `snapshot`, the sha256 of the record of the snapshot it compares against (`engine/review/snapshot.py`), None with no snapshot; `tables`, the tables' stamp, which the build copies from the windows heads of the build it compares and the readiness check asks the program for over the sources (`ams_program.status`); `font_inputs` (`font_inputs_value`); `review_code`, the review code the build runs and the program it scans with (`review_code_value`); `static`, the app's files (`static_paths`); and `accept_sweep`, which the caller gives: the digest of the accept's four-letter sweep record that applies to these inputs, or its fixed value when none applies or the one that applies found nothing (`engine/review/sweep_record.py`'s `component`)."""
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
