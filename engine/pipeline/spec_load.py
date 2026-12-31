"""Load the rune files, the script registry, the kern glyph file and the ligature-omission ledger into a `ResolvedSpec`, through the spec loader, `ams spec` (`engine/spec-blood`, which `spec_exec` runs). The loader reads every file with its YAML 1.2 reader, checks each against its schema under engine/schema/, runs the lints, resolves the records, holds the right-facing ligature omissions to their ledger and checks the kern records; `engine/spec-blood/load.blood` says how it reads a store, and `engine/spec-blood/yaml.blood` what it refuses that a YAML 1.1 reader would read. `load_spec` runs one `ams spec load` and rebuilds the whole spec from the three documents it writes (`resolved_spec`), re-raises each of the load's warnings as a `SpecWarning`, and raises a store the loader refuses as a `SpecError` with every issue's file, path, line and message.

A rune's `kern:` block becomes its `Rune.kern` (`model.KernBlock`), which the kernel's spec dump leaves out; the kern payload carries it, and the extras carry the other fields the dump leaves out, each rune's `cosmetic:` records and the registry's variation sequences and kern glyphs. Ligature outgoing inheritance records which trailing stance each ligature stance takes its kern records from (`KernBlock.inherits`); the kern stage applies them (`engine/kernel-blood/kern_records.blood`, **Tiers.**).

The alphabet switch, `AMS_RUNES` (`RUNES_ENV`), narrows `load_default_spec` to a small alphabet for the fault kit: the whole store loads and resolves first, and the loader narrows it to the runes the switch names (`--runes=`, `narrowed` in `engine/spec-blood/load.blood`, which `narrowed` here restates for a spec already in memory). Everything that reads the alphabet reads it from the spec, `alphabet.ALPHABET` included, every stamp over a build carries the switch's token while it is set (`alphabet_token`), and the entry points that write the live tree refuse it outside the kit (`small_alphabet_refusal`). A spec the switch narrows to fewer runes than the store holds carries `model.ResolvedSpec.narrowed`, which the kern stage reads and no dump or stamp does, so the kern stage leaves stale records to the whole alphabet's build (`engine/kernel-blood/kern_records.blood`, **Precedence.**).

`read_yaml` reads texts with the loader's own YAML reader (`ams spec read-yaml`), so a caller that hashes or checks a file the loader reads, a rune file, the registry or the kern glyph file, reads it as the loader does: `fingerprint` and the review server's kern block writer and routes (`engine/review/kern_writer.py`, `engine/review/kern_routes.py`). `read_glyph_files` reads texts as the font compile reads a glyph file (`ams spec read-glyph-files`), for the keys that say whether a font is the build of the files on disk (`fingerprint.font_data_lines`).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from engine.pipeline import kernel_io, spec_exec
from engine.pipeline.model import (
    CosmeticRecord,
    KernBlock,
    KernGlyph,
    KernGroup,
    ResolvedSpec,
    VariationSelector,
)
from engine.tools import ams_program

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNES_DIR = REPO_ROOT / "glyph_data" / "runes"
DEFAULT_REGISTRY_PATH = REPO_ROOT / "glyph_data" / "script.yaml"
DEFAULT_SCHEMA_DIR = REPO_ROOT / "engine" / "schema"
# The glyph file the registry's kern glyphs are drawn in and keep their `kern:` lists in.
DEFAULT_KERN_GLYPHS_PATH = REPO_ROOT / "glyph_data" / "punctuation.yaml"
# The ledger of right-facing ligature omissions the checkout's own rune store is held to.
DEFAULT_LIGATURE_OMISSIONS_PATH = REPO_ROOT / "engine" / "ligature-omissions.yaml"
# The top-level key of the kern glyph file that holds the kern groups.
KERN_GROUPS_KEY = "kern_groups"
RUNES_ENV = "AMS_RUNES"
CYCLE_RUN_ENV = "AMS_CYCLE_RUN"
FAULT_KIT_RUN = "fault-kit"
ALPHABET_LABEL = "alphabet"
# The formats of the documents `ams spec load`, `ams spec read-yaml` and `ams spec read-glyph-files` write.
LOAD_FORMAT = "ams-spec-load/1"
YAML_FORMAT = "ams-spec-yaml/1"
GLYPH_FILES_FORMAT = "ams-spec-glyph-files/1"


@dataclass(frozen=True)
class SpecIssue:
    file: str
    path: str
    message: str
    line: int | None = None

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}" if self.line is not None else self.file
        at = f" at {self.path}" if self.path else ""
        return f"{where}{at}: {self.message}"


class SpecError(Exception):
    def __init__(
        self,
        file: str,
        path: str,
        message: str,
        line: int | None = None,
        issues: tuple[SpecIssue, ...] | None = None,
    ):
        if issues is None:
            issues = (SpecIssue(file, path, message, line),)
        self.issues = tuple(issues)
        super().__init__("\n".join(str(issue) for issue in self.issues))

    @classmethod
    def from_issues(cls, issues: list[SpecIssue] | tuple[SpecIssue, ...]) -> "SpecError":
        ordered = tuple(issues)
        first = ordered[0]
        return cls(first.file, first.path, first.message, first.line, issues=ordered)


class SpecWarning(UserWarning):
    pass


# The exception each failure other than a `SpecError` that the loader names is raised as, with the loader's message as its text: a file that does not open as the operating system's error, and a file that is not UTF-8 or a schema that is not JSON as a ValueError.
_FAILURES: dict[str, type[Exception]] = {
    "FileNotFoundError": FileNotFoundError,
    "PermissionError": PermissionError,
    "IsADirectoryError": IsADirectoryError,
    "OSError": OSError,
    "UnicodeDecodeError": ValueError,
    "JSONDecodeError": ValueError,
    "ValueError": ValueError,
    "TypeError": TypeError,
}


def load_arguments(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path = DEFAULT_KERN_GLYPHS_PATH,
    omissions_path: Path | None = None,
    runes: str | None = None,
) -> list[str]:
    """Return the arguments after the subcommand that make `ams spec` load the store `load_spec` names: the checkout's own rune store held to `DEFAULT_LIGATURE_OMISSIONS_PATH` when no ledger is given and any other store to none, file labels relative to `REPO_ROOT`, and with `runes`, a value in the alphabet switch's form, the spec narrowed to the runes it names."""
    runes_dir = Path(runes_dir)
    if omissions_path is None and runes_dir.resolve() == DEFAULT_RUNES_DIR.resolve():
        omissions_path = DEFAULT_LIGATURE_OMISSIONS_PATH
    arguments = [
        str(runes_dir),
        str(Path(registry_path)),
        str(Path(schema_dir)),
        f"--glyphs={Path(glyphs_path)}",
        f"--root={REPO_ROOT}",
        "--no-omissions" if omissions_path is None else f"--omissions={Path(omissions_path)}",
    ]
    if runes is not None:
        arguments.append(f"--runes={runes}")
    return arguments


def _refusal(error: dict) -> Exception:
    """The exception for the `error` of an `ams-spec-load/1` document."""
    kind, message = error.get("kind"), error.get("message")
    if kind == "SpecError":
        return SpecError.from_issues(
            [
                SpecIssue(issue["file"], issue["path"], issue["message"], issue["line"])
                for issue in error["issues"]
            ]
        )
    failure = _FAILURES.get(kind) if isinstance(kind, str) else None
    if failure is None or not isinstance(message, str):
        return spec_exec.SpecRunError(f"ams spec load answered an error it does not name: {error!r}")
    return failure(message)


def _load_document(arguments: Sequence[str]) -> dict[str, Any]:
    """Run `ams spec load` with `arguments` (`load_arguments`) and return its `ams-spec-load/1` document, the warnings re-raised as `SpecWarning`s in their order, or raise what the load refused with (`_refusal`). Raises `spec_exec.SpecRunError` for a binary that answers with anything else."""
    ams_program.ensure_built()
    answer = spec_exec.run(["load", *arguments])
    if answer.returncode not in (0, 1) or not answer.stdout:
        raise spec_exec.SpecRunError(f"ams spec load exited {answer.returncode}: {answer.stderr.strip()}")
    document = json.loads(answer.stdout)
    if not isinstance(document, dict) or document.get("format") != LOAD_FORMAT:
        raise spec_exec.SpecRunError(f"ams spec load answered something other than an {LOAD_FORMAT} document")
    for message in document["warnings"]:
        warnings.warn(message, SpecWarning, stacklevel=3)
    if document["error"] is not None:
        raise _refusal(document["error"])
    return document


def resolved_spec(dump: Any, kern: Any, extras: Any) -> ResolvedSpec:
    """Return the whole `ResolvedSpec` from the three documents `ams spec load` writes, each parsed from its JSON: the dump (`kernel_io.spec_of`'s form, with its format marker), the kern payload (`kernel_io.kern_payload`'s) and the extras (`{"cosmetic": {rune: [CosmeticRecord, ...]}, "variation_sequences": [[selector, VariationSelector], ...], "kern_glyphs": [...], "labels": {set: label}}`), every record through the dump's codec. Raises ValueError for a document that is not one of these or names other runes than the dump."""
    if not isinstance(dump, dict) or dump.get("format") != kernel_io.SPEC_FORMAT:
        raise ValueError(f"not an {kernel_io.SPEC_FORMAT} dump")
    spec = kernel_io._decode(ResolvedSpec, {key: item for key, item in dump.items() if key != "format"})
    if not isinstance(kern, dict) or set(kern) != {"narrowed", "runes", "kern_glyphs", "kern_groups"}:
        raise ValueError("a kern payload carries exactly narrowed, runes, kern_glyphs and kern_groups")
    if not isinstance(extras, dict) or set(extras) != {
        "cosmetic",
        "variation_sequences",
        "kern_glyphs",
        "labels",
    }:
        raise ValueError("the extras carry exactly cosmetic, variation_sequences, kern_glyphs and labels")
    blocks = kernel_io._decode(Mapping[str, KernBlock], kern["runes"])
    cosmetic = kernel_io._decode(Mapping[str, tuple[CosmeticRecord, ...]], extras["cosmetic"])
    if list(blocks) != list(spec.runes) or list(cosmetic) != list(spec.runes):
        raise ValueError("the kern payload and the extras name other runes than the dump")
    pairs = kernel_io._decode(tuple[tuple[int, VariationSelector], ...], extras["variation_sequences"])
    labels = kernel_io._decode(Mapping[str, str], extras["labels"])
    return ResolvedSpec(
        runes={
            name: replace(rune, cosmetic=cosmetic[name], kern=blocks[name])
            for name, rune in spec.runes.items()
        },
        registry=replace(
            spec.registry,
            features={
                tag: replace(info, label=labels.get(tag)) for tag, info in spec.registry.features.items()
            },
            variation_sequences=dict(pairs),
            kern_glyphs=kernel_io._decode(tuple[str, ...], extras["kern_glyphs"]),
        ),
        kern_glyphs=kernel_io._decode(Mapping[str, KernGlyph], kern["kern_glyphs"]),
        kern_groups=kernel_io._decode(Mapping[str, KernGroup], kern["kern_groups"]),
        narrowed=kernel_io._decode(bool, kern["narrowed"]),
    )


