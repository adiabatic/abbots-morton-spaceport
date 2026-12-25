"""Build the review app's output directory, engine/out/review/: the table-diff corpus (`build_table_diff`), the accepted build as a snapshot holds it (`engine/review/snapshot.py`) against a build, which the sweep binary builds (`ams-sweep review-corpus`, through `engine/review/review_corpus.py`; the head of `engine/sweep-blood/review_corpus.blood` describes the build), written as one unit shard per class, copies of both fonts, the static app files and, last, manifest.json, once the corpus passes its contract check (`engine/sweep-blood/review_check.blood`). The engine-to-frontend contract checker here (`check_manifest`, `check_unit`, `check_shards`, `check_output_dir`) checks a corpus on disk. `refresh-assets` copies the static app files over an existing corpus and restamps only that fingerprint component, without rebuilding any unit. A build into engine/out/review/ refuses while a review server that may serve this checkout listens (`refuse_the_served_corpus`); the artifact cycle builds beside it, at engine/out/review.next. Every form of the command refuses while the alphabet switch (`spec_load.RUNES_ENV`) is set outside the fault kit (`spec_load.small_alphabet_refusal`).

Usage:
    uv run python -m engine.review.build [--snapshot <dir>] [--new engine/out/build] [--out <dir>] [--scan-threads N]
    uv run python -m engine.review.build refresh-assets
"""

from __future__ import annotations

import argparse
import http.client
import json
import socket
import sys
import urllib.request
from collections.abc import Mapping
from pathlib import Path

from engine.pipeline import fingerprint, output_sink, spec_load
from engine.review import review_corpus, shards, snapshot, sweep_record, unit_ids
from engine.review.audit import (
    BATCH_SIZE,
    MACHINE_CHECKS,
    SECTIONS,
    class_section,
    family_ranks,
    machine_approved,
    needs_no_verdict,
    parse_codepoints,
    triage_key,
)
from engine.review.enrich import LETTERS
from engine.tools import console, sweep_binary

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = REPO_ROOT / "engine" / "out" / "review"
STATIC_DIR = Path(__file__).resolve().parent / "static"

MANIFEST_FORMAT = "ams-review-manifest/2"
MODE = "table-diff"
BUILD_COMMAND = "uv run python -m engine.review.build"
SERVE_COMMAND = "uv run python -m engine.review.serve"
REVIEW_SERVER_PORT = 7294

BUILD_OUT = REPO_ROOT / "engine" / "out" / "build"

# The buckets of the table diff's row entries (the head of `engine/sweep-blood/table_diff.blood` specifies the diff that makes them), and a unit's `kinds` for its rows.
DIFF_BUCKETS = ("added", "removed", "regrouped", "changed", "provenance-only")
# The table-diff classes in the manifest's order within a section, the ones that take no verdict, and what a fragment's `kinds` name: the row buckets (`DIFF_BUCKETS`), the kind of a substitution unit whose letter's own rows did not change, and what a redrawn glyph's drawing changed in. `diff_classes` in `engine/sweep-blood/corpus_manifest.blood` is the class table these ids name.
CLASS_IDS = ("joins", "settlement", "glyphs", "kerning", "provenance-only")
NO_VERDICT_CLASS_IDS = frozenset({"kerning", "provenance-only"})
CONTEXT_KIND = "context"
GLYPH_KINDS = ("outline", "metrics", "anchors")
KINDS = (*DIFF_BUCKETS, CONTEXT_KIND, *GLYPH_KINDS)

