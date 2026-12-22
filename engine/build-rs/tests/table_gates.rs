//! `ams-build table-gates` and `ams-build ligature-outgoing` through their command lines (the module docs of [the first](../src/table_gates.rs) and [the second](../src/outgoing.rs) specify the requests, the runs, the lines, the answers and the errors), over a stand-in for the kernel (`tests/fixtures/table-gates/kernel.sh`), which answers what the test gives it and goes wrong where the test says. The tables are ones `ams-build build-tables` writes over its own stand-in. `engine/test_run_build_exec.py` runs the real kernel through both, inside a whole build. No stand-in ends by a signal that makes macOS write a crash report.

mod support;
#[allow(dead_code)]
#[path = "support/table_build.rs"]
mod table_build;

use std::io::{Read as _, Write as _};
use std::os::unix::fs::MetadataExt as _;
use std::path::PathBuf;
use std::process::{Child, Command, Output, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use table_build::{Stand, ignored};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const KERNEL: &str = include_str!("fixtures/table-gates/kernel.sh");
const MINI: &str = include_str!("fixtures/mini-spec.json");
const SUMMARIES: [&str; 3] = [
    "replay_summary.json",
    "witness_summary.json",
    "emitted_order_summary.json",
];
const ORDER: &str = "# the shipped order\ninput\toutcome\nqsPea\tqsPea\nqsTea\tqsTea\n";
/// The texts of up to two of the mini fixture's twelve symbols.
const TEXTS: u64 = 12 + 12 * 12;
/// The windows of the outgoing check over the two mappings and the two configurations the tests' request leaves: each pair of the mini fixture's eleven runes and four boundaries, after each of the four boundaries.
const OUTGOING_WINDOWS: u64 = 2 * 2 * 15 * 15 * 4;
const EVERY_SET: &str = "every-set";
/// The combinations of the mini fixture's sets that are none of the tests' configurations.
const COMBINATIONS: [&str; 14] = [
    "ss02",
    "ss04",
    "ss05",
    "ss02+ss03",
    "ss02+ss04",
    "ss02+ss05",
    "ss03+ss04",
    "ss03+ss05",
    "ss04+ss05",
    "ss02+ss03+ss04",
    "ss02+ss03+ss05",
    "ss02+ss04+ss05",
    "ss03+ss04+ss05",
    "ss02+ss03+ss04+ss05",
];
const RUNES: [&str; 11] = [
    "qsDay",
    "qsDay_qsUtter",
    "qsIt",
    "qsLow",
    "qsMay",
    "qsOy",
    "qsPea",
    "qsSee",
    "qsTea",
    "qsTea_qsOy",
    "qsUtter",
];

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

/// The tables of `default` and `ss03`, with a base of eight rows and, where a test asks for it, a segment of one, and the stand-in that answers over them, under `gates/`.
struct Bench {
    stand: Stand,
}

impl Bench {
    fn new(name: &str) -> Self {
        let stand = Stand::new(&support::scratch("table_gates", name), &["default", "ss03"]);
        let mut bench = Self { stand };
        bench.set_up();
        bench
    }

    fn set_up(&mut self) {
        let bench = &*self;
        bench.build("stamp-1", &[]);
        bench.stand.write("mini.json", MINI);
        std::fs::create_dir(bench.stand.root.join("gates")).expect("makeable");
        let kernel = std::fs::read_to_string(bench.stand.root.join("kernel.sh")).expect("there");
        let shell = kernel.lines().next().expect("a first line").to_owned();
        bench.put("kernel.sh", &KERNEL.replacen("#!/bin/sh", &shell, 1));
        let path = bench.gates("kernel.sh");
        let mut mode = std::fs::metadata(&path).expect("written").permissions();
        std::os::unix::fs::PermissionsExt::set_mode(&mut mode, 0o755);
        std::fs::set_permissions(&path, mode).expect("runnable");
        bench.replay(TEXTS, 0);
        bench.witness("default", 1, &[]);
        for config in ["default", "ss03"] {
            bench.walk(config, 8, 3);
        }
        bench.ship(ORDER, &["default", "ss03"]);
    }

    /// The tables of [`Bench::new`] and `every-set`'s after them, over the mini fixture, with the request that asks for all three and a clean answer to every question it comes to.
    fn every_set(name: &str) -> (Self, Value) {
        let root = support::scratch("table_gates", name);
        let mut bench = Self {
            stand: Stand::new(&root, &["default", "ss03", EVERY_SET]),
        };
        bench.stand.write("spec.json", MINI);
        let derived = ams_kernel::every_set::derive(&mini()).expect("derives");
        bench.stand.write("derived", &(derived.dump() + "\n"));
        bench.set_up();
        bench.combine(2, &[]);
        let row =
            json!({"config": EVERY_SET, "rules": 1, "witnessed": 1, "guards": 0, "failures": []});
        let witnesses = bench.seen("answer.witness-rules") + &format!("{row}\n");
        bench.put("answer.witness-rules", &witnesses);
        bench.walk(EVERY_SET, 8, 3);
        bench.ship(ORDER, &["default", "ss03", EVERY_SET]);
        bench.put("holds", "");
        let mut request = bench.request();
        request["every_set"] = json!(true);
        (bench, request)
    }

    /// Answers the combinations' replay over the texts of up to `longest` symbols, one or two, that name a letter of each set and one of `families`, if any.
    fn combine(&self, longest: u64, families: &[&str]) {
        let index = mini();
        let answers = COMBINATIONS.map(|config| {
            let combinations = ams_kernel::every_set::combinations(&index);
            let (_, sets) = combinations
                .iter()
                .find(|(token, _)| token == config)
                .expect("a combination");
            let groups = ams_kernel::every_set::text_groups(&index, sets).expect("groups");
            let groups: Vec<Value> = groups
                .iter()
                .map(|runes| runes.iter().map(|rune| index.resolve(*rune)).collect())
                .chain((!families.is_empty()).then(|| families.to_vec()))
                .map(|families: Vec<&str>| json!({"families": families, "positions": places(&families)}))
                .collect();
            let of = |group: &Value| -> Vec<usize> {
                let held = group["positions"].as_array().expect("a list").iter();
                held.map(|place| place.as_u64().expect("a place") as usize).collect()
            };
            let held: Vec<Vec<usize>> = groups.iter().map(of).collect();
            // Every text of one symbol and of two, counted one at a time.
            let pairs = if longest == 1 { 0 } else { 144 };
            let all: Vec<Vec<usize>> = (0..12)
                .map(|first| vec![first])
                .chain((0..pairs).map(|both| vec![both / 12, both % 12]))
                .collect();
            let names_each = |text: &&Vec<usize>| held.iter().all(|group| text.iter().any(|place| group.contains(place)));
            let texts = all.iter().filter(names_each).count();
            let row = json!({"config": config, "texts": texts, "windows": 5.min(texts), "skipped": all.len() - texts, "symbols": 12, "groups": groups});
            format!("{row}\n")
        });
        self.put("answer.replay-strings.every-set", &answers.concat());
    }

    /// Builds the tables under `stamp`, over eight rows and a segment of `moved`.
    fn build(&self, stamp: &str, moved: &[&str]) {
        let rows = "qsPea\t-\t-\t-\t-\t-\tqsPea\n".repeat(8);
        self.stand.serve(stamp, &[&rows], moved);
        self.stand
            .write("request.json", &self.stand.request(stamp).to_string());
        let output = Command::new(BUILD)
            .args(["build-tables", &self.stand.path("request.json")])
            .stdin(Stdio::null())
            .output()
            .expect("runs");
        assert!(output.status.success(), "{}", text(&output.stderr));
    }

    fn segment(&self) {
        self.build("stamp-1", &["+\tqsTea\t-\t-\t-\t-\t-\tqsTea\n"]);
    }

    fn gates(&self, name: &str) -> PathBuf {
        self.stand.root.join("gates").join(name)
    }

    fn put(&self, name: &str, text: &str) {
        std::fs::write(self.gates(name), text).expect("writable");
    }

    fn seen(&self, name: &str) -> String {
        std::fs::read_to_string(self.gates(name)).unwrap_or_else(|error| panic!("{name}: {error}"))
    }

    /// The names of the stand-ins that started, sorted.
    fn started(&self) -> Vec<String> {
        let held = std::fs::read_to_string(self.gates("started")).unwrap_or_default();
        let mut names: Vec<String> = held.lines().map(str::to_owned).collect();
        names.sort();
        names
    }

    fn replay(&self, texts: u64, skipped: u64) {
        self.replay_of(texts, skipped, &json!([]));
    }

    /// Answers a replay that read `groups` as what narrowed it.
    fn replay_of(&self, texts: u64, skipped: u64, groups: &Value) {
        let line = |config: &str| {
            let row = json!({"config": config, "texts": texts, "windows": 7, "skipped": skipped, "symbols": 12, "groups": groups});
            format!("{row}\n")
        };
        self.put("answer.replay-strings", &(line("default") + &line("ss03")));
    }

    /// Answers `config` with `witnessed` of its one rule and `failures`, and the other configuration clean.
    fn witness(&self, config: &str, witnessed: u64, failures: &[&str]) {
        let line = |named: &str| {
            let (witnessed, failures) = if named == config {
                (witnessed, failures)
            } else {
                (1, &[][..])
            };
            let row = json!({"config": named, "rules": 1, "witnessed": witnessed, "guards": 0, "failures": failures});
            format!("{row}\n")
        };
        self.put("answer.witness-rules", &(line("default") + &line("ss03")));
    }

    fn walk(&self, config: &str, rows: u64, open: u64) {
        self.put(
            &format!("answer.replay-emitted.{config}"),
            &format!("{{\"config\":\"{config}\",\"rows\":{rows},\"checked_per_member\":0,\"open_rows\":{open},\"continued\":1}}\n"),
        );
    }

    /// Writes the shipped order as `after-tables` does.
    fn ship(&self, order: &str, configs: &[&str]) {
        let context = |config: &str| format!("rename\t{config}\t{config}.copy\n");
        let contexts: Vec<Value> = configs
            .iter()
            .map(|config| json!([config, context(config).len()]))
            .collect();
        let header =
            json!({"format": "ams-shipped-order/1", "order": order.len(), "contexts": contexts});
        let bodies: String = configs.iter().map(|config| context(config)).collect();
        self.stand
            .write("shipped", &format!("{header}\n{order}{bodies}"));
    }

    fn request(&self) -> Value {
        json!({
            "format": "ams-table-gates-request/1",
            "kernel": self.gates("kernel.sh"),
            "relink_lock": self.stand.path("relink.lock"),
            "spec": self.stand.path("mini.json"),
            "directory": self.stand.tables,
            "configs": ["default", "ss03"],
            "settlement_configs": ["default", "ss03"],
            "inputs": "stamp-1",
            "structure": "5".repeat(64),
            "runes": digests(&[]),
            "max_length": 2,
            "shipped": self.stand.path("shipped"),
            "threads": {"replay": 4, "witnesses": 3, "walks": 1},
            "modes": ["--candidacy-prospect"],
            "seconds": {"replay": 60, "witnesses": 60, "walk": 60, "relink": 10, "grace": 20},
        })
    }

    fn command(&self, verb: &str, request: &Value, flags: &[&str]) -> Command {
        self.stand.write("gates.json", &request.to_string());
        for held in ["started", "pids"] {
            let _ = std::fs::remove_file(self.gates(held));
        }
        let mut command = Command::new(BUILD);
        command
            .arg(verb)
            .args(flags)
            .arg(self.stand.path("gates.json"))
            .env_remove("AMS_CYCLE_RUN")
            .env_remove("AMS_OUTPUT_COUNTS")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        command
    }

    fn run(&self, request: &Value) -> Output {
        ended(
            self.command("table-gates", request, &["--timings"])
                .spawn()
                .expect("runs"),
        )
    }

    /// Runs gates that end with an answer, and returns it and the lines on stderr.
    fn answer(&self, request: &Value) -> (Value, Vec<String>) {
        answered(&self.run(request))
    }

    /// Runs gates that must fail, and returns the message.
    fn failure(&self, request: &Value) -> String {
        failed(&self.run(request))
    }

    fn summary(&self, name: &str) -> Option<Value> {
        let text = std::fs::read(self.stand.tables.join(name)).ok()?;
        Some(serde_json::from_slice(&text).expect("JSON"))
    }

    /// Which summaries there are.
    fn summaries(&self) -> Vec<bool> {
        SUMMARIES.map(|name| self.summary(name).is_some()).to_vec()
    }

    /// Waits until every process the stand-ins noted is gone, a zombie included, and returns how many there were.
    fn gone(&self) -> usize {
        let pids = self.seen("pids");
        for pid in pids.lines() {
            until(&format!("process {pid} to go"), || {
                let probe = Command::new("kill")
                    .args(["-0", pid])
                    .stderr(Stdio::null())
                    .status();
                !probe.expect("kill runs").success()
            });
        }
        pids.lines().count()
    }
}

fn mini() -> ams_kernel::index::SpecIndex {
    let spec = ams_kernel::parse::parse_spec(MINI).expect("a dump");
    ams_kernel::index::SpecIndex::new(spec)
}

/// The places of `letters` in the mini fixture's alphabet.
fn places(letters: &[&str]) -> Vec<usize> {
    let index = mini();
    let alphabet = ams_kernel::replay::alphabet(&index).expect("an alphabet");
    let named = |place: &usize| {
        let rune = alphabet[*place].rune().map(|rune| index.resolve(rune));
        rune.is_some_and(|rune| letters.contains(&rune))
    };
    (0..alphabet.len()).filter(named).collect()
}

/// A digest for each rune of the mini fixture, another one for each of `moved`.
fn digests(moved: &[&str]) -> Value {
    RUNES
        .iter()
        .map(|rune| {
            let digit = if moved.contains(rune) { "b" } else { "a" };
            ((*rune).to_owned(), Value::from(digit.repeat(64)))
        })
        .collect::<serde_json::Map<String, Value>>()
        .into()
}

fn answered(output: &Output) -> (Value, Vec<String>) {
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(0), "{errors}");
    let answer = text(&output.stdout);
    assert!(
        answer.ends_with('\n') && answer.lines().count() == 1,
        "{answer}"
    );
    (
        serde_json::from_str(&answer).expect("JSON"),
        errors.lines().map(str::to_owned).collect(),
    )
}

