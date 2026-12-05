//! Tests of the binary through its command line: arguments in; exit status, stdout, and stderr out.
//!
//! The unit tests call the same code as functions and test the fixpoint and the fan-out there. These tests check behavior that only a process shows: that a table build writes the same bytes at any `--threads`, that a clean build writes nothing to stderr, that `--timings` writes to stderr in the format `cycle_timings.py` parses, and that a usage error exits 2 while a failed run exits 1. The spec is the four-family fixture the unit tests use (`fixtures::mini_dump`), written to disk because the binary takes only a path.

use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

use ams_kernel::index::fixtures;

/// The binary Cargo built for this crate, so the tests run what was just compiled and not whatever is on the path.
const KERNEL: &str = env!("CARGO_BIN_EXE_ams-kernel");

/// The two configurations the fixture distinguishes: `ss03` unlocks a `qsMay` entry, and `default` has no features.
const CONFIGS: [&str; 2] = ["default", "ss03"];

/// The smallest ceilings `build-tables` takes on each engine's prospect and candidate memos, eight buckets each. Every configuration of the fixture clears both memos many times at them, so a test comparing files across builds at these ceilings compares them across those clears.
const SMALL_MEMO_CEILINGS: [&str; 2] = ["--prospect-memo-buckets=8", "--candidates-memo-buckets=8"];

/// The smallest ceiling `build-tables` takes on each engine's trace memo, 128 buckets, eight a shard, which every configuration of the fixture whose memo no other reads passes many times.
const SMALL_TRACE_CEILING: &str = "--trace-memo-buckets=128";

/// A cache of two decoded blocks a delta's engine keeps of `default`'s snapshot, which at the fixture's 2,336 windows holds five blocks of 512, so a delta over it searches the fences, decodes past what its cache holds and evicts. Every table build that `tests/cli.rs` compares with another build's files runs with it, but the arms at other caches of `a_table_build_under_any_snapshot_packing_files_the_bytes_a_small_cache_files`, which that test compares with a build at this one, so the store's miss path runs in every other lane where a delta reads the snapshot.
const SMALL_SNAPSHOT_CACHE: &str = "--snapshot-cache-blocks=2";

/// This test's own scratch directory, cleared first so that files from a previous run cannot pass for this run's output. It is under `target/`, which is gitignored.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// Writes the fixture spec to disk, the only form in which the binary accepts one.
fn spec_at(root: &Path) -> PathBuf {
    let path = root.join("spec.json");
    std::fs::write(&path, fixtures::mini_dump()).expect("the scratch directory takes a spec");
    path
}

/// A path as a command-line argument.
fn word(path: &Path) -> &str {
    path.to_str().expect("a scratch path is Unicode")
}

fn run(arguments: &[&str]) -> Output {
    Command::new(KERNEL)
        .args(arguments)
        .output()
        .expect("the binary this crate just built runs")
}

/// A run's stderr, for the assertions that read it.
fn stderr_of(output: &Output) -> String {
    String::from_utf8_lossy(&output.stderr).into_owned()
}

/// The windows `ss03` took from a shared memo in one `--cache-stats` run, as its `shared_memo_hits` line counts them.
fn ss03_shared_memo_hits(stderr: &str) -> u64 {
    stderr
        .lines()
        .find_map(|line| line.strip_prefix("[c] ss03 shared_memo_hits count="))
        .unwrap_or_else(|| panic!("ss03 reports its shared memo hits: {stderr}"))
        .parse()
        .expect("as a count")
}

/// Returns the phase label of one `[t]` line, parsed as `console.INNER_LINE` (the pattern `cycle_timings.py` uses) parses it, but without the optional trailing fields that pattern allows. Panics on a line that does not match. The parser uses string operations for this small grammar to avoid a regex dependency's build cost.
fn timing_phase(line: &str) -> &str {
    let body = line
        .strip_prefix("[t] ")
        .unwrap_or_else(|| panic!("a timings line starts with the marker: {line}"));
    let body = body
        .strip_suffix('s')
        .unwrap_or_else(|| panic!("a timings line ends in seconds: {line}"));
    let (phase, seconds) = body
        .rsplit_once(' ')
        .unwrap_or_else(|| panic!("a timings line names a phase and a duration: {line}"));
    assert!(!phase.is_empty(), "a timings line names a phase: {line}");
    let (whole, fraction) = seconds
        .split_once('.')
        .map_or((seconds, None), |(whole, rest)| (whole, Some(rest)));
    assert!(digits(whole), "a duration starts with digits: {line}");
    if let Some(fraction) = fraction {
        assert!(digits(fraction), "and its decimal is digits too: {line}");
    }
    phase
}

fn digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit())
}

/// A table build writes the same tables and answer lines at one thread and at more threads than there are configurations, each run a process of its own, under the width the binary derives from `--threads`. `fanout::tests::a_table_fan_out_files_the_same_bytes_at_every_width` checks the same invariant over every schedule as function calls.
#[test]
fn a_table_build_files_the_same_bytes_at_any_thread_count() {
    let root = scratch("cli-identity");
    let spec = spec_at(&root);
    let mut answers: Vec<Vec<u8>> = Vec::new();
    for threads in ["1", "4"] {
        let output = run(&[
            "build-tables",
            word(&spec),
            word(&root.join(format!("at-{threads}"))),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            &format!("--threads={threads}"),
            SMALL_SNAPSHOT_CACHE,
        ]);
        assert!(
            output.status.success(),
            "the build answers at {threads} threads: {}",
            stderr_of(&output)
        );
        answers.push(output.stdout);
    }
    assert_eq!(answers[0], answers[1], "the answer lines are the same");
    for token in CONFIGS {
        for family in ["settlement", "joins", "windows"] {
            let name = format!("{family}-{token}.tsv");
            assert_eq!(
                std::fs::read(root.join("at-1").join(&name)).expect("one thread wrote it"),
                std::fs::read(root.join("at-4").join(&name)).expect("and so did four"),
                "{name} at four threads is not the bytes one thread writes"
            );
        }
    }
}

/// A clean table build without `--timings` writes its answer lines to stdout and nothing to stderr. `kernel_exec._forward_stderr` relies on this: it treats any stderr on a clean exit without timings as a failure.
#[test]
fn a_clean_table_build_says_nothing_but_its_answers() {
    let root = scratch("cli-silence");
    let spec = spec_at(&root);
    let output = run(&[
        "build-tables",
        word(&spec),
        word(&root.join("tables")),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    let named: Vec<String> = table_answers(&output.stdout)
        .into_iter()
        .map(|(config, _, _)| config)
        .collect();
    assert_eq!(named, CONFIGS, "stdout holds the answer lines alone");
    assert!(output.stderr.is_empty(), "and nothing else is said");
}

/// A command line the subcommand cannot parse exits 2 without reading anything, and a configuration the spec cannot provide exits 1 after reading the spec. The first is a caller that asked wrongly; the second asked for something this spec does not have.
#[test]
fn a_malformed_command_line_is_a_two_and_an_unanswerable_one_is_a_one() {
    let root = scratch("cli-refusals");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    for tail in [
        vec!["--configs=+ss03"],
        vec!["--configs=ss03++ss05"],
        vec!["--configs=ss03+"],
        vec!["--configs=default", "--threads=+3"],
    ] {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&outdir),
            "--inputs=cli-stamp",
        ];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
    let unknown = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=ss05",
        "--inputs=cli-stamp",
    ]);
    assert_eq!(unknown.status.code(), Some(1));
    assert!(
        stderr_of(&unknown).contains("ss05"),
        "the error names the feature this spec never mentions: {}",
        stderr_of(&unknown)
    );
}

/// The case replay echoes each case line before its result in both shapes: the full trace by default, and the settled record's seven fields under `--settled-only`. The case lines on standard input, for the path `-`, give the same output as the file.
#[test]
fn a_case_replay_writes_either_result_shape_from_a_file_or_stdin() {
    let root = scratch("cli-cases");
    let spec = spec_at(&root);
    let case_line = "edge\t\t\t\t\t\t\t\tqsPea\tqsTea\tedge\tunknown\tunknown";
    let cases = root.join("cases.tsv");
    std::fs::write(&cases, format!("{case_line}\n"))
        .expect("the scratch directory takes a case file");
    let traced = run(&["settle-cases", word(&spec), word(&cases)]);
    assert_eq!(traced.status.code(), Some(0), "{}", stderr_of(&traced));
    let stdout = String::from_utf8_lossy(&traced.stdout);
    assert!(
        stdout.starts_with(&format!("{case_line}\t{{\"settled\":")),
        "{stdout}"
    );
    let settled = run(&["settle-cases", word(&spec), word(&cases), "--settled-only"]);
    assert_eq!(settled.status.code(), Some(0), "{}", stderr_of(&settled));
    assert_eq!(
        String::from_utf8_lossy(&settled.stdout),
        format!("{case_line}\tqsPea\thalf\t\t\t\t\t0\n")
    );
    let piped = Command::new(KERNEL)
        .args(["settle-cases", word(&spec), "-", "--settled-only"])
        .stdin(std::fs::File::open(&cases).expect("the case file opens"))
        .output()
        .expect("the binary runs on a pipe");
    assert_eq!(piped.status.code(), Some(0), "{}", stderr_of(&piped));
    assert_eq!(
        piped.stdout, settled.stdout,
        "stdin and the file are one replay"
    );
}

/// `guard-sweep --config=` writes one configuration's guard verdict map with as many rows as the default sweep over the feature powerset, and accepts `default` for the no-feature configuration. Each of these is a usage error (exit 2): an empty or non-canonical configuration token, as `--configs=` parses it; a repeated `--config=`; `--features=`, which this subcommand does not take; and any mode flag, because `guard.rs` fixes the guard's modes. A feature the spec never mentions fails the run (exit 1), as it does in `settle-cases`.
#[test]
fn a_guard_sweep_answers_one_configuration_and_refuses_a_mode_flag() {
    let root = scratch("cli-guard");
    let spec = spec_at(&root);
    let quantified = run(&["guard-sweep", word(&spec)]);
    assert!(
        quantified.status.success(),
        "the quantified sweep answers: {}",
        stderr_of(&quantified)
    );
    for token in ["default", "ss03"] {
        let under = run(&["guard-sweep", word(&spec), &format!("--config={token}")]);
        assert!(
            under.status.success(),
            "and so does {token}'s: {}",
            stderr_of(&under)
        );
        assert!(
            under.stderr.is_empty(),
            "a clean sweep says nothing on stderr"
        );
        assert_eq!(
            under.stdout.iter().filter(|byte| **byte == b'\n').count(),
            quantified
                .stdout
                .iter()
                .filter(|byte| **byte == b'\n')
                .count(),
            "{token}'s map has the quantified map's rows"
        );
    }
    for tail in [
        vec!["--config="],
        vec!["--config=ss03+"],
        vec!["--config=default", "--config=ss03"],
        vec!["--features=ss03"],
        vec!["--candidacy-prospect"],
        vec!["--follower-prefer-slots-off"],
        vec!["--deep-classes-off"],
    ] {
        let mut arguments = vec!["guard-sweep", word(&spec)];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
    let unknown = run(&["guard-sweep", word(&spec), "--config=ss05"]);
    assert_eq!(unknown.status.code(), Some(1));
    assert!(
        stderr_of(&unknown).contains("ss05"),
        "the error names the feature this spec never mentions: {}",
        stderr_of(&unknown)
    );
}

/// A configuration whose settlement table cannot be written fails the whole run, and the error names the earliest configuration in `--configs` order, not whichever thread failed first, with nothing on stdout. `fanout::tests::a_default_that_fails_during_the_wave_is_what_the_run_reports` checks the schedules behind it as function calls.
#[test]
fn a_configuration_that_cannot_write_fails_the_run_naming_the_earliest_one() {
    let root = scratch("cli-blocked");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    for token in CONFIGS {
        std::fs::create_dir_all(outdir.join(format!("settlement-{token}.tsv")))
            .expect("a directory can occupy a table's path");
    }
    let output = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
        "--threads=2",
    ]);
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty(), "a failed run wrote no answer");
    let said = stderr_of(&output);
    assert!(
        said.contains("settlement-default.tsv"),
        "the earliest configuration is the one named: {said}"
    );
    assert!(
        !said.contains("settlement-ss03.tsv"),
        "and it is the only one named: {said}"
    );
}

