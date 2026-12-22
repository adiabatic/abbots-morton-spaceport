//! A settlement configuration's tables as the glyph chain reads them from a build directory: its windows head, its head file and its join table, which a table build leaves ([`crate::table_build`]) and `table.read_windows_head` and `table.read_join_tsv` read back.
//!
//! **The windows head** (`table.windows_head_path`) is the segment format's head (`row_delta.Head.document`): one JSON object with exactly the fields `format` (`ams-row-delta-head/1`), `output` (the head's file name less `.head`), `generation` and `content` (counts), `stamps`, `base` and `segments` (each part exactly `row_delta.Part.document`'s fields, named for the output and the generation) and `merge`, which must be `key`. Its stamps must hold `inputs`, the build's stamp, which must be the one the caller names, and `head_file`, exactly `{"name", "size", "sha256"}`. The parts themselves are not read: the glyph chain reads no window row.
//!
//! **The head file** (`table.windows_head_file`) must be the one the `head_file` stamp names, by name, size and SHA-256, checked before it is unpacked ([`crate::gzip`]), so a head file a build left without committing its head reads as a missing build, as `table._head_file_bytes` refuses it. It unpacks to one line ending in its newline: the marker `# ams-windows/3`, a tab and a JSON object holding no key twice, with nothing after it. The object must hold the keys `table._windows_of` reads without a default (`config`, `inputs`, `cells`, `rules`, `identity_guard_rules`, `cited_provenance`, `deep_classes`), and its `config` must be the configuration and its `inputs` the head's `inputs` stamp. Of its values the glyph chain keeps, as the line streams:
//!
//! - `cells`, the reachable cells, each `[rune, stance, entry, exit, [adjustments]]` with `entry` and `exit` a height or null;
//! - `rules`, each the nine fields `artifacts::write_windows` writes (an input and an outcome string, five slots each null or a list of strings, a provenance list of strings, a boolean flag), of which it keeps the count and the provenance;
//! - `cited_provenance`, a list of strings;
//! - each of `table.BESIDE_KEYS` the line holds, a list of labels, kept sorted with no repeat, as `table._windows_of` keeps a `frozenset`; a key the line lacks is absent, as `None` is there.
//!
//! When the emission reads the tables too ([`crate::emit`]), the reader also keeps what the settlement lookup is emitted from ([`Shipping`]): every rule whole, its labels interned in one [`Labels`] pool shared by every configuration, `fold_order` (a list of configuration names) and `buckets` (a list of counts), each empty where the line lacks it, as `table._windows_of` reads them with a default, and `deep_classes`, each `[token, [member, …]]`. A label must be printable ASCII with no space, quotation mark or backslash, since it is written into the feature text as a glyph name and into the emitter's messages as Python's `repr`, and a slot that is a list is never empty, since `artifacts::write_windows` writes an empty slot as null; the reader refuses either.
//!
//! For the table gates ([`crate::table_gates`]) the reader keeps two other keys instead ([`read_gate_table`]), each empty where the line lacks it, as `table._windows_of` reads them: `certificates`, a list a rule of the tokens that spell its certificate, and `imports`, each the eight strings `artifacts::write_windows` writes of an imported window. Of the rules it keeps the SHA-256 of the settlement table that holds them ([`GateTable::settlement`]), each label and slot held to what the emission holds one to, since a table's row separates them by spaces and tabs.
//!
//! The values of every other key are skipped unread.
//!
//! **The join table** (`joins-<config>.tsv`) is read by the kernel's reader (`ams_kernel::artifacts::read_join_tsv`), which the kern stage's own collection reads it with, and must name the configuration.

use std::io::Read as _;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::Path;

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::kern_input::{BESIDE_KEYS, KernCell};
use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::gzip;

/// Opens the regular file at `path` to read it, and refuses anything else there, a pipe or a device whose opening or reading could wait for another process: it is opened without waiting and then looked at.
pub fn open_regular(path: &Path) -> std::io::Result<std::fs::File> {
    let file = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK)
        .open(path)?;
    if file.metadata()?.is_file() {
        return Ok(file);
    }
    Err(std::io::Error::new(
        std::io::ErrorKind::InvalidInput,
        "not a regular file",
    ))
}

/// The bytes of the regular file at `path` ([`open_regular`]).
pub fn read_regular(path: &Path) -> std::io::Result<Vec<u8>> {
    let mut bytes = Vec::new();
    open_regular(path)?.read_to_end(&mut bytes)?;
    Ok(bytes)
}

/// The text of the regular file at `path` ([`open_regular`]).
pub fn read_regular_text(path: &Path) -> std::io::Result<String> {
    let mut text = String::new();
    open_regular(path)?.read_to_string(&mut text)?;
    Ok(text)
}

/// `row_delta.HEAD_FORMAT`.
const HEAD_FORMAT: &str = "ams-row-delta-head/1";
/// `table.WINDOWS_MARKER`: the head line's opening, the format and a tab.
const WINDOWS_MARKER: &str = "# ams-windows/3\t";
/// `table.INPUTS_STAMP` and `table.HEAD_FILE_STAMP`.
const INPUTS_STAMP: &str = "inputs";
const HEAD_FILE_STAMP: &str = "head_file";
const HEAD_FIELDS: &[&str] = &[
    "format",
    "output",
    "generation",
    "content",
    "stamps",
    "base",
    "segments",
    "merge",
];
const PART_FIELDS: &[&str] = &["name", "size", "sha256", "rows", "rows_bytes"];
const HEAD_FILE_FIELDS: &[&str] = &["name", "size", "sha256"];
/// The keys of the head line `table._windows_of` reads without a default.
const HEAD_LINE_KEYS: &[&str] = &[
    "config",
    "inputs",
    "cells",
    "rules",
    "identity_guard_rules",
    "cited_provenance",
    "deep_classes",
];

/// The paths of one configuration's three files, as the caller names them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TablePaths {
    pub config: String,
    pub head: String,
    pub head_file: String,
    pub joins: String,
}

