//! `ams-build compile` through its command line: the fonts it writes for each case of `tests/fixtures/compile/cases.json`, and the feature file of a case that compiles its layout, byte for byte its goldens under `tests/golden/compile/`, the same bytes again on a second run, which leaves the files in place; each font read back through read-fonts against what fontTools reads in the fontTools build of the same inputs (`<case>.json` beside the goldens), the layout's registrations among it, with the intended differences held as intended; the command lines, requests and feature files it refuses ([`compile`'s module docs](../src/compile.rs) specify them); and the kern request over the `senior` and `senior-kern` goldens, which must write the other case's golden fonts ([`kern_compile`'s module docs](../src/kern_compile.rs)).
//!
//! The readings in `<case>.json` are what fontTools read in a fontTools build of each case's inputs, which every golden font matches but for the intended differences. The cases (`cases.json` and the feature files under `tests/fixtures/compile/features/`) are hand-kept, and the golden fonts and feature files are the crate's own. After a change that means to move them, rewrite them from the crate's output with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/build-rs/Cargo.toml --test compile
//! ```
//!
//! and read the difference before keeping them; a change that moves what a font holds also changes its reading in `<case>.json` by hand, which the readings test holds the golden font to.

mod support;

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use read_fonts::model::Error;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::ps::cff::dict::{self, Entry};
use read_fonts::ps::charstring::{CharstringContext, CharstringKind, CommandSink, evaluate};
use read_fonts::tables::cmap::{CmapSubtable, MapVariant};
use read_fonts::tables::layout::FeatureParams;
use read_fonts::types::{Fixed, GlyphId, Tag};
use read_fonts::{FontRef, TableProvider};
use serde_json::{Value, json};
use support::{manifest, read, scratch};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const STYLES: [&str; 2] = ["Regular", "Bold"];

fn cases() -> BTreeMap<String, Value> {
    let cases: BTreeMap<String, Value> =
        serde_json::from_str(&read(&manifest("tests/fixtures/compile/cases.json")))
            .expect("the cases are JSON");
    assert!(!cases.is_empty(), "the tests that walk the cases have some");
    cases
}

/// Runs the binary in the crate's directory, where the requests' relative paths resolve.
fn compile(arguments: &[&str]) -> Output {
    Command::new(BUILD)
        .current_dir(manifest(""))
        .args(arguments)
        .output()
        .expect("the binary runs")
}

/// A case's request with its fonts, and the feature file of a layout it compiles, written under `target/test-scratch/compile/<directory>/`, written beside them; the request's path, its fonts' paths and its feature file's.
fn staged(
    case: &Value,
    directory: &str,
) -> (PathBuf, BTreeMap<&'static str, PathBuf>, Option<PathBuf>) {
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
    let fea = request["layout"]["compile"]["fea"].is_string().then(|| {
        let fea = out.join("features.fea");
        request["layout"]["compile"]["fea"] = json!(fea.to_str().expect("a UTF-8 path"));
        fea
    });
    let path = out.join("request.json");
    std::fs::write(&path, request.to_string()).expect("the request is writable");
    (path, fonts, fea)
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
        let (request, fonts, fea) = staged(&case, &name);
        let answer = run_ok(&request);
        if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
            if let Some(fea) = &fea {
                std::fs::copy(fea, manifest(&format!("tests/golden/compile/{name}.fea")))
                    .expect("the golden is writable");
            }
            for style in STYLES {
                std::fs::copy(
                    &fonts[style],
                    manifest(&format!("tests/golden/compile/{name}-{style}.otf")),
                )
                .expect("the golden is writable");
            }
        }
        if let Some(fea) = &fea {
            assert!(
                std::fs::read(fea).expect("the feature file is written")
                    == std::fs::read(manifest(&format!("tests/golden/compile/{name}.fea")))
                        .expect("the golden is readable"),
                "{name}: the feature file differs from its golden"
            );
        }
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
        let written: Vec<&PathBuf> = STYLES
            .iter()
            .map(|style| &fonts[*style])
            .chain(&fea)
            .collect();
        let modified = |path: &PathBuf| {
            std::fs::metadata(path)
                .and_then(|meta| meta.modified())
                .expect("a time")
        };
        let before: Vec<_> = written.iter().map(|path| modified(path)).collect();
        std::thread::sleep(std::time::Duration::from_millis(20));
        let again = run_ok(&request);
        assert_eq!(again, answer, "{name}");
        for (path, before) in written.iter().zip(before) {
            assert_eq!(
                modified(path),
                before,
                "{name} {}: a file holding the same bytes is left in place",
                path.display()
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

/// Every font of every case, read through read-fonts, holds what fontTools reads in the fontTools build of the same inputs, but where the compiler intends otherwise: `OS/2` version 4 and `fsSelection` bit 7, no (0, 4) name record of name ID 19, and Mono's `usMaxContext` the value fontTools' `maxCtxFont` computes over its layout tables (`layout_max_context`), where the fontTools build leaves 0.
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
            let sampled = want["sampled"] == json!(true);
            for (gid, glyph) in order.iter().enumerate() {
                let id = GlyphId::new(gid as u32);
                let held = &want["glyphs"][glyph];
                if held.is_null() {
                    assert!(
                        sampled,
                        "{what} {glyph}: a glyph the reading does not record"
                    );
                    continue;
                }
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
                ("yStrikeoutSize", i64::from(os2.y_strikeout_size())),
                ("yStrikeoutPosition", i64::from(os2.y_strikeout_position())),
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
            ];
            for (key, value) in fields {
                assert_eq!(value, int(&held[key]), "{what} OS/2 {key}");
            }
            let max_context = i64::from(os2.us_max_context().expect("version 2 on"));
            match want.get("layout_max_context") {
                Some(called) => {
                    assert_eq!(
                        int(&held["usMaxContext"]),
                        0,
                        "{what}: the fontTools build leaves Mono's usMaxContext 0"
                    );
                    assert_eq!(max_context, int(called), "{what} OS/2 usMaxContext");
                }
                None => assert_eq!(
                    max_context,
                    int(&held["usMaxContext"]),
                    "{what} OS/2 usMaxContext"
                ),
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
            assert_eq!(layout(&font, &order), want["layout"], "{what}");
        }
    }
}

