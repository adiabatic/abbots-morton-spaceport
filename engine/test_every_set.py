"""The table `every-set` over fourteen of the font's letters, among them all three a stylistic set redraws, held to the table each of the sixteen combinations of the sets builds alone. `build-tables` files the one table, `build-tables --alone=` each combination's own, which no build makes, and `replay-emitted` walks each combination's own window rows over the one table's rules in the order a font ships them."""

import itertools
import json
import subprocess

import pytest

from engine.fixtures import spec_dumps, table_readings
from engine.pipeline import kernel_exec, spec_load, table
from engine.test_emission import combination_context_of
from engine.tools import ams_program

RUNES = (
    "qsTea",
    "qsIt",
    "qsOwe",
    "qsDay",
    "qsDay_qsUtter",
    "qsOut",
    "qsOut_qsTea",
    "qsFee",
    "qsMay",
    "qsUtter",
    "qsOy",
    "qsTea_qsOy",
    "qsAh",
    "qsNo",
)
SETS = ("ss03", "ss04", "ss05", "ss07")
COMBINATIONS = [
    "+".join(name for bit, name in enumerate(SETS) if chosen >> bit & 1) or "default"
    for chosen in range(1 << len(SETS))
]
TOKEN = table.TABLE
STAMP = "every-set-test"
HEADER = "# settlement table, config emitted\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n"


@pytest.fixture(scope="module")
def spec():
    whole = spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )
    return spec_load.narrowed(whole, RUNES)


def build_tables(spec, out_dir, *more) -> list[dict]:
    """The answer lines of one `build-tables` run into `out_dir`."""
    ams_program.ensure_built()
    finished = subprocess.run(
        [
            *ams_program.command("kernel"),
            "build-tables",
            str(kernel_exec._spec_dump(spec)),
            str(out_dir),
            f"--inputs={STAMP}",
            "--threads=2",
            *more,
        ],
        capture_output=True,
        text=True,
        timeout=ams_program.TIMEOUT,
    )
    assert finished.returncode == 0, finished.stderr
    return [json.loads(line) for line in finished.stdout.splitlines()]


@pytest.fixture(scope="module")
def built(spec, build_once):
    """The one table, built once a run (`build_once`)."""

    def make(out_dir):
        (answer,) = build_tables(spec, out_dir)
        assert "config" not in answer

    return build_once("every-set-built", make)


@pytest.fixture(scope="module")
def alone(spec, build_once):
    """Each combination's own table, built alone (`--alone=`) once a run (`build_once`)."""

    def make(out_dir):
        answers = build_tables(spec, out_dir, f"--alone={','.join(COMBINATIONS)}")
        assert [answer["config"] for answer in answers] == COMBINATIONS

    return build_once("every-set-alone", make)


def head_of(out_dir, config) -> dict:
    with (out_dir / f"windows-{config}.tsv").open() as rows:
        return json.loads(rows.readline().split("\t", 1)[1])


def decision_of(out_dir, config) -> table.DecisionTable:
    with (out_dir / f"windows-{config}.tsv").open() as rows:
        return table.read_windows(rows, windows=False)[1]


def joins_of(out_dir, config) -> table.JoinTable:
    return table.read_join_tsv(out_dir / f"joins-{config}.tsv")


def plain(rows) -> list[tuple[str, str, str, int]]:
    """Join rows without their masks."""
    return [(row.left, row.right, row.junction, row.extension) for row in rows]


def combination_context(spec, out_dir, config) -> str:
    """How the labels of one combination's own rows, built alone under `out_dir`, read in the text the font shapes under it (`combination_context_of`)."""
    return combination_context_of(spec, config, dict(head_of(out_dir, config)["deep_classes"]))


def _early(label: str) -> bool:
    """Whether a label is one the emitter ships a rule early for when the rule's lookahead names it: a letter's marker copy, its locked copy, or the ZWNJ."""
    copy, _, stance = label.partition(".")
    return label == "uni200C" or ("@" in copy and stance in ("", "noentry"))


