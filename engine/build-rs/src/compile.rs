//! `ams-build compile`: the font compile, from which every font this repository builds comes. A build compiles Senior inside its glyph chain's process ([`compile_from`], through the chain's `compile` field, [`crate::glyph_chain`]); `engine/pipeline/compile_exec.py` writes a request for Mono and Junior (`build_family.build_mono_and_junior`), for the scratch build and the tests that compile a font of their own, and a kern request for the review app's live kern preview. It reads the runes' glyph records from its request and the font's non-Quikscript data from the files the request names ([`crate::font_data`]), assembles the glyph order, the cmap, the outlines and the metrics ([`crate::assembly`]), writes `CFF ` ([`crate::cff_write`]) and `head`, `hhea`, `hmtx`, `maxp`, `OS/2`, `name`, `post`, `cmap` and `gasp` ([`crate::font_tables`], whose docs give every field), compiles the layout tables from the font's feature file ([`crate::latin_fea`] writes the Latin features and assembles the file, [`crate::layout`] compiles it and dispatches the settlement lookup through [`crate::pack_gsub`]), and writes Regular and, when asked, Bold, both with the one layout. Mono bundles Departure Mono's glyphs and takes its layout tables, remapped to Mono's glyph order ([`crate::departure`]).
//!
//! # The request
//!
//! `ams-build compile <request> [--timings]` reads one JSON object, [`REQUEST_FORMAT`], holding exactly these fields, no object holding a key twice:
//!
//! - `variant`: `senior`, `junior` or `mono`.
//! - `glyphs`: the runes' glyph records, each `{"name", "bitmap", "y_offset", "advance_width"}` (rows top first, a list of strings; an integer; an integer or null). For Senior they are the glyphs the glyph chain mints, under their own names, in the order the glyph chain's groups give them (the chain's `compile` field, [`crate::glyph_chain`]), each keyed by its name, a `qs` glyph as `<name>.prop` ([`crate::assembly`]); for Mono and Junior the records `build_family.family_glyphs` makes, each `name` its key in the glyph data, which each font draws from as [`crate::assembly`] says.
//! - `variation_sequences`: `[[selector, [[code point, glyph], …]], …]`, as the glyph chain answers them for Senior and `build_family.FamilyGlyphs.sequences` holds them for Mono and Junior.
//! - `glyph_files`: the glyph files to read, in the order they merge (`font_sources.font_data_paths` less its last entry), or null for a Senior compile of runes alone, named by [`crate::font_data::Metadata::senior_default`]; Mono and Junior take a list.
//! - `glyph_names`: the glyph-name map, `postscript_glyph_names.yaml`, which every compile reads.
//! - `layout`: where the layout tables come from, one of:
//!   - null, for a font with no layout tables and a `usMaxContext` of 0;
//!   - `{"compile": {"features", "fea"}}`, for the tables compiled from the font's feature file: the Latin features its glyph data gives, a blank line, and the Quikscript feature code `features` names, an empty part left out, and no layout tables when both are empty. `features` is null for no Quikscript feature code; a path, for one file holding it whole; `{"substitution", "cursive", "kern"}`, the paths of the emission's three texts ([`crate::emit`]), `kern` null when no pair is kerned, which are joined as [`Quikscript::text`] joins them; or, for Junior alone, `{"junior": {"letters", "cosmetic", "cosmetic_sets", "isolated_sets", "shorts"}}`, the parts Junior's feature code is written from ([`crate::junior`]), which it writes with the mid-word glyphs its glyph files give: `letters` each Junior Quikscript glyph and the letter it draws, `[[glyph, letter], …]` in `FamilyGlyphs.letters`' order; `cosmetic` each cosmetic set's substitutions, `[[set, [[letter, copy], …]], …]`; `cosmetic_sets` and `isolated_sets` the registry's features whose `overlay` is `cosmetic` and `isolated`; and `shorts` the runes of the `shorts` predicate class. `fea` is the path the feature file is written at, with a newline after it, as the `.fea` sidecar beside a built font holds it, or null to write none; none is written for a font with no feature text;
//!   - `{"copy": <font>}`, for the GDEF, GSUB and GPOS of the font at that path, as their bytes stand, and its `usMaxContext`: a font whose layout tables come from another font as they stand, which `tests/compile.rs` compiles to hold the other tables apart from the layout;
//!   - `{"departure": <font>}`, Mono's and only Mono's: the font at that path is Departure Mono, whose glyphs Mono bundles and whose GDEF, GSUB and GPOS it takes remapped to its own glyph order ([`crate::departure`]), with the `usMaxContext` the remapped tables give.
//!
//!   Regular and Bold take the same layout.
//! - `outputs`: `{"regular": <path>, "bold": <path> or null}`, two different paths, neither the feature file's.
//!
//! The Quikscript feature code reaches the compile as files here. A caller that holds the emission's texts in this process hands them over in memory instead ([`compile_with`] takes a [`Quikscript`]), and the request's `features` is then not read.
//!
//! A request whose `format` is [`crate::kern_compile::KERN_REQUEST_FORMAT`] is a kern request instead: it names fonts this compile wrote and a new rune kern text, and the fonts are written again with their rune kern lookups recompiled from that text and every other table as it stands ([`crate::kern_compile`], whose docs give the request, what it keeps and its refusals). Its answer is this one's.
//!
//! # What it writes
//!
//! Every font is assembled and written in memory before any file is written, so a run that fails writes nothing. Then the paths of Regular, Bold and the feature file are checked: each names a regular file or one still to be made in a directory that exists, a path that ends in `/`, `/.` or `/..` naming none, and no two name one file, whatever their spelling (a hard link, or `X.otf` and `x.otf` on a case-insensitive file system). Each is then written to a temporary file of its own beside its path, unless the file at its path holds the same bytes already, which leaves it in place, as `output_sink.write_output(…, keep_if_equal=True)` does; once every write has succeeded each is renamed over its path, so a path holds its old bytes or its new ones whole whatever stops the run, and a run refused by the checks or by a write replaces nothing. Only a file system that changes under the run can fail a rename after some have been made ([`write_files`]). The same request writes the same bytes on every run: no clock, no hash map's order reaches them. A run that is killed before its renames leaves its temporary files (`.<name>.ams-build-<pid>-<index>.tmp`); the next run that writes into that directory removes each one no process holds locked once it is older than a few seconds ([`remove_abandoned`]).
//!
//! A compile builds the layout whole on every run, about 1.4 s on the shipped Senior; a kern request recompiles only the rune kern lookups of a font this compile wrote ([`crate::kern_compile`]).
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-compile/1", "fonts": [...]}` ([`ANSWER_FORMAT`]), one entry per font written, Regular first: `{"style", "path", "glyphs", "bytes", "tables"}`, `tables` each table's `[tag, length]` in file order. A warning of the feature compiler goes to stderr as a `[warn] the feature text: …` line. With `--timings`, `[t] <stage> <secs>s` lines go to stderr after it, in the format `engine/tools/console.py` defines, to the millisecond: `compile_read` (the request, the glyph files, the feature files and Departure Mono), `compile_assembly`, then for Mono `compile_departure` (Departure Mono's layout tables remapped and serialized), for a layout it compiles `compile_feature_text` (the Latin features and the feature file), `compile_features` (the feature compiler), `compile_pack` (the dispatch and `usMaxContext`, with what the dispatch wrote after it: the lookups dispatched, their nested lookups, the rules their buckets hold, and the pieces, format-2 subtables and rules kept whole the outer and nested lookups hold) and `compile_layout_write` (the layout tables' serializer), then `compile_write` and `compile_total`.
//!
//! # Errors
//!
//! A request that is not what these docs describe, a file that cannot be read, a glyph file or glyph-name map [`crate::font_data`] refuses, a font [`crate::assembly`] refuses, a Latin kern rule or a glyph's `kerning` name [`crate::latin_fea`] refuses, a feature file [`crate::layout`] refuses (its first error by line and column), a lookup [`crate::pack_gsub`] refuses, a layout font read-fonts cannot read, and a table that cannot hold what it must exit 1 with `ams-build: ` and a one-line message on stderr, and nothing on stdout.