/// Each answer line of a `build-tables` run as its configuration, its digest, and the bytes its window file took, in the order printed. Every line holds exactly those three keys, in that order.
fn table_answers(stdout: &[u8]) -> Vec<(String, String, u64)> {
    std::str::from_utf8(stdout)
        .expect("the answers are text")
        .lines()
        .map(|line| {
            let answer: serde_json::Value = serde_json::from_str(line).expect("an answer is JSON");
            let fields = answer.as_object().expect("an answer is an object");
            assert_eq!(
                fields.keys().map(String::as_str).collect::<Vec<_>>(),
                ["config", "digest", "windows_bytes"],
                "{line}"
            );
            (
                fields["config"].as_str().expect("a token").to_owned(),
                fields["digest"].as_str().expect("a digest").to_owned(),
                fields["windows_bytes"].as_u64().expect("a byte count"),
            )
        })
        .collect()
}

/// The size of the file at `path`.
fn size_of(path: &Path) -> u64 {
    std::fs::metadata(path)
        .unwrap_or_else(|error| panic!("{}: {error}", path.display()))
        .len()
}

/// A table build writes three files per configuration in the directory it was given, prints one answer line per configuration in the order named, its digest beside the bytes its window file took, which are the file's size, and writes the `--inputs=` stamp into the windows head, where `table.read_windows` reads it.
#[test]
fn a_table_build_files_three_artifacts_and_answers_one_digest_per_configuration() {
    let root = scratch("cli-tables");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let output = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
        "--threads=2",
    ]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert!(output.stderr.is_empty(), "a clean build says nothing");
    let counted = table_answers(&output.stdout);
    let answers: Vec<String> = String::from_utf8(output.stdout)
        .expect("the digests are text")
        .lines()
        .map(str::to_owned)
        .collect();
    assert_eq!(answers.len(), 2);
    for ((answer, token), (_, _, windows_bytes)) in answers.iter().zip(CONFIGS).zip(&counted) {
        assert!(
            answer.starts_with(&format!("{{\"config\":\"{token}\",\"digest\":\"")),
            "the answer names its configuration in the order it was asked for: {answer}"
        );
        assert_eq!(
            *windows_bytes,
            size_of(&outdir.join(format!("windows-{token}.tsv"))),
            "the count is every byte of {token}'s window file"
        );
        for family in ["settlement", "joins"] {
            let path = outdir.join(format!("{family}-{token}.tsv"));
            let text = std::fs::read_to_string(&path).expect("every family lands");
            assert!(text.starts_with(&format!(
                "# {} table, config {token}\n",
                family_word(family)
            )));
        }
        let windows = std::fs::read_to_string(outdir.join(format!("windows-{token}.tsv")))
            .expect("and so does the enumeration");
        let head = windows.lines().next().expect("the head line");
        assert!(head.starts_with("# ams-windows/3\t"), "{head}");
        assert!(head.contains("\"inputs\":\"cli-stamp\""), "{head}");
        assert_eq!(
            windows.lines().nth(1),
            Some("input\tleft\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome")
        );
    }
}

