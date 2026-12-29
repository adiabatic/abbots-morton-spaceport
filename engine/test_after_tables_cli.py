"""Tests of `ams-build after-tables` through its command line: arguments, a request and the run's streams in; exit status, stdout, stderr and files out.

The inputs are the small build of `engine/build-blood/fixtures/mini-build/`, laid out with its table by `engine/fixtures/mini_build.py`: a spec, its one table (`every-set`), a glyph file of two letters, the metadata, a glyph-name map and a Manual page. A whole run is held to what its parts write when each runs alone, to the files, phases and lines it is for, to counts that agree across its files, and to HarfBuzz, which sets the inventory's texts over the run's font where the inventory says.

Which files a run may write, and what a refusal leaves, are most of what is here: a request can name one file twice through a spelling, a link, a descriptor or a staging name, and nothing may be lost by it. `engine/test_after_tables_exec.py` tests the caller's side.
"""

import json
import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from engine.fixtures import mini_build
from engine.pipeline import build_exec

FIXTURE = mini_build.FOLDER
STAMP = mini_build.STAMP
COUNTS = "AMS_OUTPUT_COUNTS"
TIMEOUT = 120
USAGE_LINE = "usage: ams-build after-tables <spec> <request> [--timings]\n"

LEFTOVER = "Senior-Regular.layout-base.json"
INVENTORY = "kern-inventory.json"
ORDER = "shipped-order.bin"
FONTS = {"Senior-Regular.otf", "Senior-Bold.otf"}
CHAIN = {"behavior_classes.json"} | FONTS
READ_BACK = {"readback_summary.json", "kern-classes.json", "Senior.glyph-facts.json"}
WRITTEN = CHAIN | READ_BACK | {"kern.tsv", ORDER, INVENTORY, "pipeline_summary.json"}


@pytest.fixture(scope="module", autouse=True)
def _built() -> None:
    build_exec.ensure_built()


def _run(arguments: Sequence[object], **streams: Any) -> subprocess.CompletedProcess:
    """The binary over some arguments, with no counts file unless `counts` names one."""
    counts = streams.pop("counts", None)
    env = {name: value for name, value in os.environ.items() if name != COUNTS}
    if counts is not None:
        env[COUNTS] = str(counts)
    streams = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        **streams,
    }
    return subprocess.run(
        [str(build_exec.BINARY), *map(str, arguments)],
        env=env,
        timeout=TIMEOUT,
        check=False,
        **streams,
    )


class Build:
    """A run's inputs under `in/`, its request, and `out/`, where all that it writes goes."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.input, self.out = directory / "in", directory / "out"
        mini_build.lay(self.input)
        (self.input / "request.json").unlink()
        self.out.mkdir()
        text = (FIXTURE / "request.json").read_text()
        self.request = json.loads(text.replace("@IN@", str(self.input)).replace("@OUT@", str(self.out)))

    @property
    def arguments(self) -> list[str]:
        """The command line, once the request as it stands is written."""
        path = self.input / "request.json"
        path.write_text(json.dumps(self.request))
        return ["after-tables", str(self.input / "spec.json"), str(path)]

    def run(self, *flags: str, **streams: Any) -> subprocess.CompletedProcess:
        return _run([*self.arguments, *flags], **streams)

    def run_after(self, made: str) -> subprocess.CompletedProcess:
        """A run in a shell that does `made` in `out/` first and then becomes the binary, whose process id is the shell's `$$`."""
        env = {name: value for name, value in os.environ.items() if name != COUNTS}
        words = [
            "sh",
            "-c",
            f'{made} && exec "$@"',
            "sh",
            str(build_exec.BINARY),
            *self.arguments,
        ]
        return subprocess.run(words, cwd=self.out, env=env, capture_output=True, timeout=TIMEOUT, check=False)

    def files(self) -> set[str]:
        return {path.name for path in self.out.iterdir()}

    def held(self) -> dict[str, bytes]:
        """Each regular file under `out/`, by its path there, with its bytes."""
        return {
            str(path.relative_to(self.out)): path.read_bytes()
            for path in sorted(self.out.rglob("*"))
            if path.is_file()
        }

    def masked(self, text: bytes | str) -> str:
        if isinstance(text, bytes):
            text = text.decode()
        return text.replace(str(self.directory), "<scratch>")

    def set_kern(self, *records: dict[str, Any]) -> None:
        self.request["chain"]["kern"]["runes"]["qsIt"]["records"] = list(records)


@pytest.fixture
def build(tmp_path) -> Build:
    return Build(tmp_path)


def _twin(build: Build, name: str) -> Build:
    """Another whole build beside this one."""
    directory = build.directory / name
    directory.mkdir()
    return Build(directory)


def _answer(done: subprocess.CompletedProcess) -> dict[str, Any]:
    assert done.returncode == 0, done.stderr.decode()
    text = done.stdout.decode()
    assert text.endswith("\n") and text.count("\n") == 1
    return json.loads(text)


def _summary(done: subprocess.CompletedProcess) -> dict[str, Any]:
    """The summary of a run that refuses nothing."""
    answer = _answer(done)
    assert list(answer) == ["format", "phases", "summary"], answer
    return answer["summary"]


def _phases(answer: dict[str, Any]) -> list[str]:
    for phase in answer["phases"]:
        assert list(phase) == ["name", "seconds", "resident", "footprint"]
        assert isinstance(phase["seconds"], float | int) and phase["resident"] > 0
    return [phase["name"] for phase in answer["phases"]]


def _refused(answer: dict[str, Any]) -> tuple[str, str]:
    assert list(answer) == ["format", "phases", "refused"]
    return answer["refused"]["class"], answer["refused"]["message"]


def _refusing(build: Build) -> tuple[dict[str, Any], bool]:
    """The answer of a run that starts with a leftover in place, and whether the leftover stays. It is taken away after."""
    leftover = build.out / LEFTOVER
    leftover.write_text("{}\n")
    answer = _answer(build.run("--timings"))
    stays = leftover.exists()
    leftover.unlink(missing_ok=True)
    return answer, stays