def load_spec(
    runes_dir: Path,
    registry_path: Path,
    schema_dir: Path,
    glyphs_path: Path = DEFAULT_KERN_GLYPHS_PATH,
    omissions_path: Path | None = None,
    *,
    runes: str | None = None,
) -> ResolvedSpec:
    """Load the rune files under `runes_dir` and the registry at `registry_path`, checked against the schemas under `schema_dir`, into a `ResolvedSpec`, with the registry's kern glyphs read from the glyph file at `glyphs_path`, which a registry that lists none never opens. The right-facing ligature omissions are held to the ledger at `omissions_path`: the checkout's own store to `DEFAULT_LIGATURE_OMISSIONS_PATH` when none is given, and any other store, such as a fixture's or an accepted snapshot's, only when one is. With `runes`, a value in the alphabet switch's form, the spec is narrowed to the runes it names. Each warning the load gives is raised as a `SpecWarning`; a store the loader refuses raises `SpecError` with every issue, a file that does not open the operating system's error, and a file that is not UTF-8 or a schema that is not JSON a ValueError."""
    document = _load_document(
        load_arguments(runes_dir, registry_path, schema_dir, glyphs_path, omissions_path, runes)
    )
    return resolved_spec(document["spec"], document["kern"], document["extras"])


def load_default_spec() -> ResolvedSpec:
    """Load the rune files, the registry and the schemas this checkout holds. When the alphabet switch (`RUNES_ENV`) is set, the whole store loads and resolves first, so `against:` targets and the predicate classes resolve against every rune, and the result is narrowed to the runes the switch names."""
    return load_spec(
        DEFAULT_RUNES_DIR, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR, runes=os.environ.get(RUNES_ENV)
    )