_FALLBACK_INDEX = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>AMS review corpus (placeholder)</title>
</head>
<body>
<main>
<h1>AMS review corpus</h1>
<p>This is the generator's placeholder page: the static app sources were not present under <code>engine/review/static/</code> when this directory was built. The data payload is complete — <a href="manifest.json">manifest.json</a> plus the unit shards under <code>units/</code>, and both fonts under <code>fonts/</code>.</p>
<p>Rebuild with <code>{build}</code>; serve with <code>{serve}</code>.</p>
</main>
</body>
</html>
"""


def _sha256(path: Path) -> str:
    return fingerprint.file_sha256(Path(path))


def copy_static(out_dir: Path, static_dir: Path = STATIC_DIR) -> list[str]:
    """Copy the static app files (`fingerprint.static_files`) into `out_dir`, and a fallback `index.html` naming the build and serve commands when the listing holds no `index.html`, and return their paths relative to it. Each file is renamed into place (`output_sink.replace_output`), so a tab that fetches it mid-copy gets the old bytes or the new ones, and one that already holds the bytes it would get is left in place. The corpus build copies the same files the same way in the sweep binary."""
    copied: list[str] = []
    if static_dir.is_dir():
        for source in fingerprint.static_files(static_dir):
            rel = source.relative_to(static_dir)
            output_sink.replace_output(out_dir / rel, source=source, keep_if_equal=True)
            copied.append(str(rel))
    if "index.html" not in copied:
        fallback = _FALLBACK_INDEX.format(build=BUILD_COMMAND, serve=SERVE_COMMAND)
        output_sink.replace_output(out_dir / "index.html", fallback, keep_if_equal=True)
        copied.append("index.html")
    return copied


def refresh_assets(out_dir: Path, repo_root: Path = REPO_ROOT) -> list[str]:
    """Copy `engine/review/static/` over an already-built corpus (`copy_static`, which leaves a file whose bytes come out the same in place) and restamp only the manifest's `static` fingerprint component. An app JS, CSS or HTML edit changes only that component, and no unit depends on it. Everything else stays as the build left it: `generated_at` and `repo_head`, every shard and both fonts. The autosave is keyed on `generated_at`, so a verdict session in progress is unaffected. `_check_output_files` runs afterwards over the files beside the manifest. If it finds errors, the original manifest is restored, because a restamped manifest over a broken corpus would look fresh to the next cycle, which would then skip the build that could repair it."""
    out_dir = Path(out_dir)
    repo_root = Path(repo_root)
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(f"no corpus to refresh: {manifest_path} is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    recorded = manifest.get("inputs_fingerprint") if isinstance(manifest, dict) else None
    if not isinstance(recorded, dict):
        raise SystemExit(
            f"{manifest_path} records no inputs_fingerprint, so there is no component to restamp; "
            f"rebuild the corpus with `{BUILD_COMMAND}`"
        )
    original = manifest_path.read_bytes()
    copied = copy_static(out_dir, repo_root / "engine" / "review" / "static")
    recorded["static"] = fingerprint.hash_paths(repo_root, fingerprint.static_paths(repo_root))
    _write_json(manifest_path, manifest)
    errors = _check_output_files(out_dir, manifest, repo_root)
    if errors:
        manifest_path.write_bytes(original)
        raise SystemExit(
            "contract check failed after the refresh, and the manifest is put back so the corpus still "
            "reads as stale:\n" + "\n".join(f"  - {line}" for line in errors)
        )
    return copied


def _write_json(path: Path, payload) -> None:
    """Write `payload` to `path` as indented ASCII JSON through a staging file that is renamed into place, streaming a non-empty list one element at a time, as the corpus build writes its shards and manifest.

    `refresh_assets` writes manifest.json, a dict that goes through `json.dumps` whole. A list's elements are each serialized inside a one-element list and the list's framing is stripped, so the C encoder writes the depth-1 indent (it handles `indent` for a one-shot dump on Python 3.14) and the bytes equal `json.dumps(payload, indent=1, ensure_ascii=True) + "\\n"`. Serializing a large list whole that way holds two full-size copies of the string at once, because the concatenation cannot resize the serialized string in place. `JSONEncoder.iterencode` would be simpler, but it uses the pure-Python encoder when it is not one-shot, which makes the write several times slower; stripping the framing adds under a third.

    The staging file is needed because nothing downstream detects a half-written corpus file: a failed encode or a killed write must leave the previous file intact, not a truncated shard or an empty manifest.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(path.name + ".partial")
    try:
        with staging.open("w", encoding="utf-8", newline="\n") as handle:
            if isinstance(payload, list) and payload:
                handle.write("[")
                for index, fragment in enumerate(payload):
                    if index:
                        handle.write(",")
                    handle.write(json.dumps([fragment], indent=1, ensure_ascii=True)[1:-2])
                handle.write("\n]")
            else:
                handle.write(json.dumps(payload, indent=1, ensure_ascii=True))
            handle.write("\n")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def build_table_diff(
    out_dir: Path,
    snapshot_dir: Path | None,
    new_dir: Path = BUILD_OUT,
    *,
    after_font: Path | None = None,
    spec=None,
    repo_root: Path = REPO_ROOT,
    batch_size: int = BATCH_SIZE,
    static_dir: Path = STATIC_DIR,
    sweep_path: Path | None = None,
    context: int = sweep_record.SWEEP_CONTEXT,
    accept_method: str = sweep_record.METHOD,
    scan_threads: int | None = None,
) -> dict:
    """Build the table-diff corpus into `out_dir` in the sweep binary (`review_corpus.build_corpus`) and return its manifest: the accepted build in `snapshot_dir` (a snapshot, `engine/review/snapshot.py`) against the build in `new_dir`, its tables, windows heads, `Senior-Regular.otf` (or `after_font`), `kern.tsv` and kerning inventory, each unit one visible change, found with `context` letters of context around each changed letter by a candidate scan `scan_threads` threads wide (None derives the width, `review_corpus.scan_threads`), the spec `spec`, or the store under `repo_root`, spelling the changed letters. `sweep_path` is where the accept's sweep writes its record (`engine/review/sweep_record.py`; the command passes the checkout's, and None reads none): when the record there is the one for these inputs, swept by `accept_method` beside this `context`, each configuration's texts it found are candidates beside the certificates. An empty diff gives a corpus with no units, and so does a `snapshot_dir` of None, the build of a machine with no snapshot, whose manifest's `baseline` says no snapshot is present and whose before font is the after font. `out_dir` is made first, so a build refused before the binary runs leaves it as a refused build in the binary does. A snapshot or an input the build refuses, and a build the binary cannot finish, end it with `SystemExit` and the message that says why (`review_corpus.CorpusRefusal`). It prints the orphan shards the build deleted, if any, its summary line (`review_corpus.summary_line`) and what differs between the fonts that no unit shows (`review_corpus.unshown_lines`)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        answer = review_corpus.build_corpus(
            out_dir,
            snapshot_dir,
            new_dir,
            after_font=after_font,
            spec=spec,
            repo_root=repo_root,
            batch_size=batch_size,
            static_dir=static_dir,
            sweep_path=sweep_path,
            context=context,
            accept_method=accept_method,
            threads=scan_threads,
        )
    except review_corpus.CorpusRefusal as error:
        raise SystemExit(str(error)) from None
    if answer.pruned:
        print(f"Pruned {len(answer.pruned)} orphan shard(s): {', '.join(answer.pruned)}", file=sys.stderr)
    console.say(review_corpus.summary_line(answer, sweep_path), file=sys.stderr)
    for line in review_corpus.unshown_lines(answer):
        console.say(line, file=sys.stderr)
    return json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))


# --- the contract checker, over a corpus on disk ----------------------------------------

# The junction vocabulary a unit's `before.junctions` and `after.junctions` take: `break`, `lig`, `absent`, or `y` followed by a height.
_JUNCTION_TOKENS = ("break", "lig", "absent")


def is_junction_token(token) -> bool:
    """Return whether `token` is in the junction vocabulary: `break`, `lig`, `absent`, or `y` followed by a height. The compound tokens the junction classifier gives where two heights join at once (`y0+y5`) are excluded, because a unit's junctions are single-height."""
    return isinstance(token, str) and (
        token in _JUNCTION_TOKENS or (token.startswith("y") and token[1:].isdigit())
    )


