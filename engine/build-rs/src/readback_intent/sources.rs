//! What the build's intent is computed from ([`super::senior`]): the request's `intent_sources` ([`IntentSources`], which [`crate::readback`]'s module docs specify), and the glyph files and the glyph-name map it names, read into this module's own records.
//!
//! The files are the ones the font compile reads, and they are read through the same YAML reader, the spec loader's ([`ams_spec::yaml`]), under its strict YAML 1.2 rules; nothing else is shared with the compile. The records here are extracted from the YAML nodes by this module, apart from the compile's reader and its record types, and hold only what the intent's rules read, so read-back states the build's intent without reading a structure the compile made. `engine/pipeline/font_intent.py` reads the same files through PyYAML, and `engine/tools/intent_parity.py` holds the two readings' intents equal.
//!
//! # The glyph files
//!
//! Each file holds `---`-separated documents. A document that is empty or null is passed over, and any other is a mapping whose keys are among `metadata`, `glyphs`, `kerning` and `kern_groups`. The files merge in the order given, and a file's documents in theirs, as the compile merges them. Within a file the last document that holds a `metadata` key decides the file's metadata, and one whose `metadata` is null or an empty mapping leaves the file with none, so the file does not replace an earlier file's; the last file that has one gives the font's. `glyphs` merge by key, a later record replacing an earlier one in the earlier one's place. `kerning` and `kern_groups` are not read.
//!
//! A glyph record is null or a mapping, of which the intent reads `bitmap` (a list of strings, rows top first), `y_offset`, `top_mark_y` and `bottom_mark_y` (integers), `advance_width`, `base`, `top` and `bottom` (glyph names), `is_mark` (a boolean) and `base_y_adjust` (a base glyph name to an integer number of pixels); every other key is passed over. A bitmap keeps the identity of the YAML node it was read from ([`BitmapId`]), which an alias (`*GRAVE`) shares with its anchor (`&GRAVE`), so a composite finds a combining mark's `base_y_adjust` through the spacing accent whose bitmap the mark aliases.
//!
//! The metadata's `pixel_size`, an integer, is the one field of it the intent reads.
//!
//! # Where it departs from the Python
//!
//! - **A null or empty `metadata`.** `font_intent.load_sources` takes the last `metadata` key of any document for the font's, a null or empty one among them, and `font_intent.senior` then fails for want of a `pixel_size`. The compile keeps the earlier metadata and writes the font, so this module follows the compile.
//!
//! A document that is a list or a scalar is refused here as `font_intent` refuses it, and the compile refuses it in the same words ([`crate::font_data`]), so a build whose glyph file holds one stops before it compiles a font.
//!
//! # The glyph-name map
//!
//! One mapping of glyph names to code points, each an integer from 0 to U+10FFFF, or an empty document.
//!
//! # What it refuses
//!
//! With the messages `font_intent.FontSourceError` carries, each naming the file by its path as the request gives it: a document that is no mapping of a glyph file's keys (`<path>: a document is not a mapping of glyphs, kern_groups, kerning, metadata`) and a glyph-name map that is no mapping (`<path>: the glyph-name map is no mapping`). A glyph record that is neither null nor a mapping, and an `advance_width` that is a scalar other than an integer, are kept as they were read ([`Entry::Other`], [`Advance::Other`]) for [`super::senior`] to refuse where `font_intent.senior` refuses them, among the merged records alone.
//!
//! With a message of this module's own, `<path>:<line>: <message>`, what PyYAML reads and no writer of the glyph files produces: what the YAML reader refuses (a tag, a leading-zero integer, a directive, an alias to another document's anchor and the rest its module docs list, and any text that is not YAML), a key a mapping holds twice, a key that is not a string, a value of another type than its key's among the keys read (a null among them, and an `advance_width` that is a list or a mapping), a `glyphs` that is neither null nor a mapping, and a code point that is no integer from 0 to U+10FFFF. After the merge: glyph files that hold no `metadata`, and a `metadata` that is no mapping or holds no integer `pixel_size`. A file that cannot be read is refused with the system's error.

use std::collections::HashMap;
use std::path::Path;
use std::rc::Rc;

use ams_spec::ordered::OrderedMap;
use ams_spec::pyvalue::{Value as Yaml, float_repr, str_repr};
use ams_spec::yaml::{Node, NodeData, YamlError, compose, compose_all};
use serde_json::Value;

use crate::readback::{fields, integer, list, mapping, text};

/// The fields of the request's `intent_sources`.
pub const SOURCES_FIELDS: [&str; 5] = [
    "glyphs",
    "rune_codepoints",
    "glyph_files",
    "glyph_names",
    "root",
];
/// The fields of one of its glyph records, `compile_exec.glyph_entries`' form.
const GLYPH_FIELDS: [&str; 4] = ["name", "bitmap", "y_offset", "advance_width"];
/// The top-level keys a glyph file's document may carry, in the order a refusal lists them.
const GLYPH_FILE_KEYS: [&str; 4] = ["glyphs", "kern_groups", "kerning", "metadata"];
/// The highest Unicode code point.
const LAST_CODE_POINT: i64 = 0x10_FFFF;

