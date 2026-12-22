//! `ams-sweep sweep-font`, the conformance sweep's only per-text loop, through its command line over the mini builds `tests/fixtures/make_sweep_mini.py` writes ([`mini`]): the `mini` font with the kern lookup, two ligatures, the ZWNJ lock, the space, the namer dot, the ss10 copies and a cosmetic set, and the `leaky` fonts. Each unit must answer the result stated here: the texts and shaping runs, the divergence counts by kind in the order each kind first appears, where each kind first appears, the first exemplars, and the comparison modes. That holds for an exhaustive unit of a settlement configuration, every text up to a maximum length, for the ss10 overlay and each cosmetic configuration swept whole, and for a list of texts, as a targeted unit sweeps one. On the font as built nothing diverges, and inputs perturbed to raise each divergence kind raise exactly the kinds and counts stated: edits of the facts (a minted name the font lacks, every exit anchor a pixel off, the kern assignment zeroed, without leading sides or absent, the cosmetic renames misspelled), a font whose substitutions double a letter before a space, and a font that swaps one ss10 copy for another before a space. The `leaky` fonts show the leak the ZWNJ lock closes: with a join row shipped ahead of its boundary row, HarfBuzz settles a letter across a ZWNJ exactly when the lock leaves the rune after the ZWNJ raw.
//!
//! A unit's arguments are the ones the sweep driver gives it (`sweep_run::unit_arguments`): a configuration's features and settlement features, the overlay at its own maximum length of 2 and a cosmetic configuration at its 3. The tests take one lock between them, so one unit runs at a time, and each run is watched ([`mini::watched`]).

mod mini;

use std::path::Path;
use std::process::Command;
use std::sync::{Mutex, MutexGuard, PoisonError};

use serde_json::Value;

const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");
/// The settlement configurations' maximum length the units here sweep to.
const MAX_LENGTH: usize = 3;
const ZWNJ: char = '\u{200C}';
const PEA: char = '\u{E650}';
const TEA: char = '\u{E652}';

static ONE_UNIT: Mutex<()> = Mutex::new(());

fn one_unit() -> MutexGuard<'static, ()> {
    ONE_UNIT.lock().unwrap_or_else(PoisonError::into_inner)
}

/// One unit's arguments past the files.
#[derive(Default)]
struct Unit<'a> {
    config: &'a str,
    max_length: Option<usize>,
    texts: Option<Vec<String>>,
    last: Option<char>,
    triggers: Vec<char>,
    memo: Option<u64>,
    progress: bool,
}

impl<'a> Unit<'a> {
    fn of(config: &'a str) -> Self {
        Unit {
            config,
            ..Unit::default()
        }
    }

    fn last(mut self, symbol: char) -> Self {
        self.last = Some(symbol);
        self
    }

    fn memo(mut self, windows: u64) -> Self {
        self.memo = Some(windows);
        self
    }

    fn deeper(mut self, max_length: usize) -> Self {
        self.max_length = Some(max_length);
        self
    }

    fn listed(mut self, texts: &[String]) -> Self {
        self.texts = Some(texts.to_vec());
        self
    }
}

fn codepoint(symbol: char) -> String {
    format!("U+{:04X}", u32::from(symbol))
}

/// A list of texts as the binary reads it: one text a line, its code points in hexadecimal separated by spaces.
fn texts_input(texts: &[String]) -> Vec<u8> {
    let mut out = String::new();
    for text in texts {
        let points: Vec<String> = text
            .chars()
            .map(|symbol| format!("{:X}", u32::from(symbol)))
            .collect();
        out.push_str(&points.join(" "));
        out.push('\n');
    }
    out.into_bytes()
}

/// A configuration's features and settlement features, and its own maximum length where it is swept whole.
fn features(
    config: &str,
) -> (
    &'static [&'static str],
    &'static [&'static str],
    Option<usize>,
) {
    match config {
        "default" => (&[], &[], None),
        "ss03" => (&["ss03"], &["ss03"], None),
        "ss10" => (&["ss10"], &[], Some(2)),
        "ss06" => (&["ss06"], &[], Some(3)),
        "ss06+ss07" => (&["ss06", "ss07"], &["ss07"], Some(3)),
        other => panic!("no configuration {other} here"),
    }
}

/// Runs `sweep-font` with `arguments` after the three files and `stdin`, watched, and returns its exit status's code, its stdout and its stderr.
fn run(
    spec: &Path,
    facts: &Path,
    font: &Path,
    arguments: &[String],
    stdin: &[u8],
) -> (Option<i32>, String, String) {
    let mut command = Command::new(SWEEP);
    command
        .arg("sweep-font")
        .arg(spec)
        .arg(facts)
        .arg(font)
        .args(arguments);
    let output = mini::watched(command, stdin);
    (
        output.status.code(),
        String::from_utf8(output.stdout).expect("UTF-8"),
        String::from_utf8(output.stderr).expect("UTF-8"),
    )
}

