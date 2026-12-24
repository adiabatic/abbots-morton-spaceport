//! What read-back holds a compiled Senior to beyond the intent a request carries: each glyph's ink and left side bearing, what the Latin features do, and what the tables beside the glyphs and the layout hold, each computed from the build's sources (`src/readback_intent/ink.rs`, `latin.rs` and `face.rs`, whose module docs give the rules).
//!
//! One small checkout, [`Checkout::right`], holds what those rules read: letters with accents over and under them, combining marks with and without adjustments, dotless letters, Latin kern rules, a code point past U+FFFF, two rune records, one of them below the baseline, and whole metadata. `ams-build compile` writes Regular and Bold from it, and read-back finds nothing of the build's intent in them to report. Each wrong font is that font with one thing changed, never by a change to the compile or to read-back: it is compiled from an edited checkout and read back against the right one ([`Wrong::Sources`]), compiled with feature text the sources do not give ([`Wrong::Features`]), or the right font with the bytes of a table edited ([`Wrong::Bytes`]). Each names the divergence lines it must give.
//!
//! The read-back plan here plans nothing, so the checks of the plan report the font's own features; the tests read the intent's lines alone ([`INTENT_LINES`]). `tests/intent_compile.rs` holds the same checks to generated checkouts, and `engine/test_mini_fonts.py` to the repository's own glyph files.

mod support;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use read_fonts::FontRef;
use read_fonts::types::Tag;
use serde_json::{Value, json};
use support::scratch;
use write_fonts::FontBuilder;

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const EMPTY_PLAN: &str = r#"{"format":"ams-emit-plan/1","classes":[],"gsub":{"rule_count":0,"marker_glyphs":{},"locked_glyphs":{},"named_glyphs":[],"ss10_input":{},"formation_guarded_rows":[],"formation_plain":[],"marker_lines":{},"settle_rules":[],"namer_dot_stage":null,"namer_midword":[],"calt_stages":[],"cosmetic_lines":{}},"cursive":[],"kern":[]}"#;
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
const METADATA: &str = r#"metadata:
  font_name: Small Fixture
  version: 2.010
  copyright: © The Fixture, with glyphs © 2022 Someone Else
  copyright_year: 2026
  license: A License
  license_url: https://example.org/license
  designer: A Designer
  manufacturer: A Manufacturer
  vendor_url: https://example.org/
  description: "A fixture’s description."
  units_per_em: 550
  pixel_size: 50
  ascender: 500
  descender: -150
  cap_height: 400
  x_height: 300
  strikeout_position: 200
  strikeout_thickness: 50
  underline_position: -100
  underline_thickness: 50
  sample_text: "\uE650\uE652 A"
"#;
const LETTERS: &str = r#####"glyphs:
  space.prop: {advance_width: 4}
  a.prop: {bitmap: [" ## ", "#  #", "####", "#  #"], top_mark_y: 5, top_mark_x: -1, bottom_mark_y: -1}
  aacute.prop: {base: a, top: acute, bottom: cedilla}
  f.prop: {bitmap: [" #", "##", " #"], kerning: [all-before-j]}
  i.prop: {bitmap: ["#", " ", "#", "#"], top_mark_y: 6, top_mark_x: 1}
  dotlessi.prop: {bitmap: ["#", "#"], top_mark_y: 3, top_mark_x: -1}
  j.prop: {bitmap: [" #", "  ", " #", "##"], y_offset: -1, top_mark_y: 6}
  dotlessj.prop: {bitmap: [" #", "##"], y_offset: -1, top_mark_y: 3}
  acute.prop: {bitmap: &ACUTE [" #", "# "], y_offset: 5}
  cedilla.prop: {bitmap: &CEDILLA ["## ", " ##"], y_offset: -2}
  uni0301.prop: {bitmap: *ACUTE, is_mark: true, advance_width: 0, y_offset: 5, base_y_adjust: {a: -1, i: 1}, mark_base_x_adjust: {i: 0.5}}
  uni0302.prop: {bitmap: [" # ", "# #"], is_mark: true, advance_width: 0, y_offset: 5}
  uni0327.prop: {bitmap: *CEDILLA, is_mark: true, advance_width: 0, y_offset: -2}
  u1F600.prop: {bitmap: ["# #", "   ", "###"], advance_width: 7}
"#####;
const KERNING: &str = r#"kerning:
  all-before-j:
    right: [j]
    value: -1
  f-before-short:
    left_family: [f]
    right: [a, dotlessi, j]
    value: -2
"#;
const NAMES: &str = "space: 0x20\naacute: 0xE1\nacute: 0xB4\ncedilla: 0xB8\ndotlessi: 0x131\ndotlessj: 0x237\nqsPea: 0xE650\nqsTea: 0xE652\n";

/// What a font is compiled from and read back against.
#[derive(Clone)]
struct Checkout {
    metadata: String,
    letters: String,
    kerning: String,
    runes: Value,
}

impl Checkout {
    fn right() -> Self {
        Checkout {
            metadata: METADATA.to_owned(),
            letters: LETTERS.to_owned(),
            kerning: KERNING.to_owned(),
            runes: json!([
                {"name": "qsPea", "bitmap": ["#  ", "#  ", "## ", "# #", "# #", "###"], "y_offset": 0, "advance_width": null},
                {"name": "qsTea", "bitmap": ["#", "#", "#", "#", "#", "#", "#", "#", "#"], "y_offset": -3, "advance_width": null},
            ]),
        }
    }