/// One configuration's tables, as the module docstring says.
#[derive(Debug)]
pub struct Table {
    pub config: String,
    /// The reachable cells, in the head's order with no repeat.
    pub cells: Vec<KernCell>,
    /// Each of [`BESIDE_KEYS`]' lists, sorted with no repeat, or `None` where the head lacks the key.
    pub beside: [Option<Vec<String>>; 6],
    /// The cited provenance and every rule's provenance, which the dead-policy check counts as exercised.
    pub cited: HashSet<String>,
    /// How many rules the head holds.
    pub rules: usize,
}

/// Glyph labels interned to small integers, so the rules of every configuration hold each label's text once.
#[derive(Debug, Default)]
pub struct Labels {
    ids: HashMap<String, u32>,
    names: Vec<String>,
    /// Whether each label has been read as a glyph label and admitted ([`admissible_label`]); a provenance string shares the pool and is not checked.
    admitted: Vec<bool>,
}

impl Labels {
    /// The label's integer, minted on first sight.
    pub fn intern(&mut self, text: &str) -> u32 {
        if let Some(&id) = self.ids.get(text) {
            return id;
        }
        let id = u32::try_from(self.names.len()).expect("far fewer than four billion labels");
        self.names.push(text.to_owned());
        self.admitted.push(false);
        self.ids.insert(text.to_owned(), id);
        id
    }

    /// The glyph label's integer, the label checked ([`admissible_label`]) the first time it is read as a glyph label, whatever the pool held it as before; `None` for a label the check refuses.
    pub fn intern_glyph(&mut self, text: &str) -> Option<u32> {
        if let Some(&id) = self.ids.get(text)
            && self.admitted[id as usize]
        {
            return Some(id);
        }
        if !admissible_label(text) {
            return None;
        }
        let id = self.intern(text);
        self.admitted[id as usize] = true;
        Some(id)
    }

    /// The label's integer, if it has been interned.
    pub fn get(&self, text: &str) -> Option<u32> {
        self.ids.get(text).copied()
    }

    /// The text of label `id`.
    pub fn name(&self, id: u32) -> &str {
        &self.names[id as usize]
    }

    /// How many labels the pool holds.
    #[cfg(test)]
    pub fn len(&self) -> usize {
        self.names.len()
    }
}

/// Whether `label` is a label the reader admits: printable ASCII with no space, quotation mark or backslash.
pub fn admissible_label(label: &str) -> bool {
    !label.is_empty()
        && label
            .bytes()
            .all(|byte| (b'!'..=b'~').contains(&byte) && !matches!(byte, b'\'' | b'"' | b'\\'))
}

/// One rule of a head, as `table.Rule` holds it, its labels interned.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rule {
    pub input: u32,
    /// The backtrack and the four lookahead slots, in that order, each its members in the head's order or `None`.
    pub slots: [Option<Box<[u32]>>; 5],
    pub outcome: u32,
    pub provenance: Box<[u32]>,
    pub joint: bool,
}

/// What the emission reads of a head beside what the glyph chain keeps, as the module docstring says.
#[derive(Debug, Default)]
pub struct Shipping {
    pub rules: Vec<Rule>,
    pub fold_order: Vec<String>,
    pub buckets: Vec<u64>,
    pub deep_classes: Vec<(String, Vec<String>)>,
}

/// What the table gates read of a configuration's head line, as the module docstring says.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct GateTable {
    /// How many rules the line holds.
    pub rules: usize,
    /// The SHA-256 of the settlement table (`settlement-<config>.tsv`) that holds those rules, as the kernel writes it beside the head line (`artifacts::settlement_tsv`).
    pub settlement: String,
    pub certificates: Vec<Vec<String>>,
    pub imports: Vec<Import>,
}

/// One imported window (`table.DecisionTable.imports`).
pub type Import = [String; 8];

fn shape(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "a list",
        Value::Object(_) => "an object",
    }
}

/// `value` as an object holding exactly `fields`.
fn record<'v>(
    value: &'v Value,
    what: &str,
    fields: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    let mut held: Vec<&str> = map.keys().map(String::as_str).collect();
    held.sort_unstable();
    let mut wanted = fields.to_vec();
    wanted.sort_unstable();
    if held != wanted {
        return Err(format!(
            "{what} holds the fields {held:?}, where the writer writes exactly {wanted:?}"
        ));
    }
    Ok(map)
}

fn count_of(value: &Value, what: &str) -> Result<u64, String> {
    value
        .as_u64()
        .ok_or_else(|| format!("{what} is {}, not a count", shape(value)))
}

fn string_of<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

fn file_name(path: &str) -> &str {
    Path::new(path)
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or(path)
}

/// One part of a head (`row_delta.Part.parse`), which must be named `name`.
fn check_part(value: &Value, what: &str, name: &str) -> Result<(), String> {
    let part = record(value, what, PART_FIELDS)?;
    if string_of(&part["name"], &format!("{what}.name"))? != name {
        return Err(format!("{what} is not named {name}"));
    }
    count_of(&part["size"], &format!("{what}.size"))?;
    string_of(&part["sha256"], &format!("{what}.sha256"))?;
    count_of(&part["rows"], &format!("{what}.rows"))?;
    count_of(&part["rows_bytes"], &format!("{what}.rows_bytes"))?;
    Ok(())
}

