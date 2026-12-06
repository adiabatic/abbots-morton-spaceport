//! Tests of `check-pins` and `parse-expect` through the command line: arguments and pages in; exit status, the answer on stdout, and stderr out. The fonts are the mini bundle's Senior (`engine/review/fixtures/mini/Senior-Regular.otf`), whose cursive lookups the checker reads, Departure Mono (`reference/DepartureMono-Regular.otf`), which has none, and `tests/fixtures/isolation.otf`, which `tests/fixtures/make_fonts.py` writes for the break-isolation check. Each expected message is the one `engine/validation/check.py` gives for the same pin.
//!
//! The golden answer (`tests/fixtures/golden/answer.json`) is the Python checker's for the golden inputs beside it: the pins of the pin pages as they stood when it was written, one a line, and a copy with each expect string mutated, against the mini font with a sidecar made from the spec's traits. `write_golden` in `engine/test_check_pins_parity.py` wrote all four files, and that test holds the answer to the Python checker while both checkers exist. Once the Python checker is gone, an answer that changes on purpose is written again from the crate's own: run the command `the_crate_gives_the_golden_answer` runs and replace the file with its output.

use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

use serde_json::Value;

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

fn manifest() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

fn mini_font() -> PathBuf {
    manifest().join("../review/fixtures/mini/Senior-Regular.otf")
}

fn departure_mono() -> PathBuf {
    manifest().join("../../reference/DepartureMono-Regular.otf")
}

