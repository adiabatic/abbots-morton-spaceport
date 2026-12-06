//! Tests of `ams-sweep table-diff` through its command line: arguments and a request in; exit status, stdout and stderr out. The unit tests in `src/table_diff.rs` call the diff, the readers and the spelling as functions; these check what only a process shows: a usage mistake exits 2, an input the subcommand refuses exits 1 with one line on stderr, a clean answer writes its lines to stdout and nothing to stderr, the request reads from a file or standard input, and an answer without a spec stops at the first configuration it would spell.

use std::io::Write as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

const SETTLEMENT_COLUMNS: &str =
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance";

/// This test's own scratch directory under `target/`, cleared first.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/table-diff-cli")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    for byte in bytes {
        crc ^= u32::from(*byte);
        for _ in 0..8 {
            crc = if crc & 1 == 0 {
                crc >> 1
            } else {
                0xEDB8_8320 ^ (crc >> 1)
            };
        }
    }
    !crc
}

/// `text` gzipped as `gzip.GzipFile(filename="", mtime=0)` frames it.
fn gzipped(text: &str) -> Vec<u8> {
    let mut packed = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    packed.extend(miniz_oxide::deflate::compress_to_vec(text.as_bytes(), 6));
    packed.extend_from_slice(&crc32(text.as_bytes()).to_le_bytes());
    packed.extend_from_slice(
        &u32::try_from(text.len())
            .expect("a short table")
            .to_le_bytes(),
    );
    packed
}

fn write(path: &Path, bytes: &[u8]) -> String {
    std::fs::write(path, bytes).expect("the scratch directory takes a file");
    path.to_str().expect("a scratch path is Unicode").to_owned()
}

fn settlement(config: &str, rows: &str) -> String {
    format!("# settlement table, config {config}\n{SETTLEMENT_COLUMNS}\n{rows}")
}

fn joins(config: &str, rows: &str) -> String {
    format!("# join table, config {config}\nleft\tright\tjunction\textension\n{rows}")
}

/// One configuration's request entry over the tables given, each side's files written under `directory`: the snapshot's gzipped, with one certificate a rule, and the build's plain. The build's windows head is named but not written, so only a configuration whose settlement rows changed reaches it.
fn config_entry(
    directory: &Path,
    config: &str,
    old: Option<(&str, &str)>,
    new: (&str, &str),
) -> String {
    let old_entry = old.map_or("null".to_owned(), |(rows, join_rows)| {
        let rules = rows.lines().count();
        let certificates: String = (0..rules)
            .map(|rule| format!("{{\"rule\":{rule},\"text\":[58960],\"under\":null}}\n"))
            .collect();
        format!(
            "{{\"settlement\":{:?},\"joins\":{:?},\"certificates\":{:?}}}",
            write(
                &directory.join(format!("settlement-{config}.tsv.gz")),
                &gzipped(&settlement(config, rows))
            ),
            write(
                &directory.join(format!("joins-{config}.tsv.gz")),
                &gzipped(&joins(config, join_rows))
            ),
            write(
                &directory.join(format!("certificates-{config}.ndjson.gz")),
                &gzipped(&certificates)
            ),
        )
    });
    let build = directory.join("build");
    std::fs::create_dir_all(&build).expect("a build directory");
    let new_entry = format!(
        "{{\"settlement\":{:?},\"joins\":{:?},\"head\":{:?},\"head_file\":{:?}}}",
        write(
            &build.join(format!("settlement-{config}.tsv")),
            settlement(config, new.0).as_bytes()
        ),
        write(
            &build.join(format!("joins-{config}.tsv")),
            joins(config, new.1).as_bytes()
        ),
        build
            .join(format!("windows-{config}.tsv.gz.head"))
            .to_str()
            .expect("Unicode"),
        build
            .join(format!("windows-{config}.head.json.gz"))
            .to_str()
            .expect("Unicode"),
    );
    format!("{{\"config\":{config:?},\"old\":{old_entry},\"new\":{new_entry}}}")
}

fn request(entries: &[String]) -> String {
    format!(
        "{{\"format\":\"ams-table-diff-request/1\",\"configs\":[{}]}}",
        entries.join(",")
    )
}