fn failed(output: &Output) -> String {
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert_eq!(text(&output.stdout), "");
    let place = errors.find("ams-build: ").expect("a message");
    errors[place..].trim_end().to_owned()
}

fn until(what: &str, mut met: impl FnMut() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(30);
    while !met() {
        assert!(Instant::now() < deadline, "waited 30 seconds for {what}");
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// Waits for `child` to exit, killing it past half a minute. What it writes fits its pipes.
fn ended(mut child: Child) -> Output {
    let deadline = Instant::now() + Duration::from_secs(30);
    while child.try_wait().expect("waits").is_none() {
        if Instant::now() > deadline {
            let _ = child.kill();
            panic!("the command did not end within 30 seconds");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    child.wait_with_output().expect("read")
}

/// `lines` without the figures of seconds and of memory, sorted, since the walks run beside the replay.
fn masked(lines: &[String]) -> Vec<String> {
    let mut masked: Vec<String> = lines
        .iter()
        .map(|line| {
            line.split(' ')
                .filter(|token| {
                    let seconds =
                        token.ends_with('s') && token[..token.len() - 1].parse::<f64>().is_ok();
                    !seconds && !token.starts_with("rss_gb=")
                })
                .collect::<Vec<&str>>()
                .join(" ")
        })
        .collect();
    masked.sort();
    masked
}

fn refused(answer: &Value) -> (&str, &str) {
    let refused = &answer["refused"];
    (
        refused["class"].as_str().expect("a class"),
        refused["message"].as_str().expect("a message"),
    )
}

/// A run over tables that pass writes the three summaries as `json.dumps(…, indent=2)` does, hands each kernel what it reads and its flags, prints each stage's lines and answers with no refusal; a second one with nothing moved walks no text, writes the replay's record anew and leaves the other two in place.
#[test]
fn gates_that_pass_write_the_three_summaries() {
    let bench = Bench::new("passes");
    bench.segment();
    let (answer, lines) = bench.answer(&bench.request());
    assert_eq!(answer["format"], "ams-table-gates/1");
    assert_eq!(answer["refused"], Value::Null);
    let read = |name: &str| std::fs::read_to_string(bench.stand.tables.join(name)).expect("there");
    let digest = "a".repeat(64);
    let runes: Vec<String> = RUNES
        .iter()
        .map(|rune| format!("    \"{rune}\": \"{digest}\""))
        .collect();
    let replay = read("replay_summary.json");
    let imports = bench.summary("replay_summary.json").expect("there")["imports"].clone();
    let imports = imports.as_str().expect("a digest");
    let counts = "      \"texts\": 156,\n      \"windows\": 7,\n      \"skipped\": 0\n";
    assert_eq!(
        replay,
        format!(
            "{{\n  \"format\": \"ams-replay/1\",\n  \"max_length\": 2,\n  \"families\": null,\n  \"walked\": true,\n  \"configs\": {{\n    \"default\": {{\n{counts}    }},\n    \"ss03\": {{\n{counts}    }}\n  }},\n  \"structure\": \"{}\",\n  \"runes\": {{\n{}\n  }},\n  \"imports\": \"{imports}\",\n  \"pass\": true,\n  \"error\": null\n}}\n",
            "5".repeat(64),
            runes.join(",\n"),
        )
    );
    let counts = "      \"rules\": 1,\n      \"witnessed\": 1,\n      \"guards\": 0,\n      \"failures\": []\n";
    assert_eq!(
        read("witness_summary.json"),
        format!(
            "{{\n  \"pass\": true,\n  \"configs\": {{\n    \"default\": {{\n{counts}    }},\n    \"ss03\": {{\n{counts}    }}\n  }},\n  \"failures\": []\n}}\n"
        )
    );
    let counts = "      \"rows\": 8,\n      \"checked_per_member\": 0,\n      \"open_rows\": 3,\n      \"continued\": 1\n";
    assert_eq!(
        read("emitted_order_summary.json"),
        format!(
            "{{\n  \"pass\": true,\n  \"configs\": {{\n    \"default\": {{\n{counts}    }},\n    \"ss03\": {{\n{counts}    }}\n  }},\n  \"error\": null,\n  \"rules\": 2\n}}\n"
        )
    );
    assert_eq!(
        masked(&lines),
        [
            "[phase] emitted_order",
            "[phase] replay_strings",
            "[phase] rule_witnesses",
            "[t] emitted_order",
            "[t] emitted_order[default] rows=8 checked_per_member=0 open_rows=3 continued=1 parts=2",
            "[t] emitted_order[ss03] rows=8 checked_per_member=0 open_rows=3 continued=1 parts=2",
            "[t] replay_strings scope=full",
            "[t] rule_witnesses rules=2 witnessed=2 guards=0",
            "[t] stand_in[replay-emitted.default]",
            "[t] stand_in[replay-emitted.ss03]",
            "[t] stand_in[replay-strings]",
            "[t] stand_in[witness-rules]",
            "replay_strings: maximum length 2, every text",
        ]
    );
    assert_eq!(answer["lines"].as_array().expect("lines").len(), 9);
    assert_eq!(answer["replay"]["walks"], 2);
    for peak in [&answer["replay"], &answer["witnesses"], &answer["driver"]] {
        assert!(peak["resident"].as_u64() > Some(0));
    }

    let arguments = |name: &str| -> Vec<String> {
        bench
            .seen(&format!("arguments.{name}"))
            .lines()
            .map(str::to_owned)
            .collect()
    };
    let tables = bench.stand.tables.to_str().expect("Unicode");
    // Each kernel is told the hash of the settlement tables it reads.
    let held = |config: &str| {
        let table = bench.stand.tables.join(format!("settlement-{config}.tsv"));
        let sum = table_build::sha256(&std::fs::read(table).expect("there"));
        format!("--settlement-sha256={config}={sum}")
    };
    let given = arguments("replay-strings");
    assert_eq!(
        given[2..],
        [
            tables,
            "--configs=default,ss03",
            "--max-length=2",
            "--threads=4",
            "--answer-groups",
            &held("default"),
            &held("ss03"),
            "--candidacy-prospect",
            "--timings"
        ]
    );
    let given = arguments("witness-rules");
    assert_eq!(given[2..4], [tables, "--configs=default,ss03"]);
    let mut rest = given[4..].to_vec();
    rest.retain(|word| !word.starts_with("--certificates="));
    let flags = ["--threads=3", "--candidacy-prospect", "--timings"].map(str::to_owned);
    assert_eq!(
        rest,
        [&[held("default"), held("ss03")][..], &flags].concat()
    );
    let given = arguments("replay-emitted.ss03");
    assert_eq!(
        given[1..5],
        [
            "-",
            "--config=ss03",
            &format!("--table={tables}/settlement-ss03.tsv"),
            &held("ss03")
        ]
    );
    assert_eq!(
        (&*given[6], &*given[8]),
        ("--order-rules=2", "--base-rows=8")
    );
    assert!(given[9].starts_with("--segments=/dev/fd/") && given[9].ends_with(":1"));
    assert_eq!(given[10..], ["--timings"]);
    assert_eq!(bench.seen("seen.replay-strings.spec"), MINI);
    assert_eq!(bench.seen("seen.witness-rules.spec"), MINI);
    assert_eq!(
        bench.seen("seen.witness-rules.certificates.ss03"),
        "qsPea\n"
    );
    assert_eq!(bench.seen("seen.replay-emitted.default.order"), ORDER);
    assert_eq!(
        bench.seen("seen.replay-emitted.ss03.context"),
        "rename\tss03\tss03.copy\n"
    );
    assert_eq!(
        bench.seen("seen.replay-emitted.ss03.stdin"),
        std::fs::read_to_string(bench.stand.root.join("ss03.base")).expect("there")
    );
    assert_eq!(
        bench.seen("seen.replay-emitted.ss03.segment.1"),
        "+\tqsTea\t-\t-\t-\t-\t-\tqsTea\n"
    );
    if cfg!(target_os = "macos") {
        assert_eq!(
            bench.seen("environment.replay-strings"),
            "MallocLargeCache=0\n"
        );
        assert_eq!(
            bench.seen("environment.witness-rules"),
            "MallocLargeCache=\n"
        );
    }

    let inodes = || {
        SUMMARIES.map(|name| {
            std::fs::metadata(bench.stand.tables.join(name))
                .expect("there")
                .ino()
        })
    };
    let before = inodes();
    let counts = bench.gates("counts");
    std::fs::write(&counts, "").expect("writable");
    let output = bench
        .command("table-gates", &bench.request(), &[])
        .env("AMS_OUTPUT_COUNTS", &counts)
        .output()
        .expect("runs");
    let (answer, lines) = answered(&output);
    assert!(lines.is_empty(), "{lines:?}");
    assert_eq!(answer["replay"], Value::Null);
    assert_eq!(
        bench.started(),
        [
            "replay-emitted.default",
            "replay-emitted.ss03",
            "witness-rules"
        ]
    );
    let after = inodes();
    assert_ne!(after[0], before[0]);
    assert_eq!(after[1..], before[1..]);
    let record = bench.summary("replay_summary.json").expect("there");
    assert_eq!(
        (&record["families"], &record["walked"], &record["configs"]),
        (&json!([]), &json!(false), &json!({}))
    );
    let counted = std::fs::read_to_string(&counts).expect("there");
    assert_eq!(counted.lines().count(), 2, "{counted}");
    assert!(
        counted.lines().all(|line| line.starts_with("kept\t")),
        "{counted}"
    );
}

/// A rune whose digest moved is walked with the runes that read it, and the texts left out are counted; a table that lost its record walks every text again.
#[test]
fn a_moved_rune_narrows_the_replay() {
    let bench = Bench::new("narrowed");
    bench.answer(&bench.request());
    let mut request = bench.request();
    request["runes"] = digests(&["qsOy"]);
    // Ten symbols are neither ·Tea nor ·Oy, so 10 texts of one symbol and 100 of two name neither rune. A walk that says it took more, fewer or all of the others is no answer.
    let read =
        json!([{"families": ["qsOy", "qsTea_qsOy"], "positions": places(&["qsTea", "qsOy"])}]);
    for (texts, skipped) in [(1, 155), (45, 111), (47, 109), (TEXTS, 0)] {
        bench.replay_of(texts, skipped, &read);
        let failure = bench.failure(&request);
        assert!(failure.contains("texts=46 skipped=110"), "{failure}");
    }
    // Nor is one that took as many texts as it should but read other letters, or none.
    let other =
        json!([{"families": ["qsOy", "qsTea_qsOy"], "positions": places(&["qsTea", "qsIt"])}]);
    for groups in [&other, &json!([])] {
        bench.replay_of(46, 110, groups);
        let failure = bench.failure(&request);
        assert!(
            failure.contains("texts that name other letters than it was asked to walk"),
            "{failure}"
        );
    }
    bench.replay_of(46, 110, &read);
    let (answer, lines) = bench.answer(&request);
    assert_eq!(answer["refused"], Value::Null);
    let given = bench.seen("arguments.replay-strings");
    assert!(given.contains("\n--families=qsOy,qsTea_qsOy\n"), "{given}");
    assert!(lines.contains(&"replay_strings: maximum length 2, 2 families".to_owned()));
    assert!(
        lines
            .iter()
            .any(|line| line.starts_with("[t] replay_strings ") && line.contains(" scope=narrowed")),
        "{lines:?}"
    );
    let record = bench.summary(SUMMARIES[0]).expect("there");
    assert_eq!(record["families"], json!(["qsOy", "qsTea_qsOy"]));
    assert_eq!(record["configs"]["ss03"]["skipped"], 110);
    assert_eq!(record["runes"], digests(&["qsOy"]));
    // A narrowed walk that met no text checked nothing.
    bench.replay_of(
        0,
        TEXTS,
        &json!([{"families": ["qsIt", "qsOy", "qsTea_qsOy"], "positions": places(&["qsIt", "qsTea", "qsOy"])}]),
    );
    request["runes"] = digests(&["qsIt"]);
    let failure = bench.failure(&request);
    assert!(failure.contains("texts=0"), "{failure}");
    std::fs::remove_file(bench.stand.tables.join(SUMMARIES[0])).expect("there");
    bench.replay(TEXTS, 0);
    bench.answer(&request);
    let given = bench.seen("arguments.replay-strings");
    assert!(!given.contains("--families="), "{given}");
}

/// Gates asked for `every-set` walk it after the configurations, have its certificates checked with theirs, and replay the combinations of the sets no configuration is against it, each over its own texts, and the summaries and the answer say so.
#[test]
fn the_table_every_set_is_checked_with_the_configurations() {
    let (bench, request) = Bench::every_set("every-set-passes");
    let (answer, lines) = bench.answer(&request);
    assert_eq!(answer["refused"], Value::Null, "{answer}");
    assert_eq!(
        bench.started(),
        [
            "replay-emitted.default",
            "replay-emitted.every-set",
            "replay-emitted.ss03",
            "replay-strings",
            "replay-strings.every-set",
            "witness-rules",
        ]
    );
    let names = COMBINATIONS.join(",");
    let given = bench.seen("arguments.replay-strings.every-set");
    assert!(given.contains(&format!("\n--configs={names}\n")), "{given}");
    assert!(
        given.contains("\n--rules=every-set\n--settlement-sha256=every-set="),
        "{given}"
    );
    assert!(
        !bench
            .seen("arguments.replay-strings")
            .contains("every-set=")
    );
    let given = bench.seen("arguments.witness-rules");
    assert!(
        given.contains("\n--configs=default,ss03\n--every-set\n"),
        "{given}"
    );
    assert!(
        given.contains("\n--certificates=every-set=/dev/fd/"),
        "{given}"
    );
    let given = bench.seen("arguments.replay-emitted.every-set");
    assert!(given.contains("\n--config=every-set\n"), "{given}");
    assert_eq!(
        bench.seen("seen.replay-emitted.every-set.context"),
        "rename\tevery-set\tevery-set.copy\n"
    );
    let listed = |summary: &str, key: &str| -> Vec<String> {
        let held = bench.summary(summary).expect("there");
        held[key]
            .as_object()
            .expect("an object")
            .keys()
            .cloned()
            .collect()
    };
    assert_eq!(listed(SUMMARIES[0], "configs"), ["default", "ss03"]);
    assert_eq!(listed(SUMMARIES[0], "combinations").join(","), names);
    for summary in &SUMMARIES[1..] {
        let mut tables = listed(summary, "configs");
        tables.sort();
        assert_eq!(tables, ["default", EVERY_SET, "ss03"]);
    }
    assert_eq!(answer["combinations"]["walks"], COMBINATIONS.len().min(4));
    assert_eq!(answer["replay"]["walks"], 2);
    assert!(
        lines
            .iter()
            .any(|line| line.starts_with("[t] emitted_order[every-set]")),
        "{lines:?}"
    );

    // A record of the combinations is a base for them, and one without is none.
    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["replay"], Value::Null);
    assert!(answer.get("combinations").is_none());
    assert!(
        !bench
            .started()
            .iter()
            .any(|name| name.starts_with("replay-strings"))
    );
    let record = bench.summary(SUMMARIES[0]).expect("there");
    assert_eq!(
        record["combinations"].as_object().expect("an object").len(),
        COMBINATIONS.len()
    );
    let path = bench.stand.tables.join(SUMMARIES[0]);
    let mut record = record;
    record
        .as_object_mut()
        .expect("an object")
        .remove("combinations");
    std::fs::write(&path, record.to_string()).expect("writable");
    bench.answer(&request);
    assert!(
        bench
            .started()
            .contains(&"replay-strings.every-set".to_owned())
    );
}

/// A combination the table settles otherwise than the letters do is a finding of the replay, and its count of texts, its letters and its walk of the shipped order are held as a configuration's are. The shipped order's contexts are exactly the tables that are walked.
#[test]
fn what_is_wrong_with_the_table_every_set_is_told() {
    let (bench, request) = Bench::every_set("every-set-wrong");
    let name = "replay-strings.every-set";
    bench.put(
        &format!("at.{name}"),
        "echo 'ams-kernel: ss04: wrong' >&2\nexit 3\n",
    );
    let (answer, _) = bench.answer(&request);
    assert_eq!(
        refused(&answer),
        (
            "SystemExit",
            "the string replay found the tables incomplete: ams-kernel: ss04: wrong"
        )
    );
    let record = bench.summary(SUMMARIES[0]).expect("there");
    assert_eq!(record["pass"], false);
    assert!(!bench.started().contains(&"witness-rules".to_owned()));
    bench.put(&format!("at.{name}"), "");

    let good = bench.seen(&format!("answer.{name}"));
    let short = good.replacen("\"skipped\":", "\"skipped\":1", 1);
    let other = good.replacen("\"positions\":[", "\"positions\":[11,", 1);
    for (answer, said) in [
        (String::new(), "replay-strings"),
        (short, "which come to texts="),
        (
            other,
            "texts that name other letters than it was asked to walk",
        ),
    ] {
        bench.put(&format!("answer.{name}"), &answer);
        let failure = bench.failure(&request);
        assert!(failure.contains(said), "{failure}");
    }
    bench.put(&format!("answer.{name}"), &good);

    let path = bench.stand.tables.join("settlement-every-set.tsv");
    let whole = std::fs::read(&path).expect("there");
    std::fs::write(&path, [&whole[..], b"\n"].concat()).expect("writable");
    let failure = bench.failure(&request);
    assert!(
        failure.contains("on replay-strings")
            && failure.contains("settlement-every-set.tsv was written over after"),
        "{failure}"
    );
    std::fs::write(&path, &whole).expect("writable");

    bench.put(
        "at.replay-emitted.every-set",
        "echo 'ams-kernel: a row' >&2\nexit 3\n",
    );
    let (answer, _) = bench.answer(&request);
    assert_eq!(
        refused(&answer).1,
        "the shipped settlement order answers a row differently from its table: ams-kernel: a row"
    );
    bench.put("at.replay-emitted.every-set", "");

    bench.ship(ORDER, &["default", "ss03"]);
    assert!(
        bench
            .failure(&request)
            .contains("holds no context for every-set")
    );
    bench.ship(ORDER, &["default", "ss03", EVERY_SET]);
    // Gates that are not asked for the table do not pass its context over.
    bench.witness("default", 1, &[]);
    let failure = bench.failure(&bench.request());
    assert!(
        failure.contains(
            "holds a context for every-set, which is not among the tables the gates walk"
        ),
        "{failure}"
    );
    let mut named = bench.request();
    named["configs"] = json!(["default", "ss03", EVERY_SET]);
    assert!(bench.failure(&named).contains("which is no configuration"));
}

/// A combination none of whose own texts names a moved rune passes a replay narrowed to it, by the last full one's answer. A full replay with no text for a combination checks nothing of it, and fails.
#[test]
fn a_combination_with_no_text_passes_a_narrowed_replay_alone() {
    let (bench, mut request) = Bench::every_set("every-set-empty");
    assert_eq!(bench.answer(&request).0["refused"], Value::Null);
    request["runes"] = digests(&["qsSee"]);
    let see = json!([{"families": ["qsSee"], "positions": places(&["qsSee"])}]);
    // One text of ·See alone, and it on either side of each of the twelve symbols.
    bench.replay_of(1 + 23, TEXTS - 24, &see);
    bench.combine(2, &["qsSee"]);
    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["refused"], Value::Null, "{answer}");
    let record = bench.summary(SUMMARIES[0]).expect("there");
    assert_eq!(record["families"], json!(["qsSee"]));
    // ·Tea and ·It have a set each, and with ·See they are three letters.
    assert_eq!(record["combinations"]["ss02+ss04"]["texts"], 0);
    assert_eq!(record["combinations"]["ss02"]["texts"], 2);

    std::fs::remove_file(bench.stand.tables.join(SUMMARIES[0])).expect("there");
    request["max_length"] = json!(1);
    bench.replay(12, 0);
    bench.combine(1, &[]);
    let failure = bench.failure(&request);
    assert!(
        failure.contains("no text of up to 1 symbols names a letter of every set of ss02+ss04, so a full walk checks nothing of it"),
        "{failure}"
    );
    assert!(bench.summary(SUMMARIES[0]).is_none());
}

/// `--plan` answers the texts a replay would walk, starts no kernel and writes nothing.
#[test]
fn a_plan_runs_nothing() {
    let bench = Bench::new("plan");
    let plan = |request: &Value| {
        let output = bench.command("table-gates", request, &["--plan"]).output();
        answered(&output.expect("runs")).0
    };
    let mut request = bench.request();
    let answer = plan(&request);
    assert_eq!(answer["format"], "ams-table-gates-plan/1");
    assert_eq!(answer["families"], Value::Null);
    assert_eq!(
        answer["closure"]["qsDay_qsUtter"],
        json!(["qsDay_qsUtter", "qsUtter"])
    );
    assert!(bench.started().is_empty());
    assert_eq!(bench.summaries(), [false; 3]);
    bench.answer(&request);
    assert_eq!(plan(&request)["families"], json!([]));
    request["runes"] = digests(&["qsUtter"]);
    assert_eq!(
        plan(&request)["families"],
        json!(["qsDay_qsUtter", "qsUtter"])
    );
    assert_eq!(
        plan(&request)["imports"],
        bench.summary(SUMMARIES[0]).expect("there")["imports"]
    );
}

/// A finding of the replay is recorded and answered, the witnesses do not run, the walks do, and the next replay walks every text.
#[test]
fn a_replay_finding_is_recorded_and_stops_the_witnesses() {
    let bench = Bench::new("replay-finding");
    bench.answer(&bench.request());
    let mut request = bench.request();
    request["runes"] = digests(&["qsIt"]);
    for said in [
        "ams-kernel: x: default: 1 first-match-wins replay disagreement(s) over the swept texts",
        "ams-kernel: x: default: the engine refused the window (qsIt)",
    ] {
        bench.put("at.replay-strings", &format!("echo '{said}' >&2\nexit 3\n"));
        std::fs::remove_file(bench.stand.tables.join(SUMMARIES[2])).expect("there");
        let (answer, lines) = bench.answer(&request);
        let message = format!("the string replay found the tables incomplete: {said}");
        assert_eq!(refused(&answer), ("SystemExit", &*message));
        assert_eq!(
            (&answer["replay"], &answer["witnesses"]),
            (&Value::Null, &Value::Null)
        );
        assert!(
            !bench.started().contains(&"witness-rules".to_owned()),
            "{lines:?}"
        );
        assert!(bench.summary(SUMMARIES[2]).is_some());
        let record = bench.summary(SUMMARIES[0]).expect("there");
        assert_eq!(
            (&record["pass"], &record["error"], &record["configs"]),
            (&json!(false), &json!(said), &json!({}))
        );
    }
    bench.put("at.replay-strings", "");
    bench.answer(&request);
    assert!(
        !bench
            .seen("arguments.replay-strings")
            .contains("--families=")
    );
}

/// Each rule whose certificate does not fire is listed under its configuration, up to fifty over all of them, and counted in the finding.
#[test]
fn a_certificate_that_does_not_fire_is_a_finding() {
    let bench = Bench::new("witness-finding");
    bench.witness("ss03", 0, &["ss03 rule 0 (qsPea): no \u{b7}Pea"]);
    let (answer, _) = bench.answer(&bench.request());
    let path = bench.stand.tables.join(SUMMARIES[1]);
    let message = format!(
        "1 rule(s) whose certificate does not fire them; see {}",
        path.display()
    );
    assert_eq!(refused(&answer), ("WitnessError", &*message));
    let summary = bench.summary(SUMMARIES[1]).expect("there");
    assert_eq!(summary["pass"], false);
    assert_eq!(
        summary["failures"],
        json!(["ss03 rule 0 (qsPea): no \u{b7}Pea"])
    );
    assert_eq!(summary["configs"]["ss03"]["witnessed"], 0);
    assert_eq!(summary["configs"]["default"]["failures"], json!([]));
    assert!(
        std::fs::read_to_string(&path)
            .expect("there")
            .contains("no \\u00b7Pea")
    );
}

/// The walks are taken up in the order of the configurations, and none after one that has found something. The first in that order to find something is the one reported, and the summary lists the ones before it.
#[test]
fn a_walk_finding_is_the_first_configurations() {
    let bench = Bench::new("walk-finding");
    let finding = |config: &str, before: &str| {
        bench.put(
            &format!("at.replay-emitted.{config}"),
            &format!(
                "{before}\necho 'ams-kernel: {config}: shipped-order disagreement' >&2\nexit 3\n"
            ),
        );
    };
    let message = |config: &str| {
        format!(
            "the shipped settlement order answers a row differently from its table: ams-kernel: {config}: shipped-order disagreement"
        )
    };
    finding("default", "");
    finding("ss03", "");
    let (answer, _) = bench.answer(&bench.request());
    assert_eq!(refused(&answer), ("SystemExit", &*message("default")));
    assert!(!bench.started().contains(&"replay-emitted.ss03".to_owned()));
    let summary = bench.summary(SUMMARIES[2]).expect("there");
    assert_eq!(
        (&summary["pass"], &summary["configs"], &summary["rules"]),
        (&json!(false), &json!({}), &json!(2))
    );
    assert_eq!(
        summary["error"],
        "ams-kernel: default: shipped-order disagreement"
    );

    // Both at once: the later configuration's finding comes first, and the earlier one's is the finding.
    let mut both = bench.request();
    both["threads"]["walks"] = json!(2);
    finding(
        "default",
        "until grep -q replay-emitted.ss03 \"$here/started\"; do sleep 0.05; done; sleep 0.3",
    );
    let (answer, _) = bench.answer(&both);
    assert_eq!(refused(&answer), ("SystemExit", &*message("default")));

    bench.put("at.replay-emitted.default", "");
    let (answer, _) = bench.answer(&both);
    assert_eq!(refused(&answer), ("SystemExit", &*message("ss03")));
    let summary = bench.summary(SUMMARIES[2]).expect("there");
    let listed: Vec<&String> = summary["configs"]
        .as_object()
        .expect("counts")
        .keys()
        .collect();
    assert_eq!(listed, ["default"]);
}

/// What a kernel finds in rows that did not unpack whole is a failed run, and no finding.
#[test]
fn a_finding_over_an_input_cut_short_is_a_failure() {
    let bench = Bench::new("cut-short");
    bench.put(
        "at.replay-emitted.default",
        "echo 'shipped-order disagreement' >&2\nexit 3\n",
    );
    let part = bench.stand.tables.join("windows-default.tsv.gz.0.base");
    let mut bytes = std::fs::read(&part).expect("there");
    // The member's checksum, four bytes before its length.
    let place = bytes.len() - 8;
    bytes[place] ^= 1;
    std::fs::write(&part, bytes).expect("writable");
    // Beside the kernel's own exit, or alone where the kernel takes so long to exit that it is killed for it.
    for ends_late in [false, true] {
        if ends_late {
            bench.put(
                "at.replay-emitted.default",
                "sleep 1\necho 'shipped-order disagreement' >&2\nexit 3\n",
            );
        }
        let failure = bench.failure(&bench.request());
        assert!(
            failure.contains("windows-default.tsv.gz.0.base: "),
            "{failure}"
        );
        assert!(!ends_late || !failure.contains("disagreement"), "{failure}");
    }
    assert!(bench.summary(SUMMARIES[2]).is_none());
}

/// A head another build has put in place since the run read them all fails the walk that comes to it.
#[test]
fn a_head_of_another_build_fails_its_walk() {
    let bench = Bench::new("another-build");
    let moves = "head=\"$here/../tables/windows-ss03.tsv.gz.head\"\nsed 's/stamp-1/stamp-9/' \"$head\" >\"$here/moved\"\nmv \"$here/moved\" \"$head\"\n";
    bench.put("at.replay-emitted.default", moves);
    let failure = bench.failure(&bench.request());
    assert!(
        failure.contains("windows-ss03.tsv.gz.head: another build's head has taken its place"),
        "{failure}"
    );
    assert!(!bench.started().contains(&"replay-emitted.ss03".to_owned()));
    assert!(bench.summary(SUMMARIES[2]).is_none());
}

/// A settlement table that does not hold its head line's rules is refused by the kernel that reads it, whether the replay has texts to walk or none, and no summary records a check of it.
#[test]
fn a_settlement_table_that_is_not_its_head_line_s_is_refused() {
    let bench = Bench::new("settlement");
    bench.put("holds", "");
    let path = bench.stand.tables.join("settlement-ss03.tsv");
    let whole = std::fs::read_to_string(&path).expect("there");
    let row = "qsPea\t-\t-\t-\t-\t-\tqsPea\t-\t\n";
    let refused = |doctored: &str| {
        assert_ne!(doctored, whole);
        std::fs::write(&path, doctored).expect("writable");
        let failure = bench.failure(&bench.request());
        assert!(
            failure.contains("settlement-ss03.tsv: it is not the table the caller means"),
            "{failure}"
        );
        // The driver says what the two hashes of the kernel's message do not, and of that table alone.
        let said = format!(
            "; {} was written over after the build that wrote it",
            path.display()
        );
        assert_eq!(failure.matches("was written over").count(), 1, "{failure}");
        assert!(failure.contains(&said), "{failure}");
        failure
    };
    for doctored in [
        whole.replace(row, "qsPea\t-\t-\t-\t-\t-\tqsTea\t-\t\n"),
        whole.replace(row, "") + "\n",
    ] {
        assert!(refused(&doctored).contains("on replay-strings"));
        assert_eq!(bench.summaries(), [false; 3]);
    }
    std::fs::write(&path, &whole).expect("writable");
    bench.answer(&bench.request());
    for summary in &SUMMARIES[1..] {
        std::fs::remove_file(bench.stand.tables.join(summary)).expect("there");
    }
    assert!(refused(&(whole.clone() + row)).contains("on witness-rules"));
    assert_eq!(bench.summaries(), [true, false, false]);
    assert!(!bench.started().contains(&"replay-strings".to_owned()));

    // One written over once the witnesses have read it is refused by its walk of the shipped order.
    std::fs::write(&path, &whole).expect("writable");
    bench.put(
        "at.replay-emitted.default",
        "until [ -f \"$here/../tables/witness_summary.json\" ]; do sleep 0.05; done\necho >>\"$here/../tables/settlement-ss03.tsv\"\n",
    );
    let failure = bench.failure(&bench.request());
    assert!(failure.contains("on replay-emitted"), "{failure}");
    assert!(
        failure.contains("settlement-ss03.tsv was written over after"),
        "{failure}"
    );
}

/// Only the status of a finding makes one: a kernel that fails with a finding's words found nothing, so no summary says it did.
#[test]
fn a_finding_is_known_by_its_status() {
    let bench = Bench::new("status");
    let says = |status: u8| {
        for (name, said) in [
            ("replay-strings", "replay disagreement"),
            ("replay-emitted.default", "shipped-order disagreement"),
        ] {
            let script = format!("echo 'ams-kernel: 1 {said}(s)' >&2\nexit {status}\n");
            bench.put(&format!("at.{name}"), &script);
        }
    };
    says(1);
    let failure = bench.failure(&bench.request());
    assert!(
        failure.starts_with("ams-build: the kernel exited 1 on replay-strings: "),
        "{failure}"
    );
    assert_eq!(bench.summaries(), [false; 3]);
    says(3);
    let (answer, _) = bench.answer(&bench.request());
    assert!(refused(&answer).1.starts_with("the string replay found"));
    assert_eq!(answer["stages"]["shipped_order"], "refused");
}

/// The first red in the order replay, witnesses, shipped order is the one told, whether it is a finding or a failure.
#[test]
fn the_first_red_is_the_one_told() {
    let bench = Bench::new("first-red");
    let fails = |name: &str| bench.put(&format!("at.{name}"), "echo broken >&2\nexit 1\n");
    let clean = |name: &str| bench.put(&format!("at.{name}"), "");
    let finds = |name: &str, said: &str| {
        bench.put(
            &format!("at.{name}"),
            &format!("echo '{said}' >&2\nexit 3\n"),
        );
    };
    fails("replay-strings");
    finds("replay-emitted.default", "shipped-order disagreement");
    assert_eq!(
        bench.failure(&bench.request()),
        "ams-build: the kernel exited 1 on replay-strings: broken"
    );
    assert_eq!(bench.summaries(), [false, false, true]);
    finds("replay-strings", "replay disagreement");
    fails("replay-emitted.default");
    let (answer, _) = bench.answer(&bench.request());
    assert!(refused(&answer).1.starts_with("the string replay found"));
    clean("replay-strings");
    bench.witness("default", 0, &["default rule 0"]);
    let (answer, _) = bench.answer(&bench.request());
    assert_eq!(refused(&answer).0, "WitnessError");
    fails("witness-rules");
    assert_eq!(
        bench.failure(&bench.request()),
        "ams-build: the kernel exited 1 on witness-rules: broken"
    );
    clean("witness-rules");
    bench.witness("default", 1, &[]);
    assert_eq!(
        bench.failure(&bench.request()),
        "ams-build: the kernel exited 1 on replay-emitted: broken"
    );
    // A kernel that is killed is a failure whatever it had written.
    bench.put(
        "at.replay-strings",
        "echo 'replay disagreement' >&2\nkill -KILL $$\n",
    );
    std::fs::remove_file(bench.stand.tables.join(SUMMARIES[0])).expect("there");
    let failure = bench.failure(&bench.request());
    assert!(failure.contains("exited -9 on replay-strings"), "{failure}");
}

/// An answer that leaves out a configuration, a rule, a text or a row, that says one twice, or that does not add up fails its stage, which writes no summary.
#[test]
fn an_answer_that_does_not_add_up_is_a_failed_run() {
    let bench = Bench::new("answers");
    bench.segment();
    let replay = |config: &str, texts: &str, windows: u64, skipped: u64| {
        format!(
            "{{\"config\":\"{config}\",\"texts\":{texts},\"windows\":{windows},\"skipped\":{skipped},\"symbols\":12,\"groups\":[]}}\n"
        )
    };
    let good = replay("default", "156", 7, 0);
    let witness = |rules: u64, witnessed: u64, guards: u64, failures: &str| {
        format!(
            "{{\"config\":\"ss03\",\"rules\":{rules},\"witnessed\":{witnessed},\"guards\":{guards},\"failures\":{failures}}}\n"
        )
    };
    let sure = witness(1, 1, 0, "[]").replace("ss03", "default");
    let walk = |rows: &str, per_member: u64, open: u64, continued: u64| {
        format!(
            "{{\"config\":\"ss03\",\"rows\":{rows},\"checked_per_member\":{per_member},\"open_rows\":{open},\"continued\":{continued}}}\n"
        )
    };
    let cases = [
        ("replay-strings", String::new()),
        ("replay-strings", good.clone()),
        ("replay-strings", replay("ss03", "156", 7, 0) + &good),
        ("replay-strings", good.clone() + &good),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "155", 7, 0),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "155", 7, 1),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "156", 0, 0),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "0", 7, 156),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "-1", 7, 157),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "156.0", 7, 0),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "18446744073709551616", 7, 0),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "156,\"texts\":156", 7, 0),
        ),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "156,\"more\":0", 7, 0),
        ),
        (
            "replay-strings",
            good.clone() + replay("ss03", "156", 7, 0).trim_end(),
        ),
        ("replay-strings", good.clone() + "nothing\n"),
        (
            "replay-strings",
            good.clone() + &replay("ss03", "156", 7, 0).replace("\"symbols\":12", "\"symbols\":13"),
        ),
        ("witness-rules", sure.clone()),
        ("witness-rules", sure.clone() + &witness(0, 0, 0, "[]")),
        ("witness-rules", sure.clone() + &witness(2, 2, 0, "[]")),
        ("witness-rules", sure.clone() + &witness(1, 0, 0, "[]")),
        ("witness-rules", sure.clone() + &witness(1, 1, 0, "[\"a\"]")),
        ("witness-rules", sure.clone() + &witness(1, 1, 2, "[]")),
        ("witness-rules", sure.clone() + &witness(1, 1, 0, "null")),
        ("witness-rules", sure.clone() + &witness(1, 0, 0, "[1]")),
        ("replay-emitted.ss03", String::new()),
        ("replay-emitted.ss03", walk("0", 0, 0, 0)),
        ("replay-emitted.ss03", walk("6", 0, 3, 1)),
        ("replay-emitted.ss03", walk("10", 0, 3, 1)),
        ("replay-emitted.ss03", walk("8", 9, 3, 1)),
        ("replay-emitted.ss03", walk("8", 0, 9, 1)),
        ("replay-emitted.ss03", walk("8", 0, 3, 4)),
        (
            "replay-emitted.ss03",
            walk("8", 0, 3, 1).replace("ss03", "default"),
        ),
        ("replay-emitted.ss03", walk("8", 0, 3, 1).repeat(2)),
    ];
    for (name, answer) in cases {
        for summary in SUMMARIES {
            let _ = std::fs::remove_file(bench.stand.tables.join(summary));
        }
        let held = bench.seen(&format!("answer.{name}"));
        bench.put(&format!("answer.{name}"), &answer);
        let failure = bench.failure(&bench.request());
        let verb = name.split('.').next().expect("a verb");
        assert!(failure.contains(verb), "{answer}: {failure}");
        let place = ["replay-strings", "witness-rules", "replay-emitted"]
            .iter()
            .position(|held| *held == verb)
            .expect("a stage");
        let summaries = bench.summaries();
        assert!(!summaries[place], "{answer}");
        assert_eq!(summaries[2], verb != "replay-emitted", "{answer}");
        bench.put(&format!("answer.{name}"), &held);
    }
    // The rows of a base and a segment may be one fewer or one more than the base's.
    for rows in ["7", "9"] {
        bench.put("answer.replay-emitted.ss03", &walk(rows, 0, 3, 1));
        bench.answer(&bench.request());
    }
    // Anything but a timing line on stderr of a clean exit fails it too.
    bench.put("at.witness-rules", "echo stray >&2\n");
    assert!(bench.failure(&bench.request()).contains("stray"));
}