/// Sweeps `unit` over `facts` and `font`, returning its result and the counts its progress lines report.
fn sweep(build: &mini::Build, facts: &Path, font: &Path, unit: &Unit<'_>) -> (Value, Vec<u64>) {
    let (features, settle, whole) = features(unit.config);
    let mut arguments = Vec::new();
    match &unit.texts {
        Some(_) => arguments.push("--texts=-".to_owned()),
        None => arguments.push(format!(
            "--max-length={}",
            whole.or(unit.max_length).unwrap_or(MAX_LENGTH)
        )),
    }
    arguments.push(format!("--config={}", unit.config));
    if let Some(last) = unit.last {
        arguments.push(format!("--last={}", codepoint(last)));
    }
    if !features.is_empty() {
        arguments.push(format!("--features={}", features.join(",")));
    }
    if !settle.is_empty() {
        arguments.push(format!("--settle-features={}", settle.join(",")));
    }
    if !unit.triggers.is_empty() {
        let mut triggers = unit.triggers.clone();
        triggers.sort_unstable();
        let spelled: Vec<String> = triggers.into_iter().map(codepoint).collect();
        arguments.push(format!("--triggers={}", spelled.join(",")));
    }
    if let Some(memo) = unit.memo {
        arguments.push(format!("--memo-windows={memo}"));
    }
    arguments.extend(mini::settlement_flags());
    if unit.progress {
        arguments.push("--progress".to_owned());
    }
    let stdin = unit.texts.as_deref().map(texts_input).unwrap_or_default();
    let (status, stdout, stderr) = run(&build.spec, facts, font, &arguments, &stdin);
    assert_eq!(status, Some(0), "{stderr}");
    let reported = stderr
        .lines()
        .map(|line| {
            line.strip_prefix("[p] shaped ")
                .unwrap_or_else(|| panic!("a line other than progress: {line}"))
                .parse::<u64>()
                .expect("a count")
        })
        .collect();
    assert!(unit.progress || stderr.is_empty(), "{stderr}");
    (serde_json::from_str(&stdout).expect("a result"), reported)
}

/// Sweeps `unit` over the facts of the perturbation `name` of the `mini` build, and over the font it sweeps.
fn perturbed(build: &mini::Build, name: &str, unit: &Unit<'_>) -> Value {
    let font = mini::perturbed_font(name);
    let facts = build.write_facts(name, &mini::perturbed(&build.facts[font], name));
    sweep(build, &facts, build.font(font), unit).0
}

fn hex(text: &str) -> String {
    let points: Vec<String> = text
        .chars()
        .map(|symbol| format!("{:04X}", u32::from(symbol)))
        .collect();
    points.join(":")
}

/// The divergence counts by kind, in the order each kind first appears.
fn kinds(result: &Value) -> Vec<(String, u64)> {
    result["divergences_by_kind"]
        .as_object()
        .expect("counts")
        .iter()
        .map(|(kind, count)| (kind.clone(), count.as_u64().expect("a count")))
        .collect()
}

/// Where each kind first appears, in that order: its text's length, its rank in product order over the alphabet, and the divergence's index among its text's divergences.
fn seen(result: &Value) -> Vec<(String, (u64, u64, u64))> {
    result["first_seen"]
        .as_object()
        .expect("first appearances")
        .iter()
        .map(|(kind, at)| {
            let field = |index: usize| at[index].as_u64().expect("a number");
            (kind.clone(), (field(0), field(1), field(2)))
        })
        .collect()
}

type Exemplar = (String, i64, String, String, String);

/// The kept divergence at `index`: its text as code points, its position, what was expected, what was shaped, and its kind.
fn exemplar(result: &Value, index: usize) -> Exemplar {
    let kept = &result["exemplars"][index];
    let text = |key: &str| kept[key].as_str().expect("a string").to_owned();
    (
        hex(&text("text")),
        kept["position"].as_i64().expect("a position"),
        text("expected"),
        text("got"),
        text("kind"),
    )
}

fn exemplars(result: &Value) -> usize {
    result["exemplars"].as_array().expect("exemplars").len()
}

fn kind_list(pairs: &[(&str, u64)]) -> Vec<(String, u64)> {
    pairs
        .iter()
        .map(|(kind, count)| ((*kind).to_owned(), *count))
        .collect()
}

fn seen_list(pairs: &[(&str, (u64, u64, u64))]) -> Vec<(String, (u64, u64, u64))> {
    pairs
        .iter()
        .map(|(kind, at)| ((*kind).to_owned(), *at))
        .collect()
}

fn owned(exemplar: (&str, i64, &str, &str, &str)) -> Exemplar {
    (
        exemplar.0.to_owned(),
        exemplar.1,
        exemplar.2.to_owned(),
        exemplar.3.to_owned(),
        exemplar.4.to_owned(),
    )
}

/// `result` shaped `texts` texts once each and found nothing.
fn clean(result: &Value, texts: u64) {
    assert_eq!(result["sequences"].as_u64(), Some(texts), "{result}");
    assert_eq!(result["shaping_runs"].as_u64(), Some(texts), "{result}");
    assert!(
        kinds(result).is_empty() && seen(result).is_empty() && exemplars(result) == 0,
        "{result}"
    );
    assert_eq!(result["modes"], serde_json::json!([]), "{result}");
}

// The misnamed `qsTea` cell's divergence on the one-letter text ·Tea, and the first gap of a shifted exit anchor, which `default` and each cosmetic configuration raise alike.
const TEA_MISNAMED: (&str, i64, &str, &str, &str) =
    ("E652", 0, "qsTea.misnamed", "qsTea.full", "name");
const PEA_PEA_GAP: (&str, i64, &str, &str, &str) = (
    "E650:E650",
    0,
    "gap 0 at junction (exit (300, 300))",
    "entry (250, 300) (qsPea.half.ex-y6 -> qsPea.full.en-y6)",
    "gap",
);
const IT_PEA_UNKERNED: (&str, i64, &str, &str, &str) = (
    "E670:E650",
    0,
    "advance 100 (qsIt.sole: hmtx plus kern 0)",
    "advance 50",
    "kern",
);
const PEA_TEA_SIDELESS: (&str, i64, &str, &str, &str) = (
    "E650:E652",
    0,
    "a facing pair in kern-classes.json for qsPea.full | qsTea.full",
    "no facing pair of their sides",
    "kern-side",
);
const PEA_SPACE_SPLIT_LENGTH: (&str, i64, &str, &str, &str) = (
    "E650:0020",
    -1,
    "1 glyphs (split)",
    "2 glyphs (full)",
    "split-length",
);
const PEA_SPACE_LENGTH: (&str, i64, &str, &str, &str) =
    ("E650:0020", -1, "2 glyphs", "3 glyphs", "length");

