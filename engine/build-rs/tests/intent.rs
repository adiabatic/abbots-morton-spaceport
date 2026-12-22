//! The build's intent as `ams-build readback` computes it from a request's `intent_sources` ([`readback`'s module docs](../src/readback.rs) specify the field, and [`readback_intent`'s modules](../src/readback_intent/senior.rs) the rules and the refusals), through the command line: for each case of `tests/fixtures/intent/cases.json`, the intent the answer holds or the refusal, and that a read-back answers the same summary whether its request carries the intent or its sources.
//!
//! The cases, which `cases.json` holds and is edited by hand to add to, are small checkouts: a glyph file's text (`store`) beside the compile fixtures' metadata, or none for a font of runes alone, a glyph-name map (`names`, or the file's own `glyph_names` for null), rune records in a compile request's form and the runes' code points, each with a `description` of what it is. `store-…` are the glyph stores that between them reach every branch of the rules, `rules-…` the sources that pin one rule each, and `refused-…` one for each refusal. Each is written under `target/test-scratch/intent/<case>/` and read back with the read-back fixtures' `undispatched` font and plan, which the intent's computation does not read.
//!
//! Each case's golden under `tests/golden/intent/` holds the whole intent, `<case>.json`, in the request's `intent` form, indented, its mappings in the records' order, or the whole refusal, `<case>.refused`, the checkout's path written `<root>`. They are the crate's own output, and `tests/intent_compile.rs` holds the intent of every case that compiles to the font this crate's compile writes from it, so a golden that states a rule otherwise than the compile fails there. A change that means to move an intent writes the goldens again with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test intent
//! ```
//!
//! and is checked before it is kept: every changed golden line is read against the change, as `git diff tests/golden/intent` shows them.

mod support;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{intent_checkout, intent_fixtures as fixtures, manifest, read, scratch, unpacked};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
/// Where a case's checkout stands in a golden refusal.
const ROOT_MARK: &str = "<root>";

/// An edit of a request.
type Edit = fn(&mut Value);

fn cases(fixtures: &Value) -> &[Value] {
    fixtures["cases"].as_array().expect("a list of cases")
}

fn case<'f>(fixtures: &'f Value, name: &str) -> &'f Value {
    cases(fixtures)
        .iter()
        .find(|case| case["name"] == name)
        .unwrap_or_else(|| panic!("no case {name}"))
}

/// The read-back fixtures' `undispatched` font and plan, unpacked under `directory`.
fn subject(directory: &Path) -> (PathBuf, PathBuf) {
    let held: Vec<Value> =
        serde_json::from_str(&read(&manifest("tests/fixtures/readback/cases.json")))
            .expect("the cases are JSON");
    let undispatched = held
        .iter()
        .find(|case| case["name"] == "undispatched")
        .expect("the case");
    let place = |file: &str, kind: &str, field: &str| -> PathBuf {
        let digest = undispatched[field].as_str().expect("a hash");
        let path = directory.join(file);
        let stored = manifest(&format!("tests/fixtures/readback/store/{digest}.{kind}.gz"));
        std::fs::write(&path, unpacked(&stored)).expect("writable");
        path
    };
    (
        place("font.otf", "otf", "font"),
        place("plan.json", "json", "plan"),
    )
}

/// A case's checkout written under the scratch directory `name`, and the request that reads the `undispatched` font back against the intent computed from it.
fn request(fixtures: &Value, case: &Value, name: &str) -> (PathBuf, Value) {
    let root = scratch("intent", name);
    let (font, plan) = subject(&root);
    let request = json!({
        "format": "ams-readback/2",
        "font": font,
        "bold": null,
        "plan": plan,
        "variation_sequences": [],
        "coverage": null,
        "intent_sources": intent_checkout(fixtures, case, &root),
    });
    (root, request)
}

/// Runs the binary over `request`, written beside the checkout under `root`.
fn run(root: &Path, request: &Value) -> Output {
    run_text(root, &request.to_string())
}

/// Runs the binary over the request text `text`, written beside the checkout under `root`.
fn run_text(root: &Path, text: &str) -> Output {
    let path = root.join("request.json");
    std::fs::write(&path, text).expect("the request writes");
    Command::new(BUILD)
        .args(["readback", path.to_str().expect("a UTF-8 path")])
        .current_dir(manifest(""))
        .output()
        .expect("the binary runs")
}

fn stderr(output: &Output) -> String {
    String::from_utf8_lossy(&output.stderr).into_owned()
}

