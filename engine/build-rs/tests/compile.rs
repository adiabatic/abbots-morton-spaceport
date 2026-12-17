//! `ams-build compile` through its command line: the fonts it writes for each case of `tests/fixtures/compile/cases.json`, byte for byte its goldens under `tests/golden/compile/`, the same bytes again on a second run, which leaves the files in place; each font read back through read-fonts against what fontTools reads in the fontTools build of the same inputs (`<case>.json` beside the goldens), with the intended differences held as intended; and the command lines and requests it refuses ([`compile`'s module docs](../src/compile.rs) specify them).
//!
//! `tests/fixtures/make_compile_fixtures.py` writes the cases, the goldens and the fontTools build's readings, and describes the cases; it holds the crate's fonts to the fontTools build through the parity harness (`engine/tools/compile_parity.py`) as it writes them, and `engine/test_compile_parity.py` holds the checked-in files to what it writes. A change that means to move a font's bytes writes them again with that writer.

mod support;

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use read_fonts::model::Error;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::ps::cff::dict::{self, Entry};
use read_fonts::ps::charstring::{CharstringContext, CharstringKind, CommandSink, evaluate};
use read_fonts::tables::cmap::{CmapSubtable, MapVariant};
use read_fonts::types::{Fixed, GlyphId, Tag};
use read_fonts::{FontRef, TableProvider};
use serde_json::{Value, json};
use support::{manifest, read, scratch};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STYLES: [&str; 2] = ["Regular", "Bold"];

fn cases() -> BTreeMap<String, Value> {
    serde_json::from_str(&read(&manifest("tests/fixtures/compile/cases.json")))
        .expect("the cases are JSON")
}

/// Runs the binary in the crate's directory, where the requests' relative paths resolve.
fn compile(arguments: &[&str]) -> Output {
    Command::new(BUILD)
        .current_dir(manifest(""))
        .args(arguments)
        .output()
        .expect("the binary runs")
}

/// A case's request with its fonts written under `target/test-scratch/compile/<directory>/`, written beside them; the request's path and its fonts' paths.
fn staged(case: &Value, directory: &str) -> (PathBuf, BTreeMap<&'static str, PathBuf>) {
    let out = scratch("compile", directory);
    let mut request = case.clone();
    let fonts: BTreeMap<&'static str, PathBuf> = STYLES
        .iter()
        .map(|style| (*style, out.join(format!("{style}.otf"))))
        .collect();
    request["outputs"] = json!({
        "regular": fonts["Regular"].to_str().expect("a UTF-8 path"),
        "bold": fonts["Bold"].to_str().expect("a UTF-8 path"),
    });
    let path = out.join("request.json");
    std::fs::write(&path, request.to_string()).expect("the request is writable");
    (path, fonts)
}

fn run_ok(request: &Path) -> Value {
    let output = compile(&["compile", request.to_str().expect("a UTF-8 path")]);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    let text = String::from_utf8(output.stdout).expect("UTF-8");
    assert!(
        text.ends_with('\n') && text.matches('\n').count() == 1,
        "{text}"
    );
    serde_json::from_str(&text).expect("the answer is JSON")
}

#[test]
fn each_case_writes_its_golden_fonts_and_the_same_bytes_again() {
    for (name, case) in cases() {
        let (request, fonts) = staged(&case, &name);
        let answer = run_ok(&request);
        assert_eq!(answer["format"], "ams-compile/1");
        let written = answer["fonts"].as_array().expect("a list");
        assert_eq!(written.len(), 2, "{name}");
        for (entry, style) in written.iter().zip(STYLES) {
            assert_eq!(entry["style"], style);
            let bytes = std::fs::read(&fonts[style]).expect("the font is written");
            let golden = std::fs::read(manifest(&format!(
                "tests/golden/compile/{name}-{style}.otf"
            )))
            .expect("the golden is readable");
            assert!(
                bytes == golden,
                "{name} {style}: the font differs from its golden"
            );
            assert_eq!(entry["bytes"], bytes.len());
            assert_eq!(entry["path"], fonts[style].to_str().expect("UTF-8"));
        }
        let modified: Vec<_> = STYLES
            .iter()
            .map(|style| {
                std::fs::metadata(&fonts[*style])
                    .and_then(|meta| meta.modified())
                    .expect("a time")
            })
            .collect();
        std::thread::sleep(std::time::Duration::from_millis(20));
        let again = run_ok(&request);
        assert_eq!(again, answer, "{name}");
        for (style, before) in STYLES.iter().zip(modified) {
            let after = std::fs::metadata(&fonts[*style])
                .and_then(|meta| meta.modified())
                .expect("a time");
            assert_eq!(
                after, before,
                "{name} {style}: a font holding the same bytes is left in place"
            );
        }
    }
}

