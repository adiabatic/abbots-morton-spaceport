//! `ams-build run` through its command line (the module docs of [`run_build`](../src/run_build.rs) specify the request, the run, the order of its reds, the lines and the answer), over stand-ins for the kernel's five subcommands: the tables a build is served are the kern inventory's `mini-kernable` fixture, so the glyph chain beside them compiles a real font. A run's files are held to what `build-tables`, `after-tables` and `table-gates` write over the same requests, each in a process of its own. The hooks in the stand-ins hold one stage until another has come to some point, so that no test here waits for a race to fall one way. `engine/test_run_build_exec.py` runs the real kernel through this command. No stand-in ends by a signal that makes macOS write a crash report.

#[path = "support/after_tables.rs"]
mod after_tables;
mod support;
#[allow(dead_code)]
#[path = "support/table_build.rs"]
mod table_build;

use std::collections::BTreeMap;
use std::io::Read;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Output, Stdio};
use std::time::{Duration, Instant};

use after_tables::{FIXTURE, LEFTOVER, path_text};
use serde_json::{Value, json};
use support::{manifest, read};
use table_build::Stand;

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const GATES: &str = include_str!("fixtures/table-gates/kernel.sh");
/// Sends each subcommand to the stand-in that answers it, both in this process, so its pid is the one the driver holds.
const DISPATCH: &str = "here=$(dirname \"$0\")\ncase $1 in\nbuild-tables)\n    echo $$ >>\"$here/pids\"\n    echo \"$1\" >>\"$here/started\"\n    . \"$here/tables.sh\"\n    ;;\n*) . \"$here/gates.sh\" ;;\nesac\n";
const CONFIGS: [&str; 2] = ["default", "ss03"];
/// The stamp the fixture's head lines carry.
const STAMP: &str = "kern-inventory-cli";
const STAGES: [&str; 7] = [
    "outgoing",
    "tables",
    "packing",
    "replay",
    "witnesses",
    "shipped_order",
    "glyph_chain",
];
const PIPELINE: &str = "pipeline_summary.json";
const READBACK: &str = "readback_summary.json";
const REPLAY: &str = "replay_summary.json";
const WITNESS: &str = "witness_summary.json";
const EMITTED: &str = "emitted_order_summary.json";
const FONT: &str = "Senior-Regular.otf";
const KERN_CLASSES: &str = "kern-classes.json";
/// The texts of up to two of the fixture's twelve symbols.
const TEXTS: u64 = 12 + 12 * 12;
/// The windows of the outgoing check over two mappings and two configurations: each pair of the fixture's eleven runes and four boundaries, after each of the four boundaries.
const OUTGOING_WINDOWS: u64 = 2 * 2 * 15 * 15 * 4;
/// A stand-in that notes it has begun and then never ends.
const HANGS: &str = "echo >\"$here/ready.$name\"\nexec sleep 60\n";

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

/// The rules the fixture's head line for `config` holds.
fn head_rules(config: &str) -> Vec<Value> {
    let line = read(&manifest(FIXTURE).join(format!("head-{config}.txt")));
    let head = line.split_once('\t').expect("a marker").1;
    let head: Value = serde_json::from_str(head).expect("JSON");
    head["rules"].as_array().expect("a list").clone()
}

fn rules(config: &str) -> usize {
    head_rules(config).len()
}

/// The rows of `config`'s settlement table, as the kernel writes the rules of its head line.
fn settlement_rows(config: &str) -> String {
    let joined = |labels: &Value, by: &str| {
        let labels = labels.as_array().expect("a list").iter();
        let labels: Vec<&str> = labels.map(|label| label.as_str().expect("text")).collect();
        labels.join(by)
    };
    let row = |rule: &Value| {
        let slots = (1..6).map(|slot| match &rule[slot] {
            Value::Null => "-".to_owned(),
            members => joined(members, " "),
        });
        let label = |place: usize| rule[place].as_str().expect("text").to_owned();
        let joint = if rule[8] == json!(true) { "joint" } else { "-" };
        let mut fields = vec![label(0)];
        fields.extend(slots);
        fields.extend([label(6), joint.to_owned(), joined(&rule[7], "; ")]);
        fields.join("\t") + "\n"
    };
    head_rules(config).iter().map(row).collect()
}

struct Bench {
    stand: Stand,
}

impl Bench {
    fn new(name: &str) -> Self {
        let stand = Stand::new(&support::scratch("run_build", name), &CONFIGS);
        let bench = Self { stand };
        let served = read(&bench.at("kernel.sh"));
        let shell = served.lines().next().expect("a first line").to_owned();
        bench.put("tables.sh", &served);
        bench.put("gates.sh", GATES);
        bench.put("kernel.sh", &format!("{shell}\n{DISPATCH}"));
        let fixture = manifest(FIXTURE);
        bench.put("spec.json", &read(&fixture.join("spec.json")));
        after_tables::sources(&bench.stand.root);
        bench.serve(STAMP, &[]);
        let line = |config: &str| json!({"config": config, "texts": TEXTS, "windows": 7, "skipped": 0, "symbols": 12, "groups": []});
        bench.put(
            "answer.replay-strings",
            &format!("{}\n{}\n", line("default"), line("ss03")),
        );
        bench.witness(0);
        for config in CONFIGS {
            let walk = json!({"config": config, "rows": 8, "checked_per_member": 0, "open_rows": 3, "continued": 1});
            bench.put(
                &format!("answer.replay-emitted.{config}"),
                &format!("{walk}\n"),
            );
        }
        bench
    }

    /// Serves the fixture's tables stamped `stamp`, and a segment of `moved`.
    fn serve(&self, stamp: &str, moved: &[&str]) {
        self.stand
            .serve(stamp, &[&"qsPea\t-\t-\t-\t-\t-\tqsPea\n".repeat(8)], moved);
        for config in CONFIGS {
            let fixture = manifest(FIXTURE);
            let line = read(&fixture.join(format!("head-{config}.txt"))).replacen(STAMP, stamp, 1);
            for payload in ["base", "segment"] {
                let name = format!("{config}.{payload}");
                let served = read(&self.at(&name));
                let rows = served.split_once('\n').expect("a head line").1;
                self.put(&name, &format!("{line}{rows}"));
            }
            self.put(
                &format!("{config}.joins"),
                &read(&fixture.join(format!("joins-{config}.tsv"))),
            );
            // The stand's own table is the comment, the column line and one rule.
            let name = format!("{config}.settlement");
            let served = read(&self.at(&name));
            let row = served.find("qsPea").expect("a row");
            self.put(
                &name,
                &format!("{}{}", &served[..row], settlement_rows(config)),
            );
        }
    }

    /// Answers the witnesses with `failed` of `default`'s rules not fired.
    fn witness(&self, failed: usize) {
        let answers = CONFIGS.map(|config| {
            let rules = rules(config);
            let failed = if config == "default" { failed } else { 0 };
            let failures = vec![format!("{config} rule 0 (qsPea): qsPea"); failed];
            let row = json!({"config": config, "rules": rules, "witnessed": rules - failed, "guards": 0, "failures": failures});
            format!("{row}\n")
        });
        self.put("answer.witness-rules", &answers.concat());
    }

    fn at(&self, name: &str) -> PathBuf {
        self.stand.root.join(name)
    }

    fn put(&self, name: &str, text: &str) {
        self.stand.write(name, text);
    }

    /// Has `verb` run `script` before it answers.
    fn hook(&self, verb: &str, script: &str) {
        self.stand.at(verb, script);
    }

    /// Shell that waits until `path` under the bench is there.
    fn after(&self, path: &str) -> String {
        format!(
            "until [ -e '{}' ]; do sleep 0.02; done\n",
            path_text(&self.at(path))
        )
    }