fn mini_build(name: &str) -> mini::Build {
    mini::build("mini", &mini::scratch("sweep-font", name))
}

/// The count of the mini alphabet's texts of each length from 1 to [`MAX_LENGTH`].
fn sizes(build: &mini::Build) -> Vec<u64> {
    let size = build.alphabet.len() as u64;
    (1..=MAX_LENGTH)
        .map(|length| size.pow(u32::try_from(length).expect("small")))
        .collect()
}

/// Each unit of `default`, the texts ending in one symbol, shapes its 1 + 12 + 144 texts once each and finds no divergence, under no window ceiling, a ceiling that releases now and then, and one that releases before every text. Their counts sum to the whole configuration's, every text of one to three symbols, whose texts reach both ligatures, the ZWNJ, the space and the namer dot, and which finds nothing either.
#[test]
fn every_unit_of_default_shapes_its_texts_and_finds_nothing() {
    let _one = one_unit();
    let build = mini_build("default-units");
    let facts = build.write_facts("facts", &build.facts["built"]);
    assert_eq!(build.alphabet.len(), 12);
    let mut sequences = 0;
    let mut runs = 0;
    for (position, &last) in build.alphabet.iter().enumerate() {
        let mut unit = Unit::of("default").last(last);
        unit.memo = [None, Some(7), Some(1)][position % 3];
        let (result, _) = sweep(&build, &facts, build.font("built"), &unit);
        clean(&result, 1 + 12 + 144);
        sequences += result["sequences"].as_u64().expect("a count");
        runs += result["shaping_runs"].as_u64().expect("a count");
    }
    let (whole, _) = sweep(&build, &facts, build.font("built"), &Unit::of("default"));
    clean(&whole, 12 + 144 + 1728);
    assert_eq!((sequences, runs), (12 + 144 + 1728, 12 + 144 + 1728));
}

/// ss03 renames ·Tea alone, so its unit of the texts ending in the space shapes only the 1 + 23 texts that hold a ·Tea, and its unit of the texts ending in ·Tea every one of its 157. A unit of `default` one letter deeper, under a window ceiling, shapes the 1 + 12 + 144 + 1728 texts that end in ·Pea. None diverges.
#[test]
fn a_unit_with_trigger_letters_and_a_deeper_unit_find_nothing() {
    let _one = one_unit();
    let build = mini_build("triggers");
    let facts = build.write_facts("facts", &build.facts["built"]);
    let font = build.font("built");
    for (last, texts) in [(' ', 24), (TEA, 157)] {
        let mut unit = Unit::of("ss03").last(last);
        unit.triggers = vec![TEA];
        clean(&sweep(&build, &facts, font, &unit).0, texts);
    }
    let deeper = Unit::of("default").last(PEA).deeper(4).memo(50);
    clean(&sweep(&build, &facts, font, &deeper).0, 1 + 12 + 144 + 1728);
}

/// The binary reports its count of texts shaped after each length's texts, none of the mini font's lengths filling a chunk; for the overlay after each of its lengths, and for a cosmetic configuration as for a settlement one; and for a list shorter than a chunk once, after its last text.
#[test]
fn progress_counts_the_texts_shaped_after_each_length_or_list() {
    let _one = one_unit();
    let build = mini_build("progress");
    let facts = build.write_facts("facts", &build.facts["built"]);
    let font = build.font("built");
    let mut unit = Unit::of("default").last(build.alphabet[5]);
    unit.progress = true;
    assert_eq!(sweep(&build, &facts, font, &unit).1, [1, 13, 157]);
    for (config, expected) in [("ss10", vec![12, 156]), ("ss06", vec![12, 156, 1884])] {
        let mut unit = Unit::of(config);
        unit.progress = true;
        assert_eq!(sweep(&build, &facts, font, &unit).1, expected, "{config}");
    }
    let mut unit = Unit::of("default").listed(&build.listed);
    unit.progress = true;
    assert_eq!(
        sweep(&build, &facts, font, &unit).1,
        [build.listed.len() as u64]
    );
}

/// The overlay shapes every text of one and two symbols, and each cosmetic configuration every text of one to three, and neither finds a divergence; ss06 redraws a stance the cosmetic configurations' texts reach. So do the overlay's texts that end in one symbol, and a cosmetic configuration under a window ceiling that releases before every few texts.
#[test]
fn each_whole_configuration_shapes_its_texts_and_finds_nothing_on_the_font_as_built() {
    let _one = one_unit();
    let build = mini_build("whole");
    let written = &build.facts["built"];
    assert_eq!(written["overlay"]["features"], serde_json::json!(["ss10"]));
    let cosmetic: Vec<&Value> = written["cosmetic"]
        .as_array()
        .expect("a list")
        .iter()
        .collect();
    assert_eq!(
        cosmetic
            .iter()
            .map(|entry| entry[0].clone())
            .collect::<Vec<_>>(),
        [
            serde_json::json!(["ss06"]),
            serde_json::json!(["ss06", "ss07"])
        ]
    );
    assert!(
        cosmetic
            .iter()
            .all(|entry| !entry[1].as_array().expect("renames").is_empty())
    );
    let facts = build.write_facts("facts", written);
    let font = build.font("built");
    let sizes = sizes(&build);
    clean(
        &sweep(&build, &facts, font, &Unit::of("ss10")).0,
        sizes[..2].iter().sum(),
    );
    for config in ["ss06", "ss06+ss07"] {
        clean(
            &sweep(&build, &facts, font, &Unit::of(config)).0,
            sizes.iter().sum(),
        );
        clean(
            &sweep(&build, &facts, font, &Unit::of(config).memo(7)).0,
            sizes.iter().sum(),
        );
    }
    clean(
        &sweep(
            &build,
            &facts,
            font,
            &Unit::of("ss10").last(build.alphabet[4]),
        )
        .0,
        1 + 12,
    );
}

