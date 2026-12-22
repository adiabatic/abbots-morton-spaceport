//! The build's intent as read-back computes it ([`readback_intent`'s modules](../src/readback_intent/senior.rs)) held to the fonts this crate's compile writes, through the two command lines: a store is compiled (`ams-build compile`), and the font it wrote is read back (`ams-build readback`) against the intent computed from the same store (`intent_sources`), with no divergence of the intent's: no glyph the font holds or lacks, no advance, no cmap entry and no GDEF class that differs. The intent restates the compile's rules and reads none of its structures, so this is the one place the two statements meet, and what holds the intent to the compile: `tests/intent.rs` holds it to goldens of its own.
//!
//! - Every case of `tests/fixtures/intent/cases.json` that is not a refusal is compiled from its own checkout and read back. [`COMPILE_REFUSES`] names the cases the compile refuses, each with its refusal's phrase: two whose glyph names reach no code point, one with no mark, whose composite then lacks its accent, and one of a composite drawn on a composite. A document that is a list, which the intent refuses, is handed to the compile too, to hold that the compile refuses it in the same words, and so are the cases of two glyphs at one code point, which both refuse.
//! - [`STORES`] stores from a seeded generator ([`store`]), each a few glyph files of letters, accents, combining marks, composites, Quikscript glyphs and rune records, with proportional keys, aliased bitmaps, mark anchors and adjustments on both axes, dotless letters, Latin kern rules of every selector ([`kern_rules`]), and, in about one document in twelve, a null or empty `metadata`, in whichever of the store's files the document is: one that sorts after the fixtures' `metadata.yaml` (`store.yaml`, `zzz.yaml`), where the compile keeps that file's metadata and the intent follows it, or the one that sorts before it (`aaa.yaml`), where there is no earlier metadata to keep. A store the compile refuses is passed over, unless it refuses two glyphs at one code point, which the intent must refuse too, and one the intent refuses is one of two proportional keys of one name, of which the compile keeps the later and the intent refuses both. [`FLOORS`] holds the generator to reaching the rules: how many stores at least compile and hold, hold two glyphs at one code point, class a glyph in GDEF, compose a glyph, name a rune record's glyph by its proportional name, kern a pair, move an anchor sideways, attach a mark, and take a letter's dot before one.
//!
//! Each binary runs with its output in files and is killed past [`PROCESS_SECONDS`].

mod support;

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use support::{intent_checkout, intent_fixtures, manifest, scratch};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
/// A plan that plans nothing, which a font of no rune feature is read back against: the checks of the plan diverge, and the intent's are the ones held.
const EMPTY_PLAN: &str = r#"{"format":"ams-emit-plan/1","classes":[],"gsub":{"rule_count":0,"marker_glyphs":{},"locked_glyphs":{},"named_glyphs":[],"ss10_input":{},"formation_guarded_rows":[],"formation_plain":[],"marker_lines":{},"settle_rules":[],"namer_dot_stage":null,"namer_midword":[],"calt_stages":[],"cosmetic_lines":{}},"cursive":[],"kern":[]}"#;
/// The Quikscript feature code every store is compiled with: none.
const FEATURES: &str = "# no rune features\n";
/// How long one binary may run before it is killed and its test fails.
const PROCESS_SECONDS: u64 = 60;
/// The prefixes of the divergence lines the intent's checks write.
const INTENT_LINES: [&str; 9] = [
    "advance:",
    "glyphs:",
    "cmap:",
    "GDEF:",
    "ink:",
    "Latin kern:",
    "ccmp:",
    "mark:",
    "tables:",
];
/// What the compile's and the intent's refusals of two glyphs at one code point both say before the code point.
const SHARED: &str = "both stand for";
/// The fixture cases the compile refuses, each with a phrase of its refusal.
const COMPILE_REFUSES: [(&str, &str); 4] = [
    ("rules-advances", "reach no code point"),
    ("rules-cmap", "reach no code point"),
    (
        "rules-gdef-unmarked",
        "references top accent 'acute' which doesn't exist",
    ),
    (
        "store-a-composite-of-a-composite",
        "has the composite 'aacute' as its base",
    ),
];
/// The seed and the number of the generated stores.
const SEED: u64 = 0x00D1_5EED;
const STORES: usize = 300;
/// The fewest of the generated stores that compile and are held, that both sides refuse for two glyphs at one code point, that class a glyph in GDEF, that hold a composite, that have a rune record of a proportional name, that kern a pair, that hold a sideways anchor, that attach a mark, and that take a letter's dot, each well under what the seed gives, so a generator that stops reaching a rule fails here.
const FLOORS: Floors = Floors {
    held: 120,
    shared: 3,
    classed: 60,
    composed: 25,
    renamed: 60,
    kerned: 60,
    sideways: 30,
    attached: 30,
    dotless: 5,
};