/// This test's own scratch directory under `target/`, cleared first.
fn scratch(name: &str) -> PathBuf {
    let directory = manifest().join("target/test-scratch").join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

fn word(path: &Path) -> String {
    path.to_str().expect("a test path is Unicode").to_owned()
}

fn run(arguments: &[String]) -> Output {
    Command::new(SWEEP)
        .args(arguments)
        .output()
        .expect("the binary this crate just built runs")
}

fn words(items: &[&str]) -> Vec<String> {
    items.iter().map(|item| (*item).to_owned()).collect()
}

/// The answer of a clean run, which writes nothing to stderr.
fn answer(output: &Output) -> Value {
    assert!(
        output.status.success(),
        "exit {:?}: {}",
        output.status.code(),
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    let text = std::str::from_utf8(&output.stdout).expect("the answer is UTF-8");
    assert!(text.ends_with('\n') && text.matches('\n').count() == 1);
    serde_json::from_str(text).expect("the answer is JSON")
}

fn fixture(name: &str) -> PathBuf {
    manifest().join("tests/fixtures").join(name)
}

/// A page of pins, one a line, under a new scratch root, and the arguments that check it against the mini font.
fn page(name: &str, pins: &[&str], extra: &[&str]) -> Vec<String> {
    page_against(name, pins, &mini_font(), extra)
}

/// [`page`], checked against `font`.
fn page_against(name: &str, pins: &[&str], font: &Path, extra: &[&str]) -> Vec<String> {
    let root = scratch(name);
    std::fs::write(root.join("page.html"), pins.join("\n")).expect("the page writes");
    let mut arguments = vec![
        "check-pins".to_owned(),
        word(&root),
        "--pages=page.html".to_owned(),
        format!("--senior={}", word(font)),
    ];
    arguments.extend(words(extra));
    arguments
}

/// Each pin's one message, its vocabulary faults then its failures, as `PinOutcome.message` joins them.
fn messages(answer: &Value) -> Vec<String> {
    answer["pins"]
        .as_array()
        .expect("a list of pins")
        .iter()
        .map(|pin| {
            let lines: Vec<&str> = ["vocabulary", "errors"]
                .iter()
                .flat_map(|key| pin[key].as_array().expect("a list"))
                .map(|line| line.as_str().expect("a message"))
                .collect();
            lines.join("\n")
        })
        .collect()
}

/// A maybe-ligature passes when either reading does: kept, as one ligature glyph, or split, with a maybe or a break between the letters. A failure lists every reading.
#[test]
fn maybe_ligatures_read_each_way_against_the_font() {
    let answer = answer(&run(&page(
        "maybe-ligatures",
        &[
            "<span data-expect=\"·Day+?Utter\">\u{e653}\u{e67a}</span>",
            "<span data-expect=\"·Day+|Utter\">\u{e653}\u{e67a}</span>",
            "<span data-expect=\"·Day+Utter\">\u{e653}\u{e67a}</span>",
            "<span data-expect=\"·Pea+?Utter\">\u{e650}\u{e67a}</span>",
            "<span data-expect=\"·Pea+|Utter\">\u{e650}\u{e67a}</span>",
            "<span data-expect=\"·Pea+Utter\">\u{e650}\u{e67a}</span>",
        ],
        &[],
    )));
    assert_eq!(
        statuses(&answer),
        ["pass", "pass", "pass", "pass", "fail", "fail"]
    );
    assert_eq!(
        messages(&answer)[4],
        "[Senior-Regular.otf] No interpretation matched for run '\\ue650\\ue67a' in '·Pea+|Utter' (shaped: ['qsPea.full.ex-y0', 'qsUtter.mono.en-y0']; junctions: ['y0']).\n  Interpretation 1: Glyph 0: expected base qsPea_qsUtter, got 'qsPea.full.ex-y0'\n  Interpretation 2: Connection 0: expected break between qsPea.full.ex-y0 and qsUtter.mono.en-y0, got 'y0'"
    );
}

/// A feature the font lacks fails the run before it is shaped; a modifier outside the vocabulary is a fault even on a pending pin; and a pin the font contradicts fails, and is an expected failure when pending, as `test_manual_pins.py`'s gate check states.
#[test]
fn failures_faults_and_pending_marks() {
    let answer = answer(&run(&page(
        "failures",
        &[
            "<span data-expect=\"·Tea ~b~ ·Utter\" data-stylistic-set=\"2\">\u{e652}\u{e67a}</span>",
            "<span data-expect=\"·Tea.noentry | ·Utter\" data-expect-pending=\"why\">\u{e652}\u{e67a}</span>",
            "<span data-expect=\"·Pea | ·Tea\">\u{e650}\u{e652}</span>",
            "<span data-expect=\"·Pea ~x~ ·Tea\">\u{e650}\u{e652}</span>",
            "<span data-expect=\"·Pea | ·Tea\" data-expect-pending=\"why\">\u{e650}\u{e652}</span>",
            "<span data-expect=\"·Pea ~x~ ·Tea\" data-expect-pending=\"why\">\u{e650}\u{e652}</span>",
        ],
        &[],
    )));
    assert_eq!(
        statuses(&answer),
        [
            "fail",
            "invalid",
            "pass",
            "fail",
            "pending-passes",
            "pending"
        ]
    );
    let messages = messages(&answer);
    assert_eq!(
        messages[0],
        "[Senior-Regular.otf] the font has no ss02, which run '\\ue652\\ue67a' of '·Tea ~b~ ·Utter' turns on"
    );
    assert_eq!(
        messages[1],
        "page.html:2: unknown modifier .noentry: doc/data-expect.md lists the vocabulary (`check.MODIFIER_FORMS`)"
    );
    let contradicted = "[Senior-Regular.otf] No interpretation matched for run '\\ue650\\ue652' in '·Pea ~x~ ·Tea' (shaped: ['qsPea.full', 'qsTea.full']; junctions: ['break']).\n  Interpretation 1: Connection 0: expected join at y=5 between qsPea.full and qsTea.full, got 'break'";
    assert_eq!(messages[3], contradicted);
    assert_eq!(messages[5], contradicted);
}

/// A shaping the checker refuses (right-to-left text, whose clusters run backward) is the pin's `error`, with the shaper's message alone, and the pins after it are still checked.
#[test]
fn a_refused_shaping_is_an_error_pin() {
    let answer = answer(&run(&page(
        "refused",
        &[
            "<span data-expect=\"\\\u{5d0} | \\\u{5d1}\">\u{5d0}\u{5d1}</span>",
            "<span data-expect=\"·Pea | ·Tea\">\u{e650}\u{e652}</span>",
        ],
        &[],
    )));
    assert_eq!(statuses(&answer), ["error", "pass"]);
    let refused = &answer["pins"][0];
    assert_eq!(
        refused["errors"],
        serde_json::json!(["non-monotonic clusters shaping 'אב': (1, 0)"])
    );
    assert_eq!(
        (&refused["vocabulary"], &refused["checked_runs"]),
        (&serde_json::json!([]), &serde_json::json!(0))
    );
}

/// The break-isolation check compares outlines when a letter beside a break takes another glyph in the whole run than alone: a copy with the same outline and advance passes, and one with another outline or another advance fails, naming which. `|?|` asserts the break alone, and a `?` between letters that do not join holds them to the check as `|` does.
#[test]
fn the_isolation_check_compares_outlines_and_positions() {
    let answer = answer(&run(&page_against(
        "isolation",
        &[
            "<span data-expect=\"·A | ·B\">\u{e650}\u{e651}</span>",
            "<span data-expect=\"·A | ·C\">\u{e650}\u{e652}</span>",
            "<span data-expect=\"·A | ·D\">\u{e650}\u{e653}</span>",
            "<span data-expect=\"·A |?| ·C\">\u{e650}\u{e652}</span>",
            "<span data-expect=\"·A ? ·D\">\u{e650}\u{e653}</span>",
        ],
        &fixture("isolation.otf"),
        &[],
    )));
    assert_eq!(statuses(&answer), ["pass", "fail", "fail", "pass", "fail"]);
    let messages = messages(&answer);
    let tail = "A non-joining pair must shape the same when split. A contextual lookup reads across the break.";
    assert_eq!(
        messages[1],
        format!(
            "[isolation.otf] Isolation check failed for run '\\ue650\\ue652' in '·A | ·C' (shaped: ['qsA', 'qsC.alt']).\nBreak #1 (between tokens 0 and 1): right glyph differs in isolation (outline) —\n  whole run: [('qsC.alt', (0, 0, 500))]\n  split:     [('qsC', (0, 0, 500))]\n{tail}"
        )
    );
    assert_eq!(
        messages[2],
        format!(
            "[isolation.otf] Isolation check failed for run '\\ue650\\ue653' in '·A | ·D' (shaped: ['qsA', 'qsD.alt']).\nBreak #1 (between tokens 0 and 1): right glyph differs in isolation (position) —\n  whole run: [('qsD.alt', (0, 0, 550))]\n  split:     [('qsD', (0, 0, 500))]\n{tail}"
        )
    );
    assert!(messages[4].contains("in '·A ? ·D'") && messages[4].contains("(position)"));
}

/// The crate's answer for the golden inputs is the golden answer (the module docstring says where it comes from).
#[test]
fn the_crate_gives_the_golden_answer() {
    let golden = fixture("golden");
    let arguments = vec![
        "check-pins".to_owned(),
        word(&golden),
        "--pages=pins.html,pins-mutated.html".to_owned(),
        format!("--senior={}", word(&mini_font())),
        format!(
            "--glyph-facts={}",
            word(&golden.join("mini.glyph-facts.json"))
        ),
        format!("--junior={}", word(&mini_font())),
    ];
    let ours = answer(&run(&arguments));
    let text =
        std::fs::read_to_string(golden.join("answer.json")).expect("the golden answer reads");
    let theirs: Value = serde_json::from_str(&text).expect("the golden answer is JSON");
    let (ours, theirs) = (
        ours["pins"].as_array().expect("pins"),
        theirs["pins"].as_array().expect("pins"),
    );
    assert_eq!(ours.len(), theirs.len());
    for (mine, golden) in ours.iter().zip(theirs) {
        assert_eq!(mine, golden);
    }
}

fn statuses(answer: &Value) -> Vec<&str> {
    answer["pins"]
        .as_array()
        .expect("a list of pins")
        .iter()
        .map(|pin| pin["status"].as_str().expect("a status"))
        .collect()
}

/// A pass, a failure, a pending failure, a pending pin that passes, a modifier outside the vocabulary, and a Junior run skipped for the reason given, each in the Python checker's words.
#[test]
fn pins_check_against_the_mini_font() {
    let arguments = page(
        "outcomes",
        &[
            "<span data-expect=\"·Tea ~b~ ·Utter\">\u{e652}\u{e67a}</span>",
            "<span data-expect=\"·Tea | ·Utter\">\u{e652}\u{e67a}</span>",
            "<td data-expect=\"·Tea | ·Utter\" data-expect-pending=\"why\">\u{e652}\u{e67a}</td>",
            "<dd data-expect=\"·Tea ~b~ ·Utter\" data-expect-pending=\"why\">\u{e652}\u{e67a}</dd>",
            "<span data-expect=\"·Tea.noentry | ·Utter\">\u{e652}\u{e67a}</span>",
            "<span data-expect=\"·Tea ~b~ ·Utter\"><span class=\"force-junior\">\u{e652}\u{e67a}</span></span>",
        ],
        &["--skip-reason=junior:no Junior here"],
    );
    let answer = answer(&run(&arguments));
    assert_eq!(answer["format"], "ams-pin-answer/1");
    assert_eq!(
        statuses(&answer),
        [
            "pass",
            "fail",
            "pending",
            "pending-passes",
            "invalid",
            "pass"
        ]
    );
    let pins = &answer["pins"];
    let failure = pins[1]["errors"][0].as_str().expect("a failure message");
    assert!(
        failure.starts_with(
            "[Senior-Regular.otf] No interpretation matched for run '\\ue652\\ue67a' in '·Tea | ·Utter' (shaped: ["
        ),
        "{failure}"
    );
    assert!(
        failure.contains("\n  Interpretation 1: Connection 0: expected break between "),
        "{failure}"
    );
    assert_eq!(
        pins[4]["vocabulary"][0],
        "page.html:5: unknown modifier .noentry: doc/data-expect.md lists the vocabulary (`check.MODIFIER_FORMS`)"
    );
    assert_eq!(pins[5]["checked_runs"], 0);
    assert_eq!(
        pins[5]["skipped_runs"][0],
        "junior run '\\ue652\\ue67a': no Junior here"
    );
    assert_eq!(pins[5]["runs"][0]["font"], "junior");
    assert_eq!(pins[2]["pending"], "why");
}

/// A trait read without a sidecar is a vocabulary fault; with one, a trait and `.∅` read it; a sidecar of another format is refused. The mini font shapes ·Pea and ·Tea alone as their `full` cells.
#[test]
fn the_sidecar_answers_traits_and_the_isolated_glyph() {
    let pins = [
        "<span data-expect=\"·Pea.half\">\u{e650}</span>",
        "<span data-expect=\"·Pea.∅\">\u{e650}</span>",
        "<span data-expect=\"·Tea.∅\">\u{e652}</span>",
        "<span data-expect=\"·Tea.half\">\u{e652}</span>",
    ];
    let bare = answer(&run(&page("no-sidecar", &pins, &[])));
    assert_eq!(
        statuses(&bare),
        ["invalid", "invalid", "invalid", "invalid"]
    );
    assert_eq!(
        bare["pins"][0]["vocabulary"][0],
        "page.html:1: modifier .half is read from the glyph-facts sidecar, and Senior-Regular.otf has none"
    );
    let root = scratch("sidecar-facts");
    let facts = root.join("facts.json");
    std::fs::write(
        &facts,
        r#"{"format": "ams-glyph-facts/1", "glyphs": {"qsPea.full": {"isolated": true}, "qsTea.full": {"traits": ["half"]}}}"#,
    )
    .expect("the sidecar writes");
    let flag = format!("--glyph-facts={}", word(&facts));
    let read = answer(&run(&page("sidecar", &pins, &[&flag])));
    assert_eq!(statuses(&read), ["fail", "pass", "fail", "pass"]);
    assert!(
        read["pins"][2]["errors"][0]
            .as_str()
            .expect("a failure")
            .ends_with(
                "Interpretation 1: Glyph 0: expected the isolated form of qsTea, got 'qsTea.full'"
            )
    );
    std::fs::write(&facts, r#"{"format": "ams-glyph-facts/0", "glyphs": {}}"#)
        .expect("the sidecar writes");
    let refused = run(&page("old-sidecar", &pins, &[&flag]));
    assert_eq!(refused.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&refused.stderr);
    assert!(
        stderr.contains("is not an ams-glyph-facts/1 document"),
        "{stderr}"
    );
}

/// A font with no `curs` lookups is refused as the Senior in `classify.py`'s words, and checked for glyph identity alone with `--glyphs-only`.
#[test]
fn a_font_without_cursive_lookups_is_held_to_glyph_identity_only_when_asked() {
    let root = scratch("no-curs");
    std::fs::write(
        root.join("page.html"),
        "<span data-expect=\"\\0 | \\1\">01</span>",
    )
    .expect("the page writes");
    let mut arguments = words(&["check-pins", &word(&root), "--pages=page.html"]);
    arguments.push(format!("--senior={}", word(&departure_mono())));
    let refused = run(&arguments);
    assert_eq!(refused.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&refused.stderr);
    assert!(
        stderr.contains("font has no GPOS 'curs' feature"),
        "{stderr}"
    );
    arguments.push("--glyphs-only".to_owned());
    assert_eq!(statuses(&answer(&run(&arguments))), ["pass"]);
}

#[test]
fn expressions_parse_from_standard_input() {
    let mut child = Command::new(SWEEP)
        .args(["parse-expect", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    child
        .stdin
        .take()
        .expect("a pipe")
        .write_all("\"·Day+?Utter ~x~ \\\\=\"\n\"◊tab\"\n".as_bytes())
        .expect("the expressions write");
    let output = child.wait_with_output().expect("the binary answers");
    let answer = answer(&output);
    assert_eq!(answer["format"], "ams-expect-answer/1");
    let parse = &answer["parses"][0];
    assert_eq!(parse["tokens"][0]["lig_mode"], "maybe");
    assert_eq!(parse["tokens"][1]["base"], "equal");
    assert_eq!(
        parse["connections"][0],
        serde_json::json!({"kind": "height", "y": 5})
    );
    assert_eq!(answer["parses"][1]["error"], "Unknown lozenge name: ◊tab");
}

/// A usage mistake exits 2; a page or a font that does not read exits 1 with a message.
#[test]
fn mistakes_exit_as_the_contract_says() {
    for arguments in [
        vec!["check-pins"],
        vec!["check-pins", "a", "b"],
        vec!["check-pins", ".", "--glyphs-only"],
        vec!["check-pins", ".", "--glyph-facts=f.json"],
        vec!["check-pins", ".", "--skip-reason=mono:why"],
        vec!["parse-expect"],
        vec!["parse-expect", "a", "b"],
    ] {
        let output = run(&words(&arguments));
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
    }
    let root = scratch("missing");
    let missing = run(&words(&["check-pins", &word(&root), "--pages=absent.html"]));
    assert_eq!(missing.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&missing.stderr).contains("absent.html"));
    std::fs::write(root.join("page.html"), "").expect("the page writes");
    let bad_font = run(&words(&[
        "check-pins",
        &word(&root),
        "--pages=page.html",
        "--senior=/nonexistent/font.otf",
    ]));
    assert_eq!(bad_font.status.code(), Some(1));
    std::fs::write(
        root.join("page.html"),
        "<p>\n<span data-expect=\"·Pea\">&bogus;</span>",
    )
    .expect("the page writes");
    let refused = run(&words(&["check-pins", &word(&root), "--pages=page.html"]));
    assert_eq!(refused.status.code(), Some(1));
    assert_eq!(
        String::from_utf8_lossy(&refused.stderr),
        "ams-sweep: page.html:2: a character reference this scanner does not read: &bogus;\n"
    );
}