/// Under the overlay, whose texts of two symbols put no ZWNJ between letters: every kern value zero moves ·Pea's copy before ·Day's by its missing kern; no leading sides leave every pair of copies without a facing pair; a font that doubles a letter before a space raises a split length and a length on every letter before a space; a font that swaps ·Pea's copy for ·Tea's before a space raises a split and a name on ·Pea and the space. The overlay reads no glyph inventory, so a misnamed minted name and an exit anchor a pixel off raise nothing.
#[test]
fn each_perturbation_raises_its_kinds_under_the_overlay() {
    let _one = one_unit();
    let build = mini_build("overlay");
    let unit = Unit::of("ss10");
    let zeroed = perturbed(&build, "zeroed", &unit);
    assert_eq!(kinds(&zeroed), kind_list(&[("overlay-position", 4)]));
    assert_eq!(
        seen(&zeroed),
        seen_list(&[("overlay-position", (2, 41, 0))])
    );
    assert_eq!(
        exemplar(&zeroed, 0),
        owned((
            "E650:E653",
            0,
            "offset (0, 0) advance 250 (qsPea.ss10)",
            "offset (0, 0) advance 200",
            "overlay-position",
        ))
    );
    let unled = perturbed(&build, "unled", &unit);
    assert_eq!(kinds(&unled), kind_list(&[("kern-side", 81)]));
    assert_eq!(seen(&unled), seen_list(&[("kern-side", (2, 39, 0))]));
    assert_eq!(
        exemplar(&unled, 0),
        owned((
            "E650:E650",
            0,
            "a facing pair in kern-classes.json for qsPea.ss10 | qsPea.ss10",
            "no facing pair of their sides",
            "kern-side",
        ))
    );
    let doubled = perturbed(&build, "doubled", &unit);
    assert_eq!(
        kinds(&doubled),
        kind_list(&[("split-length", 9), ("length", 9)])
    );
    assert_eq!(
        seen(&doubled),
        seen_list(&[("split-length", (2, 36, 0)), ("length", (2, 36, 1))])
    );
    assert_eq!(
        [exemplar(&doubled, 0), exemplar(&doubled, 1)],
        [owned(PEA_SPACE_SPLIT_LENGTH), owned(PEA_SPACE_LENGTH)]
    );
    let swapped = perturbed(&build, "swapped", &unit);
    assert_eq!(kinds(&swapped), kind_list(&[("split", 1), ("name", 1)]));
    assert_eq!(
        seen(&swapped),
        seen_list(&[("split", (2, 36, 0)), ("name", (2, 36, 1))])
    );
    assert_eq!(
        [exemplar(&swapped, 0), exemplar(&swapped, 1)],
        [
            owned((
                "E650:0020",
                0,
                "qsPea.ss10 (split halves)",
                "qsTea.ss10 (full)",
                "split"
            )),
            owned(("E650:0020", 0, "qsPea.ss10", "qsTea.ss10", "name")),
        ]
    );
    for name in ["misnamed", "shifted"] {
        clean(&perturbed(&build, name, &unit), 156);
    }
}

/// Each cosmetic configuration diverges under each perturbation exactly as `default` does over the same texts: every kern value zero by kern and split, no leading sides by kern side and split, a font that doubles a letter before a space by split length, length and kern side, a misnamed minted name by name, and an exit anchor a pixel off by gap. A font that swaps an ss10 copy changes nothing outside the overlay.
#[test]
fn each_perturbation_raises_its_kinds_in_each_cosmetic_configuration() {
    let _one = one_unit();
    let build = mini_build("cosmetic");
    for config in ["ss06", "ss06+ss07"] {
        let unit = Unit::of(config);
        let zeroed = perturbed(&build, "zeroed", &unit);
        assert_eq!(
            kinds(&zeroed),
            kind_list(&[("kern", 29), ("split", 4)]),
            "{config}"
        );
        assert_eq!(
            seen(&zeroed),
            seen_list(&[("kern", (2, 111, 0)), ("split", (3, 461, 0))])
        );
        assert_eq!(exemplar(&zeroed, 0), owned(IT_PEA_UNKERNED));
        let unled = perturbed(&build, "unled", &unit);
        assert_eq!(
            kinds(&unled),
            kind_list(&[("kern-side", 788), ("split", 4)])
        );
        assert_eq!(exemplar(&unled, 0), owned(PEA_TEA_SIDELESS));
        let doubled = perturbed(&build, "doubled", &unit);
        assert_eq!(
            kinds(&doubled),
            kind_list(&[("split-length", 234), ("length", 234), ("kern-side", 50)])
        );
        assert_eq!(
            seen(&doubled),
            seen_list(&[
                ("split-length", (2, 36, 0)),
                ("length", (2, 36, 1)),
                ("kern-side", (3, 468, 2))
            ])
        );
        clean(&perturbed(&build, "swapped", &unit), 1884);
        let misnamed = perturbed(&build, "misnamed", &unit);
        assert_eq!(kinds(&misnamed), kind_list(&[("name", 182)]));
        assert_eq!(seen(&misnamed), seen_list(&[("name", (1, 4, 0))]));
        assert_eq!(exemplar(&misnamed, 0), owned(TEA_MISNAMED));
        let shifted = perturbed(&build, "shifted", &unit);
        assert_eq!(kinds(&shifted), kind_list(&[("gap", 990)]));
        assert_eq!(exemplar(&shifted, 0), owned(PEA_PEA_GAP));
    }
}