def _kern_record(exit: str | None, index: int = 0, families: Sequence[str] = ("qsTea",)) -> dict[str, Any]:
    """·It a pixel closer to the letters of these families."""
    return {
        "rune": "qsIt",
        "right": {
            "family": list(families),
            "klass": None,
            "stance": None,
            "exit": exit,
            "bitmap": None,
            "except_": [],
            "glyph": [],
        },
        "by": -1,
        "stance": None,
        "entry": None,
        "bitmap": None,
        "why": None,
        "provenance": ["glyph_data/runes/qsIt.yaml", f"kern[{index}]"],
    }


# How many of the records that no window uses the warning names before it counts the rest.
UNUSED_NAMED = 8


def _unused_records(build: Build) -> str:
    """The warning a run over the build gives, with its line's end: the first `UNUSED_NAMED` of the records that the summary the run wrote says no window uses, and how many more there are. The mini build has more than that."""
    records = json.loads((build.out / "pipeline_summary.json").read_text())["unused_records"]
    assert len(records) > UNUSED_NAMED
    named = ", ".join(records[:UNUSED_NAMED])
    return f"[warn] no window uses these (unused_records in pipeline_summary.json): {named}, and {len(records) - UNUSED_NAMED} more\n"


def _signature(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns


# The whole run.


def _alone(build: Build) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    """What `glyph-chain` writes and answers over the same chain request, what `readback` answers of the fonts the run wrote, and what `kern-inventory` writes and answers over the chain's fields but `emit` and `compile` with the run's inventory section, which writes `kern-inventory.json` in the folder of the rest, each in a process of its own."""
    directory = build.directory / "alone"
    directory.mkdir()
    chain = json.loads(json.dumps(build.request["chain"]))
    chain["outputs"] = {
        "kern_tsv": str(directory / "kern.tsv"),
        "kern_classes": str(directory / "kern-classes.json"),
        "glyph_facts": str(directory / "Senior.glyph-facts.json"),
        "summary": str(directory / "summary.json"),
    }
    chain["emit"]["outputs"] |= {
        "behavior_classes": str(directory / "behavior_classes.json"),
        "emitted_order": str(directory / "emitted-order.tsv"),
        "plan": str(directory / "plan.json"),
    }
    chain["emit"]["answered"] = []
    chain["compile"]["outputs"] = {
        "regular": str(directory / "Senior-Regular.otf"),
        "bold": str(directory / "Senior-Bold.otf"),
    }
    (directory / "chain.json").write_text(json.dumps(chain))
    chained = _answer(_run(["glyph-chain", build.input / "spec.json", directory / "chain.json"]))
    glyphs = {
        json.dumps(item["cell"]): {
            key: item["record"][key] for key in ("name", "bitmap", "y_offset", "advance_width")
        }
        for group in ("cells", "bare", "copies", "cosmetic", "variation", "dots")
        for item in chained["glyphs"][group]
    }
    runes = json.loads((build.input / "spec.json").read_text())["runes"]
    compiled = build.request["chain"]["compile"]
    request = {
        "format": "ams-readback/2",
        "font": compiled["outputs"]["regular"],
        "bold": compiled["outputs"]["bold"],
        "plan": str(directory / "plan.json"),
        "variation_sequences": chained["variation_sequences"],
        "coverage": {
            "facts": (directory / "Senior.glyph-facts.json").read_text(),
            "runes": list(runes),
        },
        "intent_sources": {
            "glyphs": list(glyphs.values()),
            "rune_codepoints": {name: rune["codepoint"] for name, rune in runes.items()},
            "glyph_files": compiled["glyph_files"],
            "glyph_names": compiled["glyph_names"],
            "root": build.request["root"],
        },
    }
    (directory / "readback.json").write_text(json.dumps(request))
    read_back = _answer(_run(["readback", directory / "readback.json"]))
    inventory = {
        key: value for key, value in build.request["chain"].items() if key not in ("emit", "compile")
    }
    inventory["format"] = "ams-kern-inventory-request/2"
    inventory["outputs"] = dict.fromkeys(inventory["outputs"])
    inventory["answered"] = []
    inventory["inventory"] = build.request["inventory"] | {"target": str(directory / INVENTORY)}
    (directory / "inventory.json").write_text(json.dumps(inventory))
    inventoried = _answer(_run(["kern-inventory", build.input / "spec.json", directory / "inventory.json"]))
    return directory, chained, read_back, inventoried


# Each phase of a run with `--timings`, and the stages it times, in the order of its lines.
TIMED = {
    "glyph_chain": [
        "glyph_chain_read",
        "glyph_minting",
        "kern",
        "defect_gates",
        "glyph_facts",
        "emission",
        "compile_font",
        "glyph_chain_total",
        "glyph_chain",
    ],
    "font_intent": ["font_intent"],
    "readback": ["readback"],
    "kern_inventory": ["kern_inventory"],
}


def _counts(line: str) -> dict[str, str]:
    """The `name=value` words of a console line."""
    return dict(word.split("=", 1) for word in line.split(" ") if "=" in word)


def test_a_run_writes_what_its_parts_write_in_processes_of_their_own(build):
    """A run over the mini build passes every phase and writes every file; the summary it writes is the one it answers, its read-back passes, its lines are each phase's and each stage's in order with the warning for the records no window uses after the chain's, and the counts its lines give are those of the files it wrote. Then each part, run alone over the same inputs, writes the same files (`_alone`); the summary's glyph counts are the cells the chain mints, and the inventory line's counts are those `kern-inventory` answers, its sources' tied to the witnesses of the document."""
    (build.out / LEFTOVER).write_text("{}\n")
    done = build.run("--timings")
    answer = _answer(done)
    assert answer["format"] == "ams-after-tables/2"
    assert _phases(answer) == list(TIMED)
    assert build.files() == WRITTEN
    summary = (build.out / "pipeline_summary.json").read_text()
    assert json.loads(summary) == answer["summary"]
    assert list(answer["summary"]) == [
        "rules",
        "settled_cell_glyphs",
        "total_glyphs",
        "gsub_rule_count",
        "kern_facing_pairs",
        "kern_rules",
        "defect_errors",
        "defect_flags",
        "unused_records",
        "waiting_on_absent_family",
        "unmatched_allows",
        "notes",
        "variation_sequences",
        "font",
        "bold_font",
    ]
    held = answer["summary"]
    # The request holds no kern record, no variation sequence and no allow, so the one kern rule is the word space's (`set_word_space` in engine/build-blood/kern_stage.blood), and the fixture's letters dangle where the defect gates find errors and no flag.
    assert (held["kern_rules"], held["variation_sequences"], held["unmatched_allows"]) == (1, [], [])
    assert held["defect_errors"] and held["defect_flags"] == []
    assert held["settled_cell_glyphs"] <= held["total_glyphs"]
    # A record whose partners the mini build lacks waits on them: ·Day refuses a join after ·Way, and every partner named is a rune the spec does not hold.
    spec = json.loads((build.input / "spec.json").read_text())
    assert (
        "glyph_data/runes/qsDay.yaml:policy.refuse[0] (partners: qsWay)" in held["waiting_on_absent_family"]
    )
    for waiting in held["waiting_on_absent_family"]:
        partners = waiting.removesuffix(")").split(" (partners: ")[1].split(", ")
        assert not set(partners) & set(spec["runes"]), waiting
    configs = build.request["chain"]["configs"]
    assert held["notes"] == [
        f"gates ran over {held['settled_cell_glyphs']} glyphs and {len(configs)} configurations and the table for every combination of the stylistic sets; {len(held['defect_errors'])} errors, 0 flags, 0 blessed"
    ]
    assert (held["font"], held["bold_font"]) == (
        str(build.out / "Senior-Regular.otf"),
        str(build.out / "Senior-Bold.otf"),
    )
    read_back_summary = (build.out / "readback_summary.json").read_text()
    read = json.loads(read_back_summary)
    assert (read["pass"], read["font"], read["divergences"], read["divergence_count"]) == (
        True,
        held["font"],
        [],
        0,
    )
    lines = done.stderr.decode().splitlines()
    timed = [line for line in lines if line.startswith("[t] ")]
    warned = [line for line in lines if line.startswith("[warn] ")]
    assert [line for line in lines if line.startswith("[phase] ")] == [f"[phase] {phase}" for phase in TIMED]
    assert [line.split(" ")[1] for line in timed] == [stage for stages in TIMED.values() for stage in stages]
    assert len(lines) == len(TIMED) + len(timed) + len(warned)
    assert warned == [_unused_records(build).removesuffix("\n")]
    assert lines.index(warned[0]) == lines.index("[phase] font_intent") - 1
    by_stage = {line.split(" ")[1]: _counts(line) for line in timed}
    inventory = json.loads((build.out / INVENTORY).read_text())
    assert inventory["format"] == "ams-kern-inventory/1"
    assert inventory["stamp"]["tables"] == STAMP
    # The configurations the request reports, and the overlay of its labels.
    assert inventory["configs"] == [*configs, "ss10"]
    assert [rune["name"] for rune in inventory["runes"]] == list(spec["runes"])
    assert by_stage["glyph_chain"]["facing_pairs"] == str(held["kern_facing_pairs"])
    assert by_stage["glyph_chain"]["kern_rules"] == str(held["kern_rules"])
    assert (
        by_stage["kern_inventory"]["facing_pairs"]
        == str(len(inventory["pairs"]))
        == str(held["kern_facing_pairs"])
    )
    assert by_stage["kern_inventory"]["texts"] == str(len(inventory["texts"]))
    assert by_stage["readback"]["commit"] == build.request["commit"]
    assert by_stage["readback"]["settle_rules"] == str(held["rules"])
    # HarfBuzz sets every text of the inventory over the run's font where the inventory says.
    from engine.pipeline import kernel_io
    from engine.tools import check_inventory_exec

    copies = check_inventory_exec.letter_copies(kernel_io.read_spec(build.input / "spec.json"))
    assert (
        check_inventory_exec.check_positions(
            build.out / "Senior-Regular.otf",
            build.out / INVENTORY,
            copies,
            ["ss10"],
            texts=len(inventory["texts"]),
        )
        == []
    )

    directory, chained, read_back, inventoried = _alone(build)
    for name in CHAIN | {"kern.tsv", "kern-classes.json", "Senior.glyph-facts.json", INVENTORY}:
        assert (build.out / name).read_bytes() == (directory / name).read_bytes(), name
    context = chained["emission"]["context"]
    order = (directory / "emitted-order.tsv").read_text()
    line = {
        "format": "ams-shipped-order/1",
        "order": len(order.encode()),
        "contexts": [["every-set", len(context.encode())]],
    }
    head = json.dumps(line, separators=(",", ":")) + "\n"
    assert (build.out / ORDER).read_text() == head + order + context
    assert (read_back["summary"], read_back["coverage"]) == (read_back_summary, None)
    assert answer["summary"] == chained["summary"] | {
        "gsub_rule_count": chained["emission"]["gsub_rule_count"],
        "kern_rules": chained["emission"]["kern_rules"],
        "font": str(build.out / "Senior-Regular.otf"),
        "bold_font": str(build.out / "Senior-Bold.otf"),
    }
    # The summary's glyph counts are the chain's settled cells and every cell its groups mint once.
    minted = chained["glyphs"]
    assert held["settled_cell_glyphs"] == len(minted["cells"]) == len(inventory["glyphs"])
    assert held["total_glyphs"] == len(
        {
            json.dumps(item["cell"])
            for group in ("cells", "bare", "copies", "cosmetic", "variation", "dots")
            for item in minted[group]
        }
    )
    # The inventory line's counts are those `kern-inventory` answers over the same sources.
    state = inventoried
    assert (state["state"], state["file"]) == ("built", "changed")
    assert (state["pairs"], state["texts"]) == (len(inventory["pairs"]), len(inventory["texts"]))
    # Each facing pair has one witness, counted under the step of the search that found it: `manual` for a text of the Manual, `zwnj` for another text with a ZWNJ, and `letters` or `context` for the rest.
    witnesses = [inventory["texts"][pair["witness"]] for pair in inventory["pairs"]]
    assert sorted(state["sources"]) == ["context", "letters", "manual", "zwnj"]
    assert sum(state["sources"].values()) == state["pairs"]
    assert state["sources"]["manual"] == sum(text["manual"] for text in witnesses) > 0
    assert (
        state["sources"]["zwnj"] == sum(bool(text["zwnj"]) and not text["manual"] for text in witnesses) > 0
    )
    assert by_stage["kern_inventory"] == {
        "facing_pairs": str(state["pairs"]),
        "texts": str(state["texts"]),
        "settled": str(state["settled"]),
        **{source: str(count) for source, count in state["sources"].items()},
        "rss_gb": by_stage["kern_inventory"]["rss_gb"],
    }


def test_a_second_run_keeps_and_counts_what_the_first_wrote(build):
    counts = build.input / "counts.tsv"

    def outcomes() -> list[str]:
        found = [line.split("\t")[0] for line in counts.read_text().splitlines()]
        counts.write_text("")
        return found

    counts.write_text("")
    first = build.run(counts=counts)
    assert first.stderr.decode() == _unused_records(build)
    assert outcomes() == ["changed"] * 6
    kept = WRITTEN - {ORDER}
    before = {name: _signature(build.out / name) for name in kept}
    second = build.run("--timings", counts=counts)
    # The order is handed over again, and an inventory that is kept counts nothing.
    assert outcomes() == ["kept"] * 5
    assert {name: _signature(build.out / name) for name in kept} == before
    last = second.stderr.decode().splitlines()[-1]
    assert last.startswith("[t] kern_inventory ") and last.endswith("s kept=true")
    assert _summary(second) == _summary(first)


def test_a_run_with_no_order_and_no_inventory_writes_neither(build):
    build.request |= {"ship": None, "inventory": None, "commit": None}
    build.request["chain"]["emit"] |= {"answered": ["plan"], "context": False}
    done = build.run("--timings")
    assert _phases(_answer(done)) == ["glyph_chain", "font_intent", "readback"]
    assert build.files() == WRITTEN - {ORDER, INVENTORY}
    lines = done.stderr.decode().splitlines()
    read_back = next(line for line in lines if line.startswith("[t] readback "))
    assert "s settle_format2=" in read_back and "commit=" not in read_back


def test_a_kern_record_that_decides_nothing_is_named_unless_the_spec_is_narrowed(build):
    build.set_kern(
        _kern_record(None, 0, ["qsTea_qsOy", "qsOy"]),
        _kern_record(None, 1, ["qsTea_qsOy"]),
        _kern_record(None, 2, ["qsOy"]),
    )
    done = build.run()
    assert _summary(done)
    assert done.stderr.decode() == (
        _unused_records(build)
        + "[warn] another record decides every pair these kern records match, so they change nothing: glyph_data/runes/qsIt.yaml:kern[0]\n"
    )
    build.request["chain"]["kern"]["narrowed"] = True
    done = build.run()
    assert _summary(done)
    assert done.stderr.decode() == _unused_records(build)


# The kern inventory of a run.


def test_an_inventory_that_does_not_hold_is_written_anew(build):
    target = build.out / INVENTORY
    _summary(build.run())
    whole = target.read_text()

    def line() -> str:
        done = build.run("--timings")
        assert _summary(done)
        return done.stderr.decode().splitlines()[-1]

    emptied, broken = json.loads(whole), json.loads(whole)
    for name in ("pairs", "joined", "texts", "rune_pairs"):
        assert emptied[name]
        emptied[name] = []
    broken["texts"][0]["x"] = []
    for doctored in (emptied, broken):
        target.write_text(json.dumps(doctored) + "\n")
        before = target.stat().st_ino
        assert " facing_pairs=" in line()
        assert target.read_text() == whole and target.stat().st_ino != before
        assert line().endswith("s kept=true")

    stamps = [json.loads(whole)["stamp"]["manual"]]
    names, page = build.input / "retyped.yaml", build.input / "edited.html"
    names.write_text((FIXTURE / "glyph-names.yaml").read_text() + "# retyped\n")
    page.write_text((FIXTURE / "site" / "the-manual.html").read_text() + "<p></p>\n")
    inventory = build.request["inventory"]
    for edited, field, path in (
        (inventory, "glyph_names", names),
        (inventory["pages"][0], "path", page),
    ):
        edited[field] = str(path)
        assert " facing_pairs=" in line()
        moved = json.loads(target.read_text())["stamp"]["manual"]
        assert moved not in stamps
        stamps.append(moved)
        assert line().endswith("s kept=true")


def test_an_inventory_for_other_tables_is_not_parsed_and_a_damaged_one_is_written_anew(
    build,
):
    target = build.out / INVENTORY
    _summary(build.run())
    whole = target.read_text()
    held = f'"tables":"{STAMP}"'
    assert whole.count(held) == 1
    stale = whole.replace(held, '"tables":"other-tables"')
    target.write_text(stale.replace("{", '{"padding":[0' + ",0" * 4_000_000 + "],", 1))
    answer = _answer(build.run())
    resident = {phase["name"]: phase["resident"] for phase in answer["phases"]}
    # The padding takes twice this and more where it is parsed.
    assert resident["kern_inventory"] - resident["readback"] < 64_000_000
    assert target.read_text() == whole
    target.write_text(whole[: len(whole) // 2])
    _summary(build.run())
    assert target.read_text() == whole


def test_a_word_that_breaks_where_the_tables_hold_no_break_is_refused(build):
    """The Manual page holds one word, and the spec has ·May prefer its grounded loop before two more, which the tables do not hold, so the run is refused at the word."""
    page = build.input / "page.html"
    page.write_text("<p>&#xE670;&#xE665;&#xE665;&#xE665;</p>\n")
    build.request["inventory"]["pages"] = [{"name": "site/the-manual.html", "path": str(page)}]
    path = build.input / "spec.json"
    spec = json.loads(path.read_text())
    record = json.loads(json.dumps(spec["runes"]["qsUtter"]["policy"]["prefer"][0]))
    may = json.loads(json.dumps(record["when"]["right"]))
    record["when"]["self_entry"] = None
    record["when"]["right"]["then"] = may
    record |= {
        "cell": None,
        "stance": "grounded-loop",
        "provenance": ["glyph_data/runes/qsMay.yaml", "policy.prefer[0]"],
    }
    spec["runes"]["qsMay"]["policy"]["prefer"] = [record]
    path.write_text(json.dumps(spec))
    kind, message = _refused(_answer(build.run()))
    assert (kind, message) == (
        "KernInventoryError",
        "E670:E665:E665:E665 breaks between qsIt.sole and qsMay.grounded-loop.ex-y0 under default, which no facing pair holds",
    )


# What each refusal says and leaves.


def test_a_refusal_of_the_chain_s_inputs_writes_nothing(build):
    build.request["chain"]["inputs"] = "another-stamp"
    answer, stays = _refusing(build)
    kind, message = _refused(answer)
    assert kind == "GlyphChainError" and message.endswith(
        'the head is stamped "kern-inventory-cli" where the build is stamped "another-stamp"'
    )
    assert _phases(answer) == [] and build.files() == set() and stays

    build.request["chain"]["inputs"] = STAMP
    letters = build.input / "letters.yaml"
    letters.write_text(letters.read_text() + '---\n- glyphs:\n    b.prop:\n      bitmap: ["#"]\n')
    answer, stays = _refusing(build)
    assert _refused(answer) == (
        "GlyphChainError",
        f"{letters}: a document is not a mapping of glyphs, kern_groups, kerning, letters_with_marks, metadata",
    )
    assert build.files() == set() and stays


def test_a_refused_kern_stage_writes_nothing_and_shows_the_stages_before_it(build):
    build.set_kern(_kern_record("top"))
    done = build.run("--timings")
    answer = _answer(done)
    kind, message = _refused(answer)
    assert kind == "KernError" and message.startswith("E-KERN-UNMATCHED: ")
    assert list(answer["refused"]) == ["class", "message", "issues"]
    assert [": ".join(issue) for issue in answer["refused"]["issues"]] == [message]
    assert _phases(answer) == [] and build.files() == set()
    labels = [" ".join(line.split(" ")[:2]) for line in done.stderr.decode().splitlines()]
    assert labels == [
        "[phase] glyph_chain",
        "[t] glyph_chain_read",
        "[t] glyph_minting",
    ]

    build.set_kern()
    joins = build.input / "joins-every-set.tsv"
    rows = [line.split("\t") for line in joins.read_text().splitlines()]
    next(row for row in rows[2:] if row[2] != "break")[2] = "break"
    joins.write_text("".join("\t".join(row) + "\n" for row in rows))
    answer, stays = _refusing(build)
    kind, message = _refused(answer)
    assert kind == "KernInternalError" and "exactly when" in message
    assert list(answer["refused"]) == ["class", "message"]
    assert build.files() == set() and stays


def test_a_refused_emission_leaves_kern_tsv_alone(build):
    build.set_kern(_kern_record(None))
    (build.out / LEFTOVER).write_text("{}\n")
    done = build.run("--timings")
    answer = _answer(done)
    kind, message = _refused(answer)
    assert kind == "KernPlanError"
    assert message.startswith("qsTea.half") and "`selectable: true`" in message
    assert _phases(answer) == ["glyph_chain"]
    assert build.files() == {"kern.tsv", LEFTOVER}
    lines = done.stderr.decode().splitlines()
    assert lines[-1].startswith("[t] glyph_chain ") and " kern_rules=0 rss_gb=" in lines[-1]
    assert not any("compile_font" in line for line in lines)


def test_a_refused_compile_leaves_the_emission_s_file_kern_tsv_and_the_order(build):
    letters = build.input / "letters.yaml"
    letters.write_text(letters.read_text() + "  uniE000.prop:\n    base: A\n    top: undrawnaccent\n")
    answer, stays = _refusing(build)
    assert _refused(answer) == (
        "FontCompileError",
        "Composite glyph 'uniE000' references top accent 'undrawnaccent' which doesn't exist",
    )
    assert _phases(answer) == ["glyph_chain"]
    assert build.files() == {"behavior_classes.json", "kern.tsv", ORDER} and stays


def test_fonts_that_cannot_be_written_replace_neither(build):
    """Bold's directory takes no new file, which nothing before the write can tell: both fonts and every other file of an earlier run keep their bytes, no staged file stays beside Regular, and the leftover stays. The earlier order is gone, as it is once any run starts."""
    shelf = build.out / "bold"
    shelf.mkdir()
    bold = shelf / "Senior-Bold.otf"
    build.request["chain"]["compile"]["outputs"]["bold"] = str(bold)
    _summary(build.run())
    before = build.held()
    letters = build.input / "letters.yaml"
    redrawn = letters.read_text().replace('"###", "# #"]', '"# #", "###"]')
    assert redrawn != letters.read_text()
    letters.write_text(redrawn)
    (build.out / LEFTOVER).write_text("{}\n")
    shelf.chmod(0o555)
    try:
        answer = _answer(build.run("--timings"))
    finally:
        shelf.chmod(0o755)
    assert _refused(answer) == (
        "GlyphChainError",
        f"{bold}: Permission denied (os error 13)",
    )
    assert _phases(answer) == []
    del before[ORDER]
    assert build.held() == before | {LEFTOVER: b"{}\n"}

    _summary(build.run())
    after = build.held()
    assert after["Senior-Regular.otf"] != before["Senior-Regular.otf"]
    assert after["bold/Senior-Bold.otf"] != before["bold/Senior-Bold.otf"]


def test_a_refusal_of_the_intent_s_sources_leaves_the_chain_s_files(build):
    letters = build.input / "letters.yaml"
    letters.write_text(
        letters.read_text()
        + '  uniE000.alt.prop:\n    bitmap: ["#"]\n  uniE000.prop.alt:\n    bitmap: ["##"]\n'
    )
    answer, stays = _refusing(build)
    assert _refused(answer) == (
        "FontSourceError",
        "letters.yaml: glyph uniE000.alt.prop and letters.yaml: glyph uniE000.prop.alt both name uniE000.alt in the proportional fonts, of which the compile keeps only the later; rename one",
    )
    assert _phases(answer) == ["glyph_chain"]
    assert build.files() == CHAIN | {"kern.tsv", ORDER} and not stays


def test_a_refusal_of_the_inventory_leaves_everything_before_it(build):
    (build.input / "site" / "the-manual.html").write_text("<p>&#1;</p>\n")
    answer, stays = _refusing(build)
    assert _refused(answer) == (
        "KernInventoryRefusal",
        "site/the-manual.html:1: the numeric character reference &#1; names no character a Manual text holds: a control character, a surrogate, a noncharacter or a value past U+10FFFF",
    )
    assert _phases(answer) == ["glyph_chain", "font_intent", "readback"]
    assert build.files() == WRITTEN - {INVENTORY, "pipeline_summary.json"} and not stays


# Paths that are one file.


def _broken_rule(build: Build, expected: str, **streams: Any) -> None:
    """A run exits 1 with this one line and no answer, and every file under `in/` and `out/` keeps its bytes."""
    before = build.held(), build.files(), _inputs(build)
    done = build.run(**streams)
    said = build.masked(done.stderr)
    assert (done.returncode, done.stdout or b"") == (1, b""), said
    assert said == f"ams-build: {expected}\n"
    assert (build.held(), build.files(), _inputs(build)) == before


def _inputs(build: Build) -> dict[str, bytes]:
    return {
        str(path.relative_to(build.input)): path.read_bytes()
        for path in sorted(build.input.rglob("*"))
        if path.is_file() and path.name != "request.json"
    }


def test_two_spellings_of_one_output_are_refused_before_anything_is_written(build):
    build.request["outputs"]["pipeline_summary"] = f"{build.out}/./Senior-Regular.otf"
    _broken_rule(
        build,
        "outputs.pipeline_summary names the file chain.compile.outputs.regular names: <scratch>/out/./Senior-Regular.otf and <scratch>/out/Senior-Regular.otf are one file",
    )


def test_an_output_reached_through_a_linked_directory_is_refused(build):
    (build.directory / "linked").symlink_to(build.out)
    build.request["outputs"]["kern_classes"] = f"{build.directory}/linked/kern.tsv"
    refusal = "outputs.kern_classes names the file outputs.kern_tsv names: <scratch>/linked/kern.tsv and <scratch>/out/kern.tsv are one file"
    _broken_rule(build, refusal)
    assert build.files() == set()
    (build.out / "kern.tsv").write_text("held\n")
    _broken_rule(build, refusal)
    assert build.files() == {"kern.tsv"}


@pytest.mark.parametrize(
    ("field", "path", "expected"),
    [
        (
            "ship",
            "letters.yaml",
            "ship names a file the run reads, chain.compile.glyph_files[0]: <scratch>/in/letters.yaml and <scratch>/in/letters.yaml are one file",
        ),
        (
            "kern_tsv",
            "joins-every-set.tsv",
            "outputs.kern_tsv names a file the run reads, chain.table.joins: <scratch>/in/joins-every-set.tsv and <scratch>/in/joins-every-set.tsv are one file",
        ),
        (
            "glyph_facts",
            "./spec.json",
            "outputs.glyph_facts names a file the run reads, the spec: <scratch>/in/./spec.json and <scratch>/in/spec.json are one file",
        ),
    ],
)
def test_an_output_that_is_an_input_is_refused_with_the_input_untouched(build, field, path, expected):
    """A `ship` that is a glyph file would be deleted as a stale order."""
    fields = build.request if field == "ship" else build.request["outputs"]
    fields[field] = f"{build.input}/{path}"
    _broken_rule(build, expected)
    assert build.files() == set()


def _set(*keys: str | int, to: str) -> Callable[[Build], None]:
    """An edit that names a path under the run's folder in one field of the request."""

    def edit(build: Build) -> None:
        held: Any = build.request
        for key in keys[:-1]:
            held = held[key]
        held[keys[-1]] = f"{build.directory}/{to}"

    return edit


def _write(path: str, text: str) -> Callable[[Build], object]:
    return lambda build: (build.directory / path).write_text(text)


def _both(*edits: Callable[[Build], object]) -> Callable[[Build], None]:
    def edit(build: Build) -> None:
        for one in edits:
            one(build)

    return edit


PAGE = ("inventory", "pages", 0, "path")
STAGED = f"out/{INVENTORY}.partial"
STAGED_FONT = "out/.Senior-Bold.otf.ams-build-7-1.tmp"


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (
            _set("outputs", "kern_classes", to=STAGED),
            f"outputs.kern_classes names the file inventory.target is staged at: <scratch>/{STAGED} and <scratch>/{STAGED} are one file",
        ),
        # The two spellings differ in case alone, which a case-insensitive volume holds as one file and the rule takes for one everywhere.
        (
            _set("outputs", "kern_tsv", to="out/./Shipped-order.bin.partial"),
            "outputs.kern_tsv names the file ship is staged at: <scratch>/out/./Shipped-order.bin.partial and <scratch>/out/shipped-order.bin.partial are one file",
        ),
        (
            _both(_write(STAGED, "<p>It</p>\n"), _set(*PAGE, to=STAGED)),
            f"inventory.pages[0].path names the file inventory.target is staged at: <scratch>/{STAGED} and <scratch>/{STAGED} are one file",
        ),
        (
            _set("outputs", "glyph_facts", to=STAGED_FONT),
            f"outputs.glyph_facts names <scratch>/{STAGED_FONT}, a name the compile stages its files under in that directory",
        ),
        (
            _both(_write(STAGED_FONT, "<p>It</p>\n"), _set(*PAGE, to=STAGED_FONT)),
            f"inventory.pages[0].path names <scratch>/{STAGED_FONT}, a name the compile stages its files under in that directory",
        ),
        (
            _both(
                _write(STAGED, "torn"),
                lambda build: os.link(build.out / f"{INVENTORY}.partial", build.out / f"{ORDER}.partial"),
            ),
            "inventory.target and ship are staged at one file",
        ),
    ],
    ids=[
        "inventory",
        "order",
        "input",
        "compile",
        "input-at-compile",
        "one-staging-file",
    ],
)
def test_a_path_at_a_staging_file_is_refused(build, edit, expected):
    edit(build)
    _broken_rule(build, expected)


STAGED_FILES = [
    ("chain.compile.outputs.regular", "Senior-Regular.otf"),
    ("chain.compile.outputs.bold", "Senior-Bold.otf"),
]


@pytest.mark.parametrize("link", ["ln -s", "ln"], ids=["symbolic", "hard"])
@pytest.mark.parametrize("place", range(len(STAGED_FILES)))
def test_a_link_at_a_staging_name_of_the_compile_is_refused(build, place, link):
    field, name = STAGED_FILES[place]
    held = build.input / "held"
    held.write_text("held\n")
    done = build.run_after(f"{link} ../in/held .{name}.ams-build-$$-{place}.tmp")
    assert held.read_text() == "held\n"
    assert (done.returncode, done.stdout) == (1, b"")
    (staged,) = build.files()
    assert build.masked(done.stderr) == (
        f"ams-build: {field} is staged at <scratch>/out/{staged}, where a link or something other than a regular file stands, which the compile would write through\n"
    )


def test_a_plain_file_at_a_staging_name_of_the_compile_is_written_over(build):
    """A stopped run whose process id the system gives out again leaves one."""
    _summary(build.run_after("echo torn > .Senior-Regular.otf.ams-build-$$-0.tmp"))
    assert build.files() == WRITTEN


def test_a_name_to_be_made_that_is_not_ascii_is_refused(build):
    """Two outputs whose names are the composed and decomposed spellings of one name are one file on APFS. A file that is there is told by its inode."""
    build.request["outputs"]["kern_classes"] = str(build.out / "class\u00e9s.json")
    build.request["outputs"]["glyph_facts"] = str(build.out / "classe\u0301s.json")
    _broken_rule(
        build,
        "outputs.kern_classes names <scratch>/out/class\u00e9s.json, where nothing stands and whose name is not ASCII, so another spelling of it could not be told from it",
    )
    other = _twin(build, "standing")
    classes = other.out / "class\u00e9s.json"
    classes.write_text("held\n")
    other.request["outputs"]["kern_classes"] = str(classes)
    _summary(other.run())
    assert classes.read_text() != "held\n"


def test_a_link_at_the_inventory_s_staging_path_is_not_written_through(build):
    page = build.input / "page.html"
    page.write_text("<p>held</p>\n")
    build.request["inventory"]["pages"][0]["path"] = str(page)
    (build.out / f"{INVENTORY}.partial").symlink_to(page)
    _summary(build.run())
    assert page.read_text() == "<p>held</p>\n"
    assert (build.out / INVENTORY).is_file() and not (build.out / INVENTORY).is_symlink()
    assert build.files() == WRITTEN


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        (
            "out/pipeline_summary.json",
            "AMS_OUTPUT_COUNTS names the file outputs.pipeline_summary names: <scratch>/out/pipeline_summary.json and <scratch>/out/pipeline_summary.json are one file",
        ),
        (
            "in/./names.yaml",
            "AMS_OUTPUT_COUNTS names a file the run reads, chain.compile.glyph_names: <scratch>/in/./names.yaml and <scratch>/in/names.yaml are one file",
        ),
        (
            STAGED,
            f"AMS_OUTPUT_COUNTS names the file inventory.target is staged at: <scratch>/{STAGED} and <scratch>/{STAGED} are one file",
        ),
    ],
)
def test_a_counts_file_that_is_a_file_of_the_run_is_refused(build, counts, expected):
    """Every write appends to the counts file."""
    _broken_rule(build, expected, counts=f"{build.directory}/{counts}")