struct Floors {
    held: usize,
    shared: usize,
    classed: usize,
    composed: usize,
    renamed: usize,
    kerned: usize,
    sideways: usize,
    attached: usize,
    dotless: usize,
}

/// One run of the binary in the crate's directory, its output in files under `directory`: the exit status, stdout and stderr. The binary is killed, and the test fails, once it has run [`PROCESS_SECONDS`].
fn bounded(arguments: &[&str], directory: &Path, label: &str) -> (Option<i32>, String, String) {
    let (out, err) = (
        directory.join(format!("{label}.stdout")),
        directory.join(format!("{label}.stderr")),
    );
    let file = |path: &Path| Stdio::from(std::fs::File::create(path).expect("creatable"));
    let mut child = Command::new(BUILD)
        .args(arguments)
        .current_dir(manifest(""))
        .stdin(Stdio::null())
        .stdout(file(&out))
        .stderr(file(&err))
        .spawn()
        .expect("the binary runs");
    let deadline = Instant::now() + Duration::from_secs(PROCESS_SECONDS);
    let status = loop {
        if let Some(status) = child.try_wait().expect("waitable") {
            break status;
        }
        if Instant::now() > deadline {
            child.kill().expect("killable");
            child.wait().expect("reapable");
            panic!(
                "{label} under {}: the binary ran past {PROCESS_SECONDS} seconds",
                directory.display()
            );
        }
        std::thread::sleep(Duration::from_millis(2));
    };
    let text = |path: &Path| std::fs::read_to_string(path).expect("readable");
    (status.code(), text(&out), text(&err))
}

/// Compiles Senior Regular, and Bold beside it, from the sources of a checkout under `root`, with no rune feature: Regular's path, or the compile's refusal.
fn compile(root: &Path, sources: &Value) -> Result<PathBuf, String> {
    let font = root.join("Senior-Regular.otf");
    let features = root.join("features.fea");
    std::fs::write(&features, FEATURES).expect("writable");
    let request = json!({
        "format": "ams-compile-request/1",
        "variant": "senior",
        "glyphs": sources["glyphs"],
        "variation_sequences": [],
        "glyph_files": sources["glyph_files"],
        "glyph_names": sources["glyph_names"],
        "layout": {"compile": {"features": features, "fea": null}},
        "outputs": {"regular": font, "bold": root.join("Senior-Bold.otf")},
    });
    let path = root.join("compile-request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let (code, _, errors) = bounded(
        &["compile", path.to_str().expect("Unicode")],
        root,
        "compile",
    );
    match code {
        Some(0) => Ok(font),
        Some(1) => Err(errors),
        other => panic!("{}: the compile exited {other:?}: {errors}", root.display()),
    }
}

/// Reads `font`, and Bold beside it, back against the plan that plans nothing and the intent computed from `sources`: the answer, or read-back's refusal.
fn read_back(root: &Path, font: &Path, sources: &Value) -> Result<Value, String> {
    let plan = root.join("plan.json");
    std::fs::write(&plan, EMPTY_PLAN).expect("writable");
    let request = json!({
        "format": "ams-readback/2",
        "font": font,
        "bold": root.join("Senior-Bold.otf"),
        "plan": plan,
        "variation_sequences": [],
        "coverage": null,
        "intent_sources": sources,
    });
    let path = root.join("readback-request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let (code, answer, errors) = bounded(
        &["readback", path.to_str().expect("Unicode")],
        root,
        "readback",
    );
    match code {
        Some(0) => Ok(serde_json::from_str(&answer).expect("the answer is JSON")),
        Some(1) => Err(errors),
        other => panic!("{}: read-back exited {other:?}: {errors}", root.display()),
    }
}