/// A record's `advance_width`: none, a whole number of pixels, or a scalar that is no integer, held as Python's `repr` writes it for the refusal that names it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Advance {
    #[default]
    Absent,
    Whole(i64),
    Other(String),
}

/// Where a glyph file's bitmap was read: the file's index among the files read, and the first character of its YAML node, which an alias shares with its anchor.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct BitmapId {
    pub file: usize,
    pub start: usize,
}

/// A record's bitmap as the intent reads it: how many rows it has, the width in characters of its widest row, and where it was read, `None` for a record the request carries, whose bitmap no other record shares.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Bitmap {
    pub id: Option<BitmapId>,
    pub rows: usize,
    pub width: usize,
}

impl Bitmap {
    /// A bitmap of `rows`, top first, read at `id`.
    pub fn of<S: AsRef<str>>(rows: &[S], id: Option<BitmapId>) -> Self {
        Bitmap {
            id,
            rows: rows.len(),
            width: rows
                .iter()
                .map(|row| row.as_ref().chars().count())
                .max()
                .unwrap_or(0),
        }
    }
}

/// One glyph record, of a glyph file or of the request: the keys the intent reads, each `None` where the record leaves it out, `is_mark` false.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Record {
    pub bitmap: Option<Bitmap>,
    pub y_offset: Option<i64>,
    pub advance: Advance,
    pub top_mark_y: Option<i64>,
    pub bottom_mark_y: Option<i64>,
    pub base: Option<String>,
    pub top: Option<String>,
    pub bottom: Option<String>,
    pub is_mark: bool,
    pub base_y_adjust: Option<Vec<(String, i64)>>,
}

/// What a glyph file gives a key of its `glyphs`: null, a record, or a value that is neither, named as Python names its type (`list`, `str`, `int`, `float`, `bool`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Entry {
    Null,
    Record(Record),
    Other(&'static str),
}

/// A key of the merged `glyphs`: what the last glyph file to hold it gives it, and that file's index.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Held {
    pub entry: Entry,
    pub file: usize,
}

/// The glyph files as the whole Senior merges them: the files' paths, the glyph records keyed as the files key them (`<name>.prop` for a proportional record), and the metadata's `pixel_size`.
#[derive(Clone, Debug)]
pub struct FontSources {
    pub files: Vec<String>,
    pub glyphs: OrderedMap<Held>,
    pub pixel_size: i64,
}

impl FontSources {
    /// The glyph file that holds `key` last, as the merge takes it, named relative to `root` when it lies under it and as the request names it otherwise. Only a refusal's message reads it.
    pub fn file_of(&self, key: &str, root: &str) -> String {
        let Some(held) = self.glyphs.get(key) else {
            return "the glyph data".to_owned();
        };
        let path = &self.files[held.file];
        match Path::new(path).strip_prefix(root) {
            Ok(relative) => relative.to_string_lossy().into_owned(),
            Err(_) => path.clone(),
        }
    }
}

/// The glyph-name map: a glyph name to its code point.
pub type GlyphNames = HashMap<String, u32>;

/// One glyph record the request carries: a glyph the glyph chain minted, under its name. Its `y_offset`, which [`IntentSources::parse`] checks and does not keep, moves its ink alone, and no advance, cmap entry or glyph class follows from it. A `y_offset` reaches an advance only as that of a composite's base with an accent laid over it, at the base's `top_mark_y` or `bottom_mark_y`: a rune record carries neither anchor, so the compile refuses a composite that lays an accent over one, and a composite of a rune alone is as wide as the rune's rows. An accent is laid at the base's anchor, whatever its own `y_offset`. In the glyph classes a `y_offset` says which side a combining mark sits on, and no rune record is a mark. The `rules-rune-offsets` case of `tests/fixtures/intent/cases.json` holds this against the compile.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Minted {
    pub name: String,
    pub bitmap: Bitmap,
    pub advance: Advance,
}

/// The request's `intent_sources`.
#[derive(Clone, Debug)]
pub struct IntentSources {
    pub glyphs: Vec<Minted>,
    /// Each modeled rune's code point, `None` for a rune of none.
    pub rune_codepoints: HashMap<String, Option<i64>>,
    /// The glyph files' paths in the order they merge, or `None` for a font of runes alone.
    pub glyph_files: Option<Vec<String>>,
    pub glyph_names: String,
    pub root: String,
}

impl IntentSources {
    /// The sources of a caller that holds the minted records: each record's name, its bitmap's rows, top first, and its `advance_width`, in the order a request's `glyphs` lists them, with the request's other fields as given.
    pub fn of_records<'r>(
        records: impl IntoIterator<Item = (&'r str, &'r [String], Option<i64>)>,
        rune_codepoints: HashMap<String, Option<i64>>,
        glyph_files: Option<Vec<String>>,
        glyph_names: String,
        root: String,
    ) -> Self {
        IntentSources {
            glyphs: records
                .into_iter()
                .map(|(name, rows, advance)| Minted {
                    name: name.to_owned(),
                    bitmap: Bitmap::of(rows, None),
                    advance: advance.map_or(Advance::Absent, Advance::Whole),
                })
                .collect(),
            rune_codepoints,
            glyph_files,
            glyph_names,
            root,
        }
    }
}