/// A chain that made no shipped order walks nothing and leaves its summary out; an order that is cut short, holds no rule, or whose contexts are not the configurations' fails the walks.
#[test]
fn a_shipped_order_that_is_not_whole_is_refused() {
    let bench = Bench::new("shipped");
    let mut none = bench.request();
    none["shipped"] = Value::Null;
    let (answer, lines) = bench.answer(&none);
    assert_eq!(answer["refused"], Value::Null);
    assert!(!lines.contains(&"[phase] emitted_order".to_owned()));
    assert_eq!(bench.started(), ["replay-strings", "witness-rules"]);
    assert_eq!(bench.summaries(), [true, true, false]);

    let both = ["default", "ss03"];
    for (order, configs, said) in [
        (ORDER, &["default"][..], "holds no context for ss03"),
        (
            ORDER,
            &["default", "ss03", "ss04"],
            "holds a context for ss04",
        ),
        ("# the order\ninput\n", &both, "holds no rule"),
        ("", &both, "holds no rule"),
        ("# the order\ninput\nqsPea", &both, "last line has no end"),
    ] {
        bench.ship(order, configs);
        let failure = bench.failure(&bench.request());
        assert!(failure.contains(said), "{failure}");
        assert_eq!(bench.summaries(), [true, true, false]);
        assert_eq!(bench.started(), ["witness-rules"]);
    }
    bench.ship(ORDER, &both);
    let whole = std::fs::read_to_string(bench.stand.root.join("shipped")).expect("there");
    for (text, said) in [
        (whole[..whole.len() - 1].to_owned(), "ends short"),
        (whole.clone() + "\n", "holds 1 bytes past"),
        (whole.replace("\"ss03\"", "\"default\""), "context twice"),
        (whole.replacen("order/1", "order/0", 1), "opens with no"),
        (whole.replacen("{", "{\"order\":1,", 1), "is not JSON"),
        (String::new(), "has no first line"),
    ] {
        bench.stand.write("shipped", &text);
        let failure = bench.failure(&bench.request());
        assert!(failure.contains(said), "{failure}");
        assert!(bench.started().is_empty());
    }
}

