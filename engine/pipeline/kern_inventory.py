"""The kern inventory, `kern-inventory.json`: what the review app's kerning view (`#view=kern`) draws. The view shapes nothing, since the browser's shaping cannot serve it: a span or a margin inside a run breaks the contextual substitutions, and the browser cannot say which glyphs it drew. It draws each witness as squares at the pen positions the inventory gives, and a kern value is a whole-pixel shift of everything after its junction, which the view applies itself. So the inventory holds no kern value: everything in it follows from the tables and the drawings, a `kern:` edit changes none of it, and the view takes the values from the review server's `GET /kern` (`engine/review/kern_routes.py`).

`run_build` writes it once read-back has passed, beside `kern-classes.json` (`write_inventory`), and only on a build: a `--kern-only` pass runs the glyph chain without it, and its staged publish leaves the inventory under `engine/out/build` in place. The file is stamped with the tables' stamp (`run_build.tables_inputs`, which hashes the rune files without their `kern` blocks and the pipeline's code, this module and the build crate included) and the digest of its other sources, the Manual pages its words come from (`MANUAL_PAGES`) and the glyph-name map that types its kern glyphs (`GLYPH_NAMES`), under the stamp's `manual` key, the one the kernel crate's document writes (`sources_digest`). A build whose stamp matches the file's leaves the file as it is and spawns nothing (`stamp_of`, `inventory_stamp`); any other builds it, and the binary puts the file in place by a rename, so the review server, which reads it from this directory, never reads a torn file. `artifact_cycle.BUILD_ARTIFACT_NAMES` lists it, so a build directory without it is no build a cycle skips. The Manual pages and the glyph-name map are in no table key, so an edit to either reaches the inventory with the next full build: the pages are in no build key at all, and an edit to the map, a font-data line of the run_build key (`fingerprint.font_data_paths`), plans a `--kern-only` pass, which leaves the inventory as it is, stale until then, as the review server reports it (`kern_routes`).

**The build crate builds it.** One `ams-build kern-inventory` process (`engine/build-rs/src/kern_inventory.rs`, whose module doc specifies the request, the run, the answer and its errors) mints the settled cells as the glyph chain does, resolves the runes' `kern:` records as the kern stage does, sweeps every late-formation guard verdict of the spec before it settles anything, gives every facing pair and every joined group a witness, a real text whose settlement puts one of its member cell pairs side by side, settling each candidate text through the kernel, so no text is in the inventory that the kernel has not settled to the cells it shows, lays out the document and holds it to its shape. `engine/kernel-rs/src/kern_ladder.rs` specifies the witness search (**Witnesses.** gives its steps, **Kern glyphs.** how a text holds a punctuation mark), `engine/kernel-rs/src/kern_document.rs` the document (**Positions.** and **The document.**), and `engine/build-rs/src/kern_inventory/inventory_shape.rs` is the authority on its shape. The crate reads the Manual's words from the pages itself (`engine/build-rs/src/kern_inventory/manual_words.rs`, which refuses a character reference it does not read, naming the page, the line and what to write instead) and types each kern glyph with the code point the glyph-name map gives it.

`request_document` writes the request: the glyph chain's (`glyph_chain_exec.request_document`, every output null and nothing answered) under its own format, with the inventory section: the Manual pages (`MANUAL_PAGES` under a repository root), the glyph-name map the font compile reads, and the inventory's path. `run` hands the binary the spec's dump (`kernel_exec._spec_dump`), the request and any canned answers (`kernel_io.settle_answers_json`), each written into a scratch directory it removes when it ends, with the settlement mode flags (`kernel_exec.settlement_flags`), and reaps the process with its peaks (`peak_rss.reap_peaks_bytes`), killing it once it has not answered and exited within `TIMEOUT`. `decode` reads the answer and raises each refusal it carries: `kern.KernInternalError`, then a configuration mismatch (`kern._check_configs`) and `kern.KernError`, then `KernInventoryError`. The binary's exit 1, a refusal of its input (a Manual page reference it does not read, or a formation question the guard cannot answer, among them), raises `KernInventoryRefusal` with its message. A binary that cannot answer raises `KernInventoryRunError`: a signal or any other exit, stderr on a clean exit, no answer within `TIMEOUT`, or an answer outside the specification, each named. A build records the two refusals red with their class and message and no traceback, and lets `KernInventoryRunError` propagate (`run_build.full_run`).

**The position check** is a gate over what a build wrote, not a step of the build: after the Manual-pin gate, a build and a `--gates-only` pass shape every text of the inventory with HarfBuzz over the compiled font with `kern` off and hold each glyph's name and pen position to it (`run_build_gates.kern_inventory_check_failure`, through the sweep binary's `check-inventory`, `engine/tools/check_inventory_exec.py`). A test hands `write_inventory` a stand-in settler's answers in place of the kernel (`answers`), and then no guard sweep runs.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.pipeline import build_exec, glyph_chain_exec, kern, kernel_exec, kernel_io
from engine.pipeline.model import CellId, GlyphRecord, ResolvedSpec
from engine.tools.peak_rss import ReapedPeaks, reap_peaks_bytes, rss_token

REPO_ROOT = Path(__file__).resolve().parents[2]
KERN_INVENTORY_JSON = "kern-inventory.json"
INVENTORY_FORMAT = "ams-kern-inventory/1"
# The pages whose Quikscript words the inventory settles: The Manual, and the site's front page, which quotes it.
MANUAL_PAGES = ("site/the-manual.html", "site/index.html")
REQUEST_FORMAT = "ams-kern-inventory-request/1"
ANSWER_FORMAT = "ams-kern-inventory-answer/1"
# The glyph-name map the font compile reads, which types each kern glyph.
GLYPH_NAMES = REPO_ROOT / "postscript_glyph_names.yaml"
# The name the glyph-name map's line carries in `sources_digest`, whatever path the map is read from.
GLYPH_NAMES_LABEL = GLYPH_NAMES.name
# What the binary did with a built document, as `output_sink` counts a write.
FILES = ("changed", "written", "kept")
# How long the binary may take to answer before it is killed. A build's inventory settles in about two seconds (`[t] kern_inventory`), so this bounds a stopped or stalled process, not a slow one, as `readback_exec.TIMEOUT` does read-back's.
TIMEOUT = 300
ERROR_PREFIX = "ams-build: "


class KernInventoryError(Exception):
    """The inventory cannot be built: a kern glyph has no code point to type it with, the crate refuses a witness it settled (a text that breaks between two cells no facing pair holds, or joins two no joined group holds, or holds a boundary other than a ZWNJ) or a rune no code point types, or the document breaks its shape. It is an answer of the binary's, not a failure of it, so a build records it red with its class and message (`run_build.failure_text`)."""