def _bucket(cells: list[str]) -> int:
    """The bucket the emitter ships a rule in (`SpelledRule.bucket` in engine/build-blood/emit_gsub.blood): two for no backtrack, and one for no marker copy, locked copy or ZWNJ in the lookahead."""
    lookahead = [label for slot in cells[2:6] if slot != "-" for label in slot.split()]
    return (2 if cells[1] == "-" else 0) + (0 if any(map(_early, lookahead)) else 1)


def shipped_rows(out_dir) -> list[list[str]]:
    """The table's rules in the order a font ships them (`shipped_order` in engine/build-blood/emit_gsub.blood): by family, the input glyph's name up to its first dot, and then by input glyph, each in the place a rule first names it, then by bucket (`_bucket`), in table order inside one. A rule that spells the same row as an earlier one, which the emitter merges into it, keeps its own place here; the spelled walks never reach it past the earlier one."""
    lines = (out_dir / f"settlement-{TOKEN}.tsv").read_text().splitlines()[2:]
    families: dict[str, int] = {}
    inputs: dict[str, tuple[int, int]] = {}
    keyed = []
    for number, line in enumerate(lines):
        cells = line.split("\t")
        glyph = cells[0].replace("@", ".")
        if glyph not in inputs:
            family = families.setdefault(glyph.partition(".")[0], len(families))
            inputs[glyph] = (family, len(inputs))
        keyed.append(((*inputs[glyph], _bucket(cells), number), cells))
    return [cells for _key, cells in sorted(keyed, key=lambda entry: entry[0])]


def walk(out_dir, config, tmp_path, rows, context) -> subprocess.CompletedProcess:
    """The shipped-order walk of `config`'s window rows under `out_dir` over `rows`, the one table's rules in a shipped order. The walk reads the rows' own settlement table only to name its rule in a disagreement."""
    order = tmp_path / "order.tsv"
    order.write_text(HEADER + "".join("\t".join([*cells[:7], "-", TOKEN]) + "\n" for cells in rows))
    renames = tmp_path / "context.tsv"
    renames.write_text(context)
    return subprocess.run(
        [
            *ams_program.command("kernel"),
            "replay-emitted",
            str(out_dir / f"windows-{config}.tsv"),
            f"--table={out_dir / f'settlement-{config}.tsv'}",
            f"--order={order}",
            f"--order-rules={len(rows)}",
            f"--context={renames}",
        ],
        capture_output=True,
        text=True,
        timeout=ams_program.TIMEOUT,
    )


def spelled(rows) -> list[list[str]]:
    """The rules with each letter's copy spelled as its glyph is."""
    return [[cell.replace("@", ".") for cell in cells[:7]] for cells in rows]


def test_the_joins_each_combination_reaches_are_its_own_table_s(built, alone):
    """The join rows whose `under` holds a combination's bit are, row for row and in order, the join table that combination builds alone, and every row of the one table is reached under some combination."""
    joins = joins_of(built, TOKEN)
    assert sorted(joins.sets) == list(SETS)
    reached = set()
    for config in COMBINATIONS:
        own = joins_of(alone, config)
        assert own.sets == () and all(row.under == 1 for row in own.rows)
        under = table_readings.joins_under(joins, config)
        assert plain(under) == plain(own.rows), config
        reached.update(plain(under))
    assert reached == set(plain(joins.rows))


def test_the_cells_beside_a_boundary_under_each_combination_are_its_own_table_s(built, alone):
    """Each beside list's cells whose mask holds a combination's bit are that combination's own list, and the one table's cells and cited records are those of all sixteen together."""
    decision = decision_of(built, TOKEN)
    head = head_of(built, TOKEN)
    combinations = decision.combinations
    assert sorted(combinations.sets) == list(SETS)
    cells: set = set()
    cited: set[str] = set()
    for config in COMBINATIONS:
        own = decision_of(alone, config)
        bit = 1 << combinations.number(config)
        for key in table.BESIDE_KEYS:
            listed, masks = head[key], combinations.beside[key]
            assert len(masks) == len(listed) and all(masks)
            assert {label for label, mask in zip(listed, masks, strict=True) if mask & bit} == set(
                getattr(own, key) or ()
            ), (config, key)
        cells |= own.reachable_cells()
        cited |= own.cited_provenance
    assert decision.reachable_cells() == cells
    assert decision.cited_provenance == cited