def test_a_counts_file_in_no_directory_is_passed_over(build):
    done = build.run(counts=build.directory / "gone" / "counts.tsv")
    assert done.stderr.decode() == _unused_records(build)
    _summary(done)
    assert not (build.directory / "gone").exists() and build.files() == WRITTEN


def test_a_link_that_a_run_could_fill_is_refused(build):
    page = build.input / "page.html"
    page.symlink_to(build.out / "kern-classes.json")
    build.request["inventory"]["pages"][1]["path"] = str(page)
    _broken_rule(
        build,
        "inventory.pages[1].path names <scratch>/in/page.html, a symbolic link to no file, which could become a link to one the run writes",
    )
    assert page.is_symlink()

    other = _twin(build, "summary")
    (other.out / "pipeline_summary.json").symlink_to(other.input / "gone")
    _broken_rule(
        other,
        "outputs.pipeline_summary names <scratch>/out/pipeline_summary.json, a symbolic link to no file, which could become a link to one the run writes",
    )
    assert not (other.input / "gone").exists()


def test_an_order_that_is_a_link_is_refused_and_a_page_that_is_not_there_is_not(build):
    held = build.input / "held"
    held.write_text("held\n")
    order = build.out / ORDER
    order.symlink_to(held)
    _broken_rule(
        build,
        "ship names <scratch>/out/shipped-order.bin, a symbolic link, where it names the file or the pipe itself",
    )
    assert order.is_symlink()
    order.unlink()
    build.request["inventory"]["pages"][1]["path"] = str(build.input / "no-page.html")
    _summary(build.run())