/// A table build with `--previous=` for a configuration writes that configuration's head line and then only the rows that differ from its previous rows, with no column line, and every other configuration's whole payload, byte for byte what a build with no previous rows writes. Its digests are a build's with no previous rows, and each answer's `windows_bytes` is the size of the file its configuration wrote, the rows that differ or the whole payload. Previous rows that are the table's own leave the head line alone. A part whose rows are not the count it names exits 1 naming the part, and a `--previous=` for a configuration the build does not name, or given twice for one, is a usage error.
#[test]
fn a_table_build_over_previous_rows_writes_the_rows_that_differ() {
    let root = scratch("cli-tables-previous");
    let spec = spec_at(&root);
    let build = |outdir: &Path, extra: &[&str]| {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            SMALL_SNAPSHOT_CACHE,
        ];
        arguments.extend(extra);
        run(&arguments)
    };
    let whole = root.join("whole");
    let output = build(&whole, &[]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    let payload = std::fs::read_to_string(whole.join("windows-ss03.tsv")).expect("the payload");
    let head = payload.lines().next().expect("a head line");
    let rows: Vec<&str> = payload.lines().skip(2).collect();
    let previous = |name: &str, skipped: Option<usize>| {
        let path = root.join(name);
        let kept: String = rows
            .iter()
            .enumerate()
            .filter(|(at, _)| Some(*at) != skipped)
            .map(|(_, row)| format!("{row}\n"))
            .collect();
        std::fs::write(&path, &kept).expect("the previous rows are writable");
        (path, kept.lines().count())
    };
    let (lacking, lacking_rows) = previous("lacking.tsv", Some(1));
    let flag = format!("--previous=ss03={}:{lacking_rows}", word(&lacking));
    let merged = root.join("merged");
    let output = build(&merged, &[&flag]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    let digests = |stdout: &[u8]| -> Vec<(String, String)> {
        table_answers(stdout)
            .into_iter()
            .map(|(token, digest, _)| (token, digest))
            .collect()
    };
    assert_eq!(
        digests(&output.stdout),
        digests(&build(&root.join("again"), &[]).stdout),
        "the digests are the table's own"
    );
    let counts = |stdout: &[u8]| -> Vec<u64> {
        table_answers(stdout)
            .into_iter()
            .map(|(_, _, windows_bytes)| windows_bytes)
            .collect()
    };
    assert_eq!(
        counts(&output.stdout),
        [
            size_of(&merged.join("windows-default.tsv")),
            size_of(&merged.join("windows-ss03.tsv"))
        ],
        "each count is the bytes its configuration's file took"
    );
    assert_eq!(
        std::fs::read_to_string(merged.join("windows-ss03.tsv")).expect("the rows that differ"),
        format!("{head}\n+\t{}\n", rows[1])
    );
    assert_eq!(
        std::fs::read(merged.join("windows-default.tsv")).expect("the whole payload"),
        std::fs::read(whole.join("windows-default.tsv")).expect("the whole payload"),
    );
    let (same, same_rows) = previous("same.tsv", None);
    let output = build(
        &merged,
        &[&format!("--previous=ss03={}:{same_rows}", word(&same))],
    );
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert_eq!(
        std::fs::read_to_string(merged.join("windows-ss03.tsv")).expect("the head line"),
        format!("{head}\n")
    );
    assert_eq!(
        counts(&output.stdout)[1],
        head.len() as u64 + 1,
        "the count of a payload that holds its head line alone is that line's"
    );
    let output = build(
        &merged,
        &[&format!(
            "--previous=ss03={}:{}",
            word(&same),
            same_rows + 1
        )],
    );
    assert_eq!(output.status.code(), Some(1));
    assert!(
        stderr_of(&output).contains(&format!(
            "ss03: the base ({}) ends after {same_rows} rows where its head lists {}",
            word(&same),
            same_rows + 1
        )),
        "{}",
        stderr_of(&output)
    );
    for refused in [
        format!("--previous=ss05={}:{same_rows}", word(&same)),
        format!("--previous=ss03={}", word(&same)),
    ] {
        assert_eq!(
            build(&merged, &[&refused]).status.code(),
            Some(2),
            "{refused}"
        );
    }
    let twice = format!("--previous=ss03={}:{same_rows}", word(&same));
    assert_eq!(build(&merged, &[&twice, &twice]).status.code(), Some(2));
}

/// `--windows=<config>=<path>` writes that configuration's window file at the path and nothing at `<outdir>/windows-<config>.tsv`, while every other configuration writes its own under the output directory: byte for byte what a build without the flag writes, under the same answer lines. The path may name `/dev/fd/N`, a pipe the process inherits, as `kernel_exec.stream_payloads` hands one; here it is the build's standard error, which a clean build leaves otherwise empty, and its answer's `windows_bytes` is every byte the pipe carried, for a whole payload and for the rows that differ from `--previous=` rows. A `--windows=` for a configuration the build does not name, given twice for one, with an empty path, an empty configuration, or no `=` after the configuration, is a usage error that writes nothing, and so is the flag on `replay-strings`.
#[test]
fn a_table_build_writes_a_window_file_where_windows_names_it() {
    let root = scratch("cli-tables-windows");
    let spec = spec_at(&root);
    let arguments_for = |outdir: &Path, extra: &[&str]| -> Vec<String> {
        let mut arguments: Vec<String> = [
            "build-tables",
            word(&spec),
            word(outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            SMALL_SNAPSHOT_CACHE,
        ]
        .map(str::to_owned)
        .to_vec();
        arguments.extend(extra.iter().map(|argument| (*argument).to_owned()));
        arguments
    };
    let build = |outdir: &Path, extra: &[&str]| {
        Command::new(KERNEL)
            .args(arguments_for(outdir, extra))
            .output()
            .expect("the binary this crate just built runs")
    };
    let whole = root.join("whole");
    let reference = build(&whole, &[]);
    assert!(reference.status.success(), "{}", stderr_of(&reference));
    let payload = std::fs::read(whole.join("windows-ss03.tsv")).expect("the whole payload");

    let elsewhere = root.join("elsewhere");
    std::fs::create_dir_all(&elsewhere).expect("the directory is makeable");
    let named = elsewhere.join("ss03.tsv");
    let moved = root.join("moved");
    let output = build(&moved, &[&format!("--windows=ss03={}", word(&named))]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert_eq!(
        output.stdout, reference.stdout,
        "the answer lines are the same"
    );
    assert_eq!(std::fs::read(&named).expect("the named file"), payload);
    assert!(
        !moved.join("windows-ss03.tsv").exists(),
        "nothing is written at the configuration's path under the output directory"
    );
    assert_eq!(
        std::fs::read(moved.join("windows-default.tsv")).expect("default's window file"),
        std::fs::read(whole.join("windows-default.tsv")).expect("default's window file"),
    );
    let counts: Vec<u64> = table_answers(&output.stdout)
        .into_iter()
        .map(|(_, _, windows_bytes)| windows_bytes)
        .collect();
    assert_eq!(
        counts,
        [size_of(&moved.join("windows-default.tsv")), size_of(&named)]
    );

    let piped = root.join("piped");
    let output = build(&piped, &["--windows=ss03=/dev/fd/2"]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert_eq!(
        output.stdout, reference.stdout,
        "the answer lines are the same"
    );
    assert_eq!(output.stderr, payload, "the pipe carries the whole payload");
    assert!(!piped.join("windows-ss03.tsv").exists());
    assert_eq!(
        table_answers(&output.stdout)[1].2,
        output.stderr.len() as u64
    );

    let text = String::from_utf8(payload.clone()).expect("the payload is text");
    let head = text.lines().next().expect("a head line");
    let rows: Vec<&str> = text.lines().skip(2).collect();
    let lacking = root.join("lacking.tsv");
    let kept: String = rows
        .iter()
        .enumerate()
        .filter(|(at, _)| *at != 1)
        .map(|(_, row)| format!("{row}\n"))
        .collect();
    std::fs::write(&lacking, &kept).expect("the previous rows are writable");
    let previous = format!("--previous=ss03={}:{}", word(&lacking), rows.len() - 1);
    let output = build(&piped, &[&previous, "--windows=ss03=/dev/fd/2"]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert_eq!(
        String::from_utf8(output.stderr.clone()).expect("the rows that differ are text"),
        format!("{head}\n+\t{}\n", rows[1]),
        "the pipe carries the rows that differ"
    );
    assert_eq!(
        table_answers(&output.stdout)[1].2,
        output.stderr.len() as u64
    );

    let refused_at = root.join("refused");
    let path = elsewhere.join("refused.tsv");
    let to = format!("--windows=ss03={}", word(&path));
    for refused in [
        vec![format!("--windows=ss05={}", word(&path))],
        vec![to.clone(), to.clone()],
        vec![to.clone(), format!("--windows=ss03={}", word(&named))],
        vec!["--windows=ss03=".to_owned()],
        vec![format!("--windows=={}", word(&path))],
        vec!["--windows=ss03".to_owned()],
    ] {
        let words: Vec<&str> = refused.iter().map(String::as_str).collect();
        let output = build(&refused_at, &words);
        assert_eq!(output.status.code(), Some(2), "{refused:?}");
        assert!(output.stdout.is_empty(), "{refused:?}");
        assert!(!path.exists() && !refused_at.exists(), "{refused:?}");
    }
    let replayed = run(&[
        "replay-strings",
        word(&spec),
        word(&refused_at),
        "--configs=default",
        "--max-length=1",
        &to,
    ]);
    assert_eq!(replayed.status.code(), Some(2), "{}", stderr_of(&replayed));
    assert!(!path.exists() && !refused_at.exists());
}

/// A second table build into the same directory leaves each settlement and join table whose bytes come out the same in place, so each keeps its inode and modification time, and a table path linked to the null device, as `memory_series.route` links both, is written through and stays a link.
#[test]
fn a_second_table_build_leaves_its_unchanged_tables_in_place() {
    use std::os::unix::fs::MetadataExt;
    let root = scratch("cli-tables-kept");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let build = || {
        let output = run(&[
            "build-tables",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            SMALL_SNAPSHOT_CACHE,
        ]);
        assert!(output.status.success(), "{}", stderr_of(&output));
    };
    let tables: Vec<PathBuf> = CONFIGS
        .iter()
        .flat_map(|token| {
            ["settlement", "joins"].map(|family| outdir.join(format!("{family}-{token}.tsv")))
        })
        .collect();
    let identities = || -> Vec<(u64, i64, i64)> {
        tables
            .iter()
            .map(|path| {
                let metadata = std::fs::symlink_metadata(path).expect("every table lands");
                (metadata.ino(), metadata.mtime(), metadata.mtime_nsec())
            })
            .collect()
    };
    build();
    let first = identities();
    std::thread::sleep(std::time::Duration::from_millis(10));
    build();
    assert_eq!(identities(), first, "the second build rewrote a table");
    let linked = outdir.join("joins-ss03.tsv");
    std::fs::remove_file(&linked).expect("the table is removable");
    std::os::unix::fs::symlink("/dev/null", &linked).expect("a link can stand at a table path");
    build();
    assert!(
        std::fs::symlink_metadata(&linked)
            .expect("the link is there")
            .file_type()
            .is_symlink(),
        "the build replaced the link"
    );
}

/// Sharing `default`'s memo does not change the artifacts: a table build that reuses `default`'s memo for the other configurations writes the same three files per configuration, byte for byte, and the same digests as a build with `--no-default-memo-sharing`, which enumerates every configuration from scratch. Serving the deltas `default`'s liveness verdicts changes no file either: a build with `--no-verdict-sharing` writes the sharing build's tables and digests. Each build's cache stats show the schedule its flag asks for: `ss03` takes windows from `default`'s memo in the sharing build and the one serving no verdicts, and none in the build from scratch. Every build here runs at [`SMALL_MEMO_CEILINGS`] and [`SMALL_SNAPSHOT_CACHE`].
#[test]
fn a_table_build_sharing_defaults_memo_files_the_bytes_a_from_scratch_one_files() {
    let root = scratch("cli-default-memo-sharing");
    let spec = spec_at(&root);
    let shared = root.join("shared");
    let scratch_built = root.join("scratch");
    let unserved = root.join("unserved");
    let mut answers: Vec<String> = Vec::new();
    let mut hits: Vec<u64> = Vec::new();
    for (outdir, extra) in [
        (&shared, None),
        (&scratch_built, Some("--no-default-memo-sharing")),
        (&unserved, Some("--no-verdict-sharing")),
    ] {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            "--cache-stats",
        ];
        arguments.extend(SMALL_MEMO_CEILINGS);
        arguments.push(SMALL_SNAPSHOT_CACHE);
        arguments.extend(extra);
        let output = run(&arguments);
        assert!(output.status.success(), "{}", stderr_of(&output));
        hits.push(ss03_shared_memo_hits(&stderr_of(&output)));
        answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
    }
    assert_eq!(answers[0], answers[1]);
    assert_eq!(answers[0], answers[2]);
    assert!(hits[0] > 0 && hits[2] > 0, "{hits:?}");
    assert_eq!(hits[1], 0, "a build from scratch shares no memo");
    for token in CONFIGS {
        for family in ["settlement", "joins", "windows"] {
            let name = format!("{family}-{token}.tsv");
            for other in [&scratch_built, &unserved] {
                assert_eq!(
                    std::fs::read(shared.join(&name)).expect("the memo-sharing build wrote it"),
                    std::fs::read(other.join(&name)).expect("and so did the other"),
                    "{name}"
                );
            }
        }
    }
}

/// Grouping the fourth-slot prospect probe's sweep changes no table: a build, which groups unless given `--no-grouped-sweeps`, writes the tables and digests of an ungrouped build, in the delta schedule with verdict sharing on and in the schedule that enumerates every configuration from scratch, and a build with `--check-grouped-sweeps`, which also runs every ask a transcript answered in full, passes and writes them too. A grouped build reports its sweeps in its cache stats and an ungrouped one does not. Naming both flags is a usage error, and so is `--grouped-sweeps`, which no build accepts. Every build here runs at [`SMALL_MEMO_CEILINGS`] and [`SMALL_SNAPSHOT_CACHE`].
#[test]
fn a_table_build_grouping_its_sweeps_files_the_bytes_an_ungrouped_one_files() {
    let root = scratch("cli-grouped-sweeps");
    let spec = spec_at(&root);
    for (schedule, extra) in [
        ("delta", None),
        ("scratch", Some("--no-default-memo-sharing")),
    ] {
        let mut answers: Vec<String> = Vec::new();
        let mut outdirs: Vec<PathBuf> = Vec::new();
        for (grouping, flag) in [
            ("ungrouped", Some("--no-grouped-sweeps")),
            ("grouped", None),
            ("checked", Some("--check-grouped-sweeps")),
        ] {
            let outdir = root.join(format!("{schedule}-{grouping}"));
            let mut arguments = vec![
                "build-tables",
                word(&spec),
                word(&outdir),
                "--configs=default,ss03",
                "--inputs=cli-stamp",
                "--threads=2",
                "--cache-stats",
            ];
            arguments.extend(SMALL_MEMO_CEILINGS);
            arguments.push(SMALL_SNAPSHOT_CACHE);
            arguments.extend(extra);
            arguments.extend(flag);
            let output = run(&arguments);
            let stderr = stderr_of(&output);
            assert!(output.status.success(), "{schedule} {grouping}: {stderr}");
            assert_eq!(
                stderr.contains(" grouped_sweeps asks="),
                grouping != "ungrouped",
                "{schedule} {grouping}"
            );
            answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
            outdirs.push(outdir);
        }
        assert_eq!(answers[0], answers[1], "{schedule}");
        assert_eq!(answers[0], answers[2], "{schedule}");
        for token in CONFIGS {
            for family in ["settlement", "joins", "windows"] {
                let name = format!("{family}-{token}.tsv");
                for other in &outdirs[1..] {
                    assert_eq!(
                        std::fs::read(outdirs[0].join(&name))
                            .expect("the ungrouped build wrote it"),
                        std::fs::read(other.join(&name)).expect("and so did the grouped one"),
                        "{schedule} {name}"
                    );
                }
            }
        }
    }
    let refused_at = root.join("refused");
    for refused in [
        &["--no-grouped-sweeps", "--check-grouped-sweeps"][..],
        &["--grouped-sweeps"],
    ] {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&refused_at),
            "--configs=default",
            "--inputs=cli-stamp",
        ];
        arguments.extend(refused);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{refused:?}: {}",
            stderr_of(&output)
        );
    }
}

/// Starting the heaviest delta from scratch beside `default` changes no table: a build with `--scratch-beside-default=1` writes the tables and digests of a build that runs it as a delta and of a `--no-default-memo-sharing` build. With `default`'s one delta started beside it, no delta reads `default`'s memo, so `default` keeps none, and the cache stats show it: `ss03` takes windows from `default`'s memo only in the build that runs it as a delta. A count of zero is a usage error, since leaving the flag out asks for none. Every build here runs at [`SMALL_MEMO_CEILINGS`] and [`SMALL_SNAPSHOT_CACHE`].
#[test]
fn a_table_build_starting_a_delta_from_scratch_beside_default_files_the_tables_a_sharing_one_files()
{
    let root = scratch("cli-scratch-beside-default");
    let spec = spec_at(&root);
    let mut answers: Vec<String> = Vec::new();
    let mut hits: Vec<u64> = Vec::new();
    let outdirs = ["delta", "beside", "scratch"].map(|arm| root.join(arm));
    for (outdir, extra) in outdirs.iter().zip([
        None,
        Some("--scratch-beside-default=1"),
        Some("--no-default-memo-sharing"),
    ]) {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            "--cache-stats",
        ];
        arguments.extend(SMALL_MEMO_CEILINGS);
        arguments.push(SMALL_SNAPSHOT_CACHE);
        arguments.extend(extra);
        let output = run(&arguments);
        assert!(output.status.success(), "{}", stderr_of(&output));
        hits.push(ss03_shared_memo_hits(&stderr_of(&output)));
        answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
    }
    let [delta, beside, scratch_built] = &outdirs;
    assert_eq!(answers[0], answers[1]);
    assert_eq!(answers[0], answers[2]);
    assert!(hits[0] > 0, "the delta reads default's memo: {hits:?}");
    assert_eq!(hits[1..], [0, 0], "and no other build shares one");
    for token in CONFIGS {
        for family in ["settlement", "joins", "windows"] {
            let name = format!("{family}-{token}.tsv");
            for other in [beside, scratch_built] {
                assert_eq!(
                    std::fs::read(delta.join(&name)).expect("the delta build wrote it"),
                    std::fs::read(other.join(&name)).expect("and so did the other"),
                    "{name}"
                );
            }
        }
    }
    let output = run(&[
        "build-tables",
        word(&spec),
        word(&root.join("misuse")),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
        "--scratch-beside-default=0",
    ]);
    assert_eq!(output.status.code(), Some(2), "{}", stderr_of(&output));
}