/// The head's `inputs` stamp and the head file's line, checked as the module docstring says.
fn head_line(paths: &TablePaths, inputs: &str) -> Result<String, String> {
    let head_path = paths.head.as_str();
    let text =
        read_regular_text(Path::new(head_path)).map_err(|error| format!("{head_path}: {error}"))?;
    let value: Value =
        serde_json::from_str(&text).map_err(|error| format!("{head_path}: not JSON: {error}"))?;
    let at = |error: String| format!("{head_path}: {error}");
    let head = record(&value, "the head", HEAD_FIELDS).map_err(at)?;
    if head["format"].as_str() != Some(HEAD_FORMAT) {
        return Err(at(format!("not an {HEAD_FORMAT} head")));
    }
    let Some(output) = file_name(head_path).strip_suffix(".head") else {
        return Err(at("a head's name ends in .head".to_owned()));
    };
    if head["output"].as_str() != Some(output) {
        return Err(at(format!(
            "the head names the output {}, not {output}",
            head["output"]
        )));
    }
    let generation = count_of(&head["generation"], "generation").map_err(at)?;
    count_of(&head["content"], "content").map_err(at)?;
    if head["merge"].as_str() != Some("key") {
        return Err(at(format!(
            "the head merges its parts by {}",
            head["merge"]
        )));
    }
    check_part(
        &head["base"],
        "base",
        &format!("{output}.{generation}.base"),
    )
    .map_err(at)?;
    let Value::Array(segments) = &head["segments"] else {
        return Err(at("the head's segments are not a list".to_owned()));
    };
    for (number, segment) in (1usize..).zip(segments) {
        check_part(
            segment,
            &format!("segment {number}"),
            &format!("{output}.{generation}.{number}.delta"),
        )
        .map_err(at)?;
    }
    let Value::Object(stamps) = &head["stamps"] else {
        return Err(at("the head's stamps are not an object".to_owned()));
    };
    let stamped = match stamps.get(INPUTS_STAMP) {
        Some(Value::String(stamped)) => stamped.as_str(),
        _ => return Err(at(format!("the head records no {INPUTS_STAMP} stamp"))),
    };
    if stamped != inputs {
        return Err(at(format!(
            "the head is stamped {stamped:?} where the build is stamped {inputs:?}"
        )));
    }
    let null = Value::Null;
    let recorded = record(
        stamps.get(HEAD_FILE_STAMP).unwrap_or(&null),
        &format!("the {HEAD_FILE_STAMP} stamp"),
        HEAD_FILE_FIELDS,
    )
    .map_err(at)?;
    let head_file = paths.head_file.as_str();
    if recorded["name"].as_str() != Some(file_name(head_file)) {
        return Err(at(format!(
            "the head names no head file {}",
            file_name(head_file)
        )));
    }
    let raw =
        read_regular(Path::new(head_file)).map_err(|error| format!("{head_file}: {error}"))?;
    let digest: String = sha2::Sha256::digest(&raw)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    if recorded["size"].as_u64() != u64::try_from(raw.len()).ok()
        || recorded["sha256"].as_str() != Some(digest.as_str())
    {
        return Err(format!(
            "{head_file} is not the head file its head records: the build that wrote it never committed"
        ));
    }
    let unpacked = gzip::gunzip(&raw).map_err(|error| format!("{head_file}: {error}"))?;
    drop(raw);
    let line = String::from_utf8(unpacked)
        .map_err(|error| format!("{head_file}: the head line is not UTF-8: {error}"))?;
    Ok(line)
}

/// What one head line holds, `line` with its newline: read as it streams and held to the module docstring's form, `config` and the stamp `inputs`, a refusal naming it `name`. `labels` is [`read_table`]'s, and with `gates` what a [`GateTable`] holds is kept.
fn read_line(
    line: &str,
    name: &str,
    config: &str,
    inputs: &str,
    labels: Option<&mut Labels>,
    gates: bool,
) -> Result<head_line::Line, String> {
    let Some(body) = line.strip_suffix('\n').filter(|body| !body.contains('\n')) else {
        return Err(format!("{name} is not one line"));
    };
    let Some(payload) = body.strip_prefix(WINDOWS_MARKER) else {
        return Err(format!("{name} is not an ams-windows/3 head line"));
    };
    let at = |error: String| format!("{name}: the head line {error}");
    let mut reader = serde_json::Deserializer::from_str(payload);
    let read = serde::Deserializer::deserialize_map(
        &mut reader,
        head_line::LineVisitor {
            labels,
            gates: gates.then_some(config),
            line: head_line::Line::default(),
        },
    )
    .and_then(|read| reader.end().map(|()| read))
    .map_err(|error| at(format!("does not read: {error}")))?;
    if let Some(missing) = HEAD_LINE_KEYS
        .iter()
        .find(|key| !read.keys.iter().any(|seen| seen == *key))
    {
        return Err(at(format!("has no {missing:?}")));
    }
    let found = read.config.as_deref().unwrap_or_default();
    if found != config {
        return Err(at(format!("is {found}'s, not {config}'s")));
    }
    let stamped = read.inputs.as_deref().unwrap_or_default();
    if stamped != inputs {
        return Err(at(format!(
            "is stamped {stamped:?} where its head records {inputs:?}"
        )));
    }
    Ok(read)
}

/// How many rules the head line `line` holds, once it is held to the module docstring's form, `config` and the stamp `inputs`, a refusal naming it `name`: what the table build's driver checks of a payload's head line before it commits a head over it ([`crate::table_build`]).
pub fn head_line_rules(
    line: &[u8],
    name: &str,
    config: &str,
    inputs: &str,
) -> Result<usize, String> {
    let line = std::str::from_utf8(line)
        .map_err(|error| format!("{name}: the head line is not UTF-8: {error}"))?;
    let read = read_line(line, name, config, inputs, None, false)?;
    Ok(read.rules.map_or(0, |rules| rules.count))
}

/// What the table gates read of the head line `line`, checked as [`head_line_rules`] checks one: what [`read_gate_table`] gives of the head once it is committed.
pub fn gate_table(
    line: &[u8],
    name: &str,
    config: &str,
    inputs: &str,
) -> Result<GateTable, String> {
    let line = std::str::from_utf8(line)
        .map_err(|error| format!("{name}: the head line is not UTF-8: {error}"))?;
    let read = read_line(line, name, config, inputs, None, true)?;
    let rules = read.rules.unwrap_or_default();
    Ok(GateTable {
        rules: rules.count,
        settlement: rules.settlement,
        certificates: read.certificates,
        imports: read.imports,
    })
}