/// Each lookup's type and subtable count, read from a GSUB's or GPOS's bytes: the lookup list's offset at byte 8, a lookup's offset in the list, and the lookup's first and third fields.
fn lookups(data: &[u8]) -> Vec<(u16, u16)> {
    let word = |at: usize| usize::from(u16::from_be_bytes([data[at], data[at + 1]]));
    let list = word(8);
    (0..word(list))
        .map(|index| {
            let lookup = list + word(list + 2 + 2 * index);
            (word(lookup) as u16, word(lookup + 4) as u16)
        })
        .collect()
}

/// A font's layout registrations as `<case>.json` records fontTools' reading of them: each of GSUB's and GPOS's features with its lookup indices, each lookup's type and subtable count, and GDEF's glyph classes by glyph name; null for a table the font lacks.
fn layout(font: &FontRef, order: &[String]) -> Value {
    let registrations = |features: Vec<(String, Vec<u16>)>, tag: &[u8; 4]| {
        let data = font.table_data(Tag::new(tag)).expect("the table");
        json!({
            "features": features.into_iter().map(|(tag, lookups)| json!([tag, lookups])).collect::<Vec<_>>(),
            "lookups": lookups(data.as_bytes()).into_iter().map(|(kind, subtables)| json!([kind, subtables])).collect::<Vec<_>>(),
        })
    };
    let features = |list: read_fonts::tables::layout::FeatureList| -> Vec<(String, Vec<u16>)> {
        list.feature_records()
            .iter()
            .map(|record| {
                let feature = record.feature(list.offset_data()).expect("a feature");
                (
                    record.feature_tag().to_string(),
                    feature
                        .lookup_list_indices()
                        .iter()
                        .map(|index| index.get())
                        .collect(),
                )
            })
            .collect()
    };
    let gsub = font.gsub().ok().map(|table| {
        registrations(
            features(table.feature_list().expect("a feature list")),
            b"GSUB",
        )
    });
    let gpos = font.gpos().ok().map(|table| {
        registrations(
            features(table.feature_list().expect("a feature list")),
            b"GPOS",
        )
    });
    let gdef = font.gdef().ok().and_then(|table| {
        let classes = table.glyph_class_def()?.expect("a glyph class definition");
        let named: BTreeMap<String, u32> = classes
            .iter()
            .filter(|(_, class)| *class != 0)
            .map(|(glyph, class)| (order[glyph.to_u32() as usize].clone(), class))
            .collect();
        Some(json!(named))
    });
    json!({"GSUB": gsub, "GPOS": gpos, "GDEF": gdef})
}