/// Clearing the prospect and candidate memos at a ceiling changes no file: a table build at [`SMALL_MEMO_CEILINGS`] writes the tables and digests of one at the default ceilings, which the fixture never reaches. Its cache stats count each configuration's clears on a `memo_clears` line, and its two memos' tables never pass seven entries, the most eight buckets hold. Both builds run at [`SMALL_SNAPSHOT_CACHE`]. A ceiling that is not a power of two of at least eight, or is given twice, is a usage error, and so is either flag on `replay-strings`.
#[test]
fn a_table_build_clearing_its_memos_at_small_ceilings_files_the_bytes_an_uncleared_one_files() {
    let root = scratch("cli-memo-ceilings");
    let spec = spec_at(&root);
    let outdirs = ["default-ceilings", "small-ceilings"].map(|arm| root.join(arm));
    let mut answers: Vec<String> = Vec::new();
    let mut clears: Vec<Vec<(u64, u64)>> = Vec::new();
    for (outdir, extra) in outdirs.iter().zip([&[][..], &SMALL_MEMO_CEILINGS[..]]) {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            "--cache-stats",
            SMALL_SNAPSHOT_CACHE,
        ];
        arguments.extend(extra);
        let output = run(&arguments);
        assert!(output.status.success(), "{}", stderr_of(&output));
        let stderr = stderr_of(&output);
        let mut counted = Vec::new();
        for token in CONFIGS {
            let line = format!("[c] {token} memo_clears prospect=");
            let rest = stderr
                .lines()
                .find_map(|stat| stat.strip_prefix(line.as_str()))
                .unwrap_or_else(|| panic!("{token} reports its clears: {stderr}"));
            let (prospect, rest) = rest
                .split_once(" candidates=")
                .expect("the line counts both memos");
            let (candidates, _) = rest
                .split_once(" trace=")
                .expect("and the trace memo's evictions");
            counted.push((
                prospect.parse().expect("a count"),
                candidates.parse().expect("a count"),
            ));
        }
        clears.push(counted);
        if !extra.is_empty() {
            for token in CONFIGS {
                for name in ["prospect_cache", "candidates_cache"] {
                    let prefix = format!("[c] {token} {name} len=");
                    let rows: Vec<&str> = stderr
                        .lines()
                        .filter(|stat| stat.starts_with(prefix.as_str()))
                        .collect();
                    assert!(!rows.is_empty(), "{token} reports its {name}: {stderr}");
                    for stat in rows {
                        let capacity: usize = stat
                            .rsplit_once(" cap=")
                            .and_then(|(_, capacity)| capacity.parse().ok())
                            .unwrap_or_else(|| panic!("a table row states its capacity: {stat}"));
                        assert!(capacity <= 7, "{stat}");
                    }
                }
            }
        }
        answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
    }
    assert_eq!(answers[0], answers[1]);
    assert_eq!(
        clears[0],
        vec![(0, 0); 2],
        "the default ceilings are never reached"
    );
    assert!(
        clears[1]
            .iter()
            .all(|&(prospect, candidates)| prospect > 0 && candidates > 0),
        "{:?}",
        clears[1]
    );
    let [uncleared, cleared] = &outdirs;
    for token in CONFIGS {
        for family in ["settlement", "joins", "windows"] {
            let name = format!("{family}-{token}.tsv");
            assert_eq!(
                std::fs::read(uncleared.join(&name))
                    .expect("the build at the default ceilings wrote it"),
                std::fs::read(cleared.join(&name)).expect("and so did the build at small ones"),
                "{name}"
            );
        }
    }
    for flag in ["--prospect-memo-buckets", "--candidates-memo-buckets"] {
        for value in ["", "0", "4", "12", "+8", "8.0"] {
            let output = run(&[
                "build-tables",
                word(&spec),
                word(&root.join("misuse")),
                "--configs=default,ss03",
                "--inputs=cli-stamp",
                &format!("{flag}={value}"),
            ]);
            assert_eq!(output.status.code(), Some(2), "{flag}={value}");
        }
        let twice = format!("{flag}=8");
        let output = run(&[
            "build-tables",
            word(&spec),
            word(&root.join("misuse")),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            &twice,
            &twice,
        ]);
        assert_eq!(output.status.code(), Some(2), "{flag} given twice");
        let output = run(&[
            "replay-strings",
            word(&spec),
            word(&root.join("misuse")),
            "--configs=default",
            "--max-length=1",
            &twice,
        ]);
        assert_eq!(output.status.code(), Some(2), "{flag} on replay-strings");
    }
}

/// How many times `token`'s trace memo made room at its ceiling in one `--cache-stats` run, as its `memo_clears` line counts them.
fn trace_evictions(stderr: &str, token: &str) -> u64 {
    let prefix = format!("[c] {token} memo_clears ");
    stderr
        .lines()
        .find_map(|line| line.strip_prefix(prefix.as_str()))
        .and_then(|rest| rest.rsplit_once(" trace="))
        .unwrap_or_else(|| panic!("{token} reports its trace memo's evictions: {stderr}"))
        .1
        .parse()
        .expect("as a count")
}

/// Holding the trace memo to a ceiling changes no file. Table builds at [`SMALL_TRACE_CEILING`], clearing a full shard, and at that ceiling storing every window it settles, write the tables and digests of a build at the default ceiling, which the fixture never reaches, with `ss03` started from scratch beside `default`, where no engine reads another's memo and both are held to the ceiling, and with `ss03` as a delta, where `default` keeps every window for it to read. The cache stats count each configuration's evictions on its `memo_clears` line: none at the default ceiling and none for `default` while a delta reads its memo, some for every other engine at the small ceiling, whose `trace_cache` capacity never passes the 112 entries that ceiling holds, the room of eight buckets a shard. Every build runs at [`SMALL_SNAPSHOT_CACHE`]. A trace ceiling that is not a power of two of at least 128, the ceiling given twice, and either trace memo flag on `replay-strings` are usage errors.
#[test]
fn a_table_build_holding_its_trace_memos_to_a_small_ceiling_files_the_bytes_an_unheld_one_files() {
    let root = scratch("cli-trace-ceiling");
    let spec = spec_at(&root);
    let beside = "--scratch-beside-default=1";
    let arms: [(&str, &[&str]); 4] = [
        ("default-ceiling", &[beside]),
        ("small-ceiling", &[SMALL_TRACE_CEILING, beside]),
        (
            "store-all",
            &[SMALL_TRACE_CEILING, "--no-trace-memo-skip", beside],
        ),
        ("delta", &[SMALL_TRACE_CEILING]),
    ];
    let mut answers: Vec<String> = Vec::new();
    for (arm, extra) in arms {
        let outdir = root.join(arm);
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            "--cache-stats",
            SMALL_SNAPSHOT_CACHE,
        ];
        arguments.extend(extra);
        let output = run(&arguments);
        assert!(output.status.success(), "{arm}: {}", stderr_of(&output));
        let stderr = stderr_of(&output);
        for token in CONFIGS {
            let evictions = trace_evictions(&stderr, token);
            let kept = arm == "delta" && token == "default";
            if arm == "default-ceiling" || kept {
                assert_eq!(evictions, 0, "{arm} {token}");
                continue;
            }
            assert!(evictions > 0, "{arm} {token}");
            let prefix = format!("[c] {token} trace_cache len=");
            let capacity: usize = stderr
                .lines()
                .find(|stat| stat.starts_with(prefix.as_str()))
                .and_then(|stat| stat.rsplit_once(" cap="))
                .and_then(|(_, capacity)| capacity.parse().ok())
                .unwrap_or_else(|| panic!("{arm} {token} reports its trace memo: {stderr}"));
            assert!(capacity <= 112, "{arm} {token} {capacity}");
        }
        answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
        if arm == "default-ceiling" {
            continue;
        }
        for token in CONFIGS {
            for family in ["settlement", "joins", "windows"] {
                let name = format!("{family}-{token}.tsv");
                assert_eq!(
                    std::fs::read(root.join("default-ceiling").join(&name))
                        .expect("the build at the default ceiling wrote it"),
                    std::fs::read(outdir.join(&name)).expect("and so did this one"),
                    "{arm} {name}"
                );
            }
        }
    }
    assert!(
        answers.iter().all(|answer| *answer == answers[0]),
        "{answers:?}"
    );
    let misused = root.join("misuse");
    let misuse = |flags: &[&str]| {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&misused),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
        ];
        arguments.extend(flags);
        run(&arguments).status.code()
    };
    for value in ["", "0", "64", "100", "+128", "128.0"] {
        let flag = format!("--trace-memo-buckets={value}");
        assert_eq!(misuse(&[&flag]), Some(2), "{flag}");
    }
    assert_eq!(
        misuse(&[SMALL_TRACE_CEILING, SMALL_TRACE_CEILING]),
        Some(2),
        "{SMALL_TRACE_CEILING} given twice"
    );
    for flag in [SMALL_TRACE_CEILING, "--no-trace-memo-skip"] {
        let output = run(&[
            "replay-strings",
            word(&spec),
            word(&misused),
            "--configs=default",
            "--max-length=1",
            flag,
        ]);
        assert_eq!(output.status.code(), Some(2), "{flag} on replay-strings");
    }
}

/// One field of a `[c] <token> <name> ` line in one `--cache-stats` run, as a count.
fn stat_field(stderr: &str, token: &str, name: &str, field: &str) -> u64 {
    let prefix = format!("[c] {token} {name} ");
    stderr
        .lines()
        .find_map(|line| line.strip_prefix(prefix.as_str()))
        .and_then(|rest| {
            rest.split(' ')
                .find_map(|pair| pair.strip_prefix(&format!("{field}=")))
        })
        .unwrap_or_else(|| panic!("{token} reports {name} {field}: {stderr}"))
        .parse()
        .expect("as a count")
}

