//! Tests of `ams-sweep review-corpus` through its command line: arguments and a request in; exit status, the answer on stdout, stderr and the output directory out. The unit tests in `src/review_corpus.rs`, `src/review_fragment.rs`, `src/review_units.rs` and `src/review_ink.rs` call the build's parts as functions; these check what only a process shows: a usage mistake exits 2, an input the subcommand refuses exits 1 with one line on stderr, and a clean build writes its corpus, its one answer line and nothing on stderr.
//!
//! The golden inputs (`tests/fixtures/review-corpus/`, which `tests/fixtures/make_review_corpus.py` writes and says the cases of) are a snapshot that holds no configuration and a build with no tables, whose fonts and kern tables differ, so the corpus holds glyph units and kern units and no table's; `engine/test_review_corpus.py` holds the Python build of the same inputs to the golden corpus under `tests/fixtures/review-corpus/golden/`. A corpus that changes on purpose is written again from the crate's own: `AMS_WRITE_CORPUS_GOLDEN=1 cargo test --manifest-path engine/sweep-rs/Cargo.toml --test review_corpus the_crate_writes_the_golden_corpus` writes the golden manifest and shards instead of comparing them, so the change shows in their diff.

use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{Duration, SystemTime};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

/// Asks `the_crate_writes_the_golden_corpus` to write the golden corpus from the crate's in place of comparing the two.
const WRITE_GOLDEN: &str = "AMS_WRITE_CORPUS_GOLDEN";

/// The build's alphabet (`alphabet.ALPHABET`): the three boundary tokens and the Quikscript letters.
const ALPHABET: [u32; 47] = [
    0x20, 0xB7, 0x200C, 0xE650, 0xE651, 0xE652, 0xE653, 0xE654, 0xE655, 0xE656, 0xE657, 0xE658,
    0xE659, 0xE65A, 0xE65B, 0xE65C, 0xE65D, 0xE65E, 0xE65F, 0xE660, 0xE661, 0xE662, 0xE663, 0xE664,
    0xE665, 0xE666, 0xE667, 0xE668, 0xE669, 0xE66A, 0xE66B, 0xE66C, 0xE670, 0xE671, 0xE672, 0xE673,
    0xE674, 0xE675, 0xE676, 0xE677, 0xE678, 0xE679, 0xE67A, 0xE67B, 0xE67C, 0xE67D, 0xE67E,
];

fn fixture() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/review-corpus")
}

fn copy_tree(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).expect("the scratch directory is makeable");
    for entry in std::fs::read_dir(from).expect("the fixture reads") {
        let entry = entry.expect("the fixture lists");
        let target = to.join(entry.file_name());
        if entry
            .file_type()
            .expect("a fixture entry has a type")
            .is_dir()
        {
            copy_tree(&entry.path(), &target);
        } else {
            std::fs::copy(entry.path(), &target).expect("the fixture copies");
        }
    }
}

/// The golden inputs copied into this test's own scratch directory under `target/`, cleared first, every input's modification time set to the start of 2026, before the corpus build's epoch, so the manifest's `generated_at` is the epoch.
fn inputs(name: &str) -> PathBuf {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/review-corpus-cli")
        .join(name);
    let _ = std::fs::remove_dir_all(&root);
    for part in ["snapshot", "new", "static"] {
        copy_tree(&fixture().join(part), &root.join(part));
    }
    let time = SystemTime::UNIX_EPOCH + Duration::from_secs(1_767_225_600);
    for file in [
        "snapshot/snapshot.json",
        "new/Senior-Regular.otf",
        "new/kern.tsv",
        "new/kern-inventory.json",
    ] {
        std::fs::File::options()
            .write(true)
            .open(root.join(file))
            .and_then(|handle| handle.set_modified(time))
            .expect("an input's time sets");
    }
    root
}

fn word(path: &Path) -> String {
    path.to_str().expect("a scratch path is Unicode").to_owned()
}

/// The request for a build of the golden inputs under `root` into `root/out`, with `snapshot` the snapshot or none; `root` is a directory under the crate's, which holds no link, so its paths are resolved as written.
fn request(root: &Path, snapshot: bool) -> serde_json::Value {
    serde_json::json!({
        "format": "ams-review-corpus-request/1",
        "out": word(&root.join("out")),
        "snapshot": snapshot.then(|| word(&root.join("snapshot"))),
        "new": word(&root.join("new")),
        "after_font": word(&root.join("new/Senior-Regular.otf")),
        "spec": null,
        "repo_root": word(root),
        "static_dir": word(&root.join("static")),
        "sweep_record": null,
        "accept_method": "window-diff/2",
        "context": 2,
        "batch_size": 300,
        "alphabet": ALPHABET.as_slice(),
        "repo_head": "unknown",
        "inputs_fingerprint": {"font_inputs": "font-inputs", "review_code": "review-code", "static": "static"},
        "resolved": {
            "snapshot": snapshot.then(|| word(&root.join("snapshot"))),
            "new": word(&root.join("new")),
            "before_font": word(&root.join(if snapshot { "snapshot/Senior-Regular.otf" } else { "new/Senior-Regular.otf" })),
            "after_font": word(&root.join("new/Senior-Regular.otf")),
        },
    })
}

fn run(arguments: &[&str], input: Option<&str>) -> Output {
    let mut child = Command::new(SWEEP)
        .arg("review-corpus")
        .args(arguments)
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary starts");
    if let Some(input) = input {
        child
            .stdin
            .take()
            .expect("piped")
            .write_all(input.as_bytes())
            .expect("the request writes");
    }
    child.wait_with_output().expect("the binary runs")
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("UTF-8 output")
}

