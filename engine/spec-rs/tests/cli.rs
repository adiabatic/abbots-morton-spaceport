//! The binary as a process: every input named on the command line, usage mistakes exiting 2, the `ams-spec-load/1` document for a store that loads and for one that does not, and `read-yaml` and `read-glyph-files` over texts on its standard input.

use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Output, Stdio};

use serde_json::Value as J;

fn case(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("tests/cases")
        .join(name)
}

fn schema() -> String {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../schema")
        .display()
        .to_string()
}

fn run(arguments: &[String]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_ams-spec"))
        .args(arguments)
        .output()
        .unwrap()
}

fn inputs(dir: &std::path::Path, extra: &[&str]) -> Vec<String> {
    let path = |file: &str| dir.join(file).display().to_string();
    let mut arguments = vec![
        path("runes"),
        path("script.yaml"),
        schema(),
        format!("--glyphs={}", path("punctuation.yaml")),
        format!("--root={}", dir.display()),
    ];
    arguments.extend(extra.iter().map(|argument| argument.to_string()));
    arguments
}

const LOADS: &str = "spec_load_test_ductus_prose_survives_loading";
const REFUSED: &str = "spec_load_test_forbidden_stance_id";

#[test]
fn every_input_is_named_or_the_command_line_is_a_usage_mistake() {
    let dir = case(LOADS);
    let full = inputs(&dir, &["--no-omissions"]);
    for missing in ["--glyphs=", "--root=", "--no-omissions"] {
        let arguments: Vec<String> = std::iter::once("dump".to_string())
            .chain(
                full.iter()
                    .filter(|argument| !argument.starts_with(missing))
                    .cloned(),
            )
            .collect();
        let output = run(&arguments);
        assert_eq!(output.status.code(), Some(2), "without {missing}");
        assert!(output.stdout.is_empty());
    }
    let both: Vec<String> = std::iter::once("dump".to_string())
        .chain(inputs(&dir, &["--no-omissions", "--omissions=x.yaml"]))
        .collect();
    assert_eq!(run(&both).status.code(), Some(2));
    assert_eq!(run(&["bogus".to_string()]).status.code(), Some(2));
    assert_eq!(run(&[]).status.code(), Some(2));
}

#[test]
fn a_loaded_store_is_one_document_holding_the_three_documents() {
    let arguments: Vec<String> = std::iter::once("load".to_string())
        .chain(inputs(&case(LOADS), &["--no-omissions"]))
        .collect();
    let output = run(&arguments);
    assert_eq!(output.status.code(), Some(0));
    assert!(output.stderr.is_empty());
    let text = String::from_utf8(output.stdout).unwrap();
    let document: J = serde_json::from_str(&text).unwrap();
    assert_eq!(document["format"], "ams-spec-load/1");
    assert_eq!(document["warnings"], J::Array(vec![]));
    assert_eq!(document["spec"]["format"], "ams-spec/1");
    assert_eq!(document["kern"]["narrowed"], false);
    assert!(document["extras"]["cosmetic"].is_object());
    assert!(document["error"].is_null());
    let dump: Vec<String> = std::iter::once("dump".to_string())
        .chain(inputs(&case(LOADS), &["--no-omissions"]))
        .collect();
    let dumped = String::from_utf8(run(&dump).stdout).unwrap();
    assert!(text.contains(&format!("\"spec\":{},\"kern\":", dumped.trim_end())));
}

#[test]
fn a_refused_store_is_one_document_holding_each_issue() {
    let arguments: Vec<String> = std::iter::once("load".to_string())
        .chain(inputs(&case(REFUSED), &["--no-omissions"]))
        .collect();
    let output = run(&arguments);
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stderr.is_empty());
    let document: J = serde_json::from_slice(&output.stdout).unwrap();
    assert!(
        document["spec"].is_null() && document["kern"].is_null() && document["extras"].is_null()
    );
    let error = &document["error"];
    assert_eq!(error["kind"], "SpecError");
    let issue = &error["issues"][0];
    assert_eq!(issue["file"], "runes/qsIt.yaml");
    assert!(issue["line"].is_u64());
    let issues = error["issues"].as_array().unwrap();
    assert!(
        issues
            .iter()
            .any(|issue| issue["path"] == "stances.before-day")
    );
    let first = format!(
        "{}:{} at {}: {}",
        issue["file"].as_str().unwrap(),
        issue["line"],
        issue["path"].as_str().unwrap(),
        issue["message"].as_str().unwrap()
    );
    assert!(error["message"].as_str().unwrap().starts_with(&first));
    let dump: Vec<String> = std::iter::once("dump".to_string())
        .chain(inputs(&case(REFUSED), &["--no-omissions"]))
        .collect();
    let refused = run(&dump);
    assert_eq!(refused.status.code(), Some(1));
    assert_eq!(
        String::from_utf8(refused.stderr).unwrap(),
        format!("{}\n", error["message"].as_str().unwrap())
    );
}

