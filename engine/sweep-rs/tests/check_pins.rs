//! Tests of `check-pins`, `parse-glyph-names` and `check-texts` through the command line: arguments, pages and requests in; exit status, the answer on stdout, and stderr out. The fonts are the mini bundle's Senior (`engine/review/fixtures/mini/Senior-Regular.otf`), whose cursive lookups the checker reads, Departure Mono (`reference/DepartureMono-Regular.otf`), which has none, and `tests/fixtures/isolation.otf`, which `tests/fixtures/make_fonts.py` writes for the break-isolation check.
//!
//! The golden inputs (`tests/fixtures/golden/`) are the pins of the pin pages as they stood at commit 3c023dee, one a line, each with its own stylistic sets, pending reason and runs, in `pins.html`; a copy with each expect string mutated (a connection changed, a join made a break, a modifier added or dropped, a ligature claimed, split or made a maybe) in `pins-mutated.html`; and a sidecar for the mini font made from the spec's traits in `mini.glyph-facts.json`. The golden answer (`answer.json`) is the crate's for both pages against the mini font, read for its joins with that sidecar, the same font standing in for the Junior, written one pin a line with each pin's keys in the answer's order. An answer that changes on purpose is written again from the crate's own: `AMS_WRITE_PIN_GOLDEN=1 cargo test --manifest-path engine/sweep-rs/Cargo.toml --test check_pins the_crate_gives_the_golden_answer` writes the file in that layout instead of comparing, so the change shows in its diff.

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

/// Each pin's one message: its vocabulary faults, then its failures, a line each.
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

/// A feature the font lacks fails the run before it is shaped; a modifier outside the vocabulary is a fault even on a pending pin; and of two pins that cannot both hold, a break and an x-height join of ·Pea·Tea, the one the font contradicts fails, and is an expected failure when pending, while the other passes, and passes while pending.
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
        "page.html:2: unknown modifier .noentry: doc/data-expect.md lists the vocabulary (`pin_check::modifier_holds`)"
    );
    let contradicted = "[Senior-Regular.otf] No interpretation matched for run '\\ue650\\ue652' in '·Pea ~x~ ·Tea' (shaped: ['qsPea.full', 'qsTea.full']; junctions: ['break']).\n  Interpretation 1: Connection 0: expected join at y=5 between qsPea.full and qsTea.full, got 'break'";
    assert_eq!(messages[3], contradicted);
    assert_eq!(messages[5], contradicted);
}