def check_manifest(manifest: dict) -> list[str]:
    """The manifest's half of the contract check: its stamps, the triage index, the inputs fingerprint (`fingerprint.TABLE_DIFF_COMPONENTS`, with `snapshot` null exactly when no snapshot is present), the configurations (every settled one, the universe the badges are resolved against), the combinations of stylistic sets some unit is shown under (`combinations`, each two or more sets joined by `+`, none a settled configuration), which join that universe for a unit shown under one, the totals and the machine-approval record, the fonts, the snapshot it was built against (`baseline`, which says when none is present, in which case the corpus holds no units), the redrawn glyphs and moved kern pairs (`font_changes`), and each class's record, in section order, every class one of `CLASS_IDS` and taking no verdict exactly when it is one of `NO_VERDICT_CLASS_IDS`. The build checks its fragments against the manifest it is about to write in the binary (`review_check.blood`); this half runs over a corpus on disk (`check_output_dir`)."""
    errors: list[str] = []

    def need(condition: object, message: str) -> None:
        if not condition:
            errors.append(f"manifest: {message}")

    need(manifest.get("format") == MANIFEST_FORMAT, f"format must be {MANIFEST_FORMAT}")
    need(manifest.get("mode") == MODE, f"mode must be {MODE}")
    for key in ("generated_at", "repo_head", "build_command", "serve_command"):
        need(isinstance(manifest.get(key), str) and manifest.get(key), f"{key} must be a nonempty string")
    need(isinstance(manifest.get("source"), dict), "source must be a mapping")
    human_unit_ids = manifest.get("human_unit_ids")
    need(
        isinstance(human_unit_ids, list) and all(unit_ids.is_content_id(unit) for unit in human_unit_ids),
        "human_unit_ids must be a list of u- ids",
    )
    if isinstance(human_unit_ids, list) and all(isinstance(unit, str) for unit in human_unit_ids):
        need(len(human_unit_ids) == len(set(human_unit_ids)), "human_unit_ids must be unique")
    inputs = manifest.get("inputs_fingerprint")
    need(
        isinstance(inputs, dict)
        and set(inputs) == set(fingerprint.TABLE_DIFF_COMPONENTS)
        and all(value is None or isinstance(value, str) for value in inputs.values()),
        f"inputs_fingerprint must map exactly the table-diff input components ({', '.join(fingerprint.TABLE_DIFF_COMPONENTS)}) to hashes or null",
    )
    baseline = manifest.get("baseline")
    if isinstance(inputs, dict) and isinstance(baseline, dict):
        need(
            (inputs.get("snapshot") is None) is not (baseline.get("present") is True),
            "inputs_fingerprint.snapshot must be a hash exactly when a snapshot is present",
        )
    need(
        manifest.get("configs") == list(snapshot.SETTLED_CONFIGS),
        f"configs must be every settled configuration ({', '.join(snapshot.SETTLED_CONFIGS)})",
    )
    combinations = manifest.get("combinations")
    need(
        isinstance(combinations, list)
        and all(
            isinstance(config, str) and "+" in config and config not in snapshot.SETTLED_CONFIGS
            for config in combinations
        )
        and len(combinations) == len(set(combinations)),
        "combinations must list, each once, combinations of stylistic sets that no settled configuration is",
    )
    need(isinstance(manifest.get("batch_size"), int), "batch_size must be an integer")
    alphabet = manifest.get("alphabet")
    need(
        isinstance(alphabet, dict)
        and set(alphabet or ()) == {"built", "total"}
        and all(isinstance(count, int) for count in (alphabet or {}).values()),
        "alphabet must carry integer built/total letter counts",
    )
    totals = manifest.get("totals")
    need(isinstance(totals, dict), "totals must be a mapping")
    if isinstance(totals, dict):
        for key in ("units", "rows", "batches"):
            need(isinstance(totals.get(key), int), f"totals.{key} must be an integer")
    machine = manifest.get("machine_approved")
    need(isinstance(machine, dict), "machine_approved must be a mapping")
    if isinstance(machine, dict):
        for key in ("units", "rows"):
            need(isinstance(machine.get(key), int), f"machine_approved.{key} must be an integer")
        need(
            isinstance(machine.get("method"), str) and machine.get("method"),
            "machine_approved.method must be a nonempty string",
        )
        by_class = machine.get("by_class")
        need(
            isinstance(by_class, dict) and all(isinstance(count, int) for count in (by_class or {}).values()),
            "machine_approved.by_class must map class ids to integers",
        )
        checks = machine.get("checks")
        need(
            isinstance(checks, dict) and set(checks) == set(MACHINE_CHECKS),
            f"machine_approved.checks must map the machine checks ({', '.join(MACHINE_CHECKS)})",
        )
        for check_id, record in checks.items() if isinstance(checks, dict) else ():
            need(
                isinstance(record, dict)
                and all(isinstance(record.get(key), int) for key in ("units", "rows"))
                and isinstance(record.get("method"), str)
                and record.get("method"),
                f"machine_approved.checks.{check_id} must carry integer units and rows and a nonempty method",
            )
    fonts = manifest.get("fonts")
    need(isinstance(fonts, dict) and set(fonts or ()) == {"before", "after"}, "fonts must map before/after")
    if isinstance(fonts, dict):
        for side, record in fonts.items():
            for key in ("file", "family", "source", "sha256"):
                need(
                    isinstance(record.get(key), str) and record.get(key),
                    f"fonts.{side}.{key} must be a nonempty string",
                )
            need(isinstance(record.get("upem"), int), f"fonts.{side}.upem must be an integer")
    keys = ("commit", "taken_at", "digest")
    if not (
        isinstance(baseline, dict)
        and set(baseline) == {*keys, "present"}
        and isinstance(baseline.get("present"), bool)
        and all(
            baseline.get(key) is None or (isinstance(baseline.get(key), str) and baseline.get(key))
            for key in keys
        )
    ):
        need(False, "baseline must map commit, taken_at and digest to strings or null, and present to a bool")
    elif baseline["present"]:
        need(isinstance(baseline.get("digest"), str), "a present baseline must name its snapshot's digest")
    else:
        need(
            all(baseline.get(key) is None for key in keys),
            "a baseline that is not present names no commit, time or digest",
        )
        need((totals or {}).get("units") == 0, "a corpus built with no snapshot holds no units")
    changes = manifest.get("font_changes")
    need(
        isinstance(changes, dict)
        and set(changes) == {"glyphs", "kern", "unshown"}
        and all(
            isinstance(changes[key], dict) and all(isinstance(count, int) for count in changes[key].values())
            for key in ("glyphs", "kern")
        )
        and isinstance(changes["unshown"], list)
        and all(isinstance(line, str) and line for line in changes["unshown"]),
        "font_changes must map glyphs and kern to counts and unshown to a list of lines",
    )
    classes = manifest.get("classes")
    need(isinstance(classes, list), "classes must be a list")
    section_ranks: list[int] = []
    for meta in classes or ():
        identifier = meta.get("id", "<missing>")
        need(
            identifier in CLASS_IDS,
            f"classes[{identifier}] is not a table-diff class ({', '.join(CLASS_IDS)})",
        )
        need(isinstance(meta.get("why"), str), f"classes[{identifier}].why must be a string")
        for key in ("title", "summary"):
            need(
                isinstance(meta.get(key), str) and meta[key].strip(),
                f"classes[{identifier}].{key} must be a nonempty string",
            )
        need(isinstance(meta.get("no_verdict"), bool), f"classes[{identifier}].no_verdict must be a bool")
        need(
            meta.get("no_verdict") is (identifier in NO_VERDICT_CLASS_IDS),
            f"classes[{identifier}].no_verdict must be {identifier in NO_VERDICT_CLASS_IDS}",
        )
        section = meta.get("section")
        need(section in SECTIONS, f"classes[{identifier}].section must be one of {', '.join(SECTIONS)}")
        units, machine_count = meta.get("unit_count"), meta.get("machine_approved_count")
        if section in SECTIONS and isinstance(units, int) and isinstance(machine_count, int):
            section_ranks.append(SECTIONS.index(section))
            need(
                section == class_section(meta.get("no_verdict") is True, units - machine_count),
                f"classes[{identifier}].section must be the one audit.class_section gives its exemption "
                f"and {units - machine_count} human units",
            )
        parts = meta.get("shards")
        need(
            isinstance(parts, list) and parts and all(isinstance(part, str) for part in parts),
            f"classes[{identifier}].shards must be a nonempty list of paths",
        )
        for key in ("unit_count", "row_count", "machine_approved_count"):
            need(isinstance(meta.get(key), int), f"classes[{identifier}].{key} must be an integer")
        checks = meta.get("machine_checks")
        need(
            isinstance(checks, dict)
            and set(checks) == set(MACHINE_CHECKS)
            and all(isinstance(count, int) for count in checks.values()),
            f"classes[{identifier}].machine_checks must count the machine checks",
        )
        need(isinstance(meta.get("batches"), list), f"classes[{identifier}].batches must be a list")
    need(section_ranks == sorted(section_ranks), f"classes must be listed by section ({', '.join(SECTIONS)})")
    return errors


