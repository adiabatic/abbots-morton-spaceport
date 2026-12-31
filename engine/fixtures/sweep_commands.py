"""The case folders of `engine/sweep-blood/fixtures/runs/`, runs of the `ams sweep` commands (`shape`, `sweep-font`, the checks of pins, texts, names and inventories, the snapshots, the accept, the review corpus, `review-status` and `land`), with the session build `sweep-commands` that their binary inputs come from, for `engine/test_program_runs_commands.py` and for `make blood-compare ARGS=--runs` (`engine/tools/blood_compare.py`).

A case is a folder of `engine/fixtures/program_runs.py`'s form, and `expect` in each run states what the run is for, as `engine/test_program_runs_commands.py` reads it. A case folder may hold `made.json` as well, the `made` of every run of the case that does not go on in the folder of the run before it, beside the run's own. The corpus runs of `combinations/` read the record of the session build's snapshot of `combinations/a/` in place of the one the case's first run takes: the two are the same snapshot taken at different times, and the corpus's manifest holds the record's sha256, so this keeps it the same from run to run and on both sides of `make blood-compare ARGS=--runs`.

`build_into(directory)` writes the session build: `snapshot/before/` and `snapshot/after/`, the small builds of `make_snapshot.write_build`, with `snapshot/spec.json`, the spec of the mini fixture they name (`engine.pipeline.fixtures.mini_spec`); `taken/before.json` and `taken/after.json`, the records of the snapshots `ams sweep snapshot-take` takes of them, whose digests name the folders a take of either build writes; `combinations/a/` and `combinations/b/`, two builds of ·She, ·Ah, ·Tea and ·It whose tables the kernel builds and whose fonts the emission over them compiles (`write_letters_build`), the second from the spec of the case `combinations/` (`COMBINATIONS_SPEC`) and the first from that spec without ·Tea's refusal to join at the x-height before ·It while ss04 is on (`without_the_refusal`), so the two differ only where ss03 and ss04 are both on; `combinations/unread/`, the first build with the rules of ·Tea with ss05 on and ss03 off left out of its table (`write_without_rules`), so its table does not read as one for every combination of the sets; `taken/combinations-<build>.json` for each of the three, the record of the snapshot it takes of it; and `review-corpus/`, the review corpus build's inputs (`make_review_corpus.write_inputs`), whose `snapshot/` is a snapshot written apart from the program; and `pins/breaking.otf`, the snapshot's font with a `calt` that turns ·B, ·C and ·D after ·A into their copies, so a pin of one at a break gives another glyph whole than split (`make_review_corpus.write_font`), and `pins/digits.otf`, a font of two digits with no cursive lookup (`write_digits_font`). The fonts of the mini builds are those of the session build `sweep-mini` (`engine/fixtures/sweep_cases.py`), which a `made` names as `sweep-mini:<path>`, and the pairs of builds the review corpus runs of `corpus-letters`, `corpus-joins`, `corpus-ligature`, `corpus-rules` and `corpus-tables` compare are those of the session build `sweep-corpora` (`engine/fixtures/sweep_corpora.py`), whose font edits a `made` names as `edit:corpora-<name>:<from>`.

`runs(root)` gives every run of the case folders over the session builds under `root`, with these written in its arguments, its input, its files, the names of its files and its `expect`, where `<made>` is a `made` string:

- `@SHA256:<made>@`, the sha256 of that file;
- `@DIGEST:<made>@`, the `digest` member of that JSON file (a snapshot's record), and `@ID:<made>@`, its first twelve characters, the name of the snapshot's folder in a home.

A `made` that ends in `/` names every file under that folder of a session build, each laid under the run's name for it, which ends in `/` as well.

`plan_runs(root)` gives the runs of `sweep-run --plan` over the requests of the mini build's sweeps as built (`sweep_cases.runs`), and `program_runs(scratch)` makes the session builds and gives both kinds of run.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from engine.fixtures import kern_tables, program_runs as runs_module, spec_dumps, table_readings
from engine.fixtures import sweep_cases, sweep_corpora
from engine.fixtures.program_runs import ProgramRun
from engine.pipeline import fingerprint

NAME = "sweep-commands"
CASES = runs_module.ENGINE / "sweep-blood" / "fixtures" / "runs"
# What `runs` writes in place of a placeholder, by its kind.
PLACEHOLDER = re.compile(r"@(SHA256|DIGEST|ID):([^@]+)@")
# The spec of the second build of `combinations/`, which the case lays in each run's folder, and the provenance of the refusal the first build's spec is without.
COMBINATIONS_SPEC = CASES / "combinations" / "base" / "spec.json"
COMBINATIONS_REFUSAL = ("glyph_data/runes/qsTea.yaml", "policy.refuse[8]")
# The stamp of the builds of `combinations/`.
LETTERS_STAMP = "few-letters"
# The inputs of the rules that the build `combinations/unread` is without: those of ·Tea with ss05 on and ss03 off.
UNREAD_INPUTS = frozenset({"qsTea@ss05", "qsTea@ss05.noentry"})


def build_into(directory: Path) -> None:
    """Write the session build into `directory`, as the module docstring says."""
    from engine.fixtures import make_review_corpus, make_snapshot
    from engine.pipeline import fixtures, kernel_io
    from engine.review import snapshot

    spec = fixtures.mini_spec()
    kernel_io.write_spec(spec, directory / "snapshot" / "spec.json")
    for name, after in (("before", False), ("after", True)):
        make_snapshot.write_build(directory / "snapshot" / name, after=after)
        taken = snapshot.take(directory / "snapshot" / name, directory / "taken" / f"{name}-home", spec=spec)
        (directory / "taken" / f"{name}.json").write_bytes(
            (taken.directory / snapshot.RECORD_NAME).read_bytes()
        )
    write_combinations(directory)
    make_review_corpus.write_inputs(directory / "review-corpus")
    (directory / "pins").mkdir()
    make_review_corpus.write_font(directory / "pins" / "breaking.otf", taller=False, breaking=True)
    write_digits_font(directory / "pins" / "digits.otf")


def without_the_refusal(document: dict) -> dict:
    """The spec dump `document` without ·Tea's last refusal (`COMBINATIONS_REFUSAL`), which keeps ·Tea from joining at the x-height before ·It while ss04 is on; only ·Tea with ss03 on enters at the x-height there."""
    out = copy.deepcopy(document)
    refusals = out["runes"]["qsTea"]["policy"]["refuse"]
    assert refusals[-1]["provenance"] == list(COMBINATIONS_REFUSAL), refusals[-1]["provenance"]
    refusals.pop()
    return out