/// A pin whose expect string does not fit its text is `invalid` with one fault and no run checked, and so is a run holding more maybe-ligatures than the checker reads, whose run was checked.
#[test]
fn a_pin_that_does_not_fit_or_holds_too_many_maybe_ligatures_is_invalid() {
    let past_bound = vec!["·Day+?Utter"; 17].join(" ");
    let long_text = "\u{e653}\u{e67a}".repeat(17);
    let answer = answer(&run(&page(
        "misfits",
        &[
            "<span data-expect=\"·Day+Utter\">\u{e653}</span>",
            &format!("<span data-expect=\"{past_bound}\">{long_text}</span>"),
        ],
        &[],
    )));
    assert_eq!(statuses(&answer), ["invalid", "invalid"]);
    let pins = &answer["pins"];
    assert_eq!(
        pins[0]["vocabulary"],
        serde_json::json!([
            "page.html:1: '·Day+Utter' does not fit its text: Token {'base': 'qsDay', 'lig_base': 'qsUtter', 'lig_mode': None, 'variants': [], 'neg_variants': [], 'exact_glyph': False} overruns text at char 1"
        ])
    );
    assert_eq!(pins[0]["checked_runs"], 0);
    let fault = pins[1]["vocabulary"][0].as_str().expect("a fault");
    assert!(
        fault.starts_with("page.html:2: '·Day+?Utter ·Day+?Utter")
            && fault.ends_with(
                "' does not fit run '\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a\\ue653\\ue67a': the run holds 17 maybe-ligatures, and the checker reads at most 16 in one run"
            ),
        "{fault}"
    );
    assert_eq!(pins[1]["checked_runs"], 1);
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

/// Asks `the_crate_gives_the_golden_answer` to write the golden answer from the crate's in place of comparing the two.
const WRITE_GOLDEN: &str = "AMS_WRITE_PIN_GOLDEN";

/// The keys of a pin and of a run, in the order the answer writes them, which the golden file keeps.
const PIN_KEYS: [&str; 12] = [
    "page",
    "line",
    "text",
    "expect",
    "features",
    "runs",
    "pending",
    "status",
    "errors",
    "vocabulary",
    "checked_runs",
    "skipped_runs",
];
const RUN_KEYS: [&str; 3] = ["font", "text", "features"];

/// One JSON object with `keys` in order, each value as serde_json writes it, the runs' objects in [`RUN_KEYS`]' order.
fn ordered(value: &Value, keys: &[&str]) -> String {
    let fields: Vec<String> = keys
        .iter()
        .map(|key| {
            let field = &value[*key];
            let written = if *key == "runs" {
                let runs: Vec<String> = field
                    .as_array()
                    .expect("a list of runs")
                    .iter()
                    .map(|run| ordered(run, &RUN_KEYS))
                    .collect();
                format!("[{}]", runs.join(","))
            } else {
                serde_json::to_string(field).expect("a value writes")
            };
            format!(
                "{}:{written}",
                serde_json::to_string(key).expect("a key writes")
            )
        })
        .collect();
    format!("{{{}}}", fields.join(","))
}

/// The crate's answer for the golden inputs is the golden answer, or, with [`WRITE_GOLDEN`] set, is written as it: one pin a line, its keys in the answer's order, its strings as serde_json writes them (the module docstring says what the inputs are).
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
    if std::env::var_os(WRITE_GOLDEN).is_some() {
        let pins: Vec<String> = ours["pins"]
            .as_array()
            .expect("pins")
            .iter()
            .map(|pin| ordered(pin, &PIN_KEYS))
            .collect();
        std::fs::write(
            golden.join("answer.json"),
            format!(
                "{{\"format\":{},\"pins\":[\n{}\n]}}\n",
                ours["format"],
                pins.join(",\n")
            ),
        )
        .expect("the golden answer writes");
        return;
    }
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

/// A pass, a failure, a pending failure, a pending pin that passes, a modifier outside the vocabulary, and a Junior run skipped for the reason given, each with its message.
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
        "page.html:5: unknown modifier .noentry: doc/data-expect.md lists the vocabulary (`pin_check::modifier_holds`)"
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

/// A font with no `curs` lookups is refused as the Senior, and checked for glyph identity alone with `--glyphs-only`.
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

/// A usage mistake exits 2; a page or a font that does not read exits 1 with a message.
#[test]
fn mistakes_exit_as_the_contract_says() {
    for arguments in [
        vec!["check-pins"],
        vec!["check-pins", "a", "b"],
        vec!["check-pins", ".", "--glyphs-only"],
        vec!["check-pins", ".", "--glyph-facts=f.json"],
        vec!["check-pins", ".", "--skip-reason=mono:why"],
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

/// Runs the binary with `arguments`, `input` on its standard input.
fn run_with_input(arguments: &[String], input: &str) -> Output {
    let mut child = Command::new(SWEEP)
        .args(arguments)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    child
        .stdin
        .take()
        .expect("a pipe")
        .write_all(input.as_bytes())
        .expect("the input writes");
    child.wait_with_output().expect("the binary answers")
}

/// A sidecar for the mini font under a scratch directory: ·Pea's `full` cell is isolated and ·Tea's has the `half` trait and a bound bitmap.
fn mini_facts(name: &str) -> PathBuf {
    let facts = scratch(name).join("facts.json");
    std::fs::write(
        &facts,
        r#"{"format": "ams-glyph-facts/1", "glyphs": {"qsPea.full": {"isolated": true}, "qsTea.full": {"traits": ["half"], "bitmap": "reaches-way-back"}}}"#,
    )
    .expect("the sidecar writes");
    facts
}

/// `check-texts` over the mini font with a sidecar, the requests one a line.
fn check_texts(name: &str, requests: &[&str], extra: &[&str]) -> Output {
    let mut arguments = vec![
        "check-texts".to_owned(),
        word(&mini_font()),
        "-".to_owned(),
        format!("--glyph-facts={}", word(&mini_facts(name))),
    ];
    arguments.extend(words(extra));
    run_with_input(&arguments, &format!("{}\n", requests.join("\n")))
}

/// The any-of check passes on the first candidate that matches, giving the failure of each one tried before it, and when none matches it gives every candidate's failure, in the words the pin checker gives for a run.
#[test]
fn the_text_check_passes_on_any_candidate_and_lists_every_attempt() {
    let answer = answer(&check_texts(
        "texts-any-of",
        &[
            r#"{"text": "\ue652\ue67a", "features": [], "kern": true, "expects": ["·Tea | ·Utter", "·Tea ~b~ ·Utter", "·Tea ~x~ ·Utter"]}"#,
            r#"{"text": "\ue652\ue67a", "features": [], "kern": true, "expects": ["·Tea | ·Utter", "·Tea ~x~ ·Utter"]}"#,
            r#"{"text": "\ue652\ue67a", "features": ["ss02"], "kern": true, "expects": ["·Tea ~b~ ·Utter"]}"#,
        ],
        &[],
    ));
    assert_eq!(answer["format"], "ams-text-answer/1");
    let texts = answer["texts"].as_array().expect("a list of texts");
    assert_eq!(
        (&texts[0]["match"], &texts[1]["match"]),
        (&serde_json::json!(1), &Value::Null)
    );
    let failures = |text: &Value| -> Vec<String> {
        text["failures"]
            .as_array()
            .expect("a list of failures")
            .iter()
            .map(|failure| failure.as_str().expect("a failure").to_owned())
            .collect()
    };
    let broken = "[Senior-Regular.otf] No interpretation matched for run '\\ue652\\ue67a' in '·Tea | ·Utter' (shaped: ['qsTea.full.ex-y0', 'qsUtter.mono.en-y0']; junctions: ['y0']).\n  Interpretation 1: Connection 0: expected break between qsTea.full.ex-y0 and qsUtter.mono.en-y0, got 'y0'";
    assert_eq!(failures(&texts[0]), [broken]);
    let all = failures(&texts[1]);
    assert_eq!(all.len(), 2);
    assert_eq!(all[0], broken);
    assert!(
        all[1].ends_with(
            "expected join at y=5 between qsTea.full.ex-y0 and qsUtter.mono.en-y0, got 'y0'"
        ),
        "{}",
        all[1]
    );
    assert_eq!(
        failures(&texts[2]),
        [
            "[Senior-Regular.otf] the font has no ss02, which run '\\ue652\\ue67a' of '·Tea ~b~ ·Utter' turns on"
        ]
    );
}

/// A text's slots, clusters, positions and junctions are the checker's shaping, and the glyph table gives each glyph the texts hold, in the order they first appear, with its name's parse, its sidecar facts and its outline's number; with `--glyphs-only` every junction between glyphs is a break, and without a sidecar the facts are null.
#[test]
fn the_text_check_answers_each_texts_shaping_and_glyphs() {
    let requests = [
        r#"{"text": "\ue652\ue67a", "features": [], "kern": true, "expects": []}"#,
        r#"{"text": "\ue650\ue650\ue652", "features": [], "kern": false, "expects": []}"#,
    ];
    let shaped = answer(&check_texts("texts-shaping", &requests, &[]));
    let first = &shaped["texts"][0];
    assert_eq!(
        first["names"],
        serde_json::json!(["qsTea.full.ex-y0", "qsUtter.mono.en-y0"])
    );
    assert_eq!(first["clusters"], serde_json::json!([0, 1]));
    assert_eq!(first["junctions"], serde_json::json!(["y0"]));
    assert_eq!(first["positions"].as_array().expect("positions").len(), 2);
    assert_eq!(
        (&first["match"], &first["failures"]),
        (&Value::Null, &serde_json::json!([]))
    );
    let glyphs = shaped["glyphs"].as_object().expect("a glyph table");
    let mut order: Vec<&str> = Vec::new();
    for text in shaped["texts"].as_array().expect("texts") {
        for name in text["names"].as_array().expect("names") {
            let name = name.as_str().expect("a name");
            if !order.contains(&name) {
                order.push(name);
            }
        }
    }
    assert_eq!(glyphs.keys().map(String::as_str).collect::<Vec<_>>(), order);
    let tea = &glyphs["qsTea.full.ex-y0"];
    assert_eq!(
        tea["name"],
        serde_json::json!({"base": "qsTea", "stance": "full", "entry": null, "exit": 0, "adjustments": [], "features": [], "locked": false})
    );
    assert_eq!(
        tea["facts"],
        serde_json::json!({"traits": [], "bitmap": null, "isolated": false})
    );
    assert_eq!(tea["outline"], 0);
    let outlines: Vec<u64> = order
        .iter()
        .map(|name| {
            glyphs[*name]["outline"]
                .as_u64()
                .expect("an outline number")
        })
        .collect();
    let mut highest = 0;
    for number in &outlines {
        assert!(*number <= highest, "{outlines:?}");
        highest = highest.max(number + 1);
    }
    let identity = answer(&run_with_input(
        &words(&["check-texts", &word(&mini_font()), "-", "--glyphs-only"]),
        &format!("{}\n", requests[0]),
    ));
    assert_eq!(
        identity["texts"][0]["junctions"],
        serde_json::json!(["break"])
    );
    assert_eq!(identity["glyphs"]["qsTea.full.ex-y0"]["facts"], Value::Null);
}

/// A request line that is not one, an empty text, a feature named twice, candidates with `kern` off, a candidate the grammar refuses and one that names a modifier outside the vocabulary exit 1 with a message naming the request; a usage mistake exits 2.
#[test]
fn the_text_check_refuses_what_it_cannot_answer() {
    for (request, message) in [
        (
            r#"{"text": "\ue650"}"#,
            "request 1 is not an object of exactly text, features, kern and expects, each once",
        ),
        (
            r#"{"text": "", "features": [], "kern": true, "expects": []}"#,
            "request 1 has an empty text",
        ),
        (
            r#"{"text": "\ue650", "features": ["ss03", "ss03"], "kern": true, "expects": []}"#,
            "request 1 names the feature ss03 twice, at 0 and 1",
        ),
        (
            r#"{"text": "\ue650", "features": [], "kern": false, "expects": ["·Pea"]}"#,
            "request 1 turns kern off and gives candidates",
        ),
        (
            r#"{"text": "\ue650", "features": [], "kern": true, "expects": ["·Pea·Tea"]}"#,
            "request 1, candidate '·Pea·Tea': Expected connection operator at pos 4: '·Tea'",
        ),
        (
            r#"{"text": "\ue650", "features": [], "kern": true, "expects": ["·Pea.noentry"]}"#,
            "request 1, candidate '·Pea.noentry': unknown modifier .noentry",
        ),
    ] {
        let output = check_texts("texts-refused", &[request], &[]);
        assert_eq!(output.status.code(), Some(1), "{request}");
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert!(stderr.contains(message), "{request}: {stderr}");
    }
    for arguments in [
        vec!["check-texts"],
        vec!["check-texts", "font.otf"],
        vec!["check-texts", "font.otf", "-", "--glyph-facts="],
        vec!["parse-glyph-names"],
        vec!["parse-glyph-names", "a", "b"],
    ] {
        assert_eq!(
            run(&words(&arguments)).status.code(),
            Some(2),
            "{arguments:?}"
        );
    }
}

#[test]
fn glyph_names_parse_from_standard_input() {
    let answer = answer(&run_with_input(
        &words(&["parse-glyph-names", "-"]),
        "\"qsMay.loop.en-y0.ex-y5.en-ext-1\"\n\"qsMay.ss10\"\n\"qsMay.ss03.loop\"\n",
    ));
    assert_eq!(answer["format"], "ams-glyph-name-answer/1");
    assert_eq!(
        answer["names"][0],
        serde_json::json!({"base": "qsMay", "stance": "loop", "entry": 0, "exit": 5, "adjustments": ["en-ext-1"], "features": [], "locked": false})
    );
    assert_eq!(answer["names"][1]["features"], serde_json::json!(["ss10"]));
    assert_eq!(
        answer["names"][2]["error"],
        "'qsMay.ss03.loop' is a raw glyph's copy with parts after its sets and lock"
    );
}