fn run(arguments: &[&str], stdin: Option<&str>) -> Output {
    let mut child = Command::new(SWEEP)
        .args(arguments)
        .stdin(if stdin.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary this crate just built runs");
    if let Some(text) = stdin {
        child
            .stdin
            .take()
            .expect("a piped standard input")
            .write_all(text.as_bytes())
            .expect("the binary reads its request");
    }
    child.wait_with_output().expect("the binary exits")
}

fn stdout_lines(output: &Output) -> Vec<String> {
    String::from_utf8(output.stdout.clone())
        .expect("UTF-8 on stdout")
        .lines()
        .map(str::to_owned)
        .collect()
}

const ROW: &str = "qsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\t-\tp\n";
const JOIN: &str = "qsPea.full\tqsTea.full\ty5\t0\n";

#[test]
fn a_usage_mistake_exits_2() {
    for line in [
        &["table-diff"][..],
        &["table-diff", "a.json", "b.json"],
        &["table-diff", "a.json", "--spec="],
        &["table-diff", "a.json", "--spec=x", "--spec=y"],
        &["table-diff", "a.json", "--threads=4"],
        &["table-diff", "-", "--spec=-"],
    ] {
        let output = run(line, None);
        assert_eq!(output.status.code(), Some(2), "{line:?}");
        assert!(output.stdout.is_empty(), "{line:?}");
    }
}

/// Four configurations from standard input: one whose joins alone changed, one whose tables are the same bytes, one neither side has, and one whose rows are the same with a slot's members listed in another order. The answer is the format line and one line each, and stderr stays empty.
#[test]
fn a_clean_answer_writes_one_line_a_configuration_and_nothing_to_stderr() {
    let directory = scratch("clean");
    let entries = [
        config_entry(
            &directory,
            "default",
            Some((ROW, JOIN)),
            (ROW, &JOIN.replace("\t0\n", "\t-1\n")),
        ),
        config_entry(&directory, "ss03", Some((ROW, JOIN)), (ROW, JOIN)),
        format!(
            "{{\"config\":\"ss04\",\"old\":null,\"new\":{{\"settlement\":{:?},\"joins\":\"j\",\"head\":\"h\",\"head_file\":\"f\"}}}}",
            directory.join("nowhere.tsv").to_str().expect("Unicode")
        ),
        config_entry(
            &directory,
            "ss05",
            Some((ROW, JOIN)),
            (&ROW.replace("space uni200C", "uni200C space"), JOIN),
        ),
    ];
    let output = run(&["table-diff", "-"], Some(&request(&entries)));
    assert_eq!(
        output.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    assert_eq!(
        stdout_lines(&output),
        [
            "{\"format\":\"ams-table-diff/1\"}",
            "{\"config\":\"default\",\"state\":\"changed\",\"settlement\":[],\"joins\":[[\"changed\",[\"qsPea.full\",\"qsTea.full\"],[\"y5\",0],[\"y5\",-1]]],\"old\":[[\"qsPea\",[58960]]],\"new\":[]}",
            "{\"config\":\"ss03\",\"state\":\"same\"}",
            "{\"config\":\"ss04\",\"state\":\"absent\"}",
            "{\"config\":\"ss05\",\"state\":\"unchanged\"}",
        ]
    );
    let path = write(
        &directory.join("request.json"),
        request(&entries).as_bytes(),
    );
    let from_file = run(&["table-diff", &path], None);
    assert_eq!(
        from_file.stdout, output.stdout,
        "a request read from a file is answered alike"
    );
}

/// Without `--spec=`, the answer stops at the first configuration whose build certificates it would spell, and answers none after it.
#[test]
fn without_a_spec_the_answer_stops_at_the_first_configuration_to_spell() {
    let directory = scratch("unspelled");
    let entries = [
        config_entry(&directory, "default", Some((ROW, JOIN)), (ROW, JOIN)),
        config_entry(
            &directory,
            "ss03",
            Some((ROW, JOIN)),
            (&ROW.replace("\tp\n", "\tq\n"), JOIN),
        ),
        config_entry(
            &directory,
            "ss05",
            Some((ROW, JOIN)),
            (ROW, &JOIN.replace("y5", "y0")),
        ),
    ];
    let output = run(&["table-diff", "-"], Some(&request(&entries)));
    assert_eq!(
        output.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    assert_eq!(
        stdout_lines(&output),
        [
            "{\"format\":\"ams-table-diff/1\"}",
            "{\"config\":\"default\",\"state\":\"same\"}",
            "{\"config\":\"ss03\",\"state\":\"unspelled\"}",
        ]
    );
    let spelled = run(
        &["table-diff", "-", "--spec=/nonexistent/spec.json"],
        Some(&request(&entries)),
    );
    assert_eq!(
        spelled.status.code(),
        Some(1),
        "a spec that does not read is a refusal"
    );
}

/// A spec is read only to spell a certificate: given one that cannot be read, an answer that spells none, here a change to the joins alone, is answered as it is without one.
#[test]
fn a_spec_no_certificate_needs_is_never_read() {
    let directory = scratch("spec-unread");
    let entries = [config_entry(
        &directory,
        "default",
        Some((ROW, JOIN)),
        (ROW, &JOIN.replace("y5", "y0")),
    )];
    let without = run(&["table-diff", "-"], Some(&request(&entries)));
    let with = run(
        &["table-diff", "-", "--spec=/nonexistent/spec.json"],
        Some(&request(&entries)),
    );
    assert_eq!(
        with.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&with.stderr)
    );
    assert!(with.stderr.is_empty());
    assert_eq!(with.stdout, without.stdout);
    assert!(stdout_lines(&with)[1].contains("\"state\":\"changed\""));
}

/// A request, a table or a file the subcommand refuses exits 1 with one line on stderr naming what is wrong, after the lines of the configurations before it.
#[test]
fn a_refused_input_exits_1_with_one_line() {
    let directory = scratch("refused");
    let good = config_entry(&directory, "default", Some((ROW, JOIN)), (ROW, JOIN));
    let flagged = config_entry(
        &directory,
        "ss03",
        Some((ROW, JOIN)),
        (&ROW.replace("\t-\tp\n", "\tyes\tp\n"), JOIN),
    );
    let missing = config_entry(
        &directory,
        "ss05",
        Some((ROW, JOIN)),
        (ROW, &JOIN.replace("y5", "y0")),
    )
    .replace("certificates-ss05", "certificates-gone");
    let cases: [(String, &str); 5] = [
        ("{".to_owned(), "not an ams-table-diff-request/1 request"),
        (
            "{\"format\":\"ams-table-diff-request/2\",\"configs\":[]}".to_owned(),
            "its format is",
        ),
        (request(&[good.clone(), good.clone()]), "a second time"),
        (
            request(&[good.clone(), flagged]),
            "the joint flag is \"yes\"",
        ),
        (request(&[missing]), "certificates-gone.ndjson.gz"),
    ];
    for (text, expected) in cases {
        let output = run(&["table-diff", "-"], Some(&text));
        let stderr = String::from_utf8(output.stderr.clone()).expect("UTF-8 on stderr");
        assert_eq!(output.status.code(), Some(1), "{expected}: {stderr}");
        assert!(
            stderr.starts_with("ams-sweep: ") && stderr.contains(expected),
            "{expected}: {stderr}"
        );
        assert_eq!(stderr.lines().count(), 1, "{stderr}");
    }
    let output = run(
        &["table-diff", "-"],
        Some(&request(&[good, missing_tables(&directory)])),
    );
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(
        stdout_lines(&output),
        [
            "{\"format\":\"ams-table-diff/1\"}",
            "{\"config\":\"default\",\"state\":\"same\"}",
        ],
        "the configurations before the refusal stay answered"
    );
}

/// A configuration whose snapshot tables are named but not there.
fn missing_tables(directory: &Path) -> String {
    let build = directory.join("build");
    format!(
        "{{\"config\":\"ss07\",\"old\":{{\"settlement\":\"/nonexistent/s.tsv.gz\",\"joins\":\"/nonexistent/j.tsv.gz\",\"certificates\":\"/nonexistent/c.ndjson.gz\"}},\"new\":{{\"settlement\":{:?},\"joins\":{:?},\"head\":\"h\",\"head_file\":\"f\"}}}}",
        write(
            &build.join("settlement-ss07.tsv"),
            settlement("ss07", ROW).as_bytes()
        ),
        write(
            &build.join("joins-ss07.tsv"),
            joins("ss07", JOIN).as_bytes()
        ),
    )
}