/// How `default` packs its snapshot and how `ss03` caches it change no file: table builds with no cache, under which each get decodes its block in place, with no filter, and at a 455-block cache, the default, which holds every block, write the tables and digests of a build at [`SMALL_SNAPSHOT_CACHE`]. The cache stats show each packing: `default`'s `snapshot` line counts its windows in the blocks of 512 they fill and a filter only where one is built, and `ss03`'s `shared_memo_store` line answers no get from a cache it lacks, none from a filter it lacks, and decodes no block twice at a cache that holds them all. A cache size that is not a count, the cache size given twice, and either snapshot flag on `replay-strings` are usage errors.
#[test]
fn a_table_build_under_any_snapshot_packing_files_the_bytes_a_small_cache_files() {
    let root = scratch("cli-snapshot-packing");
    let spec = spec_at(&root);
    let arms: [(&str, &[&str]); 4] = [
        ("small-cache", &[SMALL_SNAPSHOT_CACHE]),
        ("no-cache", &["--snapshot-cache-blocks=0"]),
        ("no-filter", &[SMALL_SNAPSHOT_CACHE, "--no-snapshot-filter"]),
        ("default-cache", &[]),
    ];
    let mut answers: Vec<String> = Vec::new();
    for (arm, extra) in arms {
        let outdir = root.join(arm);
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
            "--threads=2",
            "--cache-stats",
        ];
        arguments.extend(extra);
        let output = run(&arguments);
        assert!(output.status.success(), "{arm}: {}", stderr_of(&output));
        let stderr = stderr_of(&output);
        let records = stat_field(&stderr, "default", "snapshot", "records");
        let blocks = stat_field(&stderr, "default", "snapshot", "blocks");
        assert!(
            records > 0 && blocks == records.div_ceil(512),
            "{arm}: {stderr}"
        );
        assert_eq!(
            stat_field(&stderr, "default", "snapshot", "filter_bytes") > 0,
            arm != "no-filter",
            "{arm}"
        );
        let store = |field| stat_field(&stderr, "ss03", "shared_memo_store id=0", field);
        assert!(store("gets") > 0, "{arm}: {stderr}");
        assert_eq!(store("filtered") > 0, arm != "no-filter", "{arm}: {stderr}");
        match arm {
            "no-cache" => {
                assert_eq!((store("cached"), store("cache_bytes")), (0, 0), "{arm}")
            }
            "default-cache" => assert!(store("decoded") <= blocks, "{arm}: {stderr}"),
            _ => assert!(store("decoded") > 2, "{arm}: {stderr}"),
        }
        answers.push(String::from_utf8(output.stdout).expect("the digests are text"));
        if arm == "small-cache" {
            continue;
        }
        for token in CONFIGS {
            for family in ["settlement", "joins", "windows"] {
                let name = format!("{family}-{token}.tsv");
                assert_eq!(
                    std::fs::read(root.join("small-cache").join(&name))
                        .expect("the build at the small cache wrote it"),
                    std::fs::read(outdir.join(&name)).expect("and so did this one"),
                    "{arm} {name}"
                );
            }
        }
    }
    assert!(
        answers.iter().all(|answer| *answer == answers[0]),
        "{answers:?}"
    );
    let misused = root.join("misuse");
    let misuse = |flags: &[&str]| {
        let mut arguments = vec![
            "build-tables",
            word(&spec),
            word(&misused),
            "--configs=default,ss03",
            "--inputs=cli-stamp",
        ];
        arguments.extend(flags);
        run(&arguments).status.code()
    };
    for value in ["", "+2", "2.0", "-1"] {
        let flag = format!("--snapshot-cache-blocks={value}");
        assert_eq!(misuse(&[&flag]), Some(2), "{flag}");
    }
    assert_eq!(
        misuse(&[SMALL_SNAPSHOT_CACHE, SMALL_SNAPSHOT_CACHE]),
        Some(2),
        "{SMALL_SNAPSHOT_CACHE} given twice"
    );
    for flag in [SMALL_SNAPSHOT_CACHE, "--no-snapshot-filter"] {
        let output = run(&[
            "replay-strings",
            word(&spec),
            word(&misused),
            "--configs=default",
            "--max-length=1",
            flag,
        ]);
        assert_eq!(output.status.code(), Some(2), "{flag} on replay-strings");
    }
}

/// The word each TSV's own comment line uses for itself.
fn family_word(family: &str) -> &str {
    match family {
        "settlement" => "settlement",
        _ => "join",
    }
}

/// A table build's timed phases, in the order the cycle reads them, including `fold.prefixes`, `fold.exchange`, `fold.partition` and `fold.windows` before each `fold` line.
#[test]
fn a_timed_table_build_names_the_enumerate_and_fold_phases_per_configuration() {
    let root = scratch("cli-tables-timings");
    let spec = spec_at(&root);
    let output = run(&[
        "build-tables",
        word(&spec),
        word(&root.join("tables")),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
        "--threads=2",
        "--timings",
    ]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    let stderr = String::from_utf8(output.stderr).expect("the timings are text");
    let phases: Vec<&str> = stderr.lines().map(timing_phase).collect();
    assert_eq!(
        phases,
        [
            "spec_parse",
            "enumerate[default]",
            "fold.prefixes[default]",
            "fold.exchange[default]",
            "fold.partition[default]",
            "fold.windows[default]",
            "fold[default]",
            "enumerate[ss03]",
            "fold.prefixes[ss03]",
            "fold.exchange[ss03]",
            "fold.partition[ss03]",
            "fold.windows[ss03]",
            "fold[ss03]",
            "tables_total"
        ]
    );
}

/// The `--inputs=` stamp is required, not defaulted, because `run_build.serialized_tables` accepts or rejects a serialized enumeration by comparing it. An empty or repeated stamp, a missing `--configs=`, and `--features=` are usage errors too.
#[test]
fn a_table_build_without_a_stamp_is_a_usage_error() {
    let root = scratch("cli-tables-refusals");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    for tail in [
        vec!["--configs=default"],
        vec!["--configs=default", "--inputs="],
        vec!["--inputs=stamp"],
        vec!["--configs=default", "--inputs=a", "--inputs=b"],
        vec!["--configs=default", "--inputs=a", "--features=ss03"],
    ] {
        let mut arguments = vec!["build-tables", word(&spec), word(&outdir)];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
}

/// `replay-emitted` through the binary. Given as its order a table's own settlement TSV, with the marker renames the context file declares applied, it accounts for every row of the table's enumeration, whether the windows come from a file, from stdin, or from a base and a segment merged by key, and a base whose rows are not `--base-rows=` exits 1 naming it, while `--segments=` without `--base-rows=` exits 2. The answer counts the rows that leave a slot open after a letter, none of which needs the continuation search. A context file with a line that is not a `rename`, `class`, or `foreign` record exits 1 naming the file, and so does an order whose rule count is not the one `--order-rules=` names, naming both counts. A command line missing one of the three files or the rule count, or with a mode flag, exits 2.
#[test]
fn a_shipped_order_walk_answers_a_tables_rows_from_a_file_or_stdin() {
    let root = scratch("cli-emitted");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let table = outdir.join("settlement-ss03.tsv");
    let windows = outdir.join("windows-ss03.tsv");
    let context = root.join("context-ss03.tsv");
    std::fs::write(
        &context,
        "rename\tqsMay\tqsMay.ss03\nrename\tqsMay.noentry\tqsMay.ss03.noentry\n",
    )
    .expect("the context file is writable");
    let order = root.join("order.tsv");
    let marker_copy = |token: &str| match token {
        "qsMay" => "qsMay.ss03".to_owned(),
        "qsMay.noentry" => "qsMay.ss03.noentry".to_owned(),
        other => other.to_owned(),
    };
    let mut renamed = String::new();
    for (number, line) in std::fs::read_to_string(&table)
        .expect("the table landed")
        .lines()
        .enumerate()
    {
        if number < 2 {
            renamed.push_str(line);
        } else {
            let fields: Vec<String> = line
                .split('\t')
                .enumerate()
                .map(|(column, field)| {
                    if column < 7 {
                        field
                            .split(' ')
                            .map(marker_copy)
                            .collect::<Vec<String>>()
                            .join(" ")
                    } else {
                        field.to_owned()
                    }
                })
                .collect();
            renamed.push_str(&fields.join("\t"));
        }
        renamed.push('\n');
    }
    let order_rules = renamed.lines().count() - 2;
    std::fs::write(&order, renamed).expect("the order file is writable");
    let rows = std::fs::read_to_string(&windows)
        .expect("the enumeration landed")
        .lines()
        .count()
        - 2;
    let table_flag = format!("--table={}", word(&table));
    let order_flag = format!("--order={}", word(&order));
    let rules_flag = format!("--order-rules={order_rules}");
    let context_flag = format!("--context={}", word(&context));
    let output = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &context_flag,
    ]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert!(output.stderr.is_empty(), "a clean walk says nothing");
    let answer = String::from_utf8_lossy(&output.stdout);
    let open_rows: u64 = answer
        .strip_prefix(&format!(
            "{{\"config\":\"ss03\",\"rows\":{rows},\"checked_per_member\":0,\"open_rows\":"
        ))
        .and_then(|rest| rest.strip_suffix(",\"continued\":0}\n"))
        .and_then(|count| count.parse().ok())
        .unwrap_or_else(|| panic!("an answer line with no continuation searched: {answer}"));
    assert!(open_rows > 0, "{answer}");

    let piped = std::process::Command::new(KERNEL)
        .args([
            "replay-emitted",
            "-",
            "--config=ss03",
            &table_flag,
            &order_flag,
            &rules_flag,
            &context_flag,
            "--timings",
        ])
        .stdin(std::fs::File::open(&windows).expect("the enumeration opens"))
        .output()
        .expect("the binary runs on a pipe");
    assert!(piped.status.success(), "{}", stderr_of(&piped));
    assert_eq!(
        piped.stdout, output.stdout,
        "stdin and the file are one walk"
    );
    let phases: Vec<&str> = stderr_of(&piped)
        .lines()
        .map(timing_phase)
        .map(str::to_owned)
        .collect::<Vec<String>>()
        .leak()
        .iter()
        .map(String::as_str)
        .collect();
    assert_eq!(phases, ["replay_emitted[ss03]", "replay_emitted_total"]);

    let payload = std::fs::read_to_string(&windows).expect("the enumeration landed");
    let mut base = String::new();
    let mut segment = String::new();
    let mut base_rows = 0;
    for (number, line) in payload.lines().enumerate() {
        if number >= 2 && number % 2 == 0 {
            segment.push_str(&format!("+\t{line}\n"));
        } else {
            base.push_str(&format!("{line}\n"));
            base_rows += usize::from(number >= 2);
        }
    }
    let base_path = root.join("base.tsv");
    let segment_path = root.join("segment.tsv");
    std::fs::write(&base_path, base).expect("writable");
    std::fs::write(&segment_path, &segment).expect("writable");
    let segments_flag = format!(
        "--segments={}:{}",
        word(&segment_path),
        segment.lines().count()
    );
    let base_rows_flag = format!("--base-rows={base_rows}");
    let parted = run(&[
        "replay-emitted",
        word(&base_path),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &context_flag,
        &base_rows_flag,
        &segments_flag,
    ]);
    assert!(parted.status.success(), "{}", stderr_of(&parted));
    assert_eq!(
        parted.stdout, output.stdout,
        "a base and its segment are the whole payload's walk"
    );
    let miscounted = run(&[
        "replay-emitted",
        word(&base_path),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &context_flag,
        &format!("--base-rows={}", base_rows + 1),
        &segments_flag,
    ]);
    assert_eq!(miscounted.status.code(), Some(1));
    assert!(
        stderr_of(&miscounted).contains("ss03: the base ends after"),
        "{}",
        stderr_of(&miscounted)
    );
    let uncounted_base = run(&[
        "replay-emitted",
        word(&base_path),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &context_flag,
        &segments_flag,
    ]);
    assert_eq!(uncounted_base.status.code(), Some(2));

    let stray = root.join("stray.tsv");
    std::fs::write(&stray, "label\tx\n").expect("writable");
    let refused = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &format!("--context={}", word(&stray)),
    ]);
    assert_eq!(refused.status.code(), Some(1));
    assert!(
        stderr_of(&refused).contains("stray.tsv: context line 1"),
        "{}",
        stderr_of(&refused)
    );
    let short = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &format!("--order-rules={}", order_rules + 1),
        &context_flag,
    ]);
    assert_eq!(short.status.code(), Some(1));
    assert!(
        stderr_of(&short).contains(&format!(
            "order.tsv: the order holds {order_rules} rules where --order-rules= names {}",
            order_rules + 1
        )),
        "{}",
        stderr_of(&short)
    );

    let missing = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
    ]);
    assert_eq!(missing.status.code(), Some(2));
    let uncounted = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &context_flag,
    ]);
    assert_eq!(uncounted.status.code(), Some(2));
    let with_mode_flag = run(&[
        "replay-emitted",
        word(&windows),
        "--config=ss03",
        &table_flag,
        &order_flag,
        &rules_flag,
        &context_flag,
        "--follower-prefer-slots-off",
    ]);
    assert_eq!(with_mode_flag.status.code(), Some(2));
}