    fn outgoing(&self) -> Value {
        let runes = self.at("runes");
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
            "kernel": self.stand.path("kernel.sh"),
            "relink_lock": self.stand.path("relink.lock"),
            "spec": self.stand.path("spec.json"),
            "runes": self.stand.path("runes"),
            "configs": ["default", "ss10", "ss03"],
            "threads": 2,
            "modes": [],
            "seconds": {"kernel": 60, "relink": 10, "grace": 20},
        })
    }

    fn gates_request(&self, stamp: &str) -> Value {
        let spec: Value = serde_json::from_str(&read(&self.at("spec.json"))).expect("JSON");
        let runes = spec["runes"].as_object().expect("the dump's runes").keys();
        let digests: serde_json::Map<String, Value> = runes
            .map(|rune| (rune.clone(), json!("a".repeat(64))))
            .collect();
        json!({
            "format": "ams-table-gates-request/1",
            "kernel": self.stand.path("kernel.sh"),
            "relink_lock": self.stand.path("relink.lock"),
            "spec": self.stand.path("spec.json"),
            "directory": self.stand.tables,
            "configs": CONFIGS,
            "settlement_configs": CONFIGS,
            "inputs": stamp,
            "structure": "5".repeat(64),
            "runes": digests,
            "max_length": 2,
            "shipped": null,
            "threads": {"replay": 4, "witnesses": 3, "walks": 1},
            "modes": [],
            "seconds": {"replay": 60, "witnesses": 60, "walk": 60, "relink": 10, "grace": 20},
        })
    }

    /// The request of a whole run stamped `stamp`.
    fn request(&self, stamp: &str) -> Value {
        let tables = &self.stand.tables;
        let entries = CONFIGS.map(|config| support::table_entry(tables, config));
        let mut after = after_tables::request(&self.stand.root, tables, stamp, &entries);
        after["ship"] = Value::Null;
        json!({
            "format": "ams-run-build-request/1",
            "outgoing": self.outgoing(),
            "tables": self.stand.request(stamp),
            "gates": self.gates_request(stamp),
            "after_tables": after,
            "seconds": {"chain": 60},
        })
    }

    fn command(&self, verb: &str, arguments: &[&str]) -> Command {
        let mut command = Command::new(BUILD);
        command
            .arg(verb)
            .args(arguments)
            .env_remove("AMS_CYCLE_RUN")
            .env_remove("AMS_OUTPUT_COUNTS")
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        command
    }

    /// Starts a run of `request`, with nothing left of the last one's notes.
    fn start(&self, request: &Value) -> Child {
        for entry in std::fs::read_dir(&self.stand.root).expect("lists") {
            let entry = entry.expect("lists");
            let name = entry.file_name().into_string().expect("Unicode");
            if ["pids", "started"].contains(&&*name) || name.starts_with("ready.") {
                std::fs::remove_file(entry.path()).expect("removable");
            }
        }
        self.put("request.json", &request.to_string());
        let mut command = self.command("run", &[&self.stand.path("request.json")]);
        command.spawn().expect("runs")
    }

    fn run(&self, request: &Value) -> Output {
        ended(self.start(request))
    }

    /// Runs a build that ends with an answer, and returns it and the lines on stderr. An absent key reads as null, so the answer is held to hold every one.
    fn answer(&self, request: &Value) -> (Value, Vec<String>) {
        let (answer, lines) = answered(&self.run(request));
        let keys = |value: &Value| {
            let held = value.as_object().expect("an object").keys();
            held.cloned().collect::<Vec<String>>()
        };
        let mut whole = [
            "format", "red", "stages", "replaced", "summary", "outgoing", "tables", "lines",
            "phases", "peaks", "pending",
        ];
        whole.sort_unstable();
        let mut held = keys(&answer);
        held.sort_unstable();
        assert_eq!(held, whole);
        let mut held = keys(&answer["peaks"]);
        held.sort_unstable();
        assert_eq!(
            held,
            [
                "driver",
                "outgoing",
                "replay",
                "tables",
                "walks",
                "witnesses"
            ]
        );
        (answer, lines)
    }

    /// Runs a build that must go red, holds what every red answers and leaves, and returns the red.
    fn red(&self, request: &Value) -> Value {
        let (answer, _) = self.answer(request);
        self.red_of(&answer)
    }

    fn red_of(&self, answer: &Value) -> Value {
        let stage = answer["red"]["stage"].as_str().expect("a red");
        let found = answer["red"]["class"] != Value::Null;
        let came_to = if found { "refused" } else { "failed" };
        assert_eq!(answer["stages"][stage], came_to, "{answer}");
        assert_eq!(answer["summary"], Value::Null);
        assert_eq!(answer["pending"], Value::Null);
        assert!(!self.table(PIPELINE).exists());
        self.whole();
        self.gone();
        answer["red"].clone()
    }

    fn table(&self, name: &str) -> PathBuf {
        self.stand.tables.join(name)
    }

    /// Puts a summary in the build's directory that reads as an earlier build's pass.
    fn earlier(&self) {
        std::fs::create_dir_all(&self.stand.tables).expect("makeable");
        for name in [PIPELINE, READBACK, WITNESS, EMITTED, REPLAY] {
            std::fs::write(self.table(name), "{\"earlier\": true}\n").expect("writable");
        }
    }

    /// Which of the summaries an earlier build put there still are.
    fn still(&self) -> Vec<&'static str> {
        [PIPELINE, READBACK, WITNESS, EMITTED, REPLAY]
            .into_iter()
            .filter(|name| {
                std::fs::read_to_string(self.table(name)).is_ok_and(|held| held.contains("earlier"))
            })
            .collect()
    }

    /// Holds that no file in the directory is one some writer left half done.
    fn whole(&self) {
        let left: Vec<String> = self
            .stand
            .files()
            .into_keys()
            .filter(|name| {
                name.contains(".partial") || name.contains(".tmp") || name.contains(".new")
            })
            .collect();
        assert!(left.is_empty(), "{left:?}");
    }

    /// The names of the stand-ins that started, sorted.
    fn started(&self) -> Vec<String> {
        let held = std::fs::read_to_string(self.at("started")).unwrap_or_default();
        let mut names: Vec<String> = held.lines().map(str::to_owned).collect();
        names.sort();
        names
    }

    /// Holds that every process the stand-ins noted is gone, a zombie included.
    fn gone(&self) {
        let pids = std::fs::read_to_string(self.at("pids")).unwrap_or_default();
        for pid in pids.lines() {
            until(&format!("process {pid} to go"), || {
                let probe = Command::new("kill")
                    .args(["-0", pid])
                    .stderr(Stdio::null())
                    .status();
                !probe.expect("kill runs").success()
            });
        }
    }

    /// Waits until the stand-in `name` hangs, and fails if the run ends first.
    fn hanging(&self, name: &str) {
        until(&format!("{name} to run"), || {
            self.at(&format!("ready.{name}")).exists()
        });
    }
}

