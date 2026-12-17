//! `ams-build compile`: the font compile. The build compiles its fonts through the Python compile (`compile_font.build_senior` for Senior, `build_family.build_mono_and_junior` for Junior), and no build runs this subcommand. It reads the runes' glyph records from its request and the font's non-Quikscript data from the files the request names ([`crate::font_data`]), assembles the glyph order, the cmap, the outlines and the metrics ([`crate::assembly`]), writes `CFF ` ([`crate::cff_write`]) and `head`, `hhea`, `hmtx`, `maxp`, `OS/2`, `name`, `post`, `cmap` and `gasp` ([`crate::font_tables`], whose docs give every field), compiles the layout tables from the font's feature file ([`crate::latin_fea`] writes the Latin features and assembles the file, [`crate::layout`] compiles it and dispatches the settlement lookup through [`crate::pack_gsub`]), and writes Regular and, when asked, Bold, both with the one layout. `engine/tools/compile_parity.py` holds what it writes to the fontTools build of the same inputs. Mono, whose layout tables are Departure Mono's, is no variant of it.
//!
//! # The request
//!
//! `ams-build compile <request> [--timings]` reads one JSON object, [`REQUEST_FORMAT`], holding exactly these fields, no object holding a key twice:
//!
//! - `variant`: `senior` or `junior`.
//! - `glyphs`: the runes' glyph records, each `{"name", "bitmap", "y_offset", "advance_width"}` (rows top first, a list of strings; an integer; an integer or null). For Senior they are the glyphs the glyph chain mints, under their own names, in the order the build hands the compile its glyph mapping (`run_build._run_glyph_chain`'s `all_glyphs`, whose values `compile_font._rune_records` keys); for Junior the records `build_family.family_glyphs` makes, each `name` its key in the glyph data.
//! - `variation_sequences`: `[[selector, [[code point, glyph], …]], …]`, as the glyph chain answers them for Senior and `build_family.FamilyGlyphs.sequences` holds them for Junior.
//! - `glyph_files`: the glyph files to read, in the order they merge (`fingerprint.font_data_paths` less its last entry), or null for a Senior compile of runes alone, named by `compile_font.METADATA`; Junior takes a list.
//! - `glyph_names`: the glyph-name map, `postscript_glyph_names.yaml`, which every compile reads.
//! - `layout`: where the layout tables come from, one of:
//!   - null, for a font with no layout tables and a `usMaxContext` of 0;
//!   - `{"compile": {"features", "fea"}}`, for the tables compiled from the font's feature file: the Latin features its glyph data gives, a blank line, and the Quikscript feature code `features` names, an empty part left out, and no layout tables when both are empty. `features` is null for no Quikscript feature code; a path, for one file holding it whole, as Junior's is (`build_family.junior_fea`); or `{"substitution", "cursive", "kern"}`, the paths of the emission's three texts ([`crate::emit`]), `kern` null when no pair is kerned, which are joined as `compile_font.RuneFea.text` joins them. `fea` is the path the feature file is written at, with a newline after it, as the `.fea` sidecar beside a built font holds it, or null to write none; none is written for a font with no feature text;
//!   - `{"copy": <font>}`, for the GDEF, GSUB and GPOS of the font at that path, as their bytes stand, and its `usMaxContext`: the parity harness's hybrid, a font whose layout another compiler made.
//!
//!   Regular and Bold take the same layout, as a Python build hands Bold Regular's.
//! - `outputs`: `{"regular": <path>, "bold": <path> or null}`, two different paths, neither the feature file's.
//!
//! The Quikscript feature code reaches the compile as files here. A caller that holds the emission's texts in this process hands them over in memory instead ([`compile_with`] takes a [`Quikscript`]), and the request's `features` is then not read.
//!
//! # What it writes
//!
//! Every font is assembled and written in memory before any file is written, so a run that fails writes nothing. Then Regular, then Bold, then the feature file, each unless the file at its path holds the same bytes already, which leaves it in place, as `font_assembly._write_if_changed` does. The same request writes the same bytes on every run: no clock, no hash map's order reaches them.
//!
//! The Python compile keeps a layout base beside Senior (`Senior-Regular.layout-base.json`), so that a compile after a kern edit takes GDEF and GSUB from the font on disk and compiles GPOS alone. This compile keeps none: it compiles the layout whole on every run, which on the shipped font takes a small part of the Python compile's time (`engine/tools/compile_parity.py --measure` reports both, and the Python compile's time over its layout base).
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-compile/1", "fonts": [...]}` ([`ANSWER_FORMAT`]), one entry per font written, Regular first: `{"style", "path", "glyphs", "bytes", "tables"}`, `tables` each table's `[tag, length]` in file order. A warning of the feature compiler goes to stderr as a `[warn] the feature text: …` line. With `--timings`, `[t] <stage> <secs>s` lines go to stderr after it, in the format `engine/tools/console.py` defines, to the millisecond: `compile_read` (the request, the glyph files and the feature files), `compile_assembly`, then for a layout it compiles `compile_feature_text` (the Latin features and the feature file), `compile_features` (the feature compiler), `compile_pack` (the dispatch and `usMaxContext`, with what the dispatch wrote after it: the lookups dispatched, their nested lookups, the rules their buckets hold, and the pieces, format-2 subtables and rules kept whole the outer and nested lookups hold) and `compile_layout_write` (the layout tables' serializer), then `compile_write` and `compile_total`.
//!
//! # Errors
//!
//! A request that is not what these docs describe, a file that cannot be read, a glyph file or glyph-name map [`crate::font_data`] refuses, a font [`crate::assembly`] refuses (with `font_assembly`'s message where it raises one), a Latin kern rule [`crate::latin_fea`] refuses, a feature file [`crate::layout`] refuses (its first error by line and column, where the Python compile raises feaLib's), a lookup [`crate::pack_gsub`] refuses, a layout font read-fonts cannot read, and a table that cannot hold what it must exit 1 with `ams-build: ` and a one-line message on stderr, and nothing on stdout.