/// Holds an answer's report to the intent: it counts no divergence of the intent's and lists none, and it checked every glyph the intent states. Returns the intent.
fn held<'a>(answer: &'a Value, what: &str) -> &'a Value {
    let report: Value =
        serde_json::from_str(answer["summary"].as_str().expect("a summary")).expect("JSON");
    let lines: Vec<&str> = report["divergences"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|line| line.as_str().expect("a line"))
        .filter(|line| INTENT_LINES.iter().any(|prefix| line.starts_with(prefix)))
        .collect();
    assert!(
        lines.is_empty() && report["checked"]["intent_divergences"] == 0,
        "{what}: the intent and the compile disagree, {} divergence(s) of the intent's: {lines:#?}",
        report["checked"]["intent_divergences"]
    );
    let intent = &answer["intent"];
    assert_eq!(
        report["checked"]["advances"],
        intent["advances"].as_object().expect("a mapping").len(),
        "{what}"
    );
    intent
}

/// Every fixture case that is not a refusal compiles, but for [`COMPILE_REFUSES`]'s, and the font the compile writes from it holds the intent computed from the same checkout.
#[test]
fn the_intent_holds_the_font_the_compile_writes_from_every_case() {
    let fixtures = intent_fixtures();
    let mut compiled = Vec::new();
    for case in fixtures["cases"].as_array().expect("a list of cases") {
        let name = case["name"].as_str().expect("a name");
        if name.starts_with("refused-") {
            continue;
        }
        let root = scratch("intent-compile", name);
        let sources = intent_checkout(&fixtures, case, &root);
        let refuses = COMPILE_REFUSES.iter().find(|(refused, _)| *refused == name);
        match (compile(&root, &sources), refuses) {
            (Err(errors), Some((_, phrase))) => {
                assert!(errors.contains(phrase), "{name}: {errors}");
            }
            (Err(errors), None) => panic!("{name}: the compile refuses it: {errors}"),
            (Ok(_), Some(_)) => {
                panic!("{name}: the compile writes a font, where it is listed as refused")
            }
            (Ok(font), None) => {
                let answer = read_back(&root, &font, &sources)
                    .unwrap_or_else(|errors| panic!("{name}: read-back refuses it: {errors}"));
                held(&answer, name);
                compiled.push(name);
            }
        }
    }
    for name in [
        "rules-null-metadata",
        "rules-proportional-name-unmapped",
        "rules-proportional-rune-name",
        "rules-proportional-rune-names-over-glyph-files",
        "rules-proportional-rune-names-in-merged-order",
        "rules-long-uni-names",
        "rules-base-and-drawing",
        "rules-rune-after-the-glyph-files",
        "rules-rune-offsets",
        "rules-later-metadata",
        "rules-gdef-both",
        "store-marks-on-both-sides",
        "store-accents-moved-by-their-mark-s-adjustment",
    ] {
        assert!(compiled.contains(&name), "{name} is compiled and held");
    }
}

/// A glyph file's document that is a list is refused by the compile and by the intent alike, each naming the file in the same words, so a build whose glyph file holds one stops before it compiles a font: the compile writes none, and read-back refuses the sources before it reads a font.
#[test]
fn a_document_that_is_a_list_is_refused_by_the_compile_and_the_intent_alike() {
    let fixtures = intent_fixtures();
    let case = fixtures["cases"]
        .as_array()
        .expect("a list of cases")
        .iter()
        .find(|case| case["name"] == "refused-document-list")
        .expect("the case");
    let root = scratch("intent-compile", "refused-document-list");
    let sources = intent_checkout(&fixtures, case, &root);
    let refused = compile(&root, &sources).expect_err("the compile refuses the document");
    let font = root.join("Senior-Regular.otf");
    assert!(!font.exists(), "the compile wrote a font");
    let errors = read_back(&root, &font, &sources).expect_err("read-back refuses the document");
    assert!(
        errors.ends_with(
            "store.yaml: a document is not a mapping of glyphs, kern_groups, kerning, metadata\n"
        ),
        "{errors}"
    );
    assert_eq!(refused, errors);
}