/// The CFF table's glyph order and each glyph's contours, as read-fonts reads the charset and draws the charstrings.
struct Outlines {
    names: Vec<String>,
    contours: Vec<Vec<Vec<(i32, i32)>>>,
    font_name: String,
    full_name: String,
    family_name: String,
    bbox: [i32; 4],
}

struct Bare;

impl CharstringContext for Bare {
    fn kind(&self) -> CharstringKind {
        CharstringKind::Type2
    }

    fn seac_components(&self, _: i32, _: i32) -> Result<[&[u8]; 2], Error> {
        Err(Error::InvalidOperation)
    }

    fn global_subr(&self, _: i32) -> Result<&[u8], Error> {
        Err(Error::MissingResource)
    }

    fn subr(&self, _: i32) -> Result<&[u8], Error> {
        Err(Error::MissingResource)
    }
}

#[derive(Default)]
struct Contours(Vec<Vec<(i32, i32)>>);

fn whole(value: Fixed) -> i32 {
    assert_eq!(value.to_bits() & 0xFFFF, 0, "a point off the unit grid");
    value.to_bits() >> 16
}

impl CommandSink for Contours {
    fn move_to(&mut self, x: Fixed, y: Fixed) {
        self.0.push(vec![(whole(x), whole(y))]);
    }

    fn line_to(&mut self, x: Fixed, y: Fixed) {
        self.0
            .last_mut()
            .expect("a line after a move")
            .push((whole(x), whole(y)));
    }

    fn curve_to(&mut self, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed) {
        panic!("the compile draws no curve");
    }

    fn close(&mut self) {}
}

fn outlines(data: &[u8]) -> Outlines {
    let table = <read_fonts::tables::cff::Cff as read_fonts::FontRead>::read(
        read_fonts::FontData::new(data),
    )
    .expect("CFF reads");
    let font_name =
        String::from_utf8(table.names().get(0).expect("a name").to_vec()).expect("ASCII");
    let font = CffFontRef::new_cff(data, 0, None).expect("the CFF font reads");
    let string =
        |sid| String::from_utf8(font.string(sid).expect("a string").to_vec()).expect("ASCII");
    let (mut full_name, mut family_name, mut bbox) = (String::new(), String::new(), [0; 4]);
    for entry in dict::entries(table.top_dicts().get(0).expect("a top DICT"), None) {
        match entry.expect("the top DICT reads") {
            Entry::FullName(sid) => full_name = string(sid),
            Entry::FamilyName(sid) => family_name = string(sid),
            Entry::FontBbox(values) => bbox = values.map(whole),
            _ => {}
        }
    }
    let names: Vec<String> = font
        .charset()
        .expect("a charset")
        .iter()
        .map(|(_, sid)| string(sid))
        .collect();
    let contours = (0..names.len())
        .map(|gid| {
            let mut sink = Contours::default();
            evaluate(
                &Bare,
                None,
                font.charstrings().get(gid).expect("a charstring"),
                &mut sink,
            )
            .expect("the charstring draws");
            sink.0
        })
        .collect();
    Outlines {
        names,
        contours,
        font_name,
        full_name,
        family_name,
        bbox,
    }
}

fn int(value: &Value) -> i64 {
    value.as_i64().expect("an integer")
}

