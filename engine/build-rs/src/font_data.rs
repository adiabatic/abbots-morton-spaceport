//! The font's non-Quikscript data as the compile reads it ([`crate::compile`]): the glyph files under `glyph_data/` (every `*.yaml` there but the registry, in the order `font_sources.font_data_paths` lists them) and the glyph-name map `postscript_glyph_names.yaml`, read through the spec loader's YAML reader ([`ams_spec::yaml`]) and decoded into typed records. The build's intent for the font reads the same files into records of its own, apart from this decoder ([`crate::readback_intent`]).
//!
//! # The glyph files
//!
//! A glyph file holds `---`-separated YAML documents, each a mapping whose keys are among `metadata`, `glyphs`, `kerning` and `kern_groups`. A document that is empty or null, and an empty mapping, hold nothing and are passed over; a document that is a list or any other scalar is refused, since the glyphs written under a stray `- ` would otherwise be lost from the font without a word. Within a file the last document that holds a `metadata` key decides the file's metadata, and one whose `metadata` is null or empty leaves the file with none, so the file does not replace an earlier file's. The files merge in the order given: the last file's metadata wins, and `glyphs` and the Latin `kerning` rules merge by name across documents and files, a later record replacing an earlier one in the earlier one's place. `kern_groups`, and a glyph record's `kern`, are the kern glyphs' records, which the spec loader reads and checks (`engine/spec-rs/src/kern.rs`) and no font assembly reads, so they are passed over here.
//!
//! - `metadata`: [`Metadata`]'s fields, each a string or an integer as typed there, `version` a float written in `engine/tools/bump_version.py`'s X.YYY form (`17.009`), and `copyright_year` an integer.
//! - `glyphs`: a glyph name to its record ([`GlyphDef`]), a mapping of `bitmap` (a list of strings, rows top first, `#` for ink and a space for blank), `y_offset`, `advance_width`, `top_mark_y`, `bottom_mark_y`, `top_mark_x` and `bottom_mark_x` (integers), `base`, `top` and `bottom` (glyph names, a composite's parts), `is_mark` (a boolean), `base_x_adjust` and `base_y_adjust` (a base glyph name to an integer number of pixels), `mark_base_x_adjust` and `mark_base_y_adjust` (a base glyph name to a number), `kerning` (a list of Latin kern rule names) and `kern`.
//! - `kerning`: a Latin kern rule's name to the rule ([`KernRule`]).
//!
//! A bitmap keeps the identity of the YAML node it was read from ([`BitmapId`]), so an alias (`*GRAVE`) is the same bitmap as its anchor (`&GRAVE`), as PyYAML builds one list object for both: a composite finds a combining mark's adjustments through the spacing accent whose bitmap the mark aliases ([`crate::assembly`]).
//!
//! # What it refuses
//!
//! Beside what the YAML reader refuses in each document (a tag, a leading-zero integer and the rest its module docs list), the decoder refuses a document that is a list or a scalar other than null, in the words the build's intent refuses one (`<path>: a document is not a mapping of glyphs, kern_groups, kerning, metadata`, [`crate::readback_intent`]), and, each as an error naming the file and the line: a top-level key no build reads, a key a mapping holds twice, a key that is not a string, a key a record does not define, a value of another type than its key's (a null among them, and a boolean where an integer goes), a bitmap row that holds a character other than `#` and a space, a `pixel_size`, `strikeout_thickness` or `underline_thickness` that is not positive, a `units_per_em` outside the 16 to 16,384 a `head` table may hold, a `version` not of the X.YYY form, and a glyph name that reaches no code point. After the merge it refuses a Latin kern rule that names a Quikscript glyph ([`FontSources::rules_naming_a_rune`]), metadata that lacks a field the compile reads, and a copyright that holds the `© ` the year goes after without a `copyright_year`, or a year without that copyright. PyYAML would read a later duplicate key over an earlier one and type `yes` or `1_000` otherwise; no file in the store writes either.
//!
//! # The glyph-name map
//!
//! `postscript_glyph_names.yaml` is one mapping of glyph names to code points, each an integer from 0 to U+10FFFF.

use std::collections::HashMap;
use std::rc::Rc;

use ams_spec::ordered::OrderedMap;
use ams_spec::pyvalue::Value;
use ams_spec::yaml::{Node, NodeData, compose, compose_all};

use crate::outline::stray_pixel;

/// The top-level keys a glyph file's document may hold.
pub const GLYPH_FILE_KEYS: [&str; 4] = ["metadata", "glyphs", "kerning", "kern_groups"];

/// Where a bitmap came from: the YAML node of a glyph file (the file's index among the files read, and the node's first character), which an alias shares with its anchor, a record the request carries (its index), or a Departure Mono glyph Mono bundles (its index among the glyphs drawn, [`crate::departure`]), none of which another record shares.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum BitmapId {
    File(usize, usize),
    Request(usize),
    Departure(usize),
}

/// A bitmap's rows, top first, as written, with the identity of what it was read from.
#[derive(Clone, Debug, PartialEq)]
pub struct Bitmap {
    pub id: BitmapId,
    pub rows: Rc<Vec<String>>,
}