/// The `stages` of a run that passed.
fn all_passed() -> Value {
    json!(
        STAGES
            .map(|stage| (stage, "passed"))
            .into_iter()
            .collect::<BTreeMap<_, _>>()
    )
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

/// Reads all `child` writes, whose answer is longer than a pipe holds, and waits for it to exit, killing it past half a minute, half of what a hanging stand-in sleeps.
fn ended(mut child: Child) -> Output {
    let streams: [Box<dyn Read + Send>; 2] = [
        Box::new(child.stdout.take().expect("piped")),
        Box::new(child.stderr.take().expect("piped")),
    ];
    let [stdout, stderr] = streams.map(|mut stream| {
        std::thread::spawn(move || {
            let mut held = Vec::new();
            stream.read_to_end(&mut held).expect("readable");
            held
        })
    });
    let deadline = Instant::now() + Duration::from_secs(30);
    let status = loop {
        if let Some(status) = child.try_wait().expect("waits") {
            break status;
        }
        if Instant::now() > deadline {
            let _ = child.kill();
            panic!("the command did not end within 30 seconds");
        }
        std::thread::sleep(Duration::from_millis(10));
    };
    Output {
        status,
        stdout: stdout.join().expect("read"),
        stderr: stderr.join().expect("read"),
    }
}

/// Whether a signal `name` is ignored here, which every process the tests start inherits.
fn ignored(name: &str) -> bool {
    Command::new("sh")
        .args(["-c", &format!("kill -{name} $$; exit 0")])
        .status()
        .expect("runs")
        .success()
}

fn signal(child: &Child, name: &str) {
    let sent = Command::new("kill")
        .args([&format!("-{name}"), &child.id().to_string()])
        .status();
    assert!(sent.expect("kill runs").success());
}

/// The labels of `lines`, a `[t]` line's and a `[phase]` line's first two words.
fn labels(lines: &[String]) -> Vec<String> {
    lines
        .iter()
        .map(|line| line.split(' ').take(2).collect::<Vec<&str>>().join(" "))
        .collect()
}

fn place(labels: &[String], label: &str) -> usize {
    labels
        .iter()
        .position(|held| held == label)
        .unwrap_or_else(|| panic!("no {label} in {labels:?}"))
}

/// The files of the build's directory, the gzip and JSON ones that hold a time or a claim left as they are: a stand-in's tables hold neither.
fn files(bench: &Bench) -> BTreeMap<String, Vec<u8>> {
    bench.stand.files()
}

/// One run writes, byte for byte, what the three subcommands write one after another over the same sections, and answers what their answers hold; a second one with nothing moved reuses the tables and changes no file but the record a table build retires and the replay's; one over other tables writes a segment.
#[test]
fn a_run_writes_what_the_subcommands_write() {
    let alone = Bench::new("whole");
    let apart = alone.request(STAMP);
    let ask = |verb: &str, arguments: &[&str], section: &Value| {
        alone.put("section.json", &section.to_string());
        let path = alone.stand.path("section.json");
        let output = alone
            .command(verb, &[arguments, &[&path]].concat())
            .output();
        answered(&output.expect("runs")).0
    };
    let built = ask("build-tables", &[], &apart["tables"]);
    let mut after = apart["after_tables"].clone();
    after["ship"] = json!(alone.stand.path("shipped"));
    let chained = ask("after-tables", &[&alone.stand.path("spec.json")], &after);
    let mut gates = apart["gates"].clone();
    gates["shipped"] = after["ship"].clone();
    let gated = ask("table-gates", &[], &gates);
    assert_eq!(gated["refused"], Value::Null);

    let theirs = files(&alone);

    // In the same directory, whose path the summaries hold.
    let bench = Bench::new("whole");
    let request = bench.request(STAMP);
    let (answer, lines) = bench.answer(&request);
    assert_eq!(answer["format"], "ams-run-build/1");
    assert_eq!(answer["red"], Value::Null);

    let own = files(&bench);
    assert_eq!(
        own.keys().collect::<Vec<_>>(),
        theirs.keys().collect::<Vec<_>>()
    );
    for (name, bytes) in &own {
        assert!(*bytes == theirs[name], "{name}");
    }
    assert_eq!(answer["summary"], chained["summary"]);
    assert_eq!(answer["stages"], all_passed());
    assert_eq!(answer["tables"]["configs"], built["configs"]);
    assert_eq!(answer["tables"]["reused"], false);
    assert_eq!(answer["pending"], built["pending"]);
    assert_eq!(
        answer["outgoing"],
        json!({"mappings": 2, "windows": OUTGOING_WINDOWS})
    );
    let phases = answer["phases"].as_array().expect("a list");
    let names: Vec<&Value> = phases.iter().map(|phase| &phase["name"]).collect();
    assert_eq!(
        names,
        ["glyph_chain", "font_intent", "readback", "kern_inventory"]
    );
    for phase in phases {
        assert!(phase["milliseconds"].is_u64() && phase["resident"].as_u64() > Some(0));
    }
    let peaks = &answer["peaks"];
    for child in ["outgoing", "tables", "replay", "witnesses", "driver"] {
        assert!(
            peaks[child]["resident"].as_u64() > Some(0),
            "{child}: {peaks}"
        );
    }
    assert_eq!(peaks["replay"]["walks"], 2);
    let walks = peaks["walks"].as_object().expect("an object");
    assert_eq!(walks.keys().collect::<Vec<_>>(), CONFIGS);
    let kept: Vec<String> = answer["lines"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|line| line.as_str().expect("a line").to_owned())
        .collect();
    assert_eq!(
        labels(&kept),
        ["[t] stand_in", "[t] kernel_build_tables", "[t] readback"]
    );
    assert!(kept.iter().all(|line| lines.contains(line)), "{lines:?}");

    let said = labels(&lines);
    assert_eq!(
        said[..3],
        [
            "[phase] ligature_outgoing",
            "[t] ligature_outgoing",
            "[phase] build_tables_total"
        ]
    );
    for (earlier, later) in [
        ("[t] kernel_build_tables", "[t] build_tables_total"),
        ("[t] build_tables_total", "[phase] replay_strings"),
        ("[t] replay_strings", "[phase] rule_witnesses"),
        ("[t] build_tables_total", "[phase] glyph_chain"),
        ("[phase] glyph_chain", "[phase] emitted_order"),
        ("[phase] emitted_order", "[t] emitted_order"),
        ("[t] glyph_chain", "[phase] readback"),
        ("[t] readback", "[phase] kern_inventory"),
    ] {
        assert!(place(&said, earlier) < place(&said, later), "{said:?}");
    }

    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["red"], Value::Null);
    let again = files(&bench);
    for (name, bytes) in &own {
        if name != REPLAY {
            assert!(again.get(name) == Some(bytes), "{name}");
        }
    }
    let record: Value = serde_json::from_slice(&again[REPLAY]).expect("JSON");
    assert_eq!(record["walked"], false);

    let settle = json!({
        "format": "ams-table-settle-request/1",
        "directory": bench.stand.tables,
        "pending": answer["pending"],
        "lines": bench.stand.lines(),
    });
    bench.put("settle.json", &settle.to_string());
    let path = bench.stand.path("settle.json");
    let settled = bench.command("build-tables", &["--settle", &path]).output();
    assert_eq!(
        answered(&settled.expect("runs")).0,
        json!({"format": "ams-table-settle/1", "recorded": true, "why": null})
    );
    let (answer, lines) = bench.answer(&request);
    assert_eq!(answer["tables"]["reused"], true);
    assert_eq!(answer["peaks"]["tables"], Value::Null);
    assert_eq!(answer["red"], Value::Null);
    assert!(!bench.started().contains(&"build-tables".to_owned()));
    assert!(place(&labels(&lines), "[t] build_tables_total") > 0);

    bench.serve("stamp-2", &["+\tqsTea\t-\t-\t-\t-\t-\tqsTea\n"]);
    for config in CONFIGS {
        let walk = json!({"config": config, "rows": 9, "checked_per_member": 0, "open_rows": 3, "continued": 1});
        bench.put(
            &format!("answer.replay-emitted.{config}"),
            &format!("{walk}\n"),
        );
    }
    let (answer, _) = bench.answer(&bench.request("stamp-2"));
    assert_eq!(answer["red"], Value::Null);
    assert_eq!(answer["tables"]["configs"][1]["route"], "segment");
    let segments: Vec<String> = files(&bench)
        .into_keys()
        .filter(|name| name.ends_with(".delta"))
        .collect();
    assert_eq!(segments.len(), CONFIGS.len(), "{segments:?}");
    for (config, name) in CONFIGS.iter().zip(&segments) {
        assert!(name.starts_with(&format!("windows-{config}.")), "{name}");
    }
}

/// A run with no outgoing section starts at the tables.
#[test]
fn a_run_may_leave_the_outgoing_check_to_its_caller() {
    let bench = Bench::new("no-outgoing");
    let mut request = bench.request(STAMP);
    request["outgoing"] = Value::Null;
    let (answer, lines) = bench.answer(&request);
    assert_eq!(
        (
            &answer["red"],
            &answer["outgoing"],
            &answer["peaks"]["outgoing"]
        ),
        (&Value::Null, &Value::Null, &Value::Null)
    );
    let mut stages = all_passed();
    stages["outgoing"] = json!("not run");
    assert_eq!(answer["stages"], stages);
    assert_eq!(lines[0], "[phase] build_tables_total");
}