/// Every name ID a stylistic set's parameters refer to in a golden font has a name under both platforms, the label an app shows for the set: Departure Mono's for Mono's `ss01` and `ss02`, and no other case's features are labeled.
#[test]
fn every_labeled_feature_has_its_name() {
    for case in cases().keys() {
        for style in STYLES {
            let data = std::fs::read(manifest(&format!(
                "tests/golden/compile/{case}-{style}.otf"
            )))
            .expect("a golden font");
            let font = FontRef::new(&data).expect("a font");
            let mut labels = BTreeSet::new();
            let lists = [
                font.gsub().ok().and_then(|table| table.feature_list().ok()),
                font.gpos().ok().and_then(|table| table.feature_list().ok()),
            ];
            for features in lists.into_iter().flatten() {
                for record in features.feature_records() {
                    let feature = record.feature(features.offset_data()).expect("a feature");
                    match feature.feature_params() {
                        None => {}
                        Some(Ok(FeatureParams::StylisticSet(params))) => {
                            labels.insert(params.ui_name_id().to_u16());
                        }
                        Some(_) => panic!("{case} {style}: other parameters"),
                    }
                }
            }
            let table = font.name().expect("name");
            let named: BTreeMap<(u16, u16), String> = table
                .name_record()
                .iter()
                .map(|record| {
                    let text = record.string(table.string_data()).expect("a string");
                    (
                        (record.platform_id(), record.name_id().to_u16()),
                        text.chars().collect(),
                    )
                })
                .collect();
            let shown: Vec<Vec<&str>> = [1, 3]
                .iter()
                .map(|platform| {
                    labels
                        .iter()
                        .map(|label| {
                            named
                                .get(&(*platform, *label))
                                .unwrap_or_else(|| {
                                    panic!("{case} {style}: no name {label} on platform {platform}")
                                })
                                .as_str()
                        })
                        .collect()
                })
                .collect();
            let held: &[&str] = if case == "mono" {
                &["Classic ampersand", "Centered asterisk"]
            } else {
                &[]
            };
            assert_eq!(shown, [held, held], "{case} {style}");
        }
    }
}

/// With `--timings`, each stage is a `[t] <stage> <secs>s` line on stderr, to the millisecond, and the dispatch's stage ends with what it wrote, the counts `pack_gsub.pack_font` answers for the same lookup; a case with no layout to compile names no layout stage. A warning of the feature compiler is a `[warn]` line there, with or without `--timings`.
#[test]
fn timings_name_each_stage_and_what_the_dispatch_wrote() {
    let cases = cases();
    let timed = |case: &str, directory: &str| -> Vec<(String, String)> {
        let (request, _, _) = staged(&cases[case], directory);
        let output = compile(&["compile", request.to_str().expect("UTF-8"), "--timings"]);
        assert!(output.status.success());
        String::from_utf8(output.stderr)
            .expect("UTF-8")
            .lines()
            .map(|line| {
                let rest = line.strip_prefix("[t] ").expect("a timing line");
                let (label, rest) = rest.split_once(' ').expect("a label");
                let (seconds, tail) = rest.split_once('s').expect("seconds");
                let (whole, fraction) = seconds.split_once('.').expect("a decimal");
                assert!(
                    whole.parse::<u32>().is_ok()
                        && fraction.len() == 3
                        && fraction.parse::<u32>().is_ok(),
                    "{line}"
                );
                (label.to_owned(), tail.to_owned())
            })
            .collect()
    };
    let lines = timed("dispatch", "timings-dispatch");
    let labels: Vec<&str> = lines.iter().map(|(label, _)| label.as_str()).collect();
    assert_eq!(
        labels,
        [
            "compile_read",
            "compile_assembly",
            "compile_feature_text",
            "compile_features",
            "compile_pack",
            "compile_layout_write",
            "compile_write",
            "compile_total"
        ]
    );
    for (label, tail) in &lines {
        let expected = if label == "compile_pack" {
            " (1 dispatched, 11 nested lookups, 623 bucketed rules, 1901 pieces, 87 format-2 subtables, 32 kept whole)"
        } else {
            ""
        };
        assert_eq!(tail, expected, "{label}");
    }
    // A warning names its line in the whole feature file, the Latin features' lines before the Quikscript code's.
    let (warned, _, _) = {
        let mut case = cases["junior-features"].clone();
        let staged_features = scratch("compile", "warned-inputs").join("features.fea");
        std::fs::write(
            &staged_features,
            "@pair = [qsPea qsTea];\n@pair = [qsTea qsOy];\nfeature ss01 {\n    sub @pair by A;\n} ss01;\n",
        )
        .expect("writable");
        case["layout"]["compile"]["features"] = json!(staged_features.to_str().expect("UTF-8"));
        staged(&case, "warned")
    };
    let output = compile(&["compile", warned.to_str().expect("UTF-8")]);
    assert!(output.status.success());
    assert_eq!(
        String::from_utf8(output.stderr).expect("UTF-8"),
        "[warn] the feature text: line 16, column 1, at `@pair` (`@pair = [qsTea qsOy];`): duplicate glyph class definition\n"
    );
    let labels: Vec<String> = timed("full", "timings-full")
        .into_iter()
        .map(|(label, _)| label)
        .collect();
    assert_eq!(
        labels,
        [
            "compile_read",
            "compile_assembly",
            "compile_write",
            "compile_total"
        ]
    );
    let labels: Vec<String> = timed("mono", "timings-mono")
        .into_iter()
        .map(|(label, _)| label)
        .collect();
    assert_eq!(
        labels,
        [
            "compile_read",
            "compile_assembly",
            "compile_departure",
            "compile_write",
            "compile_total"
        ]
    );
}