/// A request of another form, a configuration left out, a rune with no digest and tables of another build are refused before any kernel starts and before anything is written.
#[test]
fn what_the_run_cannot_check_is_refused_before_it_starts() {
    let bench = Bench::new("refused");
    let edited = |edit: &dyn Fn(&mut Value)| {
        let mut request = bench.request();
        edit(&mut request);
        request
    };
    let unlisted = |request: &mut Value| {
        let runes = request["runes"].as_object_mut().expect("runes");
        runes.remove("qsMay");
    };
    for (request, said) in [
        (
            edited(&|request| request["configs"] = json!(["default"])),
            "a narrowed replay (default) cannot record: the record beside the tables is read back as a green full-replay base for every settlement configuration",
        ),
        (
            edited(&|request| request["configs"] = json!(["default", "ss04"])),
            "a narrowed replay (default, ss04) cannot record",
        ),
        (
            edited(&|request| request["configs"] = json!(["default", "ss03", "ss04"])),
            "a narrowed replay (default, ss03, ss04) cannot record",
        ),
        (
            edited(&|request| request["configs"] = json!(["default", "ss03", "ss03"])),
            "configs",
        ),
        (
            edited(&|request| request["kernel"] = json!("ams-kernel")),
            "kernel is \"ams-kernel\", a bare name",
        ),
        (edited(&unlisted), "runes holds no digest of qsMay"),
        (edited(&|request| request["runes"] = json!({})), "runes"),
        (
            edited(&|request| request["max_length"] = json!(0)),
            "max_length",
        ),
        (
            edited(&|request| request["max_length"] = json!(2.0)),
            "max_length",
        ),
        (
            edited(&|request| request["threads"]["walks"] = json!(0)),
            "threads.walks",
        ),
        (
            edited(&|request| request["seconds"]["walk"] = json!(0)),
            "seconds.walk",
        ),
        (
            edited(&|request| request["structure"] = json!("5")),
            "structure",
        ),
        (
            edited(&|request| request["modes"] = json!(["--threads=1"])),
            "no mode flag",
        ),
        (edited(&|request| request["more"] = json!(1)), "more"),
        (
            edited(&|request| request["inputs"] = json!("stamp-2")),
            "stamp-2",
        ),
        (
            edited(&|request| request["directory"] = json!(bench.stand.path("claims"))),
            "windows-default.tsv.gz.head",
        ),
        (
            edited(&|request| request["spec"] = json!(bench.stand.path("spec.json"))),
            "spec.json",
        ),
    ] {
        let failure = bench.failure(&request);
        assert!(failure.contains(said), "{said}: {failure}");
        assert!(bench.started().is_empty());
        assert_eq!(bench.summaries(), [false; 3]);
    }
    let twice = bench
        .request()
        .to_string()
        .replacen('{', "{\"max_length\":2,", 1);
    let mut command = bench.command("table-gates", &bench.request(), &[]);
    bench.stand.write("gates.json", &twice);
    let failure = failed(&command.output().expect("runs"));
    assert!(failure.contains("max_length"), "{failure}");
    // A head file that is not the one its head records is a table no build committed.
    let path = bench.stand.tables.join("windows-ss03.head.json.gz");
    std::fs::write(&path, "other").expect("writable");
    let failure = bench.failure(&bench.request());
    assert!(failure.contains("never committed"), "{failure}");
    assert!(bench.started().is_empty());
    for arguments in [
        &["a", "b"][..],
        &["--wrong", "a"],
        &["--plan", "--timings", "a"],
        &[],
    ] {
        let output = Command::new(BUILD)
            .arg("table-gates")
            .args(arguments)
            .output()
            .expect("runs");
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(text(&output.stderr).contains("table-gates <request>"));
    }
}