/// Reads what the table gates need of one configuration's tables, its head and its head file checked as [`read_table`] checks them. Its join table is not read.
pub fn read_gate_table(paths: &TablePaths, inputs: &str) -> Result<GateTable, String> {
    let line = head_line(paths, inputs)?;
    gate_table(line.as_bytes(), &paths.head_file, &paths.config, inputs)
}

/// Reads one configuration's tables, as the module docstring says: what its head line holds, and its join table. `inputs` is the stamp the build's heads must carry. With `labels`, it also keeps what the emission reads ([`Shipping`]), its labels interned there.
pub fn read_table(
    paths: &TablePaths,
    inputs: &str,
    labels: Option<&mut Labels>,
) -> Result<(Table, JoinTable, Option<Shipping>), String> {
    let line = head_line(paths, inputs)?;
    let head_file = paths.head_file.as_str();
    let mut read = read_line(&line, head_file, &paths.config, inputs, labels, false)?;
    drop(line);
    let shipping = read.shipping.take();
    let (Some(cells), Some(rules), Some(cited)) = (read.cells, read.rules, read.cited) else {
        unreachable!("every key the head line must hold was read")
    };
    let mut seen: HashSet<KernCell> = HashSet::default();
    let cells: Vec<KernCell> = cells
        .into_iter()
        .filter(|cell| seen.insert(cell.clone()))
        .collect();
    let mut cited_all: HashSet<String> = cited.into_iter().collect();
    cited_all.extend(rules.provenance);
    let beside = read.beside.map(|list| {
        list.map(|mut labels| {
            labels.sort_unstable();
            labels.dedup();
            labels
        })
    });
    let text = read_regular_text(Path::new(&paths.joins))
        .map_err(|error| format!("{}: {error}", paths.joins))?;
    let joins = ams_kernel::artifacts::read_join_tsv(&text)
        .map_err(|error| format!("{}: {error}", paths.joins))?;
    if joins.config != paths.config {
        return Err(format!(
            "{}: the join table is {}'s, not {}'s",
            paths.joins, joins.config, paths.config
        ));
    }
    let table = Table {
        config: paths.config.clone(),
        cells,
        beside,
        cited: cited_all,
        rules: rules.count,
    };
    Ok((table, joins, shipping))
}

/// The position of `key` in [`BESIDE_KEYS`].
fn beside_position(key: &str) -> Option<usize> {
    BESIDE_KEYS.iter().position(|known| *known == key)
}

/// The head line read as it streams, keeping only what its reader reads: a configuration's line is megabytes of JSON, mostly rules whose slots list every member, and a tree of it would hold several times that.
mod head_line {
    use std::fmt;

    use ams_kernel::hash::HashSet;
    use ams_kernel::kern_input::KernCell;
    use serde::de::{
        self, Deserialize, DeserializeSeed, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor,
    };
    use sha2::Digest as _;

    use super::{Import, Labels, Rule, Shipping, admissible_label, beside_position};

    /// The keys the line held, in order, and the values its reader reads.
    #[derive(Default)]
    pub struct Line {
        pub keys: Vec<String>,
        pub config: Option<String>,
        pub inputs: Option<String>,
        pub cells: Option<Vec<KernCell>>,
        pub rules: Option<Rules>,
        pub cited: Option<Vec<String>>,
        pub beside: [Option<Vec<String>>; 6],
        /// What the emission reads, when the reader was handed a label pool.
        pub shipping: Option<Shipping>,
        /// What the table gates read, when the reader was asked for it.
        pub certificates: Vec<Vec<String>>,
        pub imports: Vec<Import>,
    }

