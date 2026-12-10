//! `ams-build glyph-chain` through its command line, over two fixture builds: the files it writes and the answer it gives, the texts it answers in place of files, the files it leaves in place, its timings, the kern stage's refusals, and the inputs it refuses.
//!
//! Each fixture under `tests/fixtures/glyph-chain/<fixture>/` holds a spec's dump (`spec.json`, `kernel_io.write_spec`), the kernel's `default` tables for it (`head-default.txt`, the head file's line unpacked, and `joins-default.tsv`, both from `run_build.build_tables(…, configs=("default",))`), and the request's fields the dump leaves out (`extras.json`, as `glyph_chain_exec.request_document` writes them, the allow-list blessing some of the findings). The tests write the head file and its windows head around the head line themselves. `engine/test_glyph_chain_exec.py` runs the build's side of the boundary over the same fixtures.
//!
//! - `letters`: three of `engine/pipeline/fixtures.py`'s mini letters (·Pea, ·Tea and ·It) with kern records, a cosmetic set redrawing ·It, a variation selector naming a settled cell and two unjoined cells, the `period` kern glyph and a kern group. Its tables are the kernel's for the same spec with ·Tea's `policy.order` `(full, half)`, and its dump orders ·Tea `(half, full)`, so ·Tea's isolated cell, `half` unjoined, is no settled cell and the kern stage realizes it for ·Tea's ss10 copy.
//! - `marked`: `engine/test_kern_glyphs.py`'s alphabet (`load` with its glyph file), whose registry lists five punctuation marks as kern glyphs and has the ZWNJ and the namer dot: letter records, a mark's own record, a group's, and a ligature stance's inherited one, over the join rows', the ZWNJ's, the run edge's, the namer dot's and the overlay's breaks.
//!
//! The expected files under `tests/golden/glyph-chain/<fixture>/` are the crate's own output. After a change that means to move them, rewrite them from the crate's output with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test glyph_chain
//! ```
//!
//! and read the difference before keeping them.

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use sha2::Digest as _;

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STAMP: &str = "glyph-chain-cli";
const OUTPUTS: [(&str, &str); 4] = [
    ("kern_tsv", "kern.tsv"),
    ("kern_classes", "kern-classes.json"),
    ("glyph_facts", "glyph-facts.json"),
    ("summary", "summary.json"),
];

fn manifest(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join(path)
}

fn read(path: &Path) -> String {
    std::fs::read_to_string(path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
}

fn fixture(name: &str, file: &str) -> String {
    read(&manifest(&format!(
        "tests/fixtures/glyph-chain/{name}/{file}"
    )))
}

/// Holds `actual` to the golden file `file` of `name`, or writes it there with `AMS_BLESS_GOLDEN` set.
fn expect_golden(name: &str, file: &str, actual: &str) {
    let path = manifest(&format!("tests/golden/glyph-chain/{name}/{file}"));
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::create_dir_all(path.parent().expect("a golden has a directory"))
            .expect("makeable");
        std::fs::write(&path, actual).expect("writable");
        return;
    }
    assert_eq!(actual, read(&path), "{name}/{file}");
}

/// This test's own scratch directory under the gitignored `target/`, cleared first.
fn scratch(name: &str) -> PathBuf {
    let directory = manifest("target/test-scratch/glyph-chain").join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// The CRC-32 gzip's trailer records, a bit at a time.
fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    for byte in bytes {
        crc ^= u32::from(*byte);
        for _ in 0..8 {
            crc = if crc & 1 == 1 {
                0xEDB8_8320 ^ (crc >> 1)
            } else {
                crc >> 1
            };
        }
    }
    !crc
}

/// `bytes` as one gzip member with no flag, its deflate stream stored blocks.
fn gzipped(bytes: &[u8]) -> Vec<u8> {
    let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    let chunks: Vec<&[u8]> = if bytes.is_empty() {
        vec![&[]]
    } else {
        bytes.chunks(0xFFFF).collect()
    };
    for (position, chunk) in chunks.iter().enumerate() {
        member.push(u8::from(position + 1 == chunks.len()));
        let length = u16::try_from(chunk.len()).expect("a stored block holds at most 65535 bytes");
        member.extend_from_slice(&length.to_le_bytes());
        member.extend_from_slice(&(!length).to_le_bytes());
        member.extend_from_slice(chunk);
    }
    member.extend_from_slice(&crc32(bytes).to_le_bytes());
    member.extend_from_slice(&u32::try_from(bytes.len()).expect("small").to_le_bytes());
    member
}