def default_dump(*, switch: bool) -> bytes:
    """Return the spec dump of this checkout's store as `kernel_io.spec_bytes` writes it (`ams-spec/1`, newline included), taken from the loader's document without rebuilding the spec, narrowed to the alphabet switch's runes when `switch` is true and the switch is set. It warns and raises as `load_spec` does. The explain and probe command lines hand it to `ams explain` and `ams probe` (`build_exec.run_command_line`)."""
    runes = os.environ.get(RUNES_ENV) if switch else None
    document = _load_document(
        load_arguments(DEFAULT_RUNES_DIR, DEFAULT_REGISTRY_PATH, DEFAULT_SCHEMA_DIR, runes=runes)
    )
    return (json.dumps(document["spec"], separators=(",", ":")) + "\n").encode("utf-8")


def switch_runes() -> tuple[str, ...] | None:
    """Return the rune names the alphabet switch (`RUNES_ENV`) lists, sorted and without repeats, or None when it is unset. The value is a comma-separated list of rune names, and blanks around a name are dropped. A set value that names nothing gives an empty tuple, which `narrowed` refuses."""
    value = os.environ.get(RUNES_ENV)
    if value is None:
        return None
    return tuple(sorted({name.strip() for name in value.split(",") if name.strip()}))


def alphabet_token() -> str | None:
    """Return the alphabet token, the switch's rune names (`switch_runes`) joined by commas, or None when the switch is unset. While the switch is set, the token joins every stamp over a build's enumeration or the artifacts beside it: the tables' stamp (`run_build.tables_inputs`), the run_build skip key (`skip_keys.run_build_skip_lines`) and the Stage A record (`fingerprint.stage_a`), so an enumeration or record made over the whole alphabet never reads current to a process on a small one, nor the reverse. While it is unset, no stamp carries anything for it."""
    runes = switch_runes()
    return None if runes is None else ",".join(runes)


