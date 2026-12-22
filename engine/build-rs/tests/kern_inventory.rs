//! `ams-build kern-inventory` through its command line, over hand-written alphabets with canned settlements and kernel builds of fixture alphabets: the answer each case gives and the document it writes, held byte for byte to its goldens; the kern request it builds in memory, held to its golden; what each case's document says of its witnesses, its texts and its rune pairs; the rename that puts a document in place; its timings; and the inputs it refuses.
//!
//! Each case under `tests/fixtures/kern-inventory/<case>/` holds a spec's dump (`spec.json`, `kernel_io.write_spec`), the request's fields the dump leaves out (`extras.json`, as `glyph_chain_exec.request_document` writes them), each configuration's head line and join table (`head-<config>.txt`, `joins-<config>.tsv`; `case.json` names the configurations), the Manual pages under `site/` (either absent for a missing page), the glyph-name map that types the marks (`glyph-names.yaml`) and, for a case that settles from canned answers, `answers.json` (`kernel_io.settle_answers_json`). The `world-*` cases, `mixed` and `two-rune-pairs` are `engine/test_kern.py`'s alphabet loaded through the loader, with the join rows, beside lists and reachable cells each case's test names, settled from canned answers that list the texts the test lets settle and refuse the rest; the `marked*` cases are `engine/test_kern_glyphs.py`'s alphabet with its marks typed (`marked-unnamed` types only `period`), settled from canned answers or, for `marked-kernel`, through the kernel over its own `default` tables; `mini` and `mini-kernable` are `engine/pipeline/fixtures.py`'s mini alphabet and `engine/test_glyph_chain_exec.py`'s `kernable_spec`, settled through the kernel over their own tables. `tests/fixtures/kern-inventory/shapes.json` holds `world-rep-member`'s document with the ways the shape check's cases break it and the errors each gives (`src/kern_inventory/inventory_shape.rs`).
//!
//! The goldens under `tests/golden/kern-inventory/<case>/` are the answer line (`answer.json`), the document when one is built (`kern-inventory.json`) and the kern request (`kern-request.json`, each table's join path its configuration's name) unless the case refuses before it would build one. They are the crate's own output, and what each case's document must say of its witnesses is held below whether or not they are written again. A change that means to move them writes them again with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test kern_inventory
//! ```
//!
//! and every difference is read against the change before it is kept, as `git diff tests/golden/kern-inventory` shows them.

mod support;

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::sync::atomic::{AtomicUsize, Ordering};

use serde_json::{Value, json};
use support::{manifest, read};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STAMP: &str = "kern-inventory-cli";
const PAGES: [&str; 2] = ["site/the-manual.html", "site/index.html"];
const BLESS: &str = "AMS_BLESS_GOLDEN";
const ANSWER_FORMAT: &str = "ams-kern-inventory-answer/1";

const TEA: u64 = 0xE652;
const DAY: u64 = 0xE653;
const NO: u64 = 0xE666;
const IT: u64 = 0xE670;
const UTTER: u64 = 0xE67A;
const ZWNJ: u64 = 0x200C;

fn fixture_dir(case: &str) -> PathBuf {
    manifest(&format!("tests/fixtures/kern-inventory/{case}"))
}

fn golden_path(case: &str, file: &str) -> PathBuf {
    manifest(&format!("tests/golden/kern-inventory/{case}/{file}"))
}

fn golden(case: &str, file: &str) -> Option<String> {
    let path = golden_path(case, file);
    path.is_file().then(|| read(&path))
}

fn blessing() -> bool {
    std::env::var_os(BLESS).is_some()
}

/// Holds `actual` to the golden `file` of `case`, where `None` means the case has no such golden, or with [`BLESS`] set writes it there, or removes it for `None`.
fn expect_golden(case: &str, file: &str, actual: Option<&str>) {
    if blessing() {
        let path = golden_path(case, file);
        match actual {
            Some(text) => {
                std::fs::create_dir_all(path.parent().expect("a golden has a directory"))
                    .expect("makeable");
                std::fs::write(&path, text).expect("writable");
            }
            None => {
                let _ = std::fs::remove_file(&path);
            }
        }
        return;
    }
    assert_eq!(
        actual.map(str::to_owned),
        golden(case, file),
        "{case}/{file}"
    );
}

