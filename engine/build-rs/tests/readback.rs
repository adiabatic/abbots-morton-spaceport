//! `ams-build readback` through its command line: the summary and the coverage message it answers for each case of `tests/fixtures/readback/cases.json`, its refusals, and the command lines and requests it refuses ([`readback`'s module docs](../src/readback.rs) specify them).
//!
//! The fixtures, which `tests/fixtures/make_readback_fixtures.py` writes and describes, are small fonts compiled from the pipeline's mini fixture, with their plans and glyph-facts sidecars, each kept once, gzipped, in `tests/fixtures/readback/store/` under its hash: the whole Senior Regular with Bold beside it (the Latin features, a variation sequence, two kern records, its settlement lookup dispatched), an alphabet whose settlement lookup holds its rules itself, corruptions of both, and the calls of `engine/test_readback.py` and `engine/test_cosmetic.py` the writer keeps. Each case's files are unpacked to `target/test-scratch/readback/<case>/` and named there, relative to the crate's directory, in which the binary runs, so the report names the font as the golden does.
//!
//! The expected summaries and coverage messages under `tests/golden/readback/` are what Python's read-back (`readback.verify_font`, `glyph_facts.check_coverage`) writes over the same fonts and plans, which `make_readback_fixtures.py` writes and `engine/test_readback_fixtures.py` holds them to, and `engine/test_readback_parity.py` and `engine/tools/readback_parity.py` hold the crate's read-back to Python's over the pipeline's mini builds and the live build. A change that means to move a report is written with the fixture writer while the Python read-back stands; after it, the crate's output is written over the goldens with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test readback
//! ```
//!
//! and every difference read against the change before it is kept.

mod support;

use std::path::Path;
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read, scratch};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");

/// An edit of a request, given the truncated font's and the TrueType header's paths.
type Edit = fn(&mut Value, &Path, &Path);

fn cases() -> Vec<Value> {
    serde_json::from_str(&read(&manifest("tests/fixtures/readback/cases.json")))
        .expect("the cases are JSON")
}

/// A stored file's bytes, from its gzip member of no optional field.
fn unpack(digest: &str, kind: &str) -> Vec<u8> {
    let path = manifest(&format!("tests/fixtures/readback/store/{digest}.{kind}.gz"));
    let member = std::fs::read(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    assert_eq!(
        member[..4],
        [0x1f, 0x8b, 8, 0],
        "{}: a gzip member of no optional field",
        path.display()
    );
    miniz_oxide::inflate::decompress_to_vec(&member[10..member.len() - 8])
        .unwrap_or_else(|error| panic!("{}: {error:?}", path.display()))
}

/// The request a case names, its files unpacked to `target/test-scratch/readback/<case>/` and named relative to the crate's directory.
fn request(case: &Value) -> Value {
    let name = case["name"].as_str().expect("a name");
    let directory = scratch("readback", name);
    let place = |file: &str, digest: &Value, kind: &str| -> Value {
        let Some(digest) = digest.as_str() else {
            return Value::Null;
        };
        std::fs::write(directory.join(file), unpack(digest, kind)).expect("writable");
        json!(format!("target/test-scratch/readback/{name}/{file}"))
    };
    let coverage = match &case["coverage"] {
        Value::Null => Value::Null,
        coverage => json!({
            "facts": String::from_utf8(unpack(coverage["facts"].as_str().expect("a hash"), "json")).expect("UTF-8"),
            "runes": coverage["runes"],
        }),
    };
    json!({
        "format": "ams-readback/1",
        "font": place("font.otf", &case["font"], "otf"),
        "bold": place("bold.otf", &case["bold"], "otf"),
        "plan": place("plan.json", &case["plan"], "json"),
        "variation_sequences": case["variation_sequences"],
        "coverage": coverage,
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

/// Every case answers its golden summary, and its coverage message where it asks for the check; a case Python's read-back raises on is refused with a message naming why, and writes nothing on stdout.
#[test]
fn every_case_answers_the_python_read_back_s_report() {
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
        assert_eq!(answer["format"], "ams-readback/1", "{name}");
        assert!(output.stdout.ends_with(b"}\n"), "{name}: one line");
        expect_golden(
            &format!("{name}.json"),
            answer["summary"].as_str().expect("a summary"),
        );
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

/// The clean fonts pass, a corruption of each fails, and the count line follows the first fifty divergences.
#[test]
fn the_fixtures_pass_and_fail_where_they_should() {
    let report = |name: &str| -> Value {
        serde_json::from_str(&read(&manifest(&format!(
            "tests/golden/readback/{name}.json"
        ))))
        .expect("a golden is JSON")
    };
    for clean in ["full", "undispatched", "undispatched-glyph-swap"] {
        assert_eq!(report(clean)["pass"], true, "{clean}");
    }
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
    let base = request(&case);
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