    /// Writes the checkout under `root`: the read-back request's `intent_sources` over it.
    fn write(&self, root: &Path) -> Value {
        std::fs::create_dir_all(root).expect("makeable");
        let write = |file: &str, text: &str| -> String {
            let path = root.join(file);
            std::fs::write(&path, text).expect("writable");
            path.to_str().expect("Unicode").to_owned()
        };
        json!({
            "glyphs": self.runes,
            "rune_codepoints": {"qsPea": 0xE650, "qsTea": 0xE652},
            "glyph_files": [
                write("kerning.yaml", &self.kerning),
                write("letters.yaml", &self.letters),
                write("metadata.yaml", &self.metadata),
            ],
            "glyph_names": write("names.yaml", NAMES),
            "root": root,
        })
    }
}

/// Runs the binary's subcommand over a request written under `root`: its stdout, or its refusal.
fn run(root: &Path, subcommand: &str, request: &Value) -> Result<String, String> {
    let path = root.join(format!("{subcommand}.json"));
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = Command::new(BUILD)
        .arg(subcommand)
        .arg(&path)
        .stdin(Stdio::null())
        .output()
        .expect("the binary runs");
    let text = |bytes: &[u8]| String::from_utf8(bytes.to_vec()).expect("UTF-8");
    if output.status.success() {
        Ok(text(&output.stdout))
    } else {
        Err(text(&output.stderr))
    }
}

/// Compiles Regular and Bold from the checkout, its variation sequence and `features` after the Latin features: the two fonts' bytes.
fn compile(checkout: &Checkout, features: &str, root: &Path) -> [Vec<u8>; 2] {
    let sources = checkout.write(root);
    let text = root.join("features.fea");
    std::fs::write(&text, features).expect("writable");
    let fonts = ["Regular", "Bold"].map(|style| root.join(format!("{style}.otf")));
    let request = json!({
        "format": "ams-compile-request/1",
        "variant": "senior",
        "glyphs": sources["glyphs"],
        "variation_sequences": [[0xFE00, [[0xE650, "qsTea"]]]],
        "glyph_files": sources["glyph_files"],
        "glyph_names": sources["glyph_names"],
        "layout": {"compile": {"features": text, "fea": null}},
        "outputs": {"regular": fonts[0], "bold": fonts[1]},
    });
    run(root, "compile", &request).unwrap_or_else(|errors| panic!("{}: {errors}", root.display()));
    fonts.map(|font| std::fs::read(font).expect("readable"))
}

/// Reads the fonts back against `right`: the report.
fn report(fonts: &[Vec<u8>; 2], right: &Checkout, root: &Path) -> Value {
    let sources = right.write(&root.join("right"));
    let write = |file: &str, bytes: &[u8]| -> PathBuf {
        let path = root.join(file);
        std::fs::write(&path, bytes).expect("writable");
        path
    };
    let request = json!({
        "format": "ams-readback/2",
        "font": write("read-Regular.otf", &fonts[0]),
        "bold": write("read-Bold.otf", &fonts[1]),
        "plan": write("plan.json", EMPTY_PLAN.as_bytes()),
        "variation_sequences": [[0xFE00, [[0xE650, "qsTea"]]]],
        "coverage": null,
        "intent_sources": sources,
    });
    let answer = run(root, "readback", &request)
        .unwrap_or_else(|errors| panic!("{}: {errors}", root.display()));
    let answer: Value = serde_json::from_str(&answer).expect("the answer is JSON");
    serde_json::from_str(answer["summary"].as_str().expect("a summary")).expect("JSON")
}

/// Reads the fonts back against `right`: the report's `checked`, and the lines of the intent's checks.
fn read_back(fonts: &[Vec<u8>; 2], right: &Checkout, root: &Path) -> (Value, Vec<String>) {
    let report = report(fonts, right, root);
    let lines: Vec<String> = report["divergences"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|line| line.as_str().expect("a line").to_owned())
        .filter(|line| INTENT_LINES.iter().any(|prefix| line.starts_with(prefix)))
        .collect();
    // The report lists its first divergences alone, and counts them all.
    let counted = report["checked"]["intent_divergences"]
        .as_u64()
        .expect("a count");
    assert!(counted >= lines.len() as u64 && (counted == 0) == lines.is_empty());
    (report["checked"].clone(), lines)
}

/// A font's tables by tag, to be edited and written again.
type Tables = BTreeMap<[u8; 4], Vec<u8>>;

fn tables(font: &[u8]) -> Tables {
    let font = FontRef::new(font).expect("a font");
    font.table_directory()
        .table_records()
        .iter()
        .map(|record| {
            let data = font.table_data(record.tag()).expect("a table");
            (record.tag().to_be_bytes(), data.as_bytes().to_vec())
        })
        .collect()
}

fn font(tables: Tables) -> Vec<u8> {
    let mut builder = FontBuilder::new();
    for (tag, data) in tables {
        builder.add_raw(Tag::new(&tag), data);
    }
    builder.build()
}

/// Writes the 16-bit number `value` at byte `at` of the table `tag`.
fn put(tables: &mut Tables, tag: &[u8; 4], at: usize, value: i32) {
    let table = tables.get_mut(tag).expect("the table");
    table[at..at + 2].copy_from_slice(&(value as u16).to_be_bytes());
}

