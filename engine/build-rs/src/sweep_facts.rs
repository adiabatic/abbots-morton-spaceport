//! `ams-build sweep-facts`: the facts file every `ams-sweep sweep-font` unit reads for a font (`Facts` in `engine/sweep-rs/src/sweep.rs`), as `engine/tools/sweep_exec.py`'s `sweep_facts` writes it, from a build directory's tables, the compiled font and the kern assignment beside it. It mints the settled cells as the glyph chain does ([`crate::mint`]), reads the font's glyph order, advances and outline classes ([`font`]), and writes the facts byte for byte as Python's `json.dumps(facts, separators=(",", ":"))` does. Its caller is `engine/tools/sweep_facts_exec.py`, which writes the request and reads the answer for `engine/tools/sweep_facts_parity.py` and the engine suite's `engine/test_sweep_facts_parity.py`; the conformance gate and the deep sweep write their facts through `sweep_exec.sweep_facts`.
//!
//! # The request
//!
//! One JSON object, [`REQUEST_FORMAT`], holding exactly these fields, no object in it holding a key twice:
//!
//! - `inputs` and `tables`: the glyph chain's fields of those names ([`crate::glyph_chain`]), the stamp every windows head must carry and each settlement configuration's windows head, head file and join table, read as the glyph chain reads them ([`crate::tables::read_table`]). An empty list mints no cell, and the facts then carry no anchors, as `sweep_facts` writes them with no glyphs.
//! - `cosmetic`: the glyph chain's field of that name, each modeled rune's `cosmetic:` records, which the spec dump leaves out.
//! - `font`: the compiled font's path.
//! - `kern_classes`: the path of the kern assignment the font was compiled from (`kern-classes.json`, `conform.load_kern_sides`), or null for facts that carry none, so the sweep checks no kerned advance.
//! - `output`: the path the facts are written at.
//!
//! # The facts
//!
//! One line of compact JSON and a newline, its keys in this order, `format` ([`FACTS_FORMAT`]) first:
//!
//! - `glyphs`, `advances` and `outlines`: the font's glyph order, and each glyph's `hmtx` advance and outline class ([`font`]);
//! - `anchors`: null when no cell was minted; otherwise each glyph's `[entry, exit]`, each `[x, y]` in font units, `((x + INK_X_OFFSET) * PIXEL, y * PIXEL)` of the minted cell's anchor (`conform.anchors_in_font_units`), or null, both null for a glyph that is no minted cell's;
//! - `kern`: null, or `{"leading", "following", "values"}`: the assignment's sides by glyph name in the file's order, and each facing pair `[leading side, following side, value]` in its order, the value the file's pixels times `PIXEL`;
//! - `boundary_glyphs`: `labels.BOUNDARY_GLYPH_NAMES`, sorted ([`BOUNDARY_GLYPH_NAMES`]);
//! - `splitters`: the code points of the registry's boundary tokens that split runs, ascending, each once (`conform.splitting_boundary_chars`);
//! - `alphabet`: the modeled runes' code points and the boundary tokens', ascending (`labels.spec_alphabet`);
//! - `cells`: each minted cell's `[label, glyph name]` in label order (`settle.cell_label`, the name the cell was minted under);
//! - `overlay`: null for a registry that marks no feature `overlay: isolated`; otherwise `{"features", "labels"}`, those features sorted and the glyph each alphabet symbol renders as under them (`sweep_exec.overlay_facts`): a letter's `.ss10` copy, a boundary token's own glyph, the label the kernel gives its cell (`ams_kernel::types::cell_label`);
//! - `cosmetic`: for each of [`COSMETIC_CONFIGS`] whose features differ from the features it settles under (its features less the registry's `overlay: cosmetic` sets, less any feature the registry does not know), `[features, renames]`: its features sorted, and each minted cell glyph a `cosmetic:` record among those features redraws, `[glyph, copy]` sorted, the copy the glyph's name and the record's feature joined by `.` (`sweep_exec.cosmetic_facts`, `model.cosmetic_renames`).
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": ANSWER_FORMAT, "glyphs": <the font's glyph count>, "cells": <the minted cells' count>}` ([`ANSWER_FORMAT`]), once the facts are written; exit 0. The facts are written to a staging file beside `output`, its name and `.partial` ([`STAGING_SUFFIX`]), and renamed over it, so a run that fails or is cut short leaves the file at `output` as it was; a regular file a cut-short run left at the staging path is overwritten, and anything else there is refused. With `--timings`, one `[t] <stage> <secs>s` line for each stage that ran goes to stderr after the answer, in the format `engine/tools/console.py` defines: `sweep_facts_read` (the request and the spec), `sweep_facts_kern` when the request names a kern assignment, `glyph_minting` (the tables and the minting), `sweep_facts_font`, `sweep_facts_write`, and `sweep_facts_total`.
//!
//! # Errors
//!
//! Each exits 1 with `ams-build: ` and a one-line message on stderr, nothing on stdout and no facts written: a request that is not what these docs describe; a spec, a table or a file that does not read; an `output` that names, by its file's device and inode whatever its spelling, one of the files the facts are read from (the spec, the request, the font, the kern assignment, a table's head, head file or join table), or whose staging file does; a font the facts do not read ([`font`]'s refusals, `<font>: <reason>`), every font but one the build crate's compile writes among them; a kern assignment out of shape, `<path>: not a ams-kern-classes/2 document`, as `conform.load_kern_sides` refuses one of another format, with what is wrong after a colon for any other shape (not exactly `format`, `leading`, `following` and `values`; a side that is not a string; a pair that is not two side names and an integer, or that is given twice); a minted cell's glyph the font lacks, where the font and the tables are not one build's; a minted cell's anchor past the 64-bit integers the facts hold in font units, naming the cell and the field; a cell a stage of the minting refuses; and an alphabet symbol the overlay cannot label, in `settle.tokens_from_codepoints`' words. A usage mistake exits 2 with nothing on stdout and, on stderr, `ams-build: ` and the line naming it, if any, then [`USAGE`]: a missing or extra positional, and a flag the subcommand does not spell. The binary's entry hands this module every argument after `sweep-facts` ([`main`]), and its own usage does not list the subcommand.