def write_letters_build(directory: Path, document: dict) -> None:
    """Write into `directory` the build of the spec dump `document` as a build leaves what a snapshot takes: the table the kernel builds, stamped `LETTERS_STAMP`, with its windows rows, `Senior-Regular.otf` compiled from the emission over it, and `kern.tsv`."""
    from engine.fixtures import chain_runs, compile_runs, drawn_glyphs, table_runs
    from engine.pipeline import kern, kernel_io

    directory.mkdir(parents=True)
    spec = spec_dumps.spec_of(json.dumps(document))
    tables, _digest = table_runs.build_tables(spec, directory, LETTERS_STAMP)
    emission = chain_runs.emission(spec, directory, inputs=LETTERS_STAMP)
    compile_runs.build_font(emission.glyphs, emission.code(), directory / "Senior-Regular.otf")
    resolution = kern.resolve(
        spec, tables, drawn_glyphs.mint_cell_glyphs(spec, tables[0]), emission.chain.ss10_copies
    )
    (directory / kern.KERN_TSV).write_text(kern_tables.kern_tsv(resolution))


def write_without_rules(source: Path, directory: Path, inputs: frozenset[str]) -> None:
    """Copy the build at `source` into `directory` with the table's rules whose input is one of `inputs` left out of its settlement table and of its head line, with their certificates and combination masks, and the windows head stamped over the head file that holds that line, its rows kept."""
    import gzip

    from engine.fixtures import tree_copy
    from engine.pipeline import table

    tree_copy.copytree(source, directory)
    settlement = table_readings.settlement_path(directory)
    lines = settlement.read_text().splitlines(keepends=True)
    settlement.write_text("".join(line for line in lines if line.split("\t", 1)[0] not in inputs))
    head_file = table.windows_head_file(directory)
    marker, _, payload = gzip.decompress(head_file.read_bytes()).decode().partition("\t")
    head = json.loads(payload)
    kept = [place for place, rule in enumerate(head["rules"]) if rule[0] not in inputs]
    head["rules"] = [head["rules"][place] for place in kept]
    head["certificates"] = [head["certificates"][place] for place in kept]
    head["combinations"]["rules"] = [head["combinations"]["rules"][place] for place in kept]
    with open(head_file, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as handle:
        handle.write(f"{marker}\t{json.dumps(head)}\n".encode())
    path = table.windows_head_path(directory)
    windows = json.loads(path.read_text())
    windows["stamps"][table.HEAD_FILE_STAMP] = {
        "name": head_file.name,
        "size": head_file.stat().st_size,
        "sha256": fingerprint.file_sha256(head_file),
    }
    path.write_text(json.dumps(windows, indent=1) + "\n")


def write_combinations(directory: Path) -> None:
    """Write the builds under `combinations/` and the records of the snapshots `ams sweep snapshot-take` takes of them under `taken/combinations-<build>.json`, as the module docstring says."""
    from engine.pipeline import kernel_io
    from engine.review import snapshot

    out = directory / "combinations"
    second = json.loads(COMBINATIONS_SPEC.read_text(encoding="utf-8"))
    write_letters_build(out / "a", without_the_refusal(second))
    write_letters_build(out / "b", second)
    write_without_rules(out / "a", out / "unread", UNREAD_INPUTS)
    spec = spec_dumps.spec_of(json.dumps(second))
    for name in ("a", "b", "unread"):
        taken = snapshot.take(out / name, directory / "taken" / f"combinations-{name}-home", spec=spec)
        (directory / "taken" / f"combinations-{name}.json").write_bytes(
            (taken.directory / snapshot.RECORD_NAME).read_bytes()
        )


def write_digits_font(path: Path) -> None:
    """Write a font of the digits 0 and 1 alone, with a kern pair and an ss10 that turns 0 into 1 and no cursive lookup."""
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    from engine.fixtures import make_review_corpus

    advance = 350
    charstrings = {}
    for name, box in ((".notdef", None), ("zero", (50, 0, 300, 350)), ("one", (150, 0, 200, 350))):
        pen = T2CharStringPen(advance, None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            pen.lineTo((right, bottom))
            pen.lineTo((right, top))
            pen.lineTo((left, top))
            pen.closePath()
        charstrings[name] = pen.getCharString()
    builder = FontBuilder(make_review_corpus.UPEM, isTTF=False)
    builder.setupGlyphOrder(list(charstrings))
    builder.setupCharacterMap({0x30: "zero", 0x31: "one"})
    builder.setupCFF("Digits", {"FullName": "Digits"}, charstrings, {})
    builder.setupHorizontalMetrics({name: (advance, 50) for name in charstrings})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Digits", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    addOpenTypeFeaturesFromString(
        builder.font,
        "feature ss10 {\n    sub zero by one;\n} ss10;\nfeature kern {\n    pos zero one -50;\n} kern;\n",
    )
    make_review_corpus._save(builder, path)


def made_by(root: Path) -> Callable[[str], bytes]:
    """What resolves a `made` string of `runs` over the session builds under `root` (`sweep_cases.made_by`)."""
    return sweep_cases.made_by(root)


def _expanded(made: dict[str, str], root: Path) -> dict[str, str]:
    """`made` with each folder it names replaced by the files under it."""
    out: dict[str, str] = {}
    for name, source in made.items():
        if not source.endswith("/"):
            out[name] = source
            continue
        kind, _, rest = source.partition(":")
        folder = root / kind / rest
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                out[f"{name}{path.relative_to(folder).as_posix()}"] = (
                    f"{source}{path.relative_to(folder).as_posix()}"
                )
    return out


def _filled(text: str, resolve: Callable[[str], bytes]) -> str:
    def value(match: re.Match) -> str:
        kind, made = match.groups()
        data = resolve(made)
        if kind == "SHA256":
            return hashlib.sha256(data).hexdigest()
        digest = json.loads(data)["digest"]
        return digest if kind == "DIGEST" else digest[:12]

    return PLACEHOLDER.sub(value, text)


def _read(folder: Path, root: Path) -> list[ProgramRun]:
    resolve = made_by(root)
    shared = json.loads((folder / "made.json").read_text()) if (folder / "made.json").is_file() else {}
    found = []
    for run in runs_module.read_case(folder):
        made = _expanded({**({} if run.goes_on else shared), **run.made}, root)
        found.append(
            dataclasses.replace(
                run,
                arguments=tuple(_filled(argument, resolve) for argument in run.arguments),
                input=_filled(run.input, resolve),
                files={
                    _filled(name, resolve): _filled(data.decode(errors="surrogateescape"), resolve).encode(
                        errors="surrogateescape"
                    )
                    for name, data in run.files.items()
                },
                made={_filled(name, resolve): source for name, source in made.items()},
                expect=json.loads(_filled(json.dumps(run.expect), resolve)),
                executable=frozenset(_filled(name, resolve) for name in run.executable),
            )
        )
    return found


def runs(root: Path) -> list[ProgramRun]:
    """Every run of the case folders under `CASES`, case by case in the order of their names, over the session builds under `root`, as the module docstring says."""
    found: list[ProgramRun] = []
    for path in sorted(CASES.glob("*/runs.json")):
        found += _read(path.parent, root)
    return found


def plan_runs(root: Path) -> list[ProgramRun]:
    """For each mode of `sweep_cases.MODES`, the run of `sweep-run --plan` over the request of its sweep of the mini build as built (`sweep_cases.runs`, over the session build `sweep-mini` under `root`), named `sweep-mini/<mode>-built-plan`."""
    return [
        dataclasses.replace(run, name=f"{run.name}-plan", arguments=(*run.arguments, "--plan"))
        for run in sweep_cases.runs(root / sweep_cases.NAME)
        if run.name.endswith("-built")
    ]


def program_runs(scratch: Path) -> list[ProgramRun]:
    """The runs of `runs` and of `plan_runs`, over the session builds this writes into `scratch`: `scratch/sweep-commands` and `scratch/sweep-corpora`, and `scratch/sweep-mini` unless an earlier source of runs wrote it there."""
    if not (scratch / sweep_cases.NAME).is_dir():
        (scratch / sweep_cases.NAME).mkdir(parents=True)
        sweep_cases.build_into(scratch / sweep_cases.NAME)
    (scratch / NAME).mkdir(parents=True)
    build_into(scratch / NAME)
    (scratch / sweep_corpora.NAME).mkdir(parents=True)
    sweep_corpora.build_into(scratch / sweep_corpora.NAME)
    return runs(scratch) + plan_runs(scratch)