/// The glyph chain runs to its last file but one while the replay is still walking, and the shipped order is walked beside both: the replay's stand-in waits for the inventory and for a walk, so a run of one branch after the other would reach the replay's limit. `pipeline_summary.json` waits for all of them.
#[test]
fn the_branches_run_beside_each_other() {
    let bench = Bench::new("overlap");
    let script = bench.after("tables/kern-inventory.json")
        + &bench.after("seen.replay-emitted.ss03.stdin")
        + &format!(
            "sleep 0.3\nif [ -e '{}' ]; then echo early >&2; exit 1; fi\n",
            path_text(&bench.table(PIPELINE))
        );
    bench.hook("replay-strings", &script);
    let mut request = bench.request(STAMP);
    request["gates"]["seconds"]["replay"] = json!(20);
    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["red"], Value::Null, "{answer}");
    assert!(bench.table(PIPELINE).exists());
}

/// An outgoing finding, and an outgoing check that does not run to its end, end the run with the directory untouched and nothing else started.
#[test]
fn an_outgoing_red_changes_nothing() {
    let bench = Bench::new("outgoing-red");
    bench.earlier();
    let before = files(&bench);
    let request = bench.request(STAMP);
    bench.put(
        "answer.ligature-outgoing",
        "{\"mismatch\":{\"ligature\":\"qsTea_qsOy\",\"stance\":\"sole\",\"source\":\"qsOy\",\"source_stance\":\"sole\",\"config\":\"ss03\",\"left\":\"edge\",\"right\":[\"qsPea\",\"qsPea\",\"edge\",\"edge\"],\"expected\":\"x-height\",\"actual\":null}}\n",
    );
    let (answer, _) = bench.answer(&request);
    assert_eq!(answer["red"]["stage"], "outgoing");
    assert_eq!(answer["red"]["class"], "LigatureOutgoingError");
    assert_eq!(
        answer["outgoing"],
        json!({"mappings": null, "windows": null})
    );
    assert_eq!(answer["replaced"], false);

    bench.hook("ligature-outgoing", "echo broken >&2\nexit 1\n");
    let (answer, _) = bench.answer(&request);
    assert_eq!(
        answer["red"],
        json!({
            "stage": "outgoing", "class": null, "bucket": null,
            "message": "the kernel exited 1 on ligature-outgoing: broken", "issues": null,
        })
    );
    assert_eq!(answer["outgoing"], Value::Null);
    assert_eq!(bench.started(), ["ligature-outgoing"]);
    assert!(files(&bench) == before);
}

/// A kernel that fails on the tables ends the run before either branch starts. No earlier build's summary is left but the replay's, which only narrows the next replay.
#[test]
fn a_red_table_build_starts_no_branch() {
    let bench = Bench::new("tables-red");
    bench.earlier();
    let request = bench.request(STAMP);
    bench.hook("answer", "echo broken >&2\nexit 1\n");
    let red = bench.red(&request);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("tables"), &Value::Null)
    );
    assert!(red["message"].as_str().expect("text").contains("broken"));
    assert_eq!(bench.started(), ["build-tables", "ligature-outgoing"]);
    assert_eq!(bench.still(), [REPLAY]);
    assert_eq!(bench.stand.stamps(), [None, None]);
}

/// Puts a directory where the head file of `ss03` goes, once the build has planned its files, so that `default`'s head is committed and `ss03`'s cannot be.
fn block_the_second_commit(bench: &Bench) {
    let base = bench.table("windows-ss03.head.json.gz");
    bench.hook("end", &format!("mkdir -p '{}/held'\n", path_text(&base)));
}

/// A head that cannot be committed is told before anything the branches come to, kills their kernels, and leaves the glyph chain, which has the first head and waits for the second, to end with no font written. Each stage given up is told as failed, not as one that refused its input, and the ones never reached as not run.
#[test]
fn a_packing_red_ends_both_branches() {
    let bench = Bench::new("packing-red");
    bench.earlier();
    block_the_second_commit(&bench);
    bench.hook("replay-strings", HANGS);
    let (answer, _) = bench.answer(&bench.request(STAMP));
    let red = bench.red_of(&answer);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("packing"), &Value::Null)
    );
    let mut stages = all_passed();
    for (stage, came_to) in [
        ("packing", "failed"),
        ("replay", "failed"),
        ("witnesses", "not run"),
        ("shipped_order", "not run"),
        ("glyph_chain", "failed"),
    ] {
        stages[stage] = json!(came_to);
    }
    assert_eq!(answer["stages"], stages);
    assert!(
        red["message"]
            .as_str()
            .expect("text")
            .contains("ss03.head.json.gz"),
        "{red}"
    );
    assert_eq!(bench.still(), [REPLAY]);
    assert!(
        bench
            .stand
            .unpacked("windows-default.head.json.gz")
            .contains(STAMP)
    );
    assert!(!bench.table("Senior-Regular.otf").exists());
    assert!(
        !bench
            .started()
            .iter()
            .any(|name| name.starts_with("replay-emitted"))
    );
}

const DISAGREES: &str = "ams-kernel: ss03: shipped-order disagreement";
const INCOMPLETE: &str =
    "ams-kernel: ss03: 1 first-match-wins replay disagreement(s) over the swept texts";

/// Has `verb` find `finding` once it has run `after`.
fn finds(bench: &Bench, verb: &str, after: &str, finding: &str) {
    bench.hook(verb, &format!("{after}echo '{finding}' >&2\nexit 3\n"));
}

/// Has the glyph chain refuse its last phase, long after the shipped order is handed over: a page holds a reference to no character.
fn chain_refuses(bench: &Bench, request: &mut Value) {
    bench.put("page.html", "<p>&#1;</p>\n");
    request["after_tables"]["inventory"]["pages"][0]["path"] = json!(bench.stand.path("page.html"));
}

/// Puts a pipe in the place of the page the glyph chain reads in its last phase, which holds it there until something is written to the pipe, and returns the pipe and what the page held.
fn hold_the_page(bench: &Bench, request: &mut Value) -> (PathBuf, Vec<u8>) {
    let page = &mut request["after_tables"]["inventory"]["pages"][0]["path"];
    let held = std::fs::read(page.as_str().expect("a path")).expect("readable");
    let pipe = bench.at("page.pipe");
    *page = json!(path_text(&pipe));
    let made = Command::new("mkfifo").arg(&pipe).status();
    assert!(made.expect("mkfifo runs").success());
    (pipe, held)
}

/// Whichever happens first, the red told is the first in the order: the packing's, the replay's, the witnesses', the shipped order's, the glyph chain's. Each case has the later one happen before the earlier one can.
#[test]
fn the_red_told_is_the_first_in_order() {
    // The glyph chain's alone, which leaves what the rest wrote.
    let bench = Bench::new("order-chain");
    bench.earlier();
    let mut request = bench.request(STAMP);
    chain_refuses(&bench, &mut request);
    let red = bench.red(&request);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("glyph_chain"), &json!("KernInventoryRefusal")),
        "{red}"
    );
    assert_eq!(bench.still(), Vec::<&str>::new());
    assert!(bench.table(READBACK).exists() && bench.table(EMITTED).exists());

    // The glyph chain's, then the walk's.
    let chain_ended = bench.after("tables/Senior.glyph-facts.json") + "sleep 0.3\n";
    finds(&bench, "replay-emitted.ss03", &chain_ended, DISAGREES);
    std::fs::remove_file(bench.table("Senior.glyph-facts.json")).expect("there");
    let red = bench.red(&request);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("shipped_order"), &json!("SystemExit"))
    );

    // The walk's, then the witnesses', which go on after it.
    std::fs::remove_file(bench.table(EMITTED)).expect("there");
    bench.witness(1);
    finds(&bench, "replay-emitted.ss03", "", DISAGREES);
    bench.hook(
        "witness-rules",
        &bench.after("tables/emitted_order_summary.json"),
    );
    let red = bench.red(&request);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("witnesses"), &json!("WitnessError"))
    );
    assert!(bench.table(WITNESS).exists());

    // The walk's, then the replay's, after which no witness is asked for.
    std::fs::remove_file(bench.table(EMITTED)).expect("there");
    std::fs::remove_file(bench.table(REPLAY)).expect("there");
    finds(
        &bench,
        "replay-strings",
        &bench.after("tables/emitted_order_summary.json"),
        INCOMPLETE,
    );
    let red = bench.red(&request);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("replay"), &json!("SystemExit"))
    );
    assert_eq!(
        red["message"],
        format!("the string replay found the tables incomplete: {INCOMPLETE}")
    );
    assert!(!bench.started().contains(&"witness-rules".to_owned()));
    assert!(!bench.table(WITNESS).exists());
}

