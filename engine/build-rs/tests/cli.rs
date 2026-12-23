//! Tests of the binary through its command line: arguments in; exit status, stdout and stderr out. The unit tests call the same code as functions; these check what only a process shows: the reports as written, over every short text of a fixture in every configuration, that a run of several texts writes what the single runs write, that a clean run writes nothing to stderr, that a usage mistake exits 2 with the usage, and that bad input exits 1 with its message. The specs are the kernel's hand-written fixtures (`ams_kernel::index::fixtures`) and one built here from their parts ([`incomparable_dump`]), written to disk because the binary takes only a path.

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use ams_kernel::index::fixtures;
use ams_kernel::index::fixtures::{
    map, names, policy, record, registry, row, rune, seq, stance, surface,
};

/// The binary Cargo built for this crate, so the tests run what was just compiled and not whatever is on the path.
const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");

/// This test's own scratch directory under the gitignored `target/`, cleared first so a previous run's files cannot pass for this run's.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// Writes each dump into the test's scratch directory and returns their paths as arguments.
fn specs_at<const N: usize>(name: &str, dumps: [&str; N]) -> [String; N] {
    let directory = scratch(name);
    let mut at = 0;
    dumps.map(|dump| {
        let path = directory.join(format!("spec-{at}.json"));
        at += 1;
        std::fs::write(&path, dump).expect("the scratch directory takes a spec");
        path.to_str().expect("a scratch path is Unicode").to_owned()
    })
}

/// The four-family fixture with every set the probe walks registered, `ss10` as the isolated overlay, so a probe of it settles in every configuration.
fn probed_dump() -> String {
    let capability = r#"{"kind":"capability","description":"","overlay":null}"#;
    let sets = format!(
        r#""features":{{"ss03":{capability},"ss04":{capability},"ss05":{capability},"ss07":{capability},"ss10":{{"kind":"taste","description":"","overlay":"isolated"}}}}"#
    );
    let dump = fixtures::mini_dump();
    assert!(
        dump.contains("\"features\":{}"),
        "the fixture registers no set"
    );
    dump.replace("\"features\":{}", &sets)
}

fn run(arguments: &[&str]) -> Output {
    Command::new(BUILD)
        .args(arguments)
        .output()
        .expect("the binary this crate just built runs")
}

fn stdout_of(output: &Output) -> String {
    String::from_utf8(output.stdout.clone()).expect("stdout is UTF-8")
}

fn stderr_of(output: &Output) -> String {
    String::from_utf8(output.stderr.clone()).expect("stderr is UTF-8")
}

/// A clean run's stdout, after checking that it exited 0 and wrote nothing to stderr.
fn answer(arguments: &[&str]) -> String {
    let output = run(arguments);
    assert!(
        output.status.success() && output.stderr.is_empty(),
        "{arguments:?}: {:?} {}",
        output.status,
        stderr_of(&output)
    );
    stdout_of(&output)
}

/// Under `ss03`, ·May joins ·Tea at the baseline, and full ·Tea's entry-binding elimination is listed; `--features ss03` and `--features=ss03` name the configuration alike.
#[test]
fn explain_writes_the_report() {
    let [spec] = specs_at("explain-report", [&fixtures::mini_dump()]);
    assert_eq!(
        answer(&["explain", &spec, "qsMay:U+E652", "--features", "ss03"]),
        answer(&["explain", &spec, "qsMay:U+E652", "--features=ss03"])
    );
    assert_eq!(
        answer(&["explain", &spec, "qsMay:U+E652", "--features", "ss03"]),
        "\
sequence E665:E652   config ss03
settled: qsMay.bare.ex-y0 qsTea.half.en-y0

position 0: qsMay
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> bare             entry=none       junction=baseline   join-count=1 prospect=0
     bare             entry=none       junction=none       join-count=0 prospect=0
     alt              entry=none       junction=none       join-count=0 prospect=0
  decided by: join-count (over bare entry=none junction=none)
  settled: qsMay.bare.ex-y0   junction=baseline   extension=0

position 1: qsTea
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> half             entry=baseline   junction=none       join-count=1 prospect=0
  eliminated before ranking:
    - (entry-binding) qsTea.full: no available entry row at baseline against the committed junction
  decided by: only-candidate
  settled: qsTea.half.en-y0   junction=none   extension=0
"
    );
}