use std::fmt::Write as _;
use std::io::Write as _;
use std::process::ExitCode;
use std::time::Instant;

use ams_kernel::hash::HashMap;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_breaks::ISOLATED_OVERLAY;
use ams_kernel::types::{TokenKind, boundary_cell, cell_label};
use ams_spec::load::COSMETIC_OVERLAY;
use serde_json::Value;

use crate::emit_gpos::{INK_X_OFFSET, PIXEL};
use crate::glyph_chain::{list, mapping, name, object, shape, strings, text};
use crate::kern_inventory::STAGING_SUFFIX;
use crate::kern_stage::CLASSES_FORMAT;
use crate::mint::{self, CosmeticRecord, Extras, Records};
use crate::pyjson::push_string;
use crate::tables::{self, TablePaths};
use crate::view::View;

use self::font::FontHalf;

pub mod font;

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-sweep-facts-request/1";
/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-sweep-facts-answer/1";
/// `sweep_exec.FACTS_FORMAT`, which `sweep.rs`'s `FACTS_FORMAT` reads.
pub const FACTS_FORMAT: &str = "ams-sweep-facts/2";
/// `conform.COSMETIC_CONFIGS`.
pub const COSMETIC_CONFIGS: [&str; 2] = ["ss06", "ss06+ss07"];
/// `sorted(labels.BOUNDARY_GLYPH_NAMES)`.
pub const BOUNDARY_GLYPH_NAMES: [&str; 4] = [
    "periodcentered",
    "periodcentered.lowered",
    "space",
    "uni200C",
];
/// `model.SS10_COPY_SUFFIX`, which [`crate::mint`] writes into each ss10 copy's name.
const SS10_COPY_SUFFIX: &str = ".ss10";

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "inputs",
    "tables",
    "cosmetic",
    "font",
    "kern_classes",
    "output",
];
const TABLE_FIELDS: &[&str] = &["config", "head", "head_file", "joins"];
const COSMETIC_FIELDS: &[&str] = &["feature", "stance", "bitmap", "y_offset"];
const KERN_FIELDS: &[&str] = &["format", "leading", "following", "values"];

/// The usage line a usage mistake writes after the line naming it.
pub const USAGE: &str = "usage: ams-build sweep-facts <spec> <request> [--timings]";

/// The subcommand's entry, from the arguments after its name: a usage mistake writes the line naming it, if any, and [`USAGE`] to stderr and exits 2, an error writes `ams-build: ` and its message and exits 1, and a run that answers exits 0.
pub fn main(rest: &[String]) -> ExitCode {
    match plan(rest) {
        Err(line) => {
            if let Some(line) = line {
                eprintln!("ams-build: {line}");
            }
            eprintln!("{USAGE}");
            ExitCode::from(2)
        }
        Ok(plan) => match run(&plan) {
            Ok(()) => ExitCode::SUCCESS,
            Err(message) => {
                eprintln!("ams-build: {message}");
                ExitCode::from(1)
            }
        },
    }
}

/// What `sweep-facts` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub spec: &'a str,
    pub request: &'a str,
    pub timings: bool,
}

/// Reads `sweep-facts`' arguments: the spec and the request, and `--timings`, given once or more. A usage mistake is `Err` with the line naming it, if any.
pub fn plan(rest: &[String]) -> Result<Plan<'_>, Option<String>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut timings = false;
    for argument in rest {
        match argument.as_str() {
            "--timings" => timings = true,
            _ if argument.starts_with('-') => {
                return Err(Some(format!("unknown flag {argument}")));
            }
            _ => positionals.push(argument),
        }
    }
    let [spec, request] = positionals.as_slice() else {
        return Err(None);
    };
    Ok(Plan {
        spec,
        request,
        timings,
    })
}

/// One parsed request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub inputs: String,
    pub tables: Vec<TablePaths>,
    pub cosmetic: Vec<(String, Vec<CosmeticRecord>)>,
    pub font: String,
    pub kern_classes: Option<String>,
    pub output: String,
}

/// Refuses JSON text that does not parse or whose objects hold a key twice, which `serde_json::Value` would take the last of.
fn unique_keys(input: &str) -> Result<(), String> {
    let mut reader = serde_json::Deserializer::from_str(input);
    serde::Deserializer::deserialize_any(&mut reader, unique::Unique)
        .and_then(|_| reader.end())
        .map_err(|error| error.to_string())
}

/// A JSON document read only to refuse an object that holds a key twice.
mod unique {
    use std::fmt;

    use serde::de::{self, Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};

    use ams_kernel::hash::HashSet;

    /// Any JSON value, each object in it holding every key once.
    pub struct Unique;

    impl<'de> Deserialize<'de> for Unique {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            deserializer.deserialize_any(Unique)
        }
    }

    impl<'de> Visitor<'de> for Unique {
        type Value = Unique;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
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
            let mut keys: HashSet<String> = HashSet::default();
            while let Some(key) = map.next_key::<String>()? {
                if !keys.insert(key.clone()) {
                    return Err(de::Error::custom(format!("an object holds {key:?} twice")));
                }
                map.next_value::<Unique>()?;
            }
            Ok(Unique)
        }
    }
}

fn integer(value: &Value, what: &str) -> Result<i64, String> {
    match value {
        Value::Number(number) => number
            .as_i64()
            .ok_or_else(|| format!("{what} is {number}, not an integer within 64 bits")),
        other => Err(format!("{what} is {}, not an integer", shape(other))),
    }
}