/// Every font of every case, read through read-fonts, holds what fontTools reads in the fontTools build of the same inputs, but where the compiler intends otherwise: `OS/2` version 4 and `fsSelection` bit 7, and no (0, 4) name record of name ID 19.
#[test]
fn each_font_reads_through_read_fonts_as_fonttools_reads_the_fonttools_build() {
    for name in cases().keys() {
        let expected: Value = serde_json::from_str(&read(&manifest(&format!(
            "tests/golden/compile/{name}.json"
        ))))
        .expect("JSON");
        for style in STYLES {
            let what = format!("{name} {style}");
            let want = &expected[style];
            let data = std::fs::read(manifest(&format!(
                "tests/golden/compile/{name}-{style}.otf"
            )))
            .expect("the golden is readable");
            let font = FontRef::new(&data).expect("the font reads");
            let cff = outlines(
                font.table_data(Tag::new(b"CFF "))
                    .expect("a CFF table")
                    .as_bytes(),
            );
            let order: Vec<String> = want["glyph_order"]
                .as_array()
                .expect("a list")
                .iter()
                .map(|glyph| glyph.as_str().expect("a name").to_owned())
                .collect();
            assert_eq!(cff.names, order, "{what}");
            let hmtx = font.hmtx().expect("hmtx");
            for (gid, glyph) in order.iter().enumerate() {
                let id = GlyphId::new(gid as u32);
                let held = &want["glyphs"][glyph];
                assert_eq!(
                    i64::from(hmtx.advance(id).expect("an advance")),
                    int(&held["advance"]),
                    "{what} {glyph}"
                );
                assert_eq!(
                    i64::from(hmtx.side_bearing(id).expect("a bearing")),
                    int(&held["lsb"]),
                    "{what} {glyph}"
                );
                let contours: Vec<Vec<(i32, i32)>> =
                    serde_json::from_value(held["contours"].clone()).expect("contours");
                assert_eq!(cff.contours[gid], contours, "{what} {glyph}");
            }
            let cmap = font.cmap().expect("cmap");
            let mut mapped: BTreeMap<u32, u32> = BTreeMap::new();
            let mut records = BTreeSet::new();
            let mut variants = None;
            for record in cmap.encoding_records() {
                records.insert((record.platform_id() as u16, record.encoding_id()));
                let subtable = record.subtable(cmap.offset_data()).expect("a subtable");
                if let CmapSubtable::Format14(table) = subtable {
                    variants = Some(table);
                    continue;
                }
                for (code, gid) in subtable.iter().filter(|(_, gid)| gid.to_u32() != 0) {
                    if let Some(earlier) = mapped.insert(code, gid.to_u32()) {
                        assert_eq!(
                            earlier,
                            gid.to_u32(),
                            "{what}: the subtables agree on U+{code:04X}"
                        );
                    }
                }
            }
            let held: BTreeMap<u32, u32> = want["cmap"]
                .as_object()
                .expect("a mapping")
                .iter()
                .map(|(code, glyph)| {
                    let gid = order
                        .iter()
                        .position(|name| name == glyph.as_str().expect("a name"))
                        .expect("a glyph");
                    (u32::from_str_radix(code, 16).expect("hex"), gid as u32)
                })
                .collect();
            assert_eq!(mapped, held, "{what}");
            let past_bmp = held.keys().any(|code| *code > 0xFFFF);
            let mut expected_records = BTreeSet::from([(0, 3), (3, 1)]);
            if past_bmp {
                expected_records.extend([(0, 4), (3, 10)]);
            }
            if !want["uvs"].as_array().expect("a list").is_empty() {
                expected_records.insert((0, 5));
            }
            assert_eq!(records, expected_records, "{what}");
            for sequence in want["uvs"].as_array().expect("a list") {
                let glyph = order
                    .iter()
                    .position(|name| name == sequence[2].as_str().expect("a name"))
                    .expect("a glyph");
                assert_eq!(
                    variants
                        .as_ref()
                        .expect("a format-14 subtable")
                        .map_variant(int(&sequence[1]) as u32, int(&sequence[0]) as u32),
                    Some(MapVariant::Variant(GlyphId::new(glyph as u32))),
                    "{what}"
                );
            }

            let name_table = font.name().expect("name");
            let mut names: Vec<Value> = name_table
                .name_record()
                .iter()
                .map(|record| {
                    let string: String = record
                        .string(name_table.string_data())
                        .expect("a string")
                        .chars()
                        .collect();
                    json!([
                        record.platform_id(),
                        record.encoding_id(),
                        record.language_id(),
                        record.name_id().to_u16(),
                        string
                    ])
                })
                .collect();
            names.sort_by_key(Value::to_string);
            let mut held_names: Vec<Value> = want["names"]
                .as_array()
                .expect("a list")
                .iter()
                .filter(|record| {
                    record.as_array().expect("a record")[..4]
                        != [json!(0), json!(4), json!(0), json!(19)]
                })
                .cloned()
                .collect();
            held_names.sort_by_key(Value::to_string);
            assert_eq!(names, held_names, "{what}");
            assert!(font.table_data(Tag::new(b"ltag")).is_none(), "{what}");

            let head = font.head().expect("head");
            let held = &want["head"];
            assert_eq!(i64::from(head.units_per_em()), int(&held["unitsPerEm"]));
            assert_eq!(
                [head.x_min(), head.y_min(), head.x_max(), head.y_max()].map(i64::from),
                ["xMin", "yMin", "xMax", "yMax"].map(|key| int(&held[key])),
                "{what}"
            );
            assert_eq!(
                i64::from(head.mac_style().bits()),
                int(&held["macStyle"]),
                "{what}"
            );
            assert_eq!(
                i64::from(head.flags().bits()),
                int(&held["flags"]),
                "{what}"
            );
            assert_eq!(
                i64::from(head.lowest_rec_ppem()),
                int(&held["lowestRecPPEM"]),
                "{what}"
            );
            assert_eq!(
                i64::from(head.font_revision().to_bits()),
                int(&held["fontRevision"]),
                "{what}"
            );
            assert_eq!(
                cff.bbox.map(i64::from),
                ["xMin", "yMin", "xMax", "yMax"].map(|key| int(&held[key])),
                "{what}"
            );

            let hhea = font.hhea().expect("hhea");
            let held = &want["hhea"];
            assert_eq!(
                [
                    i64::from(hhea.ascender().to_i16()),
                    i64::from(hhea.descender().to_i16()),
                    i64::from(hhea.line_gap().to_i16()),
                    i64::from(hhea.advance_width_max().to_u16()),
                    i64::from(hhea.min_left_side_bearing().to_i16()),
                    i64::from(hhea.min_right_side_bearing().to_i16()),
                    i64::from(hhea.x_max_extent().to_i16()),
                    i64::from(hhea.number_of_h_metrics()),
                ],
                [
                    "ascent",
                    "descent",
                    "lineGap",
                    "advanceWidthMax",
                    "minLeftSideBearing",
                    "minRightSideBearing",
                    "xMaxExtent",
                    "numberOfHMetrics"
                ]
                .map(|key| int(&held[key])),
                "{what}"
            );

            let os2 = font.os2().expect("OS/2");
            let held = &want["os2"];
            assert_eq!(
                int(&held["version"]),
                3,
                "{what}: the fontTools build writes version 3"
            );
            assert_eq!(os2.version(), 4, "{what}");
            assert_eq!(
                i64::from(os2.fs_selection().bits()),
                int(&held["fsSelection"]) | 0x80,
                "{what}"
            );
            let fields = [
                ("xAvgCharWidth", i64::from(os2.x_avg_char_width())),
                ("usWeightClass", i64::from(os2.us_weight_class())),
                ("fsType", i64::from(os2.fs_type())),
                ("ulUnicodeRange1", i64::from(os2.ul_unicode_range_1())),
                ("ulUnicodeRange2", i64::from(os2.ul_unicode_range_2())),
                ("ulUnicodeRange3", i64::from(os2.ul_unicode_range_3())),
                ("ulUnicodeRange4", i64::from(os2.ul_unicode_range_4())),
                ("usFirstCharIndex", i64::from(os2.us_first_char_index())),
                ("usLastCharIndex", i64::from(os2.us_last_char_index())),
                ("sTypoAscender", i64::from(os2.s_typo_ascender())),
                ("sTypoDescender", i64::from(os2.s_typo_descender())),
                ("sTypoLineGap", i64::from(os2.s_typo_line_gap())),
                ("usWinAscent", i64::from(os2.us_win_ascent())),
                ("usWinDescent", i64::from(os2.us_win_descent())),
                (
                    "sxHeight",
                    i64::from(os2.sx_height().expect("version 2 on")),
                ),
                (
                    "sCapHeight",
                    i64::from(os2.s_cap_height().expect("version 2 on")),
                ),
                (
                    "usDefaultChar",
                    i64::from(os2.us_default_char().expect("version 2 on")),
                ),
                (
                    "usBreakChar",
                    i64::from(os2.us_break_char().expect("version 2 on")),
                ),
                (
                    "usMaxContext",
                    i64::from(os2.us_max_context().expect("version 2 on")),
                ),
            ];
            for (key, value) in fields {
                assert_eq!(value, int(&held[key]), "{what} OS/2 {key}");
            }
            let post = font.post().expect("post");
            assert_eq!(
                i64::from(post.is_fixed_pitch()),
                int(&want["post"]["isFixedPitch"])
            );
            assert_eq!(
                i64::from(post.underline_position().to_i16()),
                int(&want["post"]["underlinePosition"])
            );
            assert_eq!(
                i64::from(post.underline_thickness().to_i16()),
                int(&want["post"]["underlineThickness"])
            );

            let held = &want["cff"];
            assert_eq!(
                cff.font_name,
                held["font_name"].as_str().expect("a name"),
                "{what}"
            );
            assert_eq!(
                cff.full_name,
                held["full_name"].as_str().expect("a name"),
                "{what}"
            );
            assert_eq!(
                cff.family_name,
                held["family_name"].as_str().expect("a name"),
                "{what}"
            );
        }
    }
}