/// A summary that is a file the run reads or the counts file, however either is spelled, or that stands as a link or as no file, is refused before anything is written, and so is a staging name that is one the run reads.
#[test]
fn an_output_that_is_also_an_input_is_refused() {
    let bench = Bench::new("own-outputs");
    let tables = &bench.stand.tables;
    let refusal = |request: &Value| {
        let read: Vec<PathBuf> = ["mini.json", "shipped"]
            .map(|name| bench.stand.root.join(name))
            .into();
        let before: Vec<Vec<u8>> = read
            .iter()
            .map(|path| std::fs::read(path).expect("there"))
            .collect();
        let failure = bench.failure(request);
        assert!(bench.started().is_empty());
        for (path, held) in read.iter().zip(before) {
            assert_eq!(std::fs::read(path).expect("there"), held);
        }
        failure
    };
    for name in SUMMARIES {
        let path = tables.join(name);
        // A hard link to the dump, which another name reaches too.
        std::fs::hard_link(bench.stand.root.join("mini.json"), &path).expect("linkable");
        let failure = refusal(&bench.request());
        assert!(failure.contains("are one file"), "{failure}");
        std::fs::remove_file(&path).expect("there");
        // One to a table the kernels read, which this process does not.
        std::fs::hard_link(tables.join("settlement-ss03.tsv"), &path).expect("linkable");
        let failure = refusal(&bench.request());
        assert!(
            failure.contains("ss03's tables") && failure.contains("are one file"),
            "{failure}"
        );
        std::fs::remove_file(&path).expect("there");
        std::os::unix::fs::symlink(bench.stand.root.join("shipped"), &path).expect("linkable");
        let failure = refusal(&bench.request());
        assert!(failure.contains("is not a regular file"), "{failure}");
        std::fs::remove_file(&path).expect("there");
        std::fs::create_dir(&path).expect("makeable");
        let failure = refusal(&bench.request());
        assert!(failure.contains("is not a regular file"), "{failure}");
        std::fs::remove_dir(&path).expect("there");
        // The dump by the summary's own name, through another spelling of the directory.
        std::fs::copy(bench.stand.root.join("mini.json"), &path).expect("copies");
        let mut request = bench.request();
        request["spec"] = json!(format!("{}/../tables/{name}", tables.display()));
        let failure = refusal(&request);
        assert!(failure.contains("are one file"), "{failure}");
        assert_eq!(std::fs::read_to_string(&path).expect("there"), MINI);
        std::fs::remove_file(&path).expect("there");
        let output = bench
            .command("table-gates", &bench.request(), &[])
            .env("AMS_OUTPUT_COUNTS", {
                std::fs::write(&path, "").expect("writable");
                &path
            })
            .output();
        let failure = failed(&output.expect("runs"));
        assert!(failure.contains("are one file"), "{failure}");
        std::fs::remove_file(&path).expect("there");
        // A counts file that is a link to the summary before there is one, which the count of the write would follow into it.
        let link = bench.gates("counts-link");
        std::os::unix::fs::symlink(&path, &link).expect("linkable");
        let output = bench
            .command("table-gates", &bench.request(), &[])
            .env("AMS_OUTPUT_COUNTS", &link)
            .output();
        let failure = failed(&output.expect("runs"));
        assert!(
            failure.contains("AMS_OUTPUT_COUNTS names") && failure.contains("link to no file"),
            "{failure}"
        );
        assert_eq!(bench.summaries(), [false; 3]);
        std::fs::remove_file(&link).expect("there");
    }
}