class KernInventoryRefusal(Exception):
    """The binary refused its input (its exit 1), with its one-line message: a Manual page reference it does not read, a formation question the guard cannot answer, a request, spec, page or table that is not what its module doc describes. It is no failure of the binary, so a build records it red with its class and message (`run_build.failure_text`), with no traceback."""


class KernInventoryRunError(build_exec.RunError):
    """The binary answered or failed other than its module doc specifies: a signal or an exit other than 0 and 1, stderr on a clean exit, no answer within `TIMEOUT`, or an answer outside its specification."""


def read_manual_pages(repo_root: Path = REPO_ROOT) -> dict[str, bytes | None]:
    """Return each of `MANUAL_PAGES`' bytes by its repo-relative name, or None for a page that does not exist."""
    pages: dict[str, bytes | None] = {}
    for name in MANUAL_PAGES:
        try:
            pages[name] = (Path(repo_root) / name).read_bytes()
        except FileNotFoundError:
            pages[name] = None
    return pages


def read_glyph_name_map(path: Path = GLYPH_NAMES) -> bytes | None:
    """Return the bytes of the glyph-name map at `path`, or None when it does not exist."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def sources_digest(pages: Mapping[str, bytes | None], glyph_names: bytes | None) -> str:
    """Return the digest of the inventory's sources besides the tables, which its stamp carries under `manual`: one line for each of `MANUAL_PAGES` (`pages`, as `read_manual_pages` reads them) and then one for the glyph-name map (`glyph_names`, as `read_glyph_name_map` reads it) under `GLYPH_NAMES_LABEL`, each the name and the file's sha256, or `missing`. The build crate computes the same digest from the files it reads (`sources_digest` in engine/build-rs/src/kern_inventory.rs); engine/test_kern_inventory.py holds the two equal."""
    held = [(name, pages.get(name)) for name in MANUAL_PAGES] + [(GLYPH_NAMES_LABEL, glyph_names)]
    lines = [
        f"{name}\t{'missing' if data is None else hashlib.sha256(data).hexdigest()}" for name, data in held
    ]
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def inventory_stamp(tables_inputs: str, pages: Mapping[str, bytes | None], glyph_names: bytes | None) -> dict:
    """Return the stamp an inventory built over tables stamped `tables_inputs`, the Manual pages `pages` and the glyph-name map `glyph_names` carries."""
    return {"tables": tables_inputs, "manual": sources_digest(pages, glyph_names)}


def stamp_of(path: Path) -> dict | None:
    """Return the stamp of the inventory at `path`, or None when it is missing, does not parse, or is another format's."""
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not isinstance(document, dict) or document.get("format") != INVENTORY_FORMAT:
        return None
    stamp = document.get("stamp")
    return stamp if isinstance(stamp, dict) else None