/// A kern request over `senior`'s fonts with `senior-kern`'s kern text writes `senior-kern`'s golden fonts, and back again with `senior`'s, byte for byte: the fonts a whole compile of the same inputs writes. Its answer is a compile's, its timings name its stages, and a font it cannot splice into is refused on one line, writing nothing.
#[test]
fn a_kern_request_writes_the_fonts_a_whole_compile_writes() {
    let cases = cases();
    let kern_of = |case: &str| -> String {
        cases[case]["layout"]["compile"]["features"]["kern"]
            .as_str()
            .expect("a kern text")
            .to_owned()
    };
    let golden =
        |case: &str, style: &str| manifest(&format!("tests/golden/compile/{case}-{style}.otf"));
    for (from, to) in [
        ("senior", "senior-kern"),
        ("senior-kern", "senior"),
        ("senior", "senior"),
    ] {
        let out = scratch("compile", &format!("kern-{from}-{to}"));
        let outputs: Vec<PathBuf> = STYLES
            .iter()
            .map(|style| out.join(format!("{style}.otf")))
            .collect();
        let request = json!({
            "format": "ams-compile-kern-request/1",
            "fonts": {
                "regular": {"source": golden(from, "Regular").to_str().expect("UTF-8"), "output": outputs[0].to_str().expect("UTF-8")},
                "bold": {"source": golden(from, "Bold").to_str().expect("UTF-8"), "output": outputs[1].to_str().expect("UTF-8")},
            },
            "kern": kern_of(to),
        });
        let path = out.join("request.json");
        std::fs::write(&path, request.to_string()).expect("writable");
        let answer = run_ok(&path);
        assert_eq!(answer["format"], "ams-compile/1");
        let fonts = answer["fonts"].as_array().expect("a list");
        assert_eq!(fonts.len(), 2, "{from} to {to}");
        for ((entry, style), output) in fonts.iter().zip(STYLES).zip(&outputs) {
            assert_eq!(entry["style"], style);
            assert_eq!(entry["path"], output.to_str().expect("UTF-8"));
            let written = std::fs::read(output).expect("written");
            assert!(
                written == std::fs::read(golden(to, style)).expect("the golden"),
                "{from} to {to} {style}: the recompile is not the whole compile's font"
            );
            assert_eq!(entry["bytes"], written.len());
        }
    }
    // A resolution of the kern records in place of the text writes the font its text does.
    let out = scratch("compile", "kern-resolved");
    let recompiled = |name: &str, kern: Value| -> Vec<u8> {
        let output = out.join(format!("{name}.otf"));
        let request = json!({
            "format": "ams-compile-kern-request/1",
            "fonts": {"regular": {"source": golden("senior", "Regular").to_str().expect("UTF-8"), "output": output.to_str().expect("UTF-8")}, "bold": null},
            "kern": kern,
        });
        let path = out.join(format!("{name}.json"));
        std::fs::write(&path, request.to_string()).expect("writable");
        run_ok(&path);
        std::fs::read(output).expect("written")
    };
    let kern = out.join("kern.fea");
    std::fs::write(
        &kern,
        "lookup qs_kern_value_m50 {\n    pos [qsPea] <0 0 -50 0>;\n} qs_kern_value_m50;\n@qs_kern_lead_0 = [qsPea];\n@qs_kern_follow_0_0 = [qsTea];\nfeature kern {\n    lookup qs_kern {\n        pos @qs_kern_lead_0' lookup qs_kern_value_m50 @qs_kern_follow_0_0;\n        pos @qs_kern_lead_0' lookup qs_kern_value_m50 uni200C @qs_kern_follow_0_0;\n    } qs_kern;\n} kern;\n",
    )
    .expect("writable");
    let resolved = recompiled(
        "resolved",
        json!({
            "classes": {
                "format": "ams-kern-classes/2",
                "leading": {"qsPea": "qsPea"},
                "following": {"qsTea": "qsTea"},
                "values": [["qsPea", "qsTea", -1]],
            },
            "anchors": {},
        }),
    );
    assert!(resolved == recompiled("text", kern.to_str().expect("UTF-8").into()));
    assert!(resolved != std::fs::read(golden("senior", "Regular")).expect("the golden"));
    // A warning of the feature compiler is a `[warn]` line, its place counted in the kern text.
    let out = scratch("compile", "kern-warned");
    let kern = out.join("kern.fea");
    std::fs::write(
        &kern,
        "@R = [qsTea];\n@R = [qsPea];\nfeature kern {\n    pos qsPea @R -50;\n} kern;\n",
    )
    .expect("writable");
    let request = json!({
        "format": "ams-compile-kern-request/1",
        "fonts": {"regular": {"source": golden("senior", "Regular").to_str().expect("UTF-8"), "output": out.join("R.otf").to_str().expect("UTF-8")}, "bold": null},
        "kern": kern.to_str().expect("UTF-8"),
    });
    let path = out.join("request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8")]);
    assert!(output.status.success());
    assert_eq!(
        String::from_utf8(output.stderr).expect("UTF-8"),
        "[warn] the feature text: line 2, column 1, at `@R` (`@R = [qsPea];`): duplicate glyph class definition\n"
    );
    let out = scratch("compile", "kern-timings");
    let request = json!({
        "format": "ams-compile-kern-request/1",
        "fonts": {"regular": {"source": golden("senior", "Regular").to_str().expect("UTF-8"), "output": out.join("R.otf").to_str().expect("UTF-8")}, "bold": null},
        "kern": null,
    });
    let path = out.join("request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8"), "--timings"]);
    assert!(output.status.success());
    let labels: Vec<String> = String::from_utf8(output.stderr)
        .expect("UTF-8")
        .lines()
        .map(|line| line.split(' ').nth(1).expect("a label").to_owned())
        .collect();
    assert_eq!(
        labels,
        [
            "compile_kern_read",
            "compile_kern_features",
            "compile_kern_splice",
            "compile_kern_write",
            "compile_total"
        ]
    );
    let refusal = refused(
        &json!({
            "format": "ams-compile-kern-request/1",
            "fonts": {"regular": {"source": golden("full", "Regular").to_str().expect("UTF-8"), "output": "never.otf"}, "bold": null},
            "kern": kern_of("senior"),
        }),
        "kern-refused",
    );
    assert_eq!(
        refusal,
        "ams-build: the source font has no GPOS, whose rune kern lookups a kern recompile replaces\n"
    );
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