#[test]
fn a_store_without_rune_files_is_refused() {
    let empty = std::env::temp_dir().join(format!("ams-spec-cli-empty-{}", std::process::id()));
    std::fs::create_dir_all(&empty).unwrap();
    let dir = case(LOADS);
    let runes = empty.display().to_string();
    let arguments = vec![
        "dump".to_string(),
        runes.clone(),
        dir.join("script.yaml").display().to_string(),
        schema(),
        "--glyphs=none.yaml".to_string(),
        format!("--root={}", dir.display()),
        "--no-omissions".to_string(),
    ];
    let output = run(&arguments);
    let _ = std::fs::remove_dir_all(&empty);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(
        String::from_utf8(output.stderr).unwrap(),
        format!("{runes}: no rune files found under {runes}\n")
    );
}

fn read_texts(command: &str, arguments: &[&str], stdin: &str) -> Output {
    let mut child = Command::new(env!("CARGO_BIN_EXE_ams-spec"))
        .arg(command)
        .args(arguments)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    // A binary that refuses its arguments exits before it reads, and the write then fails, which changes nothing the test checks.
    let _ = child.stdin.take().unwrap().write_all(stdin.as_bytes());
    child.wait_with_output().unwrap()
}

#[test]
fn read_yaml_answers_each_text_in_one_document() {
    let output = read_texts("read-yaml", &[], r#"["a: 1\n", "a: 1\na: 2\n", ""]"#);
    assert_eq!(output.status.code(), Some(0));
    assert!(output.stderr.is_empty());
    let document: J = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(document["format"], "ams-spec-yaml/1");
    let texts = document["texts"].as_array().unwrap();
    assert_eq!(texts.len(), 3);
    assert_eq!(texts[0]["documents"], serde_json::json!([{"a": 1}]));
    assert_eq!(texts[1]["line"], 2);
    assert!(texts[1]["error"].is_string());
    assert_eq!(texts[2]["documents"], serde_json::json!([]));
}

/// `read-glyph-files` answers each text in order: its documents with every float as it is written, the glyph records that share a bitmap, and a refusal by its line.
#[test]
fn read_glyph_files_answers_each_text_in_one_document() {
    let texts = serde_json::json!([
        "glyphs:\n  acute: {bitmap: &A ['#']}\n  uni0301: {bitmap: *A}\n",
        "metadata: {version: 17.100}\n",
        "a: 1\na: 2\n",
    ]);
    let output = read_texts("read-glyph-files", &[], &texts.to_string());
    assert_eq!(output.status.code(), Some(0));
    assert!(output.stderr.is_empty());
    let document: J = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(document["format"], "ams-spec-glyph-files/1");
    let texts = document["texts"].as_array().unwrap();
    assert_eq!(texts.len(), 3);
    assert_eq!(
        texts[0],
        serde_json::json!({
            "documents": [{"glyphs": {"acute": {"bitmap": ["#"]}, "uni0301": {"bitmap": ["#"]}}}],
            "shared_bitmaps": [[["acute", "uni0301"]]],
        })
    );
    assert_eq!(
        texts[1],
        serde_json::json!({
            "documents": [{"metadata": {"version": [17.1, "17.100"]}}],
            "shared_bitmaps": [[]],
        })
    );
    assert_eq!(texts[2]["line"], 2);
    assert!(texts[2]["error"].is_string());
}

#[test]
fn the_readers_refuse_arguments_and_input_that_is_not_an_array_of_texts() {
    for (arguments, stdin) in [
        (vec!["extra"], "[]"),
        (vec![], "{}"),
        (vec![], "[1]"),
        (vec![], "not json"),
    ] {
        for command in ["read-yaml", "read-glyph-files"] {
            let output = read_texts(command, &arguments, stdin);
            assert_eq!(
                output.status.code(),
                Some(2),
                "{command} {arguments:?} {stdin}"
            );
            assert!(output.stdout.is_empty());
        }
    }
}