def check_unit(unit: dict) -> list[str]:
    """The per-unit half of the contract check, over one fragment: the identity and its stamp, the machine flags, the class and the group, the row key, the text, the junctions, the highlight, the notation, the summary and explain, the config badge, and the cluster. `check_shards` and `check_output_dir` run it over a corpus read back from disk; the build runs the same predicates in the binary (`note_unit` in `engine/sweep-blood/review_check.blood`) before it writes the manifest."""
    errors: list[str] = []
    identifier = unit.get("id", "<missing>")

    def need(condition: object, message: str) -> None:
        if not condition:
            errors.append(f"unit {identifier}: {message}")

    def need_rect(record, label: str) -> None:
        need(
            isinstance(record, dict)
            and all(isinstance(record.get(key), int) for key in ("x_min", "x_max", "advance_total")),
            f"{label} must carry integer x_min/x_max/advance_total",
        )
        if isinstance(record, dict) and all(
            isinstance(record.get(key), int) for key in ("x_min", "x_max", "advance_total")
        ):
            need(
                record["x_min"] <= record["x_max"] <= record["advance_total"],
                f"{label} must satisfy x_min <= x_max <= advance_total",
            )

    approving = [check_id for check_id in MACHINE_CHECKS if unit.get(check_id) is True]
    human = not needs_no_verdict(unit)
    pair = unit.get("pair")

    need(unit_ids.is_content_id(unit.get("id")), f"id must be u- and {unit_ids.ID_SYMBOLS} base58 symbols")
    for check_id in MACHINE_CHECKS:
        need(isinstance(unit.get(check_id), bool), f"{check_id} must be a bool")
    stamp = unit.get("content_key")
    need(
        isinstance(stamp, str) and len(stamp) == 64 and all(ch in "0123456789abcdef" for ch in stamp),
        "content_key must be a sha256 hex stamp",
    )
    # The id is the first 64 bits of the content key in base58, so a fragment whose id and stamp disagree names one change and describes another.
    if isinstance(stamp, str) and len(stamp) == 64:
        need(unit.get("id") == unit_ids.unit_id_for(stamp), "id must be the content key's own")
    need(isinstance(unit.get("no_verdict"), bool), "no_verdict must be a bool")
    # Whether a unit takes a verdict comes from its flags (`audit.needs_no_verdict`), and its place in the queue comes from the manifest's triage index, so a fragment carries no batch.
    need("batch" not in unit, "a fragment carries no batch; the manifest's human_unit_ids is the index")
    need(len(approving) <= 1, "at most one machine check may approve a unit")
    for key in ("class", "group", "notation", "summary", "row_key", "explain"):
        need(isinstance(unit.get(key), str) and unit.get(key) != "", f"{key} must be a nonempty string")
    need(
        unit.get("class") in CLASS_IDS,
        f"class must be a table-diff class ({', '.join(CLASS_IDS)})",
    )
    need(
        unit.get("no_verdict") is (unit.get("class") in NO_VERDICT_CLASS_IDS),
        "no_verdict must be true exactly on a unit of a class that takes no verdict",
    )
    need(isinstance(unit.get("configs"), list) and unit.get("configs"), "configs must be a nonempty list")
    need("config_note" in unit, "config_note must be present")
    note = unit.get("config_note")
    need(
        note is None or (isinstance(note, str) and note),
        "config_note must be null or a nonempty string",
    )
    need("config_gate" in unit, "config_gate must be present")
    clauses = unit.get("config_gate")
    need(
        clauses is None or (isinstance(clauses, list) and clauses),
        "config_gate must be null or a nonempty clause list",
    )
    for clause in clauses if isinstance(clauses, list) else ():
        need(
            isinstance(clause, dict)
            and isinstance(clause.get("feature"), str)
            and clause.get("state") in ("on", "off")
            and isinstance(clause.get("text"), str)
            and clause.get("text"),
            "config_gate clauses must carry a feature, an on/off state, and nonempty text",
        )
    if isinstance(clauses, list) and clauses:
        need(
            note == " ".join(clause.get("text", "") for clause in clauses),
            "config_note must be the config_gate clause texts joined",
        )
    groups = unit.get("render_groups")
    need(isinstance(groups, list) and groups, "render_groups must be a nonempty list")
    grouped_configs: list[str] = []
    for group in groups if isinstance(groups, list) else ():
        need(
            isinstance(group, dict) and isinstance(group.get("configs"), list) and group.get("configs"),
            "render_groups entries must carry a nonempty configs list",
        )
        if isinstance(group, dict) and isinstance(group.get("configs"), list):
            grouped_configs.extend(group["configs"])
    if isinstance(unit.get("configs"), list) and grouped_configs:
        need(
            len(grouped_configs) == len(set(grouped_configs))
            and sorted(grouped_configs) == sorted(unit["configs"]),
            "render_groups must partition configs exactly",
        )
    kinds = unit.get("kinds")
    need(
        isinstance(kinds, list) and kinds and all(kind in KINDS for kind in kinds),
        f"kinds must be a nonempty list of the row buckets, {CONTEXT_KIND} and the glyph kinds ({', '.join(KINDS)})",
    )
    need(isinstance(unit.get("provenance"), list), "provenance must be a list")
    need(isinstance(unit.get("boundary_marks"), list), "boundary_marks must be a list")
    for mark in unit.get("boundary_marks") or ():
        need(
            isinstance(mark, dict) and {"index", "kind", "x"} <= set(mark),
            "boundary marks must carry index/kind/x",
        )

    codepoints = unit.get("codepoints")
    if codepoints is not None:
        need(
            isinstance(codepoints, str)
            and all(part and all(ch in "0123456789ABCDEF" for ch in part) for part in codepoints.split(":")),
            "codepoints must be colon-joined uppercase hex",
        )
        entities = unit.get("text_entities")
        need(
            isinstance(entities, str) and entities.startswith("&#x") and entities.endswith(";"),
            "text_entities must be numeric character references",
        )
    else:
        need(
            all(
                unit.get(key) is None
                for key in ("text_entities", "notation_tokens", "pair", "pair_codepoints", "highlight")
            ),
            "a unit with no text carries no text_entities, notation_tokens, pair, pair_codepoints or highlight",
        )

    before = unit.get("before")
    after = unit.get("after")
    need(
        isinstance(before, dict) and isinstance(before.get("glyphs"), list),
        "before.glyphs must be a list",
    )
    need(
        isinstance(before, dict) and isinstance(before.get("junctions"), list),
        "before.junctions must be a list",
    )
    need(isinstance(after, dict) and isinstance(after.get("cells"), list), "after.cells must be a list")
    need(
        isinstance(after, dict) and isinstance(after.get("junctions"), list),
        "after.junctions must be a list",
    )
    need(
        isinstance(after, dict) and isinstance(after.get("extensions"), list),
        "after.extensions must be a list",
    )
    for side, record in (("before", before), ("after", after)):
        if isinstance(record, dict) and isinstance(record.get("junctions"), list):
            need(
                all(is_junction_token(junction) for junction in record["junctions"]),
                f"{side}.junctions must be break/lig/absent/yN tokens",
            )

    need(isinstance(unit.get("diff_positions"), list), "diff_positions must be a list")
    if pair is not None:
        need(
            isinstance(pair, dict)
            and isinstance(pair.get("left"), int)
            and isinstance(pair.get("right"), int)
            and pair["left"] < pair["right"],
            "pair must be {left, right} with left < right",
        )

    tokens = unit.get("notation_tokens")
    if isinstance(codepoints, str) and isinstance(tokens, list):
        need(
            len(tokens) == len(codepoints.split(":")),
            "notation_tokens must align one-to-one with codepoint positions",
        )
    need("pair_codepoints" in unit, "pair_codepoints must be present")
    span = unit.get("pair_codepoints")
    if span is not None:
        need(
            isinstance(span, list)
            and len(span) == 2
            and all(isinstance(value, int) for value in span)
            and 0 <= span[0] <= span[1],
            "pair_codepoints must be [start, end] with 0 <= start <= end",
        )
        if isinstance(span, list) and len(span) == 2 and isinstance(tokens, list):
            need(
                isinstance(span[1], int) and span[1] < len(tokens),
                "pair_codepoints must stay within the codepoint positions",
            )

    highlight = unit.get("highlight")
    if highlight is not None:
        for side in ("before", "after"):
            need_rect(highlight.get(side) if isinstance(highlight, dict) else None, f"highlight.{side}")
    if pair is not None:
        need(
            isinstance(span, list) and isinstance(highlight, dict),
            "a unit with a pair carries its pair_codepoints and highlight",
        )

    need("cluster" in unit, "cluster must be present")
    cluster = unit.get("cluster")
    need(
        cluster is None or (isinstance(cluster, str) and cluster.startswith("c-")),
        "cluster must be null or a c-XXXXXXXX signature id",
    )
    if human:
        need(isinstance(cluster, str), "human units must carry a cluster signature id")
    else:
        need(cluster is None, "machine-approved and no-verdict units must carry cluster null")
    kinds = unit.get("kinds")
    need(
        isinstance(kinds, list) and all(kind in KINDS for kind in kinds),
        f"kinds must name the row buckets and {CONTEXT_KIND} ({', '.join(KINDS)})",
    )
    # A unit that shows several changes names each in its row key, joined by `; `, and stands in `joins` when any of them is a join row, else in `settlement` when any is a cell change (`ReviewBook.merge` in `engine/sweep-blood/review_units.blood`); a unit in `glyphs` shows only changes of glyphs, characters and pairs outside Quikscript, and one in `kerning` only kern pairs.
    changes = str(unit.get("row_key") or "").split("; ")
    if unit.get("class") in ("joins", "settlement"):
        need(
            (unit.get("class") == "joins") == any(change.startswith("join ") for change in changes),
            "a unit that shows a join row is in joins, and one that shows none is not",
        )
    for class_id, prefix in (("glyphs", "glyph "), ("kerning", "kern ")):
        if unit.get("class") == class_id:
            need(
                all(change.startswith(prefix) for change in changes),
                f"a unit in {class_id} names only {prefix.strip()} changes in its row key",
            )
    need(
        unit.get("kerning") is (unit.get("class") == "kerning" or changes[0].startswith("glyph pairs ")),
        "kerning must be true exactly on a unit of the kerning class or of pairs outside Quikscript, which is drawn with kerning on",
    )
    return errors