/// Two glyphs at one code point are refused by the compile, which writes no font, and by the intent, each naming both glyphs and the code point.
#[test]
fn two_glyphs_at_one_code_point_are_refused_by_the_compile_and_the_intent_alike() {
    let fixtures = intent_fixtures();
    for (name, glyphs, code) in [
        ("refused-code-point-twice", ["e", "uni0065"], "U+0065"),
        (
            "refused-code-point-twice-with-a-rune",
            ["uni00B7", "periodcentered"],
            "U+00B7",
        ),
    ] {
        let case = fixtures["cases"]
            .as_array()
            .expect("a list of cases")
            .iter()
            .find(|case| case["name"] == name)
            .expect("the case");
        let root = scratch("intent-compile", name);
        let sources = intent_checkout(&fixtures, case, &root);
        let refused = compile(&root, &sources).expect_err("the compile refuses the glyphs");
        let font = root.join("Senior-Regular.otf");
        assert!(!font.exists(), "the compile wrote a font");
        let errors = read_back(&root, &font, &sources).expect_err("read-back refuses the glyphs");
        for message in [&refused, &errors] {
            assert!(
                message.contains(&format!("{SHARED} {code}"))
                    && glyphs.iter().all(|glyph| message.contains(glyph)),
                "{name}: {message}"
            );
        }
    }
}

/// SplitMix64: a small generator whose sequence the seed fixes.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut mixed = self.0;
        mixed = (mixed ^ (mixed >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        mixed = (mixed ^ (mixed >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        mixed ^ (mixed >> 31)
    }

    fn below(&mut self, count: usize) -> usize {
        (self.next() % count as u64) as usize
    }

    fn between(&mut self, low: i64, high: i64) -> i64 {
        low + self.below((high - low + 1) as usize) as i64
    }

    fn chance(&mut self, percent: u64) -> bool {
        self.next() % 100 < percent
    }

    fn choice<'a, T: ?Sized>(&mut self, items: &[&'a T]) -> &'a T {
        items[self.below(items.len())]
    }

    fn shuffle<T>(&mut self, items: &mut [T]) {
        for last in (1..items.len()).rev() {
            items.swap(last, self.below(last + 1));
        }
    }
}

const LETTERS: [&str; 9] = ["a", "b", "c", "d", "e", "o", "u", "A", "E"];
const ACCENTS: [&str; 4] = ["acute", "grave", "cedilla", "dieresis"];
const MARKS: [&str; 4] = ["uni0301", "uni0300", "uni0327", "uni0308"];
const OTHERS: [&str; 14] = [
    "uni00B7",
    "uni00C0",
    "uni00E9",
    "uni00e9",
    "u10450",
    "u1F600",
    "exclam",
    "dotlessi",
    "uni0041",
    "periodcentered",
    "space",
    "uni200C",
    "uni00E90",
    "u104500",
];
const QUIK: [&str; 4] = ["uniE6F0", "uniE6F1", "qsPea", "qsTea"];
const SUFFIXES: [&str; 13] = [
    "",
    "",
    "",
    ".prop",
    ".prop",
    ".prop",
    ".alt",
    ".prop.alt",
    ".alt.prop",
    ".sc",
    ".prop.prop",
    ".s.prop.t",
    ".prop.s.t",
];
/// The glyph-name map of every generated store: the names its glyphs take, two names of more characters than a `uni` or a `u` name has, and proportional names, which a glyph is never mapped under.
const NAMES: [(&str, u32); 17] = [
    ("space", 0x20),
    ("exclam", 0x21),
    ("grave", 0x60),
    ("dieresis", 0xA8),
    ("acute", 0xB4),
    ("periodcentered", 0xB7),
    ("cedilla", 0xB8),
    ("dotlessi", 0x131),
    ("qsPea", 0xE650),
    ("qsTea", 0xE652),
    ("qsDay", 0xE653),
    ("uni00E90", 0xF001),
    ("u104500", 0xF002),
    ("a.prop", 0xF010),
    ("o.prop", 0xF011),
    ("acute.prop", 0xF012),
    ("uni0301.prop", 0xF013),
];
/// The names the rune records take from the runes, and that the code points are given for.
const RUNES: [&str; 7] = [
    "qsPea",
    "qsPea.half",
    "qsTea",
    "qsTea_qsDay",
    "periodcentered",
    "periodcentered.lowered",
    "qsDay",
];
/// The other names the rune records take: proportional names, two pairs of them naming one glyph, and a plain one, each of a glyph a glyph-file record or another rune record may name too.
const RENAMED: [&str; 8] = [
    "a",
    "a.prop",
    "d.prop.alt",
    "d.alt.prop",
    "e.prop.s.t",
    "e.s.prop.t",
    "space.prop",
    "qsPea.prop",
];

