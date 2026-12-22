//! `ams-build after-tables` through its command line ([its module docs](../src/after_tables.rs) specify the request, the run, the lines and the answer), over the kern inventory's `mini-kernable` fixture (`tests/fixtures/kern-inventory/mini-kernable/`: `engine/test_glyph_chain_exec.py`'s `kernable_spec`, its tables under `default` and `ss03`, its Manual page and its glyph-name map), compiled with a small glyph store: the files a run writes and the order it writes them in, held to what `glyph-chain`, `readback` and `kern-inventory` write and answer over the same inputs, each in a process of its own; what a second run keeps and counts; each refusal's class, message, phases and the files written before it; the lines; the answer's form; and the requests and command lines it refuses.
//!
//! A report that does not pass, a sidecar that does not cover the font and a sidecar read-back refuses are reached only by changing the plan or the sidecar between the emission and read-back, inside the one process, so the module's unit tests hold those. They hold the order of a run's writes too, by the sequence the writers record as they write, since two files' modification times can tie.
//!
//! The goldens under `tests/golden/after-tables/` are the crate's own output with the scratch directory's path, the seconds and the peaks masked. After a change that means to move them, rewrite them with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test after_tables
//! ```
//!
//! and read the difference before keeping them.

mod support;

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};
use support::{manifest, read};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const FIXTURE: &str = "tests/fixtures/kern-inventory/mini-kernable";
/// The stamp the kern inventory's own tests stamp the fixture's tables with, so the inventory built here is that suite's golden.
const STAMP: &str = "kern-inventory-cli";
const CONFIGS: [&str; 2] = ["default", "ss03"];
const PAGES: [&str; 2] = ["site/the-manual.html", "site/index.html"];
const WINDOWS_MARKER: &str = "# ams-windows/3\t";
const COUNTS_ENV: &str = "AMS_OUTPUT_COUNTS";
/// The files a run writes, in the order it writes them.
const CHAIN_FILES: [&str; 4] = [
    "behavior_classes.json",
    "Senior-Regular.otf",
    "Senior-Bold.otf",
    "Senior.fea",
];
const WRITTEN: [&str; 11] = [
    "behavior_classes.json",
    "Senior-Regular.otf",
    "Senior-Bold.otf",
    "Senior.fea",
    "kern.tsv",
    "shipped-order.bin",
    "readback_summary.json",
    "kern-classes.json",
    "Senior.glyph-facts.json",
    "kern-inventory.json",
    "pipeline_summary.json",
];
const LEFTOVER: &str = "Senior-Regular.layout-base.json";

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

fn path_text(path: &Path) -> String {
    path.to_str().expect("Unicode").to_owned()
}

/// Holds `actual` to the golden file `file`, or writes it there with `AMS_BLESS_GOLDEN` set.
fn expect_golden(file: &str, actual: &str) {
    let path = manifest(&format!("tests/golden/after-tables/{file}"));
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::create_dir_all(path.parent().expect("a golden has a directory"))
            .expect("makeable");
        std::fs::write(&path, actual).expect("writable");
        return;
    }
    assert_eq!(actual, read(&path), "{file}");
}

/// One run's inputs under `in/` of its scratch directory, the request over them, and `out/`, where everything the run writes goes.
struct Run {
    directory: PathBuf,
    request: Value,
}

impl Run {
    /// The fixture's spec and tables, each configuration's head line edited through `edit`, a glyph store of two letters, and the request a build's run makes over them: the shipped order written to a file under `out/`, and the inventory built from the fixture's page and glyph-name map.
    fn new(name: &str, edit: &dyn Fn(&str, &mut Value)) -> Self {
        let directory = support::scratch("after-tables", name);
        let (input, out) = (directory.join("in"), directory.join("out"));
        std::fs::create_dir_all(input.join("store")).expect("makeable");
        std::fs::create_dir_all(&out).expect("makeable");
        let fixture = manifest(FIXTURE);
        std::fs::write(input.join("spec.json"), read(&fixture.join("spec.json")))
            .expect("writable");
        let mut entries = Vec::new();
        for config in CONFIGS {
            let line = read(&fixture.join(format!("head-{config}.txt")));
            let mut head: Value = serde_json::from_str(
                line.strip_prefix(WINDOWS_MARKER)
                    .expect("a head line")
                    .trim_end(),
            )
            .expect("JSON");
            edit(config, &mut head);
            support::write_tables(
                &input,
                config,
                &format!("{WINDOWS_MARKER}{head}\n"),
                &read(&fixture.join(format!("joins-{config}.tsv"))),
                STAMP,
            );
            entries.push(support::table_entry(&input, config));
        }
        std::fs::copy(
            manifest("tests/fixtures/compile/glyph_data/metadata.yaml"),
            input.join("store/metadata.yaml"),
        )
        .expect("copyable");
        std::fs::write(
            input.join("store/letters.yaml"),
            "glyphs:\n  A.prop:\n    bitmap: [\" # \", \"# #\", \"###\", \"# #\"]\n  a.prop:\n    bitmap: [\"## \", \"###\"]\n",
        )
        .expect("writable");
        std::fs::write(
            input.join("names.yaml"),
            glyph_names(&read(&fixture.join("spec.json"))),
        )
        .expect("writable");
        let at = |name: &str| path_text(&out.join(name));
        let mut chain = json!({
            "format": "ams-glyph-chain-request/1",
            "inputs": STAMP,
            "tables": entries,
            "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
            "answered": [],
            "emit": {
                "midword": null,
                "outputs": {
                    "substitution": null,
                    "cursive": null,
                    "kern": null,
                    "behavior_classes": at("behavior_classes.json"),
                    "emitted_order": null,
                    "plan": null,
                },
                "answered": ["emitted_order", "plan"],
                "contexts": true,
            },
            "compile": {
                "glyph_files": [
                    path_text(&input.join("store/letters.yaml")),
                    path_text(&input.join("store/metadata.yaml")),
                ],
                "glyph_names": path_text(&input.join("names.yaml")),
                "outputs": {"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")},
                "fea": at("Senior.fea"),
            },
        });
        let extras: Value =
            serde_json::from_str(&read(&fixture.join("extras.json"))).expect("extras.json");
        for (key, value) in extras.as_object().expect("an object") {
            chain[key] = value.clone();
        }
        let request = json!({
            "format": "ams-after-tables-request/1",
            "chain": chain,
            "outputs": {
                "kern_tsv": at("kern.tsv"),
                "readback_summary": at("readback_summary.json"),
                "kern_classes": at("kern-classes.json"),
                "glyph_facts": at("Senior.glyph-facts.json"),
                "pipeline_summary": at("pipeline_summary.json"),
            },
            "leftover": at(LEFTOVER),
            "ship": at("shipped-order.bin"),
            "commit": "95521363",
            "root": path_text(&input),
            "inventory": {
                "pages": PAGES.iter().map(|name| json!({"name": name, "path": path_text(&fixture.join(name))})).collect::<Vec<_>>(),
                "glyph_names": path_text(&fixture.join("glyph-names.yaml")),
                "target": at("kern-inventory.json"),
            },
        });
        Self { directory, request }
    }

    fn whole(name: &str) -> Self {
        Self::new(name, &|_, _| {})
    }

    fn input(&self, name: &str) -> PathBuf {
        self.directory.join("in").join(name)
    }

    fn out(&self, name: &str) -> PathBuf {
        self.directory.join("out").join(name)
    }

    /// Runs the binary over the spec and the request as they stand with `flags`, its writes counted in `counts` when given.
    fn run_counting(&self, flags: &[&str], counts: Option<&Path>) -> Output {
        let request = self.input("request.json");
        std::fs::write(&request, self.request.to_string()).expect("writable");
        let mut command = Command::new(BUILD);
        command
            .arg("after-tables")
            .arg(self.input("spec.json"))
            .arg(&request)
            .args(flags)
            .env_remove(COUNTS_ENV);
        if let Some(counts) = counts {
            command.env(COUNTS_ENV, counts);
        }
        command
            .output()
            .expect("the binary this crate just built runs")
    }

    fn run(&self, flags: &[&str]) -> Output {
        self.run_counting(flags, None)
    }

    /// The names of the files under `out/`.
    fn files(&self) -> BTreeSet<String> {
        std::fs::read_dir(self.directory.join("out"))
            .expect("listable")
            .map(|entry| {
                entry
                    .expect("an entry")
                    .file_name()
                    .into_string()
                    .expect("Unicode")
            })
            .collect()
    }

    /// `text` with the scratch directory's path masked.
    fn masked(&self, text: &str) -> String {
        text.replace(&path_text(&self.directory), "<scratch>")
    }
}

/// A glyph-name map that gives each rune of the dump `spec` with a code point that code point, as `postscript_glyph_names.yaml` names the letters, so the compile maps each where its rune file does.
fn glyph_names(spec: &str) -> String {
    let spec: Value = serde_json::from_str(spec).expect("JSON");
    let mut names = String::new();
    for (name, rune) in spec["runes"].as_object().expect("the dump's runes") {
        if let Some(codepoint) = rune["codepoint"].as_u64() {
            names.push_str(&format!("{name}: {codepoint}\n"));
        }
    }
    names
}