/// A run whose last write fails replaces nothing: a whole compile whose feature file goes in a missing directory writes no font, and a kern request that rewrites Regular in place and writes Bold in a missing directory leaves Regular's bytes as they were. Neither leaves a temporary file behind.
#[test]
fn a_run_whose_write_fails_replaces_nothing() {
    let cases = cases();
    let out = scratch("compile", "write-fails");
    let mut whole = cases["senior"].clone();
    whole["outputs"] = json!({
        "regular": out.join("R.otf").to_str().expect("UTF-8"),
        "bold": out.join("B.otf").to_str().expect("UTF-8"),
    });
    whole["layout"]["compile"]["fea"] =
        json!(out.join("missing").join("F.fea").to_str().expect("UTF-8"));
    let path = out.join("request.json");
    std::fs::write(&path, whole.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8")]);
    assert_eq!(output.status.code(), Some(1));
    let message = String::from_utf8(output.stderr).expect("UTF-8");
    assert!(
        message.starts_with("ams-build: ") && message.matches('\n').count() == 1,
        "{message}"
    );
    let listed = |directory: &Path| -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(directory)
            .expect("a directory")
            .map(|entry| {
                entry
                    .expect("an entry")
                    .file_name()
                    .to_string_lossy()
                    .into_owned()
            })
            .collect();
        names.sort();
        names
    };
    assert_eq!(listed(&out), ["request.json"]);

    let golden =
        |case: &str, style: &str| manifest(&format!("tests/golden/compile/{case}-{style}.otf"));
    let regular = out.join("Regular.otf");
    std::fs::copy(golden("senior", "Regular"), &regular).expect("copied");
    let request = json!({
        "format": "ams-compile-kern-request/1",
        "fonts": {
            "regular": {"source": regular.to_str().expect("UTF-8"), "output": regular.to_str().expect("UTF-8")},
            "bold": {"source": golden("senior", "Bold").to_str().expect("UTF-8"), "output": out.join("missing").join("B.otf").to_str().expect("UTF-8")},
        },
        "kern": cases["senior-kern"]["layout"]["compile"]["features"]["kern"],
    });
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8")]);
    assert_eq!(output.status.code(), Some(1));
    assert!(
        std::fs::read(&regular).expect("read")
            == std::fs::read(golden("senior", "Regular")).expect("read"),
        "Regular is rewritten though Bold's write failed"
    );
    assert_eq!(listed(&out), ["Regular.otf", "request.json"]);
}