fn quoted(text: &str) -> String {
    Value::from(text).to_string()
}

/// A bitmap of `rows` rows, or of up to three, every row of one width of up to five pixels, as a flow sequence.
fn grid(rng: &mut Rng, rows: Option<usize>) -> Vec<String> {
    let width = if rng.chance(90) { rng.below(6) } else { 0 };
    let rows = rows.unwrap_or_else(|| rng.below(4));
    (0..rows)
        .map(|_| {
            (0..width)
                .map(|_| if rng.chance(50) { '#' } else { ' ' })
                .collect()
        })
        .collect()
}

/// A part's name as a composite writes it: its key, or its key up to the first dot.
fn written(rng: &mut Rng, key: &str) -> String {
    if rng.chance(50) {
        key.to_owned()
    } else {
        key.split('.').next().unwrap_or(key).to_owned()
    }
}

/// The name of a glyph a mark adjusts for, which the compile holds to be a glyph of the font: the glyph of one of the `bases` a composite may be drawn on four times in five, and of any of the store's `keys` so far otherwise, or `None` when there is none.
fn adjusted(rng: &mut Rng, keys: &[String], bases: &[String]) -> Option<String> {
    let pool = if !bases.is_empty() && rng.chance(80) {
        bases
    } else {
        keys
    };
    let key = pool.get(rng.below(pool.len().max(1)))?;
    let name = format!("{key}.").replacen(".prop.", ".", 1);
    Some(name.trim_end_matches('.').to_owned())
}

/// The glyph a record's key names: the key less its `.prop`.
fn named(key: &str) -> String {
    match key.strip_suffix(".prop") {
        Some(name) => name.to_owned(),
        None => key.replacen(".prop.", ".", 1),
    }
}

/// The Latin kern rules `rules` names, as a `kerning` mapping: each with a left of any selector or none, a right of any selector, and exceptions, over the glyphs `keys` name. The compile refuses a rule that names a Quikscript glyph, but in an exception, or a group no glyph is in.
fn kern_rules(rng: &mut Rng, rules: &[String], keys: &[String]) -> String {
    let latin: Vec<String> = keys
        .iter()
        .filter(|key| !key.starts_with("qs") && !key.starts_with("uniE6"))
        .map(|key| named(key))
        .collect();
    let every: Vec<String> = keys.iter().map(|key| named(key)).collect();
    let groups: Vec<&str> = every
        .iter()
        .filter_map(|name| Some(name.rsplit_once('.')?.1))
        .collect();
    let mut text = "kerning:\n".to_owned();
    if latin.is_empty() {
        return text;
    }
    for rule in rules {
        let mut fields = vec![format!("value: {}", rng.between(-3, 3))];
        let mut give = |rng: &mut Rng, selector: &str, among: &[String]| {
            let count = 1 + rng.below(3);
            let names: BTreeSet<String> = (0..count)
                .map(|_| among[rng.below(among.len())].clone())
                .collect();
            fields.push(format!("{selector}: {}", json!(names)));
        };
        for (side, chance) in [("left", 60), ("right", 100)] {
            if rng.chance(chance) {
                let selector = rng.choice(&["", "", "_family", "_stance"]);
                give(rng, &format!("{side}{selector}"), &latin);
                // A second selector of the side, of which one stands over the other.
                if rng.chance(15) && selector != "_family" {
                    give(rng, &format!("{side}_family"), &latin);
                }
            }
            if rng.chance(25) {
                give(rng, &format!("except_{side}"), &every);
            }
        }
        if rng.chance(15) && !groups.is_empty() {
            fields.push(format!("right_group: {}", rng.choice(&groups)));
        }
        text.push_str(&format!("  {rule}: {{{}}}\n", fields.join(", ")));
    }
    text
}