fn named(names: &[&str]) -> BTreeSet<String> {
    names.iter().map(|name| (*name).to_owned()).collect()
}

fn answer(output: &Output) -> Value {
    assert!(output.status.success(), "{}", text(&output.stderr));
    let line = text(&output.stdout);
    assert!(line.ends_with('\n') && line.matches('\n').count() == 1);
    serde_json::from_str(&line).expect("JSON")
}

fn keys(value: &Value) -> Vec<&str> {
    value
        .as_object()
        .expect("an object")
        .keys()
        .map(String::as_str)
        .collect()
}

fn phases(answer: &Value) -> Vec<&str> {
    answer["phases"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|phase| {
            assert_eq!(keys(phase), ["name", "seconds", "resident", "footprint"]);
            assert!(phase["seconds"].is_number());
            assert!(phase["resident"].as_u64().is_some_and(|bytes| bytes > 0));
            phase["name"].as_str().expect("a name")
        })
        .collect()
}

/// The refusal a run answered: its class and its message.
fn refused(answer: &Value) -> (&str, &str) {
    assert_eq!(keys(answer), ["format", "phases", "refused"]);
    (
        answer["refused"]["class"].as_str().expect("a class"),
        answer["refused"]["message"].as_str().expect("a message"),
    )
}

/// A printed line with its seconds and its peak masked.
fn masked_line(line: &str) -> String {
    let Some(rest) = line.strip_prefix("[t] ") else {
        return line.to_owned();
    };
    let mut words: Vec<String> = rest.split(' ').map(str::to_owned).collect();
    words[1] = "*s".to_owned();
    for word in &mut words {
        if word.starts_with("rss_gb=") {
            *word = "rss_gb=*".to_owned();
        }
    }
    format!("[t] {}", words.join(" "))
}

/// The other subcommands' outputs over the same chain request, each in a process of its own: `glyph-chain` writing every text under `alone/`, then `readback` of the fonts the run under test wrote.
fn alone(run: &Run) -> (PathBuf, Value, Value) {
    let directory = run.directory.join("alone");
    std::fs::create_dir_all(&directory).expect("makeable");
    let at = |name: &str| path_text(&directory.join(name));
    let mut chain = run.request["chain"].clone();
    for (key, file) in [
        ("kern_tsv", "kern.tsv"),
        ("kern_classes", "kern-classes.json"),
        ("glyph_facts", "Senior.glyph-facts.json"),
        ("summary", "summary.json"),
    ] {
        chain["outputs"][key] = json!(at(file));
    }
    for (key, file) in [
        ("behavior_classes", "behavior_classes.json"),
        ("emitted_order", "emitted-order.tsv"),
        ("plan", "plan.json"),
    ] {
        chain["emit"]["outputs"][key] = json!(at(file));
    }
    chain["emit"]["answered"] = json!([]);
    chain["compile"]["outputs"] =
        json!({"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")});
    chain["compile"]["fea"] = json!(at("Senior.fea"));
    std::fs::write(directory.join("chain.json"), chain.to_string()).expect("writable");
    let chained = Command::new(BUILD)
        .arg("glyph-chain")
        .arg(run.input("spec.json"))
        .arg(directory.join("chain.json"))
        .output()
        .expect("the binary runs");
    let chained = answer(&chained);
    let mut glyphs: Vec<(Value, Value)> = Vec::new();
    for group in ["cells", "bare", "copies", "cosmetic", "variation", "dots"] {
        for item in chained["glyphs"][group].as_array().expect("a list") {
            let record = &item["record"];
            let glyph = json!({
                "name": record["name"],
                "bitmap": record["bitmap"],
                "y_offset": record["y_offset"],
                "advance_width": record["advance_width"],
            });
            match glyphs.iter_mut().find(|(cell, _)| *cell == item["cell"]) {
                Some((_, held)) => *held = glyph,
                None => glyphs.push((item["cell"].clone(), glyph)),
            }
        }
    }
    let spec: Value = serde_json::from_str(&read(&run.input("spec.json"))).expect("JSON");
    let runes = spec["runes"].as_object().expect("the dump's runes");
    let codepoints: serde_json::Map<String, Value> = runes
        .iter()
        .map(|(name, rune)| (name.clone(), rune["codepoint"].clone()))
        .collect();
    let compile = &run.request["chain"]["compile"];
    let request = json!({
        "format": "ams-readback/2",
        "font": compile["outputs"]["regular"],
        "bold": compile["outputs"]["bold"],
        "plan": at("plan.json"),
        "variation_sequences": chained["variation_sequences"],
        "coverage": {
            "facts": read(&directory.join("Senior.glyph-facts.json")),
            "runes": runes.keys().collect::<Vec<_>>(),
        },
        "intent_sources": {
            "glyphs": glyphs.into_iter().map(|(_, glyph)| glyph).collect::<Vec<_>>(),
            "rune_codepoints": codepoints,
            "glyph_files": compile["glyph_files"],
            "glyph_names": compile["glyph_names"],
            "root": run.request["root"],
        },
    });
    std::fs::write(directory.join("readback.json"), request.to_string()).expect("writable");
    let read_back = Command::new(BUILD)
        .arg("readback")
        .arg(directory.join("readback.json"))
        .output()
        .expect("the binary runs");
    (directory, chained, answer(&read_back))
}

/// A run writes its files and answers the summary it wrote; the order it writes them in is held where it cannot tie, by the sequence the writers record in the module's unit tests, and by each refusal's files below. Every file is byte for byte what `glyph-chain` writes over the same chain request in its own process, the shipped order is that process's order and contexts under the line that counts them, the read-back summary is what `readback` answers for the fonts on disk with the intent's sources, and the inventory is the one `kern-inventory` builds over the fixture, its suite's golden.
#[test]
fn a_run_writes_what_the_three_processes_write_in_the_build_s_order() {
    let run = Run::whole("whole");
    std::fs::write(run.out(LEFTOVER), "{}\n").expect("writable");
    let output = run.run(&["--timings"]);
    let answered = answer(&output);
    assert_eq!(keys(&answered), ["format", "phases", "summary"]);
    assert_eq!(answered["format"], "ams-after-tables/1");
    assert_eq!(
        phases(&answered),
        ["glyph_chain", "font_intent", "readback", "kern_inventory"]
    );
    assert_eq!(run.files(), named(&WRITTEN));

    let summary = read(&run.out("pipeline_summary.json"));
    assert_eq!(
        serde_json::from_str::<Value>(&summary).expect("JSON"),
        answered["summary"]
    );
    assert_eq!(
        keys(&answered["summary"]),
        [
            "configs",
            "rules_per_config",
            "settled_cell_glyphs",
            "total_glyphs",
            "gsub_rule_count",
            "kern_facing_pairs",
            "kern_rules",
            "defect_errors",
            "defect_flags",
            "unused_records",
            "waiting_on_absent_family",
            "unmatched_allows",
            "notes",
            "variation_sequences",
            "font",
            "bold_font",
        ]
    );
    expect_golden("pipeline_summary.json", &run.masked(&summary));
    expect_golden(
        "readback_summary.json",
        &run.masked(&read(&run.out("readback_summary.json"))),
    );
    let lines: Vec<String> = text(&output.stderr).lines().map(masked_line).collect();
    expect_golden("lines.txt", &format!("{}\n", lines.join("\n")));

    let (directory, chained, read_back) = alone(&run);
    for name in [
        "behavior_classes.json",
        "Senior-Regular.otf",
        "Senior-Bold.otf",
        "Senior.fea",
        "kern.tsv",
        "kern-classes.json",
        "Senior.glyph-facts.json",
    ] {
        assert!(
            std::fs::read(run.out(name)).expect("written")
                == std::fs::read(directory.join(name)).expect("written"),
            "{name} differs from the glyph chain's own"
        );
    }
    let contexts = chained["emission"]["contexts"]
        .as_object()
        .expect("an object");
    let order = read(&directory.join("emitted-order.tsv"));
    let mut shipped = json!({
        "format": "ams-shipped-order/1",
        "order": order.len(),
        "contexts": contexts.iter().map(|(config, text)| json!([config, text.as_str().expect("text").len()])).collect::<Vec<_>>(),
    })
    .to_string();
    shipped.push('\n');
    shipped.push_str(&order);
    for context in contexts.values() {
        shipped.push_str(context.as_str().expect("text"));
    }
    assert!(
        read(&run.out("shipped-order.bin")) == shipped,
        "the shipped order differs from the glyph chain's own"
    );
    assert_eq!(
        read(&run.out("readback_summary.json")),
        read_back["summary"].as_str().expect("a summary")
    );
    assert_eq!(read_back["coverage"], Value::Null);
    let mut whole = chained["summary"].clone();
    let fields = whole.as_object_mut().expect("an object");
    fields.insert(
        "gsub_rule_count".to_owned(),
        chained["emission"]["gsub_rule_count"].clone(),
    );
    fields.insert(
        "kern_rules".to_owned(),
        chained["emission"]["kern_rules"].clone(),
    );
    fields.insert(
        "font".to_owned(),
        json!(path_text(&run.out("Senior-Regular.otf"))),
    );
    fields.insert(
        "bold_font".to_owned(),
        json!(path_text(&run.out("Senior-Bold.otf"))),
    );
    assert_eq!(answered["summary"], whole);
    assert_eq!(
        read(&run.out("kern-inventory.json")),
        read(&manifest(
            "tests/golden/kern-inventory/mini-kernable/kern-inventory.json"
        ))
    );
}