/// A font whose exits at (250, 300) are drawn a pixel higher than the entries they join lifts every slot such an exit joins, which is a height divergence; its facts still give the exits as built, and the names are the ones expected.
#[test]
fn a_join_that_lifts_a_letter_diverges_by_height() {
    let _one = one_unit();
    let build = mini_build("lifted");
    let facts = build.write_facts("facts", &build.facts["built"]);
    let mut font = std::fs::read(build.font("built")).expect("readable");
    let word = |font: &[u8], at: usize| {
        u32::from_be_bytes(font[at..at + 4].try_into().expect("four bytes")) as usize
    };
    let record = (12..)
        .step_by(16)
        .find(|at| &font[*at..*at + 4] == b"GPOS")
        .expect("the font has a GPOS table");
    let (start, length) = (word(&font, record + 8), word(&font, record + 12));
    // An anchor of format 1, its x and its y.
    let anchor = [0, 1, 0x00, 0xFA, 0x01, 0x2C];
    let mut lifted = 0;
    for at in start..start + length - anchor.len() {
        if font[at..at + anchor.len()] == anchor {
            font[at + 4..at + 6].copy_from_slice(&350u16.to_be_bytes());
            lifted += 1;
        }
    }
    assert!(lifted > 0, "the font holds an anchor at (250, 300)");
    let path = build.directory.join("lifted.otf");
    std::fs::write(&path, font).expect("writable");
    let (swept, _) = sweep(
        &build,
        &facts,
        &path,
        &Unit::of("default").listed(&["\u{E650}\u{E650}".to_owned()]),
    );
    assert_eq!(swept["divergences_by_kind"]["height"], 1, "{swept}");
    assert!(
        swept["divergences_by_kind"].get("name").is_none(),
        "{swept}"
    );
}

/// With every cosmetic copy's name spelled wrong in the renames the facts carry, each cosmetic configuration diverges by name and by nothing else, expecting the wrong name where the font shapes the copy.
#[test]
fn a_wrong_cosmetic_rename_diverges_by_name() {
    let _one = one_unit();
    let build = mini_build("renamed");
    for config in ["ss06", "ss06+ss07"] {
        let swept = perturbed(&build, "renamed", &Unit::of(config));
        assert_eq!(
            kinds(&swept)
                .into_iter()
                .map(|(kind, _)| kind)
                .collect::<Vec<_>>(),
            ["name"],
            "{config}"
        );
        assert!(
            swept["exemplars"]
                .as_array()
                .expect("exemplars")
                .iter()
                .all(|kept| {
                    kept["expected"]
                        .as_str()
                        .expect("a name")
                        .ends_with(".wrong")
                })
        );
    }
}

/// A minted name that is not the font's diverges by name, in `default`.
#[test]
fn a_minted_name_that_is_not_the_fonts_diverges_by_name() {
    let _one = one_unit();
    let build = mini_build("misnamed");
    let swept = perturbed(&build, "misnamed", &Unit::of("default"));
    assert_eq!(kinds(&swept), kind_list(&[("name", 182)]));
    assert_eq!(seen(&swept), seen_list(&[("name", (1, 4, 0))]));
    assert_eq!(
        [exemplar(&swept, 0), exemplar(&swept, 1)],
        [
            owned(TEA_MISNAMED),
            owned(("0020:E652", 1, "qsTea.misnamed", "qsTea.full", "name"))
        ]
    );
}

/// An exit anchor a pixel off diverges by a gap, in `default`, and the exemplars stop at twenty.
#[test]
fn an_exit_anchor_a_pixel_off_diverges_by_a_gap() {
    let _one = one_unit();
    let build = mini_build("shifted");
    let swept = perturbed(&build, "shifted", &Unit::of("default"));
    assert_eq!(kinds(&swept), kind_list(&[("gap", 990)]));
    assert_eq!(seen(&swept), seen_list(&[("gap", (2, 39, 0))]));
    assert_eq!(exemplars(&swept), 20);
    assert_eq!(
        [exemplar(&swept, 0), exemplar(&swept, 1)],
        [
            owned(PEA_PEA_GAP),
            owned((
                "E650:E653",
                0,
                "gap 0 at junction (exit (300, 0))",
                "entry (250, 0) (qsPea.full.ex-y0 -> qsDay.half.en-y0)",
                "gap",
            )),
        ]
    );
}

/// A kern assignment with every value zero diverges by kern and split, over every text, and over the texts ending in ·Pea, the only split being ·It ZWNJ ·Pea, whose ·It carries the kern before the ·Pea past the ZWNJ.
#[test]
fn a_kern_assignment_with_every_value_zero_diverges_by_kern_and_split() {
    let _one = one_unit();
    let build = mini_build("zeroed");
    let whole = perturbed(&build, "zeroed", &Unit::of("default"));
    assert_eq!(kinds(&whole), kind_list(&[("kern", 29), ("split", 4)]));
    assert_eq!(
        seen(&whole),
        seen_list(&[("kern", (2, 111, 0)), ("split", (3, 461, 0))])
    );
    assert_eq!(
        [exemplar(&whole, 0), exemplar(&whole, 1)],
        [
            owned(IT_PEA_UNKERNED),
            owned((
                "0020:E670:E650",
                1,
                "advance 100 (qsIt.sole: hmtx plus kern 0)",
                "advance 50",
                "kern"
            )),
        ]
    );
    let unit = perturbed(&build, "zeroed", &Unit::of("default").last(PEA));
    assert_eq!(kinds(&unit), kind_list(&[("kern", 15), ("split", 1)]));
    assert_eq!(
        seen(&unit),
        seen_list(&[("kern", (2, 111, 0)), ("split", (3, 1323, 0))])
    );
    assert_eq!(exemplars(&unit), 16);
}

