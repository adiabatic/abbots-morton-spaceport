//! `ams-build kern-inventory` through its command line, over the cases `tests/fixtures/make_kern_inventory_fixtures.py` captured from `engine/test_kern_inventory.py` and from kernel builds of fixture alphabets: the answer each gives and the document it writes, both held byte for byte to the goldens the Python wrote over the same inputs; the kern request it builds in memory, held to the one the Python hands the kernel; the keep check and the staging path; its timings; and the inputs it refuses.
//!
//! Each case under `tests/fixtures/kern-inventory/<case>/` holds a spec's dump, the request's fields the dump leaves out (`extras.json`), each configuration's head line and join table (`case.json` names the configurations), the Manual pages under `site/`, the glyph-name map and, for a case that settles from canned answers, `answers.json`; its goldens under `tests/golden/kern-inventory/<case>/` are the answer line, the document when one is built, and the kern request. The writer's module doc says how to write them again; `engine/test_kern_inventory_parity.py` holds them to what it writes from the Python as it stands.

mod support;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STAMP: &str = "kern-inventory-cli";
const PAGES: [&str; 2] = ["site/the-manual.html", "site/index.html"];

fn fixture_dir(case: &str) -> PathBuf {
    manifest(&format!("tests/fixtures/kern-inventory/{case}"))
}