/// A second run over the same outputs keeps every file but the shipped order, which it hands over again: each of the five counted files is counted `kept` where the first run counted it `changed`, the inventory is kept and counts nothing, and no file is written anew. Without `--timings` a run writes nothing on stderr.
#[test]
fn a_second_run_keeps_and_counts_what_the_first_wrote() {
    let run = Run::whole("kept");
    let counts = run.input("counts.tsv");
    let outcomes = |output: &Output| -> Vec<String> {
        assert!(output.status.success());
        let lines = read(&counts)
            .lines()
            .map(|line| line.split('\t').next().expect("an outcome").to_owned())
            .collect();
        std::fs::write(&counts, "").expect("writable");
        lines
    };
    std::fs::write(&counts, "").expect("writable");
    let first = run.run_counting(&[], Some(&counts));
    assert_eq!(text(&first.stderr), "");
    assert_eq!(outcomes(&first), ["changed"; 6]);
    let signature = |name: &str| {
        use std::os::unix::fs::MetadataExt as _;
        let meta = std::fs::metadata(run.out(name)).expect("written");
        (meta.ino(), meta.mtime(), meta.mtime_nsec())
    };
    let kept: Vec<&str> = WRITTEN
        .iter()
        .copied()
        .filter(|name| *name != "shipped-order.bin")
        .collect();
    let before: Vec<_> = kept.iter().map(|name| signature(name)).collect();
    let second = run.run_counting(&["--timings"], Some(&counts));
    assert_eq!(outcomes(&second), ["kept"; 5]);
    assert_eq!(
        kept.iter().map(|name| signature(name)).collect::<Vec<_>>(),
        before
    );
    let lines = text(&second.stderr);
    assert!(lines.contains("\n[t] kern_inventory "), "{lines}");
    assert!(lines.trim_end().ends_with("s kept=true"), "{lines}");
    assert_eq!(answer(&second)["summary"], answer(&first)["summary"]);
}

/// The inventory is kept only when it is stamped for the run's tables, pages and glyph-name map and holds what the run resolved: one emptied by hand under a stamp that still holds, whose shape holds too, one that breaks the shape, an edited glyph-name map and an edited page are each answered with a whole inventory, renamed over the one there, and the `[t] kern_inventory` line counts its texts in place of `kept=true`.
#[test]
fn an_inventory_that_does_not_hold_is_written_anew() {
    let mut run = Run::whole("inventory-anew");
    let target = run.out("kern-inventory.json");
    assert!(run.run(&[]).status.success());
    let whole = read(&target);
    let inode = || {
        use std::os::unix::fs::MetadataExt as _;
        std::fs::metadata(&target).expect("written").ino()
    };
    let line = |output: &Output| -> String {
        assert!(output.status.success(), "{}", text(&output.stderr));
        text(&output.stderr)
            .lines()
            .find(|line| line.starts_with("[t] kern_inventory "))
            .expect("the line")
            .to_owned()
    };
    let mut emptied: Value = serde_json::from_str(&whole).expect("JSON");
    for list in ["pairs", "joined", "texts", "rune_pairs"] {
        assert!(!emptied[list].as_array().expect("a list").is_empty());
        emptied[list] = json!([]);
    }
    let mut broken: Value = serde_json::from_str(&whole).expect("JSON");
    broken["texts"][0]["x"] = json!([]);
    for doctored in [emptied, broken] {
        std::fs::write(&target, format!("{doctored}\n")).expect("writable");
        let before = inode();
        let printed = line(&run.run(&["--timings"]));
        assert!(printed.contains(" facing_pairs="), "{printed}");
        assert!(read(&target) == whole && inode() != before);
        assert!(line(&run.run(&["--timings"])).ends_with("s kept=true"));
    }
    let retyped = run.input("retyped.yaml");
    let edited = run.input("edited.html");
    let fixture = manifest(FIXTURE);
    std::fs::write(
        &retyped,
        read(&fixture.join("glyph-names.yaml")) + "# retyped\n",
    )
    .expect("writable");
    std::fs::write(&edited, read(&fixture.join(PAGES[0])) + "<p></p>\n").expect("writable");
    let mut manual = vec![stamp(&whole)];
    for (field, path) in [("glyph_names", &retyped), ("page", &edited)] {
        if field == "page" {
            run.request["inventory"]["pages"][0]["path"] = json!(path_text(path));
        } else {
            run.request["inventory"][field] = json!(path_text(path));
        }
        let printed = line(&run.run(&["--timings"]));
        assert!(printed.contains(" facing_pairs="), "{field}: {printed}");
        let moved = stamp(&read(&target));
        assert!(!manual.contains(&moved), "{field}");
        manual.push(moved);
        assert!(line(&run.run(&["--timings"])).ends_with("s kept=true"));
    }
}

/// Each settlement flag reaches the engine that settles the inventory's texts, and reaches it as itself. The Manual page holds one word, chosen so that one flag alone settles it differently: four ·May for `--candidacy-prospect`, and ·It·May·May·May for `--follower-prefer-slots-off`, under a spec whose ·May prefers its grounded loop before two more. The tables are the unedited spec's, so that second word's run is refused at the word, whose ·It breaks before a grounded ·May no table holds, and the flag's run gets past it to another text. A run with a word's own flag ends otherwise than one without it, in the inventory or in the refusal, and a run with the other flag ends as one with neither.
#[test]
fn each_settlement_flag_settles_the_inventory_s_texts() {
    const CANDIDACY: &str = "--candidacy-prospect";
    const SLOTS_OFF: &str = "--follower-prefer-slots-off";
    for (name, word, prefers, moving, still) in [
        (
            "mode-candidacy",
            "&#xE665;&#xE665;&#xE665;&#xE665;",
            false,
            CANDIDACY,
            SLOTS_OFF,
        ),
        (
            "mode-slots-off",
            "&#xE670;&#xE665;&#xE665;&#xE665;",
            true,
            SLOTS_OFF,
            CANDIDACY,
        ),
    ] {
        let mut run = Run::whole(name);
        let page = run.input("page.html");
        std::fs::write(&page, format!("<p>{word}</p>\n")).expect("writable");
        run.request["inventory"]["pages"] = json!([{"name": PAGES[0], "path": path_text(&page)}]);
        if prefers {
            let path = run.input("spec.json");
            let mut spec: Value = serde_json::from_str(&read(&path)).expect("JSON");
            let mut record = spec["runes"]["qsUtter"]["policy"]["prefer"][0].clone();
            let may = record["when"]["right"].clone();
            record["when"]["self_entry"] = Value::Null;
            record["when"]["right"]["then"] = may;
            record["cell"] = Value::Null;
            record["stance"] = json!("grounded-loop");
            record["provenance"] = json!(["glyph_data/runes/qsMay.yaml", "policy.prefer[0]"]);
            spec["runes"]["qsMay"]["policy"]["prefer"] = json!([record]);
            std::fs::write(&path, spec.to_string()).expect("writable");
        }
        let target = run.out("kern-inventory.json");
        let ends = |flags: &[&str]| -> Result<String, String> {
            let _ = std::fs::remove_file(&target);
            let answered = answer(&run.run(flags));
            if answered.get("refused").is_none() {
                return Ok(read(&target));
            }
            let (class, message) = refused(&answered);
            assert_eq!(class, "KernInventoryError");
            Err(message.to_owned())
        };
        let plain = ends(&[]);
        if prefers {
            assert_eq!(
                plain,
                Err("E670:E665:E665:E665 breaks between qsIt.sole and qsMay.grounded-loop.ex-y0 under default, which no facing pair holds".to_owned())
            );
        } else {
            assert!(plain.is_ok(), "{plain:?}");
        }
        assert!(ends(&[still]) == plain, "{name}: {still} moves it");
        assert!(ends(&[moving]) != plain, "{name}: {moving} is lost");
    }
}

/// An inventory stamped for other tables, which the ordinary build finds in place, is passed over without being parsed into memory: with a list of four million numbers in it, which takes 128 MB and more parsed and 8 MB as it lies, the run's resident peak rises from read-back's end to the inventory's by less than half of that, and the inventory is written anew. A damaged one is written anew too.
#[test]
fn an_inventory_for_other_tables_is_not_parsed() {
    let run = Run::whole("inventory-unparsed");
    let target = run.out("kern-inventory.json");
    assert!(run.run(&[]).status.success());
    let whole = read(&target);
    let held = format!("\"tables\":\"{STAMP}\"");
    assert_eq!(whole.matches(&held).count(), 1);
    let stale = whole
        .replace(&held, "\"tables\":\"other-tables\"")
        .replacen(
            '{',
            &format!("{{\"padding\":[0{}],", ",0".repeat(4_000_000)),
            1,
        );
    std::fs::write(&target, stale).expect("writable");
    let answered = answer(&run.run(&[]));
    let resident = |name: &str| -> u64 {
        let phase = phases(&answered).iter().position(|phase| *phase == name);
        answered["phases"][phase.expect("a phase")]["resident"]
            .as_u64()
            .expect("bytes")
    };
    let rise = resident("kern_inventory") - resident("readback");
    assert!(rise < 64_000_000, "{rise}");
    assert!(read(&target) == whole);
    std::fs::write(&target, &whole[..whole.len() / 2]).expect("writable");
    assert!(run.run(&[]).status.success());
    assert!(read(&target) == whole);
}