/// A run of several sequences writes each one's report as its own run does, with a blank line between two, whatever configuration they share; a run of several windows writes each one's block as its own run does.
#[test]
fn a_run_of_several_texts_writes_the_single_runs() {
    let [spec] = specs_at("several", [&probed_dump()]);
    let texts = [
        "E650:E652:E665:E670",
        "zwnj:qsTea",
        "qsMay:space:qsMay:qsTea",
        "",
    ];
    for features in [None, Some("--features=ss03"), Some("--features=ss10")] {
        let with = |text: &str| {
            let mut line = vec!["explain", spec.as_str(), text];
            line.extend(features);
            answer(&line)
        };
        let singles: Vec<String> = texts.iter().map(|text| with(text)).collect();
        let mut line = vec!["explain", spec.as_str()];
        line.extend(texts);
        line.extend(features);
        assert_eq!(answer(&line), singles.join("\n"), "{features:?}");
    }
    let windows = ["E665:E652", "e650:20", "E670:200C:E652:E650"];
    let blocks: String = windows
        .iter()
        .map(|window| answer(&["probe", &spec, window]))
        .collect();
    let mut line = vec!["probe", spec.as_str()];
    line.extend(windows);
    assert_eq!(answer(&line), blocks);
}

/// A probe block gives each probed configuration's cells and junctions; under the `ss10` overlay each letter is its default stance, which for ·Tea is the first name of its `policy.order` though no stance has it, as `model.Rune.default_stance` gives it.
#[test]
fn probe_writes_one_block_per_window() {
    let [spec] = specs_at("probe-block", [&probed_dump()]);
    let joined = "  cells : qsMay.bare/en=None/ex=baseline/ | qsTea.half/en=baseline/ex=None/\n  junctions : y0\n";
    let mut expected = "=== window E665:E652 ===\n".to_owned();
    for config in ["default", "ss03", "ss05", "ss03+ss05", "ss04", "ss07"] {
        expected.push_str(&format!("\n[{config}]\n{joined}"));
    }
    expected.push_str(
        "\n[ss10]\n  cells : qsMay.bare/en=None/ex=None/ | qsTea.ghost/en=None/ex=None/\n  junctions : break\n",
    );
    assert_eq!(answer(&["probe", &spec, "e665:e652"]), expected);
}

/// `--features` probes the one combination its lists name. For a configuration the build has a table for, the block is the one the full probe writes. For any other combination it settles from the spec all the same and says that no table holds it; a cosmetic set is settled as if it were off, and says so; and under the overlay nothing joins, whatever else is on, with nothing to add.
#[test]
fn probe_settles_any_combination_of_the_sets() {
    let dump = probed_dump();
    let cosmetic = dump.replace(
        "\"features\":{",
        "\"features\":{\"ss06\":{\"kind\":\"taste\",\"description\":\"\",\"overlay\":\"cosmetic\"},",
    );
    let [spec] = specs_at("probe-features", [&cosmetic]);
    let window = "E670:E665:E652";
    let whole = answer(&["probe", &spec, window]);
    let block = |lists: &[&str]| {
        let mut line = vec!["probe", spec.as_str(), window];
        line.extend_from_slice(lists);
        answer(&line)
            .strip_prefix("=== window E670:E665:E652 ===\n")
            .expect("one window's block")
            .to_owned()
    };
    for config in CONFIGS {
        let list = if config == "default" { "" } else { config };
        let alone = block(&[&format!("--features={}", list.replace('+', ","))]);
        assert!(alone.starts_with(&format!("\n[{config}]\n  cells : ")));
        assert!(whole.contains(&alone), "{config}: {alone}");
    }
    let ss03 = block(&["--features=ss03"]);
    let lines = |block: &str| {
        block
            .split_once("  cells : ")
            .expect("a cells line")
            .1
            .to_owned()
    };
    let combined = block(&["--features", "ss07", "--features=ss03"]);
    assert_eq!(
        combined,
        format!("\n[ss03+ss07]\n  cells : {}", lines(&ss03))
    );
    assert_eq!(
        block(&["--features=ss03,ss06"]),
        format!(
            "\n[ss03+ss06]\n  note : ss06 only redraws unjoined letters, which is not shown here.\n  cells : {}",
            lines(&ss03)
        )
    );
    assert_eq!(
        block(&["--features=ss03,ss07,ss10"]),
        format!(
            "\n[ss03+ss07+ss10]\n  cells : {}",
            lines(&block(&["--features=ss10"]))
        )
    );
}