/// One glyph record: each key the record leaves out is `None`, or false for `is_mark` and empty for `kerning`.
///
/// The glyph assembly ([`crate::assembly`]) reads `bitmap`, `y_offset`, `advance_width`, `top_mark_y` and `bottom_mark_y` (a composite's anchors), `base`, `top`, `bottom`, `is_mark`, `base_x_adjust` and `base_y_adjust`. The Latin `mark` and `kern` features ([`crate::latin_fea`]) read the rest, `top_mark_x`, `bottom_mark_x`, `mark_base_x_adjust`, `mark_base_y_adjust` and `kerning`, beside the base anchors, `is_mark`, `y_offset`, the bitmaps' sizes and the adjustments.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct GlyphDef {
    pub bitmap: Option<Bitmap>,
    pub y_offset: Option<i64>,
    pub advance_width: Option<i64>,
    pub top_mark_y: Option<i64>,
    pub bottom_mark_y: Option<i64>,
    pub top_mark_x: Option<i64>,
    pub bottom_mark_x: Option<i64>,
    pub base: Option<String>,
    pub top: Option<String>,
    pub bottom: Option<String>,
    pub is_mark: bool,
    pub base_x_adjust: Option<Vec<(String, i64)>>,
    pub base_y_adjust: Option<Vec<(String, i64)>>,
    pub mark_base_x_adjust: Option<Vec<(String, f64)>>,
    pub mark_base_y_adjust: Option<Vec<(String, f64)>>,
    pub kerning: Vec<String>,
}

impl GlyphDef {
    /// The record's bitmap rows, empty when it has none.
    pub fn rows(&self) -> &[String] {
        self.bitmap
            .as_ref()
            .map_or(&[], |bitmap| bitmap.rows.as_slice())
    }
}

/// One Latin kern rule: each selector the rule leaves out is `None`. The decoder's check that no rule names a rune glyph reads the selectors [`KernRule::named`] lists; the Latin `kern` feature reads every field ([`crate::latin_fea::kern_fea`]).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct KernRule {
    pub left: Option<Vec<String>>,
    pub right: Option<Vec<String>>,
    pub left_family: Option<Vec<String>>,
    pub right_family: Option<Vec<String>>,
    pub left_stance: Option<Vec<String>>,
    pub right_stance: Option<Vec<String>>,
    pub except_left: Option<Vec<String>>,
    pub except_right: Option<Vec<String>>,
    pub right_group: Option<String>,
    pub value: i64,
}

impl KernRule {
    /// The names of the selectors that name glyphs or glyph families in that order: a rule with a `qs` name in one of them kerns a rune glyph by name.
    fn named(&self) -> impl Iterator<Item = &String> {
        [
            &self.left,
            &self.right,
            &self.left_family,
            &self.right_family,
            &self.left_stance,
            &self.right_stance,
        ]
        .into_iter()
        .flatten()
        .flatten()
    }
}

/// The font's metadata: `glyph_data/metadata.yaml`'s, or [`Metadata::senior_default`] for a compile of runes alone.
#[derive(Clone, Debug, PartialEq)]
pub struct Metadata {
    pub font_name: String,
    /// The version as YAML reads it, a float, which the name table writes to three decimals and `head` as a 16.16 number.
    pub version: f64,
    pub units_per_em: i64,
    pub pixel_size: i64,
    pub ascender: i64,
    pub descender: i64,
    pub cap_height: i64,
    pub x_height: i64,
    /// The y of the strikeout line's top.
    pub strikeout_position: i64,
    pub strikeout_thickness: i64,
    /// The y of the underline's top, negative below the baseline.
    pub underline_position: i64,
    pub underline_thickness: i64,
    pub copyright: Option<String>,
    /// The year the copyright notice names, which the compile writes after its first `© `.
    pub copyright_year: Option<i64>,
    pub license: Option<String>,
    pub license_url: Option<String>,
    pub sample_text: Option<String>,
    pub vendor_url: Option<String>,
    pub description: Option<String>,
    pub designer: Option<String>,
    pub manufacturer: Option<String>,
}

impl Metadata {
    /// The metadata of a compile of runes alone.
    pub fn senior_default() -> Metadata {
        Metadata {
            font_name: "AbbotsMortonSpaceportSenior".to_owned(),
            version: 1.0,
            units_per_em: 550,
            pixel_size: 50,
            ascender: 550,
            descender: -150,
            cap_height: 400,
            x_height: 300,
            strikeout_position: 200,
            strikeout_thickness: 50,
            underline_position: -100,
            underline_thickness: 50,
            copyright: None,
            copyright_year: None,
            license: None,
            license_url: None,
            sample_text: None,
            vendor_url: None,
            description: None,
            designer: None,
            manufacturer: None,
        }
    }
}

/// The non-Quikscript part of the font: the metadata, the glyph records keyed as the files key them (`<name>.prop` for a proportional record), and the Latin kern rules.
#[derive(Clone, Debug)]
pub struct FontSources {
    pub metadata: Metadata,
    pub glyphs: OrderedMap<GlyphDef>,
    pub kerning: OrderedMap<KernRule>,
}

impl FontSources {
    /// The Latin kern rules that name a Quikscript glyph in a selector that names glyphs, sorted.
    pub fn rules_naming_a_rune(&self) -> Vec<&str> {
        let mut naming: Vec<&str> = self
            .kerning
            .iter()
            .filter(|(_, rule)| rule.named().any(|name| name.starts_with("qs")))
            .map(|(tag, _)| tag)
            .collect();
        naming.sort_unstable();
        naming
    }
}

/// The glyph-name map: a glyph name to its code point.
pub type GlyphNames = HashMap<String, u32>;

/// Reads the glyph-name map at `path`.
pub fn read_glyph_names(path: &str) -> Result<GlyphNames, String> {
    let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    parse_glyph_names(&text).map_err(|error| format!("{path}:{error}"))
}