/// `value` as a golden request is written: indented by one space a level, keys as they stand, and a newline after.
fn indented(value: &Value) -> String {
    use serde::Serialize as _;
    let mut out = Vec::new();
    let mut writer = serde_json::Serializer::with_formatter(
        &mut out,
        serde_json::ser::PrettyFormatter::with_indent(b" "),
    );
    value.serialize(&mut writer).expect("JSON");
    String::from_utf8(out).expect("UTF-8") + "\n"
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

/// A scratch directory holding the case's tables, spec and request, and the inventory's target in it.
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

/// A case's run as it stands: its answer line, and its document's text when it builds one.
fn answered_text(case: &str, run: &str) -> (String, Option<String>) {
    let run = Run::new(case, run);
    let output = run.run(case, &[]);
    assert_eq!(text(&output.stderr), "", "{case}");
    assert!(output.status.success(), "{case}");
    let document = run.target().is_file().then(|| read(&run.target()));
    (text(&output.stdout), document)
}

/// A case's run as it stands: its answer, parsed, and its document's text when it builds one.
fn answered(case: &str, run: &str) -> (Value, Option<String>) {
    let (answer, document) = answered_text(case, run);
    (serde_json::from_str(&answer).expect("JSON"), document)
}

/// A built document, read for what the tests below ask of it.
struct Inventory {
    document: Value,
    answer: Value,
}

impl Inventory {
    /// The document `case` builds as it stands, with its answer, each run in a scratch directory of its own, since tests read one case at once.
    fn of(case: &str) -> Self {
        static RUNS: AtomicUsize = AtomicUsize::new(0);
        let run = RUNS.fetch_add(1, Ordering::Relaxed);
        let (answer, document) = answered(case, &format!("inventory-{case}-{run}"));
        let document = document.unwrap_or_else(|| panic!("{case} builds no document: {answer}"));
        Self {
            document: serde_json::from_str(&document).expect("JSON"),
            answer,
        }
    }

    fn list(&self, key: &str) -> &Vec<Value> {
        self.document[key].as_array().expect("a list")
    }

    /// The index of the glyph named `name`.
    fn glyph(&self, name: &str) -> usize {
        self.list("glyphs")
            .iter()
            .position(|glyph| glyph["name"] == name)
            .unwrap_or_else(|| panic!("no glyph {name}"))
    }

    /// The names of the glyphs a list of glyph indexes names.
    fn names(&self, glyphs: &Value) -> Vec<String> {
        glyphs
            .as_array()
            .expect("a list of glyphs")
            .iter()
            .map(|glyph| {
                self.document["glyphs"][index(glyph)]["name"]
                    .as_str()
                    .expect("a name")
                    .to_owned()
            })
            .collect()
    }

    /// The facing pair whose leading side holds the glyph `lead` and whose following side holds `follow`.
    fn pair_of(&self, lead: &str, follow: &str) -> usize {
        let (lead, follow) = (self.glyph(lead), self.glyph(follow));
        let holds = |side: &Value, glyph: usize| {
            self.document["sides"][index(side)]["cells"]
                .as_array()
                .expect("cells")
                .contains(&Value::from(glyph))
        };
        self.list("pairs")
            .iter()
            .position(|pair| holds(&pair["lead"], lead) && holds(&pair["follow"], follow))
            .expect("a facing pair of the two")
    }

    fn pair(&self, at: usize) -> &Value {
        &self.document["pairs"][at]
    }

    /// The witness text of the facing pair `at`.
    fn witness(&self, at: usize) -> &Value {
        &self.document["texts"][index(&self.pair(at)["witness"])]
    }

    /// The index of the text typed `cp`, and the text.
    fn text(&self, cp: &[u64]) -> (usize, &Value) {
        self.list("texts")
            .iter()
            .enumerate()
            .find(|(_, text)| text["cp"] == json!(cp))
            .unwrap_or_else(|| panic!("no text {cp:?}"))
    }

    fn config(&self, text: &Value) -> &str {
        self.document["configs"][index(&text["config"])]
            .as_str()
            .expect("a configuration")
    }

    /// The rune pair entry of the runes `lead` and `follow`.
    fn rune_pair(&self, lead: &str, follow: &str) -> &Value {
        let rune = |name: &str| {
            self.list("runes")
                .iter()
                .position(|rune| rune["name"] == name)
                .unwrap_or_else(|| panic!("no rune {name}"))
        };
        let (lead, follow) = (rune(lead), rune(follow));
        self.list("rune_pairs")
            .iter()
            .find(|entry| entry["lead"] == lead && entry["follow"] == follow)
            .expect("a rune pair")
    }

    /// The facing pairs each step of the ladder witnessed, by step.
    fn source(&self, step: &str) -> u64 {
        self.answer["sources"][step].as_u64().unwrap_or(0)
    }

    /// The steps that witnessed any facing pair.
    fn steps(&self) -> BTreeSet<String> {
        self.answer["sources"]
            .as_object()
            .expect("sources")
            .keys()
            .cloned()
            .collect()
    }

    /// The indexes of the Manual's texts.
    fn manual(&self) -> Vec<usize> {
        self.list("texts")
            .iter()
            .enumerate()
            .filter(|(_, text)| text["manual"] == true)
            .map(|(at, _)| at)
            .collect()
    }
}

fn index(value: &Value) -> usize {
    usize::try_from(value.as_u64().expect("an index")).expect("small")
}

/// Every case answers and writes its goldens: the counts of a built document or its refusal, the document byte for byte, and nothing on a refusal.
#[test]
fn every_case_answers_and_writes_its_goldens() {
    let found = cases();
    assert!(found.len() >= 19, "{found:?}");
    for case in &found {
        let (answer, document) = answered_text(case, &format!("case-{case}"));
        expect_golden(case, "answer.json", Some(&answer));
        expect_golden(case, "kern-inventory.json", document.as_deref());
    }
}

/// The kern request each case builds in memory is its golden, cell for cell and index for index, but for each table's join path, which the golden gives as the table's configuration: the minted cells in minting order, the realized overlay sources, the beside lists, each ss10 copy's source index, the Manual's words, the marks' code points and the stamp. A case refused before the request is built has no golden request.
#[test]
fn the_kern_request_is_each_case_s_golden() {
    let mut compared = 0;
    for case in cases() {
        let run = Run::new(&case, &format!("request-{case}"));
        let output = run.run(&case, &["--kern-request"]);
        assert_eq!(text(&output.stderr), "", "{case}");
        assert!(output.status.success(), "{case}");
        let mut echoed: Value = serde_json::from_slice(&output.stdout).expect("JSON");
        assert!(!run.target().exists(), "{case}");
        if echoed["format"] == ANSWER_FORMAT {
            assert!(echoed.get("inventory_error").is_some(), "{case}: {echoed}");
            expect_golden(&case, "kern-request.json", None);
            continue;
        }
        for table in echoed["tables"].as_array_mut().expect("a list") {
            table["joins"] = table["config"].clone();
        }
        let held = golden(&case, "kern-request.json")
            .map(|text| serde_json::from_str::<Value>(&text).expect("JSON"));
        if blessing() {
            if held.as_ref() != Some(&echoed) {
                expect_golden(&case, "kern-request.json", Some(&indented(&echoed)));
            }
        } else {
            assert_eq!(Some(echoed), held, "{case}");
        }
        compared += 1;
    }
    assert!(compared >= 16, "{compared}");
}

/// The bytes the binary writes are the document's compact JSON, every non-ASCII character as itself and no space, with a newline; and every witness holds its own pair at its gap, a facing pair's index or a join's -1, between the two glyphs the pair names as its member.
#[test]
fn every_document_is_compact_and_holds_each_witness_at_its_gap() {
    let mut checked = 0;
    for case in cases() {
        let (_answer, Some(document)) = answered(&case, &format!("compact-{case}")) else {
            continue;
        };
        let parsed: Value = serde_json::from_str(&document).expect("JSON");
        assert_eq!(
            document,
            serde_json::to_string(&parsed).expect("JSON") + "\n",
            "{case}"
        );
        for (key, join) in [("pairs", false), ("joined", true)] {
            for (at, item) in parsed[key].as_array().expect("a list").iter().enumerate() {
                if item["witness"].is_null() {
                    assert!(item["at"].is_null(), "{case} {key}[{at}]");
                    continue;
                }
                let text = &parsed["texts"][index(&item["witness"])];
                let gap = index(&item["at"]);
                let held = if join { json!(-1) } else { Value::from(at) };
                assert_eq!(text["gaps"][gap], held, "{case} {key}[{at}]");
                let glyphs = text["glyphs"].as_array().expect("glyphs");
                assert_eq!(
                    Value::Array(glyphs[gap..gap + 2].to_vec()),
                    item["member"],
                    "{case} {key}[{at}]"
                );
            }
        }
        checked += 1;
    }
    assert!(checked >= 13, "{checked}");
    let (_answer, document) = answered("world-context", "compact-tea");
    assert!(document.expect("built").contains("·Tea"));
}

/// The Manual's words are settled first and every one the settlement keeps is kept: `world-manual`'s two words open the texts, the first witnessing looped ·No before full ·Tea at its first gap and standing for the rune pair, whose representative member is those two glyphs.
#[test]
fn a_manual_word_comes_first_and_every_manual_word_is_kept() {
    let found = Inventory::of("world-manual");
    let opening: Vec<(Value, Value)> = found.list("texts")[..2]
        .iter()
        .map(|text| (text["cp"].clone(), text["manual"].clone()))
        .collect();
    assert_eq!(
        opening,
        [(json!([NO, TEA]), json!(true)), (json!([IT]), json!(true))]
    );
    let pair = found.pair_of("qsNo.loop", "qsTea.full");
    assert_eq!(
        (&found.pair(pair)["witness"], &found.pair(pair)["at"]),
        (&json!(0), &json!(0))
    );
    assert_eq!(found.source("manual"), 1);
    let entry = found.rune_pair("qsNo", "qsTea");
    assert_eq!(entry["rep"], pair);
    assert_eq!(
        found.names(&entry["rep_member"]),
        ["qsNo.loop", "qsTea.full"]
    );
}

/// Two letters, then one letter of context, witness a mid-word break: flipped ·No before half ·Tea is witnessed in ·It·No·Tea at its second gap, the only pair the context step witnesses, looped ·No before full ·Tea at the first gap of its own two letters, and every joined group has a witness, ·It joining looped ·No in ·It·No.
#[test]
fn the_two_letters_then_one_letter_of_context_witness_mid_word_breaks() {
    let found = Inventory::of("world-context");
    let flipped = found.pair_of("qsNo.flipped.en-y0", "qsTea.half");
    assert_eq!(found.witness(flipped)["cp"], json!([IT, NO, TEA]));
    assert_eq!(found.pair(flipped)["at"], 1);
    assert_eq!(found.source("context"), 1);
    assert_eq!(
        found.pair(found.pair_of("qsNo.loop", "qsTea.full"))["at"],
        0
    );
    let groups = found.list("joined");
    assert!(groups.iter().all(|group| !group["witness"].is_null()));
    let looped = groups
        .iter()
        .find(|group| group["lead_stance"] == "sole" && group["follow_stance"] == "loop")
        .expect("·It joining looped ·No");
    assert_eq!(
        found.document["texts"][index(&looped["witness"])]["cp"],
        json!([IT, NO])
    );
}

/// A pair only a ZWNJ reaches, full ·Tea before ·It, is witnessed by a word that ends in ·Tea and one that starts with ·It, composed across a ZWNJ under `default`, at the ZWNJ's gap.
#[test]
fn a_pair_only_a_zwnj_reaches_is_witnessed_by_an_ending_and_a_starting_word_composed() {
    let found = Inventory::of("world-zwnj");
    let pair = found.pair_of("qsTea.full", "qsIt.sole");
    assert!(
        found.pair(pair)["reach"]
            .as_array()
            .expect("reach")
            .contains(&json!("zwnj"))
    );
    let witness = found.witness(pair);
    assert_eq!(
        (&witness["cp"], found.config(witness), &witness["zwnj"]),
        (&json!([TEA, ZWNJ, IT]), "default", &json!([0]))
    );
    assert_eq!(found.pair(pair)["at"], 0);
    assert_eq!(found.source("zwnj"), 1);
}

/// A mid-word pair, full ·Tea before ·It, takes its two letters when they settle to it, and a ZWNJ witness only when no mid-word text is found.
#[test]
fn a_mid_word_pair_takes_a_zwnj_witness_only_when_no_mid_word_text_is_found() {
    let found = Inventory::of("world-extra-break");
    let pair = found.pair_of("qsTea.full", "qsIt.sole");
    assert!(
        found.pair(pair)["reach"]
            .as_array()
            .expect("reach")
            .contains(&json!("word"))
    );
    assert_eq!(found.witness(pair)["cp"], json!([TEA, IT]));
    let found = Inventory::of("world-extra-break-zwnj");
    let pair = found.pair_of("qsTea.full", "qsIt.sole");
    assert_eq!(found.witness(pair)["cp"], json!([TEA, ZWNJ, IT]));
}

/// A pair only the overlay reaches, ·Utter's isolated cell beside itself, is witnessed by its two letters under `ss10`, drawn as that cell twice; with nothing settled, every other pair is the overlay's or bare.
#[test]
fn a_pair_only_the_overlay_reaches_takes_its_two_letters_under_ss10() {
    let found = Inventory::of("world-overlay");
    let pair = found.pair_of("qsUtter.sole", "qsUtter.sole");
    assert_eq!(found.pair(pair)["reach"], json!(["ss10"]));
    let witness = found.witness(pair);
    assert_eq!(
        (
            &witness["cp"],
            found.config(witness),
            found.names(&witness["glyphs"])
        ),
        (
            &json!([UTTER, UTTER]),
            "ss10",
            vec!["qsUtter.sole".to_owned(); 2]
        )
    );
    assert_eq!(
        found.steps(),
        BTreeSet::from(["bare".to_owned(), "ss10".to_owned()])
    );
}

/// A word that settles to a break no facing pair holds is refused, naming the break, and nothing is written; so is one that settles to a cell no table minted, labeled as the cell is labeled.
#[test]
fn a_settled_break_no_facing_pair_holds_is_refused() {
    for (case, said) in [
        (
            "world-refused",
            "E666:E652 breaks between qsNo.loop and qsTea.half under default, which no facing pair holds",
        ),
        (
            "marked-refused",
            "E652:E666 breaks between qsTea.full and qsNo.flipped under default, which no facing pair holds",
        ),
    ] {
        let (answer, document) = answered(case, &format!("refused-{case}"));
        assert_eq!(answer["inventory_error"], said, "{case}");
        assert_eq!(document, None, "{case}");
    }
}

/// Each text carries its glyphs' pen positions in pixels, its gaps and its notation: in ·It·No·Tea ·It's exit anchor is a pixel right of flipped ·No's entry anchor and flipped ·No, three pixels wide, advances 4, its first gap a join and its second the flipped pair's; across a ZWNJ, full ·Tea, one pixel wide, advances 2 and the ZWNJ nothing.
#[test]
fn the_texts_carry_their_positions_their_gaps_and_their_notation() {
    let found = Inventory::of("world-context");
    let (_, context) = found.text(&[IT, NO, TEA]);
    assert_eq!(context["x"], json!([0, 1, 5]));
    assert_eq!(
        context["gaps"],
        json!([-1, found.pair_of("qsNo.flipped.en-y0", "qsTea.half")])
    );
    assert_eq!(context["notation"], "·It ~b~ ·No | ·Tea.half");
    let (_, across) = found.text(&[TEA, ZWNJ, IT]);
    assert_eq!(
        (&across["zwnj"], &across["x"]),
        (&json!([0]), &json!([0, 2]))
    );
    assert_eq!(across["notation"], "·Tea | ◊ZWNJ | ·It");
}

/// A text names the joined group at each join and null at each break: ·It·No·Tea joins ·It to flipped ·No at the baseline and breaks before ·Tea.
#[test]
fn a_text_names_the_joined_group_at_each_join() {
    let found = Inventory::of("world-context");
    let (_, text) = found.text(&[IT, NO, TEA]);
    let group = &found.document["joined"][index(&text["joins"][0])];
    assert_eq!(
        (
            &group["lead_stance"],
            &group["follow_stance"],
            &group["height"]
        ),
        (&json!("sole"), &json!("flipped"), &json!("baseline"))
    );
    assert!(text["joins"][1].is_null());
}

/// Each rune pair names its facing pairs, its representative, its joins and the Manual's texts that hold it: ·No before ·Tea holds looped ·No before full ·Tea, its representative, and flipped ·No before half ·Tea, and the Manual's one text, ·It·No·Tea, holds it and ·It joining ·No; the runes come in the alphabet's order, a ligature after its first letter and labeled by its letters.
#[test]
fn each_rune_pair_names_its_facing_pairs_its_representative_its_joins_and_its_manual_texts() {
    let found = Inventory::of("world-rune-pairs");
    let no_tea = found.rune_pair("qsNo", "qsTea");
    let looped = found.pair_of("qsNo.loop", "qsTea.full");
    assert_eq!(no_tea["rep"], looped);
    let pairs: BTreeSet<u64> = no_tea["pairs"]
        .as_array()
        .expect("pairs")
        .iter()
        .map(|pair| pair.as_u64().expect("an index"))
        .collect();
    let flipped = found.pair_of("qsNo.flipped.en-y0", "qsTea.half");
    assert_eq!(pairs, BTreeSet::from([looped as u64, flipped as u64]));
    let manual = found.manual();
    assert_eq!(manual.len(), 1);
    assert_eq!(no_tea["manual"], json!(manual));
    let it_no = found.rune_pair("qsIt", "qsNo");
    assert!(!it_no["joined"].as_array().expect("joined").is_empty());
    assert_eq!(it_no["manual"], json!(manual));
    let runes: Vec<(&Value, &Value)> = found
        .list("runes")
        .iter()
        .map(|rune| (&rune["name"], &rune["label"]))
        .collect();
    assert_eq!(
        runes,
        [
            (&json!("qsTea"), &json!("·Tea")),
            (&json!("qsDay"), &json!("·Day")),
            (&json!("qsDay_qsUtter"), &json!("·Day+Utter")),
            (&json!("qsNo"), &json!("·No")),
            (&json!("qsIt"), &json!("·It")),
            (&json!("qsUtter"), &json!("·Utter")),
        ]
    );
}

/// A rune pair draws the cells its two letters settle to alone, whatever its witness shows: the Manual's ·It·No·Tea witnesses ·No, with ·It's entry, before full ·Tea first, and the two letters alone settle to looped ·No without one, which is the rune pair's representative member.
#[test]
fn a_rune_pair_draws_the_cells_its_two_letters_settle_to_alone_whatever_its_witness_shows() {
    let found = Inventory::of("world-rep-member");
    let entry = found.rune_pair("qsNo", "qsTea");
    assert_eq!(
        found.names(&entry["rep_member"]),
        ["qsNo.loop", "qsTea.full"]
    );
    assert_eq!(
        found.names(&found.pair(index(&entry["rep"]))["member"]),
        ["qsNo.loop.en-y0", "qsTea.full"]
    );
}

/// ·Day before ·Utter+It and ·Day+Utter before ·It are both typed ·Day·Utter·It. The text is settled once, and each rune pair reads it for itself, so the one whose cells it settles to, ·Day before ·Utter+It, takes it as its witness and its representative, and the other is left without a witness.
#[test]
fn two_rune_pairs_typed_with_the_same_letters_each_read_the_one_settlement() {
    let found = Inventory::of("two-rune-pairs");
    let settled: Vec<&Value> = found
        .list("texts")
        .iter()
        .filter(|text| found.config(text) == "default")
        .map(|text| &text["cp"])
        .collect();
    assert_eq!(settled, [&json!([DAY, UTTER, IT])]);
    let (at, _) = found.text(&[DAY, UTTER, IT]);
    let read = found.pair_of("qsDay.sole", "qsUtter_qsIt.sole");
    let unread = found.pair_of("qsDay_qsUtter.full", "qsIt.sole");
    assert_eq!(found.pair(read)["witness"], at);
    assert!(found.pair(unread)["witness"].is_null());
    let entry = found.rune_pair("qsDay", "qsUtter_qsIt");
    assert_eq!(entry["rep"], read);
    assert_eq!(
        found.names(&entry["rep_member"]),
        ["qsDay.sole", "qsUtter_qsIt.sole"]
    );
    assert_eq!((found.source("letters"), found.source("bare")), (1, 1));
}

/// ·It entered and ·It entered with a pixel trimmed share a leading side no record can split, which is mixed, so that side's facing pair before full ·Tea carries a member for each distinct pair of facing edges among its members, in label order, so the view can draw each; it is the only pair that carries drawings.
#[test]
fn a_mixed_side_s_facing_pair_carries_one_member_for_each_pair_of_facing_edges() {
    let found = Inventory::of("mixed");
    let drawn: Vec<&Value> = found
        .list("pairs")
        .iter()
        .filter(|pair| pair.get("drawings").is_some())
        .collect();
    let [pair] = drawn.as_slice() else {
        panic!("one pair carries drawings: {drawn:?}");
    };
    let side = &found.document["sides"][index(&pair["lead"])];
    assert_eq!(side["name"], "qsIt[sole entry=baseline]");
    assert_eq!(side["mixed"], true);
    let drawings: Vec<Vec<String>> = pair["drawings"]
        .as_array()
        .expect("drawings")
        .iter()
        .map(|drawing| found.names(drawing))
        .collect();
    assert_eq!(
        drawings,
        [
            ["qsIt.sole.en-y0", "qsTea.full"],
            ["qsIt.sole.en-y0.en-trim-1", "qsTea.full"],
        ]
    );
}

/// With every letter of the stand-in's settling, the ladder cuts texts at the marks, turns the namer dot into its glyph, lowered before ·It, and crosses ZWNJs; a text the stand-in does not list fails the run, so the ladder asks nothing longer than four code points.
#[test]
fn the_ladder_cuts_texts_at_the_marks_and_draws_the_namer_dot_the_font_draws() {
    let found = Inventory::of("marked");
    assert_eq!(
        (
            &found.answer["texts"],
            &found.answer["pairs"],
            &found.answer["settled"],
            &found.answer["sources"]
        ),
        (
            &json!(91),
            &json!(95),
            &json!(143),
            &json!({"letters": 49, "manual": 7, "ss10": 36, "zwnj": 3})
        )
    );
    let (_, lowered) = found.text(&[IT, 0xB7, IT]);
    assert_eq!(lowered["manual"], true);
    assert_eq!(
        found.names(&lowered["glyphs"]),
        ["qsIt.sole", "periodcentered.lowered", "qsIt.sole"]
    );
    let (_, quoted) = found.text(&[0x201C, IT, TEA, 0x2E]);
    assert_eq!(
        found.names(&quoted["glyphs"]),
        ["quotedblleft", "qsIt.sole", "qsTea.full", "period"]
    );
}

/// With every piece refused, only texts of marks alone, which reach no settlement, and the overlay's two letters witness anything.
#[test]
fn a_stand_in_that_refuses_everything_leaves_two_marks_and_the_overlay() {
    let found = Inventory::of("marked-refuses-everything");
    assert_eq!(found.answer["sources"], json!({"letters": 9, "ss10": 86}));
    let settled: Vec<&Value> = found
        .list("texts")
        .iter()
        .filter(|text| found.config(text) == "default")
        .collect();
    assert_eq!(settled.len(), 9);
    for text in settled {
        for glyph in text["glyphs"].as_array().expect("glyphs") {
            let rune = &found.document["glyphs"][index(glyph)]["rune"];
            assert_eq!(found.document["runes"][index(rune)]["glyph"], true);
        }
    }
}

/// Through the kernel, as a build settles it: the inventory settles more texts than it keeps, every facing pair is counted by the step that witnessed it or as bare, and the Manual's words that settle are kept, a ligature formed and a ZWNJ crossed among them.
#[test]
fn the_kernel_settles_the_manual_s_words_and_every_witness() {
    let found = Inventory::of("mini-kernable");
    let count = |key: &str| found.answer[key].as_u64().expect("a count");
    assert!(count("settled") > count("texts"));
    let witnessed: u64 = found.answer["sources"]
        .as_object()
        .expect("sources")
        .values()
        .map(|count| count.as_u64().expect("a count"))
        .sum();
    assert_eq!(witnessed, count("pairs"));
    let manual: Vec<&Value> = found
        .manual()
        .into_iter()
        .map(|at| &found.document["texts"][at]["notation"])
        .collect();
    assert_eq!(
        manual,
        [
            "·Pea",
            "·Pea | ◊ZWNJ | ·Tea",
            "·Tea+Oy",
            "·Tea+Oy | ·Pea",
            "·May ~x~ ·It",
            "·It | ·Pea | ·Tea",
        ]
    );
}

/// A target that already holds the document's bytes is left in place; a page edit moves the stamp, and so does an edit to the glyph-name map, and the inventory is written under the new stamp and renamed over the old file, a new inode at the target, leaving no staging file.
#[test]
fn a_document_with_the_same_bytes_is_left_in_place_and_another_renamed_over_it() {
    let case = "world-manual";
    let mut run = Run::new(case, "keep");
    assert!(run.run(case, &[]).status.success());
    let built = std::fs::metadata(run.target()).expect("built");
    let output = run.run(case, &[]);
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(
        (&answer["state"], &answer["file"]),
        (&json!("built"), &json!("kept"))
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
    {
        use std::os::unix::fs::MetadataExt as _;
        let rebuilt = std::fs::metadata(run.target()).expect("rebuilt");
        assert_ne!(
            rebuilt.ino(),
            kept.ino(),
            "a rebuilt inventory is renamed over the old one"
        );
    }
    let document: Value = serde_json::from_str(&read(&run.target())).expect("JSON");
    let before: Value =
        serde_json::from_str(&golden(case, "kern-inventory.json").expect("built")).expect("JSON");
    assert_eq!(document["stamp"]["tables"], before["stamp"]["tables"]);
    assert_ne!(document["stamp"]["manual"], before["stamp"]["manual"]);
    assert!(!PathBuf::from(format!("{}.partial", path_text(&run.target()))).exists());
    let retyped = run.directory.join("glyph-names.yaml");
    std::fs::write(
        &retyped,
        read(&fixture_dir(case).join("glyph-names.yaml")) + "# retyped\n",
    )
    .expect("writable");
    run.request["inventory"]["glyph_names"] = json!(path_text(&retyped));
    let output = run.run(case, &[]);
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(
        answer["state"], "built",
        "an edited glyph-name map moves the stamp"
    );
    let retyped_document: Value = serde_json::from_str(&read(&run.target())).expect("JSON");
    assert_eq!(
        retyped_document["stamp"]["tables"],
        document["stamp"]["tables"]
    );
    assert_ne!(
        retyped_document["stamp"]["manual"],
        document["stamp"]["manual"]
    );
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
            "ams-build: {spec}: E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsIt.yaml:policy.prefer[0] vs qsIt.yaml:policy.prefer[1]; example window: qsMay qsIt qsMay qsMay; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one\n"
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