fn golden(case: &str, file: &str) -> Option<String> {
    let path = manifest(&format!("tests/golden/kern-inventory/{case}/{file}"));
    path.is_file().then(|| read(&path))
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

fn path_text(path: &Path) -> String {
    path.to_str().expect("Unicode").to_owned()
}

/// Every case, in name order.
fn cases() -> Vec<String> {
    let mut found: Vec<String> = std::fs::read_dir(manifest("tests/fixtures/kern-inventory"))
        .expect("the fixtures are there")
        .map(|entry| entry.expect("an entry"))
        .filter(|entry| entry.path().is_dir())
        .map(|entry| entry.file_name().to_str().expect("Unicode").to_owned())
        .collect();
    found.sort();
    found
}

fn configs(case: &str) -> Vec<String> {
    let value: Value =
        serde_json::from_str(&read(&fixture_dir(case).join("case.json"))).expect("case.json");
    value["configs"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|config| config.as_str().expect("a string").to_owned())
        .collect()
}

/// A scratch directory holding the case's tables, spec and request, the inventory's target in it and its staging path `staging` if given.
struct Run {
    directory: PathBuf,
    request: Value,
}

impl Run {
    fn new(case: &str, run: &str) -> Self {
        let directory = support::scratch("kern-inventory", run);
        let fixtures = fixture_dir(case);
        let mut entries = Vec::new();
        for config in configs(case) {
            support::write_tables(
                &directory,
                &config,
                &read(&fixtures.join(format!("head-{config}.txt"))),
                &read(&fixtures.join(format!("joins-{config}.tsv"))),
                STAMP,
            );
            entries.push(support::table_entry(&directory, &config));
        }
        std::fs::write(
            directory.join("spec.json"),
            read(&fixtures.join("spec.json")),
        )
        .expect("writable");
        let mut request = json!({
            "format": "ams-kern-inventory-request/1",
            "inputs": STAMP,
            "tables": entries,
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "inventory": {
                "pages": PAGES.iter().map(|name| json!({"name": name, "path": path_text(&fixtures.join(name))})).collect::<Vec<_>>(),
                "glyph_names": path_text(&fixtures.join("glyph-names.yaml")),
                "target": path_text(&directory.join("kern-inventory.json")),
                "staging": null,
            },
        });
        let extras: Value =
            serde_json::from_str(&read(&fixtures.join("extras.json"))).expect("extras.json");
        for (key, value) in extras.as_object().expect("an object") {
            request[key] = value.clone();
        }
        Self { directory, request }
    }

    fn target(&self) -> PathBuf {
        self.directory.join("kern-inventory.json")
    }

    /// Runs the binary over the spec and the request as they stand, with the case's canned answers when it has them and `flags`.
    fn run(&self, case: &str, flags: &[&str]) -> Output {
        let answers = fixture_dir(case).join("answers.json");
        self.run_with(answers.is_file().then_some(answers), flags)
    }

    /// Runs the binary over the spec and the request as they stand, settling from the canned answers at `answers` when given, with `flags`.
    fn run_with(&self, answers: Option<PathBuf>, flags: &[&str]) -> Output {
        let request = self.directory.join("request.json");
        std::fs::write(&request, self.request.to_string()).expect("writable");
        let mut line = vec![
            "kern-inventory".to_owned(),
            path_text(&self.directory.join("spec.json")),
            path_text(&request),
        ];
        if let Some(answers) = answers {
            line.push(format!("--settle-answers={}", path_text(&answers)));
        }
        line.extend(flags.iter().map(|flag| (*flag).to_owned()));
        Command::new(BUILD)
            .args(&line)
            .output()
            .expect("the binary this crate just built runs")
    }
}

/// Every case answers what the Python gives over its inputs, the counts of a built document or its refusal, writes the document byte for byte as the Python writes it, and writes nothing on a refusal.
#[test]
fn every_case_answers_and_writes_what_the_python_gives() {
    let found = cases();
    assert!(found.len() >= 15, "{found:?}");
    for case in &found {
        let run = Run::new(case, &format!("case-{case}"));
        let output = run.run(case, &[]);
        assert_eq!(text(&output.stderr), "", "{case}");
        assert!(output.status.success(), "{case}");
        assert_eq!(
            Some(text(&output.stdout)),
            golden(case, "answer.json"),
            "{case}"
        );
        match golden(case, "kern-inventory.json") {
            Some(document) => assert_eq!(read(&run.target()), document, "{case}"),
            None => assert!(!run.target().exists(), "{case}"),
        }
    }
}

/// The kern request each case builds in memory is the one the Python hands the kernel, cell for cell and index for index (`kern._crate_inputs`, `kernel_io.inventory_section`), but for each table's join path: the minted cells in minting order, the realized overlay sources, the beside lists, each ss10 copy's source index, the Manual's words, the marks' code points and the stamp.
#[test]
fn the_kern_request_is_the_pythons_cell_for_cell() {
    let mut compared = 0;
    for case in cases() {
        let Some(expected) = golden(&case, "kern-request.json") else {
            continue;
        };
        let run = Run::new(&case, &format!("request-{case}"));
        let output = run.run(&case, &["--kern-request"]);
        assert_eq!(text(&output.stderr), "", "{case}");
        assert!(output.status.success(), "{case}");
        let mut echoed: Value = serde_json::from_slice(&output.stdout).expect("JSON");
        for table in echoed["tables"].as_array_mut().expect("a list") {
            table["joins"] = table["config"].clone();
        }
        let expected: Value = serde_json::from_str(&expected).expect("JSON");
        assert_eq!(echoed, expected, "{case}");
        assert!(!run.target().exists(), "{case}");
        compared += 1;
    }
    assert!(compared >= 14, "{compared}");
}

/// A target that holds an inventory of this stamp is kept as it is, unwritten, and nothing is settled; a page edit moves the stamp, and the inventory is rebuilt under the new stamp and renamed into place, leaving no staging file.
#[test]
fn a_kept_inventory_is_left_as_it_is_and_a_stale_one_rebuilt() {
    let case = "world-manual";
    let mut run = Run::new(case, "keep");
    assert!(run.run(case, &[]).status.success());
    let built = std::fs::metadata(run.target()).expect("built");
    let output = run.run(case, &[]);
    assert_eq!(
        text(&output.stdout),
        "{\"format\":\"ams-kern-inventory-answer/1\",\"state\":\"kept\"}\n"
    );
    let kept = std::fs::metadata(run.target()).expect("kept");
    assert_eq!(built.modified().ok(), kept.modified().ok());
    let edited = run.directory.join("edited.html");
    std::fs::write(
        &edited,
        read(&fixture_dir(case).join(PAGES[0])) + "<p>&#xE652;</p>\n",
    )
    .expect("writable");
    run.request["inventory"]["pages"][0]["path"] = json!(path_text(&edited));
    let output = run.run(case, &[]);
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(answer["state"], "built");
    assert_eq!(answer["file"], "changed");
    let document: Value = serde_json::from_str(&read(&run.target())).expect("JSON");
    let before: Value =
        serde_json::from_str(&golden(case, "kern-inventory.json").expect("built")).expect("JSON");
    assert_eq!(document["stamp"]["tables"], before["stamp"]["tables"]);
    assert_ne!(document["stamp"]["manual"], before["stamp"]["manual"]);
    assert!(!PathBuf::from(format!("{}.partial", path_text(&run.target()))).exists());
}

/// With a staging path the document is written there and the target is left alone, for a caller that checks it before it puts it in place.
#[test]
fn a_staging_path_takes_the_document_and_leaves_the_target() {
    let case = "world-context";
    let mut run = Run::new(case, "staging");
    let staged = run.directory.join("staged.json");
    run.request["inventory"]["staging"] = json!(path_text(&staged));
    let output = run.run(case, &[]);
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(answer["file"], "staged");
    assert_eq!(Some(read(&staged)), golden(case, "kern-inventory.json"));
    assert!(!run.target().exists());
}

/// A staging path that names the target's file under another spelling is refused before anything is read, and the target is left as it was.
#[test]
fn a_staging_path_that_names_the_target_s_file_is_refused() {
    let case = "world-context";
    let mut run = Run::new(case, "staging-alias");
    std::fs::write(run.target(), "old").expect("writable");
    let directory = run.directory.clone();
    let alias = directory
        .join("..")
        .join(directory.file_name().expect("a name"))
        .join("kern-inventory.json");
    run.request["inventory"]["staging"] = json!(path_text(&alias));
    let output = run.run(case, &[]);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(text(&output.stdout), "");
    let error = text(&output.stderr);
    assert_eq!(error.lines().count(), 1, "{error}");
    assert!(error.contains("names the target's file"), "{error}");
    assert_eq!(read(&run.target()), "old");
}

/// `--timings` adds one `[t]` line a stage after the answer, the guard's sweep among them when the kernel settles; a refused kern stage stops them after the resolution.
#[test]
fn the_timings_name_each_stage() {
    let labels = |output: &Output| -> Vec<String> {
        text(&output.stderr)
            .lines()
            .map(|line| line.split(' ').nth(1).expect("a label").to_owned())
            .collect()
    };
    let case = "marked-kernel";
    let output = Run::new(case, "timings").run(case, &["--timings"]);
    assert!(output.status.success());
    assert_eq!(
        labels(&output),
        [
            "kern_inventory_read",
            "kern_inventory_spec",
            "manual_words",
            "guard_sweep",
            "glyph_minting",
            "kern_breaks",
            "kern_resolve",
            "inventory_settle",
            "inventory_ladder",
            "inventory_document",
            "inventory_check",
            "inventory_write",
            "kern_inventory_total",
        ]
    );
    let case = "world-issues";
    let output = Run::new(case, "timings-issues").run(case, &["--timings"]);
    assert_eq!(
        labels(&output),
        [
            "kern_inventory_read",
            "kern_inventory_spec",
            "manual_words",
            "glyph_minting",
            "kern_breaks",
            "kern_inventory_total",
        ]
    );
}

/// Over a spec whose guard cannot answer whether ·May+·It forms before a ·May (`fixtures::ambiguous_dump`), the inventory fails on the guard's whole sweep before it reads a table or settles a text, in `guard-sweep`'s words; settling from canned answers it sweeps no guard and goes on to the tables, here missing.
#[test]
fn a_guard_that_cannot_answer_fails_the_inventory_before_any_text_settles() {
    let mut run = Run::new("world-context", "guard");
    std::fs::write(
        run.directory.join("spec.json"),
        ams_kernel::index::fixtures::ambiguous_dump(true),
    )
    .expect("writable");
    run.request["kern"] =
        json!({"narrowed": false, "runes": {}, "kern_glyphs": {}, "kern_groups": {}});
    run.request["tables"][0]["head"] = json!(path_text(&run.directory.join("missing.head")));
    let spec = path_text(&run.directory.join("spec.json"));
    let output = run.run_with(None, &[]);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(text(&output.stdout), "");
    assert_eq!(
        text(&output.stderr),
        format!(
            "ams-build: {spec}: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsIt.yaml:policy.prefer[0] vs qsIt.yaml:policy.prefer[1]\n"
        )
    );
    let output = run.run("world-context", &[]);
    assert_eq!(output.status.code(), Some(1));
    assert!(
        text(&output.stderr).contains("missing.head"),
        "{}",
        text(&output.stderr)
    );
}

/// A request that is not one, a page the Manual words refuse, and a canned-answer document that does not parse each exit 1 with one line on stderr and nothing on stdout; a usage mistake exits 2 with the line naming it and the usage.
#[test]
fn what_the_inventory_refuses_it_refuses_in_one_line() {
    let case = "world-manual";
    let mut run = Run::new(case, "refusals");
    let request_path = path_text(&run.directory.join("request.json"));
    let one_line = |output: &Output, starts: &str| {
        assert_eq!(output.status.code(), Some(1), "{}", text(&output.stderr));
        assert_eq!(text(&output.stdout), "");
        let error = text(&output.stderr);
        assert_eq!(error.lines().count(), 1, "{error}");
        assert!(error.starts_with(starts), "{error}");
    };
    run.request["format"] = json!("ams-glyph-chain-request/1");
    one_line(
        &run.run(case, &[]),
        &format!(
            "ams-build: {request_path}: not an ams-kern-inventory-request/1 request: its format is"
        ),
    );
    run.request["format"] = json!("ams-kern-inventory-request/1");
    let page = run.directory.join("page.html");
    std::fs::write(&page, "<p>&mdash;\n&#xFFFF;</p>").expect("writable");
    run.request["inventory"]["pages"][1]["path"] = json!(path_text(&page));
    one_line(
        &run.run(case, &[]),
        "ams-build: site/index.html:2: the numeric character reference &#xFFFF; names no character a Manual text holds",
    );
    run.request["inventory"]["pages"][1]["path"] =
        json!(path_text(&run.directory.join("gone.html")));
    std::fs::write(&request_path, run.request.to_string()).expect("writable");
    let answers = run.directory.join("answers.json");
    std::fs::write(&answers, "{}").expect("writable");
    let output = Command::new(BUILD)
        .args([
            "kern-inventory",
            &path_text(&run.directory.join("spec.json")),
            &request_path,
            &format!("--settle-answers={}", path_text(&answers)),
        ])
        .output()
        .expect("runs");
    one_line(
        &output,
        &format!(
            "ams-build: {}: not an ams-settle-answers/1",
            path_text(&answers)
        ),
    );
    let output = Command::new(BUILD)
        .args(["kern-inventory", "spec.json", "request.json", "--bogus"])
        .output()
        .expect("runs");
    assert_eq!(output.status.code(), Some(2));
    assert_eq!(
        text(&output.stderr),
        "ams-build: unknown flag --bogus\nusage: ams-build kern-inventory <spec> <request> [--settle-answers=<path>] [--candidacy-prospect] [--follower-prefer-slots-off] [--timings] [--kern-request]\n"
    );
}