fn sha256(bytes: &[u8]) -> String {
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// Writes the `default` configuration's head file around `line`, its windows head stamped `stamp`, and its join table, under `directory`.
fn write_tables(directory: &Path, line: &str, joins: &str, stamp: &str) {
    let packed = gzipped(line.as_bytes());
    std::fs::write(directory.join("windows-default.head.json.gz"), &packed).expect("writable");
    let head = json!({
        "format": "ams-row-delta-head/1",
        "output": "windows-default.tsv.gz",
        "generation": 1,
        "content": 0,
        "stamps": {
            "inputs": stamp,
            "table_digest": "unread",
            "head_file": {
                "name": "windows-default.head.json.gz",
                "size": packed.len(),
                "sha256": sha256(&packed),
            },
        },
        "base": {"name": "windows-default.tsv.gz.1.base", "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
        "segments": [],
        "merge": "key",
    });
    std::fs::write(
        directory.join("windows-default.tsv.gz.head"),
        head.to_string(),
    )
    .expect("writable");
    std::fs::write(directory.join("joins-default.tsv"), joins).expect("writable");
}

/// The request over the tables under `directory`, every output written there too, with `extras` for the fields the dump leaves out.
fn request(directory: &Path, extras: &Value) -> Value {
    let path = |name: &str| directory.join(name).to_str().expect("Unicode").to_owned();
    let mut request = json!({
        "format": "ams-glyph-chain-request/1",
        "inputs": STAMP,
        "tables": [{
            "config": "default",
            "head": path("windows-default.tsv.gz.head"),
            "head_file": path("windows-default.head.json.gz"),
            "joins": path("joins-default.tsv"),
        }],
        "outputs": {},
        "answered": [],
    });
    for (key, value) in extras.as_object().expect("the extras are an object") {
        request[key] = value.clone();
    }
    for (key, name) in OUTPUTS {
        request["outputs"][key] = json!(path(name));
    }
    request
}

fn extras(name: &str) -> Value {
    serde_json::from_str(&fixture(name, "extras.json")).expect("the extras parse")
}

/// Writes fixture `name`'s spec and `request` under `directory`, and runs the binary over them with `flags`.
fn run_over(name: &str, directory: &Path, request: &Value, flags: &[&str]) -> Output {
    std::fs::write(directory.join("spec.json"), fixture(name, "spec.json")).expect("writable");
    std::fs::write(directory.join("request.json"), request.to_string()).expect("writable");
    let mut line = vec![
        "glyph-chain".to_owned(),
        directory
            .join("spec.json")
            .to_str()
            .expect("Unicode")
            .to_owned(),
        directory
            .join("request.json")
            .to_str()
            .expect("Unicode")
            .to_owned(),
    ];
    line.extend(flags.iter().map(|flag| (*flag).to_owned()));
    Command::new(BUILD)
        .args(&line)
        .output()
        .expect("the binary this crate just built runs")
}

/// A scratch directory holding fixture `name`'s tables.
fn tables_of(name: &str, run: &str) -> PathBuf {
    let directory = scratch(run);
    write_tables(
        &directory,
        &fixture(name, "head-default.txt"),
        &fixture(name, "joins-default.tsv"),
        STAMP,
    );
    directory
}

fn fixture_run(name: &str, run: &str, flags: &[&str]) -> (PathBuf, Output) {
    let directory = tables_of(name, run);
    let output = run_over(name, &directory, &request(&directory, &extras(name)), flags);
    (directory, output)
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

fn whole(name: &str) -> Value {
    let (directory, output) = fixture_run(name, &format!("whole-{name}"), &[]);
    assert_eq!(text(&output.stderr), "");
    assert!(output.status.success());
    for (_, file) in OUTPUTS {
        expect_golden(name, file, &read(&directory.join(file)));
    }
    expect_golden(name, "answer.json", &text(&output.stdout));
    serde_json::from_slice(&output.stdout).expect("JSON")
}

/// The letters fixture writes each file and answers every minted glyph: a realized overlay source among them, the copies' sources, a variation sequence's settled cell and its drawn unjoined cells, the findings and the resolution.
#[test]
fn the_letters_fixture_writes_its_files_and_answers() {
    let answer = whole("letters");
    let realized = answer["glyphs"]["realized"].as_array().expect("a list");
    assert_eq!(realized.len(), 1);
    assert_eq!(
        realized[0]["cell"],
        json!(["qsTea", "half", null, null, []])
    );
    assert_eq!(
        answer["ss10_sources"]["qsTea.ss10"],
        json!(["qsTea", "half", null, null, []])
    );
    assert_eq!(
        answer["cosmetic_sources"]["qsIt.sole.ss06"],
        json!(["qsIt", "sole", null, null, []])
    );
    let drawn: Vec<&str> = answer["summary"]["variation_sequences"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|entry| entry["drawn"].as_str().expect("a string"))
        .collect();
    assert_eq!(drawn, ["unjoined cell", "unjoined cell", "settled cell"]);
    assert_eq!(answer["texts"], json!({}));
}

/// The marked alphabet kerns its marks, its group, its letters and a ligature's inherited record over every kind of break.
#[test]
fn the_marked_fixture_kerns_marks_groups_and_inherited_records() {
    let answer = whole("marked");
    let tsv = read(&manifest("tests/golden/glyph-chain/marked/kern.tsv"));
    for needle in [
        "(inherited)",
        "kern_groups.both.kern[0]",
        "glyphs.period.prop.kern[0]",
    ] {
        assert!(tsv.contains(needle), "{needle}");
    }
    let configs: Vec<&str> = answer["resolution"]["configs"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|config| config.as_str().expect("a string"))
        .collect();
    assert_eq!(configs, ["default", "ss10"]);
}

/// Asked for in the answer, `kern.tsv`, `kern-classes.json` and the sidecar come back as texts, the bytes the files would hold, and no file is written for them; asked for in part, the answer carries those and the request's paths get the rest.
#[test]
fn the_kern_files_and_the_facts_can_be_answered_in_place_of_files() {
    let directory = tables_of("letters", "answered");
    let mut whole = request(&directory, &extras("letters"));
    for file in ["kern_tsv", "kern_classes", "glyph_facts"] {
        whole["outputs"][file] = Value::Null;
    }
    whole["answered"] = json!(["kern_tsv", "kern_classes", "glyph_facts"]);
    let output = run_over("letters", &directory, &whole, &[]);
    assert!(output.status.success(), "{}", text(&output.stderr));
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    let texts = answer["texts"].as_object().expect("an object");
    assert_eq!(
        texts.keys().collect::<Vec<_>>(),
        ["kern_tsv", "kern_classes", "glyph_facts"]
    );
    for (field, file) in [
        ("kern_tsv", "kern.tsv"),
        ("kern_classes", "kern-classes.json"),
        ("glyph_facts", "glyph-facts.json"),
    ] {
        expect_golden("letters", file, texts[field].as_str().expect("text"));
        assert!(!directory.join(file).exists(), "{file}");
    }

    let directory = tables_of("letters", "answered-in-part");
    let mut in_part = request(&directory, &extras("letters"));
    in_part["outputs"]["kern_classes"] = Value::Null;
    in_part["outputs"]["glyph_facts"] = Value::Null;
    in_part["answered"] = json!(["kern_classes", "glyph_facts"]);
    let output = run_over("letters", &directory, &in_part, &[]);
    assert!(output.status.success(), "{}", text(&output.stderr));
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    let texts = answer["texts"].as_object().expect("an object");
    assert_eq!(
        texts.keys().collect::<Vec<_>>(),
        ["kern_classes", "glyph_facts"]
    );
    assert!(!directory.join("kern-classes.json").exists());
    expect_golden("letters", "kern.tsv", &read(&directory.join("kern.tsv")));
}

/// A file that already holds the bytes a run would write is left in place, so its modification time does not move; a file that differs is written over.
#[test]
fn a_file_that_comes_out_the_same_is_left_in_place() {
    let (directory, first) = fixture_run("letters", "kept", &[]);
    assert!(first.status.success());
    let stale = directory.join("kern.tsv");
    let kept = directory.join("kern-classes.json");
    std::fs::write(&stale, "stale\n").expect("writable");
    let held = std::fs::metadata(&kept)
        .and_then(|meta| meta.modified())
        .expect("written");
    std::thread::sleep(std::time::Duration::from_millis(20));
    let second = run_over(
        "letters",
        &directory,
        &request(&directory, &extras("letters")),
        &[],
    );
    assert!(second.status.success());
    expect_golden("letters", "kern.tsv", &read(&stale));
    let after = std::fs::metadata(&kept)
        .and_then(|meta| meta.modified())
        .expect("written");
    assert_eq!(held, after);
}

/// `--timings` adds one line a stage on stderr, in stage order, and changes nothing else.
#[test]
fn timings_name_each_stage_in_order() {
    let (_directory, output) = fixture_run("letters", "timings", &["--timings", "--timings"]);
    assert!(output.status.success());
    expect_golden("letters", "answer.json", &text(&output.stdout));
    let labels: Vec<String> = text(&output.stderr)
        .lines()
        .map(|line| {
            let mut words = line.split(' ');
            assert_eq!(words.next(), Some("[t]"), "{line}");
            let label = words.next().expect("a label").to_owned();
            let seconds = words.next().expect("a time");
            assert!(seconds.ends_with('s') && seconds[..seconds.len() - 1].parse::<f64>().is_ok());
            label
        })
        .collect();
    assert_eq!(
        labels,
        [
            "glyph_chain_read",
            "glyph_minting",
            "kern",
            "defect_gates",
            "glyph_facts",
            "glyph_chain_total"
        ]
    );
}

/// Each authoring error is answered with exit 0 and its message, and nothing is written: a record that matches no break, two records that match the same breaks with different values, and a record that tells apart two cells of one side.
#[test]
fn an_authoring_error_is_answered_and_writes_nothing() {
    let record = |right: Value, by: i64, own: Option<(&str, &str)>, index: usize| {
        let mut record = json!({
            "rune": "qsIt", "right": right, "by": by, "stance": null, "entry": null, "bitmap": null,
            "why": null, "provenance": ["glyph_data/runes/qsIt.yaml", format!("kern[{index}]")],
        });
        if let Some((key, value)) = own {
            record[key] = json!(value);
        }
        record
    };
    let follower = |extra: &[(&str, &str)]| {
        let mut follower = json!({
            "family": ["qsTea"], "klass": null, "stance": null, "exit": null, "bitmap": null,
            "except_": [], "glyph": [],
        });
        for (key, value) in extra {
            follower[*key] = json!(value);
        }
        follower
    };
    let cases = [
        (
            "unmatched",
            vec![record(follower(&[("exit", "top")]), -1, None, 0)],
        ),
        (
            "incomparable",
            vec![
                record(follower(&[]), -1, None, 0),
                record(follower(&[("klass", "can-enter-at-baseline")]), -2, None, 1),
            ],
        ),
        (
            "narrower",
            vec![record(follower(&[]), -1, Some(("entry", "baseline")), 0)],
        ),
    ];
    for (case, records) in cases {
        let directory = tables_of("letters", &format!("issues-{case}"));
        let mut extras = extras("letters");
        extras["kern"]["runes"]["qsIt"]["records"] = Value::Array(records);
        let output = run_over("letters", &directory, &request(&directory, &extras), &[]);
        assert!(output.status.success(), "{case}: {}", text(&output.stderr));
        expect_golden(
            "letters",
            &format!("issues-{case}.json"),
            &text(&output.stdout),
        );
        for (_, file) in OUTPUTS {
            assert!(!directory.join(file).exists(), "{case}: {file}");
        }
    }
}

/// A join row that breaks where its left cell exits live breaks the invariant the stage rests on: the message is the kernel's, answered with exit 0 and nothing written.
#[test]
fn a_broken_break_invariant_is_answered_and_writes_nothing() {
    let directory = scratch("internal");
    let joins = fixture("letters", "joins-default.tsv");
    let mut lines: Vec<String> = joins.lines().map(str::to_owned).collect();
    let at = lines
        .iter()
        .position(|line| {
            line.split('\t')
                .nth(2)
                .is_some_and(|junction| junction == "baseline")
        })
        .expect("the fixture joins at the baseline");
    let fields: Vec<&str> = lines[at].split('\t').collect();
    let (left, right) = (fields[0].to_owned(), fields[1].to_owned());
    lines[at] = format!("{left}\t{right}\tbreak\t0");
    write_tables(
        &directory,
        &fixture("letters", "head-default.txt"),
        &format!("{}\n", lines.join("\n")),
        STAMP,
    );
    let output = run_over(
        "letters",
        &directory,
        &request(&directory, &extras("letters")),
        &[],
    );
    assert!(output.status.success(), "{}", text(&output.stderr));
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(answer["format"], "ams-glyph-chain/1");
    let message = answer["kern_internal"]
        .as_str()
        .expect("an internal message");
    assert!(
        message.contains(&left) && message.contains("exactly when"),
        "{message}"
    );
    assert!(!directory.join("kern.tsv").exists());
}

/// An edit of a refused case's inputs: its scratch directory and its request.
type Edit = Box<dyn Fn(&Path, &mut Value)>;

/// Each input the docs refuse exits 1 with its message and nothing on stdout.
#[test]
fn a_refused_input_exits_1_with_its_message() {
    let cases: [(&str, Edit, &str); 10] = [
        (
            "stamp",
            Box::new(|_, request| request["inputs"] = json!("another")),
            "the head is stamped \"glyph-chain-cli\" where the build is stamped \"another\"",
        ),
        (
            "head-file",
            Box::new(|directory, _| {
                std::fs::write(
                    directory.join("windows-default.head.json.gz"),
                    gzipped(b"other\n"),
                )
                .expect("writable");
            }),
            "is not the head file its head records: the build that wrote it never committed",
        ),
        (
            "field",
            Box::new(|_, request| request["extra"] = json!(1)),
            "the request holds the fields",
        ),
        (
            "allow",
            Box::new(|_, request| request["allow"] = json!(["b", "a"])),
            "allow[1] is not after allow[0], where the signatures strictly ascend",
        ),
        (
            "dots",
            Box::new(|_, request| request["namer_dots"] = json!([])),
            "namer_dots lists 0 drawings",
        ),
        (
            "cosmetic",
            Box::new(|_, request| {
                request["cosmetic"] = json!({"qsNo": [{"feature": "ss06", "stance": "loop", "bitmap": ["#"], "y_offset": 0}]});
            }),
            "cosmetic.qsNo names a rune the spec does not model",
        ),
        (
            "joins",
            Box::new(|directory, _| {
                std::fs::write(
                    directory.join("joins-default.tsv"),
                    "# join table, config ss03\nleft\tright\tjunction\textension\n",
                )
                .expect("writable");
            }),
            "the join table is ss03's, not default's",
        ),
        (
            "one-path",
            Box::new(|_, request| {
                request["outputs"]["summary"] = request["outputs"]["kern_tsv"].clone();
            }),
            "outputs.summary names the path outputs.kern_tsv names",
        ),
        (
            "answered-and-written",
            Box::new(|_, request| request["answered"] = json!(["glyph_facts"])),
            "answered[0] asks for glyph_facts in the answer, and outputs.glyph_facts names a path for it",
        ),
        (
            "twice",
            Box::new(|directory, request| {
                let text = request.to_string();
                let doubled = text.replacen("\"inputs\":", "\"inputs\":\"x\",\"inputs\":", 1);
                std::fs::write(directory.join("doubled.json"), doubled).expect("writable");
            }),
            "an object holds \"inputs\" twice",
        ),
    ];
    for (name, edit, expected) in cases {
        let directory = tables_of("letters", &format!("refused-{name}"));
        let mut request = request(&directory, &extras("letters"));
        edit(&directory, &mut request);
        let output = if name == "twice" {
            std::fs::write(directory.join("spec.json"), fixture("letters", "spec.json"))
                .expect("writable");
            Command::new(BUILD)
                .args([
                    "glyph-chain",
                    directory.join("spec.json").to_str().expect("Unicode"),
                    directory.join("doubled.json").to_str().expect("Unicode"),
                ])
                .output()
                .expect("runs")
        } else {
            run_over("letters", &directory, &request, &[])
        };
        assert_eq!(output.status.code(), Some(1), "{name}");
        assert_eq!(text(&output.stdout), "", "{name}");
        let stderr = text(&output.stderr);
        assert!(
            stderr.starts_with("ams-build: ") && stderr.contains(expected),
            "{name}: {stderr}"
        );
        assert_eq!(stderr.lines().count(), 1, "{name}: {stderr}");
    }
}

/// A missing request, a third positional and a flag `glyph-chain` does not spell are usage mistakes.
#[test]
fn a_malformed_line_is_a_usage_mistake() {
    for (line, reason) in [
        (vec!["glyph-chain", "spec.json"], None),
        (
            vec!["glyph-chain", "spec.json", "request.json", "more"],
            None,
        ),
        (
            vec![
                "glyph-chain",
                "spec.json",
                "request.json",
                "--candidacy-prospect",
            ],
            Some("ams-build: unknown flag --candidacy-prospect"),
        ),
    ] {
        let output = Command::new(BUILD).args(&line).output().expect("runs");
        assert_eq!(output.status.code(), Some(2), "{line:?}");
        let stderr = text(&output.stderr);
        assert!(stderr.contains("ams-build glyph-chain <spec> <request> [--timings]"));
        assert_eq!(
            stderr.starts_with("ams-build: "),
            reason.is_some(),
            "{stderr}"
        );
        if let Some(reason) = reason {
            assert!(stderr.starts_with(reason), "{stderr}");
        }
    }
}