/// The replay's window memo through the binary: `--memo-file=` writes the memo of the walk's one configuration with the head `replay::MEMO_FORMAT` names, for each configuration of the fixture. The answer lines are the bytes the same walk prints without the flag, a walk without the flag writes no memo, a timed run reports the memo phase beside the walk, and a path the walk cannot create fails the run naming the configuration.
#[test]
fn a_replay_with_a_memo_file_files_its_configurations_window_memo() {
    let root = scratch("cli-replay-memo");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let memos = root.join("memos");
    std::fs::create_dir_all(&memos).expect("the memo directory is makeable");
    for token in CONFIGS {
        let configs = format!("--configs={token}");
        let bare = run(&[
            "replay-strings",
            word(&spec),
            word(&outdir),
            &configs,
            "--max-length=3",
        ]);
        assert!(bare.status.success(), "{}", stderr_of(&bare));
        assert!(
            std::fs::read_dir(&outdir)
                .expect("the tables directory lists")
                .all(|entry| !entry
                    .expect("an entry")
                    .file_name()
                    .to_string_lossy()
                    .starts_with("replay-windows-")),
            "a walk without the flag writes no memo"
        );
        let path = memos.join(format!("{token}.bin"));
        let memo_flag = format!("--memo-file={}", word(&path));
        let filed = run(&[
            "replay-strings",
            word(&spec),
            word(&outdir),
            &configs,
            "--max-length=3",
            &memo_flag,
            "--timings",
        ]);
        assert!(filed.status.success(), "{}", stderr_of(&filed));
        assert_eq!(filed.stdout, bare.stdout, "the answer lines are unchanged");
        let bytes = std::fs::read(&path).expect("the configuration's memo is written");
        let head = bytes
            .split(|byte| *byte == b'\n')
            .next()
            .expect("a head line");
        let head = std::str::from_utf8(head).expect("the head is text");
        assert!(
            head.starts_with(&format!(
                "# {}\t{{\"config\":\"{token}\",\"max_length\":3,\"rows\":",
                ams_kernel::replay::MEMO_FORMAT
            )),
            "{head}"
        );
        let phases: Vec<String> = stderr_of(&filed)
            .lines()
            .map(|line| timing_phase(line).to_owned())
            .collect();
        assert!(
            phases
                .iter()
                .any(|phase| *phase == format!("replay_memo[{token}]"))
                && phases
                    .iter()
                    .any(|phase| *phase == format!("replay[{token}]")),
            "{phases:?}"
        );
    }

    let blocker = root.join("blocker");
    std::fs::write(&blocker, "not a directory\n").expect("writable");
    let refused = run(&[
        "replay-strings",
        word(&spec),
        word(&outdir),
        "--configs=default",
        "--max-length=3",
        &format!("--memo-file={}", word(&blocker.join("inside"))),
    ]);
    assert_eq!(refused.status.code(), Some(1), "{}", stderr_of(&refused));
    assert!(
        stderr_of(&refused).contains("default:"),
        "the refusal names the configuration: {}",
        stderr_of(&refused)
    );
    assert!(
        refused.stdout.is_empty(),
        "nothing reaches stdout on a refusal"
    );
}