@dataclass(frozen=True)
class InventoryOutcome:
    """What `write_inventory` did: kept the file whose stamp matched, or built it, with the counts its timing line reports and the `kern-inventory` process's resident peak in bytes (`resident`, None where it cannot be read)."""

    kept: bool
    texts: int = 0
    pairs: int = 0
    sources: Mapping[str, int] = field(default_factory=dict)
    settled: int = 0
    resident: int | None = None

    def tokens(self) -> str:
        if self.kept:
            return "kept=true"
        sources = " ".join(f"{name}={count}" for name, count in sorted(self.sources.items()))
        peak = "" if self.resident is None else f" {rss_token(self.resident)}"
        return f"facing_pairs={self.pairs} texts={self.texts} settled={self.settled} {sources}{peak}"


@dataclass(frozen=True)
class Answer:
    """A decoded answer for an inventory kept or built: whether the target was kept, and for a built one the counts `InventoryOutcome` carries and what the binary did with the document (`FILES`)."""

    kept: bool
    texts: int = 0
    pairs: int = 0
    settled: int = 0
    sources: Mapping[str, int] = field(default_factory=dict)
    file: str | None = None

    def outcome(self, resident: int | None) -> InventoryOutcome:
        """The outcome `write_inventory` returns for this answer, with the binary's resident peak."""
        if self.kept:
            return InventoryOutcome(kept=True)
        return InventoryOutcome(
            kept=False,
            texts=self.texts,
            pairs=self.pairs,
            sources=dict(self.sources),
            settled=self.settled,
            resident=resident,
        )


@dataclass(frozen=True)
class Ran:
    """One run of the binary: its stdout, its stderr (its `[t]` lines when asked for them, nothing otherwise) and its peaks."""

    stdout: bytes
    stderr: str
    peaks: ReapedPeaks


def request_document(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    target: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    repo_root: Path = REPO_ROOT,
    glyph_names: Path = GLYPH_NAMES,
) -> dict[str, Any]:
    """The request over `configs`' tables under `tables_dir`, stamped `inputs`, for the inventory at `target`, as the module docstring says: the namer dot's drawings `namer_dots` (`run_build.namer_dot_glyphs`), the Manual pages under `repo_root`, and the glyph-name map `glyph_names`."""
    document = glyph_chain_exec.request_document(
        spec, tables_dir, configs, inputs, namer_dots=namer_dots, allow=()
    )
    document["format"] = REQUEST_FORMAT
    document["inventory"] = {
        "pages": [{"name": name, "path": str(Path(repo_root) / name)} for name in MANUAL_PAGES],
        "glyph_names": str(glyph_names),
        "target": str(target),
    }
    return document


def run(
    spec: ResolvedSpec,
    request: Mapping[str, Any],
    *,
    answers: Iterable[kernel_io.SettleAnswer] | None = None,
    unlisted: str = "refused",
    modes: kernel_exec.SettlementModes | None = None,
    timings: bool = False,
    echo: bool = False,
    timeout: float = TIMEOUT,
) -> Ran:
    """Run the binary on `spec` and `request` and return what it wrote (`Ran`): with `answers`, settling from them (`kernel_io.settle_answers_json`, a text they do not list answered as `unlisted` says), and otherwise through the kernel in `modes`, the process's own mode set when None; `timings` asks for its `[t]` lines and `echo` for the kern request it builds (`--kern-request`) in place of the answer. Raises `KernInventoryRefusal` with the binary's message for its exit 1, and `KernInventoryRunError` for any other exit but 0, a signal among them, for stderr on a clean exit unasked for, and for a binary that has not answered and exited within `timeout` seconds, closed pipes or not, which is killed and reaped first."""
    build_exec.ensure_built()
    dump = kernel_exec._spec_dump(spec)
    with tempfile.TemporaryDirectory() as scratch:
        request_path = Path(scratch) / "request.json"
        request_path.write_text(json.dumps(request) + "\n")
        arguments = ["kern-inventory", str(dump), str(request_path), *kernel_exec.settlement_flags(modes)]
        if answers is not None:
            answers_path = Path(scratch) / "answers.json"
            answers_path.write_text(kernel_io.settle_answers_json(answers, unlisted=unlisted) + "\n")
            arguments.append(f"--settle-answers={answers_path}")
        if timings:
            arguments.append("--timings")
        if echo:
            arguments.append("--kern-request")
        process = build_exec.spawn(arguments, stdin=subprocess.DEVNULL)
        drained: dict[str, bytes] = {}

        def drain(name: str, stream) -> None:
            drained[name] = stream.read()

        readers = [
            threading.Thread(target=drain, args=(name, stream), daemon=True)
            for name, stream in (("stdout", process.stdout), ("stderr", process.stderr))
        ]
        deadline = time.monotonic() + timeout
        try:
            for reader in readers:
                reader.start()
            for reader in readers:
                reader.join(max(0.0, deadline - time.monotonic()))
            if any(reader.is_alive() for reader in readers) or not build_exec.exited_by(process, deadline):
                raise KernInventoryRunError(
                    f"the build binary gave no answer within {timeout:g} seconds on kern-inventory"
                )
            peaks = reap_peaks_bytes(process)
            if process.returncode is None:
                process.wait()
        except BaseException:
            process.kill()
            process.wait()
            raise
        finally:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
    errors = drained["stderr"].decode(errors="replace")
    if process.returncode == 1:
        raise KernInventoryRefusal(errors.strip().removeprefix(ERROR_PREFIX))
    if process.returncode != 0:
        raise KernInventoryRunError(
            f"the build binary exited {process.returncode} on kern-inventory: {errors.strip()}"
        )
    if errors and not timings:
        raise KernInventoryRunError(
            f"the build binary wrote to stderr on a clean kern-inventory exit: {errors.strip()}"
        )
    return Ran(drained["stdout"], errors, peaks)