/// Python's `repr` of a JSON scalar, or `None` for a list or an object.
fn json_repr(value: &Value) -> Option<String> {
    match value {
        Value::Null => Some("None".to_owned()),
        Value::Bool(true) => Some("True".to_owned()),
        Value::Bool(false) => Some("False".to_owned()),
        Value::Number(number) => Some(match number.as_f64() {
            Some(float) if number.is_f64() => float_repr(float),
            _ => number.to_string(),
        }),
        Value::String(held) => Some(str_repr(held)),
        Value::Array(_) | Value::Object(_) => None,
    }
}

impl IntentSources {
    /// Reads the request's `intent_sources`, refusing one of another shape, an integer `advance_width` outside 64 bits among them. A record's `advance_width` that is any other scalar but an integer or null is kept for the refusal that names its glyph ([`super::senior`]).
    pub fn parse(value: &Value) -> Result<Self, String> {
        let top = fields(value, "intent_sources", &SOURCES_FIELDS)?;
        let mut glyphs = Vec::new();
        for (at, item) in list(&top["glyphs"], "intent_sources.glyphs")?
            .iter()
            .enumerate()
        {
            let what = format!("intent_sources.glyphs[{at}]");
            let record = fields(item, &what, &GLYPH_FIELDS)?;
            let rows: Vec<&str> = list(&record["bitmap"], &format!("{what}.bitmap"))?
                .iter()
                .map(|row| text(row, &format!("a row of {what}.bitmap")))
                .collect::<Result<_, _>>()?;
            integer(&record["y_offset"], &format!("{what}.y_offset"))?;
            let width = &record["advance_width"];
            let advance = match (width, width.as_i64()) {
                (Value::Null, _) => Advance::Absent,
                (_, Some(whole)) => Advance::Whole(whole),
                (Value::Number(number), None) if !number.is_f64() => {
                    return Err(format!(
                        "{what}.advance_width is {number}, out of the range of a 64-bit integer"
                    ));
                }
                _ => Advance::Other(json_repr(width).ok_or_else(|| {
                    format!("{what}.advance_width is neither an integer nor null")
                })?),
            };
            glyphs.push(Minted {
                name: text(&record["name"], &format!("{what}.name"))?.to_owned(),
                bitmap: Bitmap::of(&rows, None),
                advance,
            });
        }
        let mut rune_codepoints = HashMap::new();
        for (name, code) in mapping(&top["rune_codepoints"], "intent_sources.rune_codepoints")? {
            let code = match code {
                Value::Null => None,
                code => Some(integer(
                    code,
                    &format!("intent_sources.rune_codepoints[{name:?}]"),
                )?),
            };
            rune_codepoints.insert(name.clone(), code);
        }
        let glyph_files = match &top["glyph_files"] {
            Value::Null => None,
            files => Some(
                list(files, "intent_sources.glyph_files")?
                    .iter()
                    .map(|path| text(path, "intent_sources.glyph_files").map(str::to_owned))
                    .collect::<Result<Vec<String>, String>>()?,
            ),
        };
        Ok(IntentSources {
            glyphs,
            rune_codepoints,
            glyph_files,
            glyph_names: text(&top["glyph_names"], "intent_sources.glyph_names")?.to_owned(),
            root: text(&top["root"], "intent_sources.root")?.to_owned(),
        })
    }
}

fn yaml_error(error: YamlError) -> String {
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
            Yaml::None => "null",
            Yaml::Bool(_) => "a boolean",
            Yaml::Int(_) => "an integer",
            Yaml::Float(_) => "a float",
            Yaml::Str(_) => "a string",
            Yaml::List(_) | Yaml::Dict(_) => "a collection",
        },
        NodeData::Sequence(_) => "a list",
        NodeData::Mapping(_) => "a mapping",
    }
}

fn is_null(node: &Node) -> bool {
    matches!(
        &node.data,
        NodeData::Scalar {
            value: Yaml::None,
            ..
        }
    )
}