def alphabet_lines() -> list[str]:
    """Return the `label\\tvalue` line a stamp built from such lines appends while the switch is set, `ALPHABET_LABEL` and `alphabet_token`, or no line while it is unset."""
    token = alphabet_token()
    return [] if token is None else [f"{ALPHABET_LABEL}\t{token}"]


def narrowed(spec: ResolvedSpec, names: Iterable[str]) -> ResolvedSpec:
    """Return `spec` holding only the runes `names` lists, in its own rune order, with its registry, predicate classes and every rune's resolved records as the whole store left them, as the loader's `--runes=` narrows a load. A ligature is kept only when it is named, and naming one is refused unless every component it names is named too, as is naming no rune or a rune the store does not hold, so the alphabet a build runs on is exactly the one named. The result carries `narrowed` (`model.ResolvedSpec.narrowed`) when it holds fewer runes than `spec`, or `spec` is already narrowed, so naming every rune of the store gives a spec the kern stage treats as the whole alphabet."""
    wanted = frozenset(names)
    if not wanted:
        raise SpecError(RUNES_ENV, "", "names no runes")
    unknown = sorted(wanted - spec.runes.keys())
    if unknown:
        raise SpecError(RUNES_ENV, "", f"names runes the store does not hold: {', '.join(unknown)}")
    stranded = sorted(
        name for name in wanted if (sequence := spec.runes[name].sequence) and not set(sequence) <= wanted
    )
    if stranded:
        raise SpecError(
            RUNES_ENV, "", f"names ligatures without every component they name: {', '.join(stranded)}"
        )
    runes = {name: rune for name, rune in spec.runes.items() if name in wanted}
    return replace(spec, runes=runes, narrowed=spec.narrowed or len(runes) < len(spec.runes))


def small_alphabet_refusal(what: str) -> str | None:
    """Return why `what`, an entry point that writes the live tree's builds, corpus or verdict store, refuses to run, or None when it may. It refuses while the alphabet switch (`RUNES_ENV`) is set, unless `CYCLE_RUN_ENV` says the fault kit started it (`FAULT_KIT_RUN`), so a shell that leaks the switch cannot build a small alphabet into the live tree. The artifact cycle, run_build's command line, the review build and the land each call it first. `CYCLE_RUN_ENV` restates `cycle_timings.CYCLE_RUN_ENV` and `FAULT_KIT_RUN` `fault_kit.CYCLE_RUN_VALUE`, because importing either module would put its imports into every code closure that holds this one."""
    if RUNES_ENV not in os.environ or os.environ.get(CYCLE_RUN_ENV) == FAULT_KIT_RUN:
        return None
    return (
        f"{what} refuses: {RUNES_ENV} is set ({os.environ[RUNES_ENV]!r}), which narrows the alphabet, "
        f"and only the fault kit ({CYCLE_RUN_ENV}={FAULT_KIT_RUN}) builds a small alphabet, in a tree of its own; "
        f"unset {RUNES_ENV} to run {what} on the whole alphabet"
    )