/// The window memo at `--memo-file=`, as `run_build` reads it: a walk naming one configuration writes its memo at that path, with the answer lines of a walk that writes none, and nothing else beside it. The path may name `/dev/fd/N`, a pipe the process inherits, as `kernel_exec.replay_memo_walk` hands one; here it is the walk's standard error, which a clean walk without `--timings` leaves otherwise empty, and the pipe carries byte for byte the memo the walk writes at a path. A reader that closes the pipe once the memo has begun, at a depth whose memo is more than a pipe holds, leaves the walk answered: the run exits 0 with the answer lines of a walk that writes no memo. `--memo-file=` for a run naming two configurations, beside `--memo-windows=`, given twice, or with an empty path, is a usage error that writes nothing to stdout and nothing at the path.
#[test]
fn a_replay_memo_written_at_a_memo_file_is_the_memo_its_pipe_carries() {
    let root = scratch("cli-replay-memo-file");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let arguments_for = |depth: &str, extra: &[&str]| -> Vec<String> {
        let mut arguments: Vec<String> = ["replay-strings", word(&spec), word(&outdir)]
            .map(str::to_owned)
            .to_vec();
        arguments.push("--configs=default".to_owned());
        arguments.push(format!("--max-length={depth}"));
        arguments.extend(extra.iter().map(|argument| (*argument).to_owned()));
        arguments
    };
    let replay = |extra: &[&str]| {
        Command::new(KERNEL)
            .args(arguments_for("4", extra))
            .output()
            .expect("the binary this crate just built runs")
    };
    let bare = replay(&[]);
    assert!(bare.status.success(), "{}", stderr_of(&bare));

    let at = root.join("at");
    std::fs::create_dir_all(&at).expect("the directory is makeable");
    let memo = at.join("memo.bin");
    let named = replay(&[&format!("--memo-file={}", word(&memo))]);
    assert!(named.status.success(), "{}", stderr_of(&named));
    assert_eq!(named.stdout, bare.stdout, "the answer lines are unchanged");
    let written = std::fs::read(&memo).expect("the memo file");
    assert!(
        written.starts_with(b"# "),
        "the memo begins with its head line"
    );
    let beside: Vec<String> = std::fs::read_dir(&at)
        .expect("the directory lists")
        .map(|entry| {
            entry
                .expect("an entry")
                .file_name()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    assert_eq!(
        beside,
        ["memo.bin"],
        "the walk writes nothing beside the memo"
    );

    let through = replay(&["--memo-file=/dev/fd/2"]);
    assert!(through.status.success(), "{}", stderr_of(&through));
    assert_eq!(
        through.stdout, bare.stdout,
        "the answer lines are unchanged"
    );
    assert_eq!(through.stderr, written, "the pipe carries the memo's bytes");

    let deep = Command::new(KERNEL)
        .args(arguments_for("6", &[]))
        .output()
        .expect("the binary this crate just built runs");
    assert!(deep.status.success(), "{}", stderr_of(&deep));
    let mut walking = Command::new(KERNEL)
        .args(arguments_for("6", &["--memo-file=/dev/fd/2"]))
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary this crate just built runs");
    let mut reader = walking.stderr.take().expect("the pipe's read end");
    let mut first = [0u8; 1];
    std::io::Read::read_exact(&mut reader, &mut first).expect("the memo begins");
    assert_eq!(&first, b"#", "the memo begins with its head line");
    drop(reader);
    let closed = walking.wait_with_output().expect("the walk ends");
    assert_eq!(closed.status.code(), Some(0));
    assert_eq!(closed.stdout, deep.stdout, "the walk is still answered");

    let refused_at = root.join("refused.bin");
    let to = format!("--memo-file={}", word(&refused_at));
    let two = {
        let mut arguments = arguments_for("4", &[&to]);
        arguments[3] = "--configs=default,ss03".to_owned();
        arguments
    };
    let refusals = [
        two,
        arguments_for("4", &[&to, "--memo-windows=5"]),
        arguments_for("4", &[&to, &to]),
        arguments_for("4", &["--memo-file="]),
    ];
    for refused in refusals {
        let output = Command::new(KERNEL)
            .args(&refused)
            .output()
            .expect("the binary this crate just built runs");
        assert_eq!(output.status.code(), Some(2), "{refused:?}");
        assert!(output.stdout.is_empty(), "{refused:?}");
        assert!(!refused_at.exists(), "{refused:?}");
    }
}

/// The replay's cache stats through the binary. `--cache-stats` leaves the answer lines byte for byte as the plain walk prints them. Without `--timings` it writes only `[c]` lines to stderr: for each configuration, the walk's own memo and its side memo, every engine memo with the trace memo's ranking pool empty, an elimination-text size of zero, a unit count of one a symbol of the fixture's six with each unit's release reported under `unit=<k>`, an empty row store for a walk that writes no memo, and the resident size after the walk. With `--timings`, a configuration's cache-stats lines come before its `replay[<config>]` phase line. Under a memo ceiling of a third of one unit's share of the walk's window count, one sixth, each release reports the walk memo and the engine's memos under `release=<k>` with the resident size before and after, the walk reports its release count, and no `walk_memo` row exceeds the ceiling.
#[test]
fn a_replay_with_cache_stats_writes_them_to_stderr_and_leaves_the_answer_alone() {
    let root = scratch("cli-replay-cache-stats");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let replay = |extra: &[&str]| {
        let mut arguments = vec![
            "replay-strings",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--max-length=3",
        ];
        arguments.extend_from_slice(extra);
        run(&arguments)
    };
    let bare = replay(&[]);
    assert!(bare.status.success(), "{}", stderr_of(&bare));
    assert!(bare.stderr.is_empty(), "{}", stderr_of(&bare));
    let with_stats = replay(&["--cache-stats"]);
    assert!(with_stats.status.success(), "{}", stderr_of(&with_stats));
    assert_eq!(
        with_stats.stdout, bare.stdout,
        "the answer lines are unchanged"
    );
    let stderr = stderr_of(&with_stats);
    for line in stderr.lines() {
        assert!(
            line.starts_with("[c] "),
            "cache stats without a clock write only cache-stats lines: {line}"
        );
    }
    for token in CONFIGS {
        for prefix in [
            format!("[c] {token} walk_memo len="),
            format!("[c] {token} side_memo len="),
            format!("[c] {token} trace_cache len="),
            format!("[c] {token} trace_rankings len=0 "),
            format!("[c] {token} unit=6 walk_memo len="),
            format!("[c] {token} unit=6 resident_after_release kb="),
            format!("[c] {token} units count=6"),
            format!("[c] {token} row_store rows=0 bytes=0 chunks=0"),
            format!("[c] {token} resident_after_walk kb="),
        ] {
            assert!(
                stderr.lines().any(|line| line.starts_with(&prefix)),
                "{prefix} is in the cache stats: {stderr}"
            );
        }
        let elimination = format!("[c] {token} elimination_text bytes=0");
        assert!(
            stderr.lines().any(|line| line == elimination),
            "{elimination} is in the cache stats: {stderr}"
        );
    }

    let timed = replay(&["--cache-stats", "--timings"]);
    assert!(timed.status.success(), "{}", stderr_of(&timed));
    assert_eq!(timed.stdout, bare.stdout, "the answer lines are unchanged");
    let lines: Vec<String> = stderr_of(&timed).lines().map(str::to_owned).collect();
    for token in CONFIGS {
        let phase = format!("replay[{token}]");
        let clocked = lines
            .iter()
            .position(|line| line.starts_with("[t] ") && timing_phase(line) == phase)
            .unwrap_or_else(|| panic!("{phase} is timed: {lines:?}"));
        let last_stats = lines
            .iter()
            .rposition(|line| line.starts_with(&format!("[c] {token} ")))
            .unwrap_or_else(|| panic!("{token} has cache stats: {lines:?}"));
        assert!(
            last_stats < clocked,
            "{token}'s cache stats ride ahead of its phase: {lines:?}"
        );
    }

    let walked = answers(&bare)
        .remove("default")
        .expect("default is answered");
    let ceiling = (walked.windows / 6 / 3).max(1);
    let ceiling_flag = format!("--memo-windows={ceiling}");
    let released = replay(&["--cache-stats", &ceiling_flag]);
    assert!(released.status.success(), "{}", stderr_of(&released));
    let stderr = stderr_of(&released);
    for prefix in [
        "[c] default release=1 walk_memo len=",
        "[c] default release=1 trace_cache len=",
        "[c] default release=1 resident_before_release kb=",
        "[c] default release=1 resident_after_release kb=",
    ] {
        assert!(
            stderr.lines().any(|line| line.starts_with(prefix)),
            "{prefix} is in the cache stats: {stderr}"
        );
    }
    let releases: u64 = stderr
        .lines()
        .find_map(|line| line.strip_prefix("[c] default releases count="))
        .and_then(|count| count.parse().ok())
        .unwrap_or_else(|| panic!("the cache stats count default's releases: {stderr}"));
    assert!(releases >= 1, "{stderr}");
    for line in stderr
        .lines()
        .filter(|line| line.starts_with("[c] default "))
    {
        if let Some((_, rest)) = line.split_once(" walk_memo len=") {
            let len: u64 = rest
                .split(' ')
                .next()
                .and_then(|len| len.parse().ok())
                .unwrap_or_else(|| panic!("a walk_memo row states its len: {line}"));
            assert!(len <= ceiling, "the memo never passes the ceiling: {line}");
        }
    }
}

/// One replay answer line's counts.
struct Walked {
    texts: u64,
    windows: u64,
    skipped: u64,
}

/// A clean replay's answer lines, by configuration.
fn answers(output: &Output) -> std::collections::BTreeMap<String, Walked> {
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .map(|line| {
            let answer: serde_json::Value =
                serde_json::from_str(line).expect("an answer line is JSON");
            let count = |key: &str| {
                answer[key]
                    .as_u64()
                    .unwrap_or_else(|| panic!("{key} is a count: {line}"))
            };
            (
                answer["config"]
                    .as_str()
                    .expect("an answer names its configuration")
                    .to_owned(),
                Walked {
                    texts: count("texts"),
                    windows: count("windows"),
                    skipped: count("skipped"),
                },
            )
        })
        .collect()
}

/// `--last=` through the binary: the walk over each symbol of the fixture's alphabet, named by its code point, walks every text ending in it, and those walks' texts sum to a whole walk's for every configuration. A code point outside the alphabet exits 1 naming it, with nothing on stdout.
#[test]
fn a_replay_narrowed_to_a_last_symbol_walks_the_texts_ending_in_it() {
    let root = scratch("cli-replay-last");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let replay = |extra: &[&str]| {
        let mut arguments = vec![
            "replay-strings",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--max-length=3",
        ];
        arguments.extend_from_slice(extra);
        run(&arguments)
    };
    let whole = replay(&[]);
    assert!(whole.status.success(), "{}", stderr_of(&whole));
    let mut summed: std::collections::BTreeMap<String, u64> = std::collections::BTreeMap::new();
    for last in [
        "--last=U+0020",
        "--last=U+200C",
        "--last=U+E650",
        "--last=U+E652",
        "--last=U+E665",
        "--last=U+E670",
    ] {
        let ending = replay(&[last]);
        assert!(ending.status.success(), "{last}: {}", stderr_of(&ending));
        for (token, walked) in answers(&ending) {
            assert_eq!(walked.texts, 1 + 6 + 36, "{token} {last}");
            assert_eq!(walked.skipped, 0, "{token} {last}");
            *summed.entry(token).or_default() += walked.texts;
        }
    }
    for (token, walked) in answers(&whole) {
        assert_eq!(summed.get(&token), Some(&walked.texts), "{token}");
    }
    let outside = replay(&["--last=U+0041"]);
    assert_eq!(outside.status.code(), Some(1), "{}", stderr_of(&outside));
    assert!(
        stderr_of(&outside).contains("U+0041"),
        "{}",
        stderr_of(&outside)
    );
    assert!(
        outside.stdout.is_empty(),
        "nothing reaches stdout on a refusal"
    );
}

/// The memo ceiling through the binary: a walk that releases its memo before every text reports the same texts and skipped counts as the uncapped walk for every configuration, and settles more windows. A ceiling together with a memo file, for a walk of one configuration, is a usage error that writes nothing to stdout and no memo file.
#[test]
fn a_replay_with_a_memo_ceiling_answers_the_texts_an_uncapped_walk_answers() {
    let root = scratch("cli-replay-ceiling");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let replay = |extra: &[&str]| {
        let mut arguments = vec![
            "replay-strings",
            word(&spec),
            word(&outdir),
            "--configs=default,ss03",
            "--max-length=4",
        ];
        arguments.extend_from_slice(extra);
        run(&arguments)
    };
    let bare = replay(&[]);
    assert!(bare.status.success(), "{}", stderr_of(&bare));
    let capped = replay(&["--memo-windows=1"]);
    assert!(capped.status.success(), "{}", stderr_of(&capped));
    let uncapped = answers(&bare);
    let released = answers(&capped);
    assert_eq!(
        uncapped.keys().collect::<Vec<_>>(),
        released.keys().collect::<Vec<_>>()
    );
    for token in CONFIGS {
        let (whole, walked) = (&uncapped[token], &released[token]);
        assert_eq!(walked.texts, whole.texts, "{token}");
        assert_eq!(walked.skipped, whole.skipped, "{token}");
        assert!(
            walked.windows > whole.windows,
            "{token} settles its windows again after each release"
        );
    }

    let memos = root.join("memos");
    std::fs::create_dir_all(&memos).expect("the memo directory is makeable");
    let both = run(&[
        "replay-strings",
        word(&spec),
        word(&outdir),
        "--configs=default",
        "--max-length=4",
        "--memo-windows=1",
        &format!("--memo-file={}", word(&memos.join("memo.bin"))),
    ]);
    assert_eq!(both.status.code(), Some(2), "{}", stderr_of(&both));
    assert!(
        both.stdout.is_empty(),
        "nothing reaches stdout on a refusal"
    );
    assert!(
        std::fs::read_dir(&memos)
            .expect("the memo directory lists")
            .next()
            .is_none(),
        "a refused command line writes nothing"
    );
}

/// Little-endian narrow ids, as a settle memo part and a refill's stream hold a column at the narrow width.
fn narrow(ids: &[u16]) -> Vec<u8> {
    ids.iter().flat_map(|id| id.to_le_bytes()).collect()
}

/// A base part's stream for `memo-compare` over `rows`, two-byte keys and values and an index of four slots, as `settle_memo::Part::read` takes it: the six key columns, the value column, the index, and a dead flag a row, none set. With `index`, the stream carries those slots in place of the ones the rows hash to.
fn memo_part(rows: &[([u32; 6], u16)], index: Option<[u32; 4]>) -> Vec<u8> {
    let mut stream = Vec::new();
    for column in 0..6 {
        let ids: Vec<u16> = rows
            .iter()
            .map(|(key, _)| u16::try_from(key[column]).expect("a narrow id"))
            .collect();
        stream.extend(narrow(&ids));
    }
    let values: Vec<u16> = rows.iter().map(|(_, value)| *value).collect();
    stream.extend(narrow(&values));
    let slots = index.unwrap_or_else(|| {
        let mut slots = [0u32; 4];
        for (row, (key, _)) in rows.iter().enumerate() {
            let mut slot = (ams_kernel::settle_memo::key_hash(key) >> 62) as usize;
            while slots[slot] != 0 {
                slot = (slot + 1) & 3;
            }
            slots[slot] = u32::try_from(row + 1).expect("a small part");
        }
        slots
    });
    for slot in slots {
        stream.extend(slot.to_le_bytes());
    }
    stream.extend(std::iter::repeat_n(0u8, rows.len()));
    stream
}

/// A refill's stream for `memo-compare` over `rows` as one block: the six key columns' ids, then the values.
fn memo_rows(rows: &[([u32; 6], u16)]) -> Vec<u8> {
    let mut stream = Vec::new();
    for column in 0..6 {
        let ids: Vec<u16> = rows
            .iter()
            .map(|(key, _)| u16::try_from(key[column]).expect("a narrow id"))
            .collect();
        stream.extend(narrow(&ids));
    }
    let values: Vec<u16> = rows.iter().map(|(_, value)| *value).collect();
    stream.extend(narrow(&values));
    stream
}

fn run_fed(arguments: &[&str], input: &Path) -> Output {
    Command::new(KERNEL)
        .args(arguments)
        .stdin(std::fs::File::open(input).expect("the input file opens"))
        .output()
        .expect("the binary runs on a pipe")
}

/// `memo-compare` reads its plan, each standing part from the path its plan line names and the refill from standard input, and answers one JSON line and the two flag arrays: here a base of two windows against a refill that settles the first alike, the second otherwise, and a third the base lacks. A base whose index holds no empty slot answers `unreadable` and exits 0 once it has read the refill to its end. A plan that names no readable part, a plan that does not parse and a refill shorter than its plan counts exit 1, and any other command line than one plan exits 2.
#[test]
fn a_memo_compare_answers_its_flags_or_that_the_memo_does_not_read() {
    let root = scratch("cli-memo-compare");
    let first = ([1, 2, 3, 4, 5, 6], 0);
    let second = ([6, 5, 4, 3, 2, 1], 1);
    let third = ([1, 1, 1, 1, 1, 1], 1);
    let part = root.join("base.part");
    std::fs::write(&part, memo_part(&[first, second], None)).expect("the scratch takes a part");
    let rows = root.join("refill.rows");
    std::fs::write(&rows, memo_rows(&[first, (second.0, 0), third]))
        .expect("the scratch takes a refill");
    let plan_over = |part: &Path, refill_rows: usize| {
        format!(
            "# ams-memo-compare/1\nrefill\t{refill_rows}\t2\t2\t8\nlabels\t0\t1\t2\t3\t4\t5\t6\noutcomes\t0\t1\npart\t{}\t2\t2\t2\t4\t7\t0\n",
            word(part)
        )
    };
    let plan = root.join("plan.tsv");
    std::fs::write(&plan, plan_over(&part, 3)).expect("the scratch takes a plan");
    let compared = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(compared.status.code(), Some(0), "{}", stderr_of(&compared));
    assert!(compared.stderr.is_empty(), "{}", stderr_of(&compared));
    let mut expected = b"{\"rows\":3,\"standing\":2,\"taken\":2,\"named\":1}\n".to_vec();
    expected.extend([0, 1, 1, 0, 1]);
    assert_eq!(compared.stdout, expected);

    let full = root.join("full.part");
    std::fs::write(&full, memo_part(&[first, second], Some([1, 1, 1, 1])))
        .expect("the scratch takes a part");
    std::fs::write(&plan, plan_over(&full, 3)).expect("the scratch takes a plan");
    let unreadable = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(
        unreadable.status.code(),
        Some(0),
        "{}",
        stderr_of(&unreadable)
    );
    assert!(unreadable.stderr.is_empty(), "{}", stderr_of(&unreadable));
    assert_eq!(
        String::from_utf8_lossy(&unreadable.stdout),
        "{\"unreadable\":\"a probe chain past its rows\"}\n"
    );

    std::fs::write(&plan, plan_over(&root.join("absent.part"), 3))
        .expect("the scratch takes a plan");
    let absent = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(absent.status.code(), Some(1));
    assert!(
        stderr_of(&absent).contains("absent.part"),
        "the error names the part that does not open: {}",
        stderr_of(&absent)
    );
    std::fs::write(&plan, plan_over(&part, 4)).expect("the scratch takes a plan");
    let short = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(short.status.code(), Some(1));
    assert!(
        stderr_of(&short).contains("the refill ends inside the block at row 0 of 4"),
        "{}",
        stderr_of(&short)
    );
    assert!(short.stdout.is_empty(), "a failed compare answers nothing");
    std::fs::write(&plan, "# ams-memo-compare/1\nrefill\t3\t2\t2\n")
        .expect("the scratch takes a plan");
    let malformed = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(malformed.status.code(), Some(1));
    assert!(
        stderr_of(&malformed).contains("a malformed plan line"),
        "{}",
        stderr_of(&malformed)
    );
    for tail in [
        vec![],
        vec![word(&plan), word(&plan)],
        vec!["--timings"],
        vec![word(&plan), "--timings"],
    ] {
        let mut arguments = vec!["memo-compare"];
        arguments.extend(&tail);
        let output = run_fed(&arguments, &rows);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
}

/// `memo-index` reads six key columns from standard input and writes their probe index at the path it is given, then answers its slot count and the rows that repeat an earlier row's key: here three windows, the third a repeat of the first, whose index a `memo-compare` over the two rows kept then probes. Columns that are not their row count exit 1, and any other command line than a row count, a width of 2 or 4 and a path exits 2.
#[test]
fn a_memo_index_writes_the_index_a_memo_compare_probes() {
    let root = scratch("cli-memo-index");
    let first = ([1, 2, 3, 4, 5, 6], 0);
    let second = ([6, 5, 4, 3, 2, 1], 1);
    let columns = root.join("columns.bin");
    let keys = memo_rows(&[first, second, first]);
    std::fs::write(&columns, &keys[..keys.len() - 6]).expect("the scratch takes the columns");
    let index = root.join("index.bin");
    let indexed = run_fed(&["memo-index", "3", "2", word(&index)], &columns);
    assert_eq!(indexed.status.code(), Some(0), "{}", stderr_of(&indexed));
    assert!(indexed.stderr.is_empty(), "{}", stderr_of(&indexed));
    let mut expected = b"{\"rows\":3,\"slots\":8,\"merged\":1}\n".to_vec();
    expected.extend(2u32.to_le_bytes());
    expected.extend(0u32.to_le_bytes());
    assert_eq!(indexed.stdout, expected);
    let slots: Vec<u32> = std::fs::read(&index)
        .expect("the index is written")
        .as_chunks::<4>()
        .0
        .iter()
        .map(|slot| u32::from_le_bytes(*slot))
        .collect();
    assert_eq!(slots.len(), 8);
    let mut held: Vec<u32> = slots.iter().copied().filter(|slot| *slot != 0).collect();
    held.sort_unstable();
    assert_eq!(held, vec![1, 2], "the rows kept, renumbered");

    let part = root.join("base.part");
    let mut stream = memo_rows(&[first, second]);
    for slot in &slots {
        stream.extend(slot.to_le_bytes());
    }
    stream.extend([0u8, 0]);
    std::fs::write(&part, stream).expect("the scratch takes a part");
    let plan = root.join("plan.tsv");
    std::fs::write(
        &plan,
        format!(
            "# ams-memo-compare/1\nrefill\t2\t2\t2\t8\nlabels\t0\t1\t2\t3\t4\t5\t6\noutcomes\t0\t1\npart\t{}\t2\t2\t2\t8\t7\t0\n",
            word(&part)
        ),
    )
    .expect("the scratch takes a plan");
    let rows = root.join("refill.rows");
    std::fs::write(&rows, memo_rows(&[second, first])).expect("the scratch takes a refill");
    let compared = run_fed(&["memo-compare", word(&plan)], &rows);
    assert_eq!(compared.status.code(), Some(0), "{}", stderr_of(&compared));
    let mut expected = b"{\"rows\":2,\"standing\":2,\"taken\":0,\"named\":0}\n".to_vec();
    expected.extend([0, 0, 0, 0]);
    assert_eq!(compared.stdout, expected);

    let short = run_fed(&["memo-index", "4", "2", word(&index)], &columns);
    assert_eq!(short.status.code(), Some(1));
    assert!(
        stderr_of(&short).contains("stdin: ends inside its key columns"),
        "{}",
        stderr_of(&short)
    );
    let long = run_fed(&["memo-index", "2", "2", word(&index)], &columns);
    assert_eq!(long.status.code(), Some(1));
    assert!(
        stderr_of(&long).contains("holds more bytes than six columns of 2 rows"),
        "{}",
        stderr_of(&long)
    );
    for tail in [
        vec![],
        vec!["3", "2"],
        vec!["3", "3", word(&index)],
        vec!["+3", "2", word(&index)],
        vec!["3", "2", "--timings"],
        vec!["3", "2", word(&index), "--timings"],
    ] {
        let mut arguments = vec!["memo-index"];
        arguments.extend(&tail);
        let output = run_fed(&arguments, &columns);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
}

/// One configuration's certificates as `witness-rules` reads them, a line a rule with its tokens separated by tabs, taken from the head line of the window file a table build wrote under `outdir`.
fn certificates_of(outdir: &Path, token: &str) -> Vec<String> {
    let windows = std::fs::read_to_string(outdir.join(format!("windows-{token}.tsv")))
        .expect("the build wrote the enumeration");
    let head = windows
        .lines()
        .next()
        .and_then(|line| line.strip_prefix("# ams-windows/3\t"))
        .expect("a head line");
    let head: serde_json::Value = serde_json::from_str(head).expect("the head is JSON");
    head["certificates"]
        .as_array()
        .expect("the head lists its certificates")
        .iter()
        .map(|certificate| {
            let tokens: Vec<&str> = certificate
                .as_array()
                .expect("a certificate is a token list")
                .iter()
                .map(|token| token.as_str().expect("a token is text"))
                .collect();
            tokens.join("\t")
        })
        .collect()
}

/// `witness-rules` reads each configuration's rules from the settlement table a build wrote and its certificates from the path `--certificates=` names, and answers one line a configuration: every rule of the fixture's two tables fires on its certificate. A certificate replaced by another rule's is one failure of its configuration, named by its rule, and leaves the exit status 0. A configuration without its certificates, certificates for a configuration not asked for, and the cache stats are usage errors, and a certificates path that does not open exits 1.
#[test]
fn a_witness_check_answers_each_configurations_rules_and_names_the_ones_that_do_not_fire() {
    let root = scratch("cli-witness");
    let spec = spec_at(&root);
    let outdir = root.join("tables");
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        "--inputs=cli-stamp",
        "--threads=2",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    let mut flags: Vec<String> = Vec::new();
    let mut rules: Vec<usize> = Vec::new();
    for token in CONFIGS {
        let certificates = certificates_of(&outdir, token);
        rules.push(certificates.len());
        let path = root.join(format!("certificates-{token}.tsv"));
        std::fs::write(&path, certificates.join("\n") + "\n").expect("the scratch takes them");
        flags.push(format!("--certificates={token}={}", word(&path)));
    }
    let witnessed = run(&[
        "witness-rules",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        &flags[0],
        &flags[1],
        "--threads=2",
    ]);
    assert_eq!(
        witnessed.status.code(),
        Some(0),
        "{}",
        stderr_of(&witnessed)
    );
    assert!(witnessed.stderr.is_empty(), "{}", stderr_of(&witnessed));
    let expected: String = CONFIGS
        .iter()
        .zip(&rules)
        .map(|(token, rules)| {
            format!(
                "{{\"config\":\"{token}\",\"rules\":{rules},\"witnessed\":{rules},\"guards\":0,\"failures\":[]}}\n"
            )
        })
        .collect();
    assert!(rules.iter().all(|rules| *rules > 0));
    assert_eq!(String::from_utf8_lossy(&witnessed.stdout), expected);

    let timed = run(&[
        "witness-rules",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        &flags[0],
        &flags[1],
        "--timings",
    ]);
    assert_eq!(timed.stdout, witnessed.stdout);
    let phases: Vec<String> = stderr_of(&timed)
        .lines()
        .map(|line| timing_phase(line).to_owned())
        .collect();
    assert_eq!(
        phases,
        [
            "spec_parse",
            "rule_witnesses[default]",
            "rule_witnesses[ss03]",
            "rule_witnesses_total"
        ]
    );

    let mut swapped = certificates_of(&outdir, "ss03");
    let last = swapped.len() - 1;
    let other = (0..last)
        .find(|position| swapped[*position] != swapped[last])
        .expect("two rules of the fixture have different certificates");
    swapped[last] = swapped[other].clone();
    let poisoned = root.join("certificates-poisoned.tsv");
    std::fs::write(&poisoned, swapped.join("\n") + "\n").expect("the scratch takes them");
    let poisoned_flag = format!("--certificates=ss03={}", word(&poisoned));
    let failed = run(&[
        "witness-rules",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        &flags[0],
        &poisoned_flag,
    ]);
    assert_eq!(failed.status.code(), Some(0), "{}", stderr_of(&failed));
    let answers: Vec<serde_json::Value> = String::from_utf8_lossy(&failed.stdout)
        .lines()
        .map(|line| serde_json::from_str(line).expect("an answer is JSON"))
        .collect();
    assert_eq!(answers[0]["failures"].as_array().map(Vec::len), Some(0));
    let failures = answers[1]["failures"].as_array().expect("a failure list");
    assert_eq!(failures.len(), 1, "{failures:?}");
    assert!(
        failures[0].as_str().is_some_and(|failure| failure
            .starts_with(&format!("ss03 rule {last} ("))
            && failure.ends_with("and never this one")),
        "{failures:?}"
    );
    assert_eq!(answers[1]["witnessed"].as_u64(), Some(rules[1] as u64 - 1));

    let absent = format!(
        "--certificates=ss03={}",
        word(&root.join("certificates-absent.tsv"))
    );
    let unread = run(&[
        "witness-rules",
        word(&spec),
        word(&outdir),
        "--configs=default,ss03",
        &flags[0],
        &absent,
    ]);
    assert_eq!(unread.status.code(), Some(1));
    assert!(
        stderr_of(&unread).contains("certificates-absent.tsv"),
        "{}",
        stderr_of(&unread)
    );
    let stray = flags[1].replace("=ss03=", "=ss05=");
    for tail in [
        vec!["--configs=default,ss03", flags[0].as_str()],
        vec!["--configs=default", flags[0].as_str(), flags[1].as_str()],
        vec!["--configs=default,ss03", flags[0].as_str(), stray.as_str()],
        vec![
            "--configs=default,ss03",
            flags[0].as_str(),
            flags[1].as_str(),
            "--cache-stats",
        ],
        vec![
            "--configs=default,ss03",
            flags[0].as_str(),
            flags[1].as_str(),
            "--max-length=2",
        ],
    ] {
        let mut arguments = vec!["witness-rules", word(&spec), word(&outdir)];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
}