/// A kern request whose outputs cannot all be written replaces none of them and leaves no temporary file: Bold's output an existing directory, or Bold's output the file Regular is rewritten at under another name (a hard link, the same name in another case on a case-insensitive file system), or two new files whose names differ only in case, which a case-insensitive file system holds as one.
#[test]
fn a_kern_request_whose_outputs_cannot_all_be_written_replaces_nothing() {
    let cases = cases();
    let out = scratch("compile", "outputs-checked");
    let golden = |style: &str| manifest(&format!("tests/golden/compile/senior-{style}.otf"));
    let original = std::fs::read(golden("Regular")).expect("read");
    let regular = out.join("Regular.otf");
    let listed = || -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(&out)
            .expect("a directory")
            .map(|entry| {
                entry
                    .expect("an entry")
                    .file_name()
                    .to_string_lossy()
                    .into_owned()
            })
            .collect();
        names.sort();
        names
    };
    let run = |regular_output: &Path, bold_output: &Path| -> Output {
        let request = json!({
            "format": "ams-compile-kern-request/1",
            "fonts": {
                "regular": {"source": regular.to_str().expect("UTF-8"), "output": regular_output.to_str().expect("UTF-8")},
                "bold": {"source": golden("Bold").to_str().expect("UTF-8"), "output": bold_output.to_str().expect("UTF-8")},
            },
            "kern": cases["senior-kern"]["layout"]["compile"]["features"]["kern"],
        });
        let path = out.join("request.json");
        std::fs::write(&path, request.to_string()).expect("writable");
        compile(&["compile", path.to_str().expect("UTF-8")])
    };
    let refused = |output: Output, why: String| {
        assert_eq!(output.status.code(), Some(1));
        assert_eq!(
            String::from_utf8(output.stderr).expect("UTF-8"),
            format!("ams-build: {why}\n")
        );
        assert!(
            std::fs::read(&regular).expect("read") == original,
            "Regular is replaced: {why}"
        );
    };
    std::fs::copy(golden("Regular"), &regular).expect("copied");
    let directory = out.join("B.otf");
    std::fs::create_dir(&directory).expect("made");
    refused(
        run(&regular, &directory),
        format!("{} is not a regular file", directory.display()),
    );
    assert_eq!(listed(), ["B.otf", "Regular.otf", "request.json"]);
    std::fs::remove_dir(&directory).expect("removed");

    let linked = out.join("H.otf");
    std::fs::hard_link(&regular, &linked).expect("linked");
    refused(
        run(&regular, &linked),
        format!(
            "{} and {} name one file",
            regular.display(),
            linked.display()
        ),
    );
    assert_eq!(listed(), ["H.otf", "Regular.otf", "request.json"]);
    std::fs::remove_file(&linked).expect("removed");

    let (upper, lower) = (out.join("N.otf"), out.join("n.otf"));
    refused(
        run(&upper, &lower),
        format!("{} and {} name one file", upper.display(), lower.display()),
    );
    assert_eq!(listed(), ["Regular.otf", "request.json"]);

    let folded = out.join("regular.otf");
    if folded.exists() {
        refused(
            run(&regular, &folded),
            format!(
                "{} and {} name one file",
                regular.display(),
                folded.display()
            ),
        );
        assert_eq!(listed(), ["Regular.otf", "request.json"]);
    }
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
    let mut stray = request.clone();
    stray["glyphs"][0]["bitmap"] = json!(["#  ", "#  ", "#  ", "###", "  #", "  $"]);
    assert_eq!(
        refused(&stray, "refused-pixel"),
        "ams-build: Glyph 'qsPea' row 5, \"  $\", holds '$', where a pixel is `#` for ink or a space for blank\n"
    );
    let mut selected = request.clone();
    selected["variation_sequences"] = json!([[65025, [[58962, "qsGone"]]]]);
    assert!(refused(&selected, "refused-selector").contains("qsGone"));
    let mut layout = request.clone();
    layout["layout"] = json!({"copy": "tests/fixtures/compile/postscript_glyph_names.yaml"});
    assert!(refused(&layout, "refused-layout").contains("postscript_glyph_names.yaml"));
}