/// `check-sets` answers one line for a derived spec that gives back the original, and exits 1 with every fault on a line of its own, and nothing on stdout, for one that does not; with a table's directory it answers a second line, or exits 1 with what the table lacks. A missing dump or directory, a flag and a fourth path are the mistakes every subcommand has.
#[test]
fn check_sets_answers_or_lists_every_fault() {
    let fixture = |name: &str| {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/check-sets")
            .join(name)
            .to_str()
            .expect("the checkout's path is Unicode")
            .to_owned()
    };
    let (original, derived) = (fixture("original.json"), fixture("derived.json"));
    assert_eq!(
        answer(&["check-sets", &original, &derived]),
        "all 16 combinations of ss03, ss04, ss05 and ss07 give back the original spec; the sets change ·It, ·Owe and ·Tea\n"
    );
    let output = run(&["check-sets", &original, &original]);
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    let stderr = stderr_of(&output);
    assert!(
        stderr.starts_with("ams-build: the spec derived for every combination of the sets does not say what the rune files say ("),
        "{stderr}"
    );
    assert!(
        stderr.contains("\n  ·Owe: the copy with ss07 on is missing, so no text with those sets can be spelled\n"),
        "{stderr}"
    );
    let (small, small_derived) = (
        fixture("table/original.json"),
        fixture("table/derived.json"),
    );
    assert_eq!(
        answer(&["check-sets", &small, &small_derived, &fixture("table")]),
        "all 4 combinations of ss03 and ss05 give back the original spec; the sets change ·Tea\nthe table answers every window a text reaches: 1496 windows, 36 rules, each with its certificate; 0 windows no text reaches have a row, and the kernel passed over 0\n"
    );
    for (line, code) in [
        (vec!["check-sets", original.as_str()], 2),
        (vec!["check-sets", &original, &derived, "tables", "more"], 2),
        (vec!["check-sets", &original, &derived, "--timings"], 2),
        (vec!["check-sets", &original, "missing.json"], 1),
        (vec!["check-sets", &original, &derived, "missing"], 1),
    ] {
        assert_eq!(run(&line).status.code(), Some(code), "{line:?}");
    }
}

/// The configurations the probe walks, in the order it writes them.
const CONFIGS: [&str; 7] = [
    "default",
    "ss03",
    "ss05",
    "ss03+ss05",
    "ss04",
    "ss07",
    "ss10",
];

/// The symbols of [`probed_dump`]'s alphabet in code point order: the space, the ZWNJ and the four letters.
const MINI_SYMBOLS: [&str; 6] = ["0020", "200C", "E650", "E652", "E665", "E670"];

/// Every text of one symbol of [`MINI_SYMBOLS`], then every text of two, the first symbol varying slowest.
fn short_texts() -> Vec<String> {
    let mut texts: Vec<String> = MINI_SYMBOLS
        .iter()
        .map(|symbol| (*symbol).to_owned())
        .collect();
    for first in MINI_SYMBOLS {
        for second in MINI_SYMBOLS {
            texts.push(format!("{first}:{second}"));
        }
    }
    texts
}

