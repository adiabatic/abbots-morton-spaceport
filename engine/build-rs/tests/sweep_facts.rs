//! `ams-build sweep-facts` through its command line, over the mini build `tests/fixtures/make_sweep_facts_fixtures.py` writes from `engine/test_sweep_boundary.py`'s `mini`: the facts it writes, held byte for byte to the goldens, and the answer it gives; its timings; and the inputs it refuses.
//!
//! The fixtures under `tests/fixtures/sweep-facts/` are the mini spec's dump and a plain one, the request's `cosmetic` field, each configuration's head line and an empty join table, the mini font and its kern assignment. The goldens under `tests/golden/sweep-facts/` are the facts for each case. The sweep crate's tests sweep real units over facts this binary writes for the same mini build, so a change that moves a golden changes what every unit reads. A change that means to move them writes them again with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test sweep_facts
//! ```
//!
//! and every changed golden is read against the change, as `git diff tests/golden/sweep-facts` shows it, before it is kept; the writer's module doc says how to write the fixtures again.

mod support;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STAMP: &str = "sweep-facts-cli";
const CONFIGS: [&str; 3] = ["default", "ss03", "ss07"];

fn fixture(name: &str) -> PathBuf {
    manifest(&format!("tests/fixtures/sweep-facts/{name}"))
}

/// Holds `actual` to the golden `name`, or writes it there with `AMS_BLESS_GOLDEN` set.
fn expect_golden(name: &str, actual: &[u8]) {
    let path = manifest(&format!("tests/golden/sweep-facts/{name}.json"));
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::write(&path, actual).expect("writable");
        return;
    }
    let golden = std::fs::read(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    assert!(actual == golden, "{name}: the facts differ from the golden");
}

fn path_text(path: &Path) -> String {
    path.to_str().expect("Unicode").to_owned()
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

/// A scratch directory holding the mini build's tables, and a request over them.
struct Run {
    directory: PathBuf,
    request: Value,
}

impl Run {
    /// A request over the `configs` tables of the mini build, the font `font` and the kern assignment `kern`, each a fixture's name.
    fn new(run: &str, configs: &[&str], font: &str, kern: Option<&str>) -> Self {
        let directory = support::scratch("sweep-facts", run);
        let mut entries = Vec::new();
        for config in configs {
            support::write_tables(
                &directory,
                config,
                &read(&fixture(&format!("head-{config}.txt"))),
                &read(&fixture(&format!("joins-{config}.tsv"))),
                STAMP,
            );
            entries.push(support::table_entry(&directory, config));
        }
        let extras: Value =
            serde_json::from_str(&read(&fixture("extras.json"))).expect("extras.json");
        let request = json!({
            "format": "ams-sweep-facts-request/1",
            "inputs": STAMP,
            "tables": entries,
            "cosmetic": extras["cosmetic"],
            "font": path_text(&fixture(font)),
            "kern_classes": kern.map(|name| path_text(&manifest(name))),
            "output": path_text(&directory.join("facts.json")),
        });
        Self { directory, request }
    }

    fn output(&self) -> PathBuf {
        self.directory.join("facts.json")
    }

    /// Runs the binary over the spec `spec` (a fixture's name) and the request as it stands, with `flags`.
    fn run(&self, spec: &str, flags: &[&str]) -> Output {
        let request = self.directory.join("request.json");
        std::fs::write(&request, self.request.to_string()).expect("writable");
        Command::new(BUILD)
            .arg("sweep-facts")
            .arg(fixture(spec))
            .arg(&request)
            .args(flags)
            .output()
            .expect("the binary this crate just built runs")
    }
}

const KERN: &str = "tests/fixtures/sweep-facts/kern-classes.json";
const MARKED_KERN: &str = "tests/golden/glyph-chain/marked/kern-classes.json";

/// One case: its golden's name, the spec, the table configurations, the font and the kern assignment it is written over, and the glyph and cell counts it answers.
struct Case {
    name: &'static str,
    spec: &'static str,
    configs: &'static [&'static str],
    font: &'static str,
    kern: Option<&'static str>,
    counts: (usize, usize),
}

impl Case {
    fn of(
        name: &'static str,
        spec: &'static str,
        configs: &'static [&'static str],
        font: &'static str,
        kern: Option<&'static str>,
        counts: (usize, usize),
    ) -> Self {
        Self {
            name,
            spec,
            configs,
            font,
            kern,
            counts,
        }
    }
}