/// A stop while the replay and both walks run kills and reaps all three, writes no summary, and exits as the signal's number says.
#[test]
fn a_stop_kills_every_kernel() {
    for (name, number) in [("TERM", 15), ("INT", 2), ("HUP", 1)] {
        if ignored(name) {
            continue;
        }
        let bench = Bench::new(&format!("stop-{name}"));
        for at in [
            "replay-strings",
            "replay-emitted.default",
            "replay-emitted.ss03",
        ] {
            bench.put(
                &format!("at.{at}"),
                "echo >\"$here/ready.$name\"\nexec sleep 60\n",
            );
        }
        let mut request = bench.request();
        request["threads"]["walks"] = json!(2);
        let child = bench
            .command("table-gates", &request, &["--timings"])
            .spawn()
            .expect("runs");
        until("three kernels to run", || {
            [
                "replay-strings",
                "replay-emitted.default",
                "replay-emitted.ss03",
            ]
            .iter()
            .all(|at| bench.gates(&format!("ready.{at}")).exists())
        });
        let sent = Command::new("kill")
            .args([&format!("-{name}"), &child.id().to_string()])
            .status();
        assert!(sent.expect("kill runs").success());
        let began = Instant::now();
        let output = ended(child);
        assert!(began.elapsed() < Duration::from_secs(10));
        assert_eq!(
            output.status.code(),
            Some(128 + number),
            "{}",
            text(&output.stderr)
        );
        assert_eq!(text(&output.stdout), "");
        assert_eq!(bench.gone(), 3);
        assert_eq!(bench.summaries(), [false; 3]);
    }
}