class YamlRefused(ValueError):
    """The loader's YAML reader refuses a text (`read_yaml`, `read_glyph_files`): a syntax error, or a construct it refuses, such as a key a mapping holds twice, a plain integer with a leading zero, a tag or a second document; or the text's value has a mapping key JSON cannot carry as it is. `line` is the line the reader names, or None."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message if line is None else f"line {line}: {message}")
        self.line = line


# What `read_yaml` and `read_glyph_files` have read, by the `ams spec` subcommand that read it and its text: what the text reads to, or its refusal. The fingerprints read every rune file and glyph file again and again in one process, and the review server's kern routes read every block on every `GET /kern`, so a text already read costs no process. It is emptied when it would pass `_TEXTS_READ_CAP` texts.
_TEXTS_READ: dict[tuple[str, str], Any] = {}
_TEXTS_READ_CAP = 4096
_TEXTS_READ_LOCK = threading.Lock()
# The audit event `_read_texts` raises with the name of the loader's group of commands for every call, so a recorder of what a call depends on (engine/conftest.py's) credits the spec loader to a caller whose texts an earlier caller in this process read, which starts no process of the binary. engine/tools/closure_record.py's `PROGRAM_EVENT` names the same event, and engine/test_contracts_closure.py holds the two equal.
PROGRAM_EVENT = "ams.program"


def _universal_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_texts(
    command: str, answer_format: str, texts: Sequence[str], value: Callable[[dict[str, Any]], Any]
) -> list[Any]:
    """Return, for each of `texts` in order, `value` of the entry `ams spec <command>` answers for it in its document of the format `answer_format`, or a `YamlRefused` for a text it refuses. The texts not read before in this process (`_TEXTS_READ`) are read in one process of the binary. Every call raises `PROGRAM_EVENT`, since what it returns is the binary's answer whether or not this call started the process that gave it."""
    sys.audit(PROGRAM_EVENT, spec_exec.GROUP)
    with _TEXTS_READ_LOCK:
        known = {text: _TEXTS_READ[command, text] for text in texts if (command, text) in _TEXTS_READ}
    unread = list(dict.fromkeys(text for text in texts if text not in known))
    if unread:
        ams_program.ensure_built()
        answer = spec_exec.run([command], stdin=json.dumps(unread).encode("utf-8"))
        if answer.returncode != 0:
            raise spec_exec.SpecRunError(
                f"ams spec {command} exited {answer.returncode}: {answer.stderr.strip()}"
            )
        document = json.loads(answer.stdout)
        if not isinstance(document, dict) or document.get("format") != answer_format:
            raise spec_exec.SpecRunError(
                f"ams spec {command} answered something other than an {answer_format} document"
            )
        read = document["texts"]
        if not isinstance(read, list) or len(read) != len(unread):
            raise spec_exec.SpecRunError(
                f"ams spec {command} answered for other texts than the {len(unread)} it was given"
            )
        for text, entry in zip(unread, read):
            known[text] = YamlRefused(entry["error"], entry["line"]) if "error" in entry else value(entry)
        with _TEXTS_READ_LOCK:
            if len(_TEXTS_READ) + len(unread) > _TEXTS_READ_CAP:
                _TEXTS_READ.clear()
            _TEXTS_READ.update(((command, text), known[text]) for text in unread)
    return [known[text] for text in texts]


def read_yaml(texts: Sequence[str]) -> list[list[Any] | YamlRefused]:
    """Read each text with the loader's YAML reader, as the loader reads a file, and return, in order, its documents as JSON values (none for a text that holds no document, one otherwise) or the reader's refusal (`YamlRefused`). The texts not read before in this process are read in one `ams spec read-yaml` process. A mapping key reads as Python's `json.dumps` writes it: an integer key as its decimal digits, a boolean as `true` or `false`, null as `null`. The values are shared with every later caller that reads the same text, so a caller builds new containers instead of changing the ones it is given."""
    return _read_texts(
        "read-yaml",
        YAML_FORMAT,
        [_universal_newlines(text) for text in texts],
        lambda entry: entry["documents"],
    )


@dataclass(frozen=True)
class GlyphFileRead:
    """A glyph file or the glyph-name map as the font compile reads it: `documents`, every document's value with each float as `[<its value>, <its text>]`, and `shared_bitmaps`, a list for each document of the names of the glyph records that reach one `bitmap` through an alias, a list for each such bitmap. `engine/spec-blood/readers.blood` specifies both."""

    documents: list[Any]
    shared_bitmaps: list[list[list[str]]]