/// A mapping's string keys with their values, in the document's order; a key that is not a string, or that the mapping holds twice, is refused.
fn pairs<'n>(node: &'n Node, what: &str) -> Result<Vec<(&'n str, &'n Rc<Node>)>, String> {
    let NodeData::Mapping(entries) = &node.data else {
        return Err(at(node, format!("{what} is {}, not a mapping", kind(node))));
    };
    let mut seen: HashMap<&str, usize> = HashMap::new();
    let mut out = Vec::with_capacity(entries.len());
    for (key, value) in entries {
        let NodeData::Scalar {
            value: Yaml::Str(name),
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
        out.push((name.as_str(), value));
    }
    Ok(out)
}

fn string(node: &Node, what: &str) -> Result<String, String> {
    match &node.data {
        NodeData::Scalar {
            value: Yaml::Str(held),
            ..
        } => Ok(held.clone()),
        _ => Err(at(node, format!("{what} is {}, not a string", kind(node)))),
    }
}

fn whole(node: &Node, what: &str) -> Result<i64, String> {
    match &node.data {
        NodeData::Scalar {
            value: Yaml::Int(value),
            ..
        } => Ok(*value),
        _ => Err(at(
            node,
            format!("{what} is {}, not an integer", kind(node)),
        )),
    }
}

/// A glyph record's `advance_width`: an integer, or any other scalar but null as Python's `repr` writes it.
fn advance(node: &Node, what: &str) -> Result<Advance, String> {
    match &node.data {
        NodeData::Scalar {
            value: Yaml::Int(value),
            ..
        } => Ok(Advance::Whole(*value)),
        NodeData::Scalar {
            value: Yaml::Bool(value),
            ..
        } => Ok(Advance::Other(
            if *value { "True" } else { "False" }.to_owned(),
        )),
        NodeData::Scalar {
            value: Yaml::Float(value),
            ..
        } => Ok(Advance::Other(float_repr(*value))),
        NodeData::Scalar {
            value: Yaml::Str(value),
            ..
        } => Ok(Advance::Other(str_repr(value))),
        _ => Err(at(
            node,
            format!("{what} is {}, not an integer", kind(node)),
        )),
    }
}

/// What a glyph file gives the key `name` of its `glyphs`, the `file`-th file read.
fn entry(node: &Node, file: usize, name: &str) -> Result<Entry, String> {
    match &node.data {
        NodeData::Mapping(_) => {}
        NodeData::Sequence(_) => return Ok(Entry::Other("list")),
        NodeData::Scalar { value, .. } => {
            return Ok(match value {
                Yaml::None => Entry::Null,
                other => Entry::Other(other.type_name()),
            });
        }
    }
    let mut record = Record::default();
    for (key, value) in pairs(node, &format!("glyph {name:?}"))? {
        let what = format!("glyph {name:?}'s `{key}`");
        match key {
            "bitmap" => {
                let NodeData::Sequence(items) = &value.data else {
                    return Err(at(value, format!("{what} is {}, not a list", kind(value))));
                };
                let rows: Vec<String> = items
                    .iter()
                    .map(|item| string(item, &format!("an item of {what}")))
                    .collect::<Result<_, _>>()?;
                let id = BitmapId {
                    file,
                    start: value.start,
                };
                record.bitmap = Some(Bitmap::of(&rows, Some(id)));
            }
            "y_offset" => record.y_offset = Some(whole(value, &what)?),
            "advance_width" => record.advance = advance(value, &what)?,
            "top_mark_y" => record.top_mark_y = Some(whole(value, &what)?),
            "bottom_mark_y" => record.bottom_mark_y = Some(whole(value, &what)?),
            "base" => record.base = Some(string(value, &what)?),
            "top" => record.top = Some(string(value, &what)?),
            "bottom" => record.bottom = Some(string(value, &what)?),
            "is_mark" => {
                record.is_mark = match &value.data {
                    NodeData::Scalar {
                        value: Yaml::Bool(flag),
                        ..
                    } => *flag,
                    _ => {
                        return Err(at(
                            value,
                            format!("{what} is {}, not a boolean", kind(value)),
                        ));
                    }
                }
            }
            "base_y_adjust" => {
                record.base_y_adjust = Some(
                    pairs(value, &what)?
                        .into_iter()
                        .map(|(base, pixels)| {
                            Ok((
                                base.to_owned(),
                                whole(pixels, &format!("{what}[{base:?}]"))?,
                            ))
                        })
                        .collect::<Result<_, String>>()?,
                )
            }
            _ => {}
        }
    }
    Ok(Entry::Record(record))
}

/// The font's `pixel_size`, from the `metadata` the merge kept; an error is `<line>: <message>`.
fn pixel_size(metadata: &Node) -> Result<i64, String> {
    let size = pairs(metadata, "`metadata`")?
        .into_iter()
        .find(|(key, _)| *key == "pixel_size")
        .ok_or_else(|| at(metadata, "`metadata` has no `pixel_size`"))?
        .1;
    whole(size, "`metadata.pixel_size`")
}

fn is_empty_mapping(node: &Node) -> bool {
    matches!(&node.data, NodeData::Mapping(entries) if entries.is_empty())
}

/// Whether a document is a mapping whose every key is a string among [`GLYPH_FILE_KEYS`].
fn is_glyph_document(root: &Node) -> bool {
    let NodeData::Mapping(entries) = &root.data else {
        return false;
    };
    entries.iter().all(|(key, _)| match &key.data {
        NodeData::Scalar {
            value: Yaml::Str(name),
            ..
        } => GLYPH_FILE_KEYS.contains(&name.as_str()),
        _ => false,
    })
}

/// Reads the glyph files `paths` in order and merges them, as the module docs say.
pub fn read_sources(paths: &[String]) -> Result<FontSources, String> {
    let listed = GLYPH_FILE_KEYS.join(", ");
    let mut glyphs: OrderedMap<Held> = OrderedMap::new();
    let mut metadata = None;
    for (file, path) in paths.iter().enumerate() {
        let read = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
        let documents = compose_all(&read)
            .map_err(yaml_error)
            .map_err(|error| format!("{path}:{error}"))?;
        // The file's metadata: what its last document that holds the key gives it.
        let mut held: Option<Rc<Node>> = None;
        for root in documents.into_iter().flatten() {
            if is_null(&root) {
                continue;
            }
            if !is_glyph_document(&root) {
                return Err(format!("{path}: a document is not a mapping of {listed}"));
            }
            let located = |error: String| format!("{path}:{error}");
            for (key, value) in pairs(&root, "a glyph file's document").map_err(located)? {
                match key {
                    "metadata" => held = Some(Rc::clone(value)),
                    "glyphs" if is_null(value) => {}
                    "glyphs" => {
                        for (name, record) in pairs(value, "`glyphs`").map_err(located)? {
                            let entry = entry(record, file, name).map_err(located)?;
                            glyphs.insert(name.to_owned(), Held { entry, file });
                        }
                    }
                    _ => {}
                }
            }
        }
        if let Some(node) = held.filter(|node| !is_null(node) && !is_empty_mapping(node)) {
            metadata = Some((file, node));
        }
    }
    let Some((file, metadata)): Option<(usize, Rc<Node>)> = metadata else {
        return Err(
            "no glyph file holds the font's `metadata`, whose `pixel_size` the intent reads"
                .to_owned(),
        );
    };
    let pixel_size = pixel_size(&metadata).map_err(|error| format!("{}:{error}", paths[file]))?;
    Ok(FontSources {
        files: paths.to_vec(),
        glyphs,
        pixel_size,
    })
}

/// Reads the glyph-name map at `path`.
pub fn read_glyph_names(path: &str) -> Result<GlyphNames, String> {
    let read = std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"))?;
    parse_glyph_names(&read, path)
}

/// The glyph-name map in `read`, the text of the file at `path`, which an error names.
fn parse_glyph_names(read: &str, path: &str) -> Result<GlyphNames, String> {
    let located = |error: String| format!("{path}:{error}");
    let Some(root) = compose(read).map_err(yaml_error).map_err(located)? else {
        return Ok(GlyphNames::new());
    };
    if is_null(&root) {
        return Ok(GlyphNames::new());
    }
    if !matches!(&root.data, NodeData::Mapping(_)) {
        return Err(format!("{path}: the glyph-name map is no mapping"));
    }
    let mut names = GlyphNames::new();
    for (name, value) in pairs(&root, "the glyph-name map").map_err(located)? {
        let code = whole(value, &format!("the code point of {name:?}")).map_err(located)?;
        let code = u32::try_from(code)
            .ok()
            .filter(|code| i64::from(*code) <= LAST_CODE_POINT)
            .ok_or_else(|| located(at(value, format!("{code} is not a code point"))))?;
        names.insert(name.to_owned(), code);
    }
    Ok(names)
}

/// Writes `files` under the scratch directory `name` of the crate's gitignored `target/` and returns the directory and the files' paths.
#[cfg(test)]
pub fn written(name: &str, files: &[(&str, &str)]) -> (String, Vec<String>) {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/intent-sources")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("makeable");
    let paths = files
        .iter()
        .map(|(file, held)| {
            let path = directory.join(file);
            std::fs::create_dir_all(path.parent().expect("a parent")).expect("makeable");
            std::fs::write(&path, held).expect("writable");
            path.to_str().expect("Unicode").to_owned()
        })
        .collect();
    (directory.to_str().expect("Unicode").to_owned(), paths)
}

#[cfg(test)]
mod tests {
    use super::*;

    const METADATA: &str = "metadata:\n  pixel_size: 50\n";

    fn record(sources: &FontSources, key: &str) -> Record {
        match &sources.glyphs.get(key).expect("the key").entry {
            Entry::Record(record) => record.clone(),
            other => panic!("{key} is {other:?}"),
        }
    }

    /// An alias is its anchor's bitmap, and two bitmaps written apart are two, the same rows or not.
    #[test]
    fn an_aliased_bitmap_is_its_anchor_s() {
        let (_, paths) = written(
            "aliased",
            &[(
                "a.yaml",
                "metadata:\n  pixel_size: 50\nglyphs:\n  grave: {bitmap: &GRAVE [\"# \", \" #\"]}\n  uni0300: {bitmap: *GRAVE, is_mark: true, base_y_adjust: {U: -1}}\n  acute: {bitmap: [\"# \", \" #\"]}\n  empty: {bitmap: &EMPTY []}\n  also: {bitmap: *EMPTY}\n  apart: {bitmap: []}\n",
            )],
        );
        let sources = read_sources(&paths).unwrap();
        let id = |key: &str| record(&sources, key).bitmap.unwrap().id.unwrap();
        assert_eq!(id("grave"), id("uni0300"));
        assert_ne!(id("grave"), id("acute"));
        assert_eq!(id("empty"), id("also"));
        assert_ne!(id("empty"), id("apart"));
        assert_eq!(id("grave").file, 0);
        let mark = record(&sources, "uni0300");
        assert!(mark.is_mark);
        assert_eq!(mark.base_y_adjust, Some(vec![("U".to_owned(), -1)]));
        let bitmap = mark.bitmap.unwrap();
        assert_eq!((bitmap.rows, bitmap.width), (2, 2));
    }

    /// The files merge in order: a later record replaces an earlier one in its place and takes its file, the last `metadata` is the font's, an empty or null document is passed over, and the keys the intent does not read are too.
    #[test]
    fn the_files_and_their_documents_merge_in_order() {
        let (root, paths) = written(
            "merge",
            &[
                (
                    "a.yaml",
                    "metadata:\n  pixel_size: 40\n  font_name: F\nglyphs:\n  a: {y_offset: 1}\n  b: {y_offset: 2, kern: [1], shape: round}\n---\n---\n~\n---\nkerning: {k: {value: -1}}\nkern_groups: [anything]\n",
                ),
                (
                    "b.yaml",
                    "glyphs:\n  a: {y_offset: 3}\n  c:\n  d: [1]\n  e: text\n---\nmetadata:\n  pixel_size: 50\n",
                ),
                ("c.yaml", "glyphs:\n"),
            ],
        );
        let sources = read_sources(&paths).unwrap();
        assert_eq!(sources.pixel_size, 50);
        let keys: Vec<&str> = sources.glyphs.keys().collect();
        assert_eq!(keys, ["a", "b", "c", "d", "e"]);
        assert_eq!(record(&sources, "a").y_offset, Some(3));
        assert_eq!(sources.file_of("a", &root), "b.yaml");
        assert_eq!(sources.file_of("b", &root), "a.yaml");
        assert_eq!(sources.file_of("a", "/elsewhere"), paths[1]);
        assert_eq!(sources.file_of("z", &root), "the glyph data");
        assert_eq!(sources.glyphs.get("c").unwrap().entry, Entry::Null);
        assert_eq!(sources.glyphs.get("d").unwrap().entry, Entry::Other("list"));
        assert_eq!(sources.glyphs.get("e").unwrap().entry, Entry::Other("str"));
    }

    /// A file's last document that holds `metadata` decides the file's, and one that is null or empty leaves the file with none, so an earlier file's stands, as the compile merges the metadata.
    #[test]
    fn a_null_or_empty_metadata_leaves_the_earlier_file_s() {
        let earlier = "metadata: {pixel_size: 40}\n";
        for (name, later, pixel_size) in [
            ("later-null", "metadata:\nglyphs: {}\n", 40),
            ("later-empty", "metadata: {}\n", 40),
            ("later-none", "glyphs: {}\n", 40),
            (
                "later-cleared",
                "metadata: {pixel_size: 50}\n---\nmetadata:\n",
                40,
            ),
            (
                "later-set",
                "metadata:\n---\nmetadata: {pixel_size: 50}\n",
                50,
            ),
            (
                "later-one",
                "metadata: {pixel_size: 50}\n---\nglyphs: {}\n",
                50,
            ),
        ] {
            let (_, paths) = written(name, &[("a.yaml", earlier), ("b.yaml", later)]);
            assert_eq!(
                read_sources(&paths).unwrap().pixel_size,
                pixel_size,
                "{name}"
            );
        }
    }

    /// An `advance_width` that is a scalar other than an integer is kept as Python writes it, for the refusal that names its glyph.
    #[test]
    fn an_advance_that_is_no_integer_is_kept_as_python_writes_it() {
        let (_, paths) = written(
            "advances",
            &[(
                "a.yaml",
                "metadata: {pixel_size: 50}\nglyphs:\n  a: {advance_width: 6}\n  b: {advance_width: 6.0}\n  c: {advance_width: 2.5}\n  d: {advance_width: '6'}\n  e: {advance_width: true}\n  f: {}\n",
            )],
        );
        let sources = read_sources(&paths).unwrap();
        let advance = |key: &str| record(&sources, key).advance;
        assert_eq!(advance("a"), Advance::Whole(6));
        assert_eq!(advance("b"), Advance::Other("6.0".to_owned()));
        assert_eq!(advance("c"), Advance::Other("2.5".to_owned()));
        assert_eq!(advance("d"), Advance::Other("'6'".to_owned()));
        assert_eq!(advance("e"), Advance::Other("True".to_owned()));
        assert_eq!(advance("f"), Advance::Absent);
    }

    /// Each refusal of a glyph file, with its whole message after the file's path.
    #[test]
    fn what_no_glyph_file_writes_is_refused() {
        let refused = |name: &str, held: &str| {
            let (_, paths) = written(name, &[("a.yaml", held)]);
            let error = read_sources(&paths).unwrap_err();
            error
                .strip_prefix(paths[0].as_str())
                .unwrap_or_else(|| panic!("{error} names its file first"))
                .to_owned()
        };
        let not_a_mapping =
            ": a document is not a mapping of glyphs, kern_groups, kerning, metadata";
        assert_eq!(refused("list", "- a\n"), not_a_mapping);
        assert_eq!(refused("scalar", "lost\n"), not_a_mapping);
        assert_eq!(refused("key", "glyphs: {}\nfeatures: {}\n"), not_a_mapping);
        assert_eq!(refused("integer-key", "1: {}\n"), not_a_mapping);
        assert_eq!(
            refused("later", &format!("{METADATA}---\n- a\n")),
            not_a_mapping
        );
        assert_eq!(
            refused("twice", "glyphs: {}\nglyphs: {}\n"),
            ":2: the key \"glyphs\" is already in a glyph file's document, at line 1"
        );
        assert_eq!(
            refused("glyph-twice", "glyphs:\n  a: {}\n  a: {}\n"),
            ":3: the key \"a\" is already in `glyphs`, at line 2"
        );
        assert_eq!(
            refused("field-twice", "glyphs:\n  a: {top: b, top: c}\n"),
            ":2: the key \"top\" is already in glyph \"a\", at line 2"
        );
        assert_eq!(
            refused("glyphs", "glyphs: [a]\n"),
            ":1: `glyphs` is a list, not a mapping"
        );
        assert_eq!(
            refused("glyph-key", "glyphs:\n  1: {}\n"),
            ":2: a key of `glyphs` is an integer, not a string"
        );
        assert_eq!(
            refused("bitmap", "glyphs:\n  a: {bitmap: '#'}\n"),
            ":2: glyph \"a\"'s `bitmap` is a string, not a list"
        );
        assert_eq!(
            refused("row", "glyphs:\n  a:\n    bitmap: ['#', 11]\n"),
            ":3: an item of glyph \"a\"'s `bitmap` is an integer, not a string"
        );
        assert_eq!(
            refused("null", "glyphs:\n  a:\n    bitmap:\n"),
            ":3: glyph \"a\"'s `bitmap` is null, not a list"
        );
        assert_eq!(
            refused("offset", "glyphs:\n  a: {y_offset: yes}\n"),
            ":2: glyph \"a\"'s `y_offset` is a string, not an integer"
        );
        assert_eq!(
            refused("anchor", "glyphs:\n  a: {top_mark_y: 1.5}\n"),
            ":2: glyph \"a\"'s `top_mark_y` is a float, not an integer"
        );
        assert_eq!(
            refused("base", "glyphs:\n  a: {base: 1}\n"),
            ":2: glyph \"a\"'s `base` is an integer, not a string"
        );
        assert_eq!(
            refused("mark", "glyphs:\n  a: {is_mark: 1}\n"),
            ":2: glyph \"a\"'s `is_mark` is an integer, not a boolean"
        );
        assert_eq!(
            refused("adjust", "glyphs:\n  a: {base_y_adjust: {o: 1.5}}\n"),
            ":2: glyph \"a\"'s `base_y_adjust`[\"o\"] is a float, not an integer"
        );
        assert_eq!(
            refused("advance-list", "glyphs:\n  a: {advance_width: [6]}\n"),
            ":2: glyph \"a\"'s `advance_width` is a list, not an integer"
        );
        assert_eq!(
            refused("advance-null", "glyphs:\n  a: {advance_width: ~}\n"),
            ":2: glyph \"a\"'s `advance_width` is null, not an integer"
        );
        assert!(
            refused("leading-zero", "glyphs:\n  a: {y_offset: 017}\n").contains("leading zero")
        );
        assert!(
            refused("tag", "glyphs:\n  a: !!map {}\n").contains("the tag !!map is not allowed")
        );
        assert_eq!(
            refused(
                "other-document",
                "glyphs:\n  a: {bitmap: &X ['#']}\n---\nglyphs:\n  b: {bitmap: *X}\n"
            ),
            ":5: an alias names a collection that holds it, or an anchor of another document"
        );
        assert!(refused("syntax", "glyphs: [\n").starts_with(':'));
        assert_eq!(
            refused("no-size", "metadata:\n  font_name: F\n"),
            ":2: `metadata` has no `pixel_size`"
        );
        assert_eq!(
            refused("size", "metadata:\n  pixel_size: 50.0\n"),
            ":2: `metadata.pixel_size` is a float, not an integer"
        );
        assert_eq!(
            refused("list-metadata", "metadata: [a]\n"),
            ":1: `metadata` is a list, not a mapping"
        );
        for (name, held) in [
            ("no-metadata", "glyphs: {}\n"),
            ("null-metadata", "metadata:\n"),
            ("empty-metadata", "metadata: {}\n"),
            (
                "cleared-metadata",
                "metadata: {pixel_size: 50}\n---\nmetadata:\n",
            ),
        ] {
            let (_, paths) = written(name, &[("a.yaml", held)]);
            assert_eq!(
                read_sources(&paths).unwrap_err(),
                "no glyph file holds the font's `metadata`, whose `pixel_size` the intent reads",
                "{name}"
            );
        }
        let missing = format!("{}/none.yaml", env!("CARGO_MANIFEST_DIR"));
        assert!(
            read_sources(std::slice::from_ref(&missing))
                .unwrap_err()
                .starts_with(&format!("{missing}: "))
        );
    }

    /// The glyph-name map holds code points, an empty one holds none, and what is no mapping of names to code points is refused.
    #[test]
    fn the_glyph_name_map_holds_code_points() {
        let parse = |held: &str| parse_glyph_names(held, "names.yaml");
        let names = parse("space: 0x0020\nqsPea: 0xE650\nu: 117\n").unwrap();
        assert_eq!(names.get("qsPea"), Some(&0xE650));
        assert_eq!(names.len(), 3);
        assert!(parse("").unwrap().is_empty());
        assert!(parse("~\n").unwrap().is_empty());
        assert!(parse("{}\n").unwrap().is_empty());
        let refused = |held: &str| parse(held).unwrap_err();
        assert_eq!(
            refused("- a\n"),
            "names.yaml: the glyph-name map is no mapping"
        );
        assert_eq!(
            refused("a\n"),
            "names.yaml: the glyph-name map is no mapping"
        );
        assert_eq!(
            refused("a: 0x110000\n"),
            "names.yaml:1: 1114112 is not a code point"
        );
        assert_eq!(refused("a: -1\n"), "names.yaml:1: -1 is not a code point");
        assert_eq!(
            refused("a: '0x41'\n"),
            "names.yaml:1: the code point of \"a\" is a string, not an integer"
        );
        assert_eq!(
            refused("a: 1\na: 2\n"),
            "names.yaml:2: the key \"a\" is already in the glyph-name map, at line 1"
        );
        assert_eq!(
            refused("a: 1\n---\nb: 2\n"),
            "names.yaml:2: a file holds one YAML document, and this is a second"
        );
        let (_, paths) = written("names", &[("names.yaml", "qsPea: 0xE650\n")]);
        assert_eq!(
            read_glyph_names(&paths[0]).unwrap().get("qsPea"),
            Some(&0xE650)
        );
        let missing = format!("{}/none.yaml", env!("CARGO_MANIFEST_DIR"));
        assert!(
            read_glyph_names(&missing)
                .unwrap_err()
                .starts_with(&format!("{missing}: "))
        );
    }

    /// The request's `intent_sources` reads strictly, and keeps a scalar `advance_width` that is no integer for the refusal that names its glyph.
    #[test]
    fn the_request_s_sources_read_strictly() {
        let good = serde_json::json!({
            "glyphs": [
                {"name": "qsPea", "bitmap": ["#####", "#"], "y_offset": 0, "advance_width": null},
                {"name": "qsTea", "bitmap": [], "y_offset": -3, "advance_width": 4},
                {"name": "qsOy", "bitmap": [], "y_offset": 0, "advance_width": 6.0},
            ],
            "rune_codepoints": {"qsPea": 0xE650, "qsPea_qsTea": null},
            "glyph_files": null,
            "glyph_names": "names.yaml",
            "root": "/checkout",
        });
        let sources = IntentSources::parse(&good).unwrap();
        assert_eq!(
            sources.glyphs[0],
            Minted {
                name: "qsPea".to_owned(),
                bitmap: Bitmap {
                    id: None,
                    rows: 2,
                    width: 5
                },
                advance: Advance::Absent,
            }
        );
        assert_eq!(sources.glyphs[1].advance, Advance::Whole(4));
        assert_eq!(sources.glyphs[2].advance, Advance::Other("6.0".to_owned()));
        assert_eq!(sources.rune_codepoints["qsPea"], Some(0xE650));
        assert_eq!(sources.rune_codepoints["qsPea_qsTea"], None);
        assert!(sources.glyph_files.is_none());
        let edits: [(&str, Value, &str); 8] = [
            (
                "/glyphs/0/advance_width",
                serde_json::json!(9_223_372_036_854_775_808_u64),
                "intent_sources.glyphs[0].advance_width is 9223372036854775808, out of the range of a 64-bit integer",
            ),
            (
                "/glyphs/0/advance_width",
                serde_json::json!([6]),
                "intent_sources.glyphs[0].advance_width is neither an integer nor null",
            ),
            (
                "/glyphs/0/bitmap",
                serde_json::json!([1]),
                "a row of intent_sources.glyphs[0].bitmap is a number, not a string",
            ),
            (
                "/glyphs/0/y_offset",
                serde_json::json!("0"),
                "intent_sources.glyphs[0].y_offset is a string, not an integer within 64 bits",
            ),
            (
                "/glyphs/0",
                serde_json::json!({"name": "a"}),
                "intent_sources.glyphs[0] holds the fields [\"name\"], where it holds exactly",
            ),
            (
                "/rune_codepoints/qsPea",
                serde_json::json!("E650"),
                "intent_sources.rune_codepoints[\"qsPea\"] is a string, not an integer within 64 bits",
            ),
            (
                "/glyph_files",
                serde_json::json!("a.yaml"),
                "intent_sources.glyph_files is a string, not a list",
            ),
            (
                "/root",
                Value::Null,
                "intent_sources.root is null, not a string",
            ),
        ];
        for (pointer, value, phrase) in edits {
            let mut bad = good.clone();
            *bad.pointer_mut(pointer).expect("the pointer") = value;
            let error = IntentSources::parse(&bad).unwrap_err();
            assert!(error.starts_with(phrase), "{pointer}: {error}");
        }
        let mut short = good;
        short.as_object_mut().unwrap().remove("root");
        assert!(
            IntentSources::parse(&short)
                .unwrap_err()
                .contains("holds the fields")
        );
    }
}