/// A settlement table whose first rule settles otherwise than its head line's, ends the run red: only the head line tells what the font was made from, and the kernels are told the hash of the table it gives. Tables that are reused are held so too, by the witnesses where the replay has no text to walk.
#[test]
fn a_settlement_table_that_is_not_its_head_line_s_is_a_red() {
    let bench = Bench::new("settlement");
    let request = bench.request(STAMP);
    let whole = read(&bench.at("ss03.settlement"));
    let row = whole.lines().nth(2).expect("a rule");
    let mut fields: Vec<&str> = row.split('\t').collect();
    fields[6] = "qsPea";
    let doctored = whole.replacen(row, &fields.join("\t"), 1);
    assert_ne!(doctored, whole);
    bench.put("holds", "");
    let held = |red: &Value, stage: &str| {
        assert_eq!(
            (&red["stage"], &red["class"]),
            (&json!(stage), &Value::Null)
        );
        let message = red["message"].as_str().expect("text");
        assert!(
            message.contains("settlement-ss03.tsv: it is not the table the caller means"),
            "{message}"
        );
    };
    bench.put("ss03.settlement", &doctored);
    let (answer, _) = bench.answer(&request);
    held(&bench.red_of(&answer), "replay");
    assert_eq!(answer["stages"]["witnesses"], "not run");
    assert!(!bench.table(REPLAY).exists());

    // A table and a record of its digest that agree, over a replay's record that leaves nothing to walk.
    bench.put("ss03.settlement", &whole);
    let (mut answer, _) = bench.answer(&request);
    assert_eq!(answer["red"], Value::Null);
    std::fs::write(bench.table("settlement-ss03.tsv"), &doctored).expect("writable");
    let sum = Command::new("shasum")
        .args(["-a", "256"])
        .arg(bench.table("settlement-ss03.tsv"))
        .output();
    let sum = text(&sum.expect("shasum runs").stdout)[..64].to_owned();
    let pending = &mut answer["pending"]["files"]["settlement-ss03.tsv"];
    assert!(pending.is_string(), "{pending}");
    *pending = json!(sum);
    let settle = json!({
        "format": "ams-table-settle-request/1",
        "directory": bench.stand.tables,
        "pending": answer["pending"],
        "lines": bench.stand.lines(),
    });
    bench.put("settle.json", &settle.to_string());
    let path = bench.stand.path("settle.json");
    let settled = bench.command("build-tables", &["--settle", &path]).output();
    assert_eq!(answered(&settled.expect("runs")).0["recorded"], true);
    let (answer, _) = bench.answer(&request);
    held(&bench.red_of(&answer), "witnesses");
    assert_eq!(answer["tables"]["reused"], true);
    assert!(!bench.started().contains(&"build-tables".to_owned()));
    assert!(!bench.table(WITNESS).exists());
}

/// Every walk that ends clean tells its peaks, one after the walk that found something among them, though the summary lists only the ones before it.
#[test]
fn a_walk_beside_the_one_that_finds_something_tells_its_peaks() {
    let bench = Bench::new("walks-peaks");
    let mut request = bench.request(STAMP);
    request["gates"]["threads"]["walks"] = json!(2);
    let beside = "until grep -q replay-emitted.ss03 \"$here/started\"; do sleep 0.02; done\n";
    let finding = DISAGREES.replace("ss03", "default");
    finds(&bench, "replay-emitted.default", beside, &finding);
    let (answer, _) = bench.answer(&request);
    assert_eq!(bench.red_of(&answer)["stage"], "shipped_order");
    let walks = answer["peaks"]["walks"].as_object().expect("an object");
    assert_eq!(walks.keys().collect::<Vec<_>>(), ["ss03"]);
    assert!(walks["ss03"]["resident"].as_u64() > Some(0), "{walks:?}");
    let summary: Value = serde_json::from_str(&read(&bench.table(EMITTED))).expect("JSON");
    assert_eq!(summary["configs"], json!({}));
}

/// Puts a pipe in the place of the glyph names the chain reads before it writes anything, and returns the pipe and what the file held.
fn hold_the_names(bench: &Bench, request: &mut Value) -> (PathBuf, Vec<u8>) {
    let names = &mut request["after_tables"]["chain"]["compile"]["glyph_names"];
    let held = std::fs::read(names.as_str().expect("a path")).expect("readable");
    let pipe = bench.at("names.pipe");
    *names = json!(path_text(&pipe));
    let made = Command::new("mkfifo").arg(&pipe).status();
    assert!(made.expect("mkfifo runs").success());
    (pipe, held)
}

/// A red of the replay's or the witnesses' leaves the glyph chain and the walks to end as they would, though it comes before the chain has written its first file: every file a passing run leaves is there and the same, but for the summaries of the stage that went red and of what comes after it on its own branch, and `pipeline_summary.json`. A walk's red leaves the chain so too, one held in its last phase until the red is known.
#[test]
fn a_red_of_the_tables_checks_leaves_the_glyph_chain_to_end() {
    for (verb, stage) in [
        ("replay-strings", "replay"),
        ("witness-rules", "witnesses"),
        ("replay-emitted.ss03", "shipped_order"),
    ] {
        let bench = Bench::new(&format!("goes-on-{stage}"));
        let mut request = bench.request(STAMP);
        assert_eq!(bench.answer(&request).0["red"], Value::Null);
        let passed = files(&bench);
        for name in passed.keys().filter(|name| {
            after_tables_writes(name) || [WITNESS, EMITTED, REPLAY].contains(&&***name)
        }) {
            std::fs::remove_file(bench.table(name)).expect("removable");
        }
        bench.earlier();
        for name in [FONT, KERN_CLASSES] {
            std::fs::write(bench.table(name), "an earlier build's\n").expect("writable");
        }
        let (pipe, written) = if stage == "shipped_order" {
            hold_the_page(&bench, &mut request)
        } else {
            hold_the_names(&bench, &mut request)
        };
        let ends = "echo >\"$here/ready.$name\"\n";
        match stage {
            "replay" => finds(&bench, verb, ends, INCOMPLETE),
            "witnesses" => {
                bench.witness(1);
                bench.hook(verb, ends);
            }
            _ => finds(&bench, verb, ends, DISAGREES),
        }
        let child = bench.start(&request);
        let ready = bench.at(&format!("ready.{verb}"));
        std::thread::spawn(move || {
            until("the stand-in to end", || ready.exists());
            // The red has time to be told.
            std::thread::sleep(Duration::from_millis(700));
            // The chain reads the names again for read-back, so the file takes the pipe's place once the pipe is open.
            let mut open = std::fs::OpenOptions::new()
                .write(true)
                .open(&pipe)
                .expect("the chain reads it");
            let whole = pipe.with_extension("whole");
            std::fs::write(&whole, &written).expect("writable");
            std::fs::rename(whole, &pipe).expect("renamable");
            std::io::Write::write_all(&mut open, &written).expect("read");
        });
        let (answer, _) = answered(&ended(child));
        assert_eq!(bench.red_of(&answer)["stage"], stage);
        let mut stages = all_passed();
        stages[stage] = json!("refused");
        if stage == "replay" {
            stages["witnesses"] = json!("not run");
        }
        assert_eq!(answer["stages"], stages);
        let left = files(&bench);
        for (name, bytes) in &passed {
            let own = match &**name {
                PIPELINE => continue,
                WITNESS if stage == "replay" => {
                    assert!(!left.contains_key(name), "{stage}: {name}");
                    continue;
                }
                WITNESS => stage == "witnesses",
                EMITTED => stage == "shipped_order",
                // It holds this run's own counts, or its finding.
                REPLAY => true,
                _ => false,
            };
            let found = left
                .get(name)
                .unwrap_or_else(|| panic!("{stage}: no {name}"));
            assert!(own || found == bytes, "{stage}: {name}");
        }
        assert_eq!(bench.still(), Vec::<&str>::new(), "{stage}");
        assert_eq!(
            left.len() + 1 + usize::from(stage == "replay"),
            passed.len()
        );
    }
}