/// One store's glyph files, by name, as the module docs describe them.
fn store(rng: &mut Rng) -> BTreeMap<&'static str, String> {
    let mut files = BTreeMap::new();
    let mut keys: Vec<String> = Vec::new();
    let mut bases: Vec<String> = Vec::new();
    let mut parts: Vec<String> = Vec::new();
    let mut names = ["aaa.yaml", "store.yaml", "zzz.yaml"];
    rng.shuffle(&mut names);
    // Whether the store holds the two glyphs `ccmp` trades, in its first document.
    let mut dotted = rng.chance(30);
    let rules: Vec<String> = (0..rng.below(3)).map(|rule| format!("k{rule}")).collect();
    let count = 1 + rng.below(3);
    for file in &names[..count] {
        let mut documents = Vec::new();
        for _ in 0..(if rng.chance(75) { 1 } else { 2 }) {
            let mut anchors: Vec<String> = Vec::new();
            let mut lines: Vec<String> = Vec::new();
            let mut here: BTreeSet<String> = BTreeSet::new();
            if std::mem::take(&mut dotted) {
                for key in ["i.prop", "dotlessi.prop"] {
                    let height = rng.between(-2, 8);
                    lines.push(format!(
                        "  {key}: {{bitmap: {}, top_mark_y: {height}}}\n",
                        json!(grid(rng, Some(2)))
                    ));
                    here.insert(key.to_owned());
                    keys.push(key.to_owned());
                }
            }
            for _ in 0..rng.below(13) {
                let pool = rng.below(6);
                let stem = match pool {
                    0 | 1 => rng.choice(&LETTERS),
                    2 => rng.choice(&ACCENTS),
                    3 => rng.choice(&MARKS),
                    4 => rng.choice(&OTHERS),
                    _ => rng.choice(&QUIK),
                };
                let (letter, accent, mark) = (pool < 2, pool == 2, pool == 3);
                let key = format!("{stem}{}", rng.choice(&SUFFIXES));
                if !here.insert(key.clone()) {
                    continue;
                }
                let quik = stem.starts_with("qs") || stem.starts_with("uniE6");
                let mut fields: Vec<String> = Vec::new();
                let composite = letter && !bases.is_empty() && rng.chance(40);
                if composite {
                    let base = bases[rng.below(bases.len())].clone();
                    fields.push(format!("base: {}", quoted(&written(rng, &base))));
                    for side in ["top", "bottom"] {
                        if !parts.is_empty() && rng.chance(60) {
                            let part = parts[rng.below(parts.len())].clone();
                            fields.push(format!("{side}: {}", quoted(&written(rng, &part))));
                        }
                    }
                    if rng.chance(15) {
                        let rows = [0, 0, 1][rng.below(3)];
                        fields.push(format!("bitmap: {}", json!(grid(rng, Some(rows)))));
                    }
                } else if rng.chance(85) {
                    if !anchors.is_empty() && rng.chance(30) && !quik {
                        fields.push(format!("bitmap: *{}", anchors[rng.below(anchors.len())]));
                    } else if quik {
                        let rows = [6, 9][rng.below(2)];
                        fields.push(format!("bitmap: {}", json!(grid(rng, Some(rows)))));
                    } else {
                        let anchor = format!("B{}", anchors.len());
                        fields.push(format!("bitmap: &{anchor} {}", json!(grid(rng, None))));
                        anchors.push(anchor);
                    }
                }
                if rng.chance(30) && !quik {
                    fields.push(format!("y_offset: {}", rng.between(-3, 7)));
                }
                let combining = (mark || rng.chance(5)).then(|| rng.chance(75));
                if combining == Some(true) && rng.chance(97) {
                    fields.push("advance_width: 0".to_owned());
                } else if rng.chance(30) {
                    fields.push(format!("advance_width: {}", rng.between(0, 8)));
                }
                if letter && !composite && rng.chance(80) {
                    fields.push(format!("top_mark_y: {}", rng.between(-2, 8)));
                    fields.push(format!("bottom_mark_y: {}", rng.between(-2, 8)));
                    bases.push(key.clone());
                } else {
                    for anchor in ["top_mark_y", "bottom_mark_y"] {
                        if rng.chance(15) {
                            fields.push(format!("{anchor}: {}", rng.between(-2, 8)));
                        }
                    }
                }
                if letter && !composite && rng.chance(25) {
                    let side = rng.choice(&["top_mark_x", "bottom_mark_x"]);
                    fields.push(format!("{side}: {}", rng.between(-1, 1)));
                }
                if !rules.is_empty() && rng.chance(20) {
                    fields.push(format!("kerning: [{}]", rules[rng.below(rules.len())]));
                }
                if accent || mark {
                    parts.push(key.clone());
                }
                if let Some(combining) = combining {
                    fields.push(format!("is_mark: {combining}"));
                    if rng.chance(50) {
                        let mut adjust: BTreeMap<String, i64> = BTreeMap::new();
                        for _ in 0..rng.below(4) {
                            if let Some(base) = adjusted(rng, &keys, &bases) {
                                adjust.insert(base, rng.between(-6, 6));
                            }
                        }
                        fields.push(format!("base_y_adjust: {}", json!(adjust)));
                    }
                    for (field, unit) in [
                        ("base_x_adjust", 1.0),
                        ("mark_base_x_adjust", 0.25),
                        ("mark_base_y_adjust", 0.25),
                    ] {
                        if rng.chance(20)
                            && let Some(base) = adjusted(rng, &keys, &bases)
                        {
                            let by = rng.between(-6, 6) as f64 * unit;
                            fields.push(format!("{field}: {{{}: {by}}}", quoted(&base)));
                        }
                    }
                }
                rng.shuffle(&mut fields);
                lines.push(format!("  {}: {{{}}}\n", quoted(&key), fields.join(", ")));
                keys.push(key);
            }
            let mut body = if lines.is_empty() {
                ["glyphs:\n", "glyphs: {}\n", ""][rng.below(3)].to_owned()
            } else {
                format!("glyphs:\n{}", lines.concat())
            };
            if rng.chance(8) {
                body.push_str(["metadata:\n", "metadata: {}\n"][rng.below(2)]);
            }
            documents.push(body);
        }
        files.insert(*file, documents.join("---\n"));
    }
    if !rules.is_empty() && !keys.is_empty() {
        files.insert("kerning.yaml", kern_rules(rng, &rules, &keys));
    }
    files
}