/// A kern assignment with no leading sides diverges by kern side, in `default`.
#[test]
fn a_kern_assignment_with_no_leading_sides_diverges_by_kern_side() {
    let _one = one_unit();
    let build = mini_build("unled");
    let swept = perturbed(&build, "unled", &Unit::of("default"));
    assert_eq!(
        kinds(&swept),
        kind_list(&[("kern-side", 788), ("split", 4)])
    );
    assert_eq!(
        seen(&swept),
        seen_list(&[("kern-side", (2, 40, 0)), ("split", (3, 461, 0))])
    );
    assert_eq!(exemplar(&swept, 0), owned(PEA_TEA_SIDELESS));
}

/// A font that doubles a letter before a space diverges by length and split length, over every text, and over the texts ending in the space under a window ceiling.
#[test]
fn a_font_that_doubles_a_letter_before_a_space_diverges_by_length_and_split_length() {
    let _one = one_unit();
    let build = mini_build("doubled");
    let swept = perturbed(&build, "doubled", &Unit::of("default"));
    assert_eq!(
        kinds(&swept),
        kind_list(&[("split-length", 234), ("length", 234), ("kern-side", 50)])
    );
    let first = seen_list(&[
        ("split-length", (2, 36, 0)),
        ("length", (2, 36, 1)),
        ("kern-side", (3, 468, 2)),
    ]);
    assert_eq!(seen(&swept), first);
    assert_eq!(
        [exemplar(&swept, 0), exemplar(&swept, 1)],
        [owned(PEA_SPACE_SPLIT_LENGTH), owned(PEA_SPACE_LENGTH)]
    );
    let unit = perturbed(&build, "doubled", &Unit::of("default").last(' ').memo(3));
    assert_eq!(
        kinds(&unit),
        kind_list(&[("split-length", 135), ("length", 135), ("kern-side", 50)])
    );
    assert_eq!(seen(&unit), first);
}

/// Without the kern assignment the binary checks no break's advance and takes no kern off a slot across a ZWNJ, so the kerned font diverges by split on ·It ZWNJ ·Pea, and by nothing else.
#[test]
fn no_kern_assignment_checks_no_kerned_advance() {
    let _one = one_unit();
    let build = mini_build("unkerned");
    let swept = perturbed(&build, "unkerned", &Unit::of("default").last(PEA));
    assert_eq!(kinds(&swept), kind_list(&[("split", 1)]));
    assert_eq!(seen(&swept), seen_list(&[("split", (3, 1323, 0))]));
    assert_eq!(
        exemplar(&swept, 0),
        owned((
            "E670:200C:E650",
            0,
            "qsIt.sole (split halves)",
            "qsIt.sole (full)",
            "split"
        ))
    );
}

/// The leak's texts, each symbol before a ZWNJ and each ligature's sequence, and the listed texts, swept in the leak's configuration over `font` with the `leaky` facts, which carry no kern assignment since these fonts have no kern lookup. Returns the result and the count of texts.
fn leaked(build: &mini::Build, variant: &str) -> (Value, u64) {
    let leak = &mini::manifest()["leaky"]["leak"];
    let mut texts: Vec<String> = Vec::new();
    let mut add = |text: String| {
        if !texts.contains(&text) {
            texts.push(text);
        }
    };
    for text in leak["texts"].as_array().expect("texts") {
        add(text.as_str().expect("a text").to_owned());
    }
    for &symbol in &build.alphabet {
        for ligature in &build.ligatures {
            add(format!("{symbol}{ZWNJ}{ligature}"));
        }
    }
    for text in &build.listed {
        add(text.clone());
    }
    let facts = build.write_facts(variant, &build.facts[variant]);
    assert!(build.facts[variant]["kern"].is_null());
    let config = leak["config"].as_str().expect("a configuration");
    let (result, _) = sweep(
        build,
        &facts,
        build.font(variant),
        &Unit::of(config).listed(&texts),
    );
    (result, texts.len() as u64)
}

/// The leak the ZWNJ lock closes, shaped over the `leaky` fonts: the font as built finds nothing, and so do the font with a join row ahead of its boundary row under the lock; the font whose lock leaves a rune without an entry raw while the rows are in order, since such a rune settles to the same cells raw as from its lock output and each boundary row ships ahead of its block's join rows; and both together in the font as the build writes it, whose dispatch tries the bucket that holds `uni200C` first, which holds no join row. The same font with its settlement lookup packed as one lookup, where HarfBuzz tries the misordered join row before the boundary row and reads it through the ZWNJ, leaks: a letter before a ZWNJ and the ligature settles as though the ligature sat right beside it, by split and by name alike.
#[test]
fn the_zwnj_lock_and_the_dispatch_each_close_the_leak_a_misordered_row_opens() {
    let _one = one_unit();
    let build = mini::build("leaky", &mini::scratch("sweep-font", "leaky"));
    for variant in ["built", "misordered", "unlocked", "misordered_unlocked"] {
        let (result, texts) = leaked(&build, variant);
        clean(&result, texts);
    }
    let leak = &mini::manifest()["leaky"]["leak"];
    let (swept, texts) = leaked(&build, "misordered_unlocked_whole");
    assert_eq!(swept["sequences"].as_u64(), Some(texts));
    let found = kinds(&swept);
    assert_eq!(
        found
            .iter()
            .map(|(kind, _)| kind.as_str())
            .collect::<std::collections::BTreeSet<_>>(),
        ["name", "split"].into()
    );
    let count = |name: &str| {
        found
            .iter()
            .find(|(kind, _)| kind == name)
            .map(|(_, count)| *count)
    };
    assert!(count("split") == count("name") && count("split") > Some(0));
    let tail = format!("{ZWNJ}{}", leak["ligature"].as_str().expect("letters"));
    let leaked: Vec<&Value> = swept["exemplars"]
        .as_array()
        .expect("exemplars")
        .iter()
        .collect();
    assert!(
        leaked
            .iter()
            .all(|kept| kept["text"].as_str().expect("a text").ends_with(&tail))
    );
    assert!(leaked.iter().any(|kept| {
        kept["expected"] == leak["settled"]
            && kept["got"] == leak["leaked"]
            && kept["kind"] == "name"
    }));
}

