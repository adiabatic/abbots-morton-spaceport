//! `ams-build glyph-chain` with an `emit` request, through its command line: the texts it writes and answers, the shipped-order contexts, its timings, its refusals and the requests it refuses ([`emit`'s module docs](../src/emit.rs) specify them).
//!
//! The fixtures, which `tests/fixtures/make_emit_fixtures.py` writes and describes, each a spec dump, the request's fields the dump leaves out (`extras.json`) and its configurations' tables (`head-<config>.txt`, the head file's line unpacked, and `joins-<config>.tsv`):
//!
//! - `letters`: the glyph chain's `letters` dump (`tests/fixtures/glyph-chain/letters/`), its tables under all six settlement configurations and its extras less two kern records (`tests/fixtures/emit/letters/`). ·Tea's marker copies for `ss02`, `ss03` and `ss05` and ·It's for `ss04` are renamed into the configurations that set them, ·It is a Short letter the namer dot lowers before, a cosmetic set redraws ·It, ·Tea kerns before ·Pea, and the full extras' ·It and `stops` group kern before ·Tea, which the kern lookup refuses.
//! - `marked`: the glyph chain's `marked` fixture as it is, under `default`, whose alphabet forms the ligature ·Day+Utter and kerns five marks.
//! - `narrowed`: six runes of the rune files under `default`, `ss04` and `ss03+ss05` (`tests/fixtures/emit/narrowed/`), each table cut to some of its rules: ·See+Utter forms under a guard whose blocking followers make the class `@qs_form_guard_qsSee_qsUtter`, `ss04`'s table names a marker tag (`qsLow@ss03`), and the rows carry joint rows and lookahead slots past the first.
//! - `every-set`: six runes of the rune files and the one table that covers every combination of the stylistic sets (`tests/fixtures/emit/every-set/`), whose rules ship in place of the configurations': its raw labels name a letter's sets (`qsTea@ss03_ss05`), and the emission spells them as the marker copies. `engine/test_every_set_emission.py` compiles what it emits and shapes it under every combination.
//!
//! The expected texts under `tests/golden/emit/<fixture>/` are the crate's own output, and what they say is held elsewhere too: a font compiled from an emission holds its plan (`tests/readback.rs`, engine/test_mini_fonts.py), shapes as settlement does (the sweeps, engine/test_every_set_emission.py), and ships every rule of its tables once (engine/test_emission.py). A change that means to move the texts writes them again, `tests/golden/emit/units/hand.fea` of `emit_gsub.rs`'s unit tests among them, with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test emit
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --bin ams-build the_hand_tables
//! ```
//!
//! and every difference read against the change before it is kept.

mod support;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
/// The namer dot's mid-word glyphs the requests name, some Latin letters and a digit.
const MIDWORD: [&str; 4] = ["a", "A", "eacute", "one"];
const SETTLEMENT: [&str; 6] = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];
/// Each emitted text with the file it is written to.
const TEXTS: [(&str, &str); 6] = [
    ("substitution", "substitution.fea"),
    ("cursive", "cursive.fea"),
    ("kern", "kern.fea"),
    ("behavior_classes", "behavior_classes.json"),
    ("emitted_order", "emitted-order.tsv"),
    ("plan", "plan.json"),
];
const WINDOWS_MARKER: &str = "# ams-windows/3\t";

/// A fixture: its name, its dump, its extras, the directory holding its tables, its configurations and the stamp its head lines carry.
struct Fixture {
    name: &'static str,
    dump: &'static str,
    extras: &'static str,
    tables: &'static str,
    configs: &'static [&'static str],
    stamp: &'static str,
}

const LETTERS: Fixture = Fixture {
    name: "letters",
    dump: "tests/fixtures/glyph-chain/letters/spec.json",
    extras: "tests/fixtures/emit/letters/extras.json",
    tables: "tests/fixtures/emit/letters",
    configs: &SETTLEMENT,
    stamp: "emit-cli",
};

const MARKED: Fixture = Fixture {
    name: "marked",
    dump: "tests/fixtures/glyph-chain/marked/spec.json",
    extras: "tests/fixtures/glyph-chain/marked/extras.json",
    tables: "tests/fixtures/glyph-chain/marked",
    configs: &["default"],
    stamp: "glyph-chain-cli",
};

const NARROWED: Fixture = Fixture {
    name: "narrowed",
    dump: "tests/fixtures/emit/narrowed/spec.json",
    extras: "tests/fixtures/emit/narrowed/extras.json",
    tables: "tests/fixtures/emit/narrowed",
    configs: &["default", "ss04", "ss03+ss05"],
    stamp: "emit-cli",
};