def test_a_path_in_a_directory_that_is_not_there_is_refused(build):
    build.request["inventory"]["target"] = f"{build.out}/new/k.json"
    build.request["outputs"]["pipeline_summary"] = f"{build.out}/new/./k.json"
    _broken_rule(
        build,
        "outputs.pipeline_summary names <scratch>/out/new/./k.json, whose directory does not exist",
    )
    assert build.files() == set()
    other = _twin(build, "leftover")
    other.request["leftover"] = f"{other.out}/gone/leftover.json"
    _summary(other.run())


# The run's own streams, and the shipped order at a descriptor or a pipe.


@pytest.mark.parametrize(
    ("path", "stream"),
    [("/dev/fd/1", "stdout"), ("/dev/stdout", "stdout"), ("/dev/fd/2", "stderr")],
)
def test_an_order_at_one_of_the_run_s_own_streams_is_refused(build, path, stream):
    build.request["ship"] = path
    _broken_rule(build, f"ship names the run's own {stream}: {path}")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "pipeline_summary.json",
            "outputs.pipeline_summary names the run's own stdout: <scratch>/out/pipeline_summary.json",
        ),
        (
            f"{INVENTORY}.partial",
            f"inventory.target is staged at the run's own stdout: <scratch>/out/{INVENTORY}.partial",
        ),
    ],
)
def test_an_output_or_a_staging_path_that_stdout_goes_to_is_refused(build, name, expected):
    with (build.out / name).open("wb") as stream:
        _broken_rule(build, expected, stdout=stream)


