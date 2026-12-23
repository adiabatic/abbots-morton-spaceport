//! `ams-build readback` through its command line: the summary and the coverage message it answers for each case of `tests/fixtures/readback/cases.json`, what each case's report must hold, its refusals, and the command lines and requests it refuses ([`readback`'s module docs](../src/readback.rs) specify them).
//!
//! The fixtures, which `tests/fixtures/make_readback_fixtures.py` writes and describes, are small fonts compiled from the pipeline's mini fixture, with their plans, glyph-facts sidecars and the build's intents for them, each kept once, gzipped, in `tests/fixtures/readback/store/` under its hash: the whole Senior Regular with Bold beside it (the Latin features, a variation sequence, two kern records, its settlement lookup dispatched), an alphabet whose settlement lookup holds its rules itself, corruptions of both, the whole Senior Regular compiled with Latin features of more lookup types, and captured fonts and plans, which the writer keeps as they are. Each case's `description` says what it is. Its files are unpacked to `target/test-scratch/readback/<case>/` and named there, relative to the crate's directory, in which the binary runs, so the report names the font as the golden does.
//!
//! Two things hold each case's report. Its golden under `tests/golden/readback/` holds the whole summary and coverage message byte for byte. Its `expect` in `cases.json` holds what the case is for: `pass`, the divergence lines it names (`lines`, each a substring, or substrings in order, of one line), for a substring the whole list of the lines that hold it (`named`), the whole list (`divergences`), and the `checked` values it names. A change that means to move a report writes the goldens again with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test readback
//! ```
//!
//! and is checked before it is kept: every case's `expect` still holds, since this test checks it whether or not the goldens are written again; every changed golden line is read against the change, as `git diff tests/golden/readback` shows them, and a change that is not the one meant is a defect, not a new golden; and an `expect` is edited only where the change means to move what it holds, saying so in the commit message.

mod support;

use std::path::Path;
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read, scratch, unpacked};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");

/// An edit of a request, given the truncated font's and the TrueType header's paths.
type Edit = fn(&mut Value, &Path, &Path);

fn cases() -> Vec<Value> {
    serde_json::from_str(&read(&manifest("tests/fixtures/readback/cases.json")))
        .expect("the cases are JSON")
}

/// A stored file's bytes, from its gzip member of no optional field.
fn unpack(digest: &str, kind: &str) -> Vec<u8> {
    unpacked(&manifest(&format!(
        "tests/fixtures/readback/store/{digest}.{kind}.gz"
    )))
}

/// The request a case names, its files unpacked to `target/test-scratch/readback/<case>/` and named relative to the crate's directory.
fn request(case: &Value) -> Value {
    request_in(case, case["name"].as_str().expect("a name"))
}

/// The request a case names, its files unpacked to `target/test-scratch/readback/<name>/`: a test other than the golden one reads a case from a directory of its own, since the tests run at once and each clears its directory first.
fn request_in(case: &Value, name: &str) -> Value {
    let directory = scratch("readback", name);
    let place = |file: &str, digest: &Value, kind: &str| -> Value {
        let Some(digest) = digest.as_str() else {
            return Value::Null;
        };
        std::fs::write(directory.join(file), unpack(digest, kind)).expect("writable");
        json!(format!("target/test-scratch/readback/{name}/{file}"))
    };
    let intent = match case.get("intent") {
        Some(Value::String(digest)) => {
            serde_json::from_slice(&unpack(digest, "json")).expect("an intent is JSON")
        }
        _ => Value::Null,
    };
    let coverage = match &case["coverage"] {
        Value::Null => Value::Null,
        coverage => json!({
            "facts": String::from_utf8(unpack(coverage["facts"].as_str().expect("a hash"), "json")).expect("UTF-8"),
            "runes": coverage["runes"],
        }),
    };
    json!({
        "format": "ams-readback/2",
        "font": place("font.otf", &case["font"], "otf"),
        "bold": place("bold.otf", &case["bold"], "otf"),
        "plan": place("plan.json", &case["plan"], "json"),
        "variation_sequences": case["variation_sequences"],
        "coverage": coverage,
        "intent": intent,
    })
}

/// Runs the binary over `request` written under the scratch directory `name`, in the crate's directory.
fn run(name: &str, request: &Value) -> Output {
    let directory = manifest("target/test-scratch/readback").join(name);
    std::fs::create_dir_all(&directory).expect("makeable");
    let path = directory.join("request.json");
    std::fs::write(&path, request.to_string()).expect("the request writes");
    run_args(&["readback", path.to_str().expect("a UTF-8 path")])
}