/// Runs `verb` over `request` with a stderr that is full by the time the kernel `asked` answers, so that the run waits to print the line that follows it, stops the run there, and returns how it ended with the lines it printed. With `drained` the line is taken once the stop is recorded, and the run goes on to its next step.
fn stopped_at_a_line(
    bench: &Bench,
    verb: &str,
    request: &Value,
    asked: &str,
    drained: bool,
) -> (Output, String) {
    let _ = std::fs::remove_file(bench.gates("go"));
    let held = format!("at.{asked}");
    bench.put(&held, "until [ -f \"$here/go\" ]; do sleep 0.05; done\n");
    let (mut reader, writer) = std::io::pipe().expect("a pipe");
    let mut filler = writer.try_clone().expect("another end");
    let child = bench
        .command(verb, request, &["--timings"])
        .stderr(writer)
        .spawn()
        .expect("runs");
    // The pipe is filled while the kernel works.
    until("the kernel to run", || {
        std::fs::read_to_string(bench.gates("started"))
            .is_ok_and(|started| started.lines().any(|name| name == asked))
    });
    if asked.starts_with("replay-emitted") {
        until("the other sequence to end", || {
            bench.summary(SUMMARIES[1]).is_some()
        });
        std::thread::sleep(Duration::from_millis(500));
    }
    let (filled, done) = (
        Arc::new(AtomicUsize::new(0)),
        Arc::new(AtomicBool::new(false)),
    );
    let (count, stop) = (Arc::clone(&filled), Arc::clone(&done));
    std::thread::spawn(move || {
        while !stop.load(Ordering::SeqCst) && filler.write_all(&[0; 512]).is_ok() {
            count.fetch_add(1, Ordering::SeqCst);
        }
    });
    let mut last = usize::MAX;
    until("the pipe to fill", || {
        std::thread::sleep(Duration::from_millis(100));
        let now = filled.load(Ordering::SeqCst);
        std::mem::replace(&mut last, now) == now
    });
    bench.put("go", "");
    bench.gone();
    // The line's wait begins a second before the stop's own.
    std::thread::sleep(Duration::from_secs(1));
    let sent = Command::new("kill")
        .args(["-TERM", &child.id().to_string()])
        .status();
    assert!(sent.expect("kill runs").success());
    let mut lines = vec![0; 512];
    if drained {
        std::thread::sleep(Duration::from_secs(1));
        done.store(true, Ordering::SeqCst);
        lines.clear();
        reader.read_to_end(&mut lines).expect("read");
    }
    let output = ended(child);
    if !drained {
        let read = reader.read(&mut lines).expect("read");
        lines.truncate(read);
    }
    lines.retain(|byte| *byte != 0);
    std::fs::remove_file(bench.gates(&held)).expect("there");
    (output, text(&lines))
}

/// A stop is what each command says it ended by, though what fails after it is a line no reader takes.
#[test]
fn a_stop_while_a_line_waits_for_its_reader_is_told_as_the_stop() {
    if ignored("TERM") {
        return;
    }
    let bench = Bench::new("full-stderr");
    let mut gates = bench.request();
    // No walk, whose lines would come beside the replay's.
    gates["shipped"] = Value::Null;
    for (verb, mut request, asked) in [
        ("table-gates", gates, "replay-strings"),
        ("ligature-outgoing", bench.outgoing(), "ligature-outgoing"),
    ] {
        // Shorter than the stop's own wait, so the line's is the first to end.
        request["seconds"]["grace"] = json!(3.0);
        let (output, lines) = stopped_at_a_line(&bench, verb, &request, asked, false);
        assert_eq!(output.status.code(), Some(143), "{verb}");
        assert_eq!(text(&output.stdout), "");
        assert_eq!(bench.summary(SUMMARIES[1]), None);
        assert!(lines.starts_with("[phase] "), "{lines}");
    }
}

/// A run that is stopped between a kernel's answer and what follows from it writes no summary of that answer, and gives none of its own.
#[test]
fn a_stop_after_a_kernel_s_answer_records_nothing_of_it() {
    if ignored("TERM") {
        return;
    }
    for (place, asked) in ["replay-strings", "witness-rules", "replay-emitted.ss03"]
        .into_iter()
        .enumerate()
    {
        let bench = Bench::new(&format!("unrecorded-{place}"));
        let mut request = bench.request();
        if place < 2 {
            request["shipped"] = Value::Null;
        }
        let (output, lines) = stopped_at_a_line(&bench, "table-gates", &request, asked, true);
        assert_eq!(output.status.code(), Some(143), "{lines}");
        assert_eq!(text(&output.stdout), "");
        // The line the stop found waiting was printed.
        assert!(
            lines.contains(&format!("[t] stand_in[{asked}]")),
            "{asked}: {lines}"
        );
        assert!(
            lines.ends_with("ams-build: stopped by SIGTERM\n"),
            "{lines}"
        );
        let written = [0, 1, 2].map(|summary| summary < place);
        assert_eq!(bench.summaries(), written, "{asked}");
    }
    let bench = Bench::new("unrecorded-outgoing");
    let request = bench.outgoing();
    let (output, lines) = stopped_at_a_line(
        &bench,
        "ligature-outgoing",
        &request,
        "ligature-outgoing",
        true,
    );
    assert!(lines.contains("[t] ligature_outgoing "), "{lines}");
    assert_eq!(output.status.code(), Some(143), "{lines}");
    assert_eq!(text(&output.stdout), "");
}

/// A pipe where a file the run reads must be, which nobody writes, is refused and not waited on.
#[test]
fn a_pipe_in_place_of_a_file_is_refused() {
    let bench = Bench::new("pipes");
    let pipe = |path: &std::path::Path| {
        let made = Command::new("mkfifo").arg(path).status();
        assert!(made.expect("mkfifo runs").success());
    };
    for name in [
        "windows-ss03.tsv.gz.head",
        "windows-ss03.head.json.gz",
        "windows-ss03.tsv.gz.0.base",
        "settlement-ss03.tsv",
    ] {
        let path = bench.stand.tables.join(name);
        let kept = std::fs::read(&path).expect("there");
        std::fs::remove_file(&path).expect("there");
        pipe(&path);
        let failure = bench.failure(&bench.request());
        assert!(
            failure.contains(&format!("{name}: not a regular file")),
            "{failure}"
        );
        assert!(bench.summary(SUMMARIES[2]).is_none());
        std::fs::remove_file(&path).expect("there");
        std::fs::write(&path, kept).expect("writable");
    }
    let mut request = bench.request();
    let lock = bench.stand.root.join("lock-pipe");
    pipe(&lock);
    request["relink_lock"] = json!(lock);
    let failure = bench.failure(&request);
    assert!(
        failure.contains("lock-pipe: not a regular file"),
        "{failure}"
    );
    assert!(bench.started().is_empty());
    bench.answer(&bench.request());
}

/// The answer says what each stage came to, so a run that was given no shipped order to walk, or whose replay kept the witnesses from running, reads as no full pass, though an earlier run's summaries stand.
#[test]
fn the_answer_says_which_stages_ran() {
    let bench = Bench::new("stages");
    let stages = |replay: &str, witnesses: &str, shipped: &str| json!({"replay": replay, "witnesses": witnesses, "shipped_order": shipped});
    let (answer, _) = bench.answer(&bench.request());
    assert_eq!(answer["stages"], stages("passed", "passed", "passed"));
    assert_eq!(bench.summaries(), [true; 3]);
    // Nothing moved, so the replay has no text to walk.
    let mut request = bench.request();
    request["shipped"] = Value::Null;
    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["refused"], Value::Null);
    assert_eq!(answer["stages"], stages("passed", "passed", "not run"));
    assert_eq!(bench.summaries(), [true; 3]);
    bench.witness("ss03", 0, &["rule 0 does not fire"]);
    let (answer, _) = bench.answer(&bench.request());
    assert_eq!(answer["stages"], stages("passed", "refused", "passed"));
    std::fs::remove_file(bench.stand.tables.join(SUMMARIES[0])).expect("there");
    bench.put(
        "at.replay-strings",
        "echo 'string replay disagreement' >&2\nexit 3\n",
    );
    bench.put("at.replay-emitted.default", "echo broken >&2\nexit 1\n");
    let (answer, _) = bench.answer(&bench.request());
    assert_eq!(answer["stages"], stages("refused", "not run", "failed"));
}

/// The walks' kernels start with a limit on open descriptors that is raised, where the run was started under a low one, since a head may list more parts than it leaves room for.
#[test]
fn the_walks_raise_the_limit_on_descriptors() {
    let bench = Bench::new("descriptors");
    bench.put("at.replay-emitted.default", "ulimit -Sn >\"$here/limit\"\n");
    bench
        .stand
        .write("gates.json", &bench.request().to_string());
    let output = Command::new("sh")
        .args([
            "-c",
            "ulimit -Sn 128; exec \"$0\" table-gates \"$1\"",
            BUILD,
        ])
        .arg(bench.stand.path("gates.json"))
        .output();
    answered(&output.expect("runs"));
    let limit = bench.seen("limit");
    assert!(
        limit.trim() == "unlimited" || limit.trim().parse::<u64>().expect("a count") > 128,
        "{limit}"
    );
}