def test_a_counts_file_at_stderr_is_refused(build):
    _broken_rule(
        build,
        "AMS_OUTPUT_COUNTS names the run's own stderr: /dev/stderr",
        counts="/dev/stderr",
    )


@pytest.mark.parametrize(
    ("made", "field"),
    [
        (f"exec 2> {ORDER}.partial", "ship"),
        ("exec 2> .Senior-Bold.otf.ams-build-$$-1.tmp", "chain.compile.outputs.bold"),
    ],
    ids=["order", "font"],
)
def test_a_staging_path_that_stderr_goes_to_is_refused(build, made, field):
    done = build.run_after(made)
    assert (done.returncode, done.stdout) == (1, b"")
    (staged,) = build.files()
    said = build.masked((build.out / staged).read_bytes())
    assert said == f"ams-build: {field} is staged at the run's own stderr: <scratch>/out/{staged}\n"


@pytest.fixture
def held_open(build) -> Iterator[tuple[Path, Any]]:
    """A file under `in/`, and itself open for reading and writing."""
    path = build.input / "held"
    path.write_text("held\n")
    with path.open("r+b") as stream:
        yield path, stream


def test_an_order_at_a_descriptor_open_on_an_input_is_refused(build, held_open):
    path, stream = held_open
    build.request["ship"] = "/dev/fd/0"
    build.request["inventory"]["pages"][0]["path"] = str(path)
    _broken_rule(
        build,
        "ship names a file the run reads, inventory.pages[0].path: /dev/fd/0 and <scratch>/in/held are one file",
        stdin=stream,
    )