use std::fmt::Write as _;
use std::time::Instant;

use read_fonts::TableProvider;
use serde_json::Value;
use write_fonts::types::Tag;

use crate::assembly::{self, RuneGlyph, Variant};
use crate::departure;
use crate::font_data::{self, FontSources};
use crate::font_tables::{self, FontSpec, LAYOUT_TAGS, Layout, declared};
use crate::glyph_chain::{object, shape};
use crate::junior::{self, JuniorCode};
use crate::kern_compile;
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
const JUNIOR_FIELDS: &[&str] = &[
    "letters",
    "cosmetic",
    "cosmetic_sets",
    "isolated_sets",
    "shorts",
];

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
    /// No file: Junior's feature code, written from its parts ([`crate::junior`]).
    Junior(JuniorCode),
}

/// The Quikscript feature code a font compiles after its Latin features, in memory: what [`FeatureFiles`] names, read, or what the emission holds when it hands its texts to the compile in one process.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Quikscript {
    /// None.
    None,
    /// One text: a hand-written feature code, as the scratch build and the tests that compile a font of their own hand over.
    Text(String),
    /// The rune feature text in the emission's three texts ([`crate::emit`]), `kern` empty when no pair is kerned.
    Rune {
        substitution: String,
        cursive: String,
        kern: String,
    },
    /// Junior's feature code from its parts ([`crate::junior`]), written once the glyph files give the mid-word glyphs.
    Junior(JuniorCode),
}