/// Each case writes its golden's facts byte for byte and answers the font's glyph count and the minted cells' count.
#[test]
fn every_case_writes_its_goldens_facts() {
    let cases = [
        Case::of(
            "kerned",
            "spec.json",
            &CONFIGS,
            "Senior.otf",
            Some(KERN),
            (171, 117),
        ),
        Case::of(
            "unkerned",
            "spec.json",
            &CONFIGS,
            "Senior.otf",
            None,
            (171, 117),
        ),
        Case::of(
            "marked",
            "spec.json",
            &CONFIGS,
            "Senior.otf",
            Some(MARKED_KERN),
            (171, 117),
        ),
        Case::of(
            "plain",
            "spec-plain.json",
            &CONFIGS,
            "Senior.otf",
            Some(KERN),
            (171, 117),
        ),
        Case::of("font-only", "spec.json", &[], "Senior.otf", None, (171, 0)),
    ];
    for Case {
        name,
        spec,
        configs,
        font,
        kern,
        counts: (glyphs, cells),
    } in cases
    {
        let run = Run::new(&format!("case-{name}"), configs, font, kern);
        let output = run.run(spec, &[]);
        assert!(output.status.success(), "{name}: {}", text(&output.stderr));
        assert_eq!(
            text(&output.stdout),
            format!(
                "{{\"format\":\"ams-sweep-facts-answer/1\",\"glyphs\":{glyphs},\"cells\":{cells}}}\n"
            ),
            "{name}"
        );
        assert!(output.stderr.is_empty(), "{name}");
        expect_golden(name, &std::fs::read(run.output()).expect("the facts"));
    }
}

/// `--timings` adds one `[t]` line a stage after the answer, the kern assignment's when the request names one.
#[test]
fn the_timings_name_each_stage() {
    let run = Run::new("timings", &CONFIGS, "Senior.otf", Some(KERN));
    let output = run.run("spec.json", &["--timings"]);
    assert!(output.status.success(), "{}", text(&output.stderr));
    let stages: Vec<String> = text(&output.stderr)
        .lines()
        .map(|line| line.split(' ').nth(1).expect("a stage").to_owned())
        .collect();
    assert_eq!(
        stages,
        [
            "sweep_facts_read",
            "sweep_facts_kern",
            "glyph_minting",
            "sweep_facts_font",
            "sweep_facts_write",
            "sweep_facts_total"
        ]
    );
    assert!(
        text(&output.stderr)
            .lines()
            .all(|line| line.starts_with("[t] ") && line.ends_with('s'))
    );
}

/// Runs a request changed by `change` and returns its exit code and stderr, holding that a refusal writes nothing.
fn refused(run: &str, change: impl FnOnce(&mut Run)) -> (i32, String) {
    let mut case = Run::new(run, &CONFIGS, "Senior.otf", Some(KERN));
    change(&mut case);
    let output = case.run("spec.json", &[]);
    assert!(output.stdout.is_empty(), "{run}");
    assert!(!case.output().exists(), "{run}: a refusal wrote the facts");
    (
        output.status.code().expect("an exit code"),
        text(&output.stderr),
    )
}

#[test]
fn a_request_out_of_shape_is_refused() {
    let (code, stderr) = refused("request", |run| {
        run.request
            .as_object_mut()
            .expect("an object")
            .remove("output");
    });
    assert_eq!(code, 1);
    assert!(
        stderr.ends_with("request.json: the request holds the fields [\"cosmetic\", \"font\", \"format\", \"inputs\", \"kern_classes\", \"tables\"], where it holds exactly [\"cosmetic\", \"font\", \"format\", \"inputs\", \"kern_classes\", \"output\", \"tables\"]\n"),
        "{stderr}"
    );
    assert!(stderr.starts_with("ams-build: "), "{stderr}");
}

#[test]
fn a_font_that_does_not_read_is_refused() {
    let mut font = PathBuf::new();
    let (code, stderr) = refused("unread-font", |run| {
        font = run.directory.join("Broken.otf");
        std::fs::write(&font, b"not a font").expect("writable");
        run.request["font"] = json!(path_text(&font));
    });
    assert_eq!(code, 1);
    assert!(
        stderr.starts_with(&format!(
            "ams-build: {}: it is not an OpenType font: ",
            path_text(&font)
        )),
        "{stderr}"
    );
    assert_eq!(stderr.lines().count(), 1);
}

/// A font the compile wrote that is no build's of these tables, the compile's Junior golden, is refused naming a cell's glyph it lacks.
#[test]
fn a_font_that_lacks_a_minted_cells_glyph_is_refused() {
    let font = manifest("tests/golden/compile/junior-Regular.otf");
    let (code, stderr) = refused("other-font", |run| {
        run.request["font"] = json!(path_text(&font));
    });
    assert_eq!(code, 1);
    assert_eq!(
        stderr,
        format!(
            "ams-build: {}: it has no glyph qsDay.full, the glyph a settled cell of these tables is minted as: the font and these tables are not one build's\n",
            path_text(&font)
        )
    );
}