def test_an_order_s_descriptor_is_written_and_never_removed(build, held_open):
    path, stream = held_open
    build.request["ship"] = "/dev/fd/0"
    build.set_kern(_kern_record("top"))
    done = build.run(stdin=stream)
    assert done.stderr == b""
    assert _refused(_answer(done))[0] == "KernError"
    assert path.read_text() == "held\n"
    build.set_kern()
    _summary(build.run(stdin=stream))
    assert path.read_text().startswith('{"format":"ams-shipped-order/1","order":')


def test_an_order_goes_into_a_named_pipe(build):
    """A pipe is written as it stands, not staged and renamed over."""
    pipe = build.out / ORDER
    os.mkfifo(pipe)
    # Open for writing too, so that neither the open nor the last read waits on the run.
    descriptor = os.open(pipe, os.O_RDWR)
    taken: list[tuple[bytes, bytes]] = []

    def take() -> None:
        with os.fdopen(descriptor, "rb") as reader:
            line = reader.readline()
            head = json.loads(line)
            taken.append(
                (
                    line,
                    reader.read(head["order"] + sum(size for _, size in head["contexts"])),
                )
            )

    reader = threading.Thread(target=take, daemon=True)
    reader.start()
    _summary(build.run())
    reader.join(TIMEOUT)
    ((line, order),) = taken
    assert line.startswith(b'{"format":"ams-shipped-order/1","order":') and order
    assert pipe.is_fifo()