def _is_codepoints(value) -> bool:
    """Whether `value` is code points as a fragment writes them: colon-joined uppercase hexadecimal, no part empty."""
    return isinstance(value, str) and all(
        part and all(ch in "0123456789ABCDEF" for ch in part) for part in value.split(":")
    )


class _CorpusCheck:
    """The per-unit and cross-unit parts of the contract check as an accumulator fed one fragment at a time: `class_start` with the manifest's class record, `unit` for each fragment in shard order, `class_end` after the class's last fragment, and `finish` with the manifest for the predicates that read its totals. Per unit it keeps only what the cross-unit predicates read (its id and, for a human unit, its class, group and codepoints), never the fragment. `unit` runs `check_unit` on every fragment. Per-unit errors are recorded as each fragment is fed in, and cross-unit errors at `finish`."""

    def __init__(self, *, descriptions: Mapping, batch_size: object) -> None:
        self._descriptions = descriptions
        self._batch_size = batch_size
        self.errors: list[str] = []
        self._seen_units = 0
        self._seen_rows = 0
        self._seen_ids: set[str | None] = set()
        self._seen_machine_by_class: dict[str, int] = {}
        self._human_units: dict[str, tuple[str, str, str | None]] = {}
        self._meta: Mapping = {}
        self._class_units = 0
        self._machine_count = 0
        self._check_counts: dict[str, int] = {}

    def class_start(self, meta: Mapping) -> None:
        self._meta = meta
        self._class_units = 0
        self._machine_count = 0
        self._check_counts = {check_id: 0 for check_id in MACHINE_CHECKS}
        if meta.get("no_verdict") and meta.get("batches"):
            self.errors.append(f"class {meta.get('id')}: a no-verdict class must carry no batches")

    def unit(self, unit: dict) -> None:
        """Check one fragment, in shard order."""
        errors = self.errors
        meta = self._meta
        self._class_units += 1
        unit_id = unit.get("id")
        errors.extend(check_unit(unit))
        for clause in unit.get("config_gate") or ():
            if isinstance(clause, dict) and not self._descriptions.get(clause.get("feature")):
                errors.append(
                    f"unit {unit_id}: config_gate names {clause.get('feature')!r}, which the manifest's "
                    "feature_descriptions does not gloss"
                )
        if unit.get("class") != meta.get("id"):
            errors.append(f"unit {unit_id}: class {unit.get('class')} in shard {meta.get('id')}")
        if unit_id in self._seen_ids:
            errors.append(f"duplicate unit id {unit_id}")
        self._seen_ids.add(unit_id)
        if not needs_no_verdict(unit) and isinstance(unit_id, str):
            codepoints = unit.get("codepoints")
            # Codepoints that are not colon-joined hex, which `check_unit` reports, order as a unit with no text, so the triage check reads them without raising.
            self._human_units[unit_id] = (
                str(unit.get("class")),
                str(unit.get("group") or ""),
                codepoints if _is_codepoints(codepoints) else None,
            )
        if unit.get("no_verdict") != bool(meta.get("no_verdict")):
            errors.append(
                f"unit {unit_id}: no_verdict {unit.get('no_verdict')} in a class "
                f"whose no_verdict is {meta.get('no_verdict')}"
            )
        if machine_approved(unit):
            self._machine_count += 1
            for check_id in MACHINE_CHECKS:
                if unit.get(check_id) is True:
                    self._check_counts[check_id] += 1

    def class_end(self) -> None:
        meta = self._meta
        errors = self.errors
        if self._class_units != meta.get("unit_count"):
            errors.append(
                f"shard {meta['id']}: {self._class_units} units, manifest says {meta.get('unit_count')}"
            )
        if self._machine_count != meta.get("machine_approved_count"):
            errors.append(
                f"class {meta.get('id')}: {self._machine_count} machine-approved units, "
                f"manifest says {meta.get('machine_approved_count')}"
            )
        declared_checks = meta.get("machine_checks")
        if isinstance(declared_checks, dict) and dict(declared_checks) != self._check_counts:
            errors.append(
                f"class {meta.get('id')}: machine_checks {dict(declared_checks)} != "
                f"{self._check_counts} in the shards"
            )
        if self._machine_count:
            self._seen_machine_by_class[meta["id"]] = self._machine_count
        self._seen_units += self._class_units
        self._seen_rows += meta.get("row_count", 0)

    def finish(self, manifest: Mapping) -> list[str]:
        errors = self.errors
        totals = manifest.get("totals", {})
        if self._seen_units != totals.get("units"):
            errors.append(f"totals.units {totals.get('units')} != {self._seen_units} shard units")
        if self._seen_rows != totals.get("rows"):
            errors.append(f"totals.rows {totals.get('rows')} != {self._seen_rows} summed class rows")
        recorded_index = manifest.get("human_unit_ids")
        human_unit_ids: list[str] = (
            [unit for unit in recorded_index if isinstance(unit, str)]
            if isinstance(recorded_index, list)
            else []
        )
        index_valid = isinstance(recorded_index, list) and len(human_unit_ids) == len(recorded_index)
        if index_valid and set(human_unit_ids) != set(self._human_units):
            errors.append("human_unit_ids does not match the shards' human units")
        machine = manifest.get("machine_approved") or {}
        if sum(self._seen_machine_by_class.values()) != machine.get("units"):
            errors.append(
                f"machine_approved.units {machine.get('units')} != "
                f"{sum(self._seen_machine_by_class.values())} machine-approved shard units"
            )
        if self._seen_machine_by_class != dict(machine.get("by_class") or {}):
            errors.append("machine_approved.by_class does not match the shards' machine-approved counts")
        # The triage index is the manifest's, and every batch is a slice of it, so both are checked against the index. Every term of `audit.triage_key` is a fragment field or a manifest fact, so the index must hold the human units in that order, every class's `batches` must be the slices its units occupy, and `totals.batches` the number of slices.
        if index_valid and set(human_unit_ids) == set(self._human_units):
            class_index: dict[str, int] = {
                str(meta.get("id")): index for index, meta in enumerate(manifest.get("classes") or ())
            }
            rank = family_ranks(dict(LETTERS))

            def key(unit_id: str) -> tuple:
                class_id, group, codepoints = self._human_units[unit_id]
                return triage_key(
                    class_index.get(class_id, len(class_index)),
                    group,
                    parse_codepoints(codepoints) if codepoints else (),
                    unit_id,
                    rank,
                )

            if human_unit_ids != sorted(self._human_units, key=key):
                errors.append("human_unit_ids is not the triage-ordered sequence of the shards' human units")
        batch_size = self._batch_size
        if index_valid and isinstance(batch_size, int) and batch_size > 0:
            occupied: dict[str, set[int]] = {}
            for position, unit_id in enumerate(human_unit_ids):
                if unit_id in self._human_units:
                    occupied.setdefault(self._human_units[unit_id][0], set()).add(position // batch_size)
            for meta in manifest.get("classes") or ():
                if meta.get("batches") != sorted(occupied.get(str(meta.get("id")), ())):
                    errors.append(
                        f"class {meta.get('id')}: batches {meta.get('batches')} are not the slices of "
                        f"{batch_size} its units occupy in human_unit_ids"
                    )
            if totals.get("batches") != (len(human_unit_ids) + batch_size - 1) // batch_size:
                errors.append("totals.batches does not count the slices human_unit_ids partitions into")
        return errors


def check_shards(manifest: dict, shards_by_class: dict[str, list[dict]]) -> list[str]:
    """Run the per-unit and cross-unit contract checks over shard payloads held in memory, keyed by class id: `check_output_dir` passes the shards it re-parsed from disk, which is what the binary's own check (`check_corpus` in `engine/sweep-blood/review_check.blood`) ran over before it wrote the manifest. A class missing from the mapping is skipped here and reported by the caller.

    The cross-unit predicates check what no single fragment can: every unit id is unique, each class's counts and machine checks are the manifest's, the manifest's `human_unit_ids` lists the human units in `audit.triage_key` order, and every class's `batches` are the slices its units occupy in it.
    """
    check = _CorpusCheck(
        descriptions=manifest.get("feature_descriptions") or {},
        batch_size=manifest.get("batch_size"),
    )
    for meta in manifest.get("classes", ()):
        shard = shards_by_class.get(meta.get("id", ""))
        if shard is None:
            continue
        check.class_start(meta)
        for unit in shard:
            check.unit(unit)
        check.class_end()
    return check.finish(manifest)


def _check_output_files(out_dir: Path, manifest: dict, repo_root: Path | None = None) -> list[str]:
    """Check the files beside the manifest: every shard the manifest lists is present and non-empty (a check that opens none), index.html exists, and each copied font matches the sha256 the manifest records and, when `repo_root` resolves its `source`, the font it was copied from, byte for byte, since the kern units show the `kern` lookup. A build already guarantees the source comparison (the binary checks each copy against the digest it took when it loaded the font, `copy_font` in `engine/sweep-blood/corpus_files.blood`), and the cycle's corpus skip and `make verdict-ready` compare the manifest's after-font sha256 with `engine/out/build/Senior-Regular.otf`; the comparison here is for `check_output_dir` and `refresh_assets`."""
    errors: list[str] = []
    for meta in manifest.get("classes", ()):
        for part in shards.class_shards(meta):
            shard_path = Path(out_dir) / part
            if not shard_path.is_file():
                errors.append(f"shard {part} is missing")
            elif shard_path.stat().st_size == 0:
                errors.append(f"shard {part} is empty")
    for side, record in (manifest.get("fonts") or {}).items():
        font_path = Path(out_dir) / record.get("file", "")
        if not font_path.exists():
            errors.append(f"fonts.{side}: {record.get('file')} is missing")
            continue
        digest = _sha256(font_path)
        if digest != record.get("sha256"):
            errors.append(f"fonts.{side}: sha256 mismatch")
        if repo_root is not None and isinstance(record.get("source"), str):
            source = Path(record["source"])
            if not source.is_absolute():
                source = Path(repo_root) / source
            if source.is_file() and _sha256(source) != digest:
                errors.append(f"fonts.{side}: the copy is not {record['source']} as it stands on disk")
    if not (Path(out_dir) / "index.html").exists():
        errors.append("index.html is missing")
    return errors


def check_output_dir(out_dir: Path, repo_root: Path | None = None) -> list[str]:
    """Run the whole contract check over the corpus written at `out_dir`: the manifest (`check_manifest`), every fragment read back from its shard (`check_shards`), and the files beside the manifest (`_check_output_files`)."""
    out_dir = Path(out_dir)
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.exists():
        return [f"{manifest_path} is missing"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    errors = check_manifest(manifest)
    shards_by_class: dict[str, list[dict]] = {}
    for meta in manifest.get("classes", ()):
        class_id = meta.get("id", "")
        if not all((out_dir / part).exists() for part in shards.class_shards(meta)):
            continue
        try:
            shards_by_class[class_id] = list(shards.iter_class_fragments(out_dir, meta))
        except (OSError, ValueError) as error:
            errors.append(f"shard of {class_id} does not read: {error}")
    errors.extend(check_shards(manifest, shards_by_class))
    errors.extend(_check_output_files(out_dir, manifest, repo_root))
    return errors


# --- CLI ------------------------------------------------------------------------


def review_server_listening(port: int = REVIEW_SERVER_PORT) -> bool:
    """Return whether something accepts connections on the review server's port (`engine.review.serve.PORT`). It is a bare socket check, not `engine.tools.review_server`, so the build's import closure stays inside the modules `engine/test_review_code_closure.py` allows."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def review_server_root(port: int = REVIEW_SERVER_PORT) -> str | None:
    """Return the repo root the review server on `port` names in its /capabilities answer (`engine.review.serve.capabilities_payload`), or None when it names none: nothing answers, the server predates /capabilities, or the answer carries no root. A bare urllib call, for the same reason as `review_server_listening`."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/capabilities", timeout=2.0) as response:
            answer = json.loads(response.read())
    except OSError, ValueError, http.client.HTTPException:
        return None
    root = answer.get("root") if isinstance(answer, dict) else None
    return root if isinstance(root, str) else None


def refuse_the_served_corpus(out: Path) -> None:
    """Refuse a build into the corpus the review server serves while the server listens. A build rewrites the files the open tabs load and restamps the manifest their saves are keyed on; the artifact cycle builds beside the served corpus and lands the result with the verdict store (`landing.land_argv`, the sweep binary's land), which keeps the tabs working. A build into any other directory, a build while the listening server names another checkout as its root (`review_server_root`), such as a worktree's first pass beside the main checkout's server, and `refresh-assets`, which renames each file into place, are allowed; a server that names no root may serve this checkout, so it blocks the build. So is a build into a served corpus with no manifest (a first run, after engine/out/review was deleted under a running server), which no tab can have loaded, and which the artifact cycle builds in place because it has nothing to land beside."""
    if Path(out).resolve() != DEFAULT_OUT.resolve() or not (DEFAULT_OUT / "manifest.json").exists():
        return
    if not review_server_listening():
        return
    root = review_server_root()
    if root is not None and Path(root).resolve() != REPO_ROOT.resolve():
        return
    raise SystemExit(
        f"REFUSING TO BUILD: the review server is listening on port {REVIEW_SERVER_PORT} and serves {DEFAULT_OUT}, so a build "
        "there would rewrite the files under its open tabs. Run `make artifact-cycle`, which builds beside the served corpus "
        "and lands it with the verdict store while the server keeps running, or pass --out <dir> for a build elsewhere."
    )


def main(argv: list[str] | None = None) -> None:
    refusal = spec_load.small_alphabet_refusal("the review build")
    if refusal is not None:
        raise SystemExit(refusal)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "refresh-assets":
        parser = argparse.ArgumentParser(
            prog="engine.review.build refresh-assets", description=refresh_assets.__doc__
        )
        parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
        args = parser.parse_args(argv[1:])
        copied = refresh_assets(args.out)
        print(
            f"Refreshed {len(copied)} review asset(s) under {args.out}; the manifest's static component is "
            "restamped and nothing else moved",
            file=sys.stderr,
        )
        return

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument(
        "--snapshot",
        type=Path,
        help="the snapshot of the accepted build to compare against (`engine/review/snapshot.py`); the default is the current one under var/keep/review-snapshot/, and with none there the corpus has no units",
    )
    parser.add_argument(
        "--new",
        dest="new_dir",
        type=Path,
        default=BUILD_OUT,
        help="the build to compare, whose tables, windows heads and Senior-Regular.otf it reads",
    )
    parser.add_argument(
        "--scan-threads",
        type=int,
        help="the candidate scan's width, the threads of the sweep binary's process that scan at once, which the artifact cycle's plan states (`artifact_cycle.corpus_scan_threads`); unstated, AMS_REVIEW_SCAN_THREADS or the width the memory allows (`review_corpus.scan_threads`)",
    )
    args = parser.parse_args(argv)
    refuse_the_served_corpus(args.out)
    try:
        accepted = args.snapshot
        if accepted is None:
            named = snapshot.read_current()
            if named.dangling:
                print(
                    f"review.build: the current snapshot, {named.name}, is gone, so this corpus compares with none; `make review-snapshot-remake` remakes the accepted one",
                    file=sys.stderr,
                )
            accepted = named.directory
        with snapshot.reading(args.new_dir):
            manifest = build_table_diff(
                args.out,
                accepted,
                args.new_dir,
                batch_size=args.batch_size,
                sweep_path=REPO_ROOT / sweep_record.RECORD_RELATIVE,
                scan_threads=args.scan_threads,
            )
    except snapshot.SnapshotError as error:
        raise SystemExit(f"review.build: {error}") from None
    except (sweep_binary.SweepBuildError, sweep_binary.SweepRunError) as error:
        raise SystemExit(f"review.build: the sweep binary failed: {error}") from None
    totals = manifest["totals"]
    print(
        f"Wrote {args.out} ({totals['units']} units, {totals['rows']} rows, {totals['batches']} batches)",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