#[test]
fn a_kern_assignment_of_another_format_is_refused_naming_the_file() {
    let mut kern = PathBuf::new();
    let (code, stderr) = refused("kern-format", |run| {
        kern = run.directory.join("kern-classes.json");
        std::fs::write(
            &kern,
            r#"{"format": "ams-kern-classes/1", "leading": {}, "following": {}, "values": []}"#,
        )
        .expect("writable");
        run.request["kern_classes"] = json!(path_text(&kern));
    });
    assert_eq!(code, 1);
    assert_eq!(
        stderr,
        format!(
            "ams-build: {}: not a ams-kern-classes/2 document\n",
            path_text(&kern)
        )
    );
}

#[test]
fn tables_of_another_stamp_are_refused() {
    let (code, stderr) = refused("stamp", |run| {
        run.request["inputs"] = json!("another-stamp");
    });
    assert_eq!(code, 1);
    assert!(stderr.starts_with("ams-build: "), "{stderr}");
    assert!(stderr.contains("another-stamp"), "{stderr}");
    assert_eq!(stderr.lines().count(), 1);
}

#[test]
fn a_usage_mistake_exits_2_with_the_usage() {
    let usage = "usage: ams-build sweep-facts <spec> <request> [--timings]\n";
    let missing = Command::new(BUILD)
        .args(["sweep-facts", "spec.json"])
        .output()
        .expect("runs");
    assert_eq!(missing.status.code(), Some(2));
    assert!(missing.stdout.is_empty());
    assert_eq!(text(&missing.stderr), usage);
    let flag = Command::new(BUILD)
        .args(["sweep-facts", "spec.json", "request.json", "--bogus"])
        .output()
        .expect("runs");
    assert_eq!(flag.status.code(), Some(2));
    assert_eq!(
        text(&flag.stderr),
        format!("ams-build: unknown flag --bogus\n{usage}")
    );
}

/// An output that names the font, under another spelling of its path, or the request is refused before anything is read, and the file stays as it was.
#[test]
fn an_output_that_names_an_input_is_refused() {
    let mut font = PathBuf::new();
    let (code, stderr) = refused("output-font", |run| {
        font = run.directory.join("Senior.otf");
        std::fs::copy(fixture("Senior.otf"), &font).expect("copyable");
        run.request["font"] = json!(path_text(&font));
        run.request["output"] = json!(path_text(&run.directory.join(".").join("Senior.otf")));
    });
    assert_eq!(code, 1);
    assert!(
        stderr.contains(&format!(
            "names the file of font, {}, which the facts are read from",
            path_text(&font)
        )),
        "{stderr}"
    );
    assert_eq!(
        std::fs::read(&font).expect("the font"),
        std::fs::read(fixture("Senior.otf")).expect("the fixture")
    );
    let (code, stderr) = refused("output-request", |run| {
        run.request["output"] = json!(path_text(&run.directory.join("request.json")));
    });
    assert_eq!(code, 1);
    assert!(stderr.contains("names the file of the request"), "{stderr}");
    assert_eq!(stderr.lines().count(), 1);
}

/// A write that fails, here into a directory the run cannot write, leaves the facts an earlier run wrote whole, and no staging file.
#[test]
fn a_failed_write_leaves_the_earlier_facts_whole() {
    use std::os::unix::fs::PermissionsExt as _;
    let run = Run::new("failed-write", &CONFIGS, "Senior.otf", Some(KERN));
    let output = run.directory.join("out").join("facts.json");
    std::fs::create_dir_all(output.parent().expect("a directory")).expect("makeable");
    std::fs::write(&output, b"earlier facts\n").expect("writable");
    let mut request = run.request.clone();
    request["output"] = json!(path_text(&output));
    let changed = Run {
        directory: run.directory.clone(),
        request,
    };
    let locked = output.parent().expect("a directory");
    std::fs::set_permissions(locked, std::fs::Permissions::from_mode(0o555)).expect("lockable");
    let result = changed.run("spec.json", &[]);
    std::fs::set_permissions(locked, std::fs::Permissions::from_mode(0o755)).expect("unlockable");
    assert_eq!(result.status.code(), Some(1));
    assert!(result.stdout.is_empty());
    let stderr = text(&result.stderr);
    assert!(
        stderr.starts_with(&format!("ams-build: {}: ", path_text(&output))),
        "{stderr}"
    );
    assert_eq!(
        std::fs::read(&output).expect("the earlier facts"),
        b"earlier facts\n"
    );
    assert!(!locked.join("facts.json.partial").exists());
}