def test_the_one_table_answers_every_row_of_every_combination(spec, built, alone, tmp_path):
    """Each combination's own window rows reach their outcomes over the one table's rules in the order a font ships them. Under each combination a letter's own sets pick its copy, so the combination's rows are walked with ·Tea read as `qsTea.ss05` under ss05 and with every other copy left out, as the font's marker lookups leave it out of the text."""
    rows = spelled(shipped_rows(built))
    for config in COMBINATIONS:
        context = combination_context(spec, alone, config)
        walked = walk(alone, config, tmp_path, rows, context)
        assert walked.returncode == 0, f"{config}: {walked.stderr[:2000]}"
        assert json.loads(walked.stdout)["rows"] > 0


def test_the_one_table_answers_its_own_rows(built, tmp_path):
    """Its windows name the copies of every combination, and the shipped order gives each window the outcome the table gives it."""
    classes = head_of(built, TOKEN)["deep_classes"]
    context = "".join(f"class\t{token}\t{' '.join(members)}\n" for token, members in classes)
    walked = walk(built, TOKEN, tmp_path, shipped_rows(built), context)
    assert walked.returncode == 0, walked.stderr[:2000]


def disagreeing(names) -> bool:
    """Whether the letters `names` give disagree on a set, so that no text holds them together."""
    own = {"qsTea": {"ss03", "ss05"}, "qsIt": {"ss04"}, "qsOwe": {"ss07"}}
    states: dict[str, set[bool]] = {}
    for name in names:
        letter, _, on = name.partition("@")
        for feature in own.get(letter, ()):
            states.setdefault(feature, set()).add(feature in on.split("_"))
    return any(len(held) > 1 for held in states.values())


def test_no_window_and_no_certificate_mixes_the_sets(built, alone):
    """The table holds no window and no certificate whose letters disagree on a set, and says how many windows were left out because records conflict in them, which a table built alone does not."""
    head = head_of(built, TOKEN)
    assert head["passed_over"] == 0
    assert "passed_over" not in head_of(alone, "ss05")
    assert not any(map(disagreeing, head["certificates"]))
    classes = dict(head["deep_classes"])
    windows = 0
    with (built / f"windows-{TOKEN}.tsv").open() as rows:
        for line in itertools.islice(rows, 2, None):
            cells = line.rstrip("\n").split("\t")
            slots = [[cells[0].split(".")[0]], *(classes.get(cell, [cell]) for cell in cells[2:6])]
            windows += 1
            assert not any(map(disagreeing, itertools.product(*slots))), line
    assert windows > 0


def test_a_table_short_of_the_rules_for_one_copy_is_caught(spec, built, alone, tmp_path):
    """Without the rules whose input is ·Tea's copy for ss05, the walk of ss05's own rows disagrees and the one of `default`'s does not."""
    rows = [cells for cells in spelled(shipped_rows(built)) if not cells[0].startswith("qsTea.ss05")]
    for config, agrees in (("default", True), ("ss05", False)):
        context = combination_context(spec, alone, config)
        walked = walk(alone, config, tmp_path, rows, context)
        assert (walked.returncode == 0) is agrees, f"{config}: {walked.stderr[:2000]}"


NAMED = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
UNNAMED = [config for config in COMBINATIONS if config not in NAMED]


def replay(spec, tables, configs, *more) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            *ams_program.command("kernel"),
            "replay-strings",
            str(kernel_exec._spec_dump(spec)),
            str(tables),
            f"--configs={','.join(configs)}",
            "--max-length=4",
            "--threads=2",
            *more,
        ],
        capture_output=True,
        text=True,
        timeout=ams_program.TIMEOUT,
    )


def texts_naming_each(symbols: int, groups: list[set[int]], max_length: int) -> int:
    """How many texts of up to `max_length` symbols hold a symbol of each group, by inclusion and exclusion over the groups a text leaves out."""
    return sum(
        (-1) ** size * (symbols - len(set[int]().union(*left_out))) ** length
        for length in range(1, max_length + 1)
        for size in range(len(groups) + 1)
        for left_out in itertools.combinations(groups, size)
    )