/// An output whose path ends in `/` or `/.` names no file, and is refused before anything is written: Regular beside it keeps its bytes.
#[test]
fn an_output_path_that_names_no_file_replaces_nothing() {
    let out = scratch("compile", "unnamed-out");
    let regular = out.join("R.otf");
    for end in ["/", "/.", "/./"] {
        std::fs::write(&regular, "before").expect("writable");
        let bold = format!("{}{end}", out.join("B.otf").to_str().expect("UTF-8"));
        let mut request = cases()["full"].clone();
        request["outputs"] = json!({"regular": regular.to_str().expect("UTF-8"), "bold": bold});
        assert_eq!(
            refused(&request, "refused-unnamed"),
            format!("ams-build: {bold} names no file\n")
        );
        assert_eq!(std::fs::read(&regular).expect("kept"), b"before");
        assert_eq!(std::fs::read_dir(&out).expect("a directory").count(), 1);
    }
}

/// The `mono` case's request with one more glyph file, of the `glyphs` body `glyphs`, written under `target/test-scratch/compile/<directory>-files/`, and its outputs under `<directory>-out/`.
fn mono_with(glyphs: &str, directory: &str) -> Value {
    let file = scratch("compile", &format!("{directory}-files")).join("more.yaml");
    std::fs::write(&file, format!("glyphs:\n{glyphs}")).expect("writable");
    let out = scratch("compile", &format!("{directory}-out"));
    let mut request = cases()["mono"].clone();
    request["glyph_files"]
        .as_array_mut()
        .expect("a list")
        .push(json!(file.to_str().expect("UTF-8")));
    request["outputs"] = json!({
        "regular": out.join("R.otf").to_str().expect("UTF-8"),
        "bold": null
    });
    request
}

