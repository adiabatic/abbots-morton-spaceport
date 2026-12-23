"""The table `every-set` over fourteen of the font's letters, among them all three a stylistic set redraws. `build-tables --every-set` files it beside one table for each of the sixteen combinations of the sets, and `replay-emitted` walks each combination's window rows over its rules in the order a font ships them."""

import itertools
import json
import subprocess
from types import SimpleNamespace

import pytest

from engine.pipeline import fixtures, kernel_exec, labels, spec_load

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
TOKEN = "every-set"
STAMP = "every-set-test"
HEADER = "# settlement table, config emitted\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n"


@pytest.fixture(scope="module")
def spec():
    whole = spec_load.load_spec(
        spec_load.DEFAULT_RUNES_DIR, spec_load.DEFAULT_REGISTRY_PATH, spec_load.DEFAULT_SCHEMA_DIR
    )
    return spec_load.narrowed(whole, RUNES)


@pytest.fixture(scope="module")
def built(spec, tmp_path_factory):
    out_dir = tmp_path_factory.mktemp("every-set")
    kernel_exec.ensure_built()
    finished = subprocess.run(
        [
            str(kernel_exec.BINARY),
            "build-tables",
            str(kernel_exec._spec_dump(spec)),
            str(out_dir),
            f"--configs={','.join(COMBINATIONS)}",
            "--every-set",
            f"--inputs={STAMP}",
            "--threads=2",
        ],
        capture_output=True,
        text=True,
        timeout=kernel_exec.TIMEOUT,
    )
    assert finished.returncode == 0, finished.stderr
    assert [json.loads(line)["config"] for line in finished.stdout.splitlines()] == [*COMBINATIONS, TOKEN]
    return out_dir


def head_of(out_dir, config) -> dict:
    with (out_dir / f"windows-{config}.tsv").open() as rows:
        return json.loads(rows.readline().split("\t", 1)[1])


def context_of(spec, out_dir, config) -> str:
    """How the labels of one combination's rows read in the text the font shapes under it."""
    decision = SimpleNamespace(deep_classes=dict(head_of(out_dir, config)["deep_classes"]))
    return fixtures.emitted_context_tsv(spec, config, decision)


def shipped_rows(out_dir) -> list[list[str]]:
    """The table's rules in the order a font ships them, by the table's own `buckets`: each input's rules lowest bucket first, in table order inside one."""
    lines = (out_dir / f"settlement-{TOKEN}.tsv").read_text().splitlines()[2:]
    buckets = head_of(out_dir, TOKEN)["buckets"]
    assert len(buckets) == len(lines)
    grouped: dict[str, list[tuple[int, list[str]]]] = {}
    for bucket, line in zip(buckets, lines, strict=True):
        cells = line.split("\t")
        grouped.setdefault(cells[0], []).append((bucket, cells))
    return [cells for rules in grouped.values() for _, cells in sorted(rules, key=lambda rule: rule[0])]


def walk(out_dir, tmp_path, config, rows, context) -> subprocess.CompletedProcess:
    order = tmp_path / "order.tsv"
    order.write_text(HEADER + "".join("\t".join([*cells[:7], "-", TOKEN]) + "\n" for cells in rows))
    renames = tmp_path / "context.tsv"
    renames.write_text(context)
    return subprocess.run(
        [
            str(kernel_exec.BINARY),
            "replay-emitted",
            str(out_dir / f"windows-{config}.tsv"),
            f"--config={config}",
            f"--table={out_dir / f'settlement-{config}.tsv'}",
            f"--order={order}",
            f"--order-rules={len(rows)}",
            f"--context={renames}",
        ],
        capture_output=True,
        text=True,
        timeout=kernel_exec.TIMEOUT,
    )


def spelled(rows) -> list[list[str]]:
    """The rules with each letter's copy spelled as its glyph is."""
    return [[cell.replace("@", ".") for cell in cells[:7]] for cells in rows]


def test_the_one_table_answers_every_row_of_every_combination(spec, built, tmp_path):
    """Under each combination a letter's own sets pick its copy, so the combination's rows are walked with ·Tea read as `qsTea.ss05` under ss05 and with every other copy left out, as the font's marker lookups leave it out of the text."""
    rows = spelled(shipped_rows(built))
    for config in COMBINATIONS:
        walked = walk(built, tmp_path, config, rows, context_of(spec, built, config))
        assert walked.returncode == 0, f"{config}: {walked.stderr[:2000]}"
        assert json.loads(walked.stdout)["rows"] > 0


def test_the_one_table_answers_its_own_rows(built, tmp_path):
    """Its windows name the copies of every combination, and the shipped order gives each window the outcome the table gives it."""
    classes = head_of(built, TOKEN)["deep_classes"]
    context = "".join(f"class\t{token}\t{' '.join(members)}\n" for token, members in classes)
    walked = walk(built, tmp_path, TOKEN, shipped_rows(built), context)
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


def test_no_window_and_no_certificate_mixes_the_sets(built):
    """The table holds no window and no certificate whose letters disagree on a set, and says how many windows were left out because records conflict in them."""
    head = head_of(built, TOKEN)
    assert head["passed_over"] == 0
    assert "passed_over" not in head_of(built, "ss05")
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


def test_a_table_short_of_the_rules_for_one_copy_is_caught(spec, built, tmp_path):
    """Without the rules whose input is ·Tea's copy for ss05, the walk under ss05 disagrees and the one under no set does not."""
    rows = [cells for cells in spelled(shipped_rows(built)) if not cells[0].startswith("qsTea.ss05")]
    for config, agrees in (("default", True), ("ss05", False)):
        walked = walk(built, tmp_path, config, rows, context_of(spec, built, config))
        assert (walked.returncode == 0) is agrees, f"{config}: {walked.stderr[:2000]}"


BUILT = ("default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07")
UNBUILT = [config for config in COMBINATIONS if config not in BUILT]


def replay(spec, tables, configs, *more) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            str(kernel_exec.BINARY),
            "replay-strings",
            str(kernel_exec._spec_dump(spec)),
            str(tables),
            "--rules=every-set",
            f"--configs={','.join(configs)}",
            "--max-length=4",
            "--threads=2",
            *more,
        ],
        capture_output=True,
        text=True,
        timeout=kernel_exec.TIMEOUT,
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
    alphabet = labels.spec_alphabet(spec)
    place = {name: alphabet.index(chr(rune.codepoint)) for name, rune in spec.runes.items() if rune.codepoint}
    walked = replay(spec, built, UNBUILT, "--answer-groups", "--families=qsDay_qsUtter,qsNo")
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
    """·Owe's rule before ·Fee and ·Tea's copy for ss03 is the only one that lets ss07 and ss03 act together. No configuration with a table of its own misses it."""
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
    assert replay(spec, tmp_path, BUILT).returncode == 0
    walked = replay(spec, tmp_path, UNBUILT)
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
            str(kernel_exec.BINARY),
            "witness-rules",
            str(kernel_exec._spec_dump(spec)),
            str(built),
            "--every-set",
            f"--certificates={TOKEN}={listed}",
        ],
        capture_output=True,
        text=True,
        timeout=kernel_exec.TIMEOUT,
    )
    assert checked.returncode == 0, checked.stderr[:2000]
    (answer,) = map(json.loads, checked.stdout.splitlines())
    assert answer["config"] == TOKEN
    assert answer["failures"] == []
    assert answer["witnessed"] == answer["rules"] == len(certificates)