fn answer(output: &Output, name: &str) -> Value {
    assert!(output.status.success(), "{name}: {}", stderr(output));
    assert!(output.stdout.ends_with(b"}\n"), "{name}: one line");
    serde_json::from_slice(&output.stdout).expect("the answer is JSON")
}

/// Holds `actual` to the golden file `file`, or writes it there with `AMS_BLESS_GOLDEN` set, removing the case's golden of the other kind.
fn expect_golden(name: &str, kind: &str, actual: &str) {
    let path = |kind: &str| manifest(&format!("tests/golden/intent/{name}.{kind}"));
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::write(path(kind), actual).expect("writable");
        let other = if kind == "json" { "refused" } else { "json" };
        let _ = std::fs::remove_file(path(other));
        return;
    }
    assert_eq!(actual, read(&path(kind)), "{name}.{kind}");
}

/// Every case answers its golden intent, its mappings in the golden's order, or is refused in its golden's words with nothing on stdout; and each golden is a case's.
#[test]
fn every_case_answers_its_golden_intent_or_refusal() {
    let fixtures = fixtures();
    let mut goldens: Vec<String> = Vec::new();
    for case in cases(&fixtures) {
        let name = case["name"].as_str().expect("a name");
        let (root, request) = request(&fixtures, case, name);
        let output = run(&root, &request);
        if output.status.success() {
            let answer = answer(&output, name);
            let keys: Vec<&String> = answer.as_object().expect("an object").keys().collect();
            assert_eq!(keys, ["format", "summary", "coverage", "intent"], "{name}");
            let intent = serde_json::to_string_pretty(&answer["intent"]).expect("JSON");
            expect_golden(name, "json", &format!("{intent}\n"));
            goldens.push(format!("{name}.json"));
        } else {
            assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
            assert!(output.stdout.is_empty(), "{name}");
            let errors = stderr(&output);
            let message = errors
                .strip_prefix("ams-build: ")
                .unwrap_or_else(|| panic!("{name}: {errors}"))
                .replace(root.to_str().expect("Unicode"), ROOT_MARK);
            assert_eq!(message.lines().count(), 1, "{name}: {message}");
            expect_golden(name, "refused", &message);
            goldens.push(format!("{name}.refused"));
        }
    }
    let mut held: Vec<String> = std::fs::read_dir(manifest("tests/golden/intent"))
        .expect("the goldens")
        .map(|entry| {
            entry
                .expect("an entry")
                .file_name()
                .into_string()
                .expect("Unicode")
        })
        .collect();
    held.sort();
    goldens.sort();
    assert_eq!(held, goldens);
}