/// Replaces the one place `from` stands in the table `tag` by `to`, of the same length.
fn swap(tables: &mut Tables, tag: &[u8; 4], from: &[u8], to: &[u8]) {
    assert_eq!(from.len(), to.len());
    let table = tables.get_mut(tag).expect("the table");
    let places: Vec<usize> = (0..=table.len() - from.len())
        .filter(|at| table[*at..].starts_with(from))
        .collect();
    let [at] = places[..] else {
        panic!("{from:02X?} stands at {places:?}");
    };
    table[at..at + to.len()].copy_from_slice(to);
}

/// The bytes of the CFF's top DICT, which starts past the header, the name INDEX of one name and the top DICT INDEX's own head.
fn top_dict(cff: &[u8]) -> std::ops::Range<usize> {
    let name = 4 + 5 + usize::from(cff[8]) - 1;
    assert_eq!((cff[name + 1], cff[name + 2]), (1, 1), "one DICT");
    let start = name + 5;
    start..start + usize::from(cff[name + 4]) - 1
}

/// Puts the operator `12 second` of the top DICT, or the one-byte operator `second` when `escaped` is false, in the place of nothing: its operands stay, under `UnderlinePosition`, which no check reads.
fn unsay(tables: &mut Tables, second: u8) {
    let cff = tables.get_mut(b"CFF ").expect("the table");
    let range = top_dict(cff);
    let at = range
        .clone()
        .find(|at| cff[*at..].starts_with(&[12, second]))
        .expect("the operator");
    cff[at + 1] = 3;
}

/// The offset in the CFF of the charstring of the glyph `name`.
fn charstring(tables: &Tables, name: &str) -> usize {
    use read_fonts::ps::cff::CffFontRef;

    let cff = &tables[b"CFF "];
    let font = CffFontRef::new_cff(cff, 0, None).expect("a CFF");
    let charset = font.charset().expect("a charset");
    let (gid, _) = charset
        .iter()
        .find(|(_, sid)| font.string(*sid) == Some(name.as_bytes()))
        .expect("the glyph");
    let held = font
        .charstrings()
        .get(gid.to_u32() as usize)
        .expect("a charstring");
    held.as_ptr() as usize - cff.as_ptr() as usize
}