/// The listed texts, out of sorted order, shape each of their texts once, the repeat included, and find no divergence on the font as built, under no window ceiling, one that releases now and then, and one that releases before every text; so do the same texts once each in sweep order, under ss03, and the texts of at most three symbols, whose horizon is shorter.
#[test]
fn a_list_shapes_each_text_and_finds_nothing() {
    let _one = one_unit();
    let build = mini_build("list");
    let facts = build.write_facts("facts", &build.facts["built"]);
    let font = build.font("built");
    let texts = &build.listed;
    let mut ordered: Vec<String> = Vec::new();
    for text in texts {
        if !ordered.contains(text) {
            ordered.push(text.clone());
        }
    }
    assert_eq!((texts.len(), ordered.len()), (416, 415));
    let unsorted = ordered.clone();
    build.sweep_order(&mut ordered);
    assert_ne!(unsorted, ordered);
    for ceiling in [None, Some(7), Some(1)] {
        let mut unit = Unit::of("default").listed(texts);
        unit.memo = ceiling;
        clean(&sweep(&build, &facts, font, &unit).0, 416);
    }
    clean(
        &sweep(&build, &facts, font, &Unit::of("ss03").listed(&ordered)).0,
        415,
    );
    let short: Vec<String> = texts
        .iter()
        .filter(|text| text.chars().count() <= 3)
        .cloned()
        .collect();
    assert_eq!(short.len(), 249);
    clean(
        &sweep(
            &build,
            &facts,
            font,
            &Unit::of("default").listed(&short).memo(5),
        )
        .0,
        249,
    );
}

/// Each perturbation over the listed texts under a window ceiling: a kind's first appearance is ranked by its text's symbols, so a list whose first divergence of a kind falls on a long text records that text's rank, and its first exemplar is the list's first divergence.
#[test]
fn each_perturbation_raises_its_kinds_over_a_list() {
    let _one = one_unit();
    let build = mini_build("list-perturbed");
    let unit = Unit::of("default").listed(&build.listed).memo(11);
    let sweep = |name: &str| {
        let result = perturbed(&build, name, &unit);
        assert_eq!(
            (
                result["sequences"].as_u64(),
                result["shaping_runs"].as_u64()
            ),
            (Some(416), Some(416))
        );
        result
    };
    let misnamed = sweep("misnamed");
    assert_eq!(kinds(&misnamed), kind_list(&[("name", 39)]));
    assert_eq!(seen(&misnamed), seen_list(&[("name", (2, 112, 0))]));
    assert_eq!(
        exemplar(&misnamed, 0),
        owned(("E670:E652", 1, "qsTea.misnamed", "qsTea.full", "name"))
    );
    let shifted = sweep("shifted");
    assert_eq!(kinds(&shifted), kind_list(&[("gap", 240)]));
    assert_eq!(seen(&shifted), seen_list(&[("gap", (3, 860, 0))]));
    assert_eq!(exemplars(&shifted), 20);
    assert_eq!(
        exemplar(&shifted, 0),
        owned((
            "E653:E67A:E667",
            1,
            "gap 0 at junction (exit (600, 0))",
            "entry (550, 0) (qsUtter.alternate.ex-y0 -> qsLow.sole.en-y0)",
            "gap",
        ))
    );
    let split_tea = (
        "E652:E667:E650:200C:E670:200C",
        2,
        "qsPea.full (split halves)",
        "qsPea.full (full)",
        "split",
    );
    let zeroed = sweep("zeroed");
    assert_eq!(kinds(&zeroed), kind_list(&[("split", 2), ("kern", 7)]));
    assert_eq!(
        seen(&zeroed),
        seen_list(&[("split", (6, 1_166_798, 0)), ("kern", (6, 1_166_798, 1))])
    );
    assert_eq!(exemplars(&zeroed), 9);
    assert_eq!(exemplar(&zeroed, 0), owned(split_tea));
    let unled = sweep("unled");
    assert_eq!(
        kinds(&unled),
        kind_list(&[("kern-side", 183), ("split", 2)])
    );
    assert_eq!(
        seen(&unled),
        seen_list(&[("kern-side", (3, 1354, 0)), ("split", (6, 1_166_798, 0))])
    );
    assert_eq!(
        exemplar(&unled, 0),
        owned((
            "E670:E652:E679",
            0,
            "a facing pair in kern-classes.json for qsIt.sole | qsTea_qsOy.sole",
            "no facing pair of their sides",
            "kern-side",
        ))
    );
    let doubled = sweep("doubled");
    assert_eq!(
        kinds(&doubled),
        kind_list(&[("split-length", 61), ("length", 61), ("kern-side", 22)])
    );
    assert_eq!(
        seen(&doubled),
        seen_list(&[
            ("split-length", (5, 115_786, 0)),
            ("length", (5, 115_786, 1)),
            ("kern-side", (5, 115_786, 2))
        ])
    );
    assert_eq!(
        exemplar(&doubled, 0),
        owned((
            "E653:E665:0020:0020:E679",
            -1,
            "3 glyphs (split)",
            "4 glyphs (full)",
            "split-length"
        ))
    );
    let blind = sweep("unkerned");
    assert_eq!(kinds(&blind), kind_list(&[("split", 2)]));
    assert_eq!(seen(&blind), seen_list(&[("split", (6, 1_166_798, 0))]));
    assert_eq!(
        [exemplar(&blind, 0), exemplar(&blind, 1)],
        [
            owned(split_tea),
            owned((
                "E650:200C:E653:0020:E665",
                0,
                "qsPea.full (split halves)",
                "qsPea.full (full)",
                "split"
            )),
        ]
    );
}