def _refuse(stdout: bytes) -> KernInventoryRunError:
    return KernInventoryRunError(
        f"kern-inventory answered {stdout[:200]!r} where one kept, built, issues, internal or inventory_error line was asked for"
    )


def decode(stdout: bytes, spec: ResolvedSpec, configs: Sequence[str]) -> Answer:
    """The answer of a run over `configs`' tables, or the refusal it carries raised as the module docstring says. An answer outside the specification raises `KernInventoryRunError`."""
    try:
        answer = json.loads(stdout)
    except UnicodeDecodeError, json.JSONDecodeError:
        raise _refuse(stdout) from None
    if not stdout.endswith(b"\n") or b"\n" in stdout[:-1] or not isinstance(answer, dict):
        raise _refuse(stdout)
    if answer.pop("format", None) != ANSWER_FORMAT:
        raise _refuse(stdout)
    keys = set(answer)
    if keys == {"internal"} and isinstance(answer["internal"], str):
        raise kern.KernInternalError(answer["internal"])
    if keys == {"issues", "configs"}:
        found_configs, issues = kernel_exec._issues_of(answer, "kern-inventory")
        kern._check_configs(spec, dict.fromkeys(configs), found_configs)
        raise kern.KernError(issues)
    if keys == {"inventory_error"} and isinstance(answer["inventory_error"], str):
        raise KernInventoryError(answer["inventory_error"])
    if answer == {"state": "kept"}:
        return Answer(kept=True)
    if keys != {"state", "texts", "pairs", "settled", "sources", "file"} or answer["state"] != "built":
        raise _refuse(stdout)
    counts = [answer[key] for key in ("texts", "pairs", "settled")]
    sources = answer["sources"]
    if (
        not all(type(count) is int and count >= 0 for count in counts)
        or not isinstance(sources, dict)
        or not all(type(count) is int and count > 0 for count in sources.values())
        or sum(sources.values()) != answer["pairs"]
        or answer["file"] not in FILES
    ):
        raise _refuse(stdout)
    return Answer(
        kept=False,
        texts=answer["texts"],
        pairs=answer["pairs"],
        settled=answer["settled"],
        sources=sources,
        file=answer["file"],
    )


def write_inventory(
    spec: ResolvedSpec,
    tables_dir: Path,
    configs: Sequence[str],
    inputs: str,
    out_dir: Path,
    *,
    namer_dots: Mapping[CellId, GlyphRecord],
    repo_root: Path = REPO_ROOT,
    glyph_names: Path = GLYPH_NAMES,
    answers: Iterable[kernel_io.SettleAnswer] | None = None,
    unlisted: str = "refused",
    modes: kernel_exec.SettlementModes | None = None,
) -> InventoryOutcome:
    """Write `kern-inventory.json` under `out_dir` over `configs`' tables under `tables_dir`, stamped `inputs`, unless the file there already carries this stamp, and return what it did, as the module docstring says. A kept file settles nothing and spawns no process. Otherwise the binary builds the document and puts it in place itself (`request_document`, `run`, `decode`). With `answers`, the binary settles from a stand-in's canned answers in place of the kernel, a text they do not list answered as `unlisted` says, and sweeps no guard."""
    target = Path(out_dir) / KERN_INVENTORY_JSON
    if stamp_of(target) == inventory_stamp(
        inputs, read_manual_pages(repo_root), read_glyph_name_map(glyph_names)
    ):
        return InventoryOutcome(kept=True)
    request = request_document(
        spec,
        tables_dir,
        configs,
        inputs,
        target,
        namer_dots=namer_dots,
        repo_root=repo_root,
        glyph_names=glyph_names,
    )
    ran = run(spec, request, answers=answers, unlisted=unlisted, modes=modes)
    answer = decode(ran.stdout, spec, configs)
    return answer.outcome(None if answer.kept else ran.peaks.resident)