impl Quikscript {
    /// The code as one text (for the emission's three: the substitution, a newline, the cursive text, and when the kern text is not empty a newline and it; Junior's written with the mid-word glyphs `midword`), or `None` for none.
    pub fn text(&self, midword: &[String]) -> Option<String> {
        match self {
            Quikscript::None => None,
            Quikscript::Junior(code) => Some(junior::feature_code(code, midword)),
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
            FeatureFiles::Junior(code) => Quikscript::Junior(code.clone()),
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
    /// Mono's: Departure Mono at this path, whose glyphs Mono bundles and whose layout tables it takes remapped ([`crate::departure`]).
    Departure(String),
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
        "mono" => Variant::Mono,
        other => {
            return Err(format!(
                "variant is {other:?}, not \"senior\", \"junior\" or \"mono\""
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
    if variant != Variant::Senior && glyph_files.is_none() {
        return Err(format!(
            "a {} compile names its glyph files",
            variant.label()
        ));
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
                Value::Object(fields) if fields.contains_key("junior") => {
                    if variant != Variant::Junior {
                        return Err(format!(
                            "layout.compile.features names Junior's feature code for a {} compile",
                            variant.label()
                        ));
                    }
                    let junior = &object(
                        &compile["features"],
                        "layout.compile.features",
                        &["junior"],
                    )?["junior"];
                    FeatureFiles::Junior(junior_code(junior)?)
                }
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
        Value::Object(fields) if fields.contains_key("departure") => LayoutSource::Departure(
            text(
                &object(&top["layout"], "layout", &["departure"])?["departure"],
                "layout.departure",
            )?
            .to_owned(),
        ),
        layout => LayoutSource::Copy(
            text(&object(layout, "layout", &["copy"])?["copy"], "layout.copy")?.to_owned(),
        ),
    };
    if (variant == Variant::Mono) != matches!(layout, LayoutSource::Departure(_)) {
        return Err(
            "a mono compile takes its layout from Departure Mono (`layout.departure`), and no other compile does".to_owned(),
        );
    }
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

/// The pairs a list of two-string lists holds, in order.
fn string_pairs(value: &Value, what: &str) -> Result<Vec<(String, String)>, String> {
    list(value, what)?
        .iter()
        .map(|pair| match list(pair, what)? {
            [a, b] => Ok((text(a, what)?.to_owned(), text(b, what)?.to_owned())),
            _ => Err(format!(
                "{what} holds an entry other than a pair of strings"
            )),
        })
        .collect()
}

fn strings(value: &Value, what: &str) -> Result<Vec<String>, String> {
    list(value, what)?
        .iter()
        .map(|item| text(item, what).map(str::to_owned))
        .collect()
}

/// A request's `layout.compile.features.junior` ([`JuniorCode`]'s fields; the module docs).
fn junior_code(value: &Value) -> Result<JuniorCode, String> {
    let what = "layout.compile.features.junior";
    let fields = object(value, what, JUNIOR_FIELDS)?;
    let mut cosmetic = Vec::new();
    for entry in list(&fields["cosmetic"], &format!("{what}.cosmetic"))? {
        let [tag, pairs] = list(entry, &format!("{what}.cosmetic"))? else {
            return Err(format!(
                "{what}.cosmetic holds an entry other than [set, pairs]"
            ));
        };
        cosmetic.push((
            text(tag, &format!("{what}.cosmetic"))?.to_owned(),
            string_pairs(pairs, &format!("{what}.cosmetic"))?,
        ));
    }
    Ok(JuniorCode {
        letters: string_pairs(&fields["letters"], &format!("{what}.letters"))?,
        cosmetic,
        cosmetic_sets: strings(&fields["cosmetic_sets"], &format!("{what}.cosmetic_sets"))?,
        isolated_sets: strings(&fields["isolated_sets"], &format!("{what}.isolated_sets"))?,
        shorts: strings(&fields["shorts"], &format!("{what}.shorts"))?,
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

/// The layout tables of the font at `path` and its `usMaxContext` (0 for an `OS/2` before version 2), or an error for one the font's directory places past the file's end.
pub fn copy_layout(path: &str) -> Result<Layout, String> {
    let data = std::fs::read(path).map_err(|error| format!("{path}: {error}"))?;
    let font = read_fonts::FontRef::new(&data).map_err(|error| format!("{path}: {error}"))?;
    let tables = LAYOUT_TAGS
        .iter()
        .filter_map(|tag| {
            declared(&font, *tag)
                .map(|data| data.map(|data| (*tag, data.to_vec())))
                .transpose()
        })
        .collect::<Result<_, _>>()
        .map_err(|error| format!("{path}: {error}"))?;
    let max_context = match font.os2() {
        Ok(os2) => os2.us_max_context().unwrap_or(0),
        Err(error) => return Err(format!("{path}: OS/2: {error}")),
    };
    Ok(Layout {
        tables,
        max_context,
        names: Vec::new(),
    })
}

/// The `[t]` lines a run records, each a stage, its seconds, and what follows them on its line, if anything.
#[derive(Default)]
pub struct Timings {
    lines: Vec<(&'static str, f64, String)>,
}

impl Timings {
    /// Records a stage that began at `since` and ends now.
    pub fn record(&mut self, label: &'static str, since: Instant) {
        self.lines
            .push((label, since.elapsed().as_secs_f64(), String::new()));
    }

    /// Records a stage of `seconds` measured elsewhere.
    pub fn push(&mut self, label: &'static str, seconds: f64) {
        self.lines.push((label, seconds, String::new()));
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

/// Compiles the fonts a request asks for, in memory, a layout it compiles taking `quikscript` for its Quikscript feature code and reading no file for it. `start` is when the run began reading.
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
    compile_from(
        request,
        &names,
        sources.as_ref(),
        quikscript,
        timings,
        start,
    )
}

/// Compiles the fonts a request asks for, as [`compile_with`] does, over the glyph-name map and glyph files a caller has read already (`names` from the request's `glyph_names`, `sources` from its `glyph_files`, none when it names none): the entry of the glyph chain, which reads them before its emission, whose namer dot takes the mid-word glyphs they give ([`crate::glyph_chain`]).
pub fn compile_from(
    request: &Request,
    names: &font_data::GlyphNames,
    sources: Option<&FontSources>,
    quikscript: &Quikscript,
    timings: &mut Timings,
    start: Instant,
) -> Result<Compiled, String> {
    let copied = match &request.layout {
        LayoutSource::Copy(path) => Some(copy_layout(path)?),
        _ => None,
    };
    let departure = match &request.layout {
        LayoutSource::Departure(path) => {
            let metadata = sources
                .as_ref()
                .map(|sources| &sources.metadata)
                .ok_or("a mono compile names its glyph files")?;
            Some(departure::read(path, metadata.pixel_size)?)
        }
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
            sources,
            names,
            bold,
            departure.as_ref(),
        )?);
    }
    timings.record("compile_assembly", assembling);

    let mut warnings = Vec::new();
    let mut fea = None;
    let layout = match (&request.layout, copied) {
        (LayoutSource::Compile { fea: fea_path, .. }, _) => {
            let featuring = Instant::now();
            let (metadata, data) = assembly::glyph_data(request.variant, &request.glyphs, sources);
            let latin = latin_fea::latin_fea(
                &assembly::proportional_records(&data),
                sources.map(|sources| &sources.kerning),
                metadata.pixel_size,
            )?;
            let midword = match quikscript {
                Quikscript::Junior(_) => sources
                    .as_ref()
                    .map(|sources| junior::midword_glyphs(sources, names))
                    .unwrap_or_default(),
                _ => Vec::new(),
            };
            let text = latin_fea::assemble(&latin, quikscript.text(&midword).as_deref());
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
        (LayoutSource::Departure(_), _) => {
            let remapping = Instant::now();
            let order: Vec<&str> = assembled[0]
                .glyphs
                .iter()
                .map(|glyph| glyph.name.as_str())
                .collect();
            let layout = departure
                .as_ref()
                .expect("read with the request")
                .layout(&order)?;
            timings.record("compile_departure", remapping);
            layout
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

/// The temporary file an output is written to before it is renamed over its path: beside the path, named for it, this process and the output's place among the run's outputs (`index`), so no two outputs of one run share one.
pub(crate) fn staging_path(path: &str, index: usize) -> std::path::PathBuf {
    let path = std::path::Path::new(path);
    let name = path
        .file_name()
        .map_or_else(String::new, |name| name.to_string_lossy().into_owned());
    path.with_file_name(format!(
        ".{name}.ams-build-{}-{index}.tmp",
        std::process::id()
    ))
}

/// The process id a staged temporary's file name carries ([`staging_path`]: `.<name>.ams-build-<pid>-<index>.tmp`), or `None` for a name of another form.
fn staged_pid(name: &str) -> Option<u32> {
    let rest = name.strip_prefix('.')?.strip_suffix(".tmp")?;
    let (_, tail) = rest.rsplit_once(".ams-build-")?;
    let (pid, index) = tail.split_once('-')?;
    if pid.is_empty() || index.is_empty() || !index.bytes().all(|byte| byte.is_ascii_digit()) {
        return None;
    }
    pid.parse().ok()
}

/// Whether a file name is of the form [`staging_path`] gives a temporary, of this process or another: [`write_files`] writes and renames its own beside the paths it writes, and removes a stopped run's.
pub(crate) fn is_staged_name(name: &str) -> bool {
    staged_pid(name).is_some()
}

/// How long a staged temporary of another process stays untouched before [`remove_abandoned`] may take it for abandoned: a run creates and locks its temporaries within microseconds of each other and renames them within the second, so an older one that no process holds locked is a stopped run's.
const ABANDONED_AFTER: std::time::Duration = std::time::Duration::from_secs(10);

/// Removes, from each directory `paths` write into, the staged temporaries of other processes that a stopped run left ([`staging_path`]'s names): each one older than [`ABANDONED_AFTER`] that no process holds locked, since a run holds each of its temporaries locked until it renames it ([`write_files`]) and a process's locks go with it. A temporary that cannot be read or removed is left, as one of this process is.
fn remove_abandoned(paths: &[&str]) {
    let own = std::process::id();
    let mut directories: Vec<std::path::PathBuf> = Vec::new();
    for path in paths {
        let directory = std::path::Path::new(path)
            .parent()
            .filter(|parent| !parent.as_os_str().is_empty())
            .unwrap_or(std::path::Path::new("."))
            .to_path_buf();
        if !directories.contains(&directory) {
            directories.push(directory);
        }
    }
    for directory in directories {
        let Ok(entries) = std::fs::read_dir(&directory) else {
            continue;
        };
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if staged_pid(&name).is_none_or(|pid| pid == own) {
                continue;
            }
            let path = entry.path();
            let old = std::fs::symlink_metadata(&path)
                .and_then(|meta| meta.modified())
                .ok()
                .and_then(|modified| modified.elapsed().ok())
                .is_some_and(|age| age >= ABANDONED_AFTER);
            if old
                && let Ok(file) = std::fs::File::open(&path)
                && file.try_lock().is_ok()
            {
                let _ = std::fs::remove_file(&path);
            }
        }
    }
}

/// The file an output names, for telling two outputs that are one file apart whatever their spelling: a file that exists by its device and inode, and one still to be made by its directory's device and inode and its name case-folded, since a case-insensitive file system holds `X.otf` and `x.otf` as one file (on a case-sensitive one this takes two new files that differ only in case for one, and refuses them).
#[derive(PartialEq, Eq)]
enum Identity {
    Existing(u64, u64),
    New(u64, u64, String),
}

/// The [`Identity`] of the file at `path`, or why it cannot be written: a path that exists and is not a regular file (a directory, a symbolic link), or that names no file (`X.otf/`, `X.otf/.`) or whose directory does not exist.
fn identity(path: &str) -> Result<Identity, String> {
    use std::os::unix::fs::MetadataExt;
    let target = std::path::Path::new(path);
    match std::fs::symlink_metadata(target) {
        Ok(meta) if meta.file_type().is_file() => Ok(Identity::Existing(meta.dev(), meta.ino())),
        Ok(_) => Err(format!("{path} is not a regular file")),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // `file_name` passes over a `/` or `/.` at the end, which a rename to the path does not.
            let last = path.rsplit('/').next();
            let name = target
                .file_name()
                .filter(|name| name.to_str() == last)
                .ok_or_else(|| format!("{path} names no file"))?
                .to_string_lossy()
                .to_lowercase();
            let directory = target
                .parent()
                .filter(|parent| !parent.as_os_str().is_empty())
                .unwrap_or(std::path::Path::new("."));
            let meta = std::fs::metadata(directory).map_err(|error| format!("{path}: {error}"))?;
            if !meta.is_dir() {
                return Err(format!(
                    "{path}: {} is not a directory",
                    directory.display()
                ));
            }
            Ok(Identity::New(meta.dev(), meta.ino(), name))
        }
        Err(error) => Err(format!("{path}: {error}")),
    }
}

/// Writes each file whose bytes the file at its path does not hold already, as `output_sink.write_output(…, keep_if_equal=True)` leaves a file that does, replacing every one or none. Before anything is written, every path must name a regular file or a file still to be made in a directory that exists, and no two paths may name one file ([`identity`]); a run that fails these replaces nothing. Then each file is written to a temporary file of its own beside its path ([`staging_path`]), and once every write has succeeded each is renamed over its path, so each path holds its old bytes or its new ones whole whatever stops the run. A write that fails removes the temporary files written and replaces nothing. After the checks, a rename fails only when the file system changes under the run (a path made a directory, a directory removed); the renames before it stand, and the temporary files left are removed. First it removes the temporaries a stopped run of another process left beside the paths ([`remove_abandoned`]); each temporary of this run is held locked from its creation until the renames are done.
pub fn write_files(files: &[(&str, &[u8])]) -> Result<(), String> {
    let mut seen: Vec<(Identity, &str)> = Vec::new();
    for (path, _) in files {
        let found = identity(path)?;
        if let Some((_, other)) = seen.iter().find(|(known, _)| *known == found) {
            return Err(format!("{other} and {path} name one file"));
        }
        seen.push((found, path));
    }
    remove_abandoned(&files.iter().map(|(path, _)| *path).collect::<Vec<_>>());
    let mut staged: Vec<(std::path::PathBuf, &str)> = Vec::new();
    // Each temporary stays open and locked until the renames are done, so another run's `remove_abandoned` leaves it alone.
    let mut open: Vec<std::fs::File> = Vec::new();
    let remove = |staged: &[(std::path::PathBuf, &str)]| {
        for (temporary, _) in staged {
            let _ = std::fs::remove_file(temporary);
        }
    };
    for (index, (path, bytes)) in files.iter().enumerate() {
        if std::fs::read(path).is_ok_and(|held| held == *bytes) {
            continue;
        }
        let temporary = staging_path(path, index);
        let written = std::fs::File::create(&temporary).and_then(|mut file| {
            file.lock()?;
            std::io::Write::write_all(&mut file, bytes)?;
            Ok(file)
        });
        match written {
            Ok(file) => open.push(file),
            Err(error) => {
                remove(&staged);
                let _ = std::fs::remove_file(&temporary);
                return Err(format!("{path}: {error}"));
            }
        }
        staged.push((temporary, path));
    }
    for (at, (temporary, path)) in staged.iter().enumerate() {
        if let Err(error) = std::fs::rename(temporary, path) {
            remove(&staged[at..]);
            return Err(format!("{path}: {error}"));
        }
    }
    drop(open);
    Ok(())
}

/// The answer's `fonts`: one entry for each font written, `{"style", "path", "glyphs", "bytes", "tables"}`, in order.
pub fn font_entries(fonts: &[Font]) -> Value {
    fonts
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
        .collect()
}

/// The answer line for the fonts written.
pub fn answer(fonts: &[Font]) -> String {
    let document = serde_json::json!({"format": ANSWER_FORMAT, "fonts": font_entries(fonts)});
    format!("{document}\n")
}

/// What a run answers with: the answer line for stdout, and the feature compiler's warnings, each one line.
pub struct Ran {
    pub answer: String,
    pub warnings: Vec<String>,
}

/// Runs a request: compiles the fonts, writes them and the feature file the request names, and returns the answer line. A kern request ([`crate::kern_compile`]) recompiles the fonts it names instead.
pub fn run(request_path: &str, timings: &mut Timings) -> Result<Ran, String> {
    let start = Instant::now();
    let input = std::fs::read_to_string(request_path)
        .map_err(|error| format!("{request_path}: {error}"))?;
    let format = serde_json::from_str::<Value>(&input)
        .ok()
        .and_then(|value| {
            value
                .get("format")
                .and_then(Value::as_str)
                .map(str::to_owned)
        });
    if format.as_deref() == Some(kern_compile::KERN_REQUEST_FORMAT) {
        unique_keys(&input).map_err(|error| {
            format!(
                "not an {} request: {error}",
                kern_compile::KERN_REQUEST_FORMAT
            )
        })?;
        return kern_compile::run(&input, timings, start);
    }
    let request = parse_request(&input)?;
    let compiled = compile(&request, timings)?;
    let mut files: Vec<(&str, &[u8])> = compiled
        .fonts
        .iter()
        .map(|font| (font.path.as_str(), font.bytes.as_slice()))
        .collect();
    if let Some((path, text)) = &compiled.fea {
        files.push((path.as_str(), text.as_bytes()));
    }
    write_files(&files)?;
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

    /// A staged temporary's name gives its process; another name gives none.
    #[test]
    fn a_staged_temporary_names_its_process() {
        assert_eq!(staged_pid(".R.otf.ams-build-4242-0.tmp"), Some(4242));
        assert_eq!(
            staging_path("dir/R.otf", 3)
                .file_name()
                .and_then(|name| staged_pid(&name.to_string_lossy())),
            Some(std::process::id())
        );
        for other in [
            "R.otf",
            ".R.otf.ams-build-x-0.tmp",
            ".R.otf.ams-build-1-.tmp",
            "R.otf.ams-build-1-0.tmp",
            ".R.otf.ams-build-1-0",
        ] {
            assert_eq!(staged_pid(other), None, "{other}");
        }
    }

    /// A write removes the temporaries another process's stopped run left beside its paths, but not one younger than [`ABANDONED_AFTER`], one a process holds locked, or a file of another name.
    #[test]
    fn a_write_removes_the_temporaries_a_stopped_run_left() {
        let directory =
            std::env::temp_dir().join(format!("ams-build-abandoned-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).unwrap();
        let aged = |name: &str| {
            let path = directory.join(name);
            let file = std::fs::File::create(&path).unwrap();
            file.set_modified(std::time::SystemTime::now() - ABANDONED_AFTER * 2)
                .unwrap();
            path
        };
        let abandoned = aged(".R.otf.ams-build-999999999-0.tmp");
        let held = aged(".B.otf.ams-build-999999998-1.tmp");
        let lock = std::fs::File::open(&held).unwrap();
        lock.lock().unwrap();
        let other = aged("notes.tmp");
        let young = directory.join(".R.otf.ams-build-999999997-0.tmp");
        std::fs::write(&young, b"").unwrap();
        let regular = directory.join("R.otf");
        write_files(&[(regular.to_str().unwrap(), b"font")]).unwrap();
        assert_eq!(std::fs::read(&regular).unwrap(), b"font");
        assert!(!abandoned.exists());
        assert!(held.exists() && other.exists() && young.exists());
        drop(lock);
        let _ = std::fs::remove_dir_all(&directory);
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

    /// Junior's feature code's parts read into their fields, in their order, and a Mono request names Departure Mono.
    #[test]
    fn a_junior_request_names_its_parts_and_a_mono_request_departure_mono() {
        let mut value = request();
        value["variant"] = "junior".into();
        value["glyph_files"] = serde_json::json!(["g.yaml"]);
        value["layout"] = serde_json::json!({"compile": {"features": {"junior": {
            "letters": [["qsTea.half", "qsTea"], ["qsTea", "qsTea"]],
            "cosmetic": [["ss06", [["qsTea", "qsTea.ss06"]]]],
            "cosmetic_sets": ["ss06"],
            "isolated_sets": ["ss10"],
            "shorts": ["qsTea"],
        }}, "fea": "J.fea"}});
        let pair = |a: &str, b: &str| (a.to_owned(), b.to_owned());
        assert_eq!(
            parse_request(&value.to_string()).unwrap().layout,
            LayoutSource::Compile {
                features: FeatureFiles::Junior(JuniorCode {
                    letters: vec![pair("qsTea.half", "qsTea"), pair("qsTea", "qsTea")],
                    cosmetic: vec![("ss06".to_owned(), vec![pair("qsTea", "qsTea.ss06")])],
                    cosmetic_sets: vec!["ss06".to_owned()],
                    isolated_sets: vec!["ss10".to_owned()],
                    shorts: vec!["qsTea".to_owned()],
                }),
                fea: Some("J.fea".to_owned()),
            }
        );
        value["variant"] = "mono".into();
        value["layout"] = serde_json::json!({"departure": "reference/DepartureMono-Regular.otf"});
        let parsed = parse_request(&value.to_string()).unwrap();
        assert_eq!(parsed.variant, Variant::Mono);
        assert_eq!(
            parsed.layout,
            LayoutSource::Departure("reference/DepartureMono-Regular.otf".to_owned())
        );
    }

    /// The emission's three texts join as the rune feature text the `.fea` sidecar holds: a newline between the substitution and the cursive text whatever they hold, and the kern text after another only when it is not empty.
    #[test]
    fn the_rune_feature_text_is_its_three_texts_joined() {
        let rune = |kern: &str| Quikscript::Rune {
            substitution: "s\n".to_owned(),
            cursive: "c\n".to_owned(),
            kern: kern.to_owned(),
        };
        assert_eq!(rune("k\n").text(&[]).as_deref(), Some("s\n\nc\n\nk\n"));
        assert_eq!(rune("").text(&[]).as_deref(), Some("s\n\nc\n"));
        assert_eq!(
            Quikscript::Text("t".to_owned()).text(&[]).as_deref(),
            Some("t")
        );
        assert_eq!(Quikscript::None.text(&[]), None);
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
            refused(&|value| value["variant"] = "sans".into())
                .contains("not \"senior\", \"junior\" or \"mono\"")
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
        let mono = "a mono compile takes its layout from Departure Mono (`layout.departure`), and no other compile does";
        assert_eq!(
            refused(&|value| {
                value["variant"] = "mono".into();
                value["glyph_files"] = serde_json::json!(["g.yaml"]);
            }),
            mono
        );
        assert_eq!(
            refused(&|value| value["layout"] = serde_json::json!({"departure": "d.otf"})),
            mono
        );
        assert_eq!(
            refused(&|value| {
                value["variant"] = "mono".into();
                value["layout"] = serde_json::json!({"departure": "d.otf"});
            }),
            "a mono compile names its glyph files"
        );
        assert_eq!(
            refused(&|value| value["layout"] = serde_json::json!(
                {"compile": {"features": {"junior": {"letters": [], "cosmetic": [], "cosmetic_sets": [], "isolated_sets": [], "shorts": []}}, "fea": null}}
            )),
            "layout.compile.features names Junior's feature code for a senior compile"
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