/// The glyph-name map in `text`; an error is `<line>: <message>`.
pub fn parse_glyph_names(text: &str) -> Result<GlyphNames, String> {
    let Some(root) = compose(text).map_err(yaml_error)? else {
        return Ok(GlyphNames::new());
    };
    let mut names = GlyphNames::new();
    for (key, value) in pairs(&root, "the glyph-name map")? {
        let codepoint = integer(value, "a code point")?;
        let codepoint = u32::try_from(codepoint)
            .ok()
            .filter(|codepoint| *codepoint <= 0x10_FFFF)
            .ok_or_else(|| at(value, format!("{codepoint} is not a code point")))?;
        names.insert(key.to_owned(), codepoint);
    }
    Ok(names)
}

/// Reads the glyph files `paths` in order and merges them, checking each file's glyph names against `names`.
pub fn read_sources(paths: &[String], names: &GlyphNames) -> Result<FontSources, String> {
    let mut metadata: Option<Metadata> = None;
    let mut glyphs: OrderedMap<GlyphDef> = OrderedMap::new();
    let mut kerning: OrderedMap<KernRule> = OrderedMap::new();
    for (index, path) in paths.iter().enumerate() {
        let text = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
        let file = parse_glyph_file(&text, index).map_err(|error| format!("{path}:{error}"))?;
        let unnamed: Vec<&str> = file
            .glyphs
            .keys()
            .filter(|key| {
                let name = base_glyph_name(key);
                resolve_codepoint(name.split('.').next().unwrap_or(""), names).is_none()
            })
            .collect();
        if !unnamed.is_empty() {
            return Err(format!(
                "{path}: the glyph names {} reach no code point: each name, less `.prop` and any other suffix, is `uniXXXX`, `uXXXXX`, one character, or a name postscript_glyph_names.yaml maps to its code point, so add the name there or rename the glyph `uniXXXX`",
                unnamed.join(", ")
            ));
        }
        if file.metadata.is_some() {
            metadata = file.metadata;
        }
        for (key, glyph) in file.glyphs.iter() {
            glyphs.insert(key.to_owned(), glyph.clone());
        }
        for (key, rule) in file.kerning.iter() {
            kerning.insert(key.to_owned(), rule.clone());
        }
    }
    let sources = FontSources {
        metadata: metadata.ok_or("no glyph file holds the font's metadata")?,
        glyphs,
        kerning,
    };
    let naming = sources.rules_naming_a_rune();
    if !naming.is_empty() {
        return Err(format!(
            "the Latin kern rules {} name a Quikscript glyph; the runes' `kern:` blocks own every kern between rune glyphs",
            naming.join(", ")
        ));
    }
    Ok(sources)
}

/// One glyph file's documents, decoded and merged.
#[derive(Debug, Default)]
pub struct GlyphFile {
    /// The file's metadata, decided by the last document that holds a `metadata` key: `None` when none does, or that one's is null or empty.
    pub metadata: Option<Metadata>,
    pub glyphs: OrderedMap<GlyphDef>,
    pub kerning: OrderedMap<KernRule>,
}

/// Decodes one glyph file's text, the `index`-th file read, merging its documents as the module docs say; an error is `<line>: <message>`, or a space and the message for one that names no line, so a caller writes either after the file's path and a colon.
pub fn parse_glyph_file(text: &str, index: usize) -> Result<GlyphFile, String> {
    let mut file = GlyphFile::default();
    for root in compose_all(text).map_err(yaml_error)?.into_iter().flatten() {
        match &root.data {
            // A null document and an empty mapping hold nothing.
            NodeData::Scalar {
                value: Value::None, ..
            } => continue,
            NodeData::Mapping(entries) if entries.is_empty() => continue,
            NodeData::Mapping(_) => {}
            _ => {
                let mut listed = GLYPH_FILE_KEYS;
                listed.sort_unstable();
                return Err(format!(
                    " a document is not a mapping of {}",
                    listed.join(", ")
                ));
            }
        }
        let pairs = pairs(&root, "a glyph file's document")?;
        let mut unknown: Vec<&str> = pairs
            .iter()
            .map(|(key, _)| *key)
            .filter(|key| !GLYPH_FILE_KEYS.contains(key))
            .collect();
        if !unknown.is_empty() {
            unknown.sort_unstable();
            return Err(format!(
                "{}: has top-level keys no build reads: {}",
                root.line,
                unknown.join(", ")
            ));
        }
        for (key, value) in pairs {
            match key {
                "metadata" => {
                    file.metadata = match &value.data {
                        NodeData::Scalar {
                            value: Value::None, ..
                        } => None,
                        NodeData::Mapping(entries) if entries.is_empty() => None,
                        _ => Some(metadata(value)?),
                    }
                }
                "glyphs" => {
                    for (name, record) in nullable_pairs(value, "`glyphs`")? {
                        file.glyphs
                            .insert(name.to_owned(), glyph_def(record, index, name)?);
                    }
                }
                "kerning" => {
                    for (name, rule) in nullable_pairs(value, "`kerning`")? {
                        file.kerning.insert(name.to_owned(), kern_rule(rule, name)?);
                    }
                }
                _ => {}
            }
        }
    }
    Ok(file)
}

/// Whether a scalar's text is of `engine/tools/bump_version.py`'s `VERSION_FORM`, X.YYY: digits, a point and three digits.
pub fn is_version_form(text: &str) -> bool {
    text.split_once('.').is_some_and(|(whole, fraction)| {
        !whole.is_empty()
            && whole.bytes().all(|byte| byte.is_ascii_digit())
            && fraction.len() == 3
            && fraction.bytes().all(|byte| byte.is_ascii_digit())
    })
}