/// The rune records of one store and the runes' code points.
fn runes(rng: &mut Rng) -> (Vec<Value>, Value) {
    let mut records = Vec::new();
    for _ in 0..rng.below(6) {
        let name = if rng.chance(50) {
            rng.choice(&RUNES)
        } else {
            rng.choice(&RENAMED)
        };
        let rows = if name.starts_with("qs") {
            [6, 9][rng.below(2)]
        } else {
            1
        };
        let advance = match rng.below(3) {
            // The compile refuses a `space` that gives no advance.
            pick if pick == 0 || name == "space.prop" => json!(rng.between(0, 8)),
            _ => Value::Null,
        };
        records.push(json!({
            "name": name,
            "bitmap": grid(rng, Some(rows)),
            "y_offset": 0,
            "advance_width": advance,
        }));
    }
    let mut codepoints = serde_json::Map::new();
    for name in RUNES {
        if rng.chance(50) {
            let code = NAMES.iter().find(|(held, _)| *held == name);
            codepoints.insert(name.to_owned(), json!(code.map(|(_, code)| code)));
        }
    }
    (records, Value::Object(codepoints))
}

/// [`STORES`] generated stores, each compiled and read back: every font the compile writes holds the intent computed from its store, and the stores between them reach the rules ([`FLOORS`]).
#[test]
fn the_intent_holds_the_fonts_the_compile_writes_from_seeded_stores() {
    let metadata = intent_fixtures()["metadata"]
        .as_str()
        .expect("a text")
        .to_owned();
    let mut rng = Rng(SEED);
    let (mut held_stores, mut classed, mut composed, mut renamed) = (0, 0, 0, 0);
    let (mut kerned, mut sideways, mut attached, mut dotless) = (0, 0, 0, 0);
    let (mut refused, mut shared, mut twice) = (0, 0, 0);
    for index in 0..STORES {
        let root = scratch("intent-compile", "seeded");
        let files = store(&mut rng);
        let (records, codepoints) = runes(&mut rng);
        let whole = rng.chance(92);
        let write = |file: &str, text: &str| -> String {
            let path = root.join(file);
            std::fs::create_dir_all(path.parent().expect("a parent")).expect("makeable");
            std::fs::write(&path, text).expect("writable");
            path.to_str().expect("Unicode").to_owned()
        };
        let mut glyph_files = vec![write("glyph_data/metadata.yaml", &metadata)];
        for (file, text) in &files {
            glyph_files.push(write(&format!("glyph_data/{file}"), text));
        }
        glyph_files.sort();
        let names: String = NAMES
            .iter()
            .map(|(name, code)| format!("{}: {code}\n", quoted(name)))
            .collect();
        let sources = json!({
            "glyphs": records,
            "rune_codepoints": codepoints,
            "glyph_files": if whole { json!(glyph_files) } else { Value::Null },
            "glyph_names": write("postscript_glyph_names.yaml", &names),
            "root": root,
        });
        let proportional = |record: &Value| {
            let name = record["name"].as_str().expect("a name");
            name.ends_with(".prop") || name.contains(".prop.")
        };
        let renames = sources["glyphs"]
            .as_array()
            .expect("a list")
            .iter()
            .any(proportional);
        let what = format!("store {index} of seed {SEED:#x}, under {}", root.display());
        let font = match compile(&root, &sources) {
            Ok(font) => font,
            Err(errors) => {
                refused += 1;
                if errors.contains(SHARED) {
                    let intents = read_back(&root, &root.join("Senior-Regular.otf"), &sources)
                        .expect_err("the intent refuses the glyphs too");
                    assert!(
                        intents.contains(SHARED) || intents.contains("both name"),
                        "{what}: the compile refuses it: {errors}and the intent: {intents}"
                    );
                    shared += usize::from(intents.contains(SHARED));
                }
                continue;
            }
        };
        match read_back(&root, &font, &sources) {
            Err(errors) => {
                assert!(
                    errors.contains("both name")
                        && errors.contains("of which the compile keeps only the later"),
                    "{what}: read-back refuses a font the compile wrote: {errors}"
                );
                twice += 1;
            }
            Ok(answer) => {
                let intent = held(&answer, &what);
                held_stores += 1;
                classed += usize::from(
                    !intent["glyph_classes"]
                        .as_object()
                        .expect("a mapping")
                        .is_empty(),
                );
                renamed += usize::from(renames);
                let report: Value =
                    serde_json::from_str(answer["summary"].as_str().expect("a summary"))
                        .expect("JSON");
                let latin = |what: &str| usize::from(report["checked"]["latin"][what] != 0);
                kerned += latin("kern_pairs");
                attached += latin("mark_attachments");
                dotless += latin("ccmp_letters");
                sideways +=
                    usize::from(whole && files.values().any(|text| text.contains("_mark_x: ")));
                composed +=
                    usize::from(whole && files.values().any(|text| text.contains("base: ")));
            }
        }
    }
    println!(
        "{STORES} stores: {held_stores} compiled and held ({classed} class a glyph, {composed} compose one, {renamed} rename a rune record, {kerned} kern a pair, {sideways} move an anchor sideways, {attached} attach a mark, {dotless} take a dot), {twice} with two proportional keys of one name, {refused} the compile refuses, {shared} of them with two glyphs at one code point"
    );
    assert!(
        held_stores >= FLOORS.held
            && shared >= FLOORS.shared
            && classed >= FLOORS.classed
            && composed >= FLOORS.composed
            && renamed >= FLOORS.renamed
            && kerned >= FLOORS.kerned
            && sideways >= FLOORS.sideways
            && attached >= FLOORS.attached
            && dotless >= FLOORS.dotless,
        "the generator reaches too little: {held_stores} held, {shared} of two glyphs at one code point, {classed} classed, {composed} composed, {renamed} renamed, {kerned} kerned, {sideways} sideways, {attached} attached, {dotless} dotless"
    );
}