/// The table that covers every combination of the stylistic sets, and the fixture of it.
const EVERY_SET_TABLE: &str = "every-set";
const EVERY_SET: Fixture = Fixture {
    name: "every-set",
    dump: "tests/fixtures/emit/every-set/spec.json",
    extras: "tests/fixtures/emit/every-set/extras.json",
    tables: "tests/fixtures/emit/every-set",
    configs: &[EVERY_SET_TABLE],
    stamp: "emit-cli",
};

/// The `letters` dump's extras with every kern record, two of which the kern lookup refuses.
const LETTERS_WHOLE_EXTRAS: &str = "tests/fixtures/glyph-chain/letters/extras.json";

impl Fixture {
    fn file(&self, directory: &str, name: &str) -> String {
        read(&manifest(&format!("{directory}/{name}")))
    }

    fn head_line(&self, config: &str) -> String {
        let line = self.file(self.tables, &format!("head-{config}.txt"));
        if line.starts_with(WINDOWS_MARKER) {
            line
        } else {
            format!("{WINDOWS_MARKER}{line}\n")
        }
    }

    /// A scratch directory holding the fixture's spec and every configuration's tables, `edit` applied to each configuration's head line first.
    fn build(&self, run: &str, edit: &dyn Fn(&str, &mut Value)) -> PathBuf {
        let directory = support::scratch("emit", run);
        std::fs::write(directory.join("spec.json"), read(&manifest(self.dump))).expect("writable");
        for config in self.configs {
            let line = self.head_line(config);
            let mut head: Value = serde_json::from_str(
                line.strip_prefix(WINDOWS_MARKER)
                    .expect("a head line")
                    .trim_end(),
            )
            .expect("JSON");
            edit(config, &mut head);
            let line = format!("{WINDOWS_MARKER}{head}\n");
            let joins = self.file(self.tables, &format!("joins-{config}.tsv"));
            support::write_tables(&directory, config, &line, &joins, self.stamp);
        }
        directory
    }

    /// The request over the tables under `directory` with the fixture's extras, every chain file written nowhere, every emitted text written under `directory` and the contexts answered.
    fn request(&self, directory: &Path) -> Value {
        self.request_with(directory, self.extras)
    }

    /// The request with the extras at `extras`.
    fn request_with(&self, directory: &Path, extras: &str) -> Value {
        let mut request = json!({
            "format": "ams-glyph-chain-request/1",
            "inputs": self.stamp,
            "tables": self.configs.iter().map(|config| support::table_entry(directory, config)).collect::<Vec<_>>(),
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "emit": {
                "midword": MIDWORD,
                "outputs": {},
                "answered": [],
                "contexts": true,
            },
        });
        let extras: Value =
            serde_json::from_str(&read(&manifest(extras))).expect("the extras parse");
        for (key, value) in extras.as_object().expect("the extras are an object") {
            request[key] = value.clone();
        }
        if self.configs == [EVERY_SET_TABLE] {
            request["emit"]["ships"] = json!(EVERY_SET_TABLE);
        }
        for (field, file) in TEXTS {
            request["emit"]["outputs"][field] =
                json!(directory.join(file).to_str().expect("Unicode"));
        }
        request
    }

    /// Holds `actual` to the golden file `file`, or writes it there with `AMS_BLESS_GOLDEN` set.
    fn expect_golden(&self, file: &str, actual: &str) {
        let path = manifest(&format!("tests/golden/emit/{}/{file}", self.name));
        if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
            std::fs::create_dir_all(path.parent().expect("a golden has a directory"))
                .expect("makeable");
            std::fs::write(&path, actual).expect("writable");
            return;
        }
        assert_eq!(actual, read(&path), "{}/{file}", self.name);
    }
}

fn no_edit(_: &str, _: &mut Value) {}