fn yaml_error(error: ams_spec::yaml::YamlError) -> String {
    match error.line {
        Some(line) => format!("{line}: {}", error.message),
        None => format!(" {}", error.message),
    }
}

/// An error at a node: `<line>: <message>`.
fn at(node: &Node, message: impl std::fmt::Display) -> String {
    format!("{}: {message}", node.line)
}

/// What a node is, for a message.
fn kind(node: &Node) -> &'static str {
    match &node.data {
        NodeData::Scalar { value, .. } => match value {
            Value::None => "null",
            Value::Bool(_) => "a boolean",
            Value::Int(_) => "an integer",
            Value::Float(_) => "a float",
            Value::Str(_) => "a string",
            Value::List(_) | Value::Dict(_) => "a collection",
        },
        NodeData::Sequence(_) => "a list",
        NodeData::Mapping(_) => "a mapping",
    }
}

/// A mapping's string keys with their values, in the document's order; a key that is not a string, or that the mapping holds twice, is refused.
fn pairs<'n>(node: &'n Node, what: &str) -> Result<Vec<(&'n str, &'n Node)>, String> {
    let NodeData::Mapping(entries) = &node.data else {
        return Err(at(node, format!("{what} is {}, not a mapping", kind(node))));
    };
    let mut seen: HashMap<&str, usize> = HashMap::new();
    let mut out = Vec::with_capacity(entries.len());
    for (key, value) in entries {
        let NodeData::Scalar {
            value: Value::Str(name),
            ..
        } = &key.data
        else {
            return Err(at(
                key,
                format!("a key of {what} is {}, not a string", kind(key)),
            ));
        };
        if let Some(first) = seen.insert(name.as_str(), key.line) {
            return Err(at(
                key,
                format!("the key {name:?} is already in {what}, at line {first}"),
            ));
        }
        out.push((name.as_str(), value.as_ref()));
    }
    Ok(out)
}

/// [`pairs`] of a mapping that may be written as null, which holds none.
fn nullable_pairs<'n>(node: &'n Node, what: &str) -> Result<Vec<(&'n str, &'n Node)>, String> {
    match &node.data {
        NodeData::Scalar {
            value: Value::None, ..
        } => Ok(Vec::new()),
        _ => pairs(node, what),
    }
}

fn string(node: &Node, what: &str) -> Result<String, String> {
    match &node.data {
        NodeData::Scalar {
            value: Value::Str(text),
            ..
        } => Ok(text.clone()),
        _ => Err(at(node, format!("{what} is {}, not a string", kind(node)))),
    }
}

fn integer(node: &Node, what: &str) -> Result<i64, String> {
    match &node.data {
        NodeData::Scalar {
            value: Value::Int(value),
            ..
        } => Ok(*value),
        _ => Err(at(
            node,
            format!("{what} is {}, not an integer", kind(node)),
        )),
    }
}

fn number(node: &Node, what: &str) -> Result<f64, String> {
    match &node.data {
        NodeData::Scalar {
            value: Value::Int(value),
            ..
        } => Ok(*value as f64),
        NodeData::Scalar {
            value: Value::Float(value),
            ..
        } => Ok(*value),
        _ => Err(at(node, format!("{what} is {}, not a number", kind(node)))),
    }
}

fn boolean(node: &Node, what: &str) -> Result<bool, String> {
    match &node.data {
        NodeData::Scalar {
            value: Value::Bool(value),
            ..
        } => Ok(*value),
        _ => Err(at(node, format!("{what} is {}, not a boolean", kind(node)))),
    }
}

fn strings(node: &Node, what: &str) -> Result<Vec<String>, String> {
    let NodeData::Sequence(items) = &node.data else {
        return Err(at(node, format!("{what} is {}, not a list", kind(node))));
    };
    items
        .iter()
        .map(|item| string(item, &format!("an item of {what}")))
        .collect()
}

/// A line's thickness, at least one unit.
fn thickness(node: &Node, what: &str) -> Result<i64, String> {
    let units = integer(node, what)?;
    if units <= 0 {
        return Err(at(
            node,
            format!("{what} is {units}, and a line is at least one unit thick"),
        ));
    }
    Ok(units)
}