/// The digest an inventory's stamp carries of its sources besides the tables.
fn stamp(document: &str) -> String {
    let document: Value = serde_json::from_str(document).expect("JSON");
    document["stamp"]["manual"]
        .as_str()
        .expect("a digest")
        .to_owned()
}

/// A run with no `ship` and no `inventory`, as the accept's remake makes, hands over no order, writes no inventory and runs three phases.
#[test]
fn a_run_with_no_ship_and_no_inventory_writes_neither() {
    let mut run = Run::whole("no-ship-no-inventory");
    run.request["ship"] = Value::Null;
    run.request["inventory"] = Value::Null;
    run.request["commit"] = Value::Null;
    run.request["chain"]["emit"]["answered"] = json!(["plan"]);
    run.request["chain"]["emit"]["contexts"] = json!(false);
    let output = run.run(&["--timings"]);
    let answered = answer(&output);
    assert_eq!(
        phases(&answered),
        ["glyph_chain", "font_intent", "readback"]
    );
    let mut written = named(&WRITTEN);
    written.remove("shipped-order.bin");
    written.remove("kern-inventory.json");
    assert_eq!(run.files(), written);
    let lines = text(&output.stderr);
    let read_back = lines
        .lines()
        .find(|line| line.starts_with("[t] readback "))
        .expect("the line");
    assert!(
        read_back.contains("s settle_format2=") && !read_back.contains("commit="),
        "{read_back}"
    );
}

/// One kern record of the payload's form: ·It before ·Tea by a pixel, with `exit` as the follower's exit.
fn kern_record(exit: Value) -> Value {
    json!({
        "rune": "qsIt",
        "right": {"family": ["qsTea"], "klass": null, "stance": null, "exit": exit, "bitmap": null, "except_": [], "glyph": []},
        "by": -1,
        "stance": null,
        "entry": null,
        "bitmap": null,
        "why": null,
        "provenance": ["glyph_data/runes/qsIt.yaml", "kern[0]"],
    })
}

/// A run that refuses, with the leftover a build directory may still hold written before it: the answer, and whether the leftover is still there.
fn refusing(run: &Run) -> (Value, bool) {
    std::fs::write(run.out(LEFTOVER), "{}\n").expect("writable");
    let output = run.run(&["--timings"]);
    let answered = answer(&output);
    let stays = run.out(LEFTOVER).exists();
    let _ = std::fs::remove_file(run.out(LEFTOVER));
    (answered, stays)
}

/// What the chain refuses before any of its stages writes: a stamp its heads do not carry, a glyph file's document that is a list, the kern stage's authoring error and its broken invariant. Nothing is written, no phase ends, and the kern stage's refusals come after the two stages the chain timed.
#[test]
fn a_refusal_of_the_chain_s_inputs_or_its_kern_stage_writes_nothing() {
    let mut stamped = Run::whole("refused-stamp");
    stamped.request["chain"]["inputs"] = json!("another-stamp");
    let (answered, stays) = refusing(&stamped);
    let (class, message) = refused(&answered);
    assert_eq!(class, "GlyphChainError");
    assert!(
        message.ends_with(
            "the head is stamped \"kern-inventory-cli\" where the build is stamped \"another-stamp\""
        ),
        "{message}"
    );
    assert!(phases(&answered).is_empty() && stamped.files().is_empty() && stays);

    let listed = Run::whole("refused-list-document");
    let stray = listed.input("store/letters.yaml");
    std::fs::write(
        &stray,
        format!(
            "{}---\n- glyphs:\n    b.prop:\n      bitmap: [\"#\"]\n",
            read(&stray)
        ),
    )
    .expect("writable");
    let (answered, _) = refusing(&listed);
    assert_eq!(
        refused(&answered),
        (
            "GlyphChainError",
            format!(
                "{}: a document is not a mapping of glyphs, kern_groups, kerning, metadata",
                path_text(&stray)
            )
            .as_str()
        )
    );
    assert!(listed.files().is_empty());

    let mut unmatched = Run::whole("refused-kern-issue");
    unmatched.request["chain"]["kern"]["runes"]["qsIt"]["records"] =
        json!([kern_record(json!("top"))]);
    let output = unmatched.run(&["--timings"]);
    let answered = answer(&output);
    let (class, message) = refused(&answered);
    assert_eq!(class, "KernError");
    assert!(message.starts_with("E-KERN-UNMATCHED: "), "{message}");
    let issues = answered["refused"]["issues"].as_array().expect("a list");
    assert_eq!(issues.len(), 1);
    assert_eq!(
        message,
        format!(
            "{}: {}",
            issues[0][0].as_str().expect("a code"),
            issues[0][1].as_str().expect("a message")
        )
    );
    assert_eq!(keys(&answered["refused"]), ["class", "message", "issues"]);
    assert!(phases(&answered).is_empty() && unmatched.files().is_empty());
    let labels: Vec<String> = text(&output.stderr)
        .lines()
        .map(|line| line.split(' ').take(2).collect::<Vec<_>>().join(" "))
        .collect();
    assert_eq!(
        labels,
        [
            "[phase] glyph_chain",
            "[t] glyph_chain_read",
            "[t] glyph_minting"
        ]
    );

    let broken = Run::whole("refused-kern-internal");
    let joins = broken.input("joins-default.tsv");
    let mut rows: Vec<String> = read(&joins).lines().map(str::to_owned).collect();
    let at = rows
        .iter()
        .enumerate()
        .position(|(at, row)| at > 1 && row.split('\t').nth(2) != Some("break"))
        .expect("a row that joins");
    let mut fields: Vec<&str> = rows[at].split('\t').collect();
    fields[2] = "break";
    rows[at] = fields.join("\t");
    std::fs::write(&joins, format!("{}\n", rows.join("\n"))).expect("writable");
    let (answered, _) = refusing(&broken);
    let (class, message) = refused(&answered);
    assert_eq!(class, "KernInternalError");
    assert!(message.contains("exactly when"), "{message}");
    assert_eq!(keys(&answered["refused"]), ["class", "message"]);
    assert!(broken.files().is_empty());
}

/// A refused emission leaves `kern.tsv` written and nothing else: no emitted text, no font, no shipped order; the leftover stays, and the `[t] glyph_chain` line counts no kern rule.
#[test]
fn a_refused_emission_leaves_kern_tsv_alone() {
    let mut moving = Run::whole("refused-kern-plan");
    moving.request["chain"]["kern"]["runes"]["qsIt"]["records"] = json!([kern_record(Value::Null)]);
    std::fs::write(moving.out(LEFTOVER), "{}\n").expect("writable");
    let output = moving.run(&["--timings"]);
    let answered = answer(&output);
    let (class, message) = refused(&answered);
    assert_eq!(class, "KernPlanError");
    assert!(
        message.starts_with("qsTea.half") && message.contains("`selectable: true`"),
        "{message}"
    );
    assert_eq!(phases(&answered), ["glyph_chain"]);
    assert_eq!(moving.files(), named(&["kern.tsv", LEFTOVER]));
    let lines = text(&output.stderr);
    let chain = lines.lines().last().expect("a line");
    assert!(
        chain.starts_with("[t] glyph_chain ") && chain.contains(" kern_rules=0 rss_gb="),
        "{chain}"
    );
    assert!(!lines.contains("compile_font"), "{lines}");

    let folded = Run::new("refused-fold", &|config, head| {
        if config == "ss03" {
            head["buckets"].as_array_mut().expect("a list").pop();
        }
    });
    let (answered, stays) = refusing(&folded);
    let (class, message) = refused(&answered);
    assert_eq!(class, "EmitError");
    assert!(message.starts_with("ss03: the table carries "), "{message}");
    assert_eq!(folded.files(), named(&["kern.tsv"]));
    assert!(stays);
}

/// A refused compile leaves the emission's file, `kern.tsv` and the shipped order, which is handed over before the compile's refusal, and no font; the leftover stays, since no font replaced the ones it describes.
#[test]
fn a_refused_compile_leaves_the_emission_s_file_kern_tsv_and_the_shipped_order() {
    let run = Run::whole("refused-compile");
    let store = run.input("store/letters.yaml");
    std::fs::write(
        &store,
        format!(
            "{}  uniE000.prop:\n    base: A\n    top: undrawnaccent\n",
            read(&store)
        ),
    )
    .expect("writable");
    let (answered, stays) = refusing(&run);
    assert_eq!(
        refused(&answered),
        (
            "FontCompileError",
            "Composite glyph 'uniE000' references top accent 'undrawnaccent' which doesn't exist"
        )
    );
    assert_eq!(phases(&answered), ["glyph_chain"]);
    assert_eq!(
        run.files(),
        named(&["behavior_classes.json", "kern.tsv", "shipped-order.bin"])
    );
    assert!(stays);
}