fn run_args(arguments: &[&str]) -> Output {
    Command::new(BUILD)
        .args(arguments)
        .current_dir(manifest(""))
        .output()
        .expect("the binary runs")
}

fn stderr(output: &Output) -> String {
    String::from_utf8_lossy(&output.stderr).into_owned()
}

/// Holds `actual` to the golden file `file`, or writes it there with `AMS_BLESS_GOLDEN` set.
fn expect_golden(file: &str, actual: &str) {
    let path = manifest(&format!("tests/golden/readback/{file}"));
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::write(&path, actual).expect("writable");
        return;
    }
    assert_eq!(actual, read(&path), "{file}");
}

/// Holds a report to a case's `expect`, as the module docs say.
fn expect_holds(name: &str, report: &Value, expect: &Value) {
    assert_eq!(report["pass"], expect["pass"], "{name}: pass");
    let listed: Vec<&str> = report["divergences"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|line| line.as_str().expect("a line"))
        .collect();
    if let Some(divergences) = expect.get("divergences") {
        assert_eq!(&report["divergences"], divergences, "{name}: divergences");
    }
    if let Some(Value::Object(named)) = expect.get("named") {
        for (needle, lines) in named {
            let held: Vec<&str> = listed
                .iter()
                .copied()
                .filter(|line| line.contains(needle.as_str()))
                .collect();
            assert_eq!(
                json!(held),
                *lines,
                "{name}: the lines that hold {needle:?}"
            );
        }
    }
    for needle in expect
        .get("lines")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let parts: Vec<&str> = match needle {
            Value::String(part) => vec![part.as_str()],
            Value::Array(parts) => parts
                .iter()
                .map(|part| part.as_str().expect("a part"))
                .collect(),
            _ => panic!("{name}: a needle is a string or a list of strings"),
        };
        let found = listed.iter().any(|line| {
            let mut at = 0;
            parts.iter().all(|part| match line[at..].find(part) {
                Some(found) => {
                    at += found + part.len();
                    true
                }
                None => false,
            })
        });
        assert!(found, "{name}: no divergence line holds {parts:?}");
    }
    if let Some(Value::Object(checked)) = expect.get("checked") {
        for (key, value) in checked {
            assert_eq!(&report["checked"][key], value, "{name}: checked.{key}");
        }
    }
}

/// Every case answers its golden summary, and its coverage message where it asks for the check, and its report holds the case's `expect`; a case the crate refuses is refused with a message naming why, and writes nothing on stdout.
#[test]
fn every_case_answers_its_golden_report() {
    for case in cases() {
        let name = case["name"].as_str().expect("a name");
        let output = run(name, &request(&case));
        if let Some(phrase) = case["refused"].as_str() {
            assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
            assert!(output.stdout.is_empty(), "{name}");
            assert!(
                stderr(&output).contains(phrase),
                "{name}: {}",
                stderr(&output)
            );
            continue;
        }
        assert!(output.status.success(), "{name}: {}", stderr(&output));
        let answer: Value = serde_json::from_slice(&output.stdout).expect("the answer is JSON");
        assert_eq!(answer["format"], "ams-readback/2", "{name}");
        assert!(output.stdout.ends_with(b"}\n"), "{name}: one line");
        let summary = answer["summary"].as_str().expect("a summary");
        let report: Value = serde_json::from_str(summary).expect("the summary is JSON");
        let expect = case
            .get("expect")
            .expect("every case the crate answers carries an expect");
        expect_holds(name, &report, expect);
        expect_golden(&format!("{name}.json"), summary);
        if case["coverage"].is_null() {
            assert_eq!(answer["coverage"], Value::Null, "{name}");
        } else {
            expect_golden(
                &format!("{name}.coverage"),
                &format!("{}\n", answer["coverage"]),
            );
        }
    }
}