fn metadata(node: &Node) -> Result<Metadata, String> {
    let mut found = Metadata {
        font_name: String::new(),
        version: f64::NAN,
        units_per_em: 0,
        pixel_size: 0,
        ascender: 0,
        descender: 0,
        cap_height: 0,
        x_height: 0,
        strikeout_position: 0,
        strikeout_thickness: 0,
        underline_position: 0,
        underline_thickness: 0,
        copyright: None,
        copyright_year: None,
        license: None,
        license_url: None,
        sample_text: None,
        vendor_url: None,
        description: None,
        designer: None,
        manufacturer: None,
    };
    let mut required: Vec<&str> = vec![
        "font_name",
        "version",
        "units_per_em",
        "pixel_size",
        "ascender",
        "descender",
        "cap_height",
        "x_height",
        "strikeout_position",
        "strikeout_thickness",
        "underline_position",
        "underline_thickness",
    ];
    for (key, value) in pairs(node, "`metadata`")? {
        let what = format!("`metadata.{key}`");
        required.retain(|name| *name != key);
        match key {
            "font_name" => found.font_name = string(value, &what)?,
            "version" => match &value.data {
                NodeData::Scalar {
                    text,
                    value: Value::Float(version),
                } if version.is_finite() => {
                    if !is_version_form(text) {
                        return Err(at(
                            value,
                            format!(
                                "{what} is written {text}, not in the X.YYY form engine/tools/bump_version.py writes (`17.009`)"
                            ),
                        ));
                    }
                    found.version = *version;
                }
                _ => {
                    return Err(at(value, format!("{what} is {}, not a float", kind(value))));
                }
            },
            "units_per_em" => {
                found.units_per_em = integer(value, &what)?;
                if !(16..=16_384).contains(&found.units_per_em) {
                    return Err(at(
                        value,
                        format!(
                            "{what} is {}, and a font has 16 to 16,384 units per em",
                            found.units_per_em
                        ),
                    ));
                }
            }
            "pixel_size" => {
                found.pixel_size = integer(value, &what)?;
                if found.pixel_size <= 0 {
                    return Err(at(
                        value,
                        format!(
                            "{what} is {}, and a pixel is at least one unit wide",
                            found.pixel_size
                        ),
                    ));
                }
            }
            "ascender" => found.ascender = integer(value, &what)?,
            "descender" => found.descender = integer(value, &what)?,
            "cap_height" => found.cap_height = integer(value, &what)?,
            "x_height" => found.x_height = integer(value, &what)?,
            "strikeout_position" => found.strikeout_position = integer(value, &what)?,
            "strikeout_thickness" => found.strikeout_thickness = thickness(value, &what)?,
            "underline_position" => found.underline_position = integer(value, &what)?,
            "underline_thickness" => found.underline_thickness = thickness(value, &what)?,
            "copyright" => found.copyright = Some(string(value, &what)?),
            "copyright_year" => found.copyright_year = Some(integer(value, &what)?),
            "license" => found.license = Some(string(value, &what)?),
            "license_url" => found.license_url = Some(string(value, &what)?),
            "sample_text" => found.sample_text = Some(string(value, &what)?),
            "vendor_url" => found.vendor_url = Some(string(value, &what)?),
            "description" => found.description = Some(string(value, &what)?),
            "designer" => found.designer = Some(string(value, &what)?),
            "manufacturer" => found.manufacturer = Some(string(value, &what)?),
            _ => return Err(at(value, format!("`metadata` has no field {key:?}"))),
        }
    }
    if let Some(name) = required.first() {
        return Err(at(node, format!("`metadata` has no `{name}`")));
    }
    let marked = found
        .copyright
        .as_deref()
        .is_some_and(|copyright| copyright.contains("© "));
    match (marked, found.copyright_year) {
        (true, None) => {
            return Err(at(
                node,
                "`metadata.copyright` holds `© `, which the year goes after, and `metadata` has no `copyright_year`",
            ));
        }
        (false, Some(_)) => {
            return Err(at(
                node,
                "`metadata.copyright_year` names a year for no `© ` in `metadata.copyright`",
            ));
        }
        _ => {}
    }
    Ok(found)
}

/// A mapping of base glyph names to integers.
fn integer_adjustments(node: &Node, what: &str) -> Result<Vec<(String, i64)>, String> {
    pairs(node, what)?
        .into_iter()
        .map(|(name, value)| {
            Ok((
                name.to_owned(),
                integer(value, &format!("{what}[{name:?}]"))?,
            ))
        })
        .collect()
}

/// A mapping of base glyph names to numbers.
fn number_adjustments(node: &Node, what: &str) -> Result<Vec<(String, f64)>, String> {
    pairs(node, what)?
        .into_iter()
        .map(|(name, value)| {
            Ok((
                name.to_owned(),
                number(value, &format!("{what}[{name:?}]"))?,
            ))
        })
        .collect()
}

fn glyph_def(node: &Node, file: usize, name: &str) -> Result<GlyphDef, String> {
    let mut glyph = GlyphDef::default();
    for (key, value) in pairs(node, &format!("glyph {name:?}"))? {
        let what = format!("glyph {name:?}'s `{key}`");
        match key {
            "bitmap" => {
                let rows = strings(value, &what)?;
                if let Some((index, problem)) = stray_pixel(&rows) {
                    let row = match &value.data {
                        NodeData::Sequence(items) => items[index].as_ref(),
                        _ => value,
                    };
                    return Err(at(row, format!("{what} {problem}")));
                }
                glyph.bitmap = Some(Bitmap {
                    id: BitmapId::File(file, value.start),
                    rows: Rc::new(rows),
                })
            }
            "y_offset" => glyph.y_offset = Some(integer(value, &what)?),
            "advance_width" => glyph.advance_width = Some(integer(value, &what)?),
            "top_mark_y" => glyph.top_mark_y = Some(integer(value, &what)?),
            "bottom_mark_y" => glyph.bottom_mark_y = Some(integer(value, &what)?),
            "top_mark_x" => glyph.top_mark_x = Some(integer(value, &what)?),
            "bottom_mark_x" => glyph.bottom_mark_x = Some(integer(value, &what)?),
            "base" => glyph.base = Some(string(value, &what)?),
            "top" => glyph.top = Some(string(value, &what)?),
            "bottom" => glyph.bottom = Some(string(value, &what)?),
            "is_mark" => glyph.is_mark = boolean(value, &what)?,
            "base_x_adjust" => glyph.base_x_adjust = Some(integer_adjustments(value, &what)?),
            "base_y_adjust" => glyph.base_y_adjust = Some(integer_adjustments(value, &what)?),
            "mark_base_x_adjust" => {
                glyph.mark_base_x_adjust = Some(number_adjustments(value, &what)?)
            }
            "mark_base_y_adjust" => {
                glyph.mark_base_y_adjust = Some(number_adjustments(value, &what)?)
            }
            "kerning" => glyph.kerning = strings(value, &what)?,
            "kern" => {}
            _ => return Err(at(value, format!("glyph {name:?} has no field {key:?}"))),
        }
    }
    Ok(glyph)
}