/// Fonts that cannot be written end the run there and replace neither: over a finished run's outputs, with a letter redrawn and Bold in a directory that takes no new file, which nothing before the write can tell, the refusal names Bold and says why, both fonts and every other file of the earlier run's keep their bytes, no temporary file stays beside Regular, which was staged first, and the leftover stays, since no font replaced the ones it describes. The earlier run's shipped order is gone, as it is once any run starts. Once the directory takes files, the same run writes both fonts anew.
#[test]
fn fonts_that_cannot_be_written_end_the_run_and_replace_neither() {
    use std::os::unix::fs::PermissionsExt as _;
    let mut run = Run::whole("refused-font-write");
    let shelf = run.out("bold");
    std::fs::create_dir(&shelf).expect("makeable");
    let bold = shelf.join("Senior-Bold.otf");
    run.request["chain"]["compile"]["outputs"]["bold"] = json!(path_text(&bold));
    assert!(run.run(&[]).status.success());
    let written: Vec<PathBuf> = WRITTEN
        .iter()
        .filter(|name| **name != "shipped-order.bin")
        .map(|name| {
            if *name == "Senior-Bold.otf" {
                bold.clone()
            } else {
                run.out(name)
            }
        })
        .collect();
    let held = || -> Vec<Vec<u8>> {
        written
            .iter()
            .map(|path| std::fs::read(path).expect("written"))
            .collect()
    };
    let before = held();
    let mut files = run.files();

    let store = run.input("store/letters.yaml");
    let redrawn = read(&store).replace("\"###\", \"# #\"]", "\"# #\", \"###\"]");
    assert_ne!(redrawn, read(&store));
    std::fs::write(&store, redrawn).expect("writable");
    let allow = |mode| {
        std::fs::set_permissions(&shelf, std::fs::Permissions::from_mode(mode)).expect("ours");
    };
    allow(0o555);
    std::fs::write(run.out(LEFTOVER), "{}\n").expect("writable");
    let output = run.run(&["--timings"]);
    allow(0o755);
    let answered = answer(&output);
    assert_eq!(
        refused(&answered),
        (
            "GlyphChainError",
            format!("{}: Permission denied (os error 13)", path_text(&bold)).as_str()
        )
    );
    assert!(phases(&answered).is_empty());
    for ((path, before), after) in written.iter().zip(&before).zip(held()) {
        assert!(after == *before, "{} is rewritten", path.display());
    }
    files.insert(LEFTOVER.to_owned());
    files.remove("shipped-order.bin");
    assert_eq!(run.files(), files);
    assert_eq!(std::fs::read_dir(&shelf).expect("listable").count(), 1);

    assert_eq!(
        keys(&answer(&run.run(&[]))),
        ["format", "phases", "summary"]
    );
    let after = held();
    for ((path, before), after) in written.iter().zip(&before).zip(&after) {
        if path.extension().is_some_and(|extension| extension == "otf") {
            assert!(after != before, "{} is not written anew", path.display());
        }
    }
}

/// Glyph files the intent's sources refuse, which the compile wrote fonts from, end the run before read-back: the chain's files stand, the leftover is gone, and no summary is written.
#[test]
fn a_refusal_of_the_intent_s_sources_ends_the_run_before_read_back() {
    let run = Run::whole("refused-intent-sources");
    let store = run.input("store/letters.yaml");
    std::fs::write(
        &store,
        format!(
            "{}  uniE000.alt.prop:\n    bitmap: [\"#\"]\n  uniE000.prop.alt:\n    bitmap: [\"##\"]\n",
            read(&store)
        ),
    )
    .expect("writable");
    let (answered, stays) = refusing(&run);
    assert_eq!(
        refused(&answered),
        (
            "FontSourceError",
            "store/letters.yaml: glyph uniE000.alt.prop and store/letters.yaml: glyph uniE000.prop.alt both name uniE000.alt in the proportional fonts, of which the compile keeps only the later; rename one"
        )
    );
    assert_eq!(phases(&answered), ["glyph_chain"]);
    let mut written = named(&CHAIN_FILES);
    written.extend(named(&["kern.tsv", "shipped-order.bin"]));
    assert_eq!(run.files(), written);
    assert!(!stays);
}

/// A Manual page the inventory's words refuse ends the run after everything read-back lets through and before the inventory and the summary.
#[test]
fn a_refusal_of_the_inventory_leaves_everything_before_it() {
    let mut run = Run::whole("refused-inventory");
    let page = run.input("the-manual.html");
    std::fs::write(&page, "<p>&#1;</p>\n").expect("writable");
    run.request["inventory"]["pages"][0]["path"] = json!(path_text(&page));
    let (answered, _) = refusing(&run);
    assert_eq!(
        refused(&answered),
        (
            "KernInventoryRefusal",
            "site/the-manual.html:1: the numeric character reference &#1; names no character a Manual text holds: a control character, a surrogate, a noncharacter or a value past U+10FFFF"
        )
    );
    assert_eq!(
        phases(&answered),
        ["glyph_chain", "font_intent", "readback"]
    );
    let mut written = named(&WRITTEN);
    written.remove("kern-inventory.json");
    written.remove("pipeline_summary.json");
    assert_eq!(run.files(), written);
}

/// Two fields that reach one file by different spellings end the run before it writes anything, naming both: a `.` segment in a path still to be made, which would put the summary's JSON where the font goes, and a symbolic link to the output directory, which would put the kern classes over `kern.tsv`; and a path that is a file already there, reached through the link.
#[test]
fn two_paths_that_reach_one_file_are_refused_before_anything_is_written() {
    let mut dotted = Run::whole("one-file-dot");
    let out = path_text(&dotted.directory.join("out"));
    dotted.request["outputs"]["pipeline_summary"] = json!(format!("{out}/./Senior-Regular.otf"));
    let output = dotted.run(&[]);
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    assert_eq!(
        text(&output.stderr),
        format!(
            "ams-build: outputs.pipeline_summary names the file chain.compile.outputs.regular names: {out}/./Senior-Regular.otf and {out}/Senior-Regular.otf are one file\n"
        )
    );
    assert!(dotted.files().is_empty());

    let mut linked = Run::whole("one-file-link");
    let out = path_text(&linked.directory.join("out"));
    let link = linked.input("linked-out");
    std::os::unix::fs::symlink(linked.directory.join("out"), &link).expect("linkable");
    let through = format!("{}/kern.tsv", path_text(&link));
    linked.request["outputs"]["kern_classes"] = json!(through);
    let refusal = format!(
        "ams-build: outputs.kern_classes names the file outputs.kern_tsv names: {through} and {out}/kern.tsv are one file\n"
    );
    let output = linked.run(&[]);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(text(&output.stderr), refusal);
    assert!(linked.files().is_empty());
    std::fs::write(linked.out("kern.tsv"), "held\n").expect("writable");
    let output = linked.run(&[]);
    assert_eq!(output.status.code(), Some(1));
    assert_eq!(text(&output.stderr), refusal);
    assert_eq!(read(&linked.out("kern.tsv")), "held\n");
    assert_eq!(linked.files(), named(&["kern.tsv"]));
}

/// A path the run writes, removes or hands over that is a file the run reads ends the run before anything is written or removed: a `ship` that is a glyph file, which the stale order's removal would otherwise delete, an output that is a table's join table, and one that reaches the spec through a `.` segment.
#[test]
fn a_path_to_write_that_is_a_file_the_run_reads_is_refused_with_the_file_untouched() {
    let run = Run::whole("writes-an-input");
    let cases: [(&str, PathBuf, &str); 3] = [
        (
            "ship",
            run.input("store/letters.yaml"),
            "ship names a file the run reads, chain.compile.glyph_files[0]: ",
        ),
        (
            "kern_tsv",
            run.input("joins-ss03.tsv"),
            "outputs.kern_tsv names a file the run reads, chain.tables[1].joins: ",
        ),
        (
            "glyph_facts",
            run.directory.join("in/./spec.json"),
            "outputs.glyph_facts names a file the run reads, the spec: ",
        ),
    ];
    for (field, input, expected) in cases {
        let mut edited = Run {
            directory: run.directory.clone(),
            request: run.request.clone(),
        };
        if field == "ship" {
            edited.request["ship"] = json!(path_text(&input));
        } else {
            edited.request["outputs"][field] = json!(path_text(&input));
        }
        let before = std::fs::read(&input).expect("the input is there");
        let output = edited.run(&[]);
        assert_eq!(output.status.code(), Some(1), "{field}");
        assert!(output.stdout.is_empty(), "{field}");
        let stderr = text(&output.stderr);
        assert!(
            stderr.starts_with(&format!("ams-build: {expected}"))
                && stderr.ends_with(" are one file\n"),
            "{field}: {stderr}"
        );
        assert!(
            std::fs::read(&input).expect("the input is still there") == before,
            "{field}"
        );
        assert!(run.files().is_empty(), "{field}");
    }
}