fn golden(name: &str) -> String {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/golden")
        .join(name);
    std::fs::read_to_string(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
}

/// Every short text of the probed fixture ([`short_texts`]) explained under each of [`CONFIGS`], one run a configuration, and probed in one run, against `tests/golden/mini-explain.golden` and `tests/golden/mini-probe.golden`. The two files are the output of the Python implementation of explain and probe at commit 6d86f180, run in process over the dump this test writes to `target/test-scratch/golden/spec-0.json`, read back with `kernel_io.read_spec`: `explain.main` once per text and configuration, each configuration's reports joined by blank lines as one run of the binary writes them and the configurations in [`CONFIGS`] order, and `probe.main` once over every text.
#[test]
fn every_short_text_of_the_fixture_reads_as_recorded() {
    let [spec] = specs_at("golden", [&probed_dump()]);
    let texts = short_texts();
    let mut explained = String::new();
    for config in CONFIGS {
        let mut line: Vec<String> = vec!["explain".to_owned(), spec.clone()];
        line.extend(texts.iter().cloned());
        if config != "default" {
            line.extend(["--features".to_owned(), config.replace('+', ",")]);
        }
        let line: Vec<&str> = line.iter().map(String::as_str).collect();
        explained.push_str(&answer(&line));
    }
    assert_eq!(explained, golden("mini-explain.golden"));
    let mut line = vec!["probe", spec.as_str()];
    line.extend(texts.iter().map(String::as_str));
    assert_eq!(answer(&line), golden("mini-probe.golden"));
}

/// A spec with an E-INCOMPARABLE window, over three synthetic letters (`fixtures.synthetic_spec`'s, in Python). ·A's `stroke` exits at the x-height and its `flourish` has no exit; ·B's `hook` enters at the x-height and exits at the baseline but never both; ·C's `base` enters at the baseline. ·A prefers its x-height exit and ·B its baseline exit, so in ·A·B·C the two prefers, gathered at ·A's position and at its follower's, demand different outcomes.
fn incomparable_dump() -> String {
    let prefer = |exit: &str, file: &str| {
        record(&[
            ("kind", "\"prefer\""),
            ("cell", &format!(r#"{{"exit":"{exit}"}}"#)),
            ("provenance", &names(&[file, "policy.prefer[0]"])),
        ])
    };
    let unjoined = [("x", "1"), ("unjoined", "\"safe\"")];
    let stroke = stance(
        "stroke",
        &[
            ("motion", "\"stroke\""),
            (
                "surface",
                &surface(&[("exits", &map(&[("x-height", &row("x-height", &unjoined))]))]),
            ),
        ],
    );
    let flourish = stance("flourish", &[("motion", "\"flourish\"")]);
    let hook = stance(
        "hook",
        &[
            ("motion", "\"hook\""),
            (
                "surface",
                &surface(&[
                    ("entries", &map(&[("x-height", &row("x-height", &[]))])),
                    ("exits", &map(&[("baseline", &row("baseline", &unjoined))])),
                    (
                        "pairings",
                        r#"{"never":[{"entry":"x-height","exit":"baseline"}],"only":null}"#,
                    ),
                ]),
            ),
        ],
    );
    let base = stance(
        "base",
        &[
            ("motion", "\"base\""),
            (
                "surface",
                &surface(&[("entries", &map(&[("baseline", &row("baseline", &[]))]))]),
            ),
        ],
    );
    let a = rune(
        "A",
        &[
            ("codepoint", "57345"),
            (
                "stances",
                &map(&[("stroke", &stroke), ("flourish", &flourish)]),
            ),
            (
                "policy",
                &policy(&[
                    ("order", &names(&["stroke", "flourish"])),
                    ("prefer", &seq(&[&prefer("x-height", "A.yaml")])),
                ]),
            ),
        ],
    );
    let b = rune(
        "B",
        &[
            ("codepoint", "57346"),
            ("stances", &map(&[("hook", &hook)])),
            (
                "policy",
                &policy(&[
                    ("order", &names(&["hook"])),
                    ("prefer", &seq(&[&prefer("baseline", "B.yaml")])),
                ]),
            ),
        ],
    );
    let c = rune(
        "C",
        &[
            ("codepoint", "57347"),
            ("stances", &map(&[("base", &base)])),
            ("policy", &policy(&[("order", &names(&["base"]))])),
        ],
    );
    let registry = registry(&[
        (
            "heights",
            &map(&[
                ("baseline", "0"),
                ("x-height", "5"),
                ("y6", "6"),
                ("top", "8"),
            ]),
        ),
        (
            "boundary_tokens",
            &map(&[
                ("space", r#"{"codepoint":32,"splits_runs":true}"#),
                ("zwnj", r#"{"codepoint":8204,"splits_runs":true}"#),
                ("namer-dot", r#"{"codepoint":183,"splits_runs":false}"#),
            ]),
        ),
        (
            "families",
            &map(&[
                ("A", r#"{"codepoint":57345,"sequence":null}"#),
                ("B", r#"{"codepoint":57346,"sequence":null}"#),
                ("C", r#"{"codepoint":57347,"sequence":null}"#),
            ]),
        ),
    ]);
    fixtures::dump(&map(&[("A", &a), ("B", &b), ("C", &c)]), &registry)
}

/// The E-INCOMPARABLE message the engine gives ·A in `window`, which ends in the `resolve:` stub an author pastes into ·A's rune file, the file `rune_file` names.
fn incomparable(window: &str) -> String {
    let rune_file = ["glyph_data", "runes", "A.yaml"].join("/");
    format!(
        "E-INCOMPARABLE: prefer records at two positions demand different outcomes: A.yaml:policy.prefer[0] vs B.yaml:policy.prefer[0].
  example window: {window}
  conflicted candidates on A: (stroke, entry none, exit x-height), (stroke, entry none, exit none), (flourish, entry none, exit none)
  paste-ready resolve for {rune_file} policy.resolve:
  - against: {{rune: B, id: <give that record an id: first>}}
    when: {{right: {{family: B, then: {{family: C}}}}}}
    pick: {{exit: <the winning cell>}}
    why: <author rationale, mandatory>"
    )
}

/// An E-INCOMPARABLE window fails the run with the engine's whole message, the `resolve:` stub's lines included, whether it is a text's first window or a later one and whether explain or probe meets it.
#[test]
fn an_incomparable_window_fails_with_the_engines_whole_message() {
    let [spec] = specs_at("incomparable", [&incomparable_dump()]);
    for (line, window) in [
        (vec!["explain", spec.as_str(), "E001:E002:E003"], "A B C"),
        (
            vec!["explain", spec.as_str(), "E003:E001:E002:E003"],
            "C A B C",
        ),
        (vec!["probe", spec.as_str(), "E001:E002:E003"], "A B C"),
    ] {
        let output = run(&line);
        assert_eq!(output.status.code(), Some(1), "{line:?}");
        assert!(output.stdout.is_empty(), "{line:?}");
        assert_eq!(
            stderr_of(&output),
            format!("ams-build: {}\n", incomparable(window)),
            "{line:?}"
        );
    }
    let output = run(&["explain", &spec, "E001:E002:E003", "--features=ss10"]);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(
        stderr_of(&output),
        format!("ams-build: {spec}: ss10 is a feature this spec never mentions\n")
    );
}

/// Over a spec whose guard cannot answer whether ·May+·It forms before a ·May, because answering settles ·It before ·May, which the engine refuses (`fixtures::ambiguous_dump`), the guard is asked only what formation asks: a letterless text and a text whose ligature ends it settle, a code point no text can hold and a probe's first unknown feature are their own errors, and only ·May·It·May, whose formation asks the question, fails with the guard's error, explained or probed; formation runs before any letter settles, so the guard's error wins over the unknown feature `ss10` there.
#[test]
fn a_guard_that_cannot_answer_fails_only_where_formation_asks_it() {
    let [spec] = specs_at("guarded", [&fixtures::ambiguous_dump(true)]);
    assert_eq!(
        answer(&["explain", &spec, "0020"]),
        "sequence 0020   config default\nsettled: space\n\nposition 0: space\n  boundary token; splits run\n"
    );
    assert_eq!(
        answer(&["explain", &spec, ""]),
        "sequence    config default\nsettled: \n"
    );
    let guard = format!(
        "{spec}: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsIt.yaml:policy.prefer[0] vs qsIt.yaml:policy.prefer[1]; example window: qsMay qsIt qsMay; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one"
    );
    let formed = answer(&["explain", &spec, "E665:E670"]);
    assert!(
        formed.starts_with("sequence E665:E670   config default\nsettled: qsMay_qsIt.joined\n")
    );
    for (line, message) in [
        (
            vec!["explain", spec.as_str(), "E600"],
            "U+E600 is not in the registry".to_owned(),
        ),
        (
            vec!["probe", spec.as_str(), "E665:E670"],
            format!("{spec}: ss03 is a feature this spec never mentions"),
        ),
        (
            vec!["explain", spec.as_str(), "E665:E670:E665"],
            guard.clone(),
        ),
        (
            vec![
                "explain",
                spec.as_str(),
                "E665:E670:E665",
                "--features",
                "ss10",
            ],
            guard.clone(),
        ),
        (
            vec!["probe", spec.as_str(), "E665:E670:E665"],
            guard.clone(),
        ),
    ] {
        let output = run(&line);
        assert_eq!(output.status.code(), Some(1), "{line:?}");
        assert!(output.stdout.is_empty(), "{line:?}");
        assert_eq!(
            stderr_of(&output),
            format!("ams-build: {message}\n"),
            "{line:?}"
        );
    }
}

/// Both subcommands take the two mode flags, and a mode flag given twice is given once.
#[test]
fn the_mode_flags_are_taken_however_often_they_are_given() {
    let [spec] = specs_at("modes", [&probed_dump()]);
    for command in [
        &["explain", spec.as_str(), "E665:E652"][..],
        &["probe", spec.as_str(), "E665:E652"],
    ] {
        let mut line = command.to_vec();
        line.extend(["--candidacy-prospect", "--follower-prefer-slots-off"]);
        let once = answer(&line);
        line.push("--candidacy-prospect");
        assert_eq!(answer(&line), once, "{line:?}");
    }
}

/// A missing subcommand, spec, sequence or window and an unknown subcommand exit 2 with the usage alone on stderr; a flag a subcommand does not spell, a help flag among them, a `--features` with no list, and an argument the probe cannot read as a window exit 2 with the line that names the mistake before the usage. Nothing goes to stdout.
#[test]
fn a_usage_mistake_exits_2() {
    let [spec] = specs_at("usage", [&probed_dump()]);
    let list = "--features takes a list of feature names after it";
    for (line, reason) in [
        (&[][..], None),
        (&["settle"], None),
        (&["--help"], None),
        (&["explain"], None),
        (&["explain", spec.as_str()], None),
        (&["probe"], None),
        (&["probe", spec.as_str()], None),
        (
            &["explain", spec.as_str(), "E650", "--bogus"],
            Some("unknown flag --bogus"),
        ),
        (
            &["explain", spec.as_str(), "-E650"],
            Some("unknown flag -E650"),
        ),
        (
            &["explain", spec.as_str(), "E650", "-h"],
            Some("unknown flag -h"),
        ),
        (
            &["explain", spec.as_str(), "--help"],
            Some("unknown flag --help"),
        ),
        (
            &["probe", spec.as_str(), "--help"],
            Some("unknown flag --help"),
        ),
        (
            &["explain", spec.as_str(), "E650", "--features"],
            Some(list),
        ),
        (
            &["explain", spec.as_str(), "E650", "--features", "--bogus"],
            Some(list),
        ),
        (&["probe", spec.as_str(), "E650", "--features"], Some(list)),
        (
            &["probe", spec.as_str(), "E665:E652", "qsMay"],
            Some("not a codepoint window: QSMAY"),
        ),
    ] {
        let output = run(line);
        assert_eq!(output.status.code(), Some(2), "{line:?}");
        assert!(output.stdout.is_empty(), "{line:?}");
        let stderr = stderr_of(&output);
        let usage = match reason {
            Some(reason) => stderr
                .strip_prefix(&format!("ams-build: {reason}\n"))
                .unwrap_or_else(|| panic!("{line:?}: {stderr}")),
            None => stderr.as_str(),
        };
        assert!(
            usage.starts_with("usage: ams-build explain "),
            "{line:?}: {stderr}"
        );
    }
}

/// A spec that does not read, a position that is none of the three kinds, a code point the registry does not hold or whose family the spec does not model, a feature the spec never mentions where a letter settles under it, a refused window, and a formation question the guard cannot answer exit 1 with one line on stderr and nothing on stdout.
#[test]
fn bad_input_exits_1_with_a_one_line_message() {
    let [mini, ambiguous, guarded] = specs_at(
        "bad-input",
        [
            &fixtures::mini_dump(),
            &fixtures::ambiguous_dump(false),
            &fixtures::ambiguous_dump(true),
        ],
    );
    let missing = format!("{mini}.missing");
    let cases: Vec<(Vec<&str>, String)> = vec![
        (
            vec!["explain", &missing, "E650"],
            format!("{missing}: No such file or directory (os error 2)"),
        ),
        (
            vec!["explain", &mini, "qsMay:it's"],
            "cannot parse sequence position 'it's': not a qs-name, boundary token, or hex codepoint"
                .to_owned(),
        ),
        (
            vec!["explain", &mini, "E650:E600"],
            "U+E600 is not in the registry".to_owned(),
        ),
        (
            vec!["probe", &ambiguous, "E670:E650"],
            "U+E650 (qsPea) is registered but not modeled in this spec".to_owned(),
        ),
        (
            vec!["explain", &mini, "E650", "--features=ss99,ss03"],
            format!("{mini}: ss99 is a feature this spec never mentions"),
        ),
        (
            vec!["probe", &mini, "E650"],
            format!("{mini}: ss05 is a feature this spec never mentions"),
        ),
        (
            vec!["explain", &ambiguous, "E670:E665"],
            "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsIt.yaml:policy.prefer[0] vs qsIt.yaml:policy.prefer[1]; example window: qsIt qsMay; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one".to_owned(),
        ),
    ];
    for (line, message) in cases {
        let output = run(&line);
        assert_eq!(output.status.code(), Some(1), "{line:?}");
        assert!(output.stdout.is_empty(), "{line:?}");
        assert_eq!(
            stderr_of(&output),
            format!("ams-build: {message}\n"),
            "{line:?}"
        );
    }
    let output = run(&["explain", &guarded, "E665:E670:E665"]);
    assert_eq!(output.status.code(), Some(1));
    let stderr = stderr_of(&output);
    assert!(
        stderr.starts_with(&format!("ams-build: {guarded}: ")) && stderr.lines().count() == 1,
        "{stderr}"
    );
    assert_eq!(
        stdout_of(&run(&["explain", &mini, "space:zwnj", "--features=ss99"])),
        "sequence 0020:200C   config ss99\nsettled: space uni200C\n\nposition 0: space\n  boundary token; splits run\n\nposition 1: zwnj\n  boundary token; splits run\n"
    );
}