/// What the cases are for: the refusals are refused, each naming its glyph file relative to the checkout or by its path, and the others answer an intent.
#[test]
fn the_cases_refuse_and_answer_where_they_should() {
    let fixtures = fixtures();
    let golden =
        |name: &str, kind: &str| read(&manifest(&format!("tests/golden/intent/{name}.{kind}")));
    for case in cases(&fixtures) {
        let name = case["name"].as_str().expect("a name");
        let kind = if name.starts_with("refused-") {
            "refused"
        } else {
            "json"
        };
        assert!(
            manifest(&format!("tests/golden/intent/{name}.{kind}")).is_file(),
            "{name} has a golden {kind}"
        );
    }
    let store = fixtures["glyph_files"][1].as_str().expect("a path");
    for (name, message) in [
        (
            "refused-advance-float",
            format!(
                "{store}: glyph b's advance_width is 6.0, where an advance is a whole number of pixels"
            ),
        ),
        (
            "refused-advance-half",
            format!(
                "{store}: glyph b's advance_width is 2.5, where an advance is a whole number of pixels"
            ),
        ),
        (
            "refused-advance-proportional",
            format!(
                "{store}: glyph b.prop's advance_width is 6.0, where an advance is a whole number of pixels"
            ),
        ),
        (
            "refused-record-list",
            format!("{store}: glyph b is a list, where a glyph record is a mapping"),
        ),
        (
            "refused-record-int",
            format!("{store}: glyph b is an int, where a glyph record is a mapping"),
        ),
        (
            "refused-proportional-twice",
            format!(
                "{store}: glyph b.alt.prop and {store}: glyph b.prop.alt both name b.alt in the proportional fonts, of which the compile keeps only the later; rename one"
            ),
        ),
        (
            "refused-code-point-twice",
            format!(
                "{store}: glyph e.prop and {store}: glyph uni0065.prop both stand for U+0065, and the cmap maps a code point to one glyph"
            ),
        ),
        (
            "refused-code-point-twice-with-a-rune",
            format!(
                "{store}: glyph uni00B7 and the glyph chain: glyph periodcentered both stand for U+00B7, and the cmap maps a code point to one glyph"
            ),
        ),
        (
            "refused-rune-advance",
            "the glyph chain: glyph qsPea's advance_width is 6.0, where an advance is a whole number of pixels".to_owned(),
        ),
        (
            "refused-document-list",
            format!(
                "{ROOT_MARK}/{store}: a document is not a mapping of glyphs, kern_groups, kerning, metadata"
            ),
        ),
        (
            "refused-document-key",
            format!(
                "{ROOT_MARK}/{store}: a document is not a mapping of glyphs, kern_groups, kerning, metadata"
            ),
        ),
        (
            "refused-names-list",
            format!("{ROOT_MARK}/postscript_glyph_names.yaml: the glyph-name map is no mapping"),
        ),
    ] {
        assert_eq!(golden(name, "refused"), format!("{message}\n"), "{name}");
    }
    let advances: Value =
        serde_json::from_str(&golden("rules-advances", "json")).expect("a golden is JSON");
    assert_eq!(advances["advances"]["aacute"], 250);
    assert_eq!(advances["advances"]["qsPea"], 300);
    let adjusted: Value = serde_json::from_str(&golden(
        "store-accents-moved-by-their-mark-s-adjustment",
        "json",
    ))
    .expect("a golden is JSON");
    assert_eq!(adjusted["glyph_classes"]["uni0301"], 3);
    // The earlier file's pixel size stands under a later null `metadata`, a glyph whose name is still proportional is mapped nowhere, and a rune record takes its proportional name.
    let sized: Value =
        serde_json::from_str(&golden("rules-null-metadata", "json")).expect("a golden is JSON");
    assert_eq!(sized["advances"][".notdef"], 350);
    let unmapped: Value = serde_json::from_str(&golden("rules-proportional-name-unmapped", "json"))
        .expect("a golden is JSON");
    assert_eq!(unmapped["advances"]["w.prop"], 250);
    assert_eq!(
        unmapped["cmap"],
        json!([[0x20, "space"], [0x77, "w"], [0x200C, "uni200C"]])
    );
    let renamed: Value = serde_json::from_str(&golden("rules-proportional-rune-name", "json"))
        .expect("a golden is JSON");
    assert_eq!(
        renamed["cmap"],
        json!([[0x20, "space"], [0x61, "a"], [0x200C, "uni200C"]])
    );
    assert!(renamed["advances"].get("a.prop").is_none());
    let over: Value = serde_json::from_str(&golden(
        "rules-proportional-rune-names-over-glyph-files",
        "json",
    ))
    .expect("a golden is JSON");
    let names: Vec<&String> = over["advances"]
        .as_object()
        .expect("a mapping")
        .keys()
        .collect();
    assert_eq!(
        names,
        [
            ".notdef", "d.alt", "uni00F0", "g", "g.alt", "a", "b", "c", "e", "space", "uni200C"
        ]
    );
    for mapped in [json!([0xF020, "d.alt"]), json!([0xF021, "g.alt"])] {
        assert!(over["cmap"].as_array().expect("pairs").contains(&mapped));
    }
    assert_eq!(over["advances"]["space"], 250);
}

/// A read-back whose request carries the sources answers what one that carries the intent computed from them does, with the intent after it, and what the sources alone say of the font: its ink, its Latin features and the values of its other tables. The intent is computed before the font is read, so a refusal of the sources comes before a font that does not read.
#[test]
fn a_request_with_the_sources_reads_back_as_one_with_their_intent() {
    let fixtures = fixtures();
    let name = "store-proportional-names-and-rune-records-over-glyph-file-ones";
    let (root, with_sources) = request(&fixtures, case(&fixtures, name), "summary-sources");
    let computed = answer(&run(&root, &with_sources), name);
    let mut with_intent = with_sources.clone();
    let held = with_intent.as_object_mut().expect("an object");
    held.remove("intent_sources");
    held.insert("intent".to_owned(), computed["intent"].clone());
    let given = answer(&run(&root, &with_intent), name);
    assert!(given.get("intent").is_none());
    let summary = |answer: &Value| -> Value {
        serde_json::from_str(answer["summary"].as_str().expect("a summary")).expect("JSON")
    };
    let (report, given) = (summary(&computed), summary(&given));
    let mut shared = report["checked"].as_object().expect("an object").clone();
    for detail in ["ink", "latin", "table_values"] {
        assert!(shared.remove(detail).is_some(), "{detail}");
    }
    let mut held = given["checked"].as_object().expect("an object").clone();
    let more = shared
        .remove("intent_divergences")
        .expect("a count")
        .as_u64();
    assert!(more > held.remove("intent_divergences").expect("a count").as_u64());
    assert_eq!(shared, held);
    let lines = |report: &Value| report["divergences"].as_array().expect("a list").clone();
    assert!(lines(&report).starts_with(&lines(&given)));
    assert_eq!(
        report["checked"]["advances"],
        computed["intent"]["advances"]
            .as_object()
            .expect("a mapping")
            .len()
    );
    assert!(report["checked"]["intent_divergences"].as_u64() > Some(0));

    let (root, mut refused) = request(
        &fixtures,
        case(&fixtures, "refused-record-list"),
        "refused-before-the-font",
    );
    refused["font"] = json!("tests/fixtures/readback/none.otf");
    let output = run(&root, &refused);
    assert_eq!(output.status.code(), Some(1));
    assert!(
        stderr(&output).contains("where a glyph record is a mapping"),
        "{}",
        stderr(&output)
    );
}