def test_the_original_spec_agrees_with_the_one_table_under_every_combination(spec, built):
    """Each combination's texts settle over the rune files as written, and the one table gives every letter the same cell."""
    walked = replay(spec, built, COMBINATIONS)
    assert walked.returncode == 0, walked.stderr[:2000]
    answers = {answer["config"]: answer for answer in map(json.loads, walked.stdout.splitlines())}
    assert list(answers) == COMBINATIONS
    assert all(answer["texts"] > 0 and answer["windows"] > 0 for answer in answers.values())
    assert answers["ss03+ss04+ss07"]["texts"] < answers["ss03+ss04"]["texts"] < answers["default"]["texts"]


def test_a_combination_answers_which_letters_its_texts_had_to_name(spec, built):
    """The letters come from the unlock rows of the rune files and their places from the letters' code points, and with both the count of texts follows. A family is one group more, and a ligature is named by its letters."""
    letters = {"ss03": "qsTea", "ss04": "qsIt", "ss05": "qsTea", "ss07": "qsOwe"}
    alphabet = spec_dumps.spec_alphabet(spec)
    place = {name: alphabet.index(chr(rune.codepoint)) for name, rune in spec.runes.items() if rune.codepoint}
    walked = replay(spec, built, UNNAMED, "--answer-groups", "--families=qsDay_qsUtter,qsNo")
    assert walked.returncode == 0, walked.stderr[:2000]
    for answer in map(json.loads, walked.stdout.splitlines()):
        *sets, family = answer["groups"]
        named = list(dict.fromkeys(letters[name] for name in answer["config"].split("+")))
        assert sets == [{"families": [name], "positions": [place[name]]} for name in named]
        assert family["families"] == ["qsDay_qsUtter", "qsNo"]
        assert family["positions"] == sorted(place[name] for name in ("qsDay", "qsUtter", "qsNo"))
        assert answer["symbols"] == len(alphabet)
        groups = [set(group["positions"]) for group in answer["groups"]]
        assert answer["texts"] == texts_naming_each(len(alphabet), groups, 4)
        assert answer["texts"] + answer["skipped"] == texts_naming_each(len(alphabet), [], 4)


def test_a_rule_only_a_combination_needs_is_found_missing(spec, built, tmp_path):
    """·Owe's rule before ·Fee and ·Tea's copy for ss03 is the only one that lets ss07 and ss03 act together, so a replay of the named combinations does not miss it and one of the others does."""
    lines = (built / f"settlement-{TOKEN}.tsv").read_text().splitlines(keepends=True)
    needed = [
        line
        for line in lines[2:]
        if (cells := line.split("\t"))[0] == "qsOwe@ss07"
        and cells[2] == "qsFee"
        and "qsTea@ss03" in cells[3].split(" ")
    ]
    assert needed
    (tmp_path / f"settlement-{TOKEN}.tsv").write_text("".join(line for line in lines if line not in needed))
    assert replay(spec, tmp_path, NAMED).returncode == 0
    walked = replay(spec, tmp_path, UNNAMED)
    assert walked.returncode == 3
    assert "replay disagreement" in walked.stderr
    assert "@" not in walked.stderr


def test_every_rule_of_the_one_table_fires_on_its_certificate(spec, built, tmp_path):
    """The certificates are settled over the spec derived from the rune files, and each is a text whose copies agree on every set."""
    certificates = head_of(built, TOKEN)["certificates"]
    listed = tmp_path / "certificates.tsv"
    listed.write_text("".join("\t".join(tokens) + "\n" for tokens in certificates))
    checked = subprocess.run(
        [
            *ams_program.command("kernel"),
            "witness-rules",
            str(kernel_exec._spec_dump(spec)),
            str(built),
            f"--certificates={listed}",
        ],
        capture_output=True,
        text=True,
        timeout=ams_program.TIMEOUT,
    )
    assert checked.returncode == 0, checked.stderr[:2000]
    (answer,) = map(json.loads, checked.stdout.splitlines())
    assert "config" not in answer
    assert answer["failures"] == []
    assert answer["witnessed"] == answer["rules"] == len(certificates)