/// Compiles `request`, which must succeed.
fn compiled(request: &Value, directory: &str) {
    let path = scratch("compile", directory).join("request.json");
    std::fs::write(&path, request.to_string()).expect("writable");
    let output = compile(&["compile", path.to_str().expect("UTF-8")]);
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

/// What a glyph file says and which of its records share a bitmap, as the build's keys read them (`ams-spec read-glyph-files`, [`ams_spec::values::read_glyph_files`]).
fn as_the_keys_read(text: &str) -> (Value, Value) {
    let answer: Value =
        serde_json::from_str(&ams_spec::values::read_glyph_files(&[text.to_owned()]))
            .expect("JSON");
    let read = &answer["texts"][0];
    assert!(read.get("error").is_none(), "{read}");
    (read["documents"].clone(), read["shared_bitmaps"].clone())
}

/// An accented letter takes its accent's place from the combining mark that shares the accent's bitmap through an alias, so the compile tells an alias from the same rows written out, and the build's keys must tell the two apart where the compile does. With the fixture's `*ACUTE` written out, the fonts differ and so do the shared bitmaps, while what the file says does not; with the anchor renamed, the fonts, the shared bitmaps and what the file says are the same. Of two documents with the same records the later one's take the place of the earlier one's, so the fonts differ by which of the two shares the bitmap, and so do the shared bitmaps.
#[test]
fn a_font_and_its_keys_tell_an_aliased_bitmap_from_one_written_out() {
    let letters = read(&manifest("tests/fixtures/compile/glyph_data/letters.yaml"));
    let font = |text: &str, directory: &str| -> Vec<u8> {
        let file = scratch("compile", &format!("{directory}-files")).join("letters.yaml");
        std::fs::write(&file, text).expect("writable");
        let regular = scratch("compile", &format!("{directory}-out")).join("R.otf");
        let mut request = cases()["junior"].clone();
        let held = request["glyph_files"]
            .as_array_mut()
            .expect("a list")
            .iter_mut()
            .find(|path| {
                path.as_str()
                    .is_some_and(|path| path.ends_with("letters.yaml"))
            })
            .expect("the letters");
        *held = json!(file.to_str().expect("UTF-8"));
        request["outputs"] = json!({"regular": regular.to_str().expect("UTF-8"), "bold": null});
        compiled(&request, directory);
        std::fs::read(&regular).expect("written")
    };
    let written_out = letters.replace(
        "bitmap: *ACUTE\n",
        "bitmap:\n      - \" #\"\n      - \"# \"\n",
    );
    let renamed = letters
        .replace("&ACUTE\n", "&ACCENT\n")
        .replace("*ACUTE\n", "*ACCENT\n");
    assert!(written_out != letters && renamed != letters);
    let aliased = font(&letters, "bitmap-aliased");
    let (says, shares) = as_the_keys_read(&letters);
    assert_eq!(shares, json!([[["acute.prop", "uni0301.prop"]]]));

    assert!(font(&written_out, "bitmap-written-out") != aliased);
    assert_eq!(as_the_keys_read(&written_out), (says.clone(), json!([[]])));

    assert!(font(&renamed, "bitmap-anchor-renamed") == aliased);
    assert_eq!(as_the_keys_read(&renamed), (says, shares));

    let first = format!("{letters}---\n{written_out}");
    let second = format!("{written_out}---\n{letters}");
    assert!(font(&first, "bitmap-first-document") != font(&second, "bitmap-second-document"));
    let (says, shares) = as_the_keys_read(&first);
    let (also_says, also_shares) = as_the_keys_read(&second);
    assert_eq!(says, also_says);
    assert_ne!(shares, also_shares);
}

/// A plain record at a code point where Mono has a Departure Mono glyph of another name is refused, saying whose the other glyph is; keyed as the message says, it is no glyph of Mono and Mono compiles.
#[test]
fn a_glyph_at_a_code_point_departure_mono_draws_is_refused_in_mono() {
    assert_eq!(
        refused(
            &mono_with("  uni0042: {bitmap: ['#']}\n", "mono-shared"),
            "refused-mono-shared"
        ),
        "ams-build: the glyphs 'uni0042' and 'B' both stand for U+0042, and the cmap maps a code point to one glyph: 'B' is Departure Mono's, which Mono takes whole and no glyph file holds, so key the record of 'uni0042' as 'uni0042.prop', which Junior and Senior draw and Mono does not, or leave it out\n"
    );
    compiled(
        &mono_with("  uni0042.prop: {bitmap: ['#']}\n", "mono-keyed"),
        "mono-keyed",
    );
}

/// A feature file the layout cannot be compiled from exits 1 with one line that names the cause, by the feature file's line and column where the feature compiler names one, and writes nothing, the feature file among it: a feature file that is not there, a glyph the font does not hold, a glyph class of no glyphs, and a Latin kern rule that names a glyph the font does not hold.
#[test]
fn a_feature_file_no_layout_is_made_from_is_refused() {
    let cases = cases();
    let staged_request = |directory: &str, case: &str, features: Option<&str>| {
        let out = scratch("compile", directory);
        let mut request = cases[case].clone();
        request["outputs"] = json!({
            "regular": out.join("R.otf").to_str().expect("UTF-8"),
            "bold": null,
        });
        let features = features.map(|text| {
            let staged = scratch("compile", &format!("{directory}-inputs")).join("features.fea");
            std::fs::write(&staged, text).expect("writable");
            json!(staged.to_str().expect("UTF-8"))
        });
        request["layout"] = json!({"compile": {
            "features": features.unwrap_or(json!("tests/fixtures/compile/features/gone.fea")),
            "fea": out.join("F.fea").to_str().expect("UTF-8"),
        }});
        (request, directory.to_owned())
    };
    let (request, directory) = staged_request("refused-no-features", "dispatch", None);
    assert!(refused(&request, &directory).contains("features/gone.fea: "));
    let (request, directory) = staged_request(
        "refused-glyph",
        "dispatch",
        Some("feature ss01 {\n    sub qsPea by qsGone;\n} ss01;\n"),
    );
    assert_eq!(
        refused(&request, &directory),
        "ams-build: the feature text does not validate: line 2, column 18, at `qsGone` (`sub qsPea by qsGone;`): glyph not in font\n"
    );
    let (request, directory) = staged_request(
        "refused-empty-class",
        "senior",
        Some("feature calt {\n    sub qsPea' [] by qsTea;\n} calt;\n"),
    );
    let message = refused(&request, &directory);
    assert!(
        message.contains("(`sub qsPea' [] by qsTea;`): a glyph class holds no glyph"),
        "{message}"
    );
    assert!(
        message.starts_with("ams-build: the feature text does not compile: line "),
        "{message}"
    );
    let staged_files = scratch("compile", "refused-kern-rules");
    let kerning = staged_files.join("kerning.yaml");
    std::fs::write(
        &kerning,
        "kerning:\n  a-before-acute:\n    left: [A]\n    right: [acute, breve]\n    value: -1\n",
    )
    .expect("writable");
    let (mut request, directory) = staged_request("refused-kern", "senior", Some(""));
    let files = request["glyph_files"].as_array_mut().expect("a list");
    files.push(json!(kerning.to_str().expect("UTF-8")));
    assert_eq!(
        refused(&request, &directory),
        "ams-build: the Latin kern rule a-before-acute names the glyph breve in its `right`, and the font has no glyph of that name\n"
    );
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