use std::fmt::Write as _;
use std::time::Instant;

use read_fonts::TableProvider;
use serde_json::Value;
use write_fonts::types::Tag;

use crate::assembly::{self, RuneGlyph, Variant};
use crate::font_data::{self, FontSources};
use crate::font_tables::{self, FontSpec, LAYOUT_TAGS, Layout};
use crate::glyph_chain::{object, shape};
use crate::latin_fea;
use crate::layout;

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-compile-request/1";
/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-compile/1";

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "variant",
    "glyphs",
    "variation_sequences",
    "glyph_files",
    "glyph_names",
    "layout",
    "outputs",
];
const GLYPH_FIELDS: &[&str] = &["name", "bitmap", "y_offset", "advance_width"];
const OUTPUT_FIELDS: &[&str] = &["regular", "bold"];
const COMPILE_FIELDS: &[&str] = &["features", "fea"];
const RUNE_FEATURE_FIELDS: &[&str] = &["substitution", "cursive", "kern"];

/// The files a request names for the Quikscript feature code of a layout it compiles.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FeatureFiles {
    /// No Quikscript feature code: the font compiles its Latin features alone.
    None,
    /// One file that holds the whole code.
    Text(String),
    /// The rune feature text in the emission's three texts; `kern` is `None` when no pair is kerned.
    Rune {
        substitution: String,
        cursive: String,
        kern: Option<String>,
    },
}

/// The Quikscript feature code a font compiles after its Latin features, in memory: what [`FeatureFiles`] names, read, or what the emission holds when it hands its texts to the compile in one process.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Quikscript {
    /// None.
    None,
    /// One text: Junior's feature code (`build_family.junior_fea`), or a hand-written one.
    Text(String),
    /// The rune feature text in the emission's three texts ([`crate::emit`]), `kern` empty when no pair is kerned.
    Rune {
        substitution: String,
        cursive: String,
        kern: String,
    },
}