/// One line on stderr, exit 1, nothing on stdout.
fn refused(output: &Output) -> String {
    assert_eq!(output.status.code(), Some(1), "{}", text(&output.stderr));
    assert!(output.stdout.is_empty());
    let stderr = text(&output.stderr);
    assert_eq!(stderr.lines().count(), 1, "{stderr}");
    stderr
}

#[test]
fn a_usage_mistake_exits_2() {
    for arguments in [
        &[][..],
        &["a.json", "b.json"],
        &["-", "--threads=0"],
        &["-", "--threads=2", "--threads=3"],
        &["-", "--spec=spec.json"],
    ] {
        let output = run(arguments, None);
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(output.stdout.is_empty());
    }
}

#[test]
fn a_request_it_does_not_read_is_refused_on_one_line() {
    let root = inputs("refused");
    assert!(refused(&run(&["-"], Some("not JSON"))).contains("not JSON"));
    let mut missing = request(&root, true);
    missing
        .as_object_mut()
        .expect("an object")
        .remove("batch_size");
    assert!(refused(&run(&["-"], Some(&missing.to_string()))).contains("batch_size"));
    let mut gone = request(&root, true);
    gone["snapshot"] = serde_json::json!(word(&root.join("no-snapshot")));
    gone["resolved"]["snapshot"] = gone["snapshot"].clone();
    assert!(refused(&run(&["-"], Some(&gone.to_string()))).contains("snapshot.json"));
}

/// The corpus the crate builds of the golden inputs is the golden corpus, or, with [`WRITE_GOLDEN`] set, is written as it; its fonts are the inputs, its static files the app's but the dot file, beside the placeholder page; and the answer is one line.
#[test]
fn the_crate_writes_the_golden_corpus() {
    let root = inputs("golden");
    let request = request(&root, true);
    let output = run(&["-", "--threads=2"], Some(&request.to_string()));
    assert_eq!(output.status.code(), Some(0), "{}", text(&output.stderr));
    assert!(output.stderr.is_empty());
    let answer: serde_json::Value =
        serde_json::from_slice(&output.stdout).expect("the answer is JSON");
    assert_eq!(answer["state"], "built");
    assert_eq!(answer["pruned"], serde_json::json!([]));
    let out = root.join("out");
    let golden = fixture().join("golden");
    let mut written: Vec<String> = vec!["manifest.json".to_owned()];
    for entry in std::fs::read_dir(out.join("units")).expect("the shards list") {
        let name = entry.expect("a shard").file_name();
        written.push(format!("units/{}", name.to_string_lossy()));
    }
    written.sort();
    if std::env::var_os(WRITE_GOLDEN).is_some() {
        let _ = std::fs::remove_dir_all(&golden);
        std::fs::create_dir_all(golden.join("units")).expect("the golden directory is makeable");
        for name in &written {
            std::fs::copy(out.join(name), golden.join(name)).expect("the golden corpus writes");
        }
        return;
    }
    let mut expected: Vec<String> = vec!["manifest.json".to_owned()];
    for entry in std::fs::read_dir(golden.join("units")).expect("the golden shards list") {
        let name = entry.expect("a golden shard").file_name();
        expected.push(format!("units/{}", name.to_string_lossy()));
    }
    expected.sort();
    assert_eq!(written, expected);
    for name in &written {
        assert_eq!(
            text(&std::fs::read(out.join(name)).expect("a corpus file reads")),
            text(&std::fs::read(golden.join(name)).expect("a golden file reads")),
            "{name}"
        );
    }
    for (copy, source) in [
        ("fonts/before.otf", "snapshot/Senior-Regular.otf"),
        ("fonts/after.otf", "new/Senior-Regular.otf"),
        ("app.js", "static/app.js"),
        ("sub/style.css", "static/sub/style.css"),
    ] {
        assert_eq!(
            std::fs::read(out.join(copy)).expect("a copy reads"),
            std::fs::read(root.join(source)).expect("a source reads"),
            "{copy}"
        );
    }
    assert!(!out.join(".hidden").exists());
    assert!(
        text(&std::fs::read(out.join("index.html")).expect("the placeholder reads"))
            .contains("placeholder")
    );
}

/// A build over a corpus already there deletes the shards no class lists, names them in its answer, and leaves a file that is not a shard; with no snapshot, the corpus holds no unit and both fonts are the new one.
#[test]
fn a_build_prunes_the_shards_of_classes_that_are_gone() {
    let root = inputs("pruned");
    std::fs::create_dir_all(root.join("out/units")).expect("the corpus directory is makeable");
    for name in ["joins.json", ".old.json", "notes.txt"] {
        std::fs::write(root.join("out/units").join(name), "[]\n").expect("a stale file writes");
    }
    let output = run(&["-"], Some(&request(&root, false).to_string()));
    assert_eq!(output.status.code(), Some(0), "{}", text(&output.stderr));
    let answer: serde_json::Value =
        serde_json::from_slice(&output.stdout).expect("the answer is JSON");
    assert_eq!(answer["units"], 0);
    assert_eq!(answer["snapshot"], serde_json::Value::Null);
    assert_eq!(
        answer["pruned"],
        serde_json::json!([".old.json", "joins.json"])
    );
    assert!(root.join("out/units/notes.txt").exists());
    assert_eq!(
        std::fs::read(root.join("out/fonts/before.otf")).expect("a copy reads"),
        std::fs::read(root.join("new/Senior-Regular.otf")).expect("the font reads")
    );
}