/// Parses one request, as the module docstring says.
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
    let mut tables: Vec<TablePaths> = Vec::new();
    for (at, item) in list(&top["tables"], "tables")?.iter().enumerate() {
        let what = format!("tables[{at}]");
        let entry = object(item, &what, TABLE_FIELDS)?;
        let paths = TablePaths {
            config: name(&entry["config"], &format!("{what}.config"))?,
            head: name(&entry["head"], &format!("{what}.head"))?,
            head_file: name(&entry["head_file"], &format!("{what}.head_file"))?,
            joins: name(&entry["joins"], &format!("{what}.joins"))?,
        };
        if tables.iter().any(|held| held.config == paths.config) {
            return Err(format!(
                "{what} lists the configuration {} a second time",
                paths.config
            ));
        }
        tables.push(paths);
    }
    let mut cosmetic = Vec::new();
    for (rune, records) in mapping(&top["cosmetic"], "cosmetic")? {
        let mut read = Vec::new();
        for (at, item) in list(records, &format!("cosmetic.{rune}"))?
            .iter()
            .enumerate()
        {
            let what = format!("cosmetic.{rune}[{at}]");
            let record = object(item, &what, COSMETIC_FIELDS)?;
            read.push(CosmeticRecord {
                feature: name(&record["feature"], &format!("{what}.feature"))?,
                stance: name(&record["stance"], &format!("{what}.stance"))?,
                bitmap: strings(&record["bitmap"], &format!("{what}.bitmap"))?,
                y_offset: integer(&record["y_offset"], &format!("{what}.y_offset"))?,
            });
        }
        if read.is_empty() {
            return Err(format!(
                "cosmetic.{rune} lists no record, where a rune with none is left out"
            ));
        }
        cosmetic.push((rune.clone(), read));
    }
    let kern_classes = match &top["kern_classes"] {
        Value::Null => None,
        other => Some(name(other, "kern_classes")?),
    };
    Ok(Request {
        inputs: name(&top["inputs"], "inputs")?,
        tables,
        cosmetic,
        font: name(&top["font"], "font")?,
        kern_classes,
        output: name(&top["output"], "output")?,
    })
}

/// The kern assignment the font was compiled from, `conform.KernSides`, in the file's order: each glyph's leading side and following side, and each facing pair's value in font units.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct KernSides {
    pub leading: Vec<(String, String)>,
    pub following: Vec<(String, String)>,
    pub values: Vec<(String, String, i64)>,
}

/// Reads `kern-classes.json`'s text, as the module docs' errors say; `path` names it in a refusal.
pub fn read_kern_classes(input: &str, path: &str) -> Result<KernSides, String> {
    let refuse = |what: Option<String>| match what {
        None => format!("{path}: not a {CLASSES_FORMAT} document"),
        Some(what) => format!("{path}: not a {CLASSES_FORMAT} document: {what}"),
    };
    unique_keys(input).map_err(|error| refuse(Some(error)))?;
    let value: Value =
        serde_json::from_str(input).map_err(|error| refuse(Some(error.to_string())))?;
    if value.get("format").and_then(Value::as_str) != Some(CLASSES_FORMAT) {
        return Err(refuse(None));
    }
    let document =
        object(&value, "the document", KERN_FIELDS).map_err(|error| refuse(Some(error)))?;
    let sides = |key: &str| -> Result<Vec<(String, String)>, String> {
        mapping(&document[key], key)?
            .iter()
            .map(|(glyph, side)| {
                Ok((
                    glyph.clone(),
                    text(side, &format!("{key}.{glyph}"))?.to_owned(),
                ))
            })
            .collect()
    };
    let leading = sides("leading").map_err(|error| refuse(Some(error)))?;
    let following = sides("following").map_err(|error| refuse(Some(error)))?;
    let mut values: Vec<(String, String, i64)> = Vec::new();
    let mut seen: HashMap<(String, String), usize> = HashMap::default();
    for (at, item) in list(&document["values"], "values")
        .map_err(|error| refuse(Some(error)))?
        .iter()
        .enumerate()
    {
        let what = format!("values[{at}]");
        let triple = list(item, &what).map_err(|error| refuse(Some(error)))?;
        let [lead, follow, by] = triple else {
            return Err(refuse(Some(format!(
                "{what} holds {} items, where it holds a leading side, a following side and a value",
                triple.len()
            ))));
        };
        let lead = text(lead, &format!("{what}[0]")).map_err(|error| refuse(Some(error)))?;
        let follow = text(follow, &format!("{what}[1]")).map_err(|error| refuse(Some(error)))?;
        let by = integer(by, &format!("{what}[2]")).map_err(|error| refuse(Some(error)))?;
        let value = by
            .checked_mul(PIXEL)
            .ok_or_else(|| refuse(Some(format!("{what}[2] is {by}, past any kern"))))?;
        if let Some(earlier) = seen.insert((lead.to_owned(), follow.to_owned()), at) {
            return Err(refuse(Some(format!(
                "{what} gives the pair of values[{earlier}] a second time"
            ))));
        }
        values.push((lead.to_owned(), follow.to_owned(), value));
    }
    Ok(KernSides {
        leading,
        following,
        values,
    })
}

fn push_list<T>(
    out: &mut String,
    items: impl IntoIterator<Item = T>,
    mut push: impl FnMut(&mut String, T),
) {
    out.push('[');
    for (position, item) in items.into_iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        push(out, item);
    }
    out.push(']');
}

fn push_strings<'s>(out: &mut String, items: impl IntoIterator<Item = &'s str>) {
    push_list(out, items, push_string);
}

fn push_point(out: &mut String, point: Option<(i64, i64)>) {
    match point {
        None => out.push_str("null"),
        Some((x, y)) => {
            let _ = write!(out, "[{x},{y}]");
        }
    }
}