def read_glyph_files(texts: Sequence[str]) -> list[GlyphFileRead | YamlRefused]:
    """Read each text as the font compile reads a glyph file or the glyph-name map, and return, in order, what it reads to or its refusal (`YamlRefused`). The texts not read before in this process are read in one `ams spec read-glyph-files` process, and the answers are shared as `read_yaml`'s are."""
    return _read_texts(
        "read-glyph-files",
        GLYPH_FILES_FORMAT,
        texts,
        lambda entry: GlyphFileRead(entry["documents"], entry["shared_bitmaps"]),
    )


def yaml_values(texts: Sequence[str]) -> list[Any]:
    """Return the value of each text's document as the loader's YAML reader reads it (`read_yaml`, one process for the texts not read before), None for a text that holds none. Raises `YamlRefused` for the first text the reader refuses."""
    values = []
    for read in read_yaml(texts):
        if isinstance(read, YamlRefused):
            raise read
        values.append(read[0] if read else None)
    return values


def yaml_value(text: str) -> Any:
    """Return the value of `text`'s document as the loader's YAML reader reads it (`yaml_values`), None for a text that holds none. Raises `YamlRefused` for a text the reader refuses."""
    (value,) = yaml_values([text])
    return value


def spec_structure_digest(spec: ResolvedSpec) -> str:
    """Return a hash of the resolved-spec facts that cross rune boundaries, which can change a result even when none of the rune files it names changed: the alphabet and its ligature sequences (which determine formation pairs, the enumeration set, and the loader's rewrite of other runes' left conditions to also name the ligatures that end in their families), the registry predicate classes (whose membership depends on every rune's surface), and the resolved rune-local groups (whose membership can change through class atoms and ligature expansion). A change to any of these invalidates everything stamped with it: `run_build.locality_lines` and the deep replay's structure stamp (`skip_keys.deep_replay_structure_stamp`)."""
    payload = {
        "runes": {name: list(rune.sequence) if rune.sequence else None for name, rune in spec.runes.items()},
        "classes": {name: sorted(members) for name, members in spec.registry.predicate_classes.items()},
        "groups": {
            name: {group: sorted(members) for group, members in rune.policy.groups.items()}
            for name, rune in spec.runes.items()
            if rune.policy.groups
        },
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def capability_features(spec: ResolvedSpec) -> list[str]:
    """Return every feature tag a settlement can read, sorted: the ones a stance's unlocks are gated on and the ones an unlock's or a policy record's `when:` names. The late-formation guard quantifies over the same ones (`capability_features` in `engine/kernel-blood/guard.blood`). No single rune's digest covers this set, so the stamps that depend on it hash it whole."""
    features: set[str] = set()
    for rune in spec.runes.values():
        unlocks = [unlock for stance in rune.stances.values() for unlock in stance.surface.unlocks]
        features.update(unlock.feature for unlock in unlocks)
        policy = rune.policy
        records = (*policy.refuse, *policy.prefer, *policy.extend, *policy.contract, *policy.resolve)
        whens = [unlock.when for unlock in unlocks] + [record.when for record in records]
        features.update(when.feature for when in whens if when is not None and when.feature is not None)
    return sorted(features)


def rune_closure(spec: ResolvedSpec) -> dict[str, frozenset[str]]:
    """Return, for each rune, itself plus its trailing component and `resolve.against` targets, followed transitively. Ligature outgoing inheritance reads the trailing component's policy and permissions even in windows that contain only the formed glyph, and a stance that opts out with an exception keeps the dependency too, which can only cause extra invalidation. Other cross-rune dependencies go through the resolved spec structure, which is stamped whole-store (`spec_structure_digest`)."""
    edges: dict[str, set[str]] = {}
    for name, rune in spec.runes.items():
        targets = set()
        if rune.sequence and rune.sequence[-1] in spec.runes:
            targets.add(rune.sequence[-1])
        for records in (
            rune.policy.refuse,
            rune.policy.prefer,
            rune.policy.extend,
            rune.policy.contract,
            rune.policy.resolve,
        ):
            for record in records:
                if record.against is not None and record.against[0] in spec.runes:
                    targets.add(record.against[0])
        edges[name] = targets
    closure: dict[str, frozenset[str]] = {}
    for name in spec.runes:
        seen = {name}
        frontier = [name]
        while frontier:
            for target in edges.get(frontier.pop(), ()):
                if target not in seen:
                    seen.add(target)
                    frontier.append(target)
        closure[name] = frozenset(seen)
    return closure