/// A request holds the intent or its sources: one with both, with neither, with sources that are null or of another shape, or with a glyph file that is not there is refused in one line, with nothing on stdout.
#[test]
fn a_request_holds_the_intent_or_its_sources() {
    let fixtures = fixtures();
    let (root, base) = request(&fixtures, case(&fixtures, "rules-cmap"), "request-refusals");
    let edits: [(&str, Edit, &str); 6] = [
        (
            "both",
            |request| request["intent"] = Value::Null,
            "the request holds both `intent` and `intent_sources`, where it holds one of them",
        ),
        (
            "neither",
            |request| {
                request
                    .as_object_mut()
                    .expect("an object")
                    .remove("intent_sources");
            },
            "the request holds neither `intent` nor `intent_sources`, where it holds one of them",
        ),
        (
            "null",
            |request| request["intent_sources"] = Value::Null,
            "intent_sources is null, not an object",
        ),
        (
            "field",
            |request| request["intent_sources"]["pixel_size"] = json!(50),
            "intent_sources holds the fields",
        ),
        (
            "extra",
            |request| request["extra"] = json!(1),
            "the request holds the fields",
        ),
        (
            "missing",
            |request| {
                request["intent_sources"]["glyph_files"][1] =
                    json!("tests/fixtures/intent/none.yaml")
            },
            "tests/fixtures/intent/none.yaml: ",
        ),
    ];
    for (name, edit, phrase) in edits {
        let mut request = base.clone();
        edit(&mut request);
        let output = run(&root, &request);
        assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
        assert!(output.stdout.is_empty(), "{name}");
        let errors = stderr(&output);
        assert!(
            errors.starts_with(&format!("ams-build: {phrase}")),
            "{name}: {errors}"
        );
        assert_eq!(errors.lines().count(), 1, "{name}: {errors}");
    }
}

/// A request whose objects hold a key twice is refused in one line, with nothing on stdout, whichever field it carries: a valid `intent` followed by `"intent": null`, which would otherwise check no intent, and a second `glyphs` in `intent_sources`, which would otherwise replace the first.
#[test]
fn a_key_written_twice_is_refused() {
    let fixtures = fixtures();
    let (root, with_sources) = request(&fixtures, case(&fixtures, "rules-cmap"), "request-twice");
    let computed = answer(&run(&root, &with_sources), "rules-cmap");
    let mut with_intent = with_sources.clone();
    let held = with_intent.as_object_mut().expect("an object");
    held.remove("intent_sources");
    held.insert("intent".to_owned(), computed["intent"].clone());
    assert!(answer(&run(&root, &with_intent), "rules-cmap")["summary"].is_string());
    // Each request's text with `tail` written before the braces that close its last field's object and the request, as many as `depth`.
    let spliced = |request: &Value, depth: usize, tail: &str| -> String {
        let text = request.to_string();
        let (head, closing) = text.split_at(text.len() - depth);
        assert_eq!(closing, "}".repeat(depth));
        format!("{head}{tail}{closing}")
    };
    for (name, text, key) in [
        (
            "intent",
            spliced(&with_intent, 1, r#","intent":null"#),
            "intent",
        ),
        (
            "glyphs",
            spliced(&with_sources, 2, r#","glyphs":[]"#),
            "glyphs",
        ),
    ] {
        let output = run_text(&root, &text);
        assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
        assert!(output.stdout.is_empty(), "{name}");
        let errors = stderr(&output);
        assert!(
            errors.starts_with(&format!(
                "ams-build: not an ams-readback/2 request: an object holds {key:?} twice"
            )),
            "{name}: {errors}"
        );
        assert_eq!(errors.lines().count(), 1, "{name}: {errors}");
    }
}