/// The minted cell `label`'s `field` anchor in font units, `conform.anchors_in_font_units`' conversion, or the refusal of one past the 64-bit integers the facts hold, naming the cell and the field.
fn in_font_units(
    anchor: Option<(i64, i64)>,
    label: &str,
    field: &str,
) -> Result<Option<(i64, i64)>, String> {
    let Some((x, y)) = anchor else {
        return Ok(None);
    };
    let converted = x
        .checked_add(INK_X_OFFSET)
        .and_then(|x| x.checked_mul(PIXEL))
        .zip(y.checked_mul(PIXEL));
    converted.map(Some).ok_or_else(|| {
        format!(
            "the settled cell {label}'s {field} anchor ({x}, {y}) is past the 64-bit integers the facts hold in font units"
        )
    })
}

/// The features a configuration token names, `labels.features_for_config`.
fn config_features(config: &str) -> Vec<&str> {
    if config == "default" {
        Vec::new()
    } else {
        config.split('+').collect()
    }
}

/// The overlay's features and each alphabet symbol's label.
type Overlay = (Vec<String>, Vec<String>);

/// A glyph's entry and exit anchors in font units.
type Anchors = (Option<(i64, i64)>, Option<(i64, i64)>);

/// A cosmetic configuration's features and its renames, each `(glyph, copy)`.
type Cosmetic = (Vec<String>, Vec<(String, String)>);

/// The overlay's part of the facts, `sweep_exec.overlay_facts`, or `None` for a registry that marks no feature `overlay: isolated`; a symbol the tokenizer refuses is the error, in its words.
fn overlay_facts(view: View<'_>, alphabet: &[i64]) -> Result<Option<Overlay>, String> {
    let mut features: Vec<String> = view
        .overlay_features(ISOLATED_OVERLAY)
        .into_iter()
        .map(str::to_owned)
        .collect();
    if features.is_empty() {
        return Ok(None);
    }
    features.sort_unstable();
    let registry = view.index.registry();
    let mut boundaries: HashMap<i64, &str> = HashMap::default();
    for (token, info) in &registry.boundary_tokens {
        boundaries.insert(info.codepoint, view.text(*token));
    }
    let mut families: HashMap<i64, &str> = HashMap::default();
    for (family, info) in &registry.families {
        if let Some(codepoint) = info.codepoint {
            families.insert(codepoint, view.text(*family));
        }
    }
    let mut labels = Vec::with_capacity(alphabet.len());
    for codepoint in alphabet {
        if let Some(kind) = boundaries.get(codepoint) {
            let token = match TokenKind::from_text(kind) {
                Some(token @ (TokenKind::Space | TokenKind::Zwnj | TokenKind::NamerDot)) => token,
                _ => {
                    return Err(format!(
                        "U+{codepoint:04X} ({kind}) is a boundary token no glyph renders"
                    ));
                }
            };
            labels.push(cell_label(
                view.index,
                &boundary_cell(view.index.vocab(), token),
            ));
            continue;
        }
        let family = families
            .get(codepoint)
            .ok_or_else(|| format!("U+{codepoint:04X} is not in the registry"))?;
        if view.rune(family).is_none() {
            return Err(format!(
                "U+{codepoint:04X} ({family}) is registered but not modeled in this spec"
            ));
        }
        labels.push(format!("{family}{SS10_COPY_SUFFIX}"));
    }
    Ok(Some((features, labels)))
}

/// Each cosmetic configuration's part of the facts, `sweep_exec.cosmetic_facts`: its features sorted and its renames sorted.
fn cosmetic_facts(view: View<'_>, extras: &Extras, cells: &Records) -> Vec<Cosmetic> {
    let cosmetic = view.overlay_features(COSMETIC_OVERLAY);
    let known = view.features();
    let mut entries = Vec::new();
    for config in COSMETIC_CONFIGS {
        let mut features = config_features(config);
        features.sort_unstable();
        features.dedup();
        let settles = features
            .iter()
            .all(|feature| !cosmetic.contains(feature) && known.contains(feature));
        if settles {
            continue;
        }
        let mut renames: Vec<(String, String)> = cells
            .iter()
            .filter_map(|(cell, record)| {
                mint::cosmetic_record(extras, cell, &features).map(|drawing| {
                    (
                        record.name.clone(),
                        format!("{}.{}", record.name, drawing.feature),
                    )
                })
            })
            .collect();
        renames.sort_unstable();
        entries.push((
            features
                .iter()
                .map(|feature| (*feature).to_owned())
                .collect(),
            renames,
        ));
    }
    entries
}

/// The refusal of a font that lacks a minted cell's glyph, which a font compiled from other tables than the cells' lacks, or `None`.
pub fn missing_glyph(cells: &Records, font: &FontHalf) -> Option<String> {
    let held: std::collections::HashSet<&str> = font.glyphs.iter().map(String::as_str).collect();
    cells
        .iter()
        .find(|(_, record)| !held.contains(record.name.as_str()))
        .map(|(_, record)| {
            format!(
                "it has no glyph {}, the glyph a settled cell of these tables is minted as: the font and these tables are not one build's",
                record.name
            )
        })
}