impl Quikscript {
    /// The code as one text (`compile_font.RuneFea.text` for the emission's three: the substitution, a newline, the cursive text, and when the kern text is not empty a newline and it), or `None` for none.
    pub fn text(&self) -> Option<String> {
        match self {
            Quikscript::None => None,
            Quikscript::Text(text) => Some(text.clone()),
            Quikscript::Rune {
                substitution,
                cursive,
                kern,
            } => {
                let mut text = format!("{substitution}\n{cursive}");
                if !kern.is_empty() {
                    text.push('\n');
                    text.push_str(kern);
                }
                Some(text)
            }
        }
    }
}

impl FeatureFiles {
    /// Reads the files.
    pub fn read(&self) -> Result<Quikscript, String> {
        let read =
            |path: &str| std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"));
        Ok(match self {
            FeatureFiles::None => Quikscript::None,
            FeatureFiles::Text(path) => Quikscript::Text(read(path)?),
            FeatureFiles::Rune {
                substitution,
                cursive,
                kern,
            } => Quikscript::Rune {
                substitution: read(substitution)?,
                cursive: read(cursive)?,
                kern: kern.as_deref().map(read).transpose()?.unwrap_or_default(),
            },
        })
    }
}

/// Where a compile's fonts take their layout tables from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LayoutSource {
    /// No layout tables, and a `usMaxContext` of 0.
    None,
    /// The GDEF, GSUB and GPOS of the font at this path, as their bytes stand, and its `usMaxContext`.
    Copy(String),
    /// The tables this compile makes of the font's feature file ([`crate::layout`]), with the path the feature file is written at, if any.
    Compile {
        features: FeatureFiles,
        fea: Option<String>,
    },
}

/// One parsed request.
#[derive(Clone, Debug, PartialEq)]
pub struct Request {
    pub variant: Variant,
    pub glyphs: Vec<RuneGlyph>,
    pub variation_sequences: Vec<(u32, Vec<(u32, String)>)>,
    pub glyph_files: Option<Vec<String>>,
    pub glyph_names: String,
    /// Where the fonts' layout tables come from.
    pub layout: LayoutSource,
    pub regular: String,
    pub bold: Option<String>,
}

fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

fn list<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| format!("{what} is {}, not a list", shape(value)))
}

fn integer(value: &Value, what: &str) -> Result<i64, String> {
    value
        .as_i64()
        .ok_or_else(|| format!("{what} is {}, not an integer", shape(value)))
}

fn codepoint(value: &Value, what: &str) -> Result<u32, String> {
    let number = integer(value, what)?;
    u32::try_from(number)
        .ok()
        .filter(|codepoint| *codepoint <= 0x10_FFFF)
        .ok_or_else(|| format!("{what} {number} is not a code point"))
}