/// A run whose request breaks the rule the module docs state, over a request `edit` changes, with the binary's stdin, stdout and stderr as `streams` sets them and its writes counted in `counts`: it exits 1 with `expected` in its one line and an empty stdout, `held`, a file under `in/` that holds `held` and a newline, keeps its bytes, and nothing stands under `out/` but what `edit` put there.
fn broken_rule(
    name: &str,
    edit: &dyn Fn(&mut Run),
    counts: Option<&str>,
    streams: &dyn Fn(&Run, &mut Command),
    expected: &str,
) {
    let mut run = Run::whole(name);
    std::fs::write(run.input("held"), "held\n").expect("writable");
    edit(&mut run);
    let before = run.files();
    let request = run.input("request.json");
    std::fs::write(&request, run.request.to_string()).expect("writable");
    let mut command = Command::new(BUILD);
    command
        .arg("after-tables")
        .arg(run.input("spec.json"))
        .arg(&request)
        .env_remove(COUNTS_ENV);
    if let Some(counts) = counts {
        command.env(COUNTS_ENV, run.directory.join(counts));
    }
    streams(&run, &mut command);
    let output = command
        .output()
        .expect("the binary this crate just built runs");
    let errors = run.masked(&text(&output.stderr));
    assert_eq!(output.status.code(), Some(1), "{name}: {errors}");
    assert!(output.stdout.is_empty(), "{name}");
    assert_eq!(errors, format!("ams-build: {expected}\n"), "{name}");
    assert_eq!(read(&run.input("held")), "held\n", "{name}");
    assert_eq!(run.files(), before, "{name}");
}

/// The staging path of the inventory's target and of a shipped order that is a file are the run's own: another output, a counts file or a file the run reads there, whose bytes the staging would take or rename away, ends the run before anything is written.
#[test]
fn a_path_at_a_staging_file_is_refused() {
    let quiet: &dyn Fn(&Run, &mut Command) = &|_, _| {};
    broken_rule(
        "staged-inventory",
        &|run| {
            let staging = path_text(&run.out("kern-inventory.json.partial"));
            run.request["outputs"]["kern_classes"] = json!(staging);
        },
        None,
        quiet,
        "outputs.kern_classes names the file inventory.target is staged at: <scratch>/out/kern-inventory.json.partial and <scratch>/out/kern-inventory.json.partial are one file",
    );
    broken_rule(
        "staged-order",
        &|run| {
            let staging = path_text(&run.directory.join("out/./Shipped-order.bin.partial"));
            run.request["outputs"]["kern_tsv"] = json!(staging);
        },
        None,
        quiet,
        "outputs.kern_tsv names the file ship is staged at: <scratch>/out/./Shipped-order.bin.partial and <scratch>/out/shipped-order.bin.partial are one file",
    );
    broken_rule(
        "staged-over-an-input",
        &|run| {
            let staging = run.out("kern-inventory.json.partial");
            std::fs::write(&staging, "<p>It</p>\n").expect("writable");
            run.request["inventory"]["pages"][0]["path"] = json!(path_text(&staging));
        },
        None,
        quiet,
        "inventory.pages[0].path names the file inventory.target is staged at: <scratch>/out/kern-inventory.json.partial and <scratch>/out/kern-inventory.json.partial are one file",
    );
    broken_rule(
        "staged-over-the-counts",
        &|_| {},
        Some("out/kern-inventory.json.partial"),
        quiet,
        "AMS_OUTPUT_COUNTS names the file inventory.target is staged at: <scratch>/out/kern-inventory.json.partial and <scratch>/out/kern-inventory.json.partial are one file",
    );
    broken_rule(
        "staged-by-the-compile",
        &|run| {
            let staged = path_text(&run.out(".Senior.fea.ams-build-7-2.tmp"));
            run.request["outputs"]["glyph_facts"] = json!(staged);
        },
        None,
        quiet,
        "outputs.glyph_facts names <scratch>/out/.Senior.fea.ams-build-7-2.tmp, a name the compile stages its files under in that directory",
    );
    broken_rule(
        "an-input-staged-by-the-compile",
        &|run| {
            let staged = run.out(".Senior.fea.ams-build-7-2.tmp");
            std::fs::write(&staged, "<p>It</p>\n").expect("writable");
            run.request["inventory"]["pages"][0]["path"] = json!(path_text(&staged));
        },
        None,
        quiet,
        "inventory.pages[0].path names <scratch>/out/.Senior.fea.ams-build-7-2.tmp, a name the compile stages its files under in that directory",
    );
    broken_rule(
        "staged-at-one-file",
        &|run| {
            let staging = run.out("kern-inventory.json.partial");
            std::fs::write(&staging, "torn").expect("writable");
            std::fs::hard_link(&staging, run.out("shipped-order.bin.partial")).expect("linkable");
        },
        None,
        quiet,
        "inventory.target and ship are staged at one file",
    );
}

/// The output of a run over `run`'s request with `made` run first, by a shell, with the binary's process id in `$$` and `out/` its working directory: the shell becomes the binary, which keeps the id.
fn run_after(run: &Run, made: &str) -> Output {
    let request = run.input("request.json");
    std::fs::write(&request, run.request.to_string()).expect("writable");
    Command::new("sh")
        .arg("-c")
        .arg(format!("{made} && exec \"$@\""))
        .arg("sh")
        .arg(BUILD)
        .arg("after-tables")
        .arg(run.input("spec.json"))
        .arg(&request)
        .current_dir(run.directory.join("out"))
        .env_remove(COUNTS_ENV)
        .output()
        .expect("a shell runs")
}

/// A symbolic or hard link to an input at the name the compile stages one of its files under, which carries the run's own process id, ends the run before anything is written, for each of the three files. A plain file there, as a stopped run that had the id leaves, is written over.
#[test]
fn a_link_at_a_staging_name_of_the_compile_s_is_refused() {
    for (at, (field, name)) in [
        ("chain.compile.outputs.regular", "Senior-Regular.otf"),
        ("chain.compile.outputs.bold", "Senior-Bold.otf"),
        ("chain.compile.fea", "Senior.fea"),
    ]
    .into_iter()
    .enumerate()
    {
        for (kind, link) in [("symbolic", "ln -s"), ("hard", "ln")] {
            let case = format!("compile-staging-{kind}-{at}");
            let run = Run::whole(&case);
            std::fs::write(run.input("held"), "held\n").expect("writable");
            let output = run_after(
                &run,
                &format!("{link} ../in/held .{name}.ams-build-$$-{at}.tmp"),
            );
            assert_eq!(read(&run.input("held")), "held\n", "{case}");
            assert_eq!(output.status.code(), Some(1), "{case}");
            assert!(output.stdout.is_empty(), "{case}");
            let files = run.files();
            assert_eq!(files.len(), 1, "{case}: {files:?}");
            let staged = files.first().expect("the link");
            assert_eq!(
                run.masked(&text(&output.stderr)),
                format!(
                    "ams-build: {field} is staged at <scratch>/out/{staged}, where a link or something other than a regular file stands, which the compile would write through\n"
                ),
                "{case}"
            );
        }
    }
    let run = Run::whole("compile-staging-leftover");
    let output = run_after(&run, "echo torn > .Senior-Regular.otf.ams-build-$$-0.tmp");
    assert_eq!(keys(&answer(&output)), ["format", "phases", "summary"]);
    assert_eq!(run.files(), named(&WRITTEN));
}

/// Two outputs still to be made whose names are one name's composed and decomposed spellings, which APFS holds as one file, are refused at the first: a name that is not ASCII is refused where nothing stands. One that is a file already there is told by its inode, and written.
#[test]
fn a_name_still_to_be_made_that_is_not_ascii_is_refused() {
    broken_rule(
        "two-spellings",
        &|run| {
            run.request["outputs"]["kern_classes"] =
                json!(path_text(&run.out("class\u{e9}s.json")));
            run.request["outputs"]["glyph_facts"] =
                json!(path_text(&run.out("classe\u{301}s.json")));
        },
        None,
        &|_, _| {},
        "outputs.kern_classes names <scratch>/out/class\u{e9}s.json, where nothing stands and whose name is not ASCII, so another spelling of it could not be told from it",
    );
    let mut run = Run::whole("a-spelling-that-stands");
    let classes = run.out("class\u{e9}s.json");
    std::fs::write(&classes, "held\n").expect("writable");
    run.request["outputs"]["kern_classes"] = json!(path_text(&classes));
    assert_eq!(
        keys(&answer(&run.run(&[]))),
        ["format", "phases", "summary"]
    );
    assert_ne!(read(&classes), "held\n");
}

