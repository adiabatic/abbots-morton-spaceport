//! The binary over the Python side's mini fixture: the reports it settles for the fixture's letters, the mode flags, and the command line's corners, each with the status, output and message it ends in.
//!
//! The fixture is `tests/fixtures/mini-spec.json`, the dump of `engine/pipeline/fixtures.py`'s `mini_spec()`: runes transcribed from the rune files, ligatures among them, beside families it registers and does not model. It is written with `kernel_io.write_spec(fixtures.mini_spec(), path)` from the repository root; a change to `model.py` that the dump's format follows makes it unreadable, and the same call writes it again. Each expected text is the one the Python implementation of explain and probe at commit c013f808 gives over the same fixture.

use std::path::Path;
use std::process::{Command, Output};

/// The binary Cargo built for this crate.
const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");

/// The fixture's path, as the binary takes it and as its messages name it.
fn fixture() -> String {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fixtures/mini-spec.json")
        .to_str()
        .expect("the fixture's path is Unicode")
        .to_owned()
}

fn run(command: &str, arguments: &[&str]) -> Output {
    let spec = fixture();
    let mut line = vec![command, spec.as_str()];
    line.extend(arguments);
    Command::new(BUILD)
        .args(&line)
        .output()
        .expect("the binary this crate just built runs")
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

/// A clean run's stdout, after checking that it exited 0 and wrote nothing to stderr.
fn answer(command: &str, arguments: &[&str]) -> String {
    let output = run(command, arguments);
    assert!(
        output.status.success() && output.stderr.is_empty(),
        "{command} {arguments:?}: {:?} {}",
        output.status,
        text(&output.stderr)
    );
    text(&output.stdout)
}

/// The settled line of a report.
fn settled(report: &str) -> &str {
    report
        .lines()
        .nth(1)
        .expect("a report's second line is its settled line")
}

/// The whole report for ·May·It, line for line: ·May joins ·It at the x-height with its exit extended, ·May's refusal of the grounded loop's baseline exit is listed with the record that refused it, the refusal and the extension's records are notes, and ·It's one candidate decides its position.
#[test]
fn the_report_attributes_each_elimination_to_its_record() {
    assert_eq!(
        answer("explain", &["qsMay:qsIt"]),
        "\
sequence E665:E670   config default
settled: qsMay.loop.ex-y5.ex-ext-1 qsIt.sole.en-y5

position 0: qsMay
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> loop             entry=none       junction=x-height   join-count=1 prospect=0
     loop             entry=none       junction=none       join-count=0 prospect=0
     grounded-loop    entry=none       junction=none       join-count=0 prospect=0
  eliminated before ranking:
    - (refuse) qsMay.grounded-loop: exit baseline refused — These never receive ·May's baseline exit.  [glyph_data/runes/qsMay.yaml:policy.refuse[0]]
  decided by: join-count (over loop entry=none junction=none)
  note: glyph_data/runes/qsMay.yaml:policy.refuse[0]
  note: glyph_data/runes/qsMay.yaml:policy.extend[0]
  settled: qsMay.loop.ex-y5.ex-ext-1   junction=x-height   extension=1

position 1: qsIt
  candidates (join-count = left junction + own junction + optimistic prospect):
  -> sole             entry=x-height   junction=none       join-count=1 prospect=0
  decided by: only-candidate
  settled: qsIt.sole.en-y5   junction=none   extension=0
"
    );
}

/// The fixture's letters settle as recorded: extensions on one junction do not add up; ·May's baseline exit refuses ·Tea, so ·May draws its pulled-back exit, until ss03 unlocks half ·Tea's x-height entry after it; a letter after a ZWNJ is its locked copy; ·Tea·Oy forms its ligature, and under the ss10 overlay nothing forms and each letter is its default stance.
#[test]
fn the_fixtures_letters_settle_as_recorded() {
    for (arguments, line) in [
        (
            &["qsMay:qsIt:qsMay"][..],
            "settled: qsMay.loop.ex-y5.ex-ext-1 qsIt.sole.en-y5.ex-y0.ex-ext-1 qsMay.loop.en-y0",
        ),
        (
            &["qsMay:qsTea"],
            "settled: qsMay.loop.ex-bind-pulled-back qsTea.full",
        ),
        (
            &["qsMay:qsTea", "--features", "ss03"],
            "settled: qsMay.loop.ex-y5.ex-ext-1 qsTea.half.en-y5",
        ),
        (
            &["qsIt:zwnj:qsTea"],
            "settled: qsIt.sole uni200C qsTea.full.locked",
        ),
        (
            &["qsTea:qsOy:zwnj:qsIt"],
            "settled: qsTea_qsOy.sole uni200C qsIt.sole.locked",
        ),
        (
            &["qsTea:qsOy:zwnj:qsIt", "--features=ss10"],
            "settled: qsTea.full qsOy.sole uni200C qsIt.sole",
        ),
    ] {
        let report = answer("explain", arguments);
        assert_eq!(settled(&report), line, "{arguments:?}");
    }
    let ss03 = answer("explain", &["qsMay:qsTea", "--features", "ss03"]);
    assert!(ss03.starts_with("sequence E665:E652   config ss03\n"));
    let zwnj = answer("explain", &["qsIt:zwnj:qsTea"]);
    assert!(zwnj.contains("\nposition 1: zwnj\n  boundary token; splits run\n"));
    let overlay = answer("explain", &["qsTea:qsOy:zwnj:qsIt", "--features=ss10"]);
    assert_eq!(overlay.matches("  isolated overlay: ").count(), 3);
    assert!(!overlay.contains("join-count"));
}

/// `--candidacy-prospect` scores the join count's third term by candidacy instead of the follower's simulated transition, which pairs a chain of four ·May differently; given twice, it is given once.
#[test]
fn the_candidacy_prospect_flag_reaches_the_engine() {
    let text = "E665:E665:E665:E665";
    assert_eq!(
        settled(&answer("explain", &[text])),
        "settled: qsMay.grounded-loop.ex-y0 qsMay.loop.en-y0.ex-bind-pulled-back qsMay.grounded-loop.ex-y0 qsMay.loop.en-y0"
    );
    assert_eq!(
        settled(&answer("explain", &[text, "--candidacy-prospect"])),
        "settled: qsMay.loop.ex-bind-pulled-back qsMay.loop.ex-bind-pulled-back qsMay.grounded-loop.ex-y0 qsMay.loop.en-y0"
    );
    assert_eq!(
        answer(
            "explain",
            &[text, "--candidacy-prospect", "--candidacy-prospect"]
        ),
        answer("explain", &[text, "--candidacy-prospect"])
    );
}

/// How one corner case ends.
enum Ends {
    /// Exit 1 with `ams-build: ` and this message, `{spec}` standing for the fixture's path.
    Error(&'static str),
    /// Exit 2 with the usage, after the line `ams-build: <line>` where one is given.
    Usage(Option<&'static str>),
    /// Exit 0 with this output.
    Output(&'static str),
    /// Exit 0 with the output this other command line writes, which reads the same arguments in their plain spelling.
    As(&'static [&'static str]),
}

/// The command line's corners: each subcommand, its arguments after the spec, and how it ends.
const CASES: &[(&str, &[&str], Ends)] = &[
    (
        "explain",
        &["qsMay:zz"],
        Ends::Error(
            "cannot parse sequence position 'zz': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["it's"],
        Ends::Error(
            "cannot parse sequence position 'it's': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["qsNope"],
        Ends::Error(
            "cannot parse sequence position 'qsNope': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["E650: E652"],
        Ends::Error(
            "cannot parse sequence position ' E652': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["E6_50"],
        Ends::Error(
            "cannot parse sequence position 'E6_50': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["0x0xE650"],
        Ends::Error(
            "cannot parse sequence position '0x0xE650': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["\u{661}\u{662}"],
        Ends::Error(
            "cannot parse sequence position '\u{661}\u{662}': not a qs-name, boundary token, or hex codepoint",
        ),
    ),
    (
        "explain",
        &["E600"],
        Ends::Error("U+E600 is not in the registry"),
    ),
    (
        "explain",
        &["qsBay"],
        Ends::Error("U+E651 (qsBay) is registered but not modeled in this spec"),
    ),
    (
        "explain",
        &["E650:E651"],
        Ends::Error("U+E651 (qsBay) is registered but not modeled in this spec"),
    ),
    (
        "explain",
        &["FFFFFFFFFFFFFFFFFFFF"],
        Ends::Error("U+FFFFFFFFFFFFFFFFFFFF is not in the registry"),
    ),
    (
        "explain",
        &["E650", "--features=ss99"],
        Ends::Error("{spec}: ss99 is a feature this spec never mentions"),
    ),
    (
        "explain",
        &["E650:E652", "--features=ss03,zz", "--features=ss99"],
        Ends::Error("{spec}: ss99 is a feature this spec never mentions"),
    ),
    (
        "explain",
        &["space:zwnj:namer-dot", "--features=ss99"],
        Ends::Output(
            "sequence 0020:200C:00B7   config ss99\nsettled: space uni200C periodcentered\n\nposition 0: space\n  boundary token; splits run\n\nposition 1: zwnj\n  boundary token; splits run\n\nposition 2: namer-dot\n  boundary token; does not split the run\n",
        ),
    ),
    (
        "explain",
        &["E650:E652", "--features=ss10,ss99"],
        Ends::Output(
            "sequence E650:E652   config ss10+ss99\nsettled: qsPea.full qsTea.full\n\nposition 0: qsPea\n  isolated overlay: the ss10 input substitution renders the letter as its anchor-free copy before formation, so nothing settles and both junctions break   settled: qsPea.full\n\nposition 1: qsTea\n  isolated overlay: the ss10 input substitution renders the letter as its anchor-free copy before formation, so nothing settles and both junctions break   settled: qsTea.full\n",
        ),
    ),
    (
        "explain",
        &[""],
        Ends::Output("sequence    config default\nsettled: \n"),
    ),
    (
        "explain",
        &[":"],
        Ends::Output("sequence    config default\nsettled: \n"),
    ),
    (
        "explain",
        &["U+e650:0xE652:u+E665:0Xe670:"],
        Ends::As(&["E650:E652:E665:E670"]),
    ),
    (
        "explain",
        &["E650", "--features=,ss03,"],
        Ends::As(&["E650", "--features=ss03"]),
    ),
    (
        "explain",
        &["qsMay:qsTea", "--features", "ss03"],
        Ends::As(&["qsMay:qsTea", "--features=ss03"]),
    ),
    (
        "explain",
        &["E650:E652", "--features", "ss03,ss05", "--features=ss04"],
        Ends::As(&["E650:E652", "--features=ss03,ss04,ss05"]),
    ),
    ("explain", &["E650", "--features", ""], Ends::As(&["E650"])),
    ("explain", &[], Ends::Usage(None)),
    (
        "explain",
        &["E650", "--features"],
        Ends::Usage(Some("--features takes a list of feature names after it")),
    ),
    (
        "explain",
        &["E650", "--features", "-1x"],
        Ends::Usage(Some("--features takes a list of feature names after it")),
    ),
    (
        "explain",
        &["E650", "--bogus"],
        Ends::Usage(Some("unknown flag --bogus")),
    ),
    ("explain", &["-1"], Ends::Usage(Some("unknown flag -1"))),
    (
        "explain",
        &["-E650"],
        Ends::Usage(Some("unknown flag -E650")),
    ),
    (
        "explain",
        &["E650", "-h"],
        Ends::Usage(Some("unknown flag -h")),
    ),
    ("probe", &[], Ends::Usage(None)),
    (
        "probe",
        &["E665:zz"],
        Ends::Usage(Some("not a codepoint window: E665:ZZ")),
    ),
    (
        "probe",
        &["E665:"],
        Ends::Usage(Some("not a codepoint window: E665:")),
    ),
    (
        "probe",
        &["qsMay"],
        Ends::Usage(Some("not a codepoint window: QSMAY")),
    ),
    (
        "probe",
        &[""],
        Ends::Usage(Some("not a codepoint window: ")),
    ),
    (
        "probe",
        &["E665:-1"],
        Ends::Usage(Some("not a codepoint window: E665:-1")),
    ),
    (
        "probe",
        &[" E650"],
        Ends::Usage(Some("not a codepoint window:  E650")),
    ),
    (
        "probe",
        &["--bogus"],
        Ends::Usage(Some("unknown flag --bogus")),
    ),
    (
        "probe",
        &["E600:E650"],
        Ends::Error("U+E600 is not in the registry"),
    ),
    (
        "probe",
        &["E651"],
        Ends::Error("U+E651 (qsBay) is registered but not modeled in this spec"),
    ),
    (
        "probe",
        &["E665:E670", "E600"],
        Ends::Error("U+E600 is not in the registry"),
    ),
];

/// Each of [`CASES`]: a position or a window that does not read, a position named between single quotes as given; a code point the registry does not hold, an oversized one among them, or one whose family the spec does not model; a feature the spec never mentions where a letter settles under it and where none does; an overlay beside one; empty texts; prefixes and `--features` lists in their other spellings; a missing argument, a flag the subcommand does not spell, a negative-looking argument among them, and a `--features` with no list.
#[test]
fn each_corner_case_ends_as_recorded() {
    let spec = fixture();
    for (command, arguments, ends) in CASES {
        let output = run(command, arguments);
        let (stdout, stderr) = (text(&output.stdout), text(&output.stderr));
        let case = format!("{command} {arguments:?}");
        match ends {
            Ends::Error(message) => {
                assert_eq!(output.status.code(), Some(1), "{case}");
                assert_eq!(stdout, "", "{case}");
                assert_eq!(
                    stderr,
                    format!("ams-build: {}\n", message.replace("{spec}", &spec)),
                    "{case}"
                );
            }
            Ends::Usage(line) => {
                assert_eq!(output.status.code(), Some(2), "{case}");
                assert_eq!(stdout, "", "{case}");
                let mut lines = stderr.lines();
                if let Some(line) = line {
                    assert_eq!(
                        lines.next(),
                        Some(format!("ams-build: {line}").as_str()),
                        "{case}"
                    );
                }
                assert!(
                    lines
                        .next()
                        .is_some_and(|first| first.starts_with("usage: ams-build explain ")),
                    "{case}: {stderr}"
                );
            }
            Ends::Output(expected) => {
                assert_eq!(answer(command, arguments), *expected, "{case}");
            }
            Ends::As(plain) => {
                assert_eq!(answer(command, arguments), answer(command, plain), "{case}");
            }
        }
    }
}

/// A probe window is named in its block as given, uppercased, and reads as its plain spelling: a lowercase window and code points with a `0x` or `U+` prefix each write the block of the window in its plain spelling under the window's own name.
#[test]
fn a_window_in_another_spelling_probes_as_its_plain_spelling() {
    for (window, plain) in [("e665:e670", "E665:E670"), ("0xE650:u+e652", "E650:E652")] {
        let named = window.to_uppercase();
        assert_eq!(
            answer("probe", &[window]),
            answer("probe", &[plain]).replacen(
                &format!("=== window {plain} ==="),
                &format!("=== window {named} ==="),
                1
            ),
            "{window}"
        );
    }
}