/// Parses one request, as the module docs say.
pub fn parse_request(input: &str) -> Result<Request, String> {
    unique_keys(input).map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let value: Value = serde_json::from_str(input)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    if let Value::Object(top) = &value
        && top.get("format").and_then(Value::as_str) != Some(REQUEST_FORMAT)
    {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top.get("format")
                .map_or("absent".to_owned(), ToString::to_string)
        ));
    }
    let top = object(&value, "the request", REQUEST_FIELDS)?;
    let variant = match text(&top["variant"], "variant")? {
        "senior" => Variant::Senior,
        "junior" => Variant::Junior,
        other => {
            return Err(format!(
                "variant is {other:?}, not \"senior\" or \"junior\""
            ));
        }
    };
    let mut glyphs = Vec::new();
    for (at, item) in list(&top["glyphs"], "glyphs")?.iter().enumerate() {
        let what = format!("glyphs[{at}]");
        let record = object(item, &what, GLYPH_FIELDS)?;
        let bitmap = list(&record["bitmap"], &format!("{what}.bitmap"))?
            .iter()
            .map(|row| text(row, &format!("a row of {what}.bitmap")).map(str::to_owned))
            .collect::<Result<_, _>>()?;
        let advance_width = match &record["advance_width"] {
            Value::Null => None,
            width => Some(integer(width, &format!("{what}.advance_width"))?),
        };
        glyphs.push(RuneGlyph {
            name: text(&record["name"], &format!("{what}.name"))?.to_owned(),
            bitmap,
            y_offset: integer(&record["y_offset"], &format!("{what}.y_offset"))?,
            advance_width,
        });
    }
    let mut variation_sequences = Vec::new();
    let mut selectors_seen = std::collections::BTreeSet::new();
    for (at, entry) in list(&top["variation_sequences"], "variation_sequences")?
        .iter()
        .enumerate()
    {
        let what = format!("variation_sequences[{at}]");
        let [selector, sequences] = list(entry, &what)? else {
            return Err(format!("{what} is not [selector, sequences]"));
        };
        let selector = codepoint(selector, &format!("{what}'s selector"))?;
        if !selectors_seen.insert(selector) {
            return Err(format!("the selector U+{selector:04X} is listed twice"));
        }
        let mut found = Vec::new();
        let mut bases_seen = std::collections::BTreeSet::new();
        for sequence in list(sequences, &what)? {
            let [base, glyph] = list(sequence, &what)? else {
                return Err(format!(
                    "{what} holds a sequence other than [code point, glyph]"
                ));
            };
            let base = codepoint(base, &format!("a base of {what}"))?;
            if !bases_seen.insert(base) {
                return Err(format!("{what} lists the base U+{base:04X} twice"));
            }
            found.push((base, text(glyph, &format!("a glyph of {what}"))?.to_owned()));
        }
        variation_sequences.push((selector, found));
    }
    let glyph_files = match &top["glyph_files"] {
        Value::Null => None,
        files => Some(
            list(files, "glyph_files")?
                .iter()
                .map(|file| text(file, "a glyph file").map(str::to_owned))
                .collect::<Result<Vec<_>, _>>()?,
        ),
    };
    if variant == Variant::Junior && glyph_files.is_none() {
        return Err("a junior compile names its glyph files".to_owned());
    }
    let layout = match &top["layout"] {
        Value::Null => LayoutSource::None,
        Value::Object(fields) if fields.contains_key("compile") => {
            let compile = object(
                &object(&top["layout"], "layout", &["compile"])?["compile"],
                "layout.compile",
                COMPILE_FIELDS,
            )?;
            let features = match &compile["features"] {
                Value::Null => FeatureFiles::None,
                Value::String(path) => FeatureFiles::Text(path.clone()),
                features => {
                    let what = "layout.compile.features";
                    let parts = object(features, what, RUNE_FEATURE_FIELDS)?;
                    FeatureFiles::Rune {
                        substitution: text(
                            &parts["substitution"],
                            &format!("{what}.substitution"),
                        )?
                        .to_owned(),
                        cursive: text(&parts["cursive"], &format!("{what}.cursive"))?.to_owned(),
                        kern: match &parts["kern"] {
                            Value::Null => None,
                            kern => Some(text(kern, &format!("{what}.kern"))?.to_owned()),
                        },
                    }
                }
            };
            let fea = match &compile["fea"] {
                Value::Null => None,
                fea => Some(text(fea, "layout.compile.fea")?.to_owned()),
            };
            LayoutSource::Compile { features, fea }
        }
        layout => LayoutSource::Copy(
            text(&object(layout, "layout", &["copy"])?["copy"], "layout.copy")?.to_owned(),
        ),
    };
    let outputs = object(&top["outputs"], "outputs", OUTPUT_FIELDS)?;
    let regular = text(&outputs["regular"], "outputs.regular")?.to_owned();
    let bold = match &outputs["bold"] {
        Value::Null => None,
        bold => Some(text(bold, "outputs.bold")?.to_owned()),
    };
    if bold.as_deref() == Some(regular.as_str()) {
        return Err("outputs.regular and outputs.bold name one path".to_owned());
    }
    if let LayoutSource::Compile { fea: Some(fea), .. } = &layout
        && (*fea == regular || Some(fea) == bold.as_ref())
    {
        return Err("layout.compile.fea and a font of outputs name one path".to_owned());
    }
    Ok(Request {
        variant,
        glyphs,
        variation_sequences,
        glyph_files,
        glyph_names: text(&top["glyph_names"], "glyph_names")?.to_owned(),
        layout,
        regular,
        bold,
    })
}