fn kern_rule(node: &Node, name: &str) -> Result<KernRule, String> {
    let mut rule = KernRule::default();
    let mut value_seen = false;
    for (key, value) in pairs(node, &format!("kern rule {name:?}"))? {
        let what = format!("kern rule {name:?}'s `{key}`");
        match key {
            "left" => rule.left = Some(strings(value, &what)?),
            "right" => rule.right = Some(strings(value, &what)?),
            "left_family" => rule.left_family = Some(strings(value, &what)?),
            "right_family" => rule.right_family = Some(strings(value, &what)?),
            "left_stance" => rule.left_stance = Some(strings(value, &what)?),
            "right_stance" => rule.right_stance = Some(strings(value, &what)?),
            "except_left" => rule.except_left = Some(strings(value, &what)?),
            "except_right" => rule.except_right = Some(strings(value, &what)?),
            "right_group" => rule.right_group = Some(string(value, &what)?),
            "value" => {
                rule.value = integer(value, &what)?;
                value_seen = true;
            }
            _ => {
                return Err(at(
                    value,
                    format!("kern rule {name:?} has no field {key:?}"),
                ));
            }
        }
    }
    if !value_seen {
        return Err(at(node, format!("kern rule {name:?} has no `value`")));
    }
    Ok(rule)
}

/// A proportional record's glyph name: `a.prop` is `a`, `a.prop.sc` is `a.sc`, and any other name is itself.
pub fn base_glyph_name(name: &str) -> std::borrow::Cow<'_, str> {
    if let Some(stem) = name.strip_suffix(".prop") {
        return stem.into();
    }
    if name.contains(".prop.") {
        return name.replacen(".prop.", ".", 1).into();
    }
    name.into()
}

/// Whether a record's name is a proportional record's: it ends in `.prop` or holds `.prop.`.
pub fn is_proportional_glyph(name: &str) -> bool {
    name.ends_with(".prop") || name.contains(".prop.")
}

/// Whether `text` is `digits` hexadecimal digits.
fn hex_of(text: &str, digits: usize) -> Option<u32> {
    (text.len() == digits && text.bytes().all(|byte| byte.is_ascii_hexdigit()))
        .then(|| u32::from_str_radix(text, 16).ok())
        .flatten()
}