/// Runs the binary over `request` and the spec under `directory`, with `flags`.
fn run(directory: &Path, request: &Value, flags: &[&str]) -> Output {
    std::fs::write(directory.join("request.json"), request.to_string()).expect("writable");
    let path = |name: &str| directory.join(name).to_str().expect("Unicode").to_owned();
    Command::new(BUILD)
        .arg("glyph-chain")
        .arg(path("spec.json"))
        .arg(path("request.json"))
        .args(flags)
        .output()
        .expect("the binary this crate just built runs")
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

fn answer(output: &Output) -> Value {
    assert!(output.status.success(), "{}", text(&output.stderr));
    serde_json::from_slice(&output.stdout).expect("JSON")
}

/// Writes every text and holds each, and each context, to its golden; returns the answer.
fn whole(fixture: &Fixture) -> Value {
    let directory = fixture.build(&format!("whole-{}", fixture.name), &no_edit);
    let output = run(&directory, &fixture.request(&directory), &[]);
    let answer = answer(&output);
    assert_eq!(text(&output.stderr), "");
    for (_, file) in TEXTS {
        fixture.expect_golden(file, &read(&directory.join(file)));
    }
    let contexts = answer["emission"]["contexts"]
        .as_object()
        .expect("an object");
    assert_eq!(
        contexts.keys().collect::<Vec<_>>(),
        fixture.configs.to_vec()
    );
    for (config, context) in contexts {
        fixture.expect_golden(
            &format!("context-{config}.tsv"),
            context.as_str().expect("text"),
        );
    }
    assert_eq!(answer["emission"]["texts"], json!({}));
    answer
}

fn counts(answer: &Value) -> (u64, u64) {
    (
        answer["emission"]["gsub_rule_count"]
            .as_u64()
            .expect("a count"),
        answer["emission"]["kern_rules"].as_u64().expect("a count"),
    )
}

/// The letters fixture folds six configurations into one lookup: ·Tea's and ·It's marker lookups and the renames that reach them, the namer dot before ·It, ·It's cosmetic copy, and ·It's kerning before ·Tea.
#[test]
fn the_letters_fixture_emits_every_text_over_six_configurations() {
    let answer = whole(&LETTERS);
    let golden = |file: &str| read(&manifest(&format!("tests/golden/emit/letters/{file}")));
    let substitution = golden("substitution.fea");
    for needle in [
        "lookup qs_ss03_marker {",
        "    sub qsTea.ss02 by qsTea.ss02_ss03;",
        "lookup qs_namer_dot_word_start {",
        "@qs_namer_midword = [A a eacute one];",
        "    sub qsIt.sole by qsIt.sole.ss06;",
        "feature ss10 {",
    ] {
        assert!(substitution.contains(needle), "{needle}");
    }
    assert!(golden("kern.fea").contains("feature kern {"));
    let plan: Value = serde_json::from_str(&golden("plan.json")).expect("JSON");
    let (rows, kern_rules) = counts(&answer);
    assert_eq!(plan["gsub"]["rule_count"], json!(rows));
    assert_eq!(
        plan["gsub"]["settle_rules"]
            .as_array()
            .expect("a list")
            .len(),
        usize::try_from(rows).expect("small")
    );
    assert_eq!(
        plan["kern"].as_array().expect("a list").len(),
        usize::try_from(kern_rules).expect("small")
    );
    let order = golden("emitted-order.tsv");
    assert_eq!(
        order.lines().count() - 2,
        usize::try_from(rows).expect("small")
    );
    assert!(golden("context-ss03.tsv").contains("rename\tqsTea\tqsTea.ss03\n"));
    assert!(golden("context-default.tsv").contains("foreign\tqsTea.ss03_ss05.noentry\n"));
}

/// The marked alphabet forms its ligature in the formation lookup and kerns its marks.
#[test]
fn the_marked_fixture_emits_its_ligature_and_its_marks_kerning() {
    let answer = whole(&MARKED);
    let substitution = read(&manifest("tests/golden/emit/marked/substitution.fea"));
    assert!(substitution.contains("qsDay_qsUtter;"));
    assert!(counts(&answer).1 > 0);
}

/// The narrowed fixture's guard makes a class of the followers that block ·See+Utter; its `ss04` table's marker tag is spelled as ·Low's `ss03` copy in a row that table ships; and its rows carry joint comments and lookahead slots past the first.
#[test]
fn the_narrowed_fixture_emits_its_guard_class_its_tag_and_its_deep_rows() {
    let answer = whole(&NARROWED);
    let golden = |file: &str| read(&manifest(&format!("tests/golden/emit/narrowed/{file}")));
    let substitution = golden("substitution.fea");
    assert!(substitution.contains("@qs_form_guard_qsSee_qsUtter = [qsExam qsLow];\n"));
    assert!(
        substitution.contains("    ignore sub qsSee' qsUtter' @qs_form_guard_qsSee_qsUtter;\n")
    );
    assert!(substitution.contains("  # joint row | "));
    assert!(substitution.contains("_la2_"));
    let order = golden("emitted-order.tsv");
    let tagged: Vec<&str> = order
        .lines()
        .filter(|line| line.ends_with("ss04#37") && line.contains("qsLow.ss03"))
        .collect();
    assert_eq!(tagged.len(), 1, "{order}");
    assert!(
        answer["emission"]["gsub_rule_count"]
            .as_u64()
            .expect("a count")
            > 50
    );
}

/// The every-set fixture's labels that name a letter's sets reach the text as the marker copies the sets' own lookups make, in the inputs, the lookahead classes and the ZWNJ lock's outputs; no label of the table's own spelling is left in any text; and each row names its rule of the one table.
#[test]
fn the_every_set_fixture_ships_one_table_s_rules_as_the_marker_copies() {
    let answer = whole(&EVERY_SET);
    let golden = |file: &str| read(&manifest(&format!("tests/golden/emit/every-set/{file}")));
    let substitution = golden("substitution.fea");
    let head = EVERY_SET.head_line(EVERY_SET_TABLE);
    for (label, copy) in [
        ("\"qsTea@ss03\"", " qsTea.ss03' lookup "),
        ("\"qsTea@ss03_ss05\"", " qsTea.ss03_ss05' lookup "),
        ("\"qsTea@ss05.noentry\"", " qsTea.ss05.noentry' lookup "),
        ("\"qsIt@ss04\"", " qsIt.ss04' lookup "),
        ("\"qsOwe@ss07\"", " qsOwe.ss07' lookup "),
    ] {
        assert!(head.contains(label), "{label}");
        assert!(substitution.contains(copy), "{copy}");
    }
    for file in ["substitution.fea", "emitted-order.tsv", "plan.json"] {
        assert!(!golden(file).contains("qsTea@"), "{file}");
    }
    let rules = answer["emission"]["gsub_rule_count"]
        .as_u64()
        .expect("a count");
    let order = golden("emitted-order.tsv");
    let mut named: Vec<u64> = order
        .lines()
        .skip(2)
        .map(|line| {
            let (_, source) = line.rsplit_once("\tevery-set#").expect("one source");
            source.parse().expect("a rule's index")
        })
        .collect();
    named.sort_unstable();
    assert_eq!(named, (0..rules).collect::<Vec<_>>());
    let context = golden("context-every-set.tsv");
    assert!(context.contains("rename\tqsTea@ss03_ss05.noentry\tqsTea.ss03_ss05.noentry\n"));
    assert!(!context.contains("foreign"));
}

/// The table `every-set` listed beside a configuration's ships alone, and each listed table answers its context. It is no configuration: `kern.tsv` never names it, the summary counts its rules apart from the configurations', and the gates' note tells it from them. The same request without `ships` is refused, since that table folds with no other.
#[test]
fn the_every_set_table_never_folds_with_a_configuration_s() {
    let directory = EVERY_SET.build("every-set-beside", &no_edit);
    let head = EVERY_SET.head_line(EVERY_SET_TABLE);
    let joins = EVERY_SET.file(EVERY_SET.tables, "joins-every-set.tsv");
    support::write_tables(
        &directory,
        "default",
        &head.replace("\"config\":\"every-set\"", "\"config\":\"default\""),
        &joins.replace("config every-set", "config default"),
        EVERY_SET.stamp,
    );
    let mut request = EVERY_SET.request(&directory);
    request["tables"] = json!([
        support::table_entry(&directory, "default"),
        support::table_entry(&directory, EVERY_SET_TABLE),
    ]);
    request["answered"] = json!(["kern_tsv"]);
    let answered = answer(&run(&directory, &request, &[]));
    for (_, file) in TEXTS {
        EVERY_SET.expect_golden(file, &read(&directory.join(file)));
    }
    let contexts = answered["emission"]["contexts"]
        .as_object()
        .expect("an object");
    assert_eq!(
        contexts.keys().collect::<Vec<_>>(),
        ["default", EVERY_SET_TABLE]
    );
    let tsv = answered["texts"]["kern_tsv"].as_str().expect("a text");
    assert!(tsv.contains("\tdefault") && !tsv.contains(EVERY_SET_TABLE));
    let summary = &answered["summary"];
    assert_eq!(summary["configs"], json!(["default"]));
    let rules = &summary["every_set_rules"];
    assert!(rules.as_u64().is_some_and(|rules| rules > 0), "{rules}");
    assert_eq!(summary["rules_per_config"], json!({ "default": rules }));
    let note = summary["notes"][0].as_str().expect("a note");
    assert!(
        note.contains("1 configurations and the table for every combination of the stylistic sets"),
        "{note}"
    );
    request["emit"]["ships"] = Value::Null;
    let folded = answer(&run(&directory, &request, &[]));
    assert_eq!(
        folded["emission"],
        json!({"refused": ["EmitError", "every-set is among the configurations' tables, and it is not a configuration: its rules ship in place of theirs, never folded with them"]})
    );
}

/// Asked for in the answer, every text comes back as the bytes the file would hold, and no file is written.
#[test]
fn the_texts_can_be_answered_in_place_of_files() {
    let directory = LETTERS.build("answered", &no_edit);
    let mut request = LETTERS.request(&directory);
    for (field, _) in TEXTS {
        request["emit"]["outputs"][field] = Value::Null;
    }
    request["emit"]["answered"] = json!(TEXTS.map(|(field, _)| field));
    request["emit"]["contexts"] = json!(false);
    let answer = answer(&run(&directory, &request, &[]));
    let texts = answer["emission"]["texts"].as_object().expect("an object");
    assert_eq!(
        texts.keys().collect::<Vec<_>>(),
        TEXTS.map(|(field, _)| field).to_vec()
    );
    for (field, file) in TEXTS {
        LETTERS.expect_golden(file, texts[field].as_str().expect("text"));
        assert!(!directory.join(file).exists(), "{file}");
    }
    assert_eq!(answer["emission"]["contexts"], json!({}));
}

/// A request with no `emit`, or a null one, emits nothing and answers no `emission`.
#[test]
fn a_request_without_emit_answers_no_emission() {
    let directory = LETTERS.build("no-emit", &no_edit);
    let mut request = LETTERS.request(&directory);
    request["emit"] = Value::Null;
    let answer_null = answer(&run(&directory, &request, &[]));
    assert!(answer_null.get("emission").is_none());
    request.as_object_mut().expect("an object").remove("emit");
    let answer_absent = answer(&run(&directory, &request, &[]));
    assert_eq!(answer_null, answer_absent);
    for (_, file) in TEXTS {
        assert!(!directory.join(file).exists(), "{file}");
    }
}

/// `--timings` names the emission between the glyph facts and the total.
#[test]
fn timings_name_the_emission() {
    let directory = LETTERS.build("timings", &no_edit);
    let output = run(&directory, &LETTERS.request(&directory), &["--timings"]);
    assert!(output.status.success());
    let stages: Vec<String> = text(&output.stderr)
        .lines()
        .map(|line| line.split(' ').nth(1).expect("a stage").to_owned())
        .collect();
    assert_eq!(
        stages,
        [
            "glyph_chain_read",
            "glyph_minting",
            "kern",
            "defect_gates",
            "glyph_facts",
            "emission",
            "glyph_chain_total"
        ]
    );
}

/// Each refusal of the emission is answered with its exception and message, writes no emitted text, and leaves the chain's own files written.
fn refused(
    run_name: &str,
    edit: &dyn Fn(&str, &mut Value),
    edit_request: &dyn Fn(&mut Value),
) -> (String, String) {
    let directory = LETTERS.build(run_name, edit);
    let mut request = LETTERS.request(&directory);
    request["outputs"]["summary"] =
        json!(directory.join("summary.json").to_str().expect("Unicode"));
    edit_request(&mut request);
    let answer = answer(&run(&directory, &request, &[]));
    let refusal = answer["emission"]["refused"].as_array().expect("a refusal");
    for (_, file) in TEXTS {
        assert!(!directory.join(file).exists(), "{file}");
    }
    assert!(directory.join("summary.json").exists());
    (
        refusal[0].as_str().expect("a name").to_owned(),
        refusal[1].as_str().expect("a message").to_owned(),
    )
}

fn no_request_edit(_: &mut Value) {}

/// A crate-built table whose model of the shipped order disagrees with the fold is refused: a bucket count, a bucket and a fold order.
#[test]
fn a_table_whose_model_of_the_shipped_order_disagrees_is_refused() {
    let (error, message) = refused(
        "buckets",
        &|config, head| {
            if config == "ss04" {
                head["buckets"].as_array_mut().expect("a list").pop();
            }
        },
        &no_request_edit,
    );
    assert_eq!(error, "EmitError");
    assert!(
        message.starts_with("ss04: the table carries ") && message.ends_with(" rules"),
        "{message}"
    );
    let (_, message) = refused(
        "bucket",
        &|config, head| {
            if config == "ss05" {
                let bucket = head["buckets"][0].as_u64().expect("a bucket");
                head["buckets"][0] = json!(bucket ^ 1);
            }
        },
        &no_request_edit,
    );
    assert!(
        message.starts_with("ss05: rule 0 for ")
            && message.ends_with(
                "; `bucket` in engine/kernel-rs/src/crossconfig.rs and `sort_key` in engine/build-rs/src/emit_gsub.rs disagree"
            ),
        "{message}"
    );
    let (_, message) = refused(
        "fold-order",
        &|config, head| {
            if config == "ss07" {
                head["fold_order"] = json!(["ss03", "default"]);
            }
        },
        &no_request_edit,
    );
    assert_eq!(
        message,
        "ss07: the crate's exchange expects the fold to visit ['ss03', 'default'] in that order, but the emission visits ['default', 'ss03', 'ss03+ss05', 'ss04', 'ss05', 'ss07']; `Spellings::rank` in engine/kernel-rs/src/crossconfig.rs and `fold` in engine/build-rs/src/emit_gsub.rs disagree"
    );
}

/// A rule that names a glyph outside the planned glyph set, or a locked copy in a lookahead class, or that gives one window two outcomes across configurations, is refused.
#[test]
fn a_rule_the_fold_cannot_ship_is_refused() {
    let (error, message) = refused(
        "foreign-glyph",
        &|config, head| {
            if config == "default" {
                head["rules"][0][6] = json!("qsZoo.sole");
            }
        },
        &no_request_edit,
    );
    assert_eq!(error, "EmitError");
    assert!(
        message.starts_with("feature fold conflict at ('"),
        "{message}"
    );
    let (_, message) = refused(
        "missing-glyph",
        &|_, head| head["rules"][0][6] = json!("qsZoo.sole"),
        &no_request_edit,
    );
    assert_eq!(
        message,
        "rules name glyphs outside the planned glyph set: ['qsZoo.sole']"
    );
    let (_, message) = refused(
        "locked",
        &|_, head| {
            let rules = head["rules"].as_array_mut().expect("a list");
            let rule = rules
                .iter_mut()
                .find(|rule| rule[2].is_array())
                .expect("a rule with a lookahead");
            rule[2]
                .as_array_mut()
                .expect("a slot")
                .push(json!("qsPea.noentry"));
        },
        &no_request_edit,
    );
    assert_eq!(
        message,
        "locked copy or ZWNJ lock output in a raw lookahead class: ['qsPea.noentry']"
    );
    let (_, message) = refused(
        "tag",
        &|_, head| head["rules"][0][2] = json!(["qsPea@ss03"]),
        &no_request_edit,
    );
    assert!(
        message.starts_with("default: the rule for ")
            && message.ends_with(" names the marker tag qsPea@ss03, which this spec's marker features do not give another configuration (relevant features [])"),
        "{message}"
    );
}

/// The letters fixture's extras are the glyph chain's `letters` fixture's without the two kern records the kern lookup refuses, ·It's and the `stops` group's, so the refusal below is those records' alone.
#[test]
fn the_letters_extras_leave_out_the_records_the_kern_lookup_refuses() {
    let parsed = |path: &str| -> Value {
        serde_json::from_str(&read(&manifest(path))).expect("the extras parse")
    };
    let mut whole = parsed(LETTERS_WHOLE_EXTRAS);
    let kept = parsed(LETTERS.extras);
    assert_ne!(kept, whole);
    whole["kern"]["runes"]["qsIt"]["records"] = json!([]);
    whole["kern"]["kern_groups"]["stops"]["kern"]["records"] = json!([]);
    assert_eq!(kept, whole);
}

/// A kerned pair whose following glyph carries a coverage-only entry anchor, which a `selectable: false` entry row gives every cell of its stance, is refused with `KernPlanError`'s message: the letters fixture's ·It and its `stops` group kern before ·Tea, and ·Tea's `half` stance enters at y8 coverage-only.
#[test]
fn a_kern_lookup_that_could_move_a_join_is_refused() {
    let directory = LETTERS.build("kern-plan", &no_edit);
    let answer = answer(&run(
        &directory,
        &LETTERS.request_with(&directory, LETTERS_WHOLE_EXTRAS),
        &[],
    ));
    assert_eq!(
        answer["emission"],
        json!({"refused": ["KernPlanError", "qsTea.half.ex-y5 carries a cursive entry anchor at (0, 8) but follows a kerned break, so the kern lookup would read it after a glyph it adjusts; a `selectable: false` entry row gives every cell of its stance that anchor (`surface.resolve_cell`). Remove the kern records that reach its following side (qsTea[half]), or give the stance's entry row `selectable: true`"]})
    );
    for (_, file) in TEXTS {
        assert!(!directory.join(file).exists(), "{file}");
    }
}

/// A malformed `emit` exits 1 with its message and nothing on stdout.
#[test]
fn a_refused_emit_exits_1_with_its_message() {
    let directory = LETTERS.build("refused-emit", &no_edit);
    let cases: [(&str, Value, &str); 5] = [
        (
            "ships",
            json!("ss03+ss04+ss05+ss07"),
            "emit.ships is \"ss03+ss04+ss05+ss07\", where it is \"every-set\" for the table of that name",
        ),
        (
            "ships",
            json!("every-set"),
            "emit.ships names the table every-set, and the request's tables list none",
        ),
        (
            "midword",
            json!(["a b"]),
            "emit.midword[0] is \"a b\", which is no glyph name",
        ),
        (
            "answered",
            json!(["plan"]),
            "emit.answered[0] asks for plan in the answer, and emit.outputs.plan names a path for it",
        ),
        (
            "contexts",
            json!("yes"),
            "emit.contexts is a string, not a boolean",
        ),
    ];
    for (field, value, expected) in cases {
        let mut request = LETTERS.request(&directory);
        request["emit"][field] = value;
        let output = run(&directory, &request, &[]);
        assert_eq!(output.status.code(), Some(1), "{field}");
        assert!(output.stdout.is_empty(), "{field}");
        let stderr = text(&output.stderr);
        assert!(stderr.contains(expected), "{field}: {stderr}");
    }
}

/// The glyph files a request's `compile` names in the tests below, written under `directory`: the compile fixture's metadata, the letters `A` and `a`, which the namer dot's mid-word glyphs come to, and the `period` kern glyph the `letters` fixture kerns; with the glyph-name map that names `period`. Returns the request's `compile` with its outputs under `directory`.
fn compile_field(directory: &Path) -> Value {
    let data = directory.join("glyph_data");
    std::fs::create_dir_all(&data).expect("makeable");
    std::fs::copy(
        manifest("tests/fixtures/compile/glyph_data/metadata.yaml"),
        data.join("metadata.yaml"),
    )
    .expect("copyable");
    std::fs::write(
        data.join("letters.yaml"),
        "glyphs:\n  A.prop:\n    bitmap: [\" # \", \"# #\", \"###\", \"# #\"]\n  a.prop:\n    bitmap: [\"## \", \"###\"]\n  period.prop:\n    bitmap: [\"#\"]\n",
    )
    .expect("writable");
    std::fs::write(directory.join("names.yaml"), "period: 0x002E\n").expect("writable");
    let path = |name: &Path| name.to_str().expect("Unicode").to_owned();
    json!({
        "glyph_files": [path(&data.join("letters.yaml")), path(&data.join("metadata.yaml"))],
        "glyph_names": path(&directory.join("names.yaml")),
        "outputs": {
            "regular": path(&directory.join("chain-Regular.otf")),
            "bold": path(&directory.join("chain-Bold.otf")),
        },
        "fea": path(&directory.join("chain.fea")),
    })
}

/// The glyphs of a compile request from a chain's answer: its groups but `realized`, a later group's glyph replacing an earlier one's under the same cell in that cell's place.
fn compiled_glyphs(answer: &Value) -> Vec<Value> {
    let mut glyphs: Vec<(Value, Value)> = Vec::new();
    for group in ["cells", "bare", "copies", "cosmetic", "variation", "dots"] {
        for item in answer["glyphs"][group].as_array().expect("a list") {
            let record = &item["record"];
            let glyph = json!({
                "name": record["name"],
                "bitmap": record["bitmap"],
                "y_offset": record["y_offset"],
                "advance_width": record["advance_width"],
            });
            match glyphs.iter_mut().find(|(cell, _)| *cell == item["cell"]) {
                Some((_, held)) => *held = glyph,
                None => glyphs.push((item["cell"].clone(), glyph)),
            }
        }
    }
    glyphs.into_iter().map(|(_, glyph)| glyph).collect()
}

/// A request's `compile` compiles Senior, Regular and Bold, in the chain's own process from the glyphs it minted and the texts it emitted, and writes the fonts and the feature file a compile request over the same glyphs, glyph files and emitted texts writes, byte for byte; an `emit.midword` of null takes the mid-word glyphs those glyph files give.
#[test]
fn the_chain_compiles_senior_as_a_compile_request_does() {
    let directory = LETTERS.build("compile-in-chain", &no_edit);
    let mut request = LETTERS.request(&directory);
    request["emit"]["midword"] = Value::Null;
    request["compile"] = compile_field(&directory);
    let output = run(&directory, &request, &["--timings"]);
    let answer = answer(&output);
    let stages: Vec<String> = text(&output.stderr)
        .lines()
        .map(|line| line.split(' ').nth(1).expect("a stage").to_owned())
        .collect();
    assert_eq!(
        &stages[5..],
        ["emission", "compile_font", "glyph_chain_total"]
    );
    let fonts = answer["compile"]["fonts"].as_array().expect("a list");
    assert_eq!(
        fonts
            .iter()
            .map(|font| font["style"].as_str().expect("a style"))
            .collect::<Vec<_>>(),
        ["Regular", "Bold"]
    );
    assert_eq!(answer["compile"]["warnings"], json!([]));
    let substitution = read(&directory.join("substitution.fea"));
    assert!(
        substitution.contains("@qs_namer_midword = [A a];"),
        "{substitution}"
    );

    let kern = read(&directory.join("kern.fea"));
    let path = |name: &str| directory.join(name).to_str().expect("Unicode").to_owned();
    let field = &request["compile"];
    let alone = json!({
        "format": "ams-compile-request/1",
        "variant": "senior",
        "glyphs": compiled_glyphs(&answer),
        "variation_sequences": answer["variation_sequences"],
        "glyph_files": field["glyph_files"],
        "glyph_names": field["glyph_names"],
        "layout": {"compile": {
            "features": {
                "substitution": path("substitution.fea"),
                "cursive": path("cursive.fea"),
                "kern": if kern.is_empty() { Value::Null } else { json!(path("kern.fea")) },
            },
            "fea": path("alone.fea"),
        }},
        "outputs": {"regular": path("alone-Regular.otf"), "bold": path("alone-Bold.otf")},
    });
    std::fs::write(directory.join("alone.json"), alone.to_string()).expect("writable");
    let compiled = Command::new(BUILD)
        .arg("compile")
        .arg(directory.join("alone.json"))
        .output()
        .expect("the binary this crate just built runs");
    assert!(compiled.status.success(), "{}", text(&compiled.stderr));
    for (chain, alone) in [
        ("chain-Regular.otf", "alone-Regular.otf"),
        ("chain-Bold.otf", "alone-Bold.otf"),
        ("chain.fea", "alone.fea"),
    ] {
        let made = std::fs::read(directory.join(chain)).expect("written");
        assert!(!made.is_empty(), "{chain}");
        assert!(
            made == std::fs::read(directory.join(alone)).expect("written"),
            "{chain} differs from {alone}"
        );
    }
}

/// A compile the emission's refusal stops answers a null `compile` and writes no font; one the compile itself refuses answers its message and writes no font either, the chain's own files and the emitted texts written as before.
#[test]
fn a_compile_that_cannot_run_or_refuses_writes_no_font() {
    let refused_emission = LETTERS.build("compile-after-refused-emission", &no_edit);
    let mut request = LETTERS.request_with(&refused_emission, LETTERS_WHOLE_EXTRAS);
    request["compile"] = compile_field(&refused_emission);
    let answer_refused = answer(&run(&refused_emission, &request, &[]));
    assert_eq!(answer_refused["emission"]["refused"][0], "KernPlanError");
    assert_eq!(answer_refused["compile"], Value::Null);
    assert!(!refused_emission.join("chain-Regular.otf").exists());

    let directory = LETTERS.build("compile-refused", &no_edit);
    let mut request = LETTERS.request(&directory);
    request["compile"] = compile_field(&directory);
    // A mid-word glyph no glyph file draws reaches the feature text, and the feature compiler refuses the class that names it.
    request["emit"]["midword"] = json!(["eacute"]);
    let answer = answer(&run(&directory, &request, &[]));
    let message = answer["compile"]["refused"].as_str().expect("a refusal");
    assert!(message.contains("eacute"), "{message}");
    for file in ["chain-Regular.otf", "chain-Bold.otf", "chain.fea"] {
        assert!(!directory.join(file).exists(), "{file}");
    }
    assert!(directory.join("plan.json").exists());
}

/// An edit of a request.
type RequestEdit = dyn Fn(&mut Value);

/// A `compile` the writer never writes exits 1 with its message: one beside no emission, a path another output names, and a null `emit.midword` with no glyph files to take the mid-word glyphs from.
#[test]
fn a_refused_compile_field_exits_1_with_its_message() {
    let directory = LETTERS.build("refused-compile", &no_edit);
    let cases: [(&RequestEdit, &str); 4] = [
        (
            &|request| request["emit"] = Value::Null,
            "compile is not null, and the request asks for no emission",
        ),
        (
            &|request| request["compile"]["fea"] = request["emit"]["outputs"]["plan"].clone(),
            "compile.fea names the path emit.outputs.plan names",
        ),
        (
            &|request| {
                request["compile"]["outputs"]["bold"] =
                    request["compile"]["outputs"]["regular"].clone();
            },
            "compile.outputs.bold names the path compile.outputs.regular names",
        ),
        (
            &|request| {
                request["emit"]["midword"] = Value::Null;
                request["compile"]["glyph_files"] = Value::Null;
            },
            "emit.midword is null, which takes the mid-word glyphs from the glyph files compile names, and compile names none",
        ),
    ];
    for (edit, expected) in cases {
        let mut request = LETTERS.request(&directory);
        request["compile"] = compile_field(&directory);
        edit(&mut request);
        let output = run(&directory, &request, &[]);
        assert_eq!(output.status.code(), Some(1), "{expected}");
        assert!(output.stdout.is_empty(), "{expected}");
        let stderr = text(&output.stderr);
        assert!(stderr.contains(expected), "{expected}: {stderr}");
    }
}