/// The facts' text, its trailing newline included, as the module docs say: over the spec, the minted cells, the request's `cosmetic` records, the font half and the kern assignment. An alphabet symbol the overlay cannot label is the error.
pub fn facts(
    view: View<'_>,
    cells: &Records,
    extras: &Extras,
    font: &FontHalf,
    kern: Option<&KernSides>,
) -> Result<String, String> {
    let mut labeled: Vec<(String, &str)> = Vec::with_capacity(cells.len());
    let mut anchored: HashMap<&str, Anchors> = HashMap::default();
    for (cell, record) in cells {
        let label = view.label(cell)?;
        anchored.insert(
            record.name.as_str(),
            (
                in_font_units(record.entry, &label, "entry")?,
                in_font_units(record.exit, &label, "exit")?,
            ),
        );
        labeled.push((label, record.name.as_str()));
    }
    labeled.sort_unstable();
    let registry = view.index.registry();
    let mut splitters: Vec<i64> = registry
        .boundary_tokens
        .iter()
        .filter(|(_, token)| token.splits_runs)
        .map(|(_, token)| token.codepoint)
        .collect();
    splitters.sort_unstable();
    splitters.dedup();
    let mut alphabet: Vec<i64> = view
        .runes()
        .filter_map(|(_, rune)| rune.codepoint)
        .chain(
            registry
                .boundary_tokens
                .iter()
                .map(|(_, token)| token.codepoint),
        )
        .collect();
    alphabet.sort_unstable();
    let overlay = overlay_facts(view, &alphabet)?;

    let mut out = String::with_capacity(64 * font.glyphs.len() + 64 * cells.len());
    out.push_str("{\"format\":");
    push_string(&mut out, FACTS_FORMAT);
    out.push_str(",\"glyphs\":");
    push_strings(&mut out, font.glyphs.iter().map(String::as_str));
    out.push_str(",\"advances\":");
    push_list(&mut out, &font.advances, |out, advance| {
        let _ = write!(out, "{advance}");
    });
    out.push_str(",\"outlines\":");
    push_list(&mut out, &font.outlines, |out, class| {
        let _ = write!(out, "{class}");
    });
    out.push_str(",\"anchors\":");
    if cells.is_empty() {
        out.push_str("null");
    } else {
        push_list(&mut out, &font.glyphs, |out, glyph| {
            let (entry, exit) = anchored
                .get(glyph.as_str())
                .copied()
                .unwrap_or((None, None));
            out.push('[');
            push_point(out, entry);
            out.push(',');
            push_point(out, exit);
            out.push(']');
        });
    }
    out.push_str(",\"kern\":");
    match kern {
        None => out.push_str("null"),
        Some(kern) => {
            for (key, sides) in [
                ("{\"leading\":", &kern.leading),
                (",\"following\":", &kern.following),
            ] {
                out.push_str(key);
                out.push('{');
                for (position, (glyph, side)) in sides.iter().enumerate() {
                    if position > 0 {
                        out.push(',');
                    }
                    push_string(&mut out, glyph);
                    out.push(':');
                    push_string(&mut out, side);
                }
                out.push('}');
            }
            out.push_str(",\"values\":");
            push_list(&mut out, &kern.values, |out, (lead, follow, value)| {
                out.push('[');
                push_string(out, lead);
                out.push(',');
                push_string(out, follow);
                let _ = write!(out, ",{value}]");
            });
            out.push('}');
        }
    }
    out.push_str(",\"boundary_glyphs\":");
    push_strings(&mut out, BOUNDARY_GLYPH_NAMES);
    out.push_str(",\"splitters\":");
    push_list(&mut out, &splitters, |out, codepoint| {
        let _ = write!(out, "{codepoint}");
    });
    out.push_str(",\"alphabet\":");
    push_list(&mut out, &alphabet, |out, codepoint| {
        let _ = write!(out, "{codepoint}");
    });
    out.push_str(",\"cells\":");
    push_list(&mut out, &labeled, |out, (label, glyph)| {
        push_strings(out, [label.as_str(), glyph]);
    });
    out.push_str(",\"overlay\":");
    match &overlay {
        None => out.push_str("null"),
        Some((features, labels)) => {
            out.push_str("{\"features\":");
            push_strings(&mut out, features.iter().map(String::as_str));
            out.push_str(",\"labels\":");
            push_strings(&mut out, labels.iter().map(String::as_str));
            out.push('}');
        }
    }
    out.push_str(",\"cosmetic\":");
    push_list(
        &mut out,
        cosmetic_facts(view, extras, cells),
        |out, (features, renames)| {
            out.push('[');
            push_strings(out, features.iter().map(String::as_str));
            out.push(',');
            push_list(out, &renames, |out, (glyph, copy)| {
                push_strings(out, [glyph.as_str(), copy.as_str()]);
            });
            out.push(']');
        },
    );
    out.push_str("}\n");
    Ok(out)
}

/// The stage timings `--timings` reports.
#[derive(Default)]
struct Timings {
    lines: Vec<(&'static str, f64)>,
}

impl Timings {
    fn record(&mut self, label: &'static str, since: Instant) {
        self.lines.push((label, since.elapsed().as_secs_f64()));
    }