/// Whether the glyph chain's branch writes the file `name`.
fn after_tables_writes(name: &str) -> bool {
    !name.starts_with("windows-")
        && !name.starts_with("settlement-")
        && !name.starts_with("joins-")
        && ![WITNESS, EMITTED, REPLAY].contains(&name)
}

/// A run that commits its heads and makes no font leaves an earlier build's without the kern assignment the sweeps of a font ask for, and one that ends red once the font is made leaves this run's font with it: a chain that refuses its input, one that refuses the font after its feature text is written, and one that refuses its last phase.
#[test]
fn an_earlier_font_is_not_left_to_be_swept_as_this_run_s() {
    let bench = Bench::new("earlier-font");
    let request = bench.request(STAMP);
    let earlier = |bench: &Bench| {
        bench.earlier();
        for name in [FONT, KERN_CLASSES] {
            std::fs::write(bench.table(name), "an earlier build's\n").expect("writable");
        }
    };
    let held = |name: &str| std::fs::read(bench.table(name)).ok();
    let theirs = Some(b"an earlier build's\n".to_vec());

    earlier(&bench);
    let mut refuses = request.clone();
    bench.put("names.json", "[]\n");
    refuses["after_tables"]["chain"]["compile"]["glyph_names"] =
        json!(bench.stand.path("names.json"));
    let red = bench.red(&refuses);
    assert_eq!(
        (&red["stage"], &red["class"]),
        (&json!("glyph_chain"), &json!("GlyphChainError")),
        "{red}"
    );
    assert_eq!((held(FONT), held(KERN_CLASSES)), (theirs.clone(), None));

    earlier(&bench);
    let store = bench.at("store/letters.yaml");
    let drawn = read(&store);
    let undrawn = format!("{drawn}  uniE000.prop:\n    base: A\n    top: undrawnaccent\n");
    std::fs::write(&store, undrawn).expect("writable");
    let red = bench.red(&request);
    std::fs::write(&store, drawn).expect("writable");
    assert_eq!(red["class"], "FontCompileError", "{red}");
    assert_eq!((held(FONT), held(KERN_CLASSES)), (theirs.clone(), None));

    earlier(&bench);
    let mut late = request.clone();
    chain_refuses(&bench, &mut late);
    assert_eq!(bench.red(&late)["stage"], "glyph_chain");
    assert!(held(FONT).is_some_and(|font| Some(font) != theirs));
    assert!(held(KERN_CLASSES).is_some_and(|classes| Some(classes) != theirs));

    // No head is this run's, so the earlier build's files are all still of one build.
    earlier(&bench);
    bench.hook("answer", "echo broken >&2\nexit 1\n");
    assert_eq!(bench.red(&bench.request("stamp-2"))["stage"], "tables");
    assert_eq!((held(FONT), held(KERN_CLASSES)), (theirs.clone(), theirs));
}

/// A stage that does not run to its end is told with no class: a kernel past its limit, killed, and one that dies.
#[test]
fn a_kernel_past_its_limit_or_dead_is_a_red_of_its_stage() {
    let bench = Bench::new("limits");
    let request = bench.request(STAMP);
    for (verb, field, stage) in [
        ("replay-strings", "replay", "replay"),
        ("witness-rules", "witnesses", "witnesses"),
        ("replay-emitted.ss03", "walk", "shipped_order"),
    ] {
        bench.hook(verb, HANGS);
        let mut limited = request.clone();
        limited["gates"]["seconds"][field] = json!(1);
        let red = bench.red(&limited);
        assert_eq!(
            (&red["stage"], &red["class"]),
            (&json!(stage), &Value::Null)
        );
        assert!(
            red["message"].as_str().expect("text").contains("within 1"),
            "{red}"
        );
        bench.hook(verb, "kill -KILL $$\n");
        let red = bench.red(&request);
        assert_eq!(
            (&red["stage"], &red["class"]),
            (&json!(stage), &Value::Null)
        );
        assert!(
            red["message"].as_str().expect("text").contains("-9"),
            "{red}"
        );
        bench.hook(verb, "");
    }
    bench.hook("start", "name=tables\nexec sleep 60\n");
    let mut limited = request.clone();
    limited["tables"]["seconds"]["kernel"] = json!(1);
    assert_eq!(bench.red(&limited)["stage"], "tables");
}

/// A glyph chain past its limit cannot be killed, so the process ends: exit 1, no answer, every kernel gone, and no summary of an earlier build's left.
#[test]
fn a_glyph_chain_past_its_limit_ends_the_process() {
    let bench = Bench::new("chain-limit");
    bench.earlier();
    bench.hook("replay-strings", HANGS);
    let mut request = bench.request(STAMP);
    hold_the_page(&bench, &mut request);
    request["seconds"]["chain"] = json!(3);
    let message = failed(&bench.run(&request));
    assert!(
        message.contains("the glyph chain did not end within 3 seconds of the last commit"),
        "{message}"
    );
    bench.gone();
    assert_eq!(bench.still(), [REPLAY]);
    assert!(!bench.table(PIPELINE).exists());
}

/// A stop in each phase kills and reaps every kernel, commits no head after it, leaves no summary that reads as a pass, and exits with 128 and the signal's number.
#[test]
fn a_stop_ends_every_phase() {
    for (name, hook, script, status) in [
        ("TERM", "ligature-outgoing", HANGS, 143),
        (
            "INT",
            "start",
            "name=tables\necho >\"$here/ready.tables\"\nexec sleep 60\n",
            130,
        ),
        ("TERM", "replay-strings", HANGS, 143),
        ("HUP", "witness-rules", HANGS, 129),
        ("TERM", "replay-emitted.default", HANGS, 143),
    ] {
        if ignored(name) {
            continue;
        }
        let bench = Bench::new(&format!("stop-{hook}"));
        bench.earlier();
        let request = bench.request(STAMP);
        bench.hook(hook, script);
        let child = bench.start(&request);
        bench.hanging(if hook == "start" { "tables" } else { hook });
        signal(&child, name);
        let output = ended(child);
        assert_eq!(output.status.code(), Some(status), "{hook}");
        assert_eq!(text(&output.stdout), "", "{hook}");
        let errors = text(&output.stderr);
        assert_eq!(errors.matches("ams-build: ").count(), 1, "{hook}: {errors}");
        bench.gone();
        bench.whole();
        if hook == "ligature-outgoing" {
            // The run had changed nothing yet.
            assert_eq!(bench.still().len(), 5);
        } else {
            assert!(!bench.table(PIPELINE).exists(), "{hook}");
            assert!(bench.still().iter().all(|name| *name == REPLAY), "{hook}");
        }
        if ["ligature-outgoing", "start"].contains(&hook) {
            assert_eq!(bench.stand.stamps(), [None, None], "{hook}");
        }
    }
}