/// A link at the inventory's staging path is unlinked, never written through: the Manual page it reaches keeps its bytes and the inventory is a file of its own.
#[test]
fn a_link_at_the_inventory_s_staging_path_is_not_written_through() {
    let mut run = Run::whole("staging-link");
    let page = run.input("page.html");
    std::fs::write(&page, "<p>held</p>\n").expect("writable");
    run.request["inventory"]["pages"][0]["path"] = json!(path_text(&page));
    std::os::unix::fs::symlink(&page, run.out("kern-inventory.json.partial")).expect("linkable");
    let answered = answer(&run.run(&[]));
    assert_eq!(keys(&answered), ["format", "phases", "summary"]);
    assert_eq!(read(&page), "<p>held</p>\n");
    let written = std::fs::symlink_metadata(run.out("kern-inventory.json")).expect("written");
    assert!(written.file_type().is_file());
    assert_eq!(run.files(), named(&WRITTEN));
}

/// The counts file is appended to after every write, so one that is an output of the run, there or still to be made, or a file the run reads, ends the run before anything is written. One in a directory that does not exist is passed over.
#[test]
fn a_counts_file_that_is_a_file_of_the_run_s_is_refused() {
    let quiet: &dyn Fn(&Run, &mut Command) = &|_, _| {};
    broken_rule(
        "counts-an-output",
        &|_| {},
        Some("out/pipeline_summary.json"),
        quiet,
        "AMS_OUTPUT_COUNTS names the file outputs.pipeline_summary names: <scratch>/out/pipeline_summary.json and <scratch>/out/pipeline_summary.json are one file",
    );
    broken_rule(
        "counts-an-input",
        &|_| {},
        Some("in/./names.yaml"),
        quiet,
        "AMS_OUTPUT_COUNTS names a file the run reads, chain.compile.glyph_names: <scratch>/in/./names.yaml and <scratch>/in/names.yaml are one file",
    );
    // Nothing can be appended in a directory that is not there, so the run counts nothing and makes no directory.
    let run = Run::whole("counts-in-no-directory");
    let counts = run.directory.join("gone/counts.tsv");
    let output = run.run_counting(&[], Some(&counts));
    assert_eq!(text(&output.stderr), "");
    assert_eq!(keys(&answer(&output)), ["format", "phases", "summary"]);
    assert!(!run.directory.join("gone").exists());
    assert_eq!(run.files(), named(&WRITTEN));
}

/// A symbolic link to no file among the files the run reads or writes is refused, where a file the run makes could become what it reaches: a Manual page that links to the kern classes still to be made, and a summary that links to a file that is not there. A page that is not there at all is read as missing, and a `ship` that is a link is refused, whose file an earlier run may have left.
#[test]
fn a_link_that_a_run_could_fill_is_refused() {
    let quiet: &dyn Fn(&Run, &mut Command) = &|_, _| {};
    broken_rule(
        "dangling-page",
        &|run| {
            let page = run.input("page.html");
            std::os::unix::fs::symlink(run.out("kern-classes.json"), &page).expect("linkable");
            run.request["inventory"]["pages"][1]["path"] = json!(path_text(&page));
        },
        None,
        quiet,
        "inventory.pages[1].path names <scratch>/in/page.html, a symbolic link to no file, which could become a link to one the run writes",
    );
    broken_rule(
        "dangling-summary",
        &|run| {
            std::os::unix::fs::symlink(run.input("gone"), run.out("pipeline_summary.json"))
                .expect("linkable");
        },
        None,
        quiet,
        "outputs.pipeline_summary names <scratch>/out/pipeline_summary.json, a symbolic link to no file, which could become a link to one the run writes",
    );
    broken_rule(
        "linked-order",
        &|run| {
            std::os::unix::fs::symlink(run.input("held"), run.out("shipped-order.bin"))
                .expect("linkable");
        },
        None,
        quiet,
        "ship names <scratch>/out/shipped-order.bin, a symbolic link, where it names the file or the pipe itself",
    );
    let mut run = Run::whole("missing-page");
    run.request["inventory"]["pages"][1]["path"] = json!(path_text(&run.input("no-page.html")));
    assert_eq!(
        keys(&answer(&run.run(&[]))),
        ["format", "phases", "summary"]
    );
}

/// The run's own streams are no place for a file of the run's: a `ship` at stdout, by its descriptor or by its name, or at stderr, an output or the inventory's staging path at the file stdout is redirected to, a shipped order's staging path or the feature file's at the one stderr is, and a counts file at stderr are refused. A `ship` that is a descriptor open on a file the run reads is refused as that file.
#[test]
fn a_path_at_the_run_s_own_streams_or_a_descriptor_open_on_an_input_is_refused() {
    let quiet: &dyn Fn(&Run, &mut Command) = &|_, _| {};
    for (name, path, stream) in [
        ("order-at-stdout", "/dev/fd/1", "stdout"),
        ("order-at-stdout-by-name", "/dev/stdout", "stdout"),
        ("order-at-stderr", "/dev/fd/2", "stderr"),
    ] {
        broken_rule(
            name,
            &|run| run.request["ship"] = json!(path),
            None,
            quiet,
            &format!("ship names the run's own {stream}: {path}"),
        );
    }
    broken_rule(
        "summary-at-stdout",
        &|run| std::fs::write(run.out("pipeline_summary.json"), "").expect("writable"),
        None,
        &|run, command| {
            let file = std::fs::File::create(run.out("pipeline_summary.json")).expect("openable");
            command.stdout(std::process::Stdio::from(file));
        },
        "outputs.pipeline_summary names the run's own stdout: <scratch>/out/pipeline_summary.json",
    );
    broken_rule(
        "inventory-staged-at-stdout",
        &|run| std::fs::write(run.out("kern-inventory.json.partial"), "").expect("writable"),
        None,
        &|run, command| {
            let staging = run.out("kern-inventory.json.partial");
            let file = std::fs::File::create(staging).expect("openable");
            command.stdout(std::process::Stdio::from(file));
        },
        "inventory.target is staged at the run's own stdout: <scratch>/out/kern-inventory.json.partial",
    );
    broken_rule(
        "counts-at-stderr",
        &|_| {},
        Some("/dev/stderr"),
        quiet,
        "AMS_OUTPUT_COUNTS names the run's own stderr: /dev/stderr",
    );
    broken_rule(
        "order-at-an-input",
        &|run| {
            run.request["ship"] = json!("/dev/fd/0");
            run.request["inventory"]["pages"][0]["path"] = json!(path_text(&run.input("held")));
        },
        None,
        &|run, command| {
            let file = std::fs::OpenOptions::new()
                .read(true)
                .write(true)
                .open(run.input("held"))
                .expect("openable");
            command.stdin(std::process::Stdio::from(file));
        },
        "ship names a file the run reads, inventory.pages[0].path: /dev/fd/0 and <scratch>/in/held are one file",
    );
    // The refusal goes to the file stderr is redirected to, so it is read from there.
    let run = Run::whole("order-staged-at-stderr");
    let output = run_after(&run, "exec 2> shipped-order.bin.partial");
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    assert_eq!(run.files(), named(&["shipped-order.bin.partial"]));
    assert_eq!(
        run.masked(&read(&run.out("shipped-order.bin.partial"))),
        "ams-build: ship is staged at the run's own stderr: <scratch>/out/shipped-order.bin.partial\n"
    );
    let run = Run::whole("feature-file-staged-at-stderr");
    let output = run_after(&run, "exec 2> .Senior.fea.ams-build-$$-2.tmp");
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    let files = run.files();
    assert_eq!(files.len(), 1, "{files:?}");
    let staged = files.first().expect("the file stderr goes to");
    assert_eq!(
        run.masked(&read(&run.out(staged))),
        format!(
            "ams-build: chain.compile.fea is staged at the run's own stderr: <scratch>/out/{staged}\n"
        )
    );
}

/// A path to write whose directory does not exist is refused, where two spellings of it could not be told apart and the inventory's writer would make the directory: the inventory's target and the summary under one directory still to be made end the run with nothing written and no directory made.
#[test]
fn a_path_to_write_in_a_directory_that_is_not_there_is_refused() {
    let mut run = Run::whole("no-directory");
    let out = path_text(&run.directory.join("out"));
    run.request["inventory"]["target"] = json!(format!("{out}/new/k.json"));
    run.request["outputs"]["pipeline_summary"] = json!(format!("{out}/new/./k.json"));
    let output = run.run(&[]);
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    assert_eq!(
        text(&output.stderr),
        format!(
            "ams-build: outputs.pipeline_summary names {out}/new/./k.json, whose directory does not exist\n"
        )
    );
    assert!(run.files().is_empty());
    let mut leftover = Run::whole("no-directory-leftover");
    leftover.request["leftover"] = json!(format!("{out}/gone/leftover.json"));
    assert_eq!(
        keys(&answer(&leftover.run(&[]))),
        ["format", "phases", "summary"]
    );
}