fn refused(request: &Value, directory: &str) -> String {
    let out = scratch("compile", directory);
    let path = out.join("request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8")]);
    assert_eq!(
        output.status.code(),
        Some(1),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stdout.is_empty());
    let message = String::from_utf8(output.stderr).expect("UTF-8");
    assert!(
        message.starts_with("ams-build: ")
            && message.ends_with('\n')
            && message.matches('\n').count() == 1,
        "{message}"
    );
    assert!(
        std::fs::read_dir(&out).expect("a directory").count() == 1,
        "{directory}: nothing but the request is written"
    );
    message
}

/// A request a font cannot be made from exits 1 with one line and writes nothing.
#[test]
fn what_no_font_is_made_from_is_refused() {
    let cases = cases();
    let full = &cases["full"];
    let mut request = full.clone();
    request["outputs"] =
        json!({"regular": "target/test-scratch/compile/refused-out/R.otf", "bold": null});
    let message = refused(
        &json!({"format": "ams-compile-request/1"}),
        "refused-fields",
    );
    assert!(message.contains("holds the fields"), "{message}");
    let mut missing = request.clone();
    missing["glyph_files"][0] = json!("tests/fixtures/compile/glyph_data/gone.yaml");
    assert!(refused(&missing, "refused-file").contains("gone.yaml"));
    let mut row = request.clone();
    row["glyphs"][0]["bitmap"] = json!(["#  ", "#  ", "#  ", "###", "  #"]);
    assert!(refused(&row, "refused-rows").contains("Glyph 'qsPea' has 5 rows, expected 6 or 9"));
    let mut selected = request.clone();
    selected["variation_sequences"] = json!([[65025, [[58962, "qsGone"]]]]);
    assert!(refused(&selected, "refused-selector").contains("qsGone"));
    let mut layout = request.clone();
    layout["layout"] = json!({"copy": "tests/fixtures/compile/postscript_glyph_names.yaml"});
    assert!(refused(&layout, "refused-layout").contains("postscript_glyph_names.yaml"));
}

#[test]
fn a_malformed_command_line_is_a_usage_mistake() {
    for arguments in [
        &["compile"][..],
        &["compile", "a.json", "b.json"],
        &["compile", "a.json", "--bogus"],
    ] {
        let output = compile(arguments);
        assert_eq!(output.status.code(), Some(2), "{arguments:?}");
        assert!(output.stdout.is_empty());
        assert!(
            String::from_utf8_lossy(&output.stderr)
                .contains("ams-build compile <request> [--timings]")
        );
    }
    let output = compile(&["compile", "a.json", "--bogus"]);
    assert!(
        String::from_utf8_lossy(&output.stderr).starts_with("ams-build: unknown flag --bogus\n")
    );
}