/// A stop while the glyph chain makes the font, which no kernel's death ends: the chain ends at its next step. It is held at the glyph names, before it writes anything, and at a page, before it writes its last file but one, each time until the replay's kernel is gone, by which time the stop is recorded, and then has all it needs to go on to its end.
#[test]
fn a_stop_ends_the_glyph_chain_at_its_next_step() {
    if ignored("TERM") {
        return;
    }
    for (held, next) in [
        ("names", "behavior_classes.json"),
        ("page", "kern-inventory.json"),
    ] {
        let bench = Bench::new(&format!("stop-chain-{held}"));
        bench.earlier();
        bench.hook("replay-strings", HANGS);
        let mut request = bench.request(STAMP);
        let (pipe, bytes) = if held == "names" {
            hold_the_names(&bench, &mut request)
        } else {
            hold_the_page(&bench, &mut request)
        };
        let child = bench.start(&request);
        bench.hanging("replay-strings");
        let mut open = None;
        until("the chain to read the pipe", || {
            // A pipe nothing reads yet does not open.
            let mut options = std::fs::OpenOptions::new();
            let options = options.write(true).custom_flags(libc::O_NONBLOCK);
            open = options.open(&pipe).ok();
            open.is_some()
        });
        signal(&child, "TERM");
        bench.gone();
        let resumed = Instant::now();
        let mut open = open.take().expect("open");
        std::io::Write::write_all(&mut open, &bytes).expect("read");
        drop(open);
        let output = ended(child);
        assert_eq!(output.status.code(), Some(143), "{held}");
        // Half the grace, at whose end the process would end whatever the chain does.
        assert!(resumed.elapsed() < Duration::from_secs(10), "{held}");
        bench.whole();
        assert!(!bench.table(next).exists(), "{held}");
        assert!(!bench.table(PIPELINE).exists(), "{held}");
    }
}

/// A stop while the glyph chain is held up where nothing ends it: once the grace has passed the process ends all the same, with no summary of an earlier build's left.
#[test]
fn a_stop_is_not_waited_out_and_leaves_no_earlier_summary() {
    if ignored("TERM") {
        return;
    }
    let bench = Bench::new("stop-held");
    let mut request = bench.request(STAMP);
    hold_the_page(&bench, &mut request);
    for section in ["outgoing", "tables", "gates"] {
        request[section]["seconds"]["grace"] = json!(2);
    }
    // The witnesses never end, so theirs and the walks' are what the run has not written.
    bench.hook("witness-rules", HANGS);
    bench.earlier();
    let child = bench.start(&request);
    bench.hanging("witness-rules");
    let facts = request["after_tables"]["outputs"]["glyph_facts"].clone();
    let facts = PathBuf::from(facts.as_str().expect("a path"));
    until("the glyph chain's last file but one", || facts.exists());
    signal(&child, "TERM");
    let output = ended(child);
    assert_eq!(output.status.code(), Some(143));
    bench.gone();
    assert!(bench.still().iter().all(|name| *name == REPLAY));
    assert!(!bench.table(PIPELINE).exists());
}

/// What two sections say twice must agree, and the glyph chain's files are a build's own.
#[test]
fn a_request_whose_sections_disagree_is_refused() {
    let bench = Bench::new("disagree");
    bench.earlier();
    let before = files(&bench);
    let whole = bench.request(STAMP);
    let elsewhere = json!(bench.stand.path("elsewhere"));
    type Edit<'a> = (&'a str, Value, &'a str);
    let cases: Vec<Edit<'_>> = vec![
        ("/gates/kernel", elsewhere.clone(), "gates.kernel is"),
        (
            "/gates/relink_lock",
            elsewhere.clone(),
            "gates.relink_lock is",
        ),
        ("/gates/spec", elsewhere.clone(), "gates.spec is"),
        ("/gates/directory", elsewhere.clone(), "gates.directory is"),
        ("/gates/inputs", json!("another"), "gates.inputs is"),
        (
            "/gates/configs",
            json!(["ss03", "default"]),
            "gates.configs is",
        ),
        (
            "/gates/modes",
            json!(["--candidacy-prospect"]),
            "gates.modes is",
        ),
        ("/gates/seconds/grace", json!(3), "gates.seconds.relink and"),
        (
            "/gates/shipped",
            elsewhere.clone(),
            "gates.shipped names a path",
        ),
        ("/outgoing/kernel", elsewhere.clone(), "outgoing.kernel is"),
        (
            "/outgoing/relink_lock",
            elsewhere.clone(),
            "outgoing.relink_lock is",
        ),
        ("/outgoing/spec", elsewhere.clone(), "outgoing.spec is"),
        (
            "/outgoing/modes",
            json!(["--candidacy-prospect"]),
            "outgoing.modes is",
        ),
        (
            "/outgoing/seconds/relink",
            json!(3),
            "outgoing.seconds.relink and",
        ),
        (
            "/outgoing/configs",
            json!(["default", "ss10"]),
            "outgoing.configs leaves out ss03",
        ),
        (
            "/after_tables/chain/inputs",
            json!("another"),
            "after_tables.chain.inputs is",
        ),
        (
            "/after_tables/chain/tables/1/joins",
            elsewhere.clone(),
            "after_tables.chain.tables names other tables",
        ),
        (
            "/after_tables/outputs/kern_tsv",
            elsewhere.clone(),
            "where a build's kern.tsv is",
        ),
        (
            "/after_tables/outputs/pipeline_summary",
            elsewhere.clone(),
            "where a build's pipeline_summary.json is",
        ),
        (
            "/after_tables/leftover",
            elsewhere.clone(),
            "where a build's Senior-Regular.layout-base.json is",
        ),
        (
            "/after_tables/chain/compile/fea",
            Value::Null,
            "names no path for a build's Senior.fea",
        ),
        (
            "/after_tables/chain/compile/outputs/bold",
            Value::Null,
            "chain.compile.outputs.bold is null",
        ),
        (
            "/after_tables/chain/emit/outputs/behavior_classes",
            Value::Null,
            "names no path for a build's behavior_classes.json",
        ),
        (
            "/after_tables/leftover",
            Value::Null,
            "names no path for a build's Senior-Regular.layout-base.json",
        ),
        (
            "/after_tables/inventory",
            Value::Null,
            "names no path for a build's kern-inventory.json",
        ),
        (
            "/after_tables/chain/emit/outputs/substitution",
            elsewhere.clone(),
            "which no build writes",
        ),
        (
            "/after_tables/chain/emit/answered",
            json!(["plan"]),
            "after_tables: ",
        ),
        (
            "/after_tables/chain/emit/contexts",
            json!(false),
            "after_tables: ",
        ),
        ("/after_tables/ship", elsewhere.clone(), "after_tables: "),
        ("/seconds/chain", json!(0), "seconds.chain"),
        ("/seconds", json!({}), "seconds"),
        ("/tables", json!({}), "tables: "),
        ("/format", json!("ams-run-build-request/0"), "format"),
    ];
    for (pointer, value, said) in cases {
        let mut request = whole.clone();
        *request.pointer_mut(pointer).expect("a field") = value;
        let message = failed(&bench.run(&request));
        assert!(message.contains(said), "{pointer}: {message}");
    }
    let mut unstamped = whole.clone();
    unstamped["tables"]["inputs"] = Value::Null;
    unstamped["tables"]["record"] = Value::Null;
    unstamped["tables"]["reuse"] = Value::Null;
    let message = failed(&bench.run(&unstamped));
    assert!(message.contains("tables.inputs is null"), "{message}");
    assert!(bench.started().is_empty());
    assert!(files(&bench) == before);

    for arguments in [&[][..], &["--timings", "x"], &["a", "b"]] {
        let output = bench.command("run", arguments).output().expect("runs");
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(text(&output.stderr).contains("ams-build run <request>"));
    }
}