/// Refuses a JSON text in which an object holds a key twice, which `serde_json::Value` would take the last of.
fn unique_keys(input: &str) -> Result<(), String> {
    use serde::de::{self, Deserializer, MapAccess, SeqAccess, Visitor};

    struct Unique;

    impl<'de> de::Deserialize<'de> for Unique {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            deserializer.deserialize_any(Unique)
        }
    }

    impl<'de> Visitor<'de> for Unique {
        type Value = Unique;

        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("a JSON value")
        }

        fn visit_bool<E: de::Error>(self, _: bool) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_i64<E: de::Error>(self, _: i64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_u64<E: de::Error>(self, _: u64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_f64<E: de::Error>(self, _: f64) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_str<E: de::Error>(self, _: &str) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_unit<E: de::Error>(self) -> Result<Unique, E> {
            Ok(Unique)
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Unique, A::Error> {
            while seq.next_element::<Unique>()?.is_some() {}
            Ok(Unique)
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Unique, A::Error> {
            let mut keys = std::collections::BTreeSet::new();
            while let Some(key) = map.next_key::<String>()? {
                if !keys.insert(key.clone()) {
                    return Err(de::Error::custom(format!("an object holds {key:?} twice")));
                }
                map.next_value::<Unique>()?;
            }
            Ok(Unique)
        }
    }

    let mut reader = serde_json::Deserializer::from_str(input);
    reader
        .deserialize_any(Unique)
        .and_then(|_| reader.end())
        .map(|_| ())
        .map_err(|error| error.to_string())
}

/// The layout tables of the font at `path` and its `usMaxContext` (0 for an `OS/2` before version 2).
pub fn copy_layout(path: &str) -> Result<Layout, String> {
    let data = std::fs::read(path).map_err(|error| format!("{path}: {error}"))?;
    let font = read_fonts::FontRef::new(&data).map_err(|error| format!("{path}: {error}"))?;
    let tables = LAYOUT_TAGS
        .iter()
        .filter_map(|tag| {
            font.table_data(*tag)
                .map(|data| (*tag, data.as_bytes().to_vec()))
        })
        .collect();
    let max_context = match font.os2() {
        Ok(os2) => os2.us_max_context().unwrap_or(0),
        Err(error) => return Err(format!("{path}: OS/2: {error}")),
    };
    Ok(Layout {
        tables,
        max_context,
    })
}

/// The `[t]` lines a run records, each a stage, its seconds, and what follows them on its line, if anything.
#[derive(Default)]
pub struct Timings {
    lines: Vec<(&'static str, f64, String)>,
}

impl Timings {
    fn record(&mut self, label: &'static str, since: Instant) {
        self.lines
            .push((label, since.elapsed().as_secs_f64(), String::new()));
    }

    /// The `[t] <stage> <secs>s` lines, to the millisecond: most stages of a compile take less than a tenth of a second.
    pub fn text(&self) -> String {
        let mut out = String::new();
        for (label, seconds, tail) in &self.lines {
            let _ = writeln!(out, "[t] {label} {seconds:.3}s{tail}");
        }
        out
    }
}

/// What the dispatch wrote, for the line of its stage: the counts [`crate::pack_gsub::Dispatched`] gives, summed over the lookups dispatched, or nothing when none was.
fn dispatch_tail(dispatched: &[crate::pack_gsub::Dispatched]) -> String {
    if dispatched.is_empty() {
        return String::new();
    }
    let sum = |count: fn(&crate::pack_gsub::Dispatched) -> usize| -> usize {
        dispatched.iter().map(count).sum()
    };
    format!(
        " ({} dispatched, {} nested lookups, {} bucketed rules, {} pieces, {} format-2 subtables, {} kept whole)",
        dispatched.len(),
        sum(|lookup| lookup.nested_lookups.len()),
        sum(|lookup| lookup.bucketed_rules),
        sum(|lookup| lookup.outer_packed_rules + lookup.nested_packed_rules),
        sum(|lookup| lookup.format2_subtables),
        sum(|lookup| lookup.kept_format3),
    )
}

/// One font written: its style, path and bytes, its glyph count, and its tables' tags and lengths in file order.
pub struct Font {
    pub style: &'static str,
    pub path: String,
    pub bytes: Vec<u8>,
    pub glyphs: usize,
    pub tables: Vec<(Tag, usize)>,
}

/// What a compile made, in memory: the fonts, Regular first; the feature file of a layout it compiled, with the path to write it at, if the request names one and the font has feature code; and the feature compiler's warnings, each one line.
pub struct Compiled {
    pub fonts: Vec<Font>,
    pub fea: Option<(String, String)>,
    pub warnings: Vec<String>,
}

/// Compiles the fonts a request asks for, in memory, reading the Quikscript feature code of a layout it compiles from the files the request names.
pub fn compile(request: &Request, timings: &mut Timings) -> Result<Compiled, String> {
    let start = Instant::now();
    let quikscript = match &request.layout {
        LayoutSource::Compile { features, .. } => features.read()?,
        _ => Quikscript::None,
    };
    compile_with(request, &quikscript, timings, start)
}

/// Compiles the fonts a request asks for, in memory, a layout it compiles taking `quikscript` for its Quikscript feature code and reading no file for it: the entry of a caller that holds the emission's texts in this process. `start` is when the run began reading.
pub fn compile_with(
    request: &Request,
    quikscript: &Quikscript,
    timings: &mut Timings,
    start: Instant,
) -> Result<Compiled, String> {
    let names = font_data::read_glyph_names(&request.glyph_names)?;
    let sources: Option<FontSources> = request
        .glyph_files
        .as_ref()
        .map(|files| font_data::read_sources(files, &names))
        .transpose()?;
    let copied = match &request.layout {
        LayoutSource::Copy(path) => Some(copy_layout(path)?),
        _ => None,
    };
    timings.record("compile_read", start);

    let assembling = Instant::now();
    let mut styles: Vec<(&'static str, bool, &str)> = vec![("Regular", false, &request.regular)];
    if let Some(bold) = &request.bold {
        styles.push(("Bold", true, bold));
    }
    let mut assembled = Vec::with_capacity(styles.len());
    for &(_, bold, _) in &styles {
        assembled.push(assembly::assemble(
            request.variant,
            &request.glyphs,
            sources.as_ref(),
            &names,
            bold,
        )?);
    }
    timings.record("compile_assembly", assembling);

    let mut warnings = Vec::new();
    let mut fea = None;
    let layout = match (&request.layout, copied) {
        (LayoutSource::Compile { fea: fea_path, .. }, _) => {
            let featuring = Instant::now();
            let (metadata, data) =
                assembly::glyph_data(request.variant, &request.glyphs, sources.as_ref());
            let latin = latin_fea::latin_fea(
                &assembly::proportional_records(&data),
                sources.as_ref().map(|sources| &sources.kerning),
                metadata.pixel_size,
            )?;
            let text = latin_fea::assemble(&latin, quikscript.text().as_deref());
            timings.record("compile_feature_text", featuring);
            match text {
                None => Layout::default(),
                Some(text) => {
                    let glyph_names: Vec<&str> = assembled[0]
                        .glyphs
                        .iter()
                        .map(|glyph| glyph.name.as_str())
                        .collect();
                    let compiled = layout::compile(&glyph_names, &text)?;
                    timings.lines.extend([
                        ("compile_features", compiled.stages.features, String::new()),
                        (
                            "compile_pack",
                            compiled.stages.pack,
                            dispatch_tail(&compiled.dispatched),
                        ),
                        (
                            "compile_layout_write",
                            compiled.stages.serialize,
                            String::new(),
                        ),
                    ]);
                    warnings = compiled.warnings;
                    if let Some(path) = fea_path {
                        fea = Some((path.clone(), format!("{text}\n")));
                    }
                    compiled.layout
                }
            }
        }
        (_, Some(copied)) => copied,
        (_, None) => Layout::default(),
    };

    let writing = Instant::now();
    let mut fonts = Vec::with_capacity(styles.len());
    for ((style, bold, path), glyphs) in styles.into_iter().zip(&assembled) {
        let written = font_tables::write_font(&FontSpec {
            variant: request.variant,
            bold,
            assembled: glyphs,
            variation_sequences: &request.variation_sequences,
            layout: &layout,
        })
        .map_err(|error| format!("{style}: {error}"))?;
        fonts.push(Font {
            style,
            path: path.to_owned(),
            bytes: written.bytes,
            glyphs: glyphs.glyphs.len(),
            tables: written.tables,
        });
    }
    timings.record("compile_write", writing);
    Ok(Compiled {
        fonts,
        fea,
        warnings,
    })
}

/// Writes `bytes` to `path` unless the file there holds them already.
pub fn write_bytes(path: &str, bytes: &[u8]) -> Result<(), String> {
    if std::fs::metadata(path).is_ok_and(|meta| meta.is_file())
        && std::fs::read(path).is_ok_and(|held| held == bytes)
    {
        return Ok(());
    }
    std::fs::write(path, bytes).map_err(|error| format!("{path}: {error}"))
}

/// The answer line for the fonts written.
pub fn answer(fonts: &[Font]) -> String {
    let entries: Vec<Value> = fonts
        .iter()
        .map(|font| {
            serde_json::json!({
                "style": font.style,
                "path": font.path,
                "glyphs": font.glyphs,
                "bytes": font.bytes.len(),
                "tables": font
                    .tables
                    .iter()
                    .map(|(tag, length)| serde_json::json!([tag.to_string(), length]))
                    .collect::<Vec<_>>(),
            })
        })
        .collect();
    let document = serde_json::json!({"format": ANSWER_FORMAT, "fonts": entries});
    format!("{document}\n")
}

/// What a run answers with: the answer line for stdout, and the feature compiler's warnings, each one line.
pub struct Ran {
    pub answer: String,
    pub warnings: Vec<String>,
}

/// Runs a request: compiles the fonts, writes them and the feature file the request names, and returns the answer line.
pub fn run(request_path: &str, timings: &mut Timings) -> Result<Ran, String> {
    let start = Instant::now();
    let request = parse_request(
        &std::fs::read_to_string(request_path)
            .map_err(|error| format!("{request_path}: {error}"))?,
    )?;
    let compiled = compile(&request, timings)?;
    for font in &compiled.fonts {
        write_bytes(&font.path, &font.bytes)?;
    }
    if let Some((path, text)) = &compiled.fea {
        write_bytes(path, text.as_bytes())?;
    }
    timings.record("compile_total", start);
    Ok(Ran {
        answer: answer(&compiled.fonts),
        warnings: compiled.warnings,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> Value {
        serde_json::json!({
            "format": REQUEST_FORMAT,
            "variant": "senior",
            "glyphs": [{"name": "qsPea", "bitmap": ["#"], "y_offset": 0, "advance_width": null}],
            "variation_sequences": [[65024, [[57936, "qsPea"]]]],
            "glyph_files": null,
            "glyph_names": "names.yaml",
            "layout": {"copy": "font.otf"},
            "outputs": {"regular": "R.otf", "bold": "B.otf"},
        })
    }

    #[test]
    fn a_request_reads_into_its_fields() {
        let parsed = parse_request(&request().to_string()).unwrap();
        assert_eq!(parsed.variant, Variant::Senior);
        assert_eq!(
            parsed.glyphs,
            vec![RuneGlyph {
                name: "qsPea".to_owned(),
                bitmap: vec!["#".to_owned()],
                y_offset: 0,
                advance_width: None
            }]
        );
        assert_eq!(
            parsed.variation_sequences,
            vec![(0xFE00, vec![(0xE250, "qsPea".to_owned())])]
        );
        assert_eq!(parsed.layout, LayoutSource::Copy("font.otf".to_owned()));
        assert_eq!(
            (parsed.regular.as_str(), parsed.bold.as_deref()),
            ("R.otf", Some("B.otf"))
        );
    }

    /// The layout a request compiles names its Quikscript feature code as no file, one file, or the emission's three, and the feature file's place.
    #[test]
    fn a_request_names_the_layout_it_compiles() {
        let layout = |layout: Value| {
            let mut value = request();
            value["layout"] = layout;
            parse_request(&value.to_string()).unwrap().layout
        };
        assert_eq!(layout(Value::Null), LayoutSource::None);
        assert_eq!(
            layout(serde_json::json!({"compile": {"features": null, "fea": null}})),
            LayoutSource::Compile {
                features: FeatureFiles::None,
                fea: None
            }
        );
        assert_eq!(
            layout(serde_json::json!({"compile": {"features": "j.fea", "fea": "J.fea"}})),
            LayoutSource::Compile {
                features: FeatureFiles::Text("j.fea".to_owned()),
                fea: Some("J.fea".to_owned())
            }
        );
        assert_eq!(
            layout(serde_json::json!(
                {"compile": {"features": {"substitution": "s", "cursive": "c", "kern": null}, "fea": null}}
            )),
            LayoutSource::Compile {
                features: FeatureFiles::Rune {
                    substitution: "s".to_owned(),
                    cursive: "c".to_owned(),
                    kern: None
                },
                fea: None
            }
        );
    }

    /// The emission's three texts join as `compile_font.RuneFea.text` joins them: a newline between the substitution and the cursive text whatever they hold, and the kern text after another only when it is not empty.
    #[test]
    fn the_rune_feature_text_is_its_three_texts_joined() {
        let rune = |kern: &str| Quikscript::Rune {
            substitution: "s\n".to_owned(),
            cursive: "c\n".to_owned(),
            kern: kern.to_owned(),
        };
        assert_eq!(rune("k\n").text().as_deref(), Some("s\n\nc\n\nk\n"));
        assert_eq!(rune("").text().as_deref(), Some("s\n\nc\n"));
        assert_eq!(
            Quikscript::Text("t".to_owned()).text().as_deref(),
            Some("t")
        );
        assert_eq!(Quikscript::None.text(), None);
    }

    #[test]
    fn a_request_other_than_the_docs_describe_is_refused() {
        let refused = |edit: &dyn Fn(&mut Value)| {
            let mut value = request();
            edit(&mut value);
            parse_request(&value.to_string()).unwrap_err()
        };
        assert!(refused(&|value| value["format"] = "x".into()).contains("its format is \"x\""));
        assert!(
            refused(&|value| value["variant"] = "mono".into())
                .contains("not \"senior\" or \"junior\"")
        );
        assert!(
            refused(&|value| value["glyphs"][0]["y_offset"] = true.into())
                .contains("not an integer")
        );
        assert!(
            refused(&|value| value["glyphs"][0]["bitmap"] = serde_json::json!([1]))
                .contains("not a string")
        );
        assert!(refused(&|value| value["outputs"]["bold"] = "R.otf".into()).contains("one path"));
        assert!(
            refused(&|value| value["variation_sequences"][0][0] = 0x110000.into())
                .contains("not a code point")
        );
        assert!(
            refused(&|value| {
                value["variant"] = "junior".into();
            })
            .contains("names its glyph files")
        );
        assert!(
            refused(&|value| {
                value.as_object_mut().unwrap().remove("layout");
            })
            .contains("holds the fields")
        );
        assert!(
            refused(&|value| value["layout"] = serde_json::json!({"compile": {"features": null}}))
                .contains("holds the fields")
        );
        assert!(
            refused(&|value| value["layout"] =
                serde_json::json!({"compile": {"features": 3, "fea": null}}))
            .contains("layout.compile.features")
        );
        assert!(
            refused(&|value| value["layout"] = serde_json::json!(
                {"compile": {"features": {"substitution": "s.fea", "cursive": null, "kern": null}, "fea": null}}
            ))
            .contains("layout.compile.features.cursive is null, not a string")
        );
        assert!(
            refused(&|value| value["layout"] =
                serde_json::json!({"compile": {"features": null, "fea": "B.otf"}}))
            .contains("layout.compile.fea and a font of outputs name one path")
        );
        assert!(
            refused(&|value| value["layout"] =
                serde_json::json!({"compile": {"features": null, "fea": null}, "copy": "f.otf"}))
            .contains("holds the fields")
        );
        let twice = request().to_string().replacen(
            "\"variant\":\"senior\"",
            "\"variant\":\"senior\",\"variant\":\"senior\"",
            1,
        );
        assert!(
            parse_request(&twice)
                .unwrap_err()
                .contains("holds \"variant\" twice")
        );
    }
}
