//! Tests of the binary through its command line: arguments in; exit status, stdout, and stderr out.
//!
//! The unit tests call the same code as functions and test the fixpoint and the fan-out there. These tests check behavior that only a process shows: that a table build writes the same bytes at any `--threads`, that a clean build writes nothing to stderr, that `--timings` writes to stderr in the format `cycle_timings.py` parses, and that a usage error exits 2 while a failed run exits 1. The spec is the four-family fixture the unit tests use (`fixtures::mini_dump`), written to disk because the binary takes only a path.

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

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

/// `qsPea`, `qsTea` and `qsMay`, joining at the baseline on both sides, with a ligature of all three and one of its first two. ·Tea·May stands anywhere but after a ·Pea, and ·Pea+·Tea anywhere but before a ·May.
fn three_letter_ligature_spec() -> String {
    let baseline = format!(r#"{{"baseline":{}}}"#, fixtures::row("baseline", &[]));
    let surface = fixtures::surface(&[("entries", &baseline), ("exits", &baseline)]);
    let stances = format!(
        r#"{{"plain":{}}}"#,
        fixtures::stance("plain", &[("surface", &surface)])
    );
    let letter = |name: &str, codepoint: &str| {
        fixtures::rune(name, &[("stances", &stances), ("codepoint", codepoint)])
    };
    let ligature = |name: &str, sequence: &[&str]| {
        fixtures::rune(
            name,
            &[
                ("stances", &stances),
                ("sequence", &fixtures::names(sequence)),
            ],
        )
    };
    let runes = fixtures::map(&[
        ("qsPea", &letter("qsPea", "58960")),
        ("qsTea", &letter("qsTea", "58962")),
        ("qsMay", &letter("qsMay", "58981")),
        ("qsPea_qsTea", &ligature("qsPea_qsTea", &["qsPea", "qsTea"])),
        (
            "qsPea_qsTea_qsMay",
            &ligature("qsPea_qsTea_qsMay", &["qsPea", "qsTea", "qsMay"]),
        ),
    ]);
    fixtures::dump(&runes, &fixtures::four_family_registry())
}

/// A ligature of three letters gets a table that holds every text: each rule has a certificate that fires it, so no window stands where the ligature forms, and the string replay finds a rule for every window of every text, so none is missing where the ligature's letters stand apart.
#[test]
fn a_three_letter_ligatures_table_holds_every_text_and_no_other() {
    let root = scratch("cli-three-letters");
    let spec = root.join("spec.json");
    std::fs::write(&spec, three_letter_ligature_spec()).expect("the scratch directory takes it");
    let tables = root.join("tables");
    let build = run(&[
        "build-tables",
        word(&spec),
        word(&tables),
        "--configs=default",
        "--inputs=stamp",
        "--threads=1",
    ]);
    assert!(build.status.success(), "{}", stderr_of(&build));
    let replay = run(&[
        "replay-strings",
        word(&spec),
        word(&tables),
        "--configs=default",
        "--max-length=6",
    ]);
    assert!(replay.status.success(), "{}", stderr_of(&replay));
    let settlement = std::fs::read_to_string(tables.join("settlement-default.tsv")).expect("built");
    assert!(
        settlement.lines().any(|line| line.starts_with("qsTea\t")),
        "·Tea stands apart before ·May and after itself: {settlement}"
    );
}

/// `derive-spec` writes a dump the parser takes back, holding a copy of `qsMay` for `ss03`, and exits 1 with the derivation's sentence for a spec it refuses.
#[test]
fn a_derived_spec_is_a_dump_and_a_refused_one_says_what_to_write() {
    let root = scratch("cli-derive");
    let spec = spec_at(&root);
    let output = run(&["derive-spec", word(&spec)]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    let derived = String::from_utf8(output.stdout).expect("a dump is text");
    assert!(
        derived.contains(r#""qsMay@ss03":{"name":"qsMay@ss03""#),
        "{derived}"
    );
    let written = root.join("derived.json");
    std::fs::write(&written, &derived).expect("the scratch directory takes it");
    let echo = run(&["spec-echo", word(&written)]);
    assert_eq!(String::from_utf8_lossy(&echo.stdout), derived);

    let gated = root.join("gated.json");
    let text = fixtures::mini_dump().replacen(
        r#""kind":"refuse","when":{"left":null,"right":null,"self_entry":null,"self_exit":null,"word":null,"feature":null}"#,
        r#""kind":"refuse","when":{"left":null,"right":null,"self_entry":null,"self_exit":null,"word":null,"feature":"ss03"}"#,
        1,
    );
    std::fs::write(&gated, text).expect("the scratch directory takes it");
    let refused = run(&["derive-spec", word(&gated)]);
    assert_eq!(refused.status.code(), Some(1));
    assert!(
        stderr_of(&refused)
            .contains("qsTea's `refuse:` is gated on ss03, which changes only qsMay, so it needs"),
        "{}",
        stderr_of(&refused)
    );
    assert_eq!(run(&["derive-spec"]).status.code(), Some(2));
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

/// The case replay echoes each case line before its result, the full trace. The case lines on standard input, for the path `-`, give the same output as the file.
#[test]
fn a_case_replay_writes_each_trace_from_a_file_or_stdin() {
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
    let piped = Command::new(KERNEL)
        .args(["settle-cases", word(&spec), "-"])
        .stdin(std::fs::File::open(&cases).expect("the case file opens"))
        .output()
        .expect("the binary runs on a pipe");
    assert_eq!(piped.status.code(), Some(0), "{}", stderr_of(&piped));
    assert_eq!(
        piped.stdout, traced.stdout,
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

/// The fixture's `default` table built under `root`, and the arguments that walk its rows in its own order.
fn built_default(root: &Path) -> (PathBuf, PathBuf) {
    let (spec, outdir) = (spec_at(root), root.join("tables"));
    let built = run(&[
        "build-tables",
        word(&spec),
        word(&outdir),
        "--configs=default",
        "--inputs=cli-stamp",
    ]);
    assert!(built.status.success(), "{}", stderr_of(&built));
    (spec, outdir)
}

/// The walk of the `default` rows under `outdir` in the order of its own table, whose text is `order`, with these arguments more.
fn walked_in_order(root: &Path, outdir: &Path, order: &str, more: &[&str]) -> Output {
    let (listed, context) = (root.join("order.tsv"), root.join("context.tsv"));
    std::fs::write(&listed, order).expect("the order is writable");
    std::fs::write(&context, "").expect("the context is writable");
    let windows = outdir.join("windows-default.tsv");
    let flags = [
        format!("--table={}", word(&outdir.join("settlement-default.tsv"))),
        format!("--order={}", word(&listed)),
        format!("--order-rules={}", order.lines().count() - 2),
        format!("--context={}", word(&context)),
    ];
    let mut arguments = vec!["replay-emitted", word(&windows), "--config=default"];
    arguments.extend(flags.iter().map(String::as_str));
    arguments.extend(more);
    run(&arguments)
}

/// `table` with its first rule's outcome changed to a cell the fixture does not have.
fn wrong_in_one_rule(table: &str) -> String {
    let mut lines: Vec<String> = table.lines().map(str::to_owned).collect();
    let mut fields: Vec<&str> = lines[2].split('\t').collect();
    fields[6] = "qsPea.wrong";
    lines[2] = fields.join("\t");
    lines.join("\n") + "\n"
}

/// A table at fault exits 3 from both walks, with the disagreement on stderr, and a walk that cannot run exits 1, so the status alone tells the two apart.
#[test]
fn a_finding_has_an_exit_status_of_its_own() {
    let root = scratch("cli-finding");
    let (spec, outdir) = built_default(&root);
    let path = outdir.join("settlement-default.tsv");
    let table = std::fs::read_to_string(&path).expect("the table landed");
    let wrong = wrong_in_one_rule(&table);
    let replay = || {
        run(&[
            "replay-strings",
            word(&spec),
            word(&outdir),
            "--configs=default",
            "--max-length=4",
        ])
    };
    assert_eq!(replay().status.code(), Some(0));
    let walked = walked_in_order(&root, &outdir, &table, &[]);
    assert_eq!(walked.status.code(), Some(0), "{}", stderr_of(&walked));

    let walked = walked_in_order(&root, &outdir, &wrong, &[]);
    assert_eq!(walked.status.code(), Some(3), "{}", stderr_of(&walked));
    assert!(stderr_of(&walked).contains("shipped-order disagreement"));
    std::fs::write(&path, &wrong).expect("the table is writable");
    let replayed = replay();
    assert_eq!(replayed.status.code(), Some(3), "{}", stderr_of(&replayed));
    assert!(stderr_of(&replayed).contains("replay disagreement"));
    assert!(replayed.stdout.is_empty());

    let walked = walked_in_order(&root, &outdir, "no table\n\n", &[]);
    assert_eq!(walked.status.code(), Some(1), "{}", stderr_of(&walked));
    std::fs::remove_file(&path).expect("the table is removable");
    assert_eq!(replay().status.code(), Some(1));
    std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
}

/// A table changed after its build is refused by each of the three checks that is given the build's hash of it, though the walks have nothing in it to disagree with: the change is to a rule's provenance. Without the hash each takes the table as it finds it.
#[test]
fn a_table_that_is_not_the_one_the_caller_hashed_is_refused() {
    let root = scratch("cli-settlement-sha256");
    let (spec, outdir) = built_default(&root);
    let path = outdir.join("settlement-default.tsv");
    let table = std::fs::read_to_string(&path).expect("the table landed");
    let windows = std::fs::read_to_string(outdir.join("windows-default.tsv"))
        .expect("the enumeration landed");
    let head = windows
        .lines()
        .next()
        .and_then(|line| line.split_once('\t'))
        .expect("a head line")
        .1;
    let head: serde_json::Value = serde_json::from_str(head).expect("the head is JSON");
    let certificates: String = head["certificates"]
        .as_array()
        .expect("the head lists them")
        .iter()
        .map(|tokens| {
            let tokens = tokens.as_array().expect("a list of tokens").iter();
            let tokens: Vec<&str> = tokens.filter_map(serde_json::Value::as_str).collect();
            tokens.join("\t") + "\n"
        })
        .collect();
    let listed = root.join("certificates.tsv");
    std::fs::write(&listed, certificates).expect("the certificates are writable");
    let certificates = format!("--certificates=default={}", word(&listed));
    let walks = |more: &[&str]| -> [Output; 3] {
        let checked = |verb: &str, own: &str| {
            let mut arguments = vec![verb, word(&spec), word(&outdir), "--configs=default", own];
            arguments.extend(more);
            run(&arguments)
        };
        [
            checked("replay-strings", "--max-length=3"),
            checked("witness-rules", &certificates),
            walked_in_order(&root, &outdir, &table, more),
        ]
    };
    let digits: String = <sha2::Sha256 as sha2::Digest>::digest(table.as_bytes())
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let hash = format!("--settlement-sha256=default={digits}");
    for output in walks(&[&hash]) {
        assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
    }
    let last = table
        .strip_suffix('\n')
        .expect("a table ends its last line");
    let edited = format!("{last}edited\n");
    assert_ne!(edited, table);
    std::fs::write(&path, &edited).expect("the table is writable");
    for output in walks(&[]) {
        assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
    }
    for output in walks(&[&hash]) {
        assert_eq!(output.status.code(), Some(1), "{}", stderr_of(&output));
        assert!(output.stdout.is_empty());
        let said = stderr_of(&output);
        assert!(
            said.contains("settlement-default.tsv: the file's SHA-256 is"),
            "{said}"
        );
    }
    let other = hash.replace("=default=", "=ss03=");
    for refused in [
        &[other.as_str()][..],
        &[&hash, &other],
        &[&hash, &hash],
        &["--settlement-sha256=default=0123"],
        &["--settlement-sha256=default"],
        &[&hash
            .to_uppercase()
            .replace("--SETTLEMENT-SHA256=DEFAULT", "--settlement-sha256=default")],
    ] {
        for output in walks(refused) {
            assert_eq!(output.status.code(), Some(2), "{refused:?}");
        }
    }
    std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
}

/// `--answer-groups` adds the families a replay was narrowed to and the places they have in its alphabet, and changes nothing else; a walk over every text was narrowed by none.
#[test]
fn a_replay_answers_the_families_it_was_narrowed_to() {
    let root = scratch("cli-replay-groups");
    let (spec, outdir) = built_default(&root);
    let answered = |more: &[&str]| {
        let mut arguments = vec!["replay-strings", word(&spec), word(&outdir)];
        arguments.extend(["--configs=default", "--max-length=2"]);
        arguments.extend(more);
        let output = run(&arguments);
        assert!(output.status.success(), "{}", stderr_of(&output));
        String::from_utf8(output.stdout).expect("the answer is UTF-8")
    };
    for (families, groups) in [
        (&[][..], ""),
        (
            &["--families=qsIt,qsPea"],
            r#"{"families":["qsIt","qsPea"],"positions":[2,5]}"#,
        ),
    ] {
        let plain = answered(families);
        let named = answered(&[families, &["--answer-groups"]].concat());
        let plain = plain.strip_suffix("}\n").expect("one object a line");
        assert_eq!(
            named,
            format!("{plain},\"symbols\":6,\"groups\":[{groups}]}}\n")
        );
    }
    std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
}

/// The replay's cache stats through the binary. `--cache-stats` leaves the answer lines byte for byte as the plain walk prints them. Without `--timings` it writes only `[c]` lines to stderr: for each configuration, the walk's own memo and its side memo, every engine memo with the trace memo's ranking pool empty, an elimination-text size of zero, a unit count of one a symbol of the fixture's six with each unit's release reported under `unit=<k>`, and the resident size after the walk. With `--timings`, a configuration's cache-stats lines come before its `replay[<config>]` phase line. Under a memo ceiling of a third of one unit's share of the walk's window count, one sixth, each release reports the walk memo and the engine's memos under `release=<k>` with the resident size before and after, the walk reports its release count, and no `walk_memo` row exceeds the ceiling.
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

/// The memo ceiling through the binary: a walk that releases its memo before every text reports the same texts and skipped counts as the uncapped walk for every configuration, and settles more windows.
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

/// The kern request `kern-echo` writes back in these tests, over [`fixtures::kern_dump`]: ·It, ·It entered and exiting at the baseline, ·No and ·Tea as minted cells at indexes 0 to 4, the period as a kern glyph at 5, one table per `(config, joins path, beside)` and ·Tea's ss10 copy.
fn kern_request(tables: &[(&str, &Path, &str)]) -> String {
    use ams_kernel::kern_input::fixtures::{cell, payload, request, table};

    let entries: Vec<String> = tables
        .iter()
        .map(|(config, joins, beside)| table(config, word(joins), beside))
        .collect();
    request(
        &payload(&["qsIt", "qsNo", "qsTea"], &["period"]),
        &[
            cell("qsIt", "sole", None, None, "qsIt"),
            cell("qsIt", "sole", Some("baseline"), None, "qsIt.en"),
            cell("qsIt", "sole", None, Some("baseline"), "qsIt.ex"),
            cell("qsNo", "loop", None, None, "qsNo"),
            cell("qsTea", "full", None, None, "qsTea"),
        ],
        &[],
        &entries,
        &[("qsTea.ss10", 4)],
    )
}

/// Writes one join TSV of `config` holding `rows`, each a left label, a right label and a junction.
fn joins_at(root: &Path, config: &str, rows: &[(&str, &str, &str)]) -> PathBuf {
    let path = root.join(format!("joins-{config}.tsv"));
    let mut text = format!("# join table, config {config}\nleft\tright\tjunction\textension\n");
    for (left, right, junction) in rows {
        text.push_str(&format!("{left}\t{right}\t{junction}\t0\n"));
    }
    std::fs::write(&path, text).expect("the scratch takes a join table");
    path
}

/// A head's beside lists with `qsIt` before and `qsTea` after every boundary.
fn kern_beside() -> String {
    let before: &[&str] = &["qsIt"];
    let after: &[&str] = &["qsTea"];
    ams_kernel::kern_input::fixtures::beside([
        Some(before),
        Some(after),
        Some(before),
        Some(after),
        Some(before),
        Some(after),
    ])
}

/// `kern-echo` writes a kern request back from the crate's model byte for byte with one newline, a request that does not parse exits 1 naming its path, and any other argument count is a usage error.
#[test]
fn a_kern_echo_writes_the_request_back_byte_for_byte() {
    let root = scratch("cli-kern-echo");
    let joins = joins_at(&root, "default", &[]);
    let beside = kern_beside();
    let text = kern_request(&[("default", joins.as_path(), beside.as_str())]);
    let path = root.join("request.json");
    std::fs::write(&path, &text).expect("the scratch takes a request");
    let echoed = run(&["kern-echo", word(&path)]);
    assert_eq!(echoed.status.code(), Some(0), "{}", stderr_of(&echoed));
    assert!(echoed.stderr.is_empty(), "{}", stderr_of(&echoed));
    assert_eq!(String::from_utf8_lossy(&echoed.stdout), text + "\n");
    let malformed = root.join("malformed.json");
    std::fs::write(&malformed, "{\"format\":\"ams-kern-request/1\"}")
        .expect("the scratch takes it");
    let failed = run(&["kern-echo", word(&malformed)]);
    assert_eq!(failed.status.code(), Some(1));
    assert!(failed.stdout.is_empty());
    assert!(
        stderr_of(&failed).contains("malformed.json") && stderr_of(&failed).contains("missing"),
        "{}",
        stderr_of(&failed)
    );
    for arguments in [
        vec!["kern-echo"],
        vec!["kern-echo", word(&path), word(&path)],
    ] {
        assert_eq!(run(&arguments).status.code(), Some(2), "{arguments:?}");
    }
}

/// The kern request `resolve-kern` reads in these tests, over [`fixtures::kern_dump`]: ·It, ·It entered and exiting at the baseline, ·No and ·Tea as minted cells at indexes 0 to 4 and `extra` minted after them, the period as a kern glyph after the minted cells, one table per `(config, joins path, beside)` and ·Tea's ss10 copy, with ·It's block holding `records`.
fn resolved_request(
    records: &[String],
    extra: &[String],
    tables: &[(&str, &Path, &str)],
) -> String {
    use ams_kernel::kern_input::fixtures::{cell, request, table};
    use ams_kernel::kern_records::fixtures::payload;

    let entries: Vec<String> = tables
        .iter()
        .map(|(config, joins, beside)| table(config, word(joins), beside))
        .collect();
    let mut cells = vec![
        cell("qsIt", "sole", None, None, "qsIt"),
        cell("qsIt", "sole", Some("baseline"), None, "qsIt.en"),
        cell("qsIt", "sole", None, Some("baseline"), "qsIt.ex"),
        cell("qsNo", "loop", None, None, "qsNo"),
        cell("qsTea", "full", None, None, "qsTea"),
    ];
    cells.extend_from_slice(extra);
    request(
        &payload(
            false,
            &[
                ("qsIt", records, "{}"),
                ("qsNo", &[], "{}"),
                ("qsTea", &[], "{}"),
            ],
            &[("period", &[])],
            &[],
        ),
        &cells,
        &[],
        &entries,
        &[("qsTea.ss10", 4)],
    )
}

/// `resolve-kern` answers one line holding the configurations and breaks, and then the sides, each cell's sides and the facing pairs, a pair's deciders as record positions. Records that do not resolve answer `{"configs","issues"}` and a failed invariant `{"internal"}`, each with exit 0. The request reads alike from standard input, and `--timings` writes five phases and leaves the answer alone.
#[test]
fn a_kern_resolution_answers_its_breaks_sides_and_pairs() {
    use ams_kernel::kern_records::fixtures::{BARE, record};

    let root = scratch("cli-resolve-kern");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let joins = joins_at(&root, "default", &[("qsIt", "qsTea", "break")]);
    let beside = kern_beside();
    let tables = [("default", joins.as_path(), beside.as_str())];
    let request = root.join("request.json");
    let kerned = [record(
        "qsIt",
        r#""family":["qsTea"]"#,
        -1,
        BARE,
        Some("kern[0]"),
    )];
    std::fs::write(&request, resolved_request(&kerned, &[], &tables))
        .expect("the scratch takes a request");
    let resolved = run(&["resolve-kern", word(&spec), word(&request)]);
    assert_eq!(resolved.status.code(), Some(0), "{}", stderr_of(&resolved));
    assert!(resolved.stderr.is_empty(), "{}", stderr_of(&resolved));
    let line = String::from_utf8_lossy(&resolved.stdout).into_owned();
    assert!(line.ends_with('\n') && line.lines().count() == 1, "{line}");
    let answer: serde_json::Value = serde_json::from_str(&line).expect("the answer is JSON");
    let keys: Vec<&str> = answer
        .as_object()
        .expect("an object")
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        keys,
        [
            "configs",
            "sets",
            "breaks",
            "sides",
            "leading",
            "following",
            "pairs"
        ]
    );
    let pairs = answer["pairs"].as_array().expect("a list of pairs");
    let kerned_pair = pairs
        .iter()
        .find(|pair| pair[2] == -1)
        .expect("·It before ·Tea is kerned");
    assert_eq!(kerned_pair[3], serde_json::json!([[0, false]]));
    let side = |index: &serde_json::Value| {
        answer["sides"][usize::try_from(index.as_u64().expect("a side index")).expect("small")]
            .clone()
    };
    assert_eq!(
        side(&kerned_pair[0]),
        serde_json::json!(["qsIt", "leading", null, null, null, false])
    );
    assert_eq!(
        side(&kerned_pair[1]),
        serde_json::json!(["qsTea", "following", null, null, null, false])
    );
    assert_eq!(answer["leading"][0], serde_json::json!([0, kerned_pair[0]]));

    let piped = Command::new(KERNEL)
        .args(["resolve-kern", word(&spec), "-"])
        .stdin(std::fs::File::open(&request).expect("the request opens"))
        .output()
        .expect("the binary runs on a pipe");
    assert_eq!(piped.status.code(), Some(0), "{}", stderr_of(&piped));
    assert_eq!(
        piped.stdout, resolved.stdout,
        "stdin and the file read alike"
    );
    let timed = run(&["resolve-kern", word(&spec), word(&request), "--timings"]);
    assert_eq!(timed.stdout, resolved.stdout);
    let phases: Vec<String> = stderr_of(&timed)
        .lines()
        .map(|line| timing_phase(line).to_owned())
        .collect();
    assert_eq!(
        phases,
        [
            "spec_parse",
            "kern_request",
            "kern_breaks",
            "kern_resolve",
            "resolve_kern_total"
        ]
    );

    let stale = [record(
        "qsIt",
        r#""family":["qsNo"]"#,
        -1,
        BARE,
        Some("kern[0]"),
    )];
    std::fs::write(&request, resolved_request(&stale, &[], &tables))
        .expect("the scratch takes a request");
    let unmatched = run(&["resolve-kern", word(&spec), word(&request)]);
    assert_eq!(
        unmatched.status.code(),
        Some(0),
        "{}",
        stderr_of(&unmatched)
    );
    let answer: serde_json::Value =
        serde_json::from_slice(&unmatched.stdout).expect("the answer is JSON");
    assert_eq!(
        answer,
        serde_json::json!({
            "configs": ["default", "ss10", "ss12"],
            "issues": [[
                "E-KERN-UNMATCHED",
                "glyph_data/runes/qsIt.yaml:kern[0] {right: {family: qsNo}, by: -1} matches no break in any configuration: every pair it names joins, or the two never meet; remove it or correct what it names"
            ]]
        })
    );

    let broken = joins_at(&root, "default", &[("qsIt.ex", "qsNo", "break")]);
    std::fs::write(
        &request,
        resolved_request(&kerned, &[], &[("default", broken.as_path(), "null")]),
    )
    .expect("the scratch takes a request");
    let failed = run(&["resolve-kern", word(&spec), word(&request)]);
    assert_eq!(failed.status.code(), Some(0), "{}", stderr_of(&failed));
    let answer: serde_json::Value =
        serde_json::from_slice(&failed.stdout).expect("the answer is JSON");
    assert_eq!(
        answer["internal"].as_str(),
        Some(
            "default join row qsIt.ex\tqsNo\tbreak: a row is a break exactly when its left cell has no live exit and its right cell has no live entry"
        )
    );
}

/// The breaks `resolve-kern` answers over two tables, one with a head and one handed alone: the configurations, the tables' and then the overlays' (`ss10` and `ss12`, sorted); each distinct configuration list once, the empty list first; and each break as its two cells and the list of its configurations. The join row's break comes first and holds both tables, the ZWNJ's breaks follow, then the overlay's and the period's.
#[test]
fn a_kern_resolution_answers_the_breaks_of_its_join_tables() {
    let root = scratch("cli-resolve-kern-two-tables");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let default = joins_at(&root, "default", &[("qsIt", "qsTea", "break")]);
    let ss03 = joins_at(&root, "ss03", &[("qsIt", "qsTea", "break")]);
    let beside = kern_beside();
    let request = root.join("request.json");
    std::fs::write(
        &request,
        resolved_request(
            &[],
            &[],
            &[
                ("default", default.as_path(), beside.as_str()),
                ("ss03", ss03.as_path(), "null"),
            ],
        ),
    )
    .expect("the scratch takes a request");
    let resolved = run(&["resolve-kern", word(&spec), word(&request)]);
    assert_eq!(resolved.status.code(), Some(0), "{}", stderr_of(&resolved));
    assert!(resolved.stderr.is_empty(), "{}", stderr_of(&resolved));
    let answer: serde_json::Value =
        serde_json::from_slice(&resolved.stdout).expect("the answer is JSON");
    assert_eq!(
        answer["configs"],
        serde_json::json!(["default", "ss03", "ss10", "ss12"])
    );
    let sets = answer["sets"]
        .as_array()
        .expect("a list of configuration lists");
    assert_eq!(sets[0], serde_json::json!([]));
    let breaks = answer["breaks"].as_array().expect("a list of breaks");
    assert_eq!(breaks[0], serde_json::json!([0, 4, 1]));
    assert_eq!(
        sets[1],
        serde_json::json!([0, 1]),
        "the row breaks in both tables"
    );
    assert!(
        breaks
            .iter()
            .all(|row| row.as_array().is_some_and(|row| row.len() == 3)),
        "each break is its two cells and its configurations: {breaks:?}"
    );
    let ss10 = serde_json::json!(2);
    assert!(
        breaks.iter().any(|row| row[0] == 4
            && row[1] == 4
            && row[2].as_u64().is_some_and(|list| sets[list as usize]
                .as_array()
                .is_some_and(|configs| configs.contains(&ss10)))),
        "·Tea's copy meets itself under the overlay: {breaks:?}"
    );
    assert!(
        breaks.iter().any(|row| row[0] == 0 && row[1] == 5),
        "·It meets the period before the run edge: {breaks:?}"
    );
}

/// A `resolve-kern` command line without its two positionals, with `-` for the spec, or with a flag it does not take is a usage error (exit 2). A spec, a request or a join table that does not open, a request that does not parse, a join table that is not one, a join table of another configuration than its entry names, and a request whose cell names a height the registry does not declare, which no label can spell, each exit 1 with a message naming the file, and write no answer.
#[test]
fn a_kern_resolution_refuses_a_malformed_command_line_and_fails_on_malformed_input() {
    use ams_kernel::kern_input::fixtures::cell;

    let root = scratch("cli-resolve-kern-usage");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let joins = joins_at(&root, "default", &[]);
    let request = root.join("request.json");
    std::fs::write(
        &request,
        resolved_request(&[], &[], &[("default", joins.as_path(), "null")]),
    )
    .expect("the scratch takes a request");
    let fine = run(&["resolve-kern", word(&spec), word(&request)]);
    assert_eq!(fine.status.code(), Some(0), "{}", stderr_of(&fine));
    for tail in [
        vec![word(&spec)],
        vec![word(&spec), word(&request), word(&request)],
        vec!["-", word(&request)],
        vec![word(&spec), word(&request), "--cache-stats"],
        vec![word(&spec), word(&request), "--candidacy-prospect"],
        vec![word(&spec), word(&request), "--follower-prefer-slots-off"],
        vec![word(&spec), word(&request), "--deep-classes-off"],
        vec![word(&spec), word(&request), "--config=default"],
        vec![word(&spec), word(&request), "--configs=default"],
        vec![word(&spec), word(&request), "--threads=2"],
    ] {
        let mut arguments = vec!["resolve-kern"];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
    let failed = |spec: &Path, request: &Path, named: &str| {
        let output = run(&["resolve-kern", word(spec), word(request)]);
        assert_eq!(output.status.code(), Some(1), "{}", stderr_of(&output));
        assert!(output.stdout.is_empty());
        assert!(
            stderr_of(&output).contains(named),
            "{named}: {}",
            stderr_of(&output)
        );
    };
    failed(&root.join("absent-spec.json"), &request, "absent-spec.json");
    failed(
        &spec,
        &root.join("absent-request.json"),
        "absent-request.json",
    );
    let malformed = root.join("malformed.json");
    std::fs::write(&malformed, "{}").expect("the scratch takes it");
    failed(&spec, &malformed, "format marker is absent");
    let unopened = root.join("unopened.json");
    std::fs::write(
        &unopened,
        resolved_request(
            &[],
            &[],
            &[("default", root.join("absent-joins.tsv").as_path(), "null")],
        ),
    )
    .expect("the scratch takes it");
    failed(&spec, &unopened, "absent-joins.tsv");
    let broken = root.join("broken.tsv");
    std::fs::write(&broken, "# join table, config default\nleft\tright\n")
        .expect("the scratch takes it");
    let unread = root.join("unread.json");
    std::fs::write(
        &unread,
        resolved_request(&[], &[], &[("default", broken.as_path(), "null")]),
    )
    .expect("the scratch takes it");
    failed(&spec, &unread, "broken.tsv: not a join table");
    let other = joins_at(&root, "ss03", &[]);
    let mismatched = root.join("mismatched.json");
    std::fs::write(
        &mismatched,
        resolved_request(&[], &[], &[("default", other.as_path(), "null")]),
    )
    .expect("the scratch takes it");
    failed(
        &spec,
        &mismatched,
        "the join table is ss03's, where the request names it default's",
    );
    let undeclared = root.join("undeclared.json");
    std::fs::write(
        &undeclared,
        resolved_request(
            &[],
            &[cell("qsNo", "loop", Some("top"), None, "qsNo.top")],
            &[("default", joins.as_path(), "null")],
        ),
    )
    .expect("the scratch takes it");
    failed(
        &spec,
        &undeclared,
        "undeclared.json: the cell qsNo.loop names the height top, which the registry does not declare",
    );
    let inventoried = root.join("inventoried.json");
    std::fs::write(
        &inventoried,
        inventory_request(&[], &[("default", joins.as_path(), "null")], &[]),
    )
    .expect("the scratch takes it");
    failed(
        &spec,
        &inventoried,
        "inventoried.json: the request carries an inventory section, which resolve-kern does not read",
    );
}

/// [`resolved_request`] with an inventory section over the Manual's `words`, the period typed with U+002E and the stamp `tables-1`, `manual-1`.
fn inventory_request(
    records: &[String],
    tables: &[(&str, &Path, &str)],
    words: &[&[u32]],
) -> String {
    use ams_kernel::kern_input::fixtures::inventory;

    let request = resolved_request(records, &[], tables);
    let section = inventory(words, &[("period", 0x2E)], ("tables-1", "manual-1"));
    let opened = request
        .strip_suffix(",\"inventory\":null}")
        .expect("a resolution's request ends in its empty inventory section");
    format!("{opened},\"inventory\":{section}}}")
}

/// A canned-answer document over `answers`, each `(text, slots)` answered under every configuration, slots as JSON.
fn canned(unlisted: &str, answers: &[(&[u32], &str)]) -> String {
    let entries: Vec<String> = answers
        .iter()
        .map(|(text, slots)| {
            let points: Vec<String> = text.iter().map(u32::to_string).collect();
            format!("[null,[{}],{slots}]", points.join(","))
        })
        .collect();
    format!(
        r#"{{"format":"ams-settle-answers/1","unlisted":"{unlisted}","answers":[{}]}}"#,
        entries.join(",")
    )
}

/// The summary line and the document of a `kern-inventory` answer.
fn inventory_answer(stdout: &[u8]) -> (serde_json::Value, serde_json::Value, String) {
    let text = String::from_utf8(stdout.to_vec()).expect("the answer is UTF-8");
    let (summary, document) = text
        .split_once('\n')
        .expect("a summary line and the document");
    assert!(
        document.ends_with('\n') && document.lines().count() == 1,
        "{document}"
    );
    (
        serde_json::from_str(summary).expect("the summary is JSON"),
        serde_json::from_str(document).expect("the document is JSON"),
        document.to_owned(),
    )
}

/// `kern-inventory` answers a summary line and then the document, one line with its newline. From canned answers, ·It·Tea, settling to its two letters' cells, witnesses ·It before ·Tea, the period meets ·Tea under the overlay, and every pair with no text is bare. The kernel's own walks settle ·It·Tea the same way; the request reads alike from standard input; `--timings` writes the run's phases and leaves the answer alone; and `--cache-stats` writes each walk's lines.
#[test]
fn a_kern_inventory_answers_a_summary_and_the_document() {
    let root = scratch("cli-kern-inventory");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let joins = joins_at(&root, "default", &[("qsIt", "qsTea", "break")]);
    let beside = kern_beside();
    let tables = [("default", joins.as_path(), beside.as_str())];
    let request = root.join("request.json");
    std::fs::write(
        &request,
        inventory_request(&[], &tables, &[&[0xE670, 0xE652]]),
    )
    .expect("the scratch takes a request");
    let answers = root.join("answers.json");
    std::fs::write(
        &answers,
        canned(
            "refused",
            &[(
                &[0xE670, 0xE652],
                r#"[["qsIt","sole",null,null,[]],["qsTea","full",null,null,[]]]"#,
            )],
        ),
    )
    .expect("the scratch takes the answers");
    let answer_flag = format!("--settle-answers={}", word(&answers));
    let built = run(&["kern-inventory", word(&spec), word(&request), &answer_flag]);
    assert_eq!(built.status.code(), Some(0), "{}", stderr_of(&built));
    assert!(built.stderr.is_empty(), "{}", stderr_of(&built));
    let (summary, document, text) = inventory_answer(&built.stdout);
    let pairs = document["pairs"].as_array().expect("pairs").len();
    assert_eq!(summary["pairs"], serde_json::json!(pairs));
    assert_eq!(
        summary["texts"],
        document["texts"].as_array().expect("texts").len()
    );
    let sources = summary["sources"].as_object().expect("sources");
    assert_eq!(sources["manual"], 1, "{summary}");
    assert!(
        sources.contains_key("bare") && sources.contains_key("ss10"),
        "{summary}"
    );
    assert_eq!(document["format"], "ams-kern-inventory/1");
    assert_eq!(
        document["stamp"],
        serde_json::json!({"tables": "tables-1", "manual": "manual-1"})
    );
    assert_eq!(
        document["configs"],
        serde_json::json!(["default", "ss10", "ss12"])
    );
    let runes: Vec<&str> = document["runes"]
        .as_array()
        .expect("runes")
        .iter()
        .map(|rune| rune["label"].as_str().expect("a label"))
        .collect();
    assert_eq!(runes, ["·Tea", "·No", "·It", "."]);
    assert!(
        text.contains("\"label\":\"·Tea\""),
        "non-ASCII is written as itself"
    );
    assert_eq!(document["texts"][0]["notation"], "·It | ·Tea");

    let piped = Command::new(KERNEL)
        .args(["kern-inventory", word(&spec), "-", &answer_flag])
        .stdin(std::fs::File::open(&request).expect("the request opens"))
        .output()
        .expect("the binary runs on a pipe");
    assert_eq!(piped.status.code(), Some(0), "{}", stderr_of(&piped));
    assert_eq!(piped.stdout, built.stdout, "stdin and the file read alike");

    let walked = run(&["kern-inventory", word(&spec), word(&request)]);
    assert_eq!(walked.status.code(), Some(0), "{}", stderr_of(&walked));
    let (walked_summary, walked_document, _) = inventory_answer(&walked.stdout);
    assert_eq!(walked_document["texts"][0], document["texts"][0]);
    assert!(walked_summary["settled"].as_u64().expect("a count") > 1);

    let timed = run(&[
        "kern-inventory",
        word(&spec),
        word(&request),
        &answer_flag,
        "--timings",
    ]);
    assert_eq!(timed.stdout, built.stdout);
    let phases: Vec<String> = stderr_of(&timed)
        .lines()
        .map(|line| timing_phase(line).to_owned())
        .collect();
    assert_eq!(
        phases,
        [
            "spec_parse",
            "kern_request",
            "kern_breaks",
            "kern_resolve",
            "inventory_settle",
            "inventory_ladder",
            "inventory_document",
            "kern_inventory_total"
        ]
    );
    let stats = run(&[
        "kern-inventory",
        word(&spec),
        word(&request),
        "--cache-stats",
    ]);
    assert_eq!(stats.stdout, walked.stdout);
    assert!(
        stderr_of(&stats)
            .lines()
            .any(|line| line.starts_with("[c] default walk_memo ")),
        "{}",
        stderr_of(&stats)
    );
}

/// What `kern_inventory.KernInventoryError` carries is answered as `{"inventory_error":…}`, a break no facing pair holds here; a resolution that does not resolve answers `resolve-kern`'s `{"configs","issues"}`, and a failed invariant its `{"internal"}`; each with exit 0.
#[test]
fn a_kern_inventory_answers_a_refusal_and_resolve_kern_s_error_answers() {
    use ams_kernel::kern_records::fixtures::{BARE, record};

    let root = scratch("cli-kern-inventory-errors");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let joins = joins_at(&root, "default", &[("qsIt", "qsTea", "break")]);
    let beside = kern_beside();
    let tables = [("default", joins.as_path(), beside.as_str())];
    let request = root.join("request.json");
    std::fs::write(
        &request,
        inventory_request(&[], &tables, &[&[0xE666, 0xE652]]),
    )
    .expect("the scratch takes a request");
    let answers = root.join("answers.json");
    std::fs::write(
        &answers,
        canned(
            "refused",
            &[(
                &[0xE666, 0xE652],
                r#"[["qsNo","loop",null,null,[]],["qsTea","full",null,null,[]]]"#,
            )],
        ),
    )
    .expect("the scratch takes the answers");
    let answer_flag = format!("--settle-answers={}", word(&answers));
    let answered = |request: &Path| {
        let output = run(&["kern-inventory", word(&spec), word(request), &answer_flag]);
        assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
        let line = String::from_utf8_lossy(&output.stdout).into_owned();
        assert!(line.ends_with('\n') && line.lines().count() == 1, "{line}");
        serde_json::from_str::<serde_json::Value>(&line).expect("the answer is JSON")
    };
    assert_eq!(
        answered(&request),
        serde_json::json!({"inventory_error": "E666:E652 breaks between qsNo.loop and qsTea.full under default, which no facing pair holds"})
    );
    let stale = [record(
        "qsIt",
        r#""family":["qsNo"]"#,
        -1,
        BARE,
        Some("kern[0]"),
    )];
    std::fs::write(&request, inventory_request(&stale, &tables, &[]))
        .expect("the scratch takes it");
    let unmatched = answered(&request);
    assert_eq!(unmatched["issues"][0][0], "E-KERN-UNMATCHED", "{unmatched}");
    let broken = joins_at(&root, "default", &[("qsIt.ex", "qsNo", "break")]);
    std::fs::write(
        &request,
        inventory_request(&[], &[("default", broken.as_path(), "null")], &[]),
    )
    .expect("the scratch takes it");
    assert!(
        answered(&request)["internal"]
            .as_str()
            .is_some_and(|message| message.contains("a row is a break exactly when")),
    );
}

/// A `kern-inventory` command line without its two positionals, with `-` for the spec or the answers, or with a flag it does not take is a usage error (exit 2). A request with no inventory section, canned answers that do not open or parse, and a text the canned answers lack when their `unlisted` is `error` exit 1 with a message naming the file, and write no answer.
#[test]
fn a_kern_inventory_refuses_a_malformed_command_line_and_fails_on_malformed_input() {
    let root = scratch("cli-kern-inventory-usage");
    let spec = root.join("spec.json");
    std::fs::write(&spec, fixtures::kern_dump(true)).expect("the scratch takes a spec");
    let joins = joins_at(&root, "default", &[("qsIt", "qsTea", "break")]);
    let request = root.join("request.json");
    std::fs::write(
        &request,
        inventory_request(&[], &[("default", joins.as_path(), "null")], &[]),
    )
    .expect("the scratch takes a request");
    let answers = root.join("answers.json");
    std::fs::write(&answers, canned("refused", &[])).expect("the scratch takes the answers");
    let answer_flag = format!("--settle-answers={}", word(&answers));
    let fine = run(&["kern-inventory", word(&spec), word(&request), &answer_flag]);
    assert_eq!(fine.status.code(), Some(0), "{}", stderr_of(&fine));
    for tail in [
        vec![word(&spec)],
        vec![word(&spec), word(&request), word(&request)],
        vec!["-", word(&request)],
        vec![word(&spec), word(&request), "--settle-answers=-"],
        vec![word(&spec), word(&request), "--settle-answers="],
        vec![word(&spec), word(&request), "--deep-classes-off"],
        vec![word(&spec), word(&request), "--config=default"],
        vec![word(&spec), word(&request), "--configs=default"],
        vec![word(&spec), word(&request), "--threads=2"],
    ] {
        let mut arguments = vec!["kern-inventory"];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
    let failed = |request: &Path, flag: &str, named: &str| {
        let output = run(&["kern-inventory", word(&spec), word(request), flag]);
        assert_eq!(output.status.code(), Some(1), "{}", stderr_of(&output));
        assert!(output.stdout.is_empty());
        assert!(
            stderr_of(&output).contains(named),
            "{named}: {}",
            stderr_of(&output)
        );
    };
    let plain = root.join("plain.json");
    std::fs::write(
        &plain,
        resolved_request(&[], &[], &[("default", joins.as_path(), "null")]),
    )
    .expect("the scratch takes it");
    failed(
        &plain,
        &answer_flag,
        "plain.json: the request carries no inventory section",
    );
    failed(
        &request,
        &format!("--settle-answers={}", word(&root.join("absent.json"))),
        "absent.json",
    );
    let malformed = root.join("malformed.json");
    std::fs::write(&malformed, "{\"format\":\"ams-settle-answers/1\"}")
        .expect("the scratch takes it");
    failed(
        &request,
        &format!("--settle-answers={}", word(&malformed)),
        "malformed.json",
    );
    let strict = root.join("strict.json");
    std::fs::write(&strict, canned("error", &[])).expect("the scratch takes it");
    failed(
        &request,
        &format!("--settle-answers={}", word(&strict)),
        "strict.json: the canned answers hold no answer for the text",
    );
}

/// The ligature outgoing fixture (`fixtures::outgoing_dump`) written under `root`: `qsTea.hook` exits at the baseline, and the ligature's `joined` and `wide` stances do too, with the ligature policy `ligature_policy`.
fn outgoing_spec(root: &Path, name: &str, ligature_policy: &str) -> PathBuf {
    let baseline = fixtures::map(&[("baseline", &fixtures::row("baseline", &[]))]);
    let stance = |name: &str| {
        fixtures::stance(
            name,
            &[("surface", &fixtures::surface(&[("exits", &baseline)]))],
        )
    };
    let stances = fixtures::map(&[("joined", &stance("joined")), ("wide", &stance("wide"))]);
    let path = root.join(name);
    std::fs::write(
        &path,
        fixtures::outgoing_dump(
            &[("exits", &baseline)],
            &fixtures::policy(&[]),
            &stances,
            ligature_policy,
        ),
    )
    .expect("the scratch takes a spec");
    path
}

/// A ligature outgoing request over `configs` mapping each of the ligature's `stances` to `qsTea`'s first stance.
fn outgoing_request(configs: &[&str], stances: &[&str]) -> String {
    let mappings: Vec<String> = stances
        .iter()
        .map(|stance| {
            format!(
                r#"{{"ligature":"qsPea_qsTea","stance":"{stance}","source":null,"exceptions":[],"replacements":{{}}}}"#
            )
        })
        .collect();
    format!(
        r#"{{"format":"ams-outgoing-request/1","configs":{},"mappings":[{}]}}"#,
        fixtures::names(configs),
        mappings.join(",")
    )
}

/// A refusal of the baseline exit before `qsMay`, under `ss03` alone when `gated`.
fn baseline_refusal(stance: &str, gated: bool) -> String {
    let right = fixtures::condition(&[("family", &fixtures::names(&["qsMay"]))]);
    let feature = if gated { "\"ss03\"" } else { "null" };
    fixtures::record(&[
        ("kind", "\"refuse\""),
        ("stance", &fixtures::quote(stance)),
        ("exit", "\"baseline\""),
        (
            "when",
            &fixtures::when(&[("right", &right), ("feature", feature)]),
        ),
    ])
}

/// A clean check answers the mappings it checked and the windows it settled, the same at one thread and at more threads than it has units, with the request in a file or on standard input, and writes nothing to stderr.
#[test]
fn a_ligature_outgoing_check_answers_its_counts_the_same_at_any_width() {
    let root = scratch("cli-outgoing-clean");
    let spec = outgoing_spec(&root, "spec.json", &fixtures::policy(&[]));
    let request = root.join("request.json");
    let text = outgoing_request(&["default", "ss03"], &["joined", "wide"]);
    std::fs::write(&request, &text).expect("the scratch takes a request");
    for threads in ["--threads=1", "--threads=8"] {
        let output = run(&["ligature-outgoing", word(&spec), word(&request), threads]);
        assert!(output.status.success(), "{}", stderr_of(&output));
        assert_eq!(
            String::from_utf8_lossy(&output.stdout),
            "{\"mappings\":2,\"windows\":1296}\n",
            "two mappings under two configurations, 81 windows after four lefts each"
        );
        assert!(output.stderr.is_empty(), "{}", stderr_of(&output));
    }
    let mut child = Command::new(KERNEL)
        .args(["ligature-outgoing", word(&spec), "-"])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()
        .expect("the binary runs");
    std::io::Write::write_all(
        &mut child.stdin.take().expect("a pipe to the child"),
        text.as_bytes(),
    )
    .expect("the request goes in");
    let piped = child.wait_with_output().expect("the binary answers");
    assert_eq!(
        String::from_utf8_lossy(&piped.stdout),
        "{\"mappings\":2,\"windows\":1296}\n"
    );
}

/// A check answers the first mismatch in its order, mapping by mapping and then configuration by configuration, whatever the width, and the first refusal outside `E-UNREACHABLE` with where it fell, the projection that refused and the engine's bucket and message, which names the two records, with exit status 0 for both.
#[test]
fn a_ligature_outgoing_check_answers_its_first_mismatch_and_its_first_refusal() {
    let root = scratch("cli-outgoing-failing");
    let lost = fixtures::policy(&[(
        "refuse",
        &fixtures::seq(&[
            &baseline_refusal("joined", true),
            &baseline_refusal("wide", false),
        ]),
    )]);
    let spec = outgoing_spec(&root, "lost.json", &lost);
    let request = root.join("request.json");
    std::fs::write(
        &request,
        outgoing_request(&["default", "ss03"], &["joined", "wide"]),
    )
    .expect("the scratch takes a request");
    for threads in ["--threads=1", "--threads=4"] {
        let output = run(&["ligature-outgoing", word(&spec), word(&request), threads]);
        assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
        assert_eq!(
            String::from_utf8_lossy(&output.stdout),
            "{\"mismatch\":{\"ligature\":\"qsPea_qsTea\",\"stance\":\"joined\",\"source\":\"qsTea\",\"source_stance\":\"hook\",\"config\":\"ss03\",\"left\":\"edge\",\"right\":[\"qsMay\",\"qsPea\",\"edge\",\"edge\"],\"expected\":\"baseline\",\"actual\":null}}\n",
            "the joined stance's ss03 failure comes before the wide stance's default one"
        );
    }
    let right = fixtures::condition(&[("family", &fixtures::names(&["qsMay"]))]);
    let prefer = |cell: &str, over: &str, position: usize| {
        fixtures::record(&[
            ("kind", "\"prefer\""),
            ("stance", "\"wide\""),
            ("cell", &format!("{{\"exit\":\"{cell}\"}}")),
            ("over", &format!("{{\"exit\":\"{over}\"}}")),
            ("mode", "\"absolute\""),
            (
                "when",
                &fixtures::when(&[("right", &right), ("feature", "\"ss03\"")]),
            ),
            (
                "provenance",
                &fixtures::names(&["qsPea_qsTea.yaml", &format!("policy.prefer[{position}]")]),
            ),
        ])
    };
    let conflicting = fixtures::policy(&[(
        "prefer",
        &fixtures::seq(&[
            &prefer("none", "baseline", 0),
            &prefer("baseline", "none", 1),
        ]),
    )]);
    let spec = outgoing_spec(&root, "ambiguous.json", &conflicting);
    for threads in ["--threads=1", "--threads=4"] {
        let output = run(&["ligature-outgoing", word(&spec), word(&request), threads]);
        assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
        assert_eq!(
            String::from_utf8_lossy(&output.stdout),
            "{\"refusal\":{\"ligature\":\"qsPea_qsTea\",\"stance\":\"wide\",\"source\":\"qsTea\",\"source_stance\":\"hook\",\"config\":\"ss03\",\"left\":\"edge\",\"right\":[\"qsMay\",\"qsPea\",\"edge\",\"edge\"],\"projection\":\"actual\",\"bucket\":\"E-AMBIGUOUS\",\"message\":\"E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsPea_qsTea.yaml:policy.prefer[0] vs qsPea_qsTea.yaml:policy.prefer[1]; example window: qsPea_qsTea qsMay qsPea; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one\"}}\n",
            "the wide stance's ss03 unit, the last of the four, refuses the ligature as authored"
        );
    }
}

/// With `--settle-answers=` the check reads each window's case result from the canned answers instead of settling it, and answers a canned refusal where it fell: the first window, after the edge, under the actual projection.
#[test]
fn a_ligature_outgoing_check_reads_canned_answers() {
    let root = scratch("cli-outgoing-canned");
    let spec = outgoing_spec(&root, "spec.json", &fixtures::policy(&[]));
    let request = root.join("request.json");
    std::fs::write(&request, outgoing_request(&["default"], &["joined"]))
        .expect("the scratch takes a request");
    let refused = r#""{\"raise\":\"E-INCOMPARABLE\",\"message\":\"canned\"}""#;
    let answers = root.join("answers.json");
    std::fs::write(
        &answers,
        format!(
            r#"{{"format":"ams-outgoing-answers/1","answers":[[[[{}],null]]]}}"#,
            vec![refused; 81 * 4].join(",")
        ),
    )
    .expect("the scratch takes the answers");
    let output = run(&[
        "ligature-outgoing",
        word(&spec),
        word(&request),
        &format!("--settle-answers={}", word(&answers)),
    ]);
    assert_eq!(output.status.code(), Some(0), "{}", stderr_of(&output));
    assert_eq!(
        String::from_utf8_lossy(&output.stdout),
        "{\"refusal\":{\"ligature\":\"qsPea_qsTea\",\"stance\":\"joined\",\"source\":\"qsTea\",\"source_stance\":\"hook\",\"config\":\"default\",\"left\":\"edge\",\"right\":[\"qsPea\",\"qsPea\",\"edge\",\"edge\"],\"projection\":\"actual\",\"bucket\":\"E-INCOMPARABLE\",\"message\":\"canned\"}}\n"
    );
}

/// `--timings` writes the check's phases to stderr in the format `cycle_timings.py` parses, and leaves the answer alone.
#[test]
fn a_timed_ligature_outgoing_check_names_its_phases() {
    let root = scratch("cli-outgoing-timed");
    let spec = outgoing_spec(&root, "spec.json", &fixtures::policy(&[]));
    let request = root.join("request.json");
    std::fs::write(&request, outgoing_request(&["default"], &["joined"]))
        .expect("the scratch takes a request");
    let output = run(&[
        "ligature-outgoing",
        word(&spec),
        word(&request),
        "--timings",
    ]);
    assert!(output.status.success(), "{}", stderr_of(&output));
    assert_eq!(
        String::from_utf8_lossy(&output.stdout),
        "{\"mappings\":1,\"windows\":324}\n"
    );
    let phases: Vec<String> = stderr_of(&output)
        .lines()
        .map(|line| timing_phase(line).to_owned())
        .collect();
    assert_eq!(
        phases,
        [
            "spec_parse",
            "outgoing_request",
            "outgoing_check",
            "ligature_outgoing_total"
        ]
    );
}

/// A usage mistake exits 2: a missing or extra positional, `-` for the spec or the canned answers, an empty `--settle-answers=`, `--cache-stats`, a zero `--threads=`, and the flags of other subcommands. A request that does not parse or does not resolve, a configuration token out of `--configs=` form, canned answers that cannot be read or lack an answer the check reads exit 1, naming what failed, with nothing on stdout.
#[test]
fn a_ligature_outgoing_check_refuses_a_malformed_command_line_and_fails_on_malformed_input() {
    let root = scratch("cli-outgoing-usage");
    let spec = outgoing_spec(&root, "spec.json", &fixtures::policy(&[]));
    let request = root.join("request.json");
    std::fs::write(&request, outgoing_request(&["default"], &["joined"]))
        .expect("the scratch takes a request");
    let answers = root.join("answers.json");
    std::fs::write(
        &answers,
        r#"{"format":"ams-outgoing-answers/1","answers":[]}"#,
    )
    .expect("the scratch takes the answers");
    let answer_flag = format!("--settle-answers={}", word(&answers));
    for tail in [
        vec![word(&spec)],
        vec![word(&spec), word(&request), word(&request)],
        vec!["-", word(&request)],
        vec![word(&spec), word(&request), "--settle-answers=-"],
        vec![word(&spec), word(&request), "--settle-answers="],
        vec![word(&spec), word(&request), "--max-length=4"],
        vec![word(&spec), word(&request), "--cache-stats"],
        vec![word(&spec), word(&request), "--threads=0"],
        vec![word(&spec), word(&request), "--configs=default"],
        vec![word(&spec), word(&request), "--features=ss03"],
        vec![word(&spec), word(&request), "--deep-classes-off"],
        vec![word(&spec), word(&request), "--inputs=stamp"],
    ] {
        let mut arguments = vec!["ligature-outgoing"];
        arguments.extend(&tail);
        let output = run(&arguments);
        assert_eq!(
            output.status.code(),
            Some(2),
            "{tail:?} is a usage error: {}",
            stderr_of(&output)
        );
    }
    let failed = |request: &str, flags: &[&str], named: &str| {
        let path = root.join("failing.json");
        std::fs::write(&path, request).expect("the scratch takes it");
        let mut arguments = vec!["ligature-outgoing", word(&spec), word(&path)];
        arguments.extend(flags);
        let output = run(&arguments);
        assert_eq!(output.status.code(), Some(1), "{}", stderr_of(&output));
        assert!(output.stdout.is_empty());
        assert!(
            stderr_of(&output).contains(named),
            "{named}: {}",
            stderr_of(&output)
        );
    };
    failed(
        "{}",
        &[],
        "failing.json: not an ams-outgoing-request/1 request",
    );
    failed(
        &outgoing_request(&["default"], &["half"]),
        &[],
        "failing.json: mappings[0]: qsPea_qsTea has no stance half",
    );
    failed(
        &outgoing_request(&["ss03+default"], &["joined"]),
        &[],
        "failing.json: ss03+default is not a configuration token in --configs= form",
    );
    failed(
        &outgoing_request(&["default"], &["joined"]),
        &[&answer_flag],
        "answers.json: the canned answers hold none for the actual projection of qsPea_qsTea.joined under default",
    );
    failed(
        &outgoing_request(&["default"], &["joined"]),
        &[&format!(
            "--settle-answers={}",
            word(&root.join("absent.json"))
        )],
        "absent.json",
    );
}

/// A table build whose next thread the system refuses fails with the system's error, and the threads already running end with it, on both schedules that start several threads at once: every configuration from scratch, and two of them beside `default`. Each thread asks for a stack that fits the address space once and not twice, so the second is the one refused. That is how macOS answers such a request, so the test runs there alone.
#[cfg(target_os = "macos")]
#[test]
fn a_table_build_whose_next_thread_is_refused_ends_instead_of_waiting() {
    let root = scratch("cli-refused-thread");
    let spec = root.join("spec.json");
    let plain = fixtures::mini_dump();
    let dump = plain.replacen(
        r#""features":{}"#,
        r#""features":{"ss05":{"kind":"stylistic","description":"","overlay":null}}"#,
        1,
    );
    assert_ne!(dump, plain, "the fixture's registry lists no feature");
    std::fs::write(&spec, dump).expect("the scratch directory takes a spec");
    for schedule in ["--no-default-memo-sharing", "--scratch-beside-default=2"] {
        let mut child = Command::new(KERNEL)
            .args([
                "build-tables",
                word(&spec),
                word(&root.join("out")),
                "--configs=default,ss03,ss05",
                "--inputs=cli-stamp",
                "--threads=3",
                schedule,
            ])
            .env("RUST_MIN_STACK", (70_000_u64 << 30).to_string())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .expect("the binary this crate just built runs");
        let started = std::time::Instant::now();
        while child.try_wait().expect("the child is ours").is_none() {
            if started.elapsed() > std::time::Duration::from_secs(30) {
                child.kill().expect("the child is killable");
                child.wait().expect("the child ends");
                panic!("{schedule}: the build waits for a thread that never started");
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let output = child.wait_with_output().expect("the child has ended");
        assert!(!output.status.success(), "{schedule}");
        assert!(
            stderr_of(&output).contains("failed to spawn thread"),
            "{schedule}: {}",
            stderr_of(&output)
        );
    }
}