/// The table `every-set` is asked for in all three sections or in none: the build that makes it, the gates that check it and the chain that ships it. A request that leaves one out changes nothing.
#[test]
fn the_table_every_set_is_asked_for_everywhere_or_nowhere() {
    let bench = Bench::new("every-set-agrees");
    bench.earlier();
    let before = files(&bench);
    let lists = |request: &mut Value| {
        let entry = support::table_entry(&bench.stand.tables, "every-set");
        let tables = &mut request["after_tables"]["chain"]["tables"];
        tables.as_array_mut().expect("a list").push(entry);
    };
    type Ask<'a> = &'a dyn Fn(&mut Value);
    let builds: Ask = &|request| {
        let tables = &mut request["tables"];
        tables["every_set"] = json!(true);
        let named = &mut tables["reuse"]["lines"]["configs"];
        *named = json!(format!("{},every-set", named.as_str().expect("text")));
    };
    let checks: Ask = &|request| request["gates"]["every_set"] = json!(true);
    let ships: Ask = &|request| {
        lists(request);
        request["after_tables"]["chain"]["emit"]["ships"] = json!("every-set");
    };
    for (asks, said) in [
        (
            &[builds][..],
            "gates.every_set does not ask for the table every-set, where the table build asks for it",
        ),
        (
            &[checks],
            "gates.every_set asks for the table every-set, where the table build does not ask for it",
        ),
        (
            &[ships],
            "after_tables.chain.emit.ships asks for the table every-set, where the table build does not ask for it",
        ),
        (
            &[builds, checks],
            "after_tables.chain.emit.ships does not ask for the table every-set",
        ),
        (&[builds, ships], "gates.every_set does not ask"),
        (&[checks, ships], "gates.every_set asks"),
    ] {
        let mut request = bench.request(STAMP);
        for ask in asks {
            ask(&mut request);
        }
        let message = failed(&bench.run(&request));
        assert!(message.contains(said), "{message}");
    }
    assert!(bench.started().is_empty());
    assert!(files(&bench) == before);

    // All three together are taken, and the build's first step is the check of the table's spec, which the stand-in answers with none.
    let mut request = bench.request(STAMP);
    for ask in [builds, checks, ships] {
        ask(&mut request);
    }
    let (answer, _) = bench.answer(&request);
    let red = bench.red_of(&answer);
    assert_eq!(red["stage"], "tables", "{red}");
    assert_eq!(answer["ships"], Value::Null);
    assert!(!bench.started().contains(&"build-tables".to_owned()));
}

/// A file the run reads in the directory it writes, and an output's name that is a link, a second name or a directory, are refused with nothing changed.
#[test]
fn a_file_that_is_not_the_run_s_own_is_refused() {
    let bench = Bench::new("own-files");
    bench.earlier();
    let mut inside = bench.request(STAMP);
    std::fs::copy(
        manifest(FIXTURE).join("glyph-names.yaml"),
        bench.table("names.yaml"),
    )
    .expect("copyable");
    std::os::unix::fs::symlink(bench.table("names.yaml"), bench.at("linked.yaml"))
        .expect("linkable");
    for path in [bench.table("names.yaml"), bench.at("linked.yaml")] {
        inside["after_tables"]["inventory"]["glyph_names"] = json!(path_text(&path));
        let message = failed(&bench.run(&inside));
        assert!(
            message.contains("in the directory the run writes its files in"),
            "{message}"
        );
        assert!(bench.started().is_empty());
    }
    let request = bench.request(STAMP);
    let outside = bench.at("outside.json");
    std::fs::write(&outside, "kept\n").expect("writable");
    let refused = |name: &str| {
        let message = failed(&bench.run(&request));
        assert!(message.contains(name), "{message}");
    };
    for name in [WITNESS, READBACK, "Senior.fea", LEFTOVER, PIPELINE] {
        let path = bench.table(name);
        let _ = std::fs::remove_file(&path);
        std::os::unix::fs::symlink(&outside, &path).expect("linkable");
        refused(name);
        std::fs::remove_file(&path).expect("there");
        std::fs::hard_link(&outside, &path).expect("linkable");
        refused(name);
        refused("has another name, a hard link");
        refused("copy it and move the copy over it, or delete it, and build again");
        std::fs::remove_file(&path).expect("there");
        std::fs::create_dir(&path).expect("makeable");
        refused(name);
        std::fs::remove_dir(&path).expect("there");
        assert_eq!(read(&outside), "kept\n", "{name}");
    }
    // What each section's own check alone sees: a table file that is a link, and a file another section reads that stands where a summary or the inventory is staged.
    let page = bench.at("page.html");
    std::fs::write(&page, "kept\n").expect("writable");
    let mut paged = request.clone();
    paged["after_tables"]["inventory"]["pages"][0]["path"] = json!(path_text(&page));
    let spec = bench.stand.path("spec.json");
    let dump = read(Path::new(&spec));
    for (name, target, request) in [
        (
            "settlement-ss03.tsv",
            path_text(&outside).to_owned(),
            &request,
        ),
        ("replay_summary.json.partial", spec.clone(), &request),
        (
            "kern-inventory.json.partial",
            path_text(&page).to_owned(),
            &paged,
        ),
    ] {
        let path = bench.table(name);
        if name.ends_with(".partial") {
            std::fs::hard_link(&target, &path).expect("linkable");
        } else {
            std::os::unix::fs::symlink(&target, &path).expect("linkable");
        }
        let message = failed(&bench.run(request));
        assert!(message.contains(name), "{message}");
        std::fs::remove_file(&path).expect("there");
        assert_eq!(
            (read(&outside), read(&page)),
            ("kept\n".to_owned(), "kept\n".to_owned())
        );
        assert_eq!(read(Path::new(&spec)), dump, "{name}");
    }
    assert!(bench.started().is_empty());
    assert_eq!(bench.stand.stamps(), [None, None]);
}

/// The files are checked before the outgoing check, whose lines, relink lock and answer would otherwise reach an earlier build's summary though the check goes red: a run whose stdout is that summary, and one whose relink lock is named where a summary goes, are refused with the summary as it was and nothing started.
#[test]
fn an_outgoing_red_does_not_reach_an_earlier_build_s_files() {
    let bench = Bench::new("own-files-first");
    bench.earlier();
    let before = files(&bench);
    finds(&bench, "ligature-outgoing", "", "ams-kernel: a finding");
    let request = bench.request(STAMP);
    bench.put("request.json", &request.to_string());
    let summary = std::fs::OpenOptions::new()
        .append(true)
        .open(bench.table(PIPELINE))
        .expect("opens");
    let mut command = bench.command("run", &[&bench.stand.path("request.json")]);
    let output = command.stdout(summary).output().expect("runs");
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert!(errors.contains("names the run's own stdout"), "{errors}");
    assert!(files(&bench) == before);
    assert!(bench.started().is_empty());

    std::fs::remove_file(bench.table(WITNESS)).expect("there");
    let before = files(&bench);
    let mut locked = request.clone();
    for section in ["outgoing", "tables", "gates"] {
        locked[section]["relink_lock"] = json!(path_text(&bench.table(WITNESS)));
    }
    let message = failed(&bench.run(&locked));
    assert!(message.contains(WITNESS), "{message}");
    assert!(files(&bench) == before);
    assert!(bench.started().is_empty());
}

/// A run counts each output it writes in `AMS_OUTPUT_COUNTS` once, as the subcommands do.
#[test]
fn every_output_is_counted_once() {
    let counted = |bench: &Bench, verb: &str, arguments: &[&str]| {
        // A pass's own file, which is there before any of its processes.
        if !bench.at("counts").exists() {
            bench.put("counts", "");
        }
        let mut command = bench.command(verb, arguments);
        let output = command
            .env("AMS_OUTPUT_COUNTS", bench.at("counts"))
            .output();
        assert!(output.expect("runs").status.success());
    };
    let names = |bench: &Bench| {
        let mut lines: Vec<String> = read(&bench.at("counts"))
            .replace(&path_text(&bench.stand.root), "")
            .lines()
            .map(str::to_owned)
            .collect();
        lines.sort();
        assert!(!lines.is_empty());
        lines
    };
    let alone = Bench::new("counts");
    let request = alone.request(STAMP);
    let path = alone.stand.path("section.json");
    alone.put("section.json", &request["tables"].to_string());
    counted(&alone, "build-tables", &[&path]);
    let mut after = request["after_tables"].clone();
    after["ship"] = json!(alone.stand.path("shipped"));
    alone.put("section.json", &after.to_string());
    counted(
        &alone,
        "after-tables",
        &[&alone.stand.path("spec.json"), &path],
    );
    let mut gates = request["gates"].clone();
    gates["shipped"] = after["ship"].clone();
    alone.put("section.json", &gates.to_string());
    counted(&alone, "table-gates", &[&path]);
    let theirs: Vec<String> = names(&alone).into_iter().collect();
    let bench = Bench::new("counts");
    bench.put("request.json", &bench.request(STAMP).to_string());
    counted(&bench, "run", &[&bench.stand.path("request.json")]);
    assert_eq!(names(&bench), theirs);
}