    /// Reads the line's object, refusing a key it holds twice and skipping the values of the keys its reader does not read. With `labels`, it keeps the rules whole and the keys only the emission reads.
    pub struct LineVisitor<'l> {
        pub labels: Option<&'l mut Labels>,
        /// The configuration whose settlement table the rules are hashed as, when the table gates read the line.
        pub gates: Option<&'l str>,
        pub line: Line,
    }

    impl<'de> Visitor<'de> for LineVisitor<'_> {
        type Value = Line;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Line, A::Error> {
            let LineVisitor {
                mut labels,
                gates,
                mut line,
            } = self;
            if labels.is_some() {
                line.shipping = Some(Shipping::default());
            }
            while let Some(key) = map.next_key::<String>()? {
                if line.keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                match (key.as_str(), line.shipping.as_mut()) {
                    ("config", _) => line.config = Some(map.next_value()?),
                    ("inputs", _) => line.inputs = Some(map.next_value()?),
                    ("cells", _) => {
                        let cells: Vec<Cell> = map.next_value()?;
                        line.cells = Some(cells.into_iter().map(|cell| cell.0).collect());
                    }
                    ("rules", Some(shipping)) => {
                        let pool = labels.as_deref_mut().expect("a pool keeps the rules");
                        let kept = map.next_value_seed(KeptRules { labels: &mut *pool })?;
                        let cited: HashSet<u32> = kept
                            .iter()
                            .flat_map(|rule| rule.provenance.iter().copied())
                            .collect();
                        line.rules = Some(Rules {
                            count: kept.len(),
                            provenance: cited
                                .into_iter()
                                .map(|id| pool.name(id).to_owned())
                                .collect(),
                            settlement: String::new(),
                        });
                        shipping.rules = kept;
                    }
                    ("rules", None) => {
                        line.rules = Some(match gates {
                            Some(config) => map.next_value_seed(SettlementRules { config })?,
                            None => map.next_value()?,
                        });
                    }
                    ("cited_provenance", _) => line.cited = Some(map.next_value()?),
                    ("certificates", _) if gates.is_some() => {
                        line.certificates = map.next_value()?
                    }
                    ("imports", _) if gates.is_some() => line.imports = map.next_value()?,
                    ("fold_order", Some(shipping)) => shipping.fold_order = map.next_value()?,
                    ("buckets", Some(shipping)) => shipping.buckets = map.next_value()?,
                    ("deep_classes", Some(shipping)) => {
                        shipping.deep_classes = map.next_value()?;
                    }
                    (other, _) => match beside_position(other) {
                        Some(position) => line.beside[position] = Some(map.next_value()?),
                        None => {
                            map.next_value::<IgnoredAny>()?;
                        }
                    },
                }
                line.keys.push(key);
            }
            Ok(line)
        }
    }

    /// A cell, `[rune, stance, entry, exit, [adjustments]]`.
    struct Cell(KernCell);

    impl<'de> Deserialize<'de> for Cell {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            let (rune, stance, entry, exit, adjustments) =
                <(String, String, Option<String>, Option<String>, Vec<String>)>::deserialize(
                    deserializer,
                )?;
            Ok(Cell(KernCell {
                rune,
                stance,
                entry,
                exit,
                adjustments,
            }))
        }
    }

    /// How many rules the line holds and every provenance string they carry, each rule checked to be the nine fields `artifacts::write_windows` writes: `[input, five slots, outcome, provenance, joint]`, each slot null or a list of strings, the input and the outcome strings, the provenance a list of strings and the flag a boolean.
    #[derive(Default)]
    pub struct Rules {
        pub count: usize,
        pub provenance: Vec<String>,
        /// [`super::GateTable::settlement`], when the table gates read the line, which leaves the provenance out.
        pub settlement: String,
    }

    impl<'de> Deserialize<'de> for Rules {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RulesVisitor;
            impl<'de> Visitor<'de> for RulesVisitor {
                type Value = Rules;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a list of rules")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
                    let mut rules = Rules::default();
                    while let Some(rule) = seq.next_element::<RuleProvenance>()? {
                        rules.count += 1;
                        rules.provenance.extend(rule.0);
                    }
                    Ok(rules)
                }
            }
            deserializer.deserialize_seq(RulesVisitor)
        }
    }

    /// The rules hashed as `config`'s settlement table: the comment that names the configuration, the column line, and each rule's row (`artifacts::settlement_tsv`).
    struct SettlementRules<'c> {
        config: &'c str,
    }

    impl<'de> DeserializeSeed<'de> for SettlementRules<'_> {
        type Value = Rules;

        fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Rules, D::Error> {
            deserializer.deserialize_seq(self)
        }
    }

    impl<'de> Visitor<'de> for SettlementRules<'_> {
        type Value = Rules;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a list of rules")
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
            let mut hash = sha2::Sha256::new();
            hash.update(format!("# settlement table, config {}\n", self.config));
            hash.update("input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n");
            let mut count = 0;
            while let Some(rule) = seq.next_element::<RuleFields>()? {
                hash.update(settlement_row(&rule).map_err(de::Error::custom)?);
                count += 1;
            }
            Ok(Rules {
                count,
                provenance: Vec::new(),
                settlement: hash
                    .finalize()
                    .iter()
                    .map(|byte| format!("{byte:02x}"))
                    .collect(),
            })
        }
    }

    type RuleSlot = Option<Vec<String>>;
    /// A rule's nine fields, as [`Rules`] lists them.
    type RuleFields = (
        String,
        RuleSlot,
        RuleSlot,
        RuleSlot,
        RuleSlot,
        RuleSlot,
        String,
        Vec<String>,
        bool,
    );

    /// A rule's row of the settlement table: the input, the slots, the outcome, whether it is joint, and its provenance with each pointer once and none that is empty.
    fn settlement_row(rule: &RuleFields) -> Result<String, String> {
        let (input, back, one, two, three, four, outcome, provenance, joint) = rule;
        let mut row = String::new();
        let mut put = |label: &str, end: char| {
            if !admissible_label(label) {
                return Err(format!(
                    "names the label {label:?}, which is not printable ASCII free of spaces, quotation marks and backslashes, as every glyph name is"
                ));
            }
            row.push_str(label);
            row.push(end);
            Ok(())
        };
        put(input, '\t')?;
        for slot in [back, one, two, three, four] {
            let Some(members) = slot else {
                put("-", '\t')?;
                continue;
            };
            let Some((last, rest)) = members.split_last() else {
                return Err(
                    "holds a rule whose slot is an empty list, which the kernel writes as null"
                        .to_owned(),
                );
            };
            for member in rest {
                put(member, ' ')?;
            }
            put(last, '\t')?;
        }
        put(outcome, '\t')?;
        put(if *joint { "joint" } else { "-" }, '\t')?;
        let mut pointers: Vec<&str> = Vec::new();
        for pointer in provenance {
            if !pointer.is_empty() && !pointers.contains(&pointer.as_str()) {
                pointers.push(pointer);
            }
        }
        row.push_str(&pointers.join("; "));
        row.push('\n');
        Ok(row)
    }

    /// One rule's provenance.
    struct RuleProvenance(Vec<String>);

    impl<'de> Deserialize<'de> for RuleProvenance {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RuleVisitor;
            impl<'de> Visitor<'de> for RuleVisitor {
                type Value = RuleProvenance;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a rule's nine fields")
                }

                fn visit_seq<A: SeqAccess<'de>>(
                    self,
                    mut seq: A,
                ) -> Result<RuleProvenance, A::Error> {
                    let short = |read: usize| de::Error::invalid_length(read, &RuleVisitor);
                    seq.next_element::<AnyString>()?.ok_or_else(|| short(0))?;
                    for read in 1..6 {
                        seq.next_element::<Option<Vec<AnyString>>>()?
                            .ok_or_else(|| short(read))?;
                    }
                    seq.next_element::<AnyString>()?.ok_or_else(|| short(6))?;
                    let provenance: Vec<String> = seq.next_element()?.ok_or_else(|| short(7))?;
                    seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
                    if seq.next_element::<IgnoredAny>()?.is_some() {
                        return Err(de::Error::invalid_length(10, &RuleVisitor));
                    }
                    Ok(RuleProvenance(provenance))
                }
            }
            deserializer.deserialize_seq(RuleVisitor)
        }
    }

    /// A string whose text is not kept.
    struct AnyString;

    impl<'de> Deserialize<'de> for AnyString {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct StringVisitor;
            impl Visitor<'_> for StringVisitor {
                type Value = AnyString;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a string")
                }

                fn visit_str<E: de::Error>(self, _text: &str) -> Result<AnyString, E> {
                    Ok(AnyString)
                }
            }
            deserializer.deserialize_str(StringVisitor)
        }
    }

    /// Every rule whole, in the line's order, each read as [`RuleProvenance`] checks it.
    struct KeptRules<'l> {
        labels: &'l mut Labels,
    }

    impl<'de> DeserializeSeed<'de> for KeptRules<'_> {
        type Value = Vec<Rule>;

        fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Vec<Rule>, D::Error> {
            deserializer.deserialize_seq(self)
        }
    }

    impl<'de> Visitor<'de> for KeptRules<'_> {
        type Value = Vec<Rule>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a list of rules")
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Vec<Rule>, A::Error> {
            let labels = self.labels;
            let mut rules = Vec::new();
            while let Some(rule) = seq.next_element_seed(KeptRule {
                labels: &mut *labels,
            })? {
                rules.push(rule);
            }
            Ok(rules)
        }
    }

    /// One rule whole.
    struct KeptRule<'l> {
        labels: &'l mut Labels,
    }

    impl<'de> DeserializeSeed<'de> for KeptRule<'_> {
        type Value = Rule;

        fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Rule, D::Error> {
            deserializer.deserialize_seq(self)
        }
    }

    impl<'de> Visitor<'de> for KeptRule<'_> {
        type Value = Rule;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a rule's nine fields")
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rule, A::Error> {
            let labels = self.labels;
            let short = |read: usize| de::Error::invalid_length(read, &"a rule's nine fields");
            let input = seq
                .next_element_seed(Label {
                    labels: &mut *labels,
                    glyph: true,
                })?
                .ok_or_else(|| short(0))?;
            let mut slots: [Option<Box<[u32]>>; 5] = Default::default();
            for (read, slot) in (1..6).zip(slots.iter_mut()) {
                *slot = seq
                    .next_element_seed(Slot {
                        labels: &mut *labels,
                    })?
                    .ok_or_else(|| short(read))?;
            }
            let outcome = seq
                .next_element_seed(Label {
                    labels: &mut *labels,
                    glyph: true,
                })?
                .ok_or_else(|| short(6))?;
            let provenance = seq
                .next_element_seed(LabelList {
                    labels: &mut *labels,
                    glyph: false,
                })?
                .ok_or_else(|| short(7))?;
            let joint = seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
            if seq.next_element::<IgnoredAny>()?.is_some() {
                return Err(de::Error::invalid_length(10, &"a rule's nine fields"));
            }
            Ok(Rule {
                input,
                slots,
                outcome,
                provenance: provenance.into_boxed_slice(),
                joint,
            })
        }
    }

    /// A label, interned; a glyph label must be one [`super::admissible_label`] admits ([`Labels::intern_glyph`]), a provenance string any string.
    struct Label<'l> {
        labels: &'l mut Labels,
        glyph: bool,
    }

    impl<'de> DeserializeSeed<'de> for Label<'_> {
        type Value = u32;

        fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<u32, D::Error> {
            deserializer.deserialize_str(self)
        }
    }

    impl Visitor<'_> for Label<'_> {
        type Value = u32;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a string")
        }

        fn visit_str<E: de::Error>(self, text: &str) -> Result<u32, E> {
            if !self.glyph {
                return Ok(self.labels.intern(text));
            }
            self.labels.intern_glyph(text).ok_or_else(|| {
                E::custom(format!(
                    "names the label {text:?}, which is not printable ASCII free of spaces, quotation marks and backslashes, as every glyph name is"
                ))
            })
        }
    }

    /// A list of labels.
    struct LabelList<'l> {
        labels: &'l mut Labels,
        glyph: bool,
    }

    impl<'de> DeserializeSeed<'de> for LabelList<'_> {
        type Value = Vec<u32>;

        fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Vec<u32>, D::Error> {
            deserializer.deserialize_seq(self)
        }
    }

    impl<'de> Visitor<'de> for LabelList<'_> {
        type Value = Vec<u32>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("a list of strings")
        }

        fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Vec<u32>, A::Error> {
            let labels = self.labels;
            let mut ids = Vec::new();
            while let Some(id) = seq.next_element_seed(Label {
                labels: &mut *labels,
                glyph: self.glyph,
            })? {
                ids.push(id);
            }
            Ok(ids)
        }
    }

    /// A slot: null, or a list of at least one glyph label.
    struct Slot<'l> {
        labels: &'l mut Labels,
    }

    impl<'de> DeserializeSeed<'de> for Slot<'_> {
        type Value = Option<Box<[u32]>>;

        fn deserialize<D: Deserializer<'de>>(
            self,
            deserializer: D,
        ) -> Result<Option<Box<[u32]>>, D::Error> {
            deserializer.deserialize_option(self)
        }
    }

    impl<'de> Visitor<'de> for Slot<'_> {
        type Value = Option<Box<[u32]>>;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("null or a list of labels")
        }

        fn visit_none<E: de::Error>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_some<D: Deserializer<'de>>(
            self,
            deserializer: D,
        ) -> Result<Self::Value, D::Error> {
            let members = LabelList {
                labels: self.labels,
                glyph: true,
            }
            .deserialize(deserializer)?;
            if members.is_empty() {
                return Err(de::Error::custom(
                    "holds a rule whose slot is an empty list, which the kernel writes as null",
                ));
            }
            Ok(Some(members.into_boxed_slice()))
        }
    }
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;

    const LINE: &str = r#"{"config":"default","inputs":"stamp","identity_guard_rules":0,"cited_provenance":["c"],"cells":[["qsIt","sole",null,"baseline",[]],["qsIt","sole",null,"baseline",[]],["qsTea","full","baseline",null,["locked"]]],"deep_classes":[],"rules":[["qsIt",null,["a","b"],null,null,null,"out",["p","q"],false]],"certificates":[[]],"zwnj_before":["b","a","a"],"edge_after":[]}"#;
    const JOINS: &str = "# join table, config default\nleft\tright\tjunction\textension\nqsIt.sole\tqsTea.full\tbreak\t0\n";

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/tables")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        directory
    }

    /// Writes a head file holding `line`, its windows head stamped `stamp`, and the join table, and returns their paths.
    fn written(name: &str, line: &str, stamp: &str) -> TablePaths {
        let directory = scratch(name);
        let packed = gzip::pack(format!("{WINDOWS_MARKER}{line}\n").as_bytes());
        let head_file = directory.join("windows-default.head.json.gz");
        std::fs::write(&head_file, &packed).expect("writable");
        let digest: String = sha2::Sha256::digest(&packed)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let head = serde_json::json!({
            "format": HEAD_FORMAT,
            "output": "windows-default.tsv.gz",
            "generation": 2,
            "content": 0,
            "stamps": {"inputs": stamp, "head_file": {"name": "windows-default.head.json.gz", "size": packed.len(), "sha256": digest}},
            "base": {"name": "windows-default.tsv.gz.2.base", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0},
            "segments": [{"name": "windows-default.tsv.gz.2.1.delta", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0}],
            "merge": "key",
        });
        let head_path = directory.join("windows-default.tsv.gz.head");
        std::fs::write(&head_path, head.to_string()).expect("writable");
        let joins = directory.join("joins-default.tsv");
        std::fs::write(&joins, JOINS).expect("writable");
        let text = |path: &Path| path.to_str().expect("Unicode").to_owned();
        TablePaths {
            config: "default".to_owned(),
            head: text(&head_path),
            head_file: text(&head_file),
            joins: text(&joins),
        }
    }

    /// The cells come once each in the head's order, the beside lists sorted with no repeat and absent where the head lacks them, the cited provenance with every rule's, and the join rows.
    #[test]
    fn a_head_reads_as_the_glyph_chain_keeps_it() {
        let (table, joins, shipping) =
            read_table(&written("whole", LINE, "stamp"), "stamp", None).expect("reads");
        assert!(shipping.is_none());
        assert_eq!(table.cells.len(), 2);
        assert_eq!(table.cells[1].adjustments, ["locked"]);
        assert_eq!(table.beside[0], Some(vec!["a".to_owned(), "b".to_owned()]));
        assert_eq!(table.beside[1], None);
        assert_eq!(table.beside[3], Some(Vec::new()));
        let mut cited: Vec<&String> = table.cited.iter().collect();
        cited.sort();
        assert_eq!(cited, ["c", "p", "q"]);
        assert_eq!(table.rules, 1);
        assert_eq!(joins.rows.len(), 1);
    }

    /// A head line the writers never write, a stamp other than the build's, and a head file other than the one the head records are refused by name.
    #[test]
    fn a_table_the_build_never_left_is_refused() {
        let refusal = |name: &str, line: &str, stamp: &str| {
            read_table(&written(name, line, stamp), "stamp", None).expect_err("refused")
        };
        assert!(
            refusal("stamp", LINE, "other")
                .contains("the head is stamped \"other\" where the build is stamped \"stamp\"")
        );
        assert!(
            refusal("config", &LINE.replace("\"default\"", "\"ss03\""), "stamp")
                .contains("is ss03's, not default's")
        );
        assert!(
            refusal(
                "twice",
                &LINE.replace(
                    "\"edge_after\":[]",
                    "\"edge_after\":[],\"config\":\"default\""
                ),
                "stamp"
            )
            .contains("holds \"config\" twice")
        );
        assert!(
            refusal(
                "missing",
                &LINE.replace("\"deep_classes\":[],", ""),
                "stamp"
            )
            .contains("has no \"deep_classes\"")
        );
        assert!(
            refusal("rule", &LINE.replace(",false]]", "]]"), "stamp").contains("does not read")
        );
        assert!(
            refusal(
                "inputs",
                &LINE.replace("\"inputs\":\"stamp\"", "\"inputs\":\"other\""),
                "stamp"
            )
            .contains("is stamped \"other\" where its head records \"stamp\"")
        );
        let paths = written("digest", LINE, "stamp");
        std::fs::write(&paths.head_file, gzip::pack(b"other\n")).expect("writable");
        assert!(
            read_table(&paths, "stamp", None)
                .expect_err("refused")
                .ends_with(
                    "is not the head file its head records: the build that wrote it never committed"
                )
        );
    }

    /// The gates' reading keeps the certificates and the imports, each empty where the line lacks it, and refuses an import of another length, a certificate that is no list of strings and either key held twice; the join table is not read.
    #[test]
    fn a_head_read_for_the_gates_keeps_its_certificates_and_its_imports() {
        let imported = r#"["a","b","c","d","e","f","g","default"]"#;
        let line = LINE.replace(
            "\"certificates\":[[]]",
            &format!("\"certificates\":[[\"qsIt\",\"space\"]],\"imports\":[{imported}]"),
        );
        let paths = written("gates", &line, "stamp");
        std::fs::remove_file(&paths.joins).expect("there");
        let table = read_gate_table(&paths, "stamp").expect("reads");
        assert_eq!(table.rules, 1);
        assert_eq!(table.certificates, [["qsIt", "space"]]);
        assert_eq!(
            table.imports,
            [["a", "b", "c", "d", "e", "f", "g", "default"]]
        );
        let plain = LINE.replace("\"certificates\":[[]],", "");
        let table =
            read_gate_table(&written("gates-bare", &plain, "stamp"), "stamp").expect("reads");
        assert_eq!(
            (table.rules, table.certificates.len(), table.imports.len()),
            (1, 0, 0)
        );
        for (name, from, to, said) in [
            (
                "seven",
                imported,
                r#"["a","b","c","d","e","f","g"]"#,
                "does not read",
            ),
            (
                "nine",
                imported,
                r#"["a","b","c","d","e","f","g","h","i"]"#,
                "does not read",
            ),
            ("number", r#"["qsIt","space"]"#, "[1]", "does not read"),
            (
                "certificates-twice",
                "\"imports\"",
                "\"certificates\":[],\"imports\"",
                "holds \"certificates\" twice",
            ),
            (
                "imports-twice",
                "\"imports\"",
                "\"imports\":[],\"imports\"",
                "holds \"imports\" twice",
            ),
        ] {
            let paths = written(&format!("gates-{name}"), &line.replace(from, to), "stamp");
            let refused = read_gate_table(&paths, "stamp").expect_err(name);
            assert!(refused.contains(said), "{refused}");
        }
    }

    /// The gates' reading hashes the rules as the settlement table that holds them, a joint rule and a repeated or empty provenance pointer included, and refuses a rule no row of one could hold.
    #[test]
    fn a_head_read_for_the_gates_names_the_settlement_table_it_goes_with() {
        let sha256 = |text: &str| -> String {
            let digest = sha2::Sha256::digest(text.as_bytes());
            digest.iter().map(|byte| format!("{byte:02x}")).collect()
        };
        let rule = r#"["qsIt",null,["a","b"],null,null,null,"out",["p","q"],false]"#;
        let two = LINE.replace(
            rule,
            &format!(
                r#"{rule},["b",["a"],null,null,null,["a","b","out"],"b",["q","","q","p"],true]"#
            ),
        );
        let table = read_gate_table(&written("gates-rows", &two, "stamp"), "stamp").expect("reads");
        assert_eq!(table.rules, 2);
        assert_eq!(
            table.settlement,
            sha256(
                "# settlement table, config default\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\nqsIt\t-\ta b\t-\t-\t-\tout\t-\tp; q\nb\ta\t-\t-\t-\ta b out\tb\tjoint\tq; p\n"
            )
        );
        for (name, slot, said) in [
            ("spaced", r#"["a b"]"#, "names the label \"a b\""),
            ("empty", "[]", "whose slot is an empty list"),
        ] {
            let line = LINE.replace(r#"["a","b"],null"#, &format!("{slot},null"));
            let paths = written(&format!("gates-{name}"), &line, "stamp");
            let refused = read_gate_table(&paths, "stamp").expect_err(name);
            assert!(refused.contains(said), "{refused}");
        }
    }

    /// With a label pool, each rule is kept whole with its labels interned once across tables, the fold order, the buckets and the deep classes beside them, each empty where the head lacks it; the glyph chain's own reading is the same.
    #[test]
    fn a_head_read_for_the_emission_keeps_every_rule_whole() {
        let line = LINE.replace(
            "\"deep_classes\":[]",
            "\"deep_classes\":[[\"#C1\",[\"a\",\"b\"]]],\"fold_order\":[\"default\",\"ss03\"],\"buckets\":[2]",
        );
        let mut labels = Labels::default();
        let (table, _joins, shipping) =
            read_table(&written("kept", &line, "stamp"), "stamp", Some(&mut labels))
                .expect("reads");
        let shipping = shipping.expect("kept");
        assert_eq!(table.rules, 1);
        let mut cited: Vec<&String> = table.cited.iter().collect();
        cited.sort();
        assert_eq!(cited, ["c", "p", "q"]);
        let rule = &shipping.rules[0];
        assert_eq!(labels.name(rule.input), "qsIt");
        assert_eq!(rule.slots[0], None);
        let look1: Vec<&str> = rule.slots[1]
            .as_deref()
            .expect("a slot")
            .iter()
            .map(|id| labels.name(*id))
            .collect();
        assert_eq!(look1, ["a", "b"]);
        assert_eq!((labels.name(rule.outcome), rule.joint), ("out", false));
        assert_eq!(rule.provenance.len(), 2);
        assert_eq!(shipping.fold_order, ["default", "ss03"]);
        assert_eq!(shipping.buckets, [2]);
        assert_eq!(
            shipping.deep_classes,
            [("#C1".to_owned(), vec!["a".to_owned(), "b".to_owned()])]
        );
        let (_, _, bare) =
            read_table(&written("bare", LINE, "stamp"), "stamp", Some(&mut labels)).expect("reads");
        let bare = bare.expect("kept");
        assert!(bare.fold_order.is_empty() && bare.buckets.is_empty());
        assert_eq!(bare.rules[0].input, rule.input);
    }

    /// A slot that is an empty list and a glyph label the feature text could not carry are refused by name.
    #[test]
    fn a_rule_the_kernel_never_writes_is_refused_for_the_emission() {
        let mut labels = Labels::default();
        let mut refusal = |name: &str, line: &str| {
            read_table(&written(name, line, "stamp"), "stamp", Some(&mut labels))
                .expect_err("refused")
        };
        assert!(
            refusal("empty", &LINE.replace("[\"a\",\"b\"],null", "[],null"))
                .contains("holds a rule whose slot is an empty list")
        );
        assert!(
            refusal("spaced", &LINE.replace("\"out\"", "\"o t\""))
                .contains("names the label \"o t\", which is not printable ASCII")
        );
        // A glyph label that a rule's provenance spelled first is checked all the same.
        let first_as_provenance = LINE.replace(
            "[\"qsIt\",null,[\"a\",\"b\"],null,null,null,\"out\",[\"p\",\"q\"],false]",
            "[\"qsIt\",null,[\"a\"],null,null,null,\"out\",[\"\u{b7}x\"],false],[\"qsIt\",null,[\"\u{b7}x\"],null,null,null,\"out\",[],false]",
        );
        assert!(
            refusal("provenance-first", &first_as_provenance)
                .contains("names the label \"\u{b7}x\", which is not printable ASCII")
        );
    }
}