/// A `ship` that names a descriptor the caller holds is never removed, whatever is open on it: with a regular file open on the binary's standard input and `ship` naming it as `/dev/fd/0`, a run that hands no order over leaves the file as it was, and a run that hands one over writes it there.
#[test]
fn a_shipped_order_s_descriptor_is_written_and_never_removed() {
    let run_with = |run: &Run, held: &Path| -> Output {
        let request = run.input("request.json");
        std::fs::write(&request, run.request.to_string()).expect("writable");
        let file = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(held)
            .expect("openable");
        Command::new(BUILD)
            .arg("after-tables")
            .arg(run.input("spec.json"))
            .arg(&request)
            .env_remove(COUNTS_ENV)
            .stdin(std::process::Stdio::from(file))
            .output()
            .expect("the binary this crate just built runs")
    };
    let mut refusing = Run::whole("descriptor-refusing");
    let held = refusing.input("held-order.bin");
    std::fs::write(&held, "held\n").expect("writable");
    refusing.request["ship"] = json!("/dev/fd/0");
    refusing.request["chain"]["kern"]["runes"]["qsIt"]["records"] =
        json!([kern_record(json!("top"))]);
    let output = run_with(&refusing, &held);
    assert_eq!(text(&output.stderr), "");
    assert_eq!(refused(&answer(&output)).0, "KernError");
    assert_eq!(read(&held), "held\n");

    let mut handing = Run::whole("descriptor-handing");
    let held = handing.input("held-order.bin");
    std::fs::write(&held, "held\n").expect("writable");
    handing.request["ship"] = json!("/dev/fd/0");
    let output = run_with(&handing, &held);
    assert_eq!(
        keys(&answer(&output)),
        ["format", "phases", "summary"],
        "{}",
        text(&output.stderr)
    );
    assert!(read(&held).starts_with("{\"format\":\"ams-shipped-order/1\",\"order\":"));
}

/// A `ship` that is a named pipe is written as it stands, not staged and renamed over: a reader that holds it open takes the line and the bytes it counts, and the pipe is still there after the run.
#[test]
fn a_shipped_order_goes_into_a_named_pipe() {
    use std::io::{BufRead as _, Read as _};
    use std::os::unix::fs::FileTypeExt as _;
    let run = Run::whole("named-pipe");
    let pipe = run.out("shipped-order.bin");
    let made = Command::new("mkfifo")
        .arg(&pipe)
        .status()
        .expect("mkfifo runs");
    assert!(made.success());
    // Open for writing too, so neither the open nor the last read waits on the run.
    let held = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(&pipe)
        .expect("openable");
    let (sender, receiver) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut reader = std::io::BufReader::new(held);
        let mut line = String::new();
        reader.read_line(&mut line).expect("readable");
        let header: Value = serde_json::from_str(&line).expect("JSON");
        let contexts = header["contexts"].as_array().expect("a list");
        let counted = header["order"].as_u64().expect("a count")
            + contexts
                .iter()
                .map(|entry| entry[1].as_u64().expect("a count"))
                .sum::<u64>();
        let mut bytes = vec![0; usize::try_from(counted).expect("a size")];
        reader.read_exact(&mut bytes).expect("readable");
        sender.send((line, bytes)).expect("received");
    });
    assert_eq!(
        keys(&answer(&run.run(&[]))),
        ["format", "phases", "summary"]
    );
    let (line, bytes) = receiver
        .recv_timeout(std::time::Duration::from_secs(60))
        .expect("the order comes through the pipe");
    assert!(line.starts_with("{\"format\":\"ams-shipped-order/1\",\"order\":"));
    assert!(!bytes.is_empty());
    let left = std::fs::symlink_metadata(&pipe).expect("still there");
    assert!(left.file_type().is_fifo());
}

/// A shipped order an earlier run left at `ship` is removed before any phase, so a run that refuses before or in its emission leaves no order there to be read as its own; a run that hands one over writes it anew.
#[test]
fn a_stale_shipped_order_does_not_outlive_a_run_that_hands_none_over() {
    let mut refusing = Run::whole("stale-shipped-order");
    std::fs::write(
        refusing.out("shipped-order.bin"),
        "an earlier run's order\n",
    )
    .expect("writable");
    refusing.request["chain"]["kern"]["runes"]["qsIt"]["records"] =
        json!([kern_record(json!("top"))]);
    let answered = answer(&refusing.run(&[]));
    assert_eq!(refused(&answered).0, "KernError");
    assert!(refusing.files().is_empty());

    let handing = Run::whole("fresh-shipped-order");
    std::fs::write(handing.out("shipped-order.bin"), "an earlier run's order\n").expect("writable");
    let answered = answer(&handing.run(&[]));
    assert_eq!(keys(&answered), ["format", "phases", "summary"]);
    assert!(
        read(&handing.out("shipped-order.bin"))
            .starts_with("{\"format\":\"ams-shipped-order/1\",\"order\":")
    );
}

/// An edit of a request.
type RequestEdit = dyn Fn(&mut Value);

/// A request the writer never writes exits 1 with its message and nothing on stdout, and writes nothing.
#[test]
fn a_refused_request_exits_1_with_its_message() {
    let cases: [(&RequestEdit, &str); 14] = [
        (
            &|request| request["format"] = json!("ams-after-tables-request/0"),
            "not an ams-after-tables-request/1 request: its format is \"ams-after-tables-request/0\"",
        ),
        (
            &|request| request["extra"] = Value::Null,
            "the request holds the fields",
        ),
        (
            &|request| request["chain"]["inputs"] = json!(""),
            "chain: inputs is empty",
        ),
        (
            &|request| request["chain"]["answered"] = json!(["kern_tsv"]),
            "chain names a glyph chain file to write or answer",
        ),
        (
            &|request| {
                request["chain"]["emit"]["midword"] = json!(["a"]);
                request["chain"]
                    .as_object_mut()
                    .expect("an object")
                    .remove("compile");
            },
            "chain asks for no compile",
        ),
        (
            &|request| {
                let chain = request["chain"].as_object_mut().expect("an object");
                chain.remove("compile");
                chain.remove("emit");
            },
            "chain asks for no emission",
        ),
        (
            &|request| request["chain"]["emit"]["answered"] = json!(["emitted_order"]),
            "chain.emit.answered does not list plan",
        ),
        (
            &|request| request["ship"] = Value::Null,
            "chain.emit answers the shipped order and its contexts exactly when `ship` names where they go",
        ),
        (
            &|request| request["chain"]["emit"]["contexts"] = json!(false),
            "chain.emit answers the shipped order and its contexts exactly when `ship` names where they go",
        ),
        (
            &|request| request["chain"]["compile"]["outputs"]["bold"] = Value::Null,
            "chain.compile.outputs.bold is null",
        ),
        (
            &|request| request["outputs"]["kern_tsv"] = Value::Null,
            "outputs.kern_tsv is null, not a string",
        ),
        (
            &|request| {
                request["outputs"]["kern_classes"] = request["chain"]["compile"]["fea"].clone();
            },
            "outputs.kern_classes names the path chain.compile.fea names",
        ),
        (
            &|request| request["ship"] = request["outputs"]["pipeline_summary"].clone(),
            "ship names the path outputs.pipeline_summary names",
        ),
        (
            &|request| request["inventory"] = json!({"pages": [], "target": "t"}),
            "inventory holds the fields",
        ),
    ];
    let run = Run::whole("refused-request");
    for (edit, expected) in cases {
        let mut edited = Run {
            directory: run.directory.clone(),
            request: run.request.clone(),
        };
        edit(&mut edited.request);
        let output = edited.run(&[]);
        assert_eq!(output.status.code(), Some(1), "{expected}");
        assert!(output.stdout.is_empty(), "{expected}");
        let stderr = text(&output.stderr);
        assert!(
            stderr.starts_with("ams-build: ") && stderr.contains(expected),
            "{expected}: {stderr}"
        );
        assert!(run.files().is_empty(), "{expected}");
    }
    std::fs::write(run.input("twice.json"), "{\"format\":1,\"format\":2}").expect("writable");
    let twice = Command::new(BUILD)
        .arg("after-tables")
        .arg(run.input("spec.json"))
        .arg(run.input("twice.json"))
        .output()
        .expect("the binary runs");
    assert_eq!(twice.status.code(), Some(1));
    assert!(text(&twice.stderr).contains("an object holds \"format\" twice"));
}

/// A usage mistake exits 2 with the usage on stderr and nothing on stdout: a missing or extra positional, and a flag the subcommand does not spell, which is named.
#[test]
fn a_usage_mistake_exits_2() {
    for (arguments, named) in [
        (&["after-tables"][..], None),
        (&["after-tables", "spec.json"], None),
        (&["after-tables", "a", "b", "c"], None),
        (
            &["after-tables", "a", "b", "--settle-answers=x"],
            Some("ams-build: unknown flag --settle-answers=x\n"),
        ),
        (
            &["after-tables", "a", "b", "--help"],
            Some("ams-build: unknown flag --help\n"),
        ),
    ] {
        let output = Command::new(BUILD)
            .args(arguments)
            .output()
            .expect("the binary runs");
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(output.stdout.is_empty());
        let stderr = text(&output.stderr);
        assert!(
            stderr.ends_with("usage: ams-build after-tables <spec> <request> [--candidacy-prospect] [--follower-prefer-slots-off] [--timings]\n"),
            "{stderr}"
        );
        if let Some(named) = named {
            assert!(stderr.starts_with(named), "{stderr}");
        }
    }
}