/// How a font is made wrong.
enum Wrong {
    /// It is compiled from an edited checkout.
    Sources(fn(&mut Checkout)),
    /// It is compiled with feature text of its own after the Latin features.
    Features(&'static str),
    /// The bytes of Regular's tables, and then of Bold's, are edited.
    Bytes(fn(&mut Tables, &mut Tables)),
}

/// Edits one place of a text.
fn edit(text: &mut String, from: &str, to: &str) {
    assert_eq!(text.matches(from).count(), 1, "{from}");
    *text = text.replace(from, to);
}

use Wrong::{Bytes, Features, Sources};

/// Each wrong font, with the lines it must give, each a part of one.
#[rustfmt::skip]
const WRONG: &[(&str, Wrong, &[&str])] = &[
    // The ink.
    ("ink-moved-up", Sources(|c| edit(&mut c.letters, "f.prop: {", "f.prop: {y_offset: 1, ")),
        &["ink: f fills nothing above y 0, where its bitmap fills x 100 to 150"]),
    ("ink-of-a-rune-moved-up", Sources(|c| c.runes[1]["y_offset"] = json!(0)),
        &["ink: qsTea fills nothing above y -150, where its bitmap fills x 50 to 100"]),
    ("ink-moved-right", Sources(|c| edit(&mut c.letters, r#####"["# #", "   ", "###"], advance_width: 7"#####, r#####"[" # #", "    ", " ###"], advance_width: 7"#####)),
        &["ink: u1F600 fills x 125 to 275 above y 0, where its bitmap fills x 100 to 250", "ink: u1F600 has the left side bearing 125 in Regular's hmtx, where the build intends 100", "ink: u1F600 has the left side bearing 125 in Bold's hmtx"]),
    ("ink-of-another-pixel", Sources(|c| c.runes[0]["bitmap"][1] = json!("## ")),
        &["ink: qsPea fills x 50 to 150 above y 200, where its bitmap fills x 50 to 100"]),
    ("ink-left-out", Sources(|c| c.runes[0]["bitmap"] = json!(["   ", "   ", "   ", "   ", "   ", "   "])),
        &["ink: qsPea fills nothing above y 0, where its bitmap fills x 50 to 200"]),
    ("ink-of-a-hole-filled", Sources(|c| c.runes[0]["bitmap"][4] = json!("###")),
        &["ink: qsPea fills x 50 to 200 above y 50, where its bitmap fills x 50 to 100 and 150 to 200"]),
    // The operand before the `hlineto` that ends `qsTea`'s box, whose closing line then slants.
    ("ink-of-a-slanted-line", Bytes(|regular, _| { let at = charstring(regular, "qsTea"); let cff = regular.get_mut(b"CFF ").unwrap(); let end = at + cff[at..].windows(2).position(|pair| pair == [6, 14]).unwrap(); cff[end - 1] -= 1 }),
        &["ink: qsTea: the outline holds a diagonal line, which no pixel outline draws"]),
    ("composite-without-its-lower-accent", Sources(|c| edit(&mut c.letters, "top: acute, bottom: cedilla", "top: acute")),
        &["ink: aacute fills nothing above y -150, where its bitmap fills x 100 to 200"]),
    ("composite-accent-raised", Sources(|c| edit(&mut c.letters, "base_y_adjust: {a: -1, i: 1}", "base_y_adjust: {a: 0, i: 1}")),
        &["ink: aacute fills nothing above y 200, where its bitmap fills x 50 to 100"]),
    ("composite-accent-aside", Sources(|c| edit(&mut c.letters, "base_y_adjust: {a: -1, i: 1}", "base_y_adjust: {a: -1, i: 1}, base_x_adjust: {a: 1}")),
        &["ink: aacute fills x 100 to 150 above y 200, where its bitmap fills x 50 to 100"]),
    ("composite-accent-by-another-anchor", Sources(|c| edit(&mut c.letters, "5, top_mark_x: -1", "5")),
        &["ink: aacute fills x 100 to 150 above y 200, where its bitmap fills x 50 to 100"]),
    ("bearing-of-regular", Bytes(|regular, _| put(regular, b"hmtx", 2, 0)),
        &["ink: .notdef has the left side bearing 0 in Regular's hmtx, where the build intends 50"]),
    ("bearing-of-bold", Bytes(|_, bold| put(bold, b"hmtx", 2, 75)),
        &["ink: .notdef has the left side bearing 75 in Bold's hmtx, where the build intends 50"]),
    // Latin `kern`.
    ("kern-left-out", Sources(|c| { c.kerning = "kerning: {}\n".to_owned(); edit(&mut c.letters, ", kerning: [all-before-j]", "") }),
        &["Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 0, where the glyph files' rules move them by -100", "], by 0, where the glyph files' rules move them by -50"]),
    ("kern-rule-left-out", Sources(|c| c.kerning.truncate(c.kerning.find("  f-before").unwrap())),
        &["Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 0, where the glyph files' rules move them by -100"]),
    ("kern-of-the-other-sign", Sources(|c| edit(&mut c.kerning, "value: -2", "value: 2")),
        &["Latin kern: the font moves 3 pair(s), ['f a', 'f dotlessi', 'f j'], by 100, where the glyph files' rules move them by -100"]),
    ("kern-of-a-pair-too-many", Sources(|c| edit(&mut c.letters, "kerning: [all-before-j]", "kerning: []")),
        &["Latin kern: the font moves 1 pair(s), ['f j'], by -150, where the glyph files' rules move them by -100"]),
    ("kern-of-a-pair-by-feature-text", Features("feature kern { pos f a 100; pos a f 50; } kern;"),
        &["Latin kern: the font moves 1 pair(s), ['f a'], by 0, where the glyph files' rules move them by -100", "Latin kern: the font moves 1 pair(s), ['a f'], by 50, where the glyph files' rules move them by 0"]),
    ("kern-that-places", Features("feature kern { pos a f <10 0 0 0>; } kern;"),
        &["Latin kern: the font moves 1 pair(s), ['a f'], by [10, 0, 0, 0, 0, 0, 0, 0] (each glyph's placement and advance), where the glyph files' rules move them by 0"]),
    ("kern-of-one-glyph", Features("feature kern { pos f 50; } kern;"),
        &["Latin kern: GPOS lookup 5 holds a SinglePos subtable, where the Latin kern rules give pairs alone"]),
    // `ccmp`.
    ("ccmp-left-out", Bytes(|regular, bold| for tables in [regular, bold] { swap(tables, b"GSUB", b"ccmp", b"liga") }),
        &["ccmp: the font does not substitute i to dotlessi before [uni0301 uni0302], which the glyph files give", "ccmp: the font does not substitute j to dotlessj before [uni0301 uni0302]"]),
    ("ccmp-of-the-other-letter", Bytes(|regular, bold| for tables in [regular, bold] { trade_dotless(tables) }),
        &["ccmp: the font substitutes i to dotlessj before [uni0301 uni0302], which the glyph files do not give", "ccmp: the font does not substitute i to dotlessi", "ccmp: the font substitutes j to dotlessi", "ccmp: the font does not substitute j to dotlessj"]),
    ("ccmp-before-a-mark-below", Features("feature ccmp { sub i' uni0327 by dotlessi; } ccmp;"),
        &["ccmp: the font substitutes i to dotlessi before [uni0327], which the glyph files do not give"]),
    ("ccmp-without-a-context", Features("feature ccmp { sub f by a; } ccmp;"),
        &["ccmp: GSUB lookup 4 subtable 0 is SingleSubst"]),
    ("ccmp-of-another-context", Features("feature ccmp { sub a i' uni0301 by dotlessi; } ccmp;"),
        &["is not the substitution of one letter before one mark"]),
    // `mark`.
    ("mark-anchor-of-a-base-raised", Sources(|c| edit(&mut c.letters, "top_mark_y: 5", "top_mark_y: 6")),
        &["mark: uni0301 attaches to 1 base(s), such as a with its anchor (0, 250) on (100, 250), where the glyph files put its anchor (0, 250) on (100, 200)", "mark: uni0302 attaches to 1 base(s), such as a with its anchor (0, 250) on (100, 300), where the glyph files put its anchor (0, 250) on (100, 250)"]),
    ("mark-anchor-of-a-base-aside", Sources(|c| edit(&mut c.letters, "top_mark_x: 1", "top_mark_x: 0")),
        &["mark: uni0302 attaches to 1 base(s), such as i with its anchor (0, 250) on (75, 300), where the glyph files put its anchor (0, 250) on (125, 300)"]),
    ("mark-adjusted-by-less", Sources(|c| edit(&mut c.letters, "{i: 0.5}", "{i: 0.25}")),
        &["mark: uni0301 attaches to 1 base(s), such as i with its anchor (0, 250) on (137, 350), where the glyph files put its anchor (0, 250) on (150, 350)"]),
    ("mark-anchor-of-a-mark-lowered", Sources(|c| edit(&mut c.letters, r#####"["## ", " ##"], y_offset: -2}"#####, r#####"["## ", " ##"], y_offset: -2, top_mark_y: 0}"#####)),
        &["mark: uni0301 attaches to 1 base(s), such as cedilla with", "where the glyph files attach it to none"]),
    ("mark-of-a-base-left-out", Sources(|c| edit(&mut c.letters, "-1, top_mark_y: 6", "-1")),
        &["mark: uni0301 does not attach to 1 base(s), such as j, where the glyph files put its anchor (0, 250) on (100, 300)"]),
    ("mark-on-a-mark", Features("markClass uni0301 <anchor 0 0> @over; feature mark { pos mark uni0302 <anchor 0 100> mark @over; } mark;"),
        &["holds a MarkMarkPos subtable, where the glyph files give attachments of a mark to a base alone"]),
    // The metadata.
    ("metadata", Sources(|c| {
        for (from, to) in [("Small Fixture", "Large Fixture"), ("2.010", "2.011"), ("ascender: 500", "ascender: 550"), ("descender: -150", "descender: -200"), ("cap_height: 400", "cap_height: 350"), ("x_height: 300", "x_height: 250"), ("strikeout_position: 200", "strikeout_position: 150"), ("strikeout_thickness: 50", "strikeout_thickness: 100"), ("underline_position: -100", "underline_position: -50"), ("underline_thickness: 50", "underline_thickness: 25"), ("2026", "2025"), ("license: A", "license: The"), ("org/license", "org/terms"), ("designer: A", "designer: The"), ("manufacturer: A", "manufacturer: The"), ("vendor_url: https", "vendor_url: http"), ("fixture’s", "fixture's"), (" A\"", " B\"")] {
            edit(&mut c.metadata, from, to);
        }
    }), &[
        "tables: Regular's head fontRevision is 131793, where the build intends 131727",
        "tables: Regular's hhea ascender is 550, where the build intends 500",
        "tables: Regular's hhea descender is -200, where the build intends -150",
        "tables: Regular's OS/2 sTypoAscender is 550, where", "tables: Regular's OS/2 usWinAscent is 550, where",
        "tables: Regular's OS/2 sTypoDescender is -200, where", "tables: Regular's OS/2 usWinDescent is 200, where",
        "tables: Regular's OS/2 sCapHeight is 350, where", "tables: Regular's OS/2 sxHeight is 250, where",
        "tables: Regular's OS/2 yStrikeoutPosition is 150, where the build intends 200", "tables: Regular's OS/2 yStrikeoutSize is 100, where the build intends 50",
        "tables: Regular's post underlinePosition is -50, where the build intends -100", "tables: Regular's post underlineThickness is 25, where the build intends 50",
        "tables: Regular's name 0 for platform 3 is \"© 2025 The Fixture, with glyphs © 2022 Someone Else\", where the build intends \"© 2026 The",
        "tables: Regular's name 1 for platform 1 is \"Large Fixture Sans Senior\", where the build intends \"Small Fixture Sans Senior\"",
        "tables: Regular's name 3 for platform 3 is \"FontBuilder:Large Fixture Sans Senior.Regular\"",
        "tables: Regular's name 4 for platform 3 is", "tables: Regular's name 5 for platform 3 is \"Version 2.011\", where the build intends \"Version 2.010\"",
        "tables: Regular's name 6 for platform 3 is \"LargeFixtureSansSenior-Regular\"",
        "tables: Regular's name 8 for", "tables: Regular's name 9 for", "tables: Regular's name 10 for", "tables: Regular's name 11 for", "tables: Regular's name 13 for", "tables: Regular's name 14 for", "tables: Regular's name 19 for platform 3 is",
        "tables: Regular's CFF name is Some(\"LargeFixtureSansSenior-Regular\")", "tables: Regular's CFF FullName is", "tables: Regular's CFF FamilyName is",
    ]),
    ("units-per-em", Sources(|c| edit(&mut c.metadata, "units_per_em: 550", "units_per_em: 1000")),
        &["tables: Regular's head unitsPerEm is 1000, where the build intends 550", "tables: Regular's CFF FontMatrix is left out, which scales by 1/1000, where the font has 550 units per em"]),
    // The other tables.
    ("tables-left-out", Bytes(|regular, _| for tag in [b"head", b"name", b"post", b"gasp"] { regular.remove(tag).expect("the table"); }),
        &["tables: Regular holds no head table, which every font of the build does", "tables: Regular holds no name table", "tables: Regular holds no post table", "tables: Regular holds no gasp table"]),
    ("head", Bytes(|regular, _| for (at, value) in [(0, 2), (2, 1), (12, 0), (16, 0x8001), (18, 551), (36, -1), (38, -2), (40, 1), (42, 2), (44, 0x80)] { put(regular, b"head", at, value) }),
        &["head majorVersion is 2, where the build intends 1", "head minorVersion is 1, where the build intends 0", "head magicNumber is 15605, where the build intends 1594834165", "head flags is 32769, where the build intends 3", "head unitsPerEm is 551, where", "head xMin is -1, where the build intends -75", "head yMin is -2, where the build intends -150", "head xMax is 1, where the build intends 250", "head yMax is 2, where the build intends 350", "Regular's head macStyle is 128, where the build intends 0"]),
    ("hhea", Bytes(|regular, _| for (at, value) in [(4, 0), (6, 0), (8, 90), (10, 0), (12, 7), (14, 8), (16, 9), (18, 0), (20, 1), (22, 3), (30, 1), (32, 1)] { put(regular, b"hhea", at, value) }),
        &["hhea ascender is 0, where the build intends 500", "hhea descender is 0, where", "hhea lineGap is 90, where the build intends 0", "hhea advanceWidthMax is 0, where the build intends 350", "hhea minLeftSideBearing is 7, where the build intends 0", "hhea minRightSideBearing is 8, where", "hhea xMaxExtent is 9, where the build intends 250", "hhea caretSlopeRise is 0, where the build intends 1", "hhea caretSlopeRun is 1, where", "hhea caretOffset is 3, where", "hhea reserved is 1, where the build intends 0", "hhea metricDataFormat is 1, where"]),
    ("os2", Bytes(|regular, _| for (at, value) in [(0, 3), (2, 1), (4, 700), (6, 3), (8, 2), (26, 0), (28, 150), (62, 0x8020), (64, 9), (66, 9), (68, 1), (70, 1), (72, 1), (74, 1), (76, 0), (86, 1), (88, 1), (90, 1), (92, 1), (94, 0)] { put(regular, b"OS/2", at, value) }),
        &["OS/2 version is 3, where the build intends 4", "OS/2 xAvgCharWidth is 1, where", "OS/2 usWeightClass is 700, where the build intends 400", "OS/2 usWidthClass is 3, where the build intends 5", "OS/2 fsType is 2, where the build intends 0", "OS/2 yStrikeoutSize is 0, where the build intends 50", "OS/2 yStrikeoutPosition is 150, where the build intends 200", "OS/2 fsSelection is 32800, where the build intends 192", "OS/2 usFirstCharIndex is 9, where the build intends 32", "OS/2 usLastCharIndex is 9, where the build intends 65535", "OS/2 sTypoAscender is 1, where", "OS/2 sTypoDescender is 1, where", "OS/2 sTypoLineGap is 1, where the build intends 0", "OS/2 usWinAscent is 1, where", "OS/2 usWinDescent is 0, where the build intends 150", "OS/2 sxHeight is 1, where", "OS/2 sCapHeight is 1, where", "OS/2 usDefaultChar is 1, where the build intends 0", "OS/2 usBreakChar is 1, where the build intends 32", "OS/2 usMaxContext is 0, where the build intends 2"]),
    ("post", Bytes(|regular, _| for (at, value) in [(0, 2), (4, 12), (8, 5), (10, 6), (14, 1)] { put(regular, b"post", at, value) }),
        &["post version is 131072, where the build intends 196608", "post italicAngle is 786432, where the build intends 0", "post underlinePosition is 5, where the build intends -100", "post underlineThickness is 6, where the build intends 50", "post isFixedPitch is 1, where the build intends 0"]),
    ("gasp", Bytes(|regular, _| put(regular, b"gasp", 6, 2)),
        &["tables: Regular's gasp is [00, 00, 00, 01, FF, FF, 00, 02], where the build intends one range"]),
    ("bold-named-regular", Bytes(|regular, bold| for tag in [b"name", b"OS/2", b"head"] { bold.insert(*tag, regular[tag].clone()); }),
        &["tables: Bold's name 2 for platform 3 is \"Regular\", where the build intends \"Bold\"", "tables: Bold's OS/2 fsSelection is 192, where the build intends 160", "tables: Bold's head macStyle is 0, where the build intends 1", "tables: Bold's head xMax is 250, where the build intends 275"]),
    ("name-left-out", Bytes(|regular, _| { let count = u16::from_be_bytes(regular[b"name"][2..4].try_into().unwrap()); put(regular, b"name", 2, i32::from(count) - 1) }),
        &["tables: Regular holds no name 19 for platform 3, where the build intends"]),
    ("name-of-another-language", Bytes(|regular, _| put(regular, b"name", 6 + 12 * name_record(regular, 3, 1) + 4, 0x809)),
        &["tables: Regular holds name 1 for platform 3 in the encoding 1 and the language 2057, \"Small Fixture Sans Senior\", which the build does not write", "tables: Regular holds no name 1 for platform 3, where"]),
    ("cmap-without-its-windows-records", Bytes(|regular, bold| for tables in [regular, bold] { put(tables, b"cmap", 2, 3) }),
        &["tables: Regular's cmap holds the (platform, encoding, format) records [(0, 3, 4), (0, 4, 12), (0, 5, 14)], where the build intends [(0, 3, 4), (0, 4, 12), (0, 5, 14), (3, 1, 4), (3, 10, 12)]"]),
    // The CFF.
    ("cff-without-its-matrix", Bytes(|regular, _| unsay(regular, 7)),
        &["tables: Regular's CFF FontMatrix is left out, which scales by 1/1000, where the font has 550 units per em"]),
    ("cff-of-another-matrix", Bytes(|_, bold| swap_all(bold, &[0x1E, 0x18], &[0x1E, 0x19])),
        &["tables: Bold's CFF FontMatrix is ["]),
    ("cff-of-another-box", Bytes(|regular, _| { let cff = regular.get_mut(b"CFF ").unwrap(); let range = top_dict(cff); let at = range.clone().find(|at| cff[*at..].starts_with(&[247, 142, 247, 242, 5])).expect("250 350 FontBBox"); cff[at + 1] += 1 }),
        &["tables: Regular's CFF FontBBox is Some([-75.0, -150.0, 251.0, 350.0]), where its glyphs' ink fills Some([-75.0, -150.0, 250.0, 350.0])"]),
    ("cff-of-another-width", Bytes(|regular, _| { let at = charstring(regular, "qsPea"); regular.get_mut(b"CFF ").unwrap()[at + 1] += 1 }),
        &["tables: Regular's charstrings give 1 glyph(s) another advance than hmtx, such as qsPea (201 for 200)"]),
];

/// The index of the name record of `platform` and `id`.
fn name_record(tables: &Tables, platform: u16, id: u16) -> usize {
    let word = |at: usize| u16::from_be_bytes(tables[b"name"][at..at + 2].try_into().unwrap());
    (0..usize::from(word(2)))
        .find(|index| (word(6 + 12 * index), word(6 + 12 * index + 6)) == (platform, id))
        .expect("the record")
}

/// Replaces every place `from` stands in the CFF's top DICT by `to`.
fn swap_all(tables: &mut Tables, from: &[u8], to: &[u8]) {
    let cff = tables.get_mut(b"CFF ").expect("the table");
    let mut replaced = 0;
    for at in top_dict(cff) {
        if cff[at..].starts_with(from) {
            cff[at..at + to.len()].copy_from_slice(to);
            replaced += 1;
        }
    }
    assert!(replaced > 0, "{from:02X?}");
}

/// Trades the glyphs the two dotless letters' substitutions give: `i` becomes `dotlessj`, and `j` `dotlessi`.
fn trade_dotless(tables: &mut Tables) {
    use read_fonts::tables::gsub::{SingleSubst, SubstitutionSubtables};

    let gsub = tables[b"GSUB"].clone();
    let table = read_fonts::FontRead::read(read_fonts::FontData::new(&gsub)).expect("a GSUB");
    let table: read_fonts::tables::gsub::Gsub = table;
    // Each lookup of one letter: where its subtable holds the dotless one, the letter when that is held as a difference from it (format 1), and the dotless letter.
    let mut places: Vec<(usize, u16, u16)> = Vec::new();
    for lookup in table.lookup_list().expect("lookups").lookups().iter() {
        if let Ok(SubstitutionSubtables::Single(subtables)) = lookup.expect("a lookup").subtables()
        {
            for subtable in subtables.iter() {
                let subtable = subtable.expect("a subtable");
                let (data, at, letters) = match &subtable {
                    SingleSubst::Format1(table) => (table.offset_data(), 4, Some(table.coverage())),
                    SingleSubst::Format2(table) => (table.offset_data(), 6, None),
                    _ => panic!("a substitution of a format the compile does not write"),
                };
                let from = letters.map_or(0, |letters| {
                    let letters = letters.expect("a coverage");
                    letters.iter().next().expect("a letter").to_u32() as u16
                });
                let at = data.as_bytes().as_ptr() as usize - gsub.as_ptr() as usize + at;
                let held = u16::from_be_bytes(gsub[at..at + 2].try_into().unwrap());
                places.push((at, from, held.wrapping_add(from)));
            }
        }
    }
    let [(one, from_one, first), (two, from_two, second)] = places[..] else {
        panic!("{} substitutions of one letter", places.len());
    };
    put(
        tables,
        b"GSUB",
        one,
        i32::from(second.wrapping_sub(from_one)),
    );
    put(
        tables,
        b"GSUB",
        two,
        i32::from(first.wrapping_sub(from_two)),
    );
}

/// The fonts the compile writes from the checkout hold everything its sources say of them, and the checks reach every glyph, the kerned pairs, the two letters `ccmp` takes the dot from and the pairs `mark` attaches.
#[test]
fn the_right_fonts_hold_what_their_sources_say() {
    let root = scratch("readback-sources", "right-fonts");
    let fonts = compile(&Checkout::right(), "", &root);
    let (checked, lines) = read_back(&fonts, &Checkout::right(), &root);
    assert_eq!(lines, [""; 0]);
    // The glyphs are the 14 of the glyph files, the two runes, `.notdef` and `uni200C`. `f` is kerned before three letters, and the 16 others before `j`, since `.notdef` is no record a rule could reach. The two top marks attach to five letters and the mark below to one.
    assert_eq!(checked["ink"], 18);
    assert_eq!(
        checked["latin"],
        json!({"kern_pairs": 19, "ccmp_letters": 2, "mark_attachments": 11})
    );
    assert_eq!(
        checked["table_values"]["regular"],
        checked["table_values"]["bold"]
    );
}

/// A Latin kern rule of each selector, and two of a pair of selectors of which one stands over the other, kern the pairs the module docs of `latin.rs` give, as the font does.
#[test]
fn every_selector_of_a_kern_rule_holds() {
    let mut checkout = Checkout::right();
    edit(&mut checkout.letters, ", kerning: [all-before-j]", "");
    checkout.letters.push_str("  a.sc.prop: {bitmap: [\"##\"]}\n  f.sc.prop: {bitmap: [\"#\"]}\n  f.sc.alt.prop: {bitmap: [\"#\"]}\n");
    let mut pairs = Vec::new();
    for (name, selectors) in [
        ("lists", "left: [a, f], right: [f, i]"),
        ("families", "left_family: [f], right_family: [a, f]"),
        ("stances", "left_stance: [f], right_stance: [a]"),
        ("group", "left: [i], right_group: sc, except_right: [a]"),
        (
            "family-over-stance",
            "left_family: [a], left_stance: [f], left: [i], right_family: [f], right_stance: [a], right: [i]",
        ),
        (
            "excepted",
            "except_left: [a, qsPea], right_family: [a, f], except_right: [f.sc]",
        ),
    ] {
        checkout.kerning = format!("kerning:\n  {name}: {{{selectors}, value: 3}}\n");
        let root = scratch("readback-sources", name);
        let fonts = compile(&checkout, "", &root);
        let (checked, lines) = read_back(&fonts, &checkout, &root);
        assert_eq!(lines, [""; 0], "{name}");
        pairs.push(checked["latin"]["kern_pairs"].as_u64().expect("a count"));
    }
    // `f` and `a` each reach their small capital too, and `f` its alternate. The last rule's left is the 20 glyphs with a record but `a`, `a.sc` and `qsPea`, and its right `a`, `a.sc` and `f`.
    assert_eq!(pairs, [4, 15, 6, 2, 6, 51]);
}

/// A Latin kern rule that kerns a rune, or `space`, before `space` respaces Quikscript text, and read-back says so in words that name the pair and the way out, though the font does what the rule says; one of a Latin letter before `space` passes.
#[test]
fn a_latin_kern_rule_that_respaces_quikscript_text_diverges() {
    for (name, selectors, pair) in [
        ("letter-space", "left: [f]", None),
        ("space-space", "left: [f, space]", Some("space|space")),
        ("runes-space", "except_left: [space]", Some("qsPea|space")),
    ] {
        let mut checkout = Checkout::right();
        edit(&mut checkout.letters, ", kerning: [all-before-j]", "");
        checkout.kerning = format!("kerning:\n  r: {{{selectors}, right: [space], value: 1}}\n");
        let root = scratch("readback-sources", name);
        let fonts = compile(&checkout, "", &root);
        let report = report(&fonts, &checkout, &root);
        assert_eq!(report["checked"]["intent_divergences"], 0, "{name}");
        let foreign: Vec<&str> = report["divergences"]
            .as_array()
            .expect("a list")
            .iter()
            .filter_map(Value::as_str)
            .filter(|line| line.contains("kerns rune-owned pairs"))
            .collect();
        match (pair, &foreign[..]) {
            (None, []) => {}
            (Some(pair), [line]) => assert!(
                line.contains(&format!("such as {pair}, "))
                    && line.contains(
                        "leave one of them out of the rule (`except_left` and `except_right` do)"
                    ),
                "{name}: {line}"
            ),
            _ => panic!("{name}: {foreign:#?}"),
        }
    }
}

/// Metadata that leaves out a field the tables are written from is a divergence of its own, since nothing then says what the field's tables should hold.
#[test]
fn metadata_that_leaves_a_field_out_diverges() {
    let root = scratch("readback-sources", "metadata-left-out");
    let fonts = compile(&Checkout::right(), "", &root);
    let mut right = Checkout::right();
    edit(
        &mut right.metadata,
        "  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n",
        "",
    );
    let (_, lines) = read_back(&fonts, &right, &root);
    assert_eq!(
        lines,
        [
            "tables: the metadata gives no cap_height, x_height, strikeout_position, which the font's tables are written from"
        ]
    );
}

/// Each wrong font diverges on what is wrong with it.
#[test]
fn each_wrong_font_diverges() {
    let root = scratch("readback-sources", "wrong-fonts");
    let right = compile(&Checkout::right(), "", &root.join("right-fonts"));
    let mut failed = Vec::new();
    for (name, wrong, expected) in WRONG {
        let own = root.join(name);
        let fonts = match wrong {
            Sources(edit) => {
                let mut checkout = Checkout::right();
                edit(&mut checkout);
                compile(&checkout, "", &own)
            }
            Features(text) => compile(&Checkout::right(), text, &own),
            Bytes(edit) => {
                let [mut regular, mut bold] = [tables(&right[0]), tables(&right[1])];
                edit(&mut regular, &mut bold);
                [font(regular), font(bold)]
            }
        };
        std::fs::create_dir_all(&own).expect("makeable");
        let (_, lines) = read_back(&fonts, &Checkout::right(), &own);
        for part in *expected {
            if !lines.iter().any(|line| line.contains(part)) {
                failed.push(format!("{name}: no line holds {part:?} of {lines:#?}"));
            }
        }
    }
    assert!(failed.is_empty(), "{}", failed.join("\n"));
}