/// The code point a glyph name stands for: a one-character name is its character, `uniXXXX` its four hexadecimal digits, `uXXXXX` its five when they are past U+FFFF, and any other name the code point the glyph-name map gives it, if any. A `uni` or `u` name whose digits are not hexadecimal digits alone stands for none (where Python's `int(…, 16)` would read a sign, a prefix or an underscore).
pub fn resolve_codepoint(name: &str, names: &GlyphNames) -> Option<u32> {
    let mut chars = name.chars();
    if let (Some(only), None) = (chars.next(), chars.next()) {
        return Some(u32::from(only));
    }
    if name.starts_with("uni") && name.chars().count() == 7 {
        return hex_of(&name[3..], 4);
    }
    if name.starts_with('u') && !name.starts_with("uni") && name.chars().count() == 6 {
        if name.is_char_boundary(1) && name[1..].bytes().all(|byte| byte.is_ascii_hexdigit()) {
            return hex_of(&name[1..], 5).filter(|codepoint| *codepoint > 0xFFFF);
        }
        return names.get(name).copied();
    }
    names.get(name).copied()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn names() -> GlyphNames {
        parse_glyph_names("space: 0x0020\nperiodcentered: 0x00B7\nqsPea: 0xE650\n").unwrap()
    }

    #[test]
    fn a_glyph_name_resolves_to_the_code_point_it_stands_for() {
        let names = names();
        assert_eq!(resolve_codepoint("A", &names), Some(0x41));
        assert_eq!(resolve_codepoint("·", &names), Some(0xB7));
        assert_eq!(resolve_codepoint("uni00E9", &names), Some(0xE9));
        assert_eq!(resolve_codepoint("uni00e9", &names), Some(0xE9));
        assert_eq!(resolve_codepoint("uni00G9", &names), None);
        assert_eq!(resolve_codepoint("u10450", &names), Some(0x10450));
        assert_eq!(resolve_codepoint("u0041F", &names), None);
        assert_eq!(resolve_codepoint("space", &names), Some(0x20));
        assert_eq!(resolve_codepoint("qsPea", &names), Some(0xE650));
        assert_eq!(resolve_codepoint("qsPea.half", &names), None);
        assert_eq!(resolve_codepoint("periodcentered.lowered", &names), None);
    }

    #[test]
    fn base_names_drop_the_proportional_suffix() {
        assert_eq!(base_glyph_name("a.prop"), "a");
        assert_eq!(base_glyph_name("a.prop.sc"), "a.sc");
        assert_eq!(base_glyph_name("a.sc"), "a.sc");
        assert!(is_proportional_glyph("a.prop.sc") && !is_proportional_glyph("prop"));
    }

    #[test]
    fn a_glyph_file_decodes_into_typed_records_and_aliases_share_a_bitmap() {
        let text = "glyphs:\n  grave.prop:\n    y_offset: 7\n    bitmap: &GRAVE\n      - \"# \"\n      - \" #\"\n  uni0300.prop:\n    advance_width: 0\n    is_mark: true\n    bitmap: *GRAVE\n    base_y_adjust:\n      U: -1\n    mark_base_x_adjust:\n      Y: -0.5\n  agrave.prop:\n    base: a\n    top: grave\nkerning:\n  f-before-short:\n    left: [f]\n    right: [a]\n    value: -1\nkern_groups:\n  anything: [goes, here]\n";
        let file = parse_glyph_file(text, 3).unwrap();
        let grave = file.glyphs.get("grave.prop").unwrap();
        let mark = file.glyphs.get("uni0300.prop").unwrap();
        assert_eq!(grave.y_offset, Some(7));
        assert_eq!(grave.rows(), ["# ", " #"]);
        assert_eq!(
            grave.bitmap.as_ref().unwrap().id,
            mark.bitmap.as_ref().unwrap().id
        );
        assert!(matches!(
            grave.bitmap.as_ref().unwrap().id,
            BitmapId::File(3, _)
        ));
        assert!(mark.is_mark);
        assert_eq!(mark.base_y_adjust, Some(vec![("U".to_owned(), -1)]));
        assert_eq!(mark.mark_base_x_adjust, Some(vec![("Y".to_owned(), -0.5)]));
        let composite = file.glyphs.get("agrave.prop").unwrap();
        assert_eq!(composite.base.as_deref(), Some("a"));
        assert!(composite.bitmap.is_none());
        let rule = file.kerning.get("f-before-short").unwrap();
        assert_eq!(rule.left, Some(vec!["f".to_owned()]));
        assert_eq!(rule.value, -1);
    }

    #[test]
    fn what_no_glyph_file_writes_is_refused_at_its_line() {
        let refused = |text: &str| parse_glyph_file(text, 0).unwrap_err();
        assert_eq!(
            refused("glyphs: {}\nfeatures: {}\nalso: 1\n"),
            "1: has top-level keys no build reads: also, features"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    bitmap: [\"#\"]\n  a:\n    bitmap: [\"#\"]\n"),
            "4: the key \"a\" is already in `glyphs`, at line 2"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    y_offset: yes\n"),
            "3: glyph \"a\"'s `y_offset` is a string, not an integer"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    y_offset: true\n"),
            "3: glyph \"a\"'s `y_offset` is a boolean, not an integer"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    bitmap: [\"#\", 11]\n"),
            "3: an item of glyph \"a\"'s `bitmap` is an integer, not a string"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    bitmap:\n      - \"##\"\n      - \"#1\"\n"),
            "5: glyph \"a\"'s `bitmap` row 1, \"#1\", holds '1', where a pixel is `#` for ink or a space for blank"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    bitmap: [\"#\\t\"]\n"),
            "3: glyph \"a\"'s `bitmap` row 0, \"#\\t\", holds '\\t', where a pixel is `#` for ink or a space for blank"
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    shape: round\n"),
            "3: glyph \"a\" has no field \"shape\""
        );
        assert_eq!(
            refused("glyphs:\n  a:\n"),
            "2: glyph \"a\" is null, not a mapping"
        );
        assert_eq!(
            refused("glyphs:\n  1:\n    bitmap: []\n"),
            "2: a key of `glyphs` is an integer, not a string"
        );
        assert_eq!(
            refused("kerning:\n  k:\n    left: [a]\n"),
            "3: kern rule \"k\" has no `value`"
        );
        assert_eq!(
            refused("glyphs: {}\n---\nb: 2\n"),
            "3: has top-level keys no build reads: b"
        );
        assert!(
            refused("glyphs: {}\n---\nglyphs:\n  a:\n    y_offset: 017\n").contains("leading zero")
        );
        assert_eq!(
            refused("glyphs:\n  a:\n    bitmap: &X [\"#\"]\n---\nglyphs:\n  b:\n    bitmap: *X\n"),
            "7: an alias names a collection that holds it, or an anchor of another document"
        );
    }

    /// The documents of one file merge in order: records by name across documents, the last document holding `metadata` deciding it, a null or empty `metadata` leaving the file with none, and a document that is empty, null or an empty mapping passed over.
    #[test]
    fn a_file_s_documents_merge_in_order() {
        let metadata = "metadata:\n  font_name: F\n  version: 2.000\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n  strikeout_thickness: 50\n  underline_position: -100\n  underline_thickness: 50\n";
        let text = format!(
            "glyphs:\n  a:\n    y_offset: 1\n  b:\n    y_offset: 2\n---\n---\n~\n---\n{{}}\n---\n{metadata}glyphs:\n  a:\n    y_offset: 3\n  c:\n    bottom_mark_x: -1\nkerning:\n  k:\n    right: [a]\n    value: -1\n"
        );
        let file = parse_glyph_file(&text, 0).unwrap();
        let order: Vec<(&str, Option<i64>)> = file
            .glyphs
            .iter()
            .map(|(name, glyph)| (name, glyph.y_offset))
            .collect();
        assert_eq!(order, [("a", Some(3)), ("b", Some(2)), ("c", None)]);
        assert_eq!(file.glyphs.get("c").unwrap().bottom_mark_x, Some(-1));
        assert_eq!(file.metadata.as_ref().unwrap().font_name, "F");
        assert_eq!(file.kerning.get("k").unwrap().value, -1);
        for cleared in ["metadata:\n", "metadata: {}\n"] {
            let file = parse_glyph_file(&format!("{metadata}---\n{cleared}"), 0).unwrap();
            assert!(file.metadata.is_none(), "{cleared:?}");
        }
        assert!(parse_glyph_file("", 0).unwrap().metadata.is_none());
    }

    /// A document that is a list or a scalar other than null is refused in the words the build's intent refuses one, so glyphs written under a stray `- ` stop the compile, and a caller names the file before the message as the intent does.
    #[test]
    fn a_document_that_is_a_list_or_a_scalar_is_refused() {
        let message = " a document is not a mapping of glyphs, kern_groups, kerning, metadata";
        for text in [
            "- a\n",
            "glyphs:\n  a:\n    y_offset: 1\n---\n- glyphs:\n    b:\n      y_offset: 2\n",
            "lost\n",
            "---\n3\n",
            "glyphs: {}\n---\ntrue\n",
        ] {
            assert_eq!(parse_glyph_file(text, 0).unwrap_err(), message, "{text:?}");
        }
        let directory =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-scratch/font-data");
        std::fs::create_dir_all(&directory).expect("makeable");
        let path = directory.join("stray-list.yaml");
        std::fs::write(&path, "- glyphs:\n    a:\n      y_offset: 1\n").expect("writable");
        let path = path.to_str().expect("Unicode").to_owned();
        assert_eq!(
            read_sources(std::slice::from_ref(&path), &GlyphNames::new()).unwrap_err(),
            format!(
                "{path}: a document is not a mapping of glyphs, kern_groups, kerning, metadata"
            )
        );
    }

    /// The version is a float written in `bump_version`'s X.YYY form, read as its value: `17.010` is 17.01 and `18.000` is 18.0, and `17.01` or `18.0` is refused, naming the form.
    #[test]
    fn the_version_is_written_x_yyy() {
        let read = |version: &str| {
            parse_glyph_file(
                &format!(
                    "metadata:\n  font_name: F\n  version: {version}\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n  strikeout_thickness: 50\n  underline_position: -100\n  underline_thickness: 50\n"
                ),
                0,
            )
        };
        assert_eq!(read("17.010").unwrap().metadata.unwrap().version, 17.01);
        assert_eq!(read("18.000").unwrap().metadata.unwrap().version, 18.0);
        assert_eq!(
            read("17.01").unwrap_err(),
            "3: `metadata.version` is written 17.01, not in the X.YYY form engine/tools/bump_version.py writes (`17.009`)"
        );
        assert!(read("18.0").unwrap_err().contains("X.YYY"));
        assert!(read("1.5e1").unwrap_err().contains("X.YYY"));
        assert!(
            read("'17.010'")
                .unwrap_err()
                .contains("a string, not a float")
        );
        assert!(
            is_version_form("17.009") && !is_version_form(".009") && !is_version_form("17.0091")
        );
    }

    #[test]
    fn metadata_names_its_copyright_year_exactly_when_the_copyright_holds_the_mark() {
        let head = "metadata:\n  font_name: F\n  version: 2.000\n  units_per_em: 550\n  pixel_size: 50\n  ascender: 550\n  descender: -150\n  cap_height: 400\n  x_height: 300\n  strikeout_position: 200\n  strikeout_thickness: 50\n  underline_position: -100\n  underline_thickness: 50\n";
        let read = |tail: &str| parse_glyph_file(&format!("{head}{tail}"), 0);
        let metadata = read("  copyright: © Someone\n  copyright_year: 2026\n")
            .unwrap()
            .metadata
            .unwrap();
        assert_eq!(metadata.copyright_year, Some(2026));
        assert_eq!(metadata.version, 2.0);
        assert!(
            read("  copyright: © Someone\n")
                .unwrap_err()
                .contains("no `copyright_year`")
        );
        assert!(
            read("  copyright: Someone\n  copyright_year: 2026\n")
                .unwrap_err()
                .contains("for no `© `")
        );
        assert!(read("").is_ok());
        for (field, value, held) in [
            ("pixel_size", "0", None),
            ("pixel_size", "-50", None),
            ("pixel_size", "1", Some(())),
            ("strikeout_thickness", "0", None),
            ("strikeout_thickness", "1", Some(())),
            ("underline_thickness", "-50", None),
            ("underline_thickness", "1", Some(())),
            ("units_per_em", "15", None),
            ("units_per_em", "16", Some(())),
            ("units_per_em", "16384", Some(())),
            ("units_per_em", "55000", None),
        ] {
            let (line, given) = head
                .lines()
                .enumerate()
                .find(|(_, line)| line.trim_start().starts_with(field))
                .unwrap();
            let read = parse_glyph_file(&head.replace(given, &format!("  {field}: {value}")), 0);
            assert_eq!(read.is_ok(), held.is_some(), "{field}: {value}");
            if let Err(message) = read {
                let start = format!("{}: `metadata.{field}` is {value}, and ", line + 1);
                assert!(message.starts_with(&start), "{message}");
            }
        }
        assert_eq!(
            parse_glyph_file("metadata:\n  font_name: F\n", 0).unwrap_err(),
            "2: `metadata` has no `version`"
        );
        assert!(
            parse_glyph_file(&head.replace("2.000", "2"), 0)
                .unwrap_err()
                .contains("is an integer, not a float")
        );
    }

    #[test]
    fn the_glyph_name_map_holds_code_points() {
        assert_eq!(names().get("qsPea"), Some(&0xE650));
        assert!(
            parse_glyph_names("a: 0x110000\n")
                .unwrap_err()
                .contains("not a code point")
        );
        assert!(
            parse_glyph_names("a: -1\n")
                .unwrap_err()
                .contains("not a code point")
        );
        assert!(
            parse_glyph_names("a: '0x41'\n")
                .unwrap_err()
                .contains("not an integer")
        );
        assert!(parse_glyph_names("").unwrap().is_empty());
    }
}