/// The clean fonts pass, with and without the build's intent, a corruption of each fails, and the count line follows the first fifty divergences. The reports are the binary's own and not the goldens, which the golden test may be writing meanwhile.
#[test]
fn the_fixtures_pass_and_fail_where_they_should() {
    let cases = cases();
    let report = |name: &str| -> Value {
        let case = cases
            .iter()
            .find(|case| case["name"] == name)
            .expect("the case");
        let place = format!("report-{name}");
        let output = run(&place, &request_in(case, &place));
        assert!(output.status.success(), "{name}: {}", stderr(&output));
        let answer: Value = serde_json::from_slice(&output.stdout).expect("the answer is JSON");
        serde_json::from_str(answer["summary"].as_str().expect("a summary"))
            .expect("the summary is JSON")
    };
    for clean in [
        "full",
        "undispatched",
        "undispatched-glyph-swap",
        "full-intent",
        "undispatched-intent",
    ] {
        assert_eq!(report(clean)["pass"], true, "{clean}");
    }
    let intended = report("full-intent");
    assert_eq!(intended["checked"]["glyph_classes"], 35);
    assert!(intended["checked"]["advances"].as_u64() > intended["checked"]["cmap"].as_u64());
    let full = report("full");
    assert_eq!(full["checked"]["settle_dispatched"], true);
    assert!(full["checked"]["foreign_lookups"]["ccmp"].as_u64() > Some(0));
    assert_eq!(full["checked"]["bold"]["overstrike"], 25);
    assert_eq!(
        report("undispatched")["checked"]["settle_dispatched"],
        false
    );
    let crowded = report("full-bold-is-regular");
    let listed = crowded["divergences"].as_array().expect("a list");
    assert_eq!(listed.len(), 51);
    let count = crowded["divergence_count"].as_u64().expect("a count");
    assert_eq!(
        listed[50],
        format!("\u{2026} and {} more", count - 50).as_str()
    );
}

/// A table's offset and length in a font's directory.
fn table_at(font: &[u8], tag: &[u8; 4]) -> (usize, usize) {
    let count = usize::from(u16::from_be_bytes([font[4], font[5]]));
    (0..count)
        .map(|index| &font[12 + 16 * index..28 + 16 * index])
        .find(|record| &record[..4] == tag)
        .map(|record| {
            let word = |at: usize| u32::from_be_bytes(record[at..at + 4].try_into().unwrap());
            (word(8) as usize, word(12) as usize)
        })
        .expect("the font holds the table")
}

fn word_at(font: &[u8], at: usize) -> usize {
    usize::from(u16::from_be_bytes([font[at], font[at + 1]]))
}

/// A font is refused where a shaper would read it otherwise than the compile wrote it: a `maxp`, `hhea` or cmap of a version the compile does not write, a feature that holds params its tag does not, an extension lookup whose subtables are of two types, and a table directory entry of a NULL offset.
#[test]
fn a_table_a_shaper_reads_otherwise_is_refused() {
    let case = cases()
        .into_iter()
        .find(|case| case["name"] == "undispatched")
        .expect("the case");
    let base = request_in(&case, "shaper-undispatched");
    let font = unpack(case["font"].as_str().expect("a hash"), "otf");
    let (maxp, _) = table_at(&font, b"maxp");
    let (hhea, _) = table_at(&font, b"hhea");
    let (cmap, _) = table_at(&font, b"cmap");
    let (gsub, _) = table_at(&font, b"GSUB");
    let features = gsub + word_at(&font, gsub + 6);
    let calt = (0..word_at(&font, features))
        .map(|index| features + 2 + 6 * index)
        .find(|record| &font[*record..*record + 4] == b"calt")
        .map(|record| features + word_at(&font, record + 4))
        .expect("a calt feature");
    let lookups = gsub + word_at(&font, gsub + 8);
    let extension = (0..word_at(&font, lookups))
        .map(|index| lookups + word_at(&font, lookups + 2 + 2 * index))
        .find(|lookup| word_at(&font, *lookup) == 7 && word_at(&font, lookup + 4) > 1)
        .expect("an extension lookup of two subtables or more");
    let second = extension + word_at(&font, extension + 8);
    let os2 = (0..word_at(&font, 4))
        .map(|index| 12 + 16 * index)
        .find(|record| &font[*record..*record + 4] == b"OS/2")
        .expect("an OS/2 record");
    let edits: [(&str, usize, &[u8], &str); 6] = [
        ("maxp", maxp, &[0, 1], "its maxp is of version 0x00015000"),
        ("hhea", hhea, &[0, 2], "its hhea is of version 2.0"),
        ("cmap", cmap, &[0, 1], "its cmap is of version 1"),
        ("params", calt, &[0, 4], "its calt feature holds params"),
        (
            "extension",
            second + 2,
            &[0, 1],
            "subtables are of two types",
        ),
        (
            "null-offset",
            os2 + 8,
            &[0, 0, 0, 0],
            "its OS/2 table starts inside the table directory",
        ),
    ];
    for (name, at, bytes, phrase) in edits {
        let mut edited = font.clone();
        edited[at..at + bytes.len()].copy_from_slice(bytes);
        let path = scratch("readback", &format!("shaper-{name}")).join("font.otf");
        std::fs::write(&path, &edited).expect("writable");
        let mut request = base.clone();
        request["font"] = json!(path);
        let output = run(&format!("shaper-{name}"), &request);
        assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
        assert!(
            stderr(&output).contains(phrase),
            "{name}: {}",
            stderr(&output)
        );
    }
}