    fn text(&self) -> String {
        let mut out = String::new();
        for (label, seconds) in &self.lines {
            let _ = writeln!(out, "[t] {label} {seconds:.1}s");
        }
        out
    }
}

fn read_index(path: &str) -> Result<SpecIndex, String> {
    let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    let spec = ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{path}: {error}"))?;
    Ok(SpecIndex::new(spec))
}

/// Runs the subcommand as the module docstring says, writing the answer and then the timings when asked.
pub fn run(plan: &Plan<'_>) -> Result<(), String> {
    let mut timings = Timings::default();
    let started = Instant::now();
    let result = run_timed(plan, &mut timings);
    timings.record("sweep_facts_total", started);
    let answer = result?;
    let mut stdout = std::io::stdout().lock();
    stdout
        .write_all(answer.as_bytes())
        .and_then(|()| stdout.flush())
        .map_err(|error| format!("stdout: {error}"))?;
    if plan.timings {
        let mut stderr = std::io::stderr().lock();
        stderr
            .write_all(timings.text().as_bytes())
            .and_then(|()| stderr.flush())
            .map_err(|error| format!("stderr: {error}"))?;
    }
    Ok(())
}

/// A file's device and inode, or `None` for a path that names no file.
fn identity(path: &str) -> Option<(u64, u64)> {
    use std::os::unix::fs::MetadataExt as _;
    std::fs::metadata(path)
        .ok()
        .map(|meta| (meta.dev(), meta.ino()))
}

/// The refusal of an `output`, or of its staging file, that names one of the files the facts are read from, whatever its spelling: each is compared with them by device and inode, the file a link or another case of its name reaches included.
fn output_names_an_input(plan: &Plan<'_>, request: &Request) -> Option<String> {
    let mut inputs: Vec<(&str, &str)> = vec![
        ("the spec", plan.spec),
        ("the request", plan.request),
        ("font", &request.font),
    ];
    if let Some(path) = &request.kern_classes {
        inputs.push(("kern_classes", path));
    }
    for paths in &request.tables {
        inputs.push(("a table's head", &paths.head));
        inputs.push(("a table's head file", &paths.head_file));
        inputs.push(("a table's join table", &paths.joins));
    }
    let staging = format!("{}{STAGING_SUFFIX}", request.output);
    for written in [request.output.as_str(), staging.as_str()] {
        let Some(found) = identity(written) else {
            continue;
        };
        if let Some((what, path)) = inputs
            .iter()
            .find(|(_, path)| identity(path) == Some(found))
        {
            return Some(format!(
                "output, {}, names the file of {what}, {path}, which the facts are read from",
                request.output
            ));
        }
    }
    None
}

/// Writes `bytes` at `output` through a staging file beside it, its name and [`STAGING_SUFFIX`], renamed over it, so a write that fails or is cut short leaves the file there as it was; the staging file is removed when the write fails. A regular file at the staging path, which a run that was cut short leaves, is overwritten; anything else there (a directory, a symbolic link, which the write would follow and the rename move over the output) is refused before anything is written, as [`crate::compile::write_files`] refuses its destinations.
fn write_staged(output: &str, bytes: &[u8]) -> Result<(), String> {
    let staging = format!("{output}{STAGING_SUFFIX}");
    if let Ok(found) = std::fs::symlink_metadata(&staging)
        && !found.file_type().is_file()
    {
        return Err(format!("{staging} is not a regular file"));
    }
    if let Err(error) =
        std::fs::write(&staging, bytes).and_then(|()| std::fs::rename(&staging, output))
    {
        let _ = std::fs::remove_file(&staging);
        return Err(format!("{output}: {error}"));
    }
    Ok(())
}

fn run_timed(plan: &Plan<'_>, timings: &mut Timings) -> Result<String, String> {
    let reading = Instant::now();
    let text = std::fs::read_to_string(plan.request)
        .map_err(|error| format!("{}: {error}", plan.request))?;
    let request = parse_request(&text).map_err(|error| format!("{}: {error}", plan.request))?;
    drop(text);
    if let Some(refusal) = output_names_an_input(plan, &request) {
        return Err(format!("{}: {refusal}", plan.request));
    }
    let index = read_index(plan.spec)?;
    let view = View::new(&index);
    timings.record("sweep_facts_read", reading);

    let kern = match &request.kern_classes {
        None => None,
        Some(path) => {
            let kerning = Instant::now();
            let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
            let sides = read_kern_classes(&text, path)?;
            timings.record("sweep_facts_kern", kerning);
            Some(sides)
        }
    };

    let minting = Instant::now();
    let mut reachable = Vec::new();
    for paths in &request.tables {
        let (table, _, _) = tables::read_table(paths, &request.inputs, None)?;
        reachable.extend(table.cells);
    }
    let cells = mint::mint_cells(view, reachable.iter())?;
    drop(reachable);
    timings.record("glyph_minting", minting);

    let reading_font = Instant::now();
    let data =
        std::fs::read(&request.font).map_err(|error| format!("{}: {error}", request.font))?;
    let half = font::read(&data).map_err(|error| format!("{}: {error}", request.font))?;
    drop(data);
    if let Some(refusal) = missing_glyph(&cells, &half) {
        return Err(format!("{}: {refusal}", request.font));
    }
    timings.record("sweep_facts_font", reading_font);

    let writing = Instant::now();
    let extras = Extras {
        cosmetic: request.cosmetic,
        ..Extras::default()
    };
    let document = facts(view, &cells, &extras, &half, kern.as_ref())?;
    write_staged(&request.output, document.as_bytes())?;
    timings.record("sweep_facts_write", writing);
    Ok(format!(
        "{{\"format\":\"{ANSWER_FORMAT}\",\"glyphs\":{},\"cells\":{}}}\n",
        half.glyphs.len(),
        cells.len()
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    #[test]
    fn the_arguments_are_the_spec_the_request_and_the_timings_flag() {
        let rest = words(&["spec.json", "request.json", "--timings", "--timings"]);
        assert_eq!(
            plan(&rest).unwrap(),
            Plan {
                spec: "spec.json",
                request: "request.json",
                timings: true
            }
        );
        assert_eq!(plan(&words(&["spec.json"])).unwrap_err(), None);
        assert_eq!(plan(&words(&["a", "b", "c"])).unwrap_err(), None);
        assert_eq!(
            plan(&words(&["a", "b", "--help"])).unwrap_err(),
            Some("unknown flag --help".to_owned())
        );
    }

    fn request(change: impl FnOnce(&mut serde_json::Map<String, Value>)) -> String {
        let mut top = serde_json::json!({
            "format": REQUEST_FORMAT,
            "inputs": "stamp",
            "tables": [{"config": "default", "head": "h", "head_file": "f", "joins": "j"}],
            "cosmetic": {"qsOwe": [{"feature": "ss06", "stance": "sole", "bitmap": ["#"], "y_offset": 0}]},
            "font": "Senior-Regular.otf",
            "kern_classes": null,
            "output": "facts.json",
        });
        change(top.as_object_mut().unwrap());
        top.to_string()
    }

    #[test]
    fn a_request_reads_into_its_fields() {
        let read = parse_request(&request(|_| {})).unwrap();
        assert_eq!(read.inputs, "stamp");
        assert_eq!(read.tables[0].joins, "j");
        assert_eq!(read.cosmetic[0].0, "qsOwe");
        assert_eq!(read.cosmetic[0].1[0].bitmap, vec!["#".to_owned()]);
        assert_eq!(read.kern_classes, None);
        let kerned = parse_request(&request(|top| {
            top.insert("kern_classes".into(), "kern-classes.json".into());
        }))
        .unwrap();
        assert_eq!(kerned.kern_classes.as_deref(), Some("kern-classes.json"));
    }

    #[test]
    fn a_request_out_of_shape_is_refused_naming_what() {
        let cases: Vec<(String, &str)> = vec![
            (
                request(|top| {
                    top.remove("output");
                }),
                "the request holds the fields [\"cosmetic\", \"font\", \"format\", \"inputs\", \"kern_classes\", \"tables\"], where it holds exactly [\"cosmetic\", \"font\", \"format\", \"inputs\", \"kern_classes\", \"output\", \"tables\"]",
            ),
            (
                request(|top| {
                    top.insert("format".into(), "x".into());
                }),
                "not an ams-sweep-facts-request/1 request: its format is \"x\"",
            ),
            (
                request(|top| {
                    top.insert("font".into(), "".into());
                }),
                "font is empty",
            ),
            (
                request(|top| {
                    top.insert("kern_classes".into(), 3.into());
                }),
                "kern_classes is a number, not a string",
            ),
            (
                request(|top| {
                    top.insert("cosmetic".into(), serde_json::json!({"qsOwe": []}));
                }),
                "cosmetic.qsOwe lists no record, where a rune with none is left out",
            ),
            (
                request(|top| {
                    top.insert("tables".into(), serde_json::json!([{"config": "default", "head": "h", "head_file": "f", "joins": "j"}, {"config": "default", "head": "h", "head_file": "f", "joins": "j"}]));
                }),
                "tables[1] lists the configuration default a second time",
            ),
            (
                "{\"format\": 1, \"format\": 2}".to_owned(),
                "not an ams-sweep-facts-request/1 request: an object holds \"format\" twice at line 1 column 22",
            ),
        ];
        for (input, message) in cases {
            assert_eq!(parse_request(&input).unwrap_err(), message);
        }
    }

    #[test]
    fn a_kern_assignment_reads_in_its_order_with_its_values_in_font_units() {
        let input = r#"{"format": "ams-kern-classes/2", "leading": {"b": "L2", "a": "L1"}, "following": {"a": "F1"}, "values": [["L2", "F1", -1], ["L1", "F1", 0]]}"#;
        let sides = read_kern_classes(input, "k.json").unwrap();
        assert_eq!(
            sides.leading,
            vec![
                ("b".to_owned(), "L2".to_owned()),
                ("a".to_owned(), "L1".to_owned())
            ]
        );
        assert_eq!(
            sides.values,
            vec![
                ("L2".to_owned(), "F1".to_owned(), -50),
                ("L1".to_owned(), "F1".to_owned(), 0)
            ]
        );
    }

    #[test]
    fn a_kern_assignment_out_of_shape_is_refused_in_load_kern_sides_words() {
        let cases = [
            (
                r#"{"format": "ams-kern-classes/1", "leading": {}, "following": {}, "values": []}"#,
                "k.json: not a ams-kern-classes/2 document",
            ),
            (r#"[1]"#, "k.json: not a ams-kern-classes/2 document"),
            (
                r#"{"format": "ams-kern-classes/2", "leading": {}, "following": {}}"#,
                "k.json: not a ams-kern-classes/2 document: the document holds the fields [\"following\", \"format\", \"leading\"], where it holds exactly [\"following\", \"format\", \"leading\", \"values\"]",
            ),
            (
                r#"{"format": "ams-kern-classes/2", "leading": {"a": 1}, "following": {}, "values": []}"#,
                "k.json: not a ams-kern-classes/2 document: leading.a is a number, not a string",
            ),
            (
                r#"{"format": "ams-kern-classes/2", "leading": {}, "following": {}, "values": [["L", "F"]]}"#,
                "k.json: not a ams-kern-classes/2 document: values[0] holds 2 items, where it holds a leading side, a following side and a value",
            ),
            (
                r#"{"format": "ams-kern-classes/2", "leading": {}, "following": {}, "values": [["L", "F", 1.5]]}"#,
                "k.json: not a ams-kern-classes/2 document: values[0][2] is 1.5, not an integer within 64 bits",
            ),
            (
                r#"{"format": "ams-kern-classes/2", "leading": {}, "following": {}, "values": [["L", "F", 1], ["L", "F", 2]]}"#,
                "k.json: not a ams-kern-classes/2 document: values[1] gives the pair of values[0] a second time",
            ),
        ];
        for (input, message) in cases {
            assert_eq!(
                read_kern_classes(input, "k.json").unwrap_err(),
                message,
                "{input}"
            );
        }
    }

    /// A glyph chain request over `tables` and `cosmetic`, its other fields the `letters` fixture's.
    fn chain_request(tables: &Value, cosmetic: &Value) -> String {
        let extras: Value = serde_json::from_str(include_str!(
            "../tests/fixtures/glyph-chain/letters/extras.json"
        ))
        .unwrap();
        let mut top = extras.as_object().unwrap().clone();
        top.insert("format".into(), crate::glyph_chain::REQUEST_FORMAT.into());
        top.insert("inputs".into(), "stamp".into());
        top.insert("tables".into(), tables.clone());
        top.insert("cosmetic".into(), cosmetic.clone());
        top.insert(
            "outputs".into(),
            serde_json::json!({"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null}),
        );
        top.insert("answered".into(), serde_json::json!([]));
        Value::Object(top).to_string()
    }

    /// This module reads `tables` and `cosmetic` with its own copy of the glyph chain's reading (`glyph_chain::parse_request`), whose request holds fields the facts do not read: the two give the same paths and records, and refuse each malformed entry in the same words.
    #[test]
    fn tables_and_cosmetic_read_as_the_glyph_chain_reads_them() {
        let entry = |config: &str| serde_json::json!({"config": config, "head": "h", "head_file": "f", "joins": "j"});
        let record = serde_json::json!({"feature": "ss06", "stance": "sole", "bitmap": ["#", " #"], "y_offset": -1});
        let cases = [
            (
                serde_json::json!([entry("default"), entry("ss03")]),
                serde_json::json!({"qsIt": [record.clone()], "qsPea": [record.clone(), record.clone()]}),
            ),
            (serde_json::json!([]), serde_json::json!({})),
            (serde_json::json!({}), serde_json::json!({})),
            (
                serde_json::json!([entry("default"), entry("default")]),
                serde_json::json!({}),
            ),
            (
                serde_json::json!([{"config": "default", "head": "h", "head_file": "f"}]),
                serde_json::json!({}),
            ),
            (serde_json::json!([entry("")]), serde_json::json!({})),
            (serde_json::json!([]), serde_json::json!({"qsIt": []})),
            (serde_json::json!([]), serde_json::json!({"qsIt": {}})),
            (
                serde_json::json!([]),
                serde_json::json!({"qsIt": [{"feature": "ss06", "stance": "sole", "bitmap": ["#"], "y_offset": 1.5}]}),
            ),
            (
                serde_json::json!([]),
                serde_json::json!({"qsIt": [{"feature": "ss06", "stance": "sole", "bitmap": [1], "y_offset": 0}]}),
            ),
            (
                serde_json::json!([]),
                serde_json::json!({"qsIt": [{"feature": "ss06", "stance": "sole", "bitmap": "#", "y_offset": 0}]}),
            ),
            (
                serde_json::json!([]),
                serde_json::json!({"qsIt": [{"feature": "", "stance": "sole", "bitmap": [], "y_offset": 0}]}),
            ),
            (
                serde_json::json!([]),
                serde_json::json!({"qsIt": [{"stance": "sole", "bitmap": [], "y_offset": 0}]}),
            ),
        ];
        for (tables, cosmetic) in cases {
            let chain = crate::glyph_chain::parse_request(&chain_request(&tables, &cosmetic))
                .map(|read| (read.tables, read.extras.cosmetic));
            let ours = parse_request(&request(|top| {
                top.insert("tables".into(), tables.clone());
                top.insert("cosmetic".into(), cosmetic.clone());
            }))
            .map(|read| (read.tables, read.cosmetic));
            assert_eq!(ours, chain, "{tables} {cosmetic}");
        }
    }

    #[test]
    fn the_constants_are_the_pythons() {
        let mut sorted = BOUNDARY_GLYPH_NAMES;
        sorted.sort_unstable();
        assert_eq!(sorted, BOUNDARY_GLYPH_NAMES);
        assert_eq!(config_features("default"), Vec::<&str>::new());
        assert_eq!(config_features("ss06+ss07"), vec!["ss06", "ss07"]);
        assert_eq!(
            in_font_units(Some((2, -3)), "c", "entry"),
            Ok(Some((150, -150)))
        );
        assert_eq!(in_font_units(None, "c", "exit"), Ok(None));
    }

    /// An anchor whose conversion to font units would leave an `i64` is refused naming its cell and field, where an unchecked one would wrap.
    #[test]
    fn an_anchor_past_the_facts_integers_is_refused() {
        assert_eq!(
            in_font_units(Some((i64::MAX, 0)), "qsTea.full", "exit").unwrap_err(),
            "the settled cell qsTea.full's exit anchor (9223372036854775807, 0) is past the 64-bit integers the facts hold in font units"
        );
        assert!(in_font_units(Some((0, i64::MIN / 2)), "qsTea.full", "entry").is_err());
        assert!(in_font_units(Some((i64::MAX / PIXEL - 1, 0)), "qsTea.full", "entry").is_ok());
    }

    /// The staged write puts the bytes in place and leaves no staging file; a write that fails leaves the file at the output as it was and removes the staging file.
    #[test]
    fn the_facts_are_written_through_a_staging_file() {
        let directory =
            std::env::temp_dir().join(format!("ams-sweep-facts-staged-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).unwrap();
        let output = directory.join("facts.json");
        let output = output.to_str().unwrap();
        write_staged(output, b"one\n").unwrap();
        assert_eq!(std::fs::read(output).unwrap(), b"one\n");
        assert!(!std::path::Path::new(&format!("{output}{STAGING_SUFFIX}")).exists());
        // A staging file a run left behind is overwritten.
        let staging = format!("{output}{STAGING_SUFFIX}");
        std::fs::write(&staging, b"left behind").unwrap();
        write_staged(output, b"two\n").unwrap();
        assert_eq!(std::fs::read(output).unwrap(), b"two\n");
        assert!(!std::path::Path::new(&staging).exists());
        // A symbolic link at the staging path is refused, and neither the file it names nor the output is touched.
        let elsewhere = directory.join("elsewhere");
        std::fs::write(&elsewhere, b"kept").unwrap();
        std::os::unix::fs::symlink(&elsewhere, &staging).unwrap();
        assert_eq!(
            write_staged(output, b"three\n").unwrap_err(),
            format!("{staging} is not a regular file")
        );
        assert_eq!(std::fs::read(&elsewhere).unwrap(), b"kept");
        assert_eq!(std::fs::read(output).unwrap(), b"two\n");
        std::fs::remove_file(&staging).unwrap();
        // So is a directory.
        std::fs::create_dir(&staging).unwrap();
        assert!(write_staged(output, b"three\n").is_err());
        assert_eq!(std::fs::read(output).unwrap(), b"two\n");
        std::fs::remove_dir_all(&directory).unwrap();
    }
}