/// A kernel that runs past its stage's limit is killed and reaped, one that has closed its pipes and lives on included, and one that does not read what it is fed.
#[test]
fn every_kernel_has_its_limit() {
    let bench = Bench::new("limits");
    for (name, limit) in [
        ("replay-strings", "replay"),
        ("witness-rules", "witnesses"),
        ("replay-emitted.ss03", "walk"),
    ] {
        for script in [
            "exec sleep 60\n",
            "cat \"$here/answer.$name\"\nexec >&- 2>&-\nexec sleep 60\n",
        ] {
            bench.put(&format!("at.{name}"), script);
            let mut request = bench.request();
            request["seconds"][limit] = json!(1.0);
            request["seconds"]["grace"] = json!(5);
            let began = Instant::now();
            let failure = bench.failure(&request);
            assert!(began.elapsed() < Duration::from_secs(20));
            let verb = name.split('.').next().expect("a verb");
            assert!(failure.contains(verb), "{failure}");
            assert!(failure.contains("within 1"), "{failure}");
            bench.gone();
        }
        bench.put(&format!("at.{name}"), "");
    }
    // It never opens the parts it is given, so what is written to them has no reader.
    let kernel = bench.seen("kernel.sh");
    let shell = kernel.lines().next().expect("a first line").to_owned();
    bench.put(
        "kernel.sh",
        &format!("{shell}\necho $$ >>\"$(dirname \"$0\")/pids\"\nexec sleep 60\n"),
    );
    let mut request = bench.request();
    for limit in ["replay", "witnesses", "walk"] {
        request["seconds"][limit] = json!(1);
    }
    bench.failure(&request);
    bench.gone();
}

const OUTGOING_REFUSAL: &str = "{\"mismatch\":{\"ligature\":\"qsTea_qsOy\",\"stance\":\"sole\",\"source\":\"qsOy\",\"source_stance\":\"sole\",\"config\":\"ss03\",\"left\":\"edge\",\"right\":[\"qsPea\",\"qsPea\",\"edge\",\"edge\"],\"expected\":\"x-height\",\"actual\":null}}\n";

impl Bench {
    /// Writes the rune files of the mini fixture's ligatures, and returns the outgoing check's request.
    fn outgoing(&self) -> Value {
        let runes = self.stand.root.join("runes");
        std::fs::create_dir_all(&runes).expect("makeable");
        for (rune, text) in [
            (
                "qsTea_qsOy",
                "stances:\n  sole:\n    outgoing:\n      stance: sole\n",
            ),
            (
                "qsDay_qsUtter",
                "stances:\n  full: {}\n  half:\n    outgoing:\n      exception: redrawn\n",
            ),
        ] {
            std::fs::write(runes.join(format!("{rune}.yaml")), text).expect("writable");
        }
        self.put(
            "answer.ligature-outgoing",
            &format!("{{\"mappings\":2,\"windows\":{OUTGOING_WINDOWS}}}\n"),
        );
        json!({
            "format": "ams-ligature-outgoing-request/1",
            "kernel": self.gates("kernel.sh"),
            "relink_lock": self.stand.path("relink.lock"),
            "spec": self.stand.path("mini.json"),
            "runes": runes,
            "configs": ["default", "ss03", "ss10", "ss99"],
            "threads": 3,
            "modes": ["--follower-prefer-slots-off"],
            "seconds": {"kernel": 60, "relink": 10, "grace": 20},
        })
    }
}

/// The outgoing check sends the kernel the mappings of the rune files and the configurations it visits, prints its line and answers the counts, or the refusal, which prints no line.
#[test]
fn the_outgoing_check_asks_for_every_mapping() {
    let bench = Bench::new("outgoing");
    let request = bench.outgoing();
    let run = |flags: &[&str]| {
        let mut command = bench.command("ligature-outgoing", &request, flags);
        ended(command.spawn().expect("runs"))
    };
    let (answer, lines) = answered(&run(&["--timings"]));
    assert_eq!(answer["format"], "ams-ligature-outgoing/1");
    assert_eq!(answer["refused"], Value::Null);
    assert_eq!(
        (&answer["mappings"], &answer["windows"]),
        (&json!(2), &json!(OUTGOING_WINDOWS))
    );
    assert_eq!(answer["configurations"], json!(["default", "ss03"]));
    assert_eq!(answer["overlay_configurations"], json!(["ss10"]));
    assert_eq!(lines[0], "[phase] ligature_outgoing");
    assert_eq!(answer["lines"], json!([lines[1]]));
    assert_eq!(
        masked(&lines[1..]),
        ["[t] ligature_outgoing mappings=2 windows=3600"]
    );
    assert_eq!(
        bench.seen("seen.ligature-outgoing.stdin"),
        "{\"format\":\"ams-outgoing-request/1\",\"configs\":[\"default\",\"ss03\"],\"mappings\":[{\"ligature\":\"qsTea_qsOy\",\"stance\":\"sole\",\"source\":\"sole\",\"exceptions\":[],\"replacements\":{}},{\"ligature\":\"qsDay_qsUtter\",\"stance\":\"full\",\"source\":null,\"exceptions\":[],\"replacements\":{}}]}\n"
    );
    assert_eq!(bench.seen("seen.ligature-outgoing.spec"), MINI);
    let given = bench.seen("arguments.ligature-outgoing");
    let given: Vec<&str> = given.lines().collect();
    assert_eq!(
        given[2..],
        ["-", "--threads=3", "--follower-prefer-slots-off"]
    );

    bench.stand.write("canned.json", "canned\n");
    let canned = format!("--settle-answers={}", bench.stand.path("canned.json"));
    let (_, lines) = answered(&run(&[&canned]));
    assert!(lines.is_empty());
    assert_eq!(bench.seen("seen.ligature-outgoing.answers"), "canned\n");

    bench.put("answer.ligature-outgoing", OUTGOING_REFUSAL);
    let (answer, lines) = answered(&run(&["--timings"]));
    assert_eq!(
        refused(&answer),
        (
            "LigatureOutgoingError",
            "qsTea_qsOy.stances.sole.outgoing: lost x-height junction from qsOy.sole under ss03; left=edge, right=[qsPea qsPea edge edge]"
        )
    );
    assert_eq!(answer["refused"]["bucket"], Value::Null);
    assert_eq!(
        (&answer["mappings"], &answer["windows"]),
        (&Value::Null, &Value::Null)
    );
    assert_eq!(lines, ["[phase] ligature_outgoing"]);
    assert_eq!(answer["lines"], json!([]));
}

/// An outgoing check that cannot be asked whole, whose kernel fails, says too little or runs on, or that is stopped, answers nothing.
#[test]
fn an_outgoing_check_that_does_not_run_whole_fails() {
    let bench = Bench::new("outgoing-fails");
    let request = bench.outgoing();
    let failure = |request: &Value| {
        let mut command = bench.command("ligature-outgoing", request, &["--timings"]);
        failed(&ended(command.spawn().expect("runs")))
    };
    let mut other = request.clone();
    other["configs"] = json!(["ss10", "ss99"]);
    assert!(failure(&other).contains("no configuration of ss10, ss99"));
    other = request.clone();
    other["runes"] = json!(bench.stand.path("claims"));
    assert!(failure(&other).contains("qsTea_qsOy.yaml: "));
    // A rune file that never ends, here a pipe with a writer that writes nothing, is given up.
    let pipe = bench.stand.root.join("runes/qsTea_qsOy.yaml");
    std::fs::remove_file(&pipe).expect("there");
    let made = Command::new("mkfifo").arg(&pipe).status();
    assert!(made.expect("mkfifo runs").success());
    let writer = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(&pipe);
    other = request.clone();
    other["seconds"]["grace"] = json!(0.5);
    assert!(failure(&other).contains("did not end within 0.5 seconds"));
    drop(writer);
    std::fs::remove_file(&pipe).expect("there");
    bench.outgoing();
    assert!(bench.started().is_empty());

    bench.put(
        "answer.ligature-outgoing",
        "{\"mappings\":1,\"windows\":8}\n",
    );
    assert!(failure(&request).contains("counted 1 mappings where 2 were sent"));
    for windows in ["4", "3599", "3601", "9223372036854775808"] {
        let answer = format!("{{\"mappings\":2,\"windows\":{windows}}}\n");
        bench.put("answer.ligature-outgoing", &answer);
        let said = format!(
            "counted {windows} windows over 2 mappings under 2 configurations, which have 3600"
        );
        assert!(failure(&request).contains(&said));
    }
    bench.put("answer.ligature-outgoing", "");
    assert!(failure(&request).contains("other than one line"));
    bench.outgoing();
    bench.put("at.ligature-outgoing", "echo stray >&2\n");
    assert!(failure(&request).contains("stderr on a clean ligature-outgoing exit: stray"));
    bench.put("at.ligature-outgoing", "echo broken >&2\nexit 1\n");
    assert_eq!(
        failure(&request),
        "ams-build: the kernel exited 1 on ligature-outgoing: broken"
    );
    bench.put("at.ligature-outgoing", "kill -KILL $$\n");
    assert!(failure(&request).contains("exited -9 on ligature-outgoing"));

    let usage = Command::new(BUILD).arg("ligature-outgoing").output();
    assert_eq!(usage.expect("runs").status.code(), Some(2));

    let sleeps = "cat \"$here/answer.$name\"\nexec >&- 2>&-\nexec sleep 60\n";
    bench.put("at.ligature-outgoing", sleeps);
    other = request.clone();
    other["seconds"]["kernel"] = json!(1);
    assert!(failure(&other).contains("within 1"));
    bench.gone();

    bench.put(
        "at.ligature-outgoing",
        "echo >\"$here/ready\"\nexec sleep 60\n",
    );
    if ignored("TERM") {
        return;
    }
    let mut command = bench.command("ligature-outgoing", &request, &[]);
    let child = command.spawn().expect("runs");
    until("the kernel to run", || bench.gates("ready").exists());
    let sent = Command::new("kill")
        .args(["-TERM", &child.id().to_string()])
        .status();
    assert!(sent.expect("kill runs").success());
    let output = ended(child);
    assert_eq!(output.status.code(), Some(143));
    assert_eq!(text(&output.stdout), "");
    assert_eq!(bench.gone(), 1);
}