def test_a_stale_order_does_not_outlive_a_run_that_hands_none_over(build):
    order = build.out / ORDER
    order.write_text("an earlier run's order\n")
    build.set_kern(_kern_record("top"))
    assert _refused(_answer(build.run()))[0] == "KernError"
    assert build.files() == set()
    build.set_kern()
    order.write_text("an earlier run's order\n")
    _summary(build.run())
    assert order.read_text().startswith('{"format":"ams-shipped-order/1","order":')


# Requests and command lines that are refused.


def _drop(*names: str) -> Callable[[dict[str, Any]], None]:
    def edit(request: dict[str, Any]) -> None:
        for name in names:
            del request["chain"][name]

    return edit


def _no_compile(request: dict[str, Any]) -> None:
    request["chain"]["emit"]["midword"] = ["a"]
    del request["chain"]["compile"]


SHIPPING = "chain.emit answers the shipped order and its context exactly when `ship` names where they go"


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (
            lambda request: request.update(format="ams-after-tables-request/0"),
            'not an ams-after-tables-request/2 request: its format is "ams-after-tables-request/0"',
        ),
        (lambda request: request.update(extra=None), "the request holds the fields"),
        (lambda request: request["chain"].update(inputs=""), "chain: inputs is empty"),
        (
            lambda request: request["chain"].update(answered=["kern_tsv"]),
            "chain names a glyph chain file to write or answer",
        ),
        (_no_compile, "chain asks for no compile"),
        (_drop("compile", "emit"), "chain asks for no emission"),
        (
            lambda request: request["chain"]["emit"].update(answered=["emitted_order"]),
            "chain.emit.answered does not list plan",
        ),
        (lambda request: request.update(ship=None), SHIPPING),
        (lambda request: request["chain"]["emit"].update(context=False), SHIPPING),
        (
            lambda request: request["chain"]["compile"]["outputs"].update(bold=None),
            "chain.compile.outputs.bold is null",
        ),
        (
            lambda request: request["outputs"].update(kern_tsv=None),
            "outputs.kern_tsv is null, not a string",
        ),
        (
            lambda request: request["outputs"].update(
                kern_classes=request["chain"]["compile"]["outputs"]["bold"]
            ),
            "outputs.kern_classes names the path chain.compile.outputs.bold names",
        ),
        (
            lambda request: request.update(ship=request["outputs"]["pipeline_summary"]),
            "ship names the path outputs.pipeline_summary names",
        ),
        (
            lambda request: request.update(inventory={"pages": [], "target": "t"}),
            "inventory holds the fields",
        ),
    ],
)
def test_a_refused_request_exits_1_with_its_message(build, edit, expected):
    edit(build.request)
    done = build.run()
    said = done.stderr.decode()
    assert (done.returncode, done.stdout) == (1, b""), said
    assert said.startswith("ams-build: ") and expected in said and said.count("\n") == 1
    assert build.files() == set()


def test_a_request_with_a_key_twice_is_refused(build):
    path = build.input / "twice.json"
    path.write_text('{"format":1,"format":2}')
    done = _run(["after-tables", build.input / "spec.json", path])
    assert (done.returncode, done.stdout) == (1, b"")
    assert 'an object holds "format" twice' in done.stderr.decode()


@pytest.mark.parametrize(
    ("arguments", "named"),
    [
        ([], ""),
        (["spec.json"], ""),
        (["a", "b", "c"], ""),
        (
            ["a", "b", "--settle-answers=x"],
            "ams-build: unknown flag --settle-answers=x\n",
        ),
        (["a", "b", "--help"], "ams-build: unknown flag --help\n"),
    ],
)
def test_a_usage_mistake_exits_2(arguments, named):
    done = _run(["after-tables", *arguments])
    assert (done.returncode, done.stdout) == (2, b"")
    assert done.stderr.decode().startswith(named) and done.stderr.decode().endswith(USAGE_LINE)