/// Two runs over one request answer the same bytes.
#[test]
fn a_read_back_is_deterministic() {
    let case = cases()
        .into_iter()
        .find(|case| case["name"] == "full")
        .expect("the case");
    let request = request_in(&case, "deterministic-full");
    let first = run("deterministic-first", &request);
    let second = run("deterministic-second", &request);
    assert!(first.status.success(), "{}", stderr(&first));
    assert_eq!(first.stdout, second.stdout);
}

/// A missing request, an argument past it and a flag are usage mistakes, each exiting 2 with nothing on stdout.
#[test]
fn a_malformed_command_line_is_a_usage_mistake() {
    for (arguments, line) in [
        (&["readback"][..], None),
        (&["readback", "a.json", "b.json"], None),
        (
            &["readback", "--bogus"],
            Some("ams-build: unknown flag --bogus"),
        ),
        (
            &["readback", "a.json", "-h"],
            Some("ams-build: unknown flag -h"),
        ),
    ] {
        let output = run_args(arguments);
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(output.stdout.is_empty());
        let errors = stderr(&output);
        assert!(errors.contains("ams-build readback <request>"), "{errors}");
        if let Some(line) = line {
            assert!(errors.starts_with(line), "{errors}");
        }
    }
}

/// A request of another format or shape, a font or plan that does not read, and a font that is not a CFF-flavored sfnt exit 1 with one message and nothing on stdout.
#[test]
fn a_request_or_a_file_that_does_not_read_is_refused() {
    let case = cases()
        .into_iter()
        .find(|case| case["name"] == "undispatched")
        .expect("the case");
    let base = request_in(&case, "refusals-undispatched");
    let truncated = scratch("readback", "truncated-font").join("font.otf");
    let font = unpack(case["font"].as_str().expect("a hash"), "otf");
    std::fs::write(&truncated, &font[..600]).expect("writable");
    let not_a_font = scratch("readback", "not-a-font").join("font.otf");
    std::fs::write(&not_a_font, b"\0\x01\0\0 a TrueType header").expect("writable");
    let edits: [(&str, Edit, &str); 6] = [
        (
            "format",
            |request, _, _| request["format"] = json!("ams-readback/0"),
            "its format is \"ams-readback/0\"",
        ),
        (
            "field",
            |request, _, _| request["extra"] = json!(1),
            "where it holds exactly",
        ),
        (
            "missing",
            |request, _, _| request["font"] = json!("tests/fixtures/readback/none.otf"),
            "none.otf",
        ),
        (
            "plan",
            |request, _, _| request["plan"] = json!("tests/fixtures/readback/cases.json"),
            "not an object",
        ),
        (
            "truncated",
            |request, truncated, _| request["font"] = json!(truncated),
            "past",
        ),
        (
            "not-a-font",
            |request, _, not_a_font| request["font"] = json!(not_a_font),
            "not a CFF-flavored OpenType font",
        ),
    ];
    for (name, edit, phrase) in edits {
        let mut request = base.clone();
        edit(&mut request, &truncated, &not_a_font);
        let output = run(&format!("refused-{name}"), &request);
        assert_eq!(output.status.code(), Some(1), "{name}: {}", stderr(&output));
        assert!(output.stdout.is_empty(), "{name}");
        let errors = stderr(&output);
        assert!(
            errors.starts_with("ams-build: ") && errors.contains(phrase),
            "{name}: {errors}"
        );
        assert_eq!(errors.lines().count(), 1, "{name}: {errors}");
    }
}