/// The binary refuses, exiting 1 with a message that says so, what a unit's kind cannot take: an overlay unit given a settlement feature or a window ceiling, and a unit whose features differ from its settlement features where the facts give no cosmetic renames for those features.
#[test]
fn a_unit_its_kind_cannot_take_is_refused() {
    let _one = one_unit();
    let build = mini_build("refused");
    let facts = build.write_facts("facts", &build.facts["built"]);
    for (flags, refusal) in [
        (
            &["--features=ss10", "--settle-features=ss10"][..],
            "an overlay unit settles nothing",
        ),
        (
            &["--features=ss10", "--memo-windows=5"][..],
            "an overlay unit settles nothing",
        ),
        (
            &["--features=ss03,ss07", "--settle-features=ss03"][..],
            "the facts give no cosmetic renames for the features ss03,ss07",
        ),
    ] {
        let mut arguments = vec!["--max-length=2".to_owned()];
        arguments.extend(flags.iter().map(|flag| (*flag).to_owned()));
        let (status, stdout, stderr) =
            run(&build.spec, &facts, build.font("built"), &arguments, b"");
        assert_eq!(status, Some(1), "{stderr}");
        assert!(stdout.is_empty() && stderr.contains(refusal), "{stderr}");
    }
}

/// Facts that name a glyph fewer than the font holds are another font's, and the binary refuses them with a message saying so.
#[test]
fn facts_for_another_font_are_refused() {
    let _one = one_unit();
    let build = mini_build("another-font");
    let mut short = build.facts["built"].clone();
    for key in ["glyphs", "advances", "outlines", "anchors"] {
        short[key].as_array_mut().expect("a list").pop();
    }
    let facts = build.write_facts("short", &short);
    let (status, _, stderr) = run(
        &build.spec,
        &facts,
        build.font("built"),
        &["--max-length=1".to_owned()],
        b"",
    );
    assert_eq!(status, Some(1), "{stderr}");
    assert!(stderr.contains("the facts are another font's"), "{stderr}");
}

/// The binary ranks a listed text over the facts' alphabet, so a code point outside it is refused, and so is an empty text.
#[test]
fn a_listed_text_outside_the_alphabet_or_empty_is_refused() {
    let _one = one_unit();
    let build = mini_build("outside");
    let facts = build.write_facts("facts", &build.facts["built"]);
    assert!(!build.alphabet.contains(&'A'));
    for (texts, refusal) in [
        (
            vec![build.alphabet[0].to_string(), "A".to_owned()],
            "line 2: U+0041 is not a symbol of the facts' alphabet",
        ),
        (vec![String::new()], "line 1 holds no code point"),
    ] {
        let (status, _, stderr) = run(
            &build.spec,
            &facts,
            build.font("built"),
            &["--texts=-".to_owned()],
            &texts_input(&texts),
        );
        assert_eq!(status, Some(1), "{stderr}");
        assert!(stderr.contains(refusal), "{stderr}");
    }
}

/// A font compiled without the cosmetic lookup, its copies' glyphs kept, shapes the bare cell where each cosmetic configuration expects the copy: a name divergence.
#[test]
fn a_font_whose_cosmetic_lookup_is_missing_diverges_by_name() {
    let _one = one_unit();
    let build = mini_build("uncosmetic");
    let facts = build.write_facts("uncosmetic", &build.facts["uncosmetic"]);
    for config in ["ss06", "ss06+ss07"] {
        let (result, _) = sweep(&build, &facts, build.font("uncosmetic"), &Unit::of(config));
        let names = kinds(&result)
            .into_iter()
            .find(|(kind, _)| kind == "name")
            .map(|(_, count)| count);
        assert!(names > Some(0), "{config}: {result}");
    }
}

/// With one facing pair of value zero dropped from the kern assignment, both its sides still held by glyphs, the break between them is one the stage never reached: a kern-side divergence in `default`, where the assignment as compiled finds nothing.
#[test]
fn a_facing_pair_dropped_from_the_kern_assignment_diverges_by_kern_side() {
    let _one = one_unit();
    let build = mini_build("dropped-pair");
    let mut facts = build.facts["built"].clone();
    let values = facts["kern"]["values"].as_array_mut().expect("values");
    let dropped = values
        .iter()
        .filter(|pair| pair[2] == 0)
        .map(|pair| {
            (
                pair[0].as_str().expect("a side").to_owned(),
                pair[1].as_str().expect("a side").to_owned(),
            )
        })
        .min()
        .expect("a pair of value zero");
    values.retain(|pair| {
        (pair[0].as_str(), pair[1].as_str()) != (Some(dropped.0.as_str()), Some(dropped.1.as_str()))
    });
    let held = |key: &str, side: &str| {
        facts["kern"][key]
            .as_object()
            .expect("sides")
            .values()
            .any(|value| value == side)
    };
    assert!(held("leading", &dropped.0) && held("following", &dropped.1));
    let missing = build.write_facts("dropped", &facts);
    let (result, _) = sweep(&build, &missing, build.font("built"), &Unit::of("default"));
    assert!(
        kinds(&result).iter().any(|(kind, _)| kind == "kern-side"),
        "{result}"
    );
    let as_built = build.write_facts("facts", &build.facts["built"]);
    clean(
        &sweep(&build, &as_built, build.font("built"), &Unit::of("default")).0,
        12 + 144 + 1728,
    );
}
