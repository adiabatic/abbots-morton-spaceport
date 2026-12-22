//! The kern request: the document `resolve-kern` and `kern-inventory` read beside the spec dump, which `kernel_io.kern_request_json` writes and [`emit_request`] writes back for `kern-echo`. The spec dump leaves every kern record out, so a kern edit changes no byte the table build reads and no table hash or reuse key over the dump (`kernel_io`'s module docstring); the kern stage's inputs reach the crate in this second document, which nothing hashes.
//!
//! The request is one JSON object with seven keys, in this order:
//!
//! - `format`: [`KERN_REQUEST_FORMAT`].
//! - `kern`: `kernel_io.kern_payload`, `{"narrowed":…,"runes":{…},"kern_glyphs":{…},"kern_groups":{…}}`: whether the spec is narrowed (`ResolvedSpec.narrowed`), each rune's `KernBlock` in the spec's rune order, each kern glyph (`KernGlyph`: its name, its drawing as a `GlyphRecord` and its own records) in the registry's order, and each kern group (`KernGroup`) in the glyph file's order. Every record carries exactly the fields its dataclass in `engine/pipeline/model.py` declares, written by `kernel_io`'s codec as the dump's records are.
//! - `cells`: one `{"cell":[rune,stance,entry,exit,[adjustments]],"record":{…}}` for each minted cell glyph, in the order of the glyph mapping the kern stage was handed: the cell in the shape [`crate::artifacts`] writes a head's cells in, and its `GlyphRecord`. A minted glyph's `name` is the label the join rows and the windows heads name its cell by.
//! - `realized`: the same for each overlay source cell no settlement minted, which the kern stage realizes before it calls the crate (`kern.resolve`).
//! - `tables`: one `{"config":…,"joins":…,"beside":…}` for each settlement configuration, in the order the stage was handed them: the configuration, the path of its join table, a join TSV as [`crate::artifacts::join_tsv`] writes one (`kernel_exec.resolve_kern` hands it on a pipe, `/dev/fd/N`), and `beside`, the six label lists of its windows head ([`BESIDE_KEYS`], `table.BESIDE_KEYS`), each sorted and `null` for a list the head lacks, or `null` whole for a configuration handed a join table alone.
//! - `ss10`: one `[copy, cell]` for each letter with an ss10 copy, in the spec's rune order: the copy's glyph name and its source cell, the letter's isolated cell (`geometry.isolated_cell`), as a cell index.
//! - `inventory`: `null` for a resolution, and for the kern inventory `{"words":[[codepoint,…],…],"marks":{glyph:codepoint,…},"stamp":{"tables":…,"manual":…}}` ([`InventoryInput`]): the Manual's words (`words` in engine/build-rs/src/kern_inventory/manual_words.rs), the code point each kern glyph is typed with, in the payload's kern-glyph order (`glyph_codepoints` in engine/build-rs/src/kern_inventory.rs), and the stamp the document carries (`Sources::read` in engine/build-rs/src/kern_inventory.rs).
//!
//! A cell index counts through `cells`, then `realized`, then the kern glyphs in the order of the payload's `kern_glyphs`, each kern glyph standing for its own cell (`model.kern_glyph_cell`).
//!
//! The parser is as strict as [`crate::parse`]: every object carries exactly its fields, a boolean is not an integer, and a fixed-arity array checks its length. It also refuses what `kernel_io` never writes: a cell listed twice across `cells` and `realized`, two tables of one configuration, a beside list that is not strictly ascending, an ss10 copy named twice, an ss10 cell index that is not a minted or realized cell, a code point past U+10FFFF, and marks that do not name every kern glyph in the payload's order. Key order inside a record is not checked and key order inside a mapping is kept, and [`emit_request`] writes each record's fields in the order `kernel_io` writes them, so a byte-identical `kern-echo` (`engine/test_kernel_io.py`) shows that the parsed request lost nothing.
//!
//! [`parse_settle_answers`] reads the canned-answer document `kern-inventory --settle-answers=` takes in place of settling texts (`kernel_io.settle_answers_json`, [`SettleAnswers`]).

use serde_json::Value;

use crate::emit::escape_into;
use crate::error::IngestError;
use crate::hash::HashSet;
use crate::parse::{Record, boolean, fixed, integer, mapping, sequence, shape_of, text};

/// The value of every kern request's `format` key.
pub const KERN_REQUEST_FORMAT: &str = "ams-kern-request/1";

/// The keys of a table's `beside`, in the order `table.BESIDE_KEYS` lists them: the cells settled immediately before and after a ZWNJ, the run edge and the namer dot.
pub const BESIDE_KEYS: [&str; 6] = [
    "zwnj_before",
    "zwnj_after",
    "edge_before",
    "edge_after",
    "namer_dot_before",
    "namer_dot_after",
];

const REQUEST_FIELDS: &[&str] = &[
    "format",
    "kern",
    "cells",
    "realized",
    "tables",
    "ss10",
    "inventory",
];
const INVENTORY_FIELDS: &[&str] = &["words", "marks", "stamp"];
const STAMP_FIELDS: &[&str] = &["tables", "manual"];
const ANSWERS_FIELDS: &[&str] = &["format", "unlisted", "answers"];
const PAYLOAD_FIELDS: &[&str] = &["narrowed", "runes", "kern_glyphs", "kern_groups"];
const CELL_GLYPH_FIELDS: &[&str] = &["cell", "record"];
const TABLE_FIELDS: &[&str] = &["config", "joins", "beside"];
const KERN_BLOCK_FIELDS: &[&str] = &["records", "inherits"];
const KERN_RECORD_FIELDS: &[&str] = &[
    "rune",
    "right",
    "by",
    "stance",
    "entry",
    "bitmap",
    "why",
    "provenance",
];
const KERN_FOLLOWER_FIELDS: &[&str] = &[
    "family", "klass", "stance", "exit", "bitmap", "except_", "glyph",
];
const KERN_GLYPH_FIELDS: &[&str] = &["name", "record", "kern"];
const KERN_GROUP_FIELDS: &[&str] = &["name", "glyphs", "kern"];
const GLYPH_RECORD_FIELDS: &[&str] = &[
    "name",
    "bitmap",
    "y_offset",
    "entry",
    "exit",
    "entry_curs_only",
    "advance_width",
    "exit_ink_y",
    "convention_exempt",
    "safety_checks",
    "provenance",
];

/// Who declares the fields of a request object that is no dataclass of `model.py`.
const KERNEL_IO: &str = "kernel_io writes";
/// Who declares the fields of a request object that mirrors a dataclass.
const MODEL: &str = "model.py declares";

/// One parsed kern request, as the module docstring lays it out.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernRequest {
    pub kern: KernPayload,
    pub cells: Vec<CellGlyph>,
    pub realized: Vec<CellGlyph>,
    pub tables: Vec<TableInput>,
    pub ss10: Vec<Ss10Copy>,
    pub inventory: Option<InventoryInput>,
}

/// `kernel_io.kern_payload`: every kern record of the spec, with the kern glyphs' drawings.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernPayload {
    pub narrowed: bool,
    pub runes: Vec<(String, KernBlock)>,
    pub kern_glyphs: Vec<(String, KernGlyph)>,
    pub kern_groups: Vec<(String, KernGroup)>,
}

/// `model.KernBlock`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernBlock {
    pub records: Vec<KernRecord>,
    pub inherits: Vec<(String, String)>,
}

/// `model.KernRecord`.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct KernRecord {
    pub rune: String,
    pub right: KernFollower,
    pub by: i64,
    pub stance: Option<String>,
    pub entry: Option<String>,
    pub bitmap: Option<String>,
    pub why: Option<String>,
    pub provenance: Option<Provenance>,
}

/// `model.KernFollower`. `except` is the dataclass's `except_`.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct KernFollower {
    pub family: Vec<String>,
    pub klass: Option<String>,
    pub stance: Option<String>,
    pub exit: Option<String>,
    pub bitmap: Option<String>,
    pub except: Vec<KernFollower>,
    pub glyph: Vec<String>,
}

/// `model.Provenance`, written `[file, path]`.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Provenance {
    pub file: String,
    pub path: String,
}

/// `model.KernGlyph`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernGlyph {
    pub name: String,
    pub record: GlyphRecord,
    pub kern: KernBlock,
}

/// `model.KernGroup`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernGroup {
    pub name: String,
    pub glyphs: Vec<String>,
    pub kern: KernBlock,
}

/// `model.GlyphRecord`: one compiled glyph. Anchors are `(x, y)` in glyph-space pixels.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GlyphRecord {
    pub name: String,
    pub bitmap: Vec<String>,
    pub y_offset: i64,
    pub entry: Option<(i64, i64)>,
    pub exit: Option<(i64, i64)>,
    pub entry_curs_only: Option<(i64, i64)>,
    pub advance_width: Option<i64>,
    pub exit_ink_y: Option<i64>,
    pub convention_exempt: Vec<String>,
    pub safety_checks: Vec<(String, String)>,
    pub provenance: String,
}

/// `model.CellId` by name, since a kern glyph's cell and a cell the request realized are in no spec's interner.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct KernCell {
    pub rune: String,
    pub stance: String,
    pub entry: Option<String>,
    pub exit: Option<String>,
    pub adjustments: Vec<String>,
}

/// One entry of `cells` or `realized`: a cell and its glyph record.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CellGlyph {
    pub cell: KernCell,
    pub record: GlyphRecord,
}

/// One entry of `tables`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TableInput {
    pub config: String,
    pub joins: String,
    pub beside: Option<Beside>,
}

/// A table's six beside lists, in [`BESIDE_KEYS`] order, each `None` where the head lacks it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Beside {
    pub lists: [Option<Vec<String>>; 6],
}

impl Beside {
    /// The list of the key at `key`, a position in [`BESIDE_KEYS`].
    pub fn get(&self, key: usize) -> Option<&[String]> {
        self.lists[key].as_deref()
    }
}

/// One entry of `ss10`: a copy's glyph name and its source cell's index.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Ss10Copy {
    pub copy: String,
    pub source: usize,
}

/// The inventory section of a kern request, `null` for a resolution: what the kern inventory reads beside the kern stage's inputs ([`crate::kern_ladder`], [`crate::kern_document`]).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct InventoryInput {
    /// The Manual's words, each as its code points (`words` in engine/build-rs/src/kern_inventory/manual_words.rs).
    pub words: Vec<Vec<u32>>,
    /// The code point each kern glyph is typed with, in the order of the payload's `kern_glyphs` (`glyph_codepoints` in engine/build-rs/src/kern_inventory.rs).
    pub marks: Vec<(String, u32)>,
    /// The stamp the document carries (`Sources::read` in engine/build-rs/src/kern_inventory.rs).
    pub stamp: Stamp,
}

/// The inventory's stamp: the tables' stamp and the Manual pages' digest.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Stamp {
    pub tables: String,
    pub manual: String,
}

/// Parses `input` as a JSON object whose `format` key is `format`, naming the document `what` in a refusal.
fn open_document(input: &str, format: &str, what: &str) -> Result<Value, IngestError> {
    let value: Value = serde_json::from_str(input)
        .map_err(|error| IngestError::new(format!("not an {format} {what}: {error}")))?;
    let Value::Object(top) = &value else {
        return Err(IngestError::new(format!(
            "not an {format} {what}: the text is not a JSON object"
        )));
    };
    match top.get("format") {
        Some(Value::String(marker)) if marker == format => Ok(value),
        None => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is absent"
        ))),
        Some(Value::String(marker)) => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is {marker:?}"
        ))),
        Some(other) => Err(IngestError::new(format!(
            "not an {format} {what}: format marker is {}",
            shape_of(other)
        ))),
    }
}

/// Parses one kern request, as the module docstring says.
pub fn parse_request(input: &str) -> Result<KernRequest, IngestError> {
    let value = open_document(input, KERN_REQUEST_FORMAT, "request")?;
    let record = Record::open_as(&value, "kern request", REQUEST_FIELDS, KERNEL_IO)?;
    let request = KernRequest {
        kern: record.take("kern", payload)?,
        cells: record.take("cells", |item| list(item, cell_glyph))?,
        realized: record.take("realized", |item| list(item, cell_glyph))?,
        tables: record.take("tables", |item| list(item, table_input))?,
        ss10: record.take("ss10", |item| list(item, ss10_copy))?,
        inventory: record.take("inventory", |item| optional(item, inventory_input))?,
    };
    check_request(&request)?;
    Ok(request)
}

/// The checks that span entries: no cell twice, no configuration twice, no copy twice, every ss10 source a minted or realized cell, and an inventory's marks naming the kern glyphs.
fn check_request(request: &KernRequest) -> Result<(), IngestError> {
    let mut cells: HashSet<&KernCell> = HashSet::default();
    for (field, entries) in [("cells", &request.cells), ("realized", &request.realized)] {
        for (position, entry) in entries.iter().enumerate() {
            if !cells.insert(&entry.cell) {
                return Err(IngestError::new(format!(
                    "the cell {:?} is listed twice across cells and realized",
                    entry.cell
                ))
                .at(position.to_string())
                .at(field));
            }
        }
    }
    let mut configs: HashSet<&str> = HashSet::default();
    for (position, table) in request.tables.iter().enumerate() {
        if !configs.insert(&table.config) {
            return Err(IngestError::new(format!(
                "the configuration {} has a second table",
                table.config
            ))
            .at(position.to_string())
            .at("tables"));
        }
    }
    let sources = request.cells.len() + request.realized.len();
    let mut copies: HashSet<&str> = HashSet::default();
    for (position, copy) in request.ss10.iter().enumerate() {
        if copy.source >= sources {
            return Err(IngestError::new(format!(
                "{} names the cell {}, past the {sources} minted and realized cells",
                copy.copy, copy.source
            ))
            .at(position.to_string())
            .at("ss10"));
        }
        if !copies.insert(&copy.copy) {
            return Err(
                IngestError::new(format!("the copy {} is named twice", copy.copy))
                    .at(position.to_string())
                    .at("ss10"),
            );
        }
    }
    if let Some(inventory) = &request.inventory {
        let marks: Vec<&str> = inventory
            .marks
            .iter()
            .map(|(name, _)| name.as_str())
            .collect();
        let glyphs: Vec<&str> = request
            .kern
            .kern_glyphs
            .iter()
            .map(|(name, _)| name.as_str())
            .collect();
        if marks != glyphs {
            return Err(IngestError::new(format!(
                "the marks name the kern glyphs {marks:?}, where the payload's kern glyphs are {glyphs:?}; every kern glyph is typed with a code point, in the payload's order"
            ))
            .at("marks")
            .at("inventory"));
        }
    }
    Ok(())
}

fn string(value: &Value) -> Result<String, IngestError> {
    text(value).map(str::to_owned)
}

fn optional<T>(
    value: &Value,
    read: impl FnOnce(&Value) -> Result<T, IngestError>,
) -> Result<Option<T>, IngestError> {
    if value.is_null() {
        Ok(None)
    } else {
        read(value).map(Some)
    }
}

fn list<T>(
    value: &Value,
    read: impl Fn(&Value) -> Result<T, IngestError>,
) -> Result<Vec<T>, IngestError> {
    let items = sequence(value)?;
    let mut parsed = Vec::with_capacity(items.len());
    for (position, item) in items.iter().enumerate() {
        parsed.push(read(item).map_err(|error| error.at(position.to_string()))?);
    }
    Ok(parsed)
}

fn table<T>(
    value: &Value,
    read: impl Fn(&Value) -> Result<T, IngestError>,
) -> Result<Vec<(String, T)>, IngestError> {
    let entries = mapping(value)?;
    let mut parsed = Vec::with_capacity(entries.len());
    for (key, item) in entries {
        parsed.push((
            key.clone(),
            read(item).map_err(|error| error.at(key.clone()))?,
        ));
    }
    Ok(parsed)
}

fn strings(value: &Value) -> Result<Vec<String>, IngestError> {
    list(value, string)
}

fn optional_string(value: &Value) -> Result<Option<String>, IngestError> {
    optional(value, string)
}

fn integer_pair(value: &Value) -> Result<(i64, i64), IngestError> {
    let items = fixed(value, 2)?;
    let first = integer(&items[0]).map_err(|error| error.at("0"))?;
    let second = integer(&items[1]).map_err(|error| error.at("1"))?;
    Ok((first, second))
}

fn string_pair(value: &Value) -> Result<(String, String), IngestError> {
    let items = fixed(value, 2)?;
    let first = string(&items[0]).map_err(|error| error.at("0"))?;
    let second = string(&items[1]).map_err(|error| error.at("1"))?;
    Ok((first, second))
}

fn provenance(value: &Value) -> Result<Provenance, IngestError> {
    let items = fixed(value, 2).map_err(|_| {
        IngestError::new(format!(
            "a provenance is a [file, path] pair, not {}",
            shape_of(value)
        ))
    })?;
    Ok(Provenance {
        file: string(&items[0]).map_err(|error| error.at("0"))?,
        path: string(&items[1]).map_err(|error| error.at("1"))?,
    })
}

fn payload(value: &Value) -> Result<KernPayload, IngestError> {
    let record = Record::open_as(value, "kern payload", PAYLOAD_FIELDS, KERNEL_IO)?;
    Ok(KernPayload {
        narrowed: record.take("narrowed", boolean)?,
        runes: record.take("runes", |item| table(item, kern_block))?,
        kern_glyphs: record.take("kern_glyphs", |item| table(item, kern_glyph))?,
        kern_groups: record.take("kern_groups", |item| table(item, kern_group))?,
    })
}

fn kern_block(value: &Value) -> Result<KernBlock, IngestError> {
    let record = Record::open_as(value, "KernBlock", KERN_BLOCK_FIELDS, MODEL)?;
    Ok(KernBlock {
        records: record.take("records", |item| list(item, kern_record))?,
        inherits: record.take("inherits", |item| table(item, string))?,
    })
}

fn kern_record(value: &Value) -> Result<KernRecord, IngestError> {
    let record = Record::open_as(value, "KernRecord", KERN_RECORD_FIELDS, MODEL)?;
    Ok(KernRecord {
        rune: record.take("rune", string)?,
        right: record.take("right", kern_follower)?,
        by: record.take("by", integer)?,
        stance: record.take("stance", optional_string)?,
        entry: record.take("entry", optional_string)?,
        bitmap: record.take("bitmap", optional_string)?,
        why: record.take("why", optional_string)?,
        provenance: record.take("provenance", |item| optional(item, provenance))?,
    })
}

fn kern_follower(value: &Value) -> Result<KernFollower, IngestError> {
    let record = Record::open_as(value, "KernFollower", KERN_FOLLOWER_FIELDS, MODEL)?;
    Ok(KernFollower {
        family: record.take("family", strings)?,
        klass: record.take("klass", optional_string)?,
        stance: record.take("stance", optional_string)?,
        exit: record.take("exit", optional_string)?,
        bitmap: record.take("bitmap", optional_string)?,
        except: record.take("except_", |item| list(item, kern_follower))?,
        glyph: record.take("glyph", strings)?,
    })
}

fn kern_glyph(value: &Value) -> Result<KernGlyph, IngestError> {
    let record = Record::open_as(value, "KernGlyph", KERN_GLYPH_FIELDS, MODEL)?;
    Ok(KernGlyph {
        name: record.take("name", string)?,
        record: record.take("record", glyph_record)?,
        kern: record.take("kern", kern_block)?,
    })
}

fn kern_group(value: &Value) -> Result<KernGroup, IngestError> {
    let record = Record::open_as(value, "KernGroup", KERN_GROUP_FIELDS, MODEL)?;
    Ok(KernGroup {
        name: record.take("name", string)?,
        glyphs: record.take("glyphs", strings)?,
        kern: record.take("kern", kern_block)?,
    })
}

fn glyph_record(value: &Value) -> Result<GlyphRecord, IngestError> {
    let record = Record::open_as(value, "GlyphRecord", GLYPH_RECORD_FIELDS, MODEL)?;
    Ok(GlyphRecord {
        name: record.take("name", string)?,
        bitmap: record.take("bitmap", strings)?,
        y_offset: record.take("y_offset", integer)?,
        entry: record.take("entry", |item| optional(item, integer_pair))?,
        exit: record.take("exit", |item| optional(item, integer_pair))?,
        entry_curs_only: record.take("entry_curs_only", |item| optional(item, integer_pair))?,
        advance_width: record.take("advance_width", |item| optional(item, integer))?,
        exit_ink_y: record.take("exit_ink_y", |item| optional(item, integer))?,
        convention_exempt: record.take("convention_exempt", strings)?,
        safety_checks: record.take("safety_checks", |item| list(item, string_pair))?,
        provenance: record.take("provenance", string)?,
    })
}

fn kern_cell(value: &Value) -> Result<KernCell, IngestError> {
    if !value.is_array() {
        return Err(IngestError::new(format!(
            "a cell is a [rune, stance, entry, exit, adjustments] array, not {}",
            shape_of(value)
        )));
    }
    let items = fixed(value, 5)?;
    Ok(KernCell {
        rune: string(&items[0]).map_err(|error| error.at("0"))?,
        stance: string(&items[1]).map_err(|error| error.at("1"))?,
        entry: optional_string(&items[2]).map_err(|error| error.at("2"))?,
        exit: optional_string(&items[3]).map_err(|error| error.at("3"))?,
        adjustments: strings(&items[4]).map_err(|error| error.at("4"))?,
    })
}

fn cell_glyph(value: &Value) -> Result<CellGlyph, IngestError> {
    let record = Record::open_as(value, "cell glyph", CELL_GLYPH_FIELDS, KERNEL_IO)?;
    Ok(CellGlyph {
        cell: record.take("cell", kern_cell)?,
        record: record.take("record", glyph_record)?,
    })
}

fn table_input(value: &Value) -> Result<TableInput, IngestError> {
    let record = Record::open_as(value, "table", TABLE_FIELDS, KERNEL_IO)?;
    Ok(TableInput {
        config: record.take("config", string)?,
        joins: record.take("joins", string)?,
        beside: record.take("beside", |item| optional(item, beside))?,
    })
}

fn beside(value: &Value) -> Result<Beside, IngestError> {
    let record = Record::open_as(value, "beside", &BESIDE_KEYS, KERNEL_IO)?;
    let mut lists: [Option<Vec<String>>; 6] = Default::default();
    for (slot, key) in lists.iter_mut().zip(BESIDE_KEYS) {
        *slot = record.take(key, |item| optional(item, ascending_labels))?;
    }
    Ok(Beside { lists })
}

/// A beside list: labels in strictly ascending order, as `sorted` writes a set of them.
fn ascending_labels(value: &Value) -> Result<Vec<String>, IngestError> {
    let labels = strings(value)?;
    if let Some(position) = labels.windows(2).position(|pair| pair[0] >= pair[1]) {
        return Err(IngestError::new(format!(
            "the labels {:?} and {:?} are not in strictly ascending order",
            labels[position],
            labels[position + 1]
        ))
        .at((position + 1).to_string()));
    }
    Ok(labels)
}

fn ss10_copy(value: &Value) -> Result<Ss10Copy, IngestError> {
    let items = fixed(value, 2)?;
    let copy = string(&items[0]).map_err(|error| error.at("0"))?;
    let source = integer(&items[1]).map_err(|error| error.at("1"))?;
    let source = usize::try_from(source)
        .map_err(|_| IngestError::new(format!("{source} is not a cell index")).at("1"))?;
    Ok(Ss10Copy { copy, source })
}

/// A Unicode code point, U+0000 through U+10FFFF.
fn codepoint(value: &Value) -> Result<u32, IngestError> {
    let number = integer(value)?;
    u32::try_from(number)
        .ok()
        .filter(|point| *point <= 0x10_FFFF)
        .ok_or_else(|| IngestError::new(format!("{number} is not a code point")))
}

fn codepoints(value: &Value) -> Result<Vec<u32>, IngestError> {
    list(value, codepoint)
}

fn inventory_input(value: &Value) -> Result<InventoryInput, IngestError> {
    let record = Record::open_as(value, "inventory", INVENTORY_FIELDS, KERNEL_IO)?;
    Ok(InventoryInput {
        words: record.take("words", |item| list(item, codepoints))?,
        marks: record.take("marks", |item| table(item, codepoint))?,
        stamp: record.take("stamp", |item| {
            let stamp = Record::open_as(item, "stamp", STAMP_FIELDS, KERNEL_IO)?;
            Ok(Stamp {
                tables: stamp.take("tables", string)?,
                manual: stamp.take("manual", string)?,
            })
        })?,
    })
}

/// The value of every canned-answer document's `format` key.
pub const SETTLE_ANSWERS_FORMAT: &str = "ams-settle-answers/1";

/// A canned-answer document, which `kern-inventory --settle-answers=` reads in place of settling texts through the walks: what each text settles to, under one configuration or under every one, and what a text it does not list settles to.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SettleAnswers {
    pub unlisted: Unlisted,
    pub answers: Vec<SettleAnswer>,
}

/// What a canned-answer document answers for a text it does not list: a refusal, as a stand-in settler that answers the texts it knows answers every other, or an error that fails the run, as a recorded settlement does, since the ladder then asks for a text the recording never settled.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unlisted {
    Refused,
    Error,
}

/// One text's canned answer: the configuration it answers under (`None` for every configuration), the text's code points, and its slots, or `None` for a refusal.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SettleAnswer {
    pub config: Option<String>,
    pub text: Vec<u32>,
    pub slots: Option<Vec<AnswerSlot>>,
}

/// One slot of a canned answer: a letter's cell, written `[rune, stance, entry, exit, [adjustments]]` with a height as its name or `null`, or a boundary's label (`space`, `uni200C`, `periodcentered`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum AnswerSlot {
    Cell(KernCell),
    Boundary(String),
}

/// Parses a canned-answer document, `{"format":"ams-settle-answers/1","unlisted":"refused"|"error","answers":[[config|null,[codepoint,…],null|[slot,…]],…]}`, which `kernel_io.settle_answers_json` writes. A text listed twice under one configuration, or twice for every configuration, is refused.
pub fn parse_settle_answers(input: &str) -> Result<SettleAnswers, IngestError> {
    let value = open_document(input, SETTLE_ANSWERS_FORMAT, "answer document")?;
    let record = Record::open_as(&value, "answer document", ANSWERS_FIELDS, KERNEL_IO)?;
    let unlisted = record.take("unlisted", |item| match text(item)? {
        "refused" => Ok(Unlisted::Refused),
        "error" => Ok(Unlisted::Error),
        other => Err(IngestError::new(format!(
            "unlisted is {other:?}, not \"refused\" or \"error\""
        ))),
    })?;
    let answers = record.take("answers", |item| list(item, settle_answer))?;
    let mut seen: HashSet<(Option<&str>, &[u32])> = HashSet::default();
    for (position, answer) in answers.iter().enumerate() {
        if !seen.insert((answer.config.as_deref(), &answer.text)) {
            return Err(IngestError::new(format!(
                "the text {:?} is answered twice under {}",
                answer.text,
                answer.config.as_deref().unwrap_or("every configuration")
            ))
            .at(position.to_string())
            .at("answers"));
        }
    }
    Ok(SettleAnswers { unlisted, answers })
}

fn settle_answer(value: &Value) -> Result<SettleAnswer, IngestError> {
    let items = fixed(value, 3)?;
    Ok(SettleAnswer {
        config: optional_string(&items[0]).map_err(|error| error.at("0"))?,
        text: codepoints(&items[1]).map_err(|error| error.at("1"))?,
        slots: optional(&items[2], |slots| {
            list(slots, |slot| match slot {
                Value::String(label) => Ok(AnswerSlot::Boundary(label.clone())),
                other => kern_cell(other).map(AnswerSlot::Cell),
            })
        })
        .map_err(|error| error.at("2"))?,
    })
}

/// The canonical text of one parsed request, without the trailing newline `kernel_io.kern_request_bytes` adds: `json.dumps` with compact separators and ASCII escapes, as [`crate::emit`] writes the dump.
pub fn emit_request(request: &KernRequest) -> String {
    let mut out = String::with_capacity(1 << 18);
    out.push_str("{\"format\":");
    escape_into(&mut out, KERN_REQUEST_FORMAT);
    out.push_str(",\"kern\":");
    emit_payload(&mut out, &request.kern);
    out.push_str(",\"cells\":");
    emit_list(&mut out, &request.cells, emit_cell_glyph);
    out.push_str(",\"realized\":");
    emit_list(&mut out, &request.realized, emit_cell_glyph);
    out.push_str(",\"tables\":");
    emit_list(&mut out, &request.tables, emit_table);
    out.push_str(",\"ss10\":");
    emit_list(&mut out, &request.ss10, |out, copy| {
        out.push('[');
        escape_into(out, &copy.copy);
        out.push(',');
        out.push_str(&copy.source.to_string());
        out.push(']');
    });
    out.push_str(",\"inventory\":");
    match &request.inventory {
        Some(inventory) => emit_inventory(&mut out, inventory),
        None => out.push_str("null"),
    }
    out.push('}');
    out
}

fn emit_codepoints(out: &mut String, text: &[u32]) {
    emit_list(out, text, |out, point| out.push_str(&point.to_string()));
}

fn emit_inventory(out: &mut String, inventory: &InventoryInput) {
    out.push('{');
    emit_key(out, "words");
    emit_list(out, &inventory.words, |out, word| {
        emit_codepoints(out, word)
    });
    emit_key(out, "marks");
    emit_object(out, &inventory.marks, |out, point| {
        out.push_str(&point.to_string());
    });
    emit_key(out, "stamp");
    out.push('{');
    emit_key(out, "tables");
    emit_text(out, &inventory.stamp.tables);
    emit_key(out, "manual");
    emit_text(out, &inventory.stamp.manual);
    out.push_str("}}");
}

fn emit_list<T>(out: &mut String, items: &[T], emit: impl Fn(&mut String, &T)) {
    out.push('[');
    for (position, item) in items.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        emit(out, item);
    }
    out.push(']');
}

fn emit_object<T>(out: &mut String, entries: &[(String, T)], emit: impl Fn(&mut String, &T)) {
    out.push('{');
    for (position, (key, value)) in entries.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        escape_into(out, key);
        out.push(':');
        emit(out, value);
    }
    out.push('}');
}

/// Writes `"key":` after a comma unless the object has just opened.
fn emit_key(out: &mut String, key: &str) {
    if !out.ends_with('{') {
        out.push(',');
    }
    escape_into(out, key);
    out.push(':');
}

fn emit_text(out: &mut String, value: &str) {
    escape_into(out, value);
}

fn emit_optional_text(out: &mut String, value: Option<&str>) {
    match value {
        Some(text) => escape_into(out, text),
        None => out.push_str("null"),
    }
}

fn emit_texts(out: &mut String, values: &[String]) {
    emit_list(out, values, |out, value| escape_into(out, value));
}

fn emit_optional_number(out: &mut String, value: Option<i64>) {
    match value {
        Some(number) => out.push_str(&number.to_string()),
        None => out.push_str("null"),
    }
}

fn emit_optional_pair(out: &mut String, value: Option<(i64, i64)>) {
    match value {
        Some((first, second)) => {
            out.push('[');
            out.push_str(&first.to_string());
            out.push(',');
            out.push_str(&second.to_string());
            out.push(']');
        }
        None => out.push_str("null"),
    }
}

fn emit_payload(out: &mut String, payload: &KernPayload) {
    out.push('{');
    emit_key(out, "narrowed");
    out.push_str(if payload.narrowed { "true" } else { "false" });
    emit_key(out, "runes");
    emit_object(out, &payload.runes, emit_block);
    emit_key(out, "kern_glyphs");
    emit_object(out, &payload.kern_glyphs, |out, glyph| {
        out.push('{');
        emit_key(out, "name");
        emit_text(out, &glyph.name);
        emit_key(out, "record");
        emit_record(out, &glyph.record);
        emit_key(out, "kern");
        emit_block(out, &glyph.kern);
        out.push('}');
    });
    emit_key(out, "kern_groups");
    emit_object(out, &payload.kern_groups, |out, group| {
        out.push('{');
        emit_key(out, "name");
        emit_text(out, &group.name);
        emit_key(out, "glyphs");
        emit_texts(out, &group.glyphs);
        emit_key(out, "kern");
        emit_block(out, &group.kern);
        out.push('}');
    });
    out.push('}');
}

fn emit_block(out: &mut String, block: &KernBlock) {
    out.push('{');
    emit_key(out, "records");
    emit_list(out, &block.records, emit_kern_record);
    emit_key(out, "inherits");
    emit_object(out, &block.inherits, |out, stance| emit_text(out, stance));
    out.push('}');
}

fn emit_kern_record(out: &mut String, record: &KernRecord) {
    out.push('{');
    emit_key(out, "rune");
    emit_text(out, &record.rune);
    emit_key(out, "right");
    emit_follower(out, &record.right);
    emit_key(out, "by");
    out.push_str(&record.by.to_string());
    emit_key(out, "stance");
    emit_optional_text(out, record.stance.as_deref());
    emit_key(out, "entry");
    emit_optional_text(out, record.entry.as_deref());
    emit_key(out, "bitmap");
    emit_optional_text(out, record.bitmap.as_deref());
    emit_key(out, "why");
    emit_optional_text(out, record.why.as_deref());
    emit_key(out, "provenance");
    match &record.provenance {
        Some(provenance) => {
            out.push('[');
            escape_into(out, &provenance.file);
            out.push(',');
            escape_into(out, &provenance.path);
            out.push(']');
        }
        None => out.push_str("null"),
    }
    out.push('}');
}

fn emit_follower(out: &mut String, follower: &KernFollower) {
    out.push('{');
    emit_key(out, "family");
    emit_texts(out, &follower.family);
    emit_key(out, "klass");
    emit_optional_text(out, follower.klass.as_deref());
    emit_key(out, "stance");
    emit_optional_text(out, follower.stance.as_deref());
    emit_key(out, "exit");
    emit_optional_text(out, follower.exit.as_deref());
    emit_key(out, "bitmap");
    emit_optional_text(out, follower.bitmap.as_deref());
    emit_key(out, "except_");
    emit_list(out, &follower.except, emit_follower);
    emit_key(out, "glyph");
    emit_texts(out, &follower.glyph);
    out.push('}');
}

fn emit_record(out: &mut String, record: &GlyphRecord) {
    out.push('{');
    emit_key(out, "name");
    emit_text(out, &record.name);
    emit_key(out, "bitmap");
    emit_texts(out, &record.bitmap);
    emit_key(out, "y_offset");
    out.push_str(&record.y_offset.to_string());
    emit_key(out, "entry");
    emit_optional_pair(out, record.entry);
    emit_key(out, "exit");
    emit_optional_pair(out, record.exit);
    emit_key(out, "entry_curs_only");
    emit_optional_pair(out, record.entry_curs_only);
    emit_key(out, "advance_width");
    emit_optional_number(out, record.advance_width);
    emit_key(out, "exit_ink_y");
    emit_optional_number(out, record.exit_ink_y);
    emit_key(out, "convention_exempt");
    emit_texts(out, &record.convention_exempt);
    emit_key(out, "safety_checks");
    emit_list(out, &record.safety_checks, |out, (side, height)| {
        out.push('[');
        escape_into(out, side);
        out.push(',');
        escape_into(out, height);
        out.push(']');
    });
    emit_key(out, "provenance");
    emit_text(out, &record.provenance);
    out.push('}');
}

fn emit_cell_glyph(out: &mut String, entry: &CellGlyph) {
    out.push('{');
    emit_key(out, "cell");
    let cell = &entry.cell;
    out.push('[');
    escape_into(out, &cell.rune);
    out.push(',');
    escape_into(out, &cell.stance);
    out.push(',');
    emit_optional_text(out, cell.entry.as_deref());
    out.push(',');
    emit_optional_text(out, cell.exit.as_deref());
    out.push(',');
    emit_texts(out, &cell.adjustments);
    out.push(']');
    emit_key(out, "record");
    emit_record(out, &entry.record);
    out.push('}');
}

fn emit_table(out: &mut String, table: &TableInput) {
    out.push('{');
    emit_key(out, "config");
    emit_text(out, &table.config);
    emit_key(out, "joins");
    emit_text(out, &table.joins);
    emit_key(out, "beside");
    match &table.beside {
        Some(beside) => {
            out.push('{');
            for (key, list) in BESIDE_KEYS.iter().zip(&beside.lists) {
                emit_key(out, key);
                match list {
                    Some(labels) => emit_texts(out, labels),
                    None => out.push_str("null"),
                }
            }
            out.push('}');
        }
        None => out.push_str("null"),
    }
    out.push('}');
}

/// Hand-written kern requests for the kern modules' tests and the CLI tests, in the form `kernel_io.kern_request_json` writes, with every field each record declares.
#[cfg(any(test, feature = "fixtures"))]
#[doc(hidden)]
pub mod fixtures {
    /// A `KernBlock` with no records and no inheritance.
    pub const EMPTY_BLOCK: &str = r#"{"records":[],"inherits":{}}"#;

    /// A `GlyphRecord` named `name`, one pixel wide, with no anchors and no advance of its own.
    pub fn record(name: &str) -> String {
        format!(
            r##"{{"name":"{name}","bitmap":["#"],"y_offset":0,"entry":null,"exit":null,"entry_curs_only":null,"advance_width":null,"exit_ink_y":null,"convention_exempt":[],"safety_checks":[],"provenance":""}}"##
        )
    }

    /// One `cells` or `realized` entry: the cell and its record, named `label`.
    pub fn cell(
        rune: &str,
        stance: &str,
        entry: Option<&str>,
        exit: Option<&str>,
        label: &str,
    ) -> String {
        let height = |side: Option<&str>| {
            side.map_or_else(|| "null".to_owned(), |name| format!("\"{name}\""))
        };
        format!(
            r#"{{"cell":["{rune}","{stance}",{},{},[]],"record":{}}}"#,
            height(entry),
            height(exit),
            record(label)
        )
    }

    /// The `kern` payload over the runes `runes`, each with an empty block, and the kern glyphs `glyphs`, each with its own record and no records of its own.
    pub fn payload(runes: &[&str], glyphs: &[&str]) -> String {
        let blocks: Vec<String> = runes
            .iter()
            .map(|rune| format!("\"{rune}\":{EMPTY_BLOCK}"))
            .collect();
        let marks: Vec<String> = glyphs
            .iter()
            .map(|glyph| {
                format!(
                    r#""{glyph}":{{"name":"{glyph}","record":{},"kern":{EMPTY_BLOCK}}}"#,
                    record(glyph)
                )
            })
            .collect();
        format!(
            r#"{{"narrowed":false,"runes":{{{}}},"kern_glyphs":{{{}}},"kern_groups":{{}}}}"#,
            blocks.join(","),
            marks.join(",")
        )
    }

    /// A table's `beside`, each list given in [`super::BESIDE_KEYS`] order, `None` for one the head lacks.
    pub fn beside(lists: [Option<&[&str]>; 6]) -> String {
        let fields: Vec<String> = super::BESIDE_KEYS
            .iter()
            .zip(lists)
            .map(|(key, list)| match list {
                Some(labels) => {
                    let quoted: Vec<String> =
                        labels.iter().map(|label| format!("\"{label}\"")).collect();
                    format!("\"{key}\":[{}]", quoted.join(","))
                }
                None => format!("\"{key}\":null"),
            })
            .collect();
        format!("{{{}}}", fields.join(","))
    }

    /// One `tables` entry. `beside` is the raw JSON of the beside object, or `null`.
    pub fn table(config: &str, joins: &str, beside: &str) -> String {
        format!(r#"{{"config":"{config}","joins":"{joins}","beside":{beside}}}"#)
    }

    /// A whole request over its parts, each already JSON, with no inventory section.
    pub fn request(
        payload: &str,
        cells: &[String],
        realized: &[String],
        tables: &[String],
        ss10: &[(&str, usize)],
    ) -> String {
        request_with(payload, cells, realized, tables, ss10, "null")
    }

    /// A whole request over its parts, each already JSON, `inventory` its inventory section or `null`.
    pub fn request_with(
        payload: &str,
        cells: &[String],
        realized: &[String],
        tables: &[String],
        ss10: &[(&str, usize)],
        inventory: &str,
    ) -> String {
        let copies: Vec<String> = ss10
            .iter()
            .map(|(copy, source)| format!("[\"{copy}\",{source}]"))
            .collect();
        format!(
            r#"{{"format":"{}","kern":{payload},"cells":[{}],"realized":[{}],"tables":[{}],"ss10":[{}],"inventory":{inventory}}}"#,
            super::KERN_REQUEST_FORMAT,
            cells.join(","),
            realized.join(","),
            tables.join(","),
            copies.join(",")
        )
    }

    /// An inventory section over the Manual's `words`, the kern glyphs' `marks` and the stamp `tables`, `manual`.
    pub fn inventory(words: &[&[u32]], marks: &[(&str, u32)], stamp: (&str, &str)) -> String {
        let words: Vec<String> = words
            .iter()
            .map(|word| {
                let points: Vec<String> = word.iter().map(u32::to_string).collect();
                format!("[{}]", points.join(","))
            })
            .collect();
        let marks: Vec<String> = marks
            .iter()
            .map(|(name, point)| format!("\"{name}\":{point}"))
            .collect();
        format!(
            r#"{{"words":[{}],"marks":{{{}}},"stamp":{{"tables":"{}","manual":"{}"}}}}"#,
            words.join(","),
            marks.join(","),
            stamp.0,
            stamp.1
        )
    }
}

#[cfg(test)]
mod tests {
    use super::fixtures::{beside, cell, payload, request, table};
    use super::*;

    /// A request with a rune whose block holds a record of every key, a kern glyph whose record has anchors and an advance, a kern group, a minted cell, a realized one, a table with and one without a head, and an ss10 copy.
    fn sample() -> String {
        let record = r#"{"rune":"qsNo","right":{"family":["qsTea","qsIt"],"klass":null,"stance":"half","exit":"none","bitmap":"padded-left-1","except_":[{"family":["qsIt"],"klass":"shorts","stance":null,"exit":null,"bitmap":null,"except_":[],"glyph":[]}],"glyph":[]},"by":-2,"stance":"flipped","entry":"baseline","bitmap":null,"why":"The \u00b7No\u2014\u00b7Tea gap reads \"wide\".","provenance":["glyph_data/runes/qsNo.yaml","kern[0]"]}"#;
        let glyph_record = r##"{"name":"period","bitmap":["#","# "],"y_offset":-1,"entry":[0,5],"exit":null,"entry_curs_only":[1,2],"advance_width":4,"exit_ink_y":3,"convention_exempt":["entry"],"safety_checks":[["exit","baseline"]],"provenance":"punctuation.yaml"}"##;
        let kern = format!(
            r#"{{"narrowed":true,"runes":{{"qsNo":{{"records":[{record}],"inherits":{{}}}},"qsTea_qsIt":{{"records":[],"inherits":{{"full":"sole","half":"sole"}}}}}},"kern_glyphs":{{"period":{{"name":"period","record":{glyph_record},"kern":{{"records":[],"inherits":{{}}}}}}}},"kern_groups":{{"dots":{{"name":"dots","glyphs":["period"],"kern":{{"records":[],"inherits":{{}}}}}}}}}}"#
        );
        request(
            &kern,
            &[cell(
                "qsNo",
                "flipped",
                Some("baseline"),
                None,
                "qsNo.flipped.en-y0",
            )],
            &[cell("qsIt", "sole", None, None, "qsIt")],
            &[
                table(
                    "default",
                    "/dev/fd/7",
                    &beside([
                        Some(&["qsNo.flipped.en-y0"]),
                        Some(&[]),
                        Some(&["a", "b"]),
                        None,
                        Some(&[]),
                        Some(&["qsIt"]),
                    ]),
                ),
                table("ss03", "joins-ss03.tsv", "null"),
            ],
            &[("qsIt.ss10", 1)],
        )
    }

    fn refusal(text: &str) -> String {
        parse_request(text)
            .expect_err("this request should have been refused")
            .to_string()
    }

    /// A request parses into the model and the model writes it back byte for byte, escapes, nulls, nested `except_` entries, anchors and mapping order included.
    #[test]
    fn a_request_re_emits_byte_for_byte_from_the_model() {
        let text = sample();
        let parsed = parse_request(&text).expect("the sample request parses");
        assert_eq!(emit_request(&parsed), text);
        assert!(parsed.kern.narrowed);
        let inherits: Vec<&str> = parsed.kern.runes[1]
            .1
            .inherits
            .iter()
            .map(|(stance, _)| stance.as_str())
            .collect();
        assert_eq!(inherits, ["full", "half"]);
        assert_eq!(parsed.kern.kern_glyphs[0].1.record.entry, Some((0, 5)));
        assert_eq!(
            parsed.tables[0].beside.as_ref().and_then(|b| b.get(3)),
            None
        );
        assert_eq!(
            parsed.ss10,
            [Ss10Copy {
                copy: "qsIt.ss10".to_owned(),
                source: 1
            }]
        );
        assert_eq!(
            emit_request(&parse_request(&emit_request(&parsed)).expect("again")),
            text
        );
    }

    #[test]
    fn another_format_marker_is_refused_by_name() {
        let text = sample();
        assert!(
            refusal(&text.replace(KERN_REQUEST_FORMAT, "ams-kern-request/0"))
                .contains("format marker is \"ams-kern-request/0\"")
        );
        assert!(refusal("[]").contains("the text is not a JSON object"));
        assert!(refusal("{}").contains("format marker is absent"));
        assert!(refusal("not json").contains("not an ams-kern-request/1 request"));
    }

    /// Each object carries exactly its fields, a request-level object as `kernel_io` writes it and a record as `model.py` declares it, and the refusal names where the object is.
    #[test]
    fn a_missing_or_unknown_field_is_refused_where_it_is() {
        let text = sample();
        let missing = refusal(&text.replace(r#","ss10":[["qsIt.ss10",1]]"#, ""));
        assert!(
            missing.contains("fields kernel_io writes: missing [\"ss10\"]"),
            "{missing}"
        );
        let unknown = refusal(&text.replace("\"by\":-2,", "\"by\":-2,\"depth\":1,"));
        assert!(
            unknown.contains("fields model.py declares: missing [], unknown [\"depth\"]"),
            "{unknown}"
        );
        assert!(
            unknown.starts_with("at kern.runes.qsNo.records.0:"),
            "{unknown}"
        );
        let record = refusal(&text.replace("\"exit_ink_y\":3,", ""));
        assert!(record.contains("missing [\"exit_ink_y\"]"), "{record}");
    }

    #[test]
    fn a_value_of_the_wrong_kind_is_refused() {
        let text = sample();
        assert!(
            refusal(&text.replace("\"by\":-2", "\"by\":true"))
                .contains("expected an integer, got a boolean")
        );
        assert!(
            refusal(&text.replace("\"narrowed\":true", "\"narrowed\":1"))
                .contains("expected a boolean, got a number")
        );
        assert!(
            refusal(&text.replace("\"entry\":[0,5]", "\"entry\":[0,5,1]"))
                .contains("expected an array of 2 entries, got 3")
        );
        assert!(
            refusal(&text.replace(
                r#"["glyph_data/runes/qsNo.yaml","kern[0]"]"#,
                "\"qsNo.yaml\""
            ))
            .contains("a provenance is a [file, path] pair")
        );
        assert!(
            refusal(&text.replace(
                r#"["qsIt","sole",null,null,[]]"#,
                r#"["qsIt","sole",null,null]"#
            ))
            .contains("expected an array of 5 entries, got 4")
        );
        assert!(
            refusal(&text.replace(r#"["qsIt","sole",null,null,[]]"#, r#""qsIt""#)).contains(
                "a cell is a [rune, stance, entry, exit, adjustments] array, not a string"
            )
        );
        assert!(
            refusal(&text.replace("[\"qsIt.ss10\",1]", "[\"qsIt.ss10\",-1]"))
                .contains("-1 is not a cell index")
        );
    }

    /// The checks no field's type makes: a beside list out of order, a cell listed twice, a configuration with two tables, an ss10 source past the realized cells, and a copy named twice.
    #[test]
    fn what_kernel_io_never_writes_is_refused() {
        let text = sample();
        let unsorted = refusal(&text.replace(r#"["a","b"]"#, r#"["b","a"]"#));
        assert!(
            unsorted.contains("not in strictly ascending order")
                && unsorted.contains("tables.0.beside.edge_before.1"),
            "{unsorted}"
        );
        assert!(
            refusal(&text.replace(r#"["a","b"]"#, r#"["a","a"]"#)).contains("strictly ascending")
        );
        let twice = refusal(&text.replace(
            r#"["qsIt","sole",null,null,[]]"#,
            r#"["qsNo","flipped","baseline",null,[]]"#,
        ));
        assert!(
            twice.contains("listed twice") && twice.contains("realized.0"),
            "{twice}"
        );
        assert!(
            refusal(&text.replace("\"config\":\"ss03\"", "\"config\":\"default\""))
                .contains("the configuration default has a second table")
        );
        assert!(
            refusal(&text.replace("[\"qsIt.ss10\",1]", "[\"qsIt.ss10\",2]"))
                .contains("past the 2 minted and realized cells")
        );
        assert!(
            refusal(&text.replace("[\"qsIt.ss10\",1]", "[\"qsIt.ss10\",1],[\"qsIt.ss10\",0]"))
                .contains("the copy qsIt.ss10 is named twice")
        );
    }

    /// The fixtures' payload is a request the parser takes: no rune blocks' records, the kern glyphs each with its own record.
    #[test]
    fn the_fixture_request_parses() {
        let text = request(&payload(&["qsIt"], &["period"]), &[], &[], &[], &[]);
        let parsed = parse_request(&text).expect("the fixture's request parses");
        assert_eq!(emit_request(&parsed), text);
        assert_eq!(parsed.inventory, None);
    }

    fn with_inventory(marks: &[(&str, u32)], words: &[&[u32]]) -> String {
        super::fixtures::request_with(
            &payload(&["qsIt"], &["period", "periodcentered"]),
            &[],
            &[],
            &[],
            &[],
            &super::fixtures::inventory(words, marks, ("tables-1", "manual-1")),
        )
    }

    /// An inventory section parses into the Manual's words, the marks in the payload's kern-glyph order and the stamp, and writes back byte for byte; its marks must name the kern glyphs in that order, and a word holds code points alone.
    #[test]
    fn an_inventory_section_carries_the_words_the_marks_and_the_stamp() {
        let text = with_inventory(
            &[("period", 46), ("periodcentered", 183)],
            &[&[0xE670, 0x200C, 0xE652], &[46]],
        );
        let parsed = parse_request(&text).expect("the inventory parses");
        assert_eq!(emit_request(&parsed), text);
        let inventory = parsed.inventory.expect("an inventory section");
        assert_eq!(inventory.words, [vec![0xE670, 0x200C, 0xE652], vec![46]]);
        assert_eq!(
            inventory.marks,
            [
                ("period".to_owned(), 46),
                ("periodcentered".to_owned(), 183)
            ]
        );
        assert_eq!(
            inventory.stamp,
            Stamp {
                tables: "tables-1".to_owned(),
                manual: "manual-1".to_owned()
            }
        );
        for marks in [
            &[("periodcentered", 183), ("period", 46)][..],
            &[("period", 46)],
            &[("period", 46), ("periodcentered", 183), ("comma", 44)],
        ] {
            let refused = refusal(&with_inventory(marks, &[]));
            assert!(
                refused.contains("the marks name the kern glyphs")
                    && refused.contains("inventory.marks"),
                "{refused}"
            );
        }
        assert!(
            refusal(&with_inventory(
                &[("period", 46), ("periodcentered", 183)],
                &[&[0x11_0000]]
            ))
            .contains("1114112 is not a code point")
        );
        assert!(
            refusal(&text.replace("\"manual\":\"manual-1\"", "\"manual\":1"))
                .contains("expected a string")
        );
    }

    /// A canned-answer document reads each answer's configuration (`null` for every one), text and slots, a cell as `[rune, stance, entry, exit, [adjustments]]` and a boundary as its label, or a refusal; one text answered twice under one configuration, an `unlisted` other than the two, and another format are refused.
    #[test]
    fn a_canned_answer_document_reads_each_text_s_slots_or_refusal() {
        let text = r#"{"format":"ams-settle-answers/1","unlisted":"refused","answers":[[null,[58992,8204],[["qsIt","sole",null,"baseline",["locked"]],"uni200C"]],["ss03",[58992],null],[null,[58992],[]]]}"#;
        let parsed = parse_settle_answers(text).expect("the answers parse");
        assert_eq!(parsed.unlisted, Unlisted::Refused);
        assert_eq!(
            parsed.answers[0],
            SettleAnswer {
                config: None,
                text: vec![58992, 8204],
                slots: Some(vec![
                    AnswerSlot::Cell(KernCell {
                        rune: "qsIt".to_owned(),
                        stance: "sole".to_owned(),
                        entry: None,
                        exit: Some("baseline".to_owned()),
                        adjustments: vec!["locked".to_owned()],
                    }),
                    AnswerSlot::Boundary("uni200C".to_owned()),
                ]),
            }
        );
        assert_eq!(
            (
                parsed.answers[1].config.as_deref(),
                &parsed.answers[1].slots
            ),
            (Some("ss03"), &None)
        );
        assert_eq!(
            parse_settle_answers(&text.replace("\"refused\"", "\"error\""))
                .expect("the answers parse")
                .unlisted,
            Unlisted::Error
        );
        let refused = |text: &str| {
            parse_settle_answers(text)
                .expect_err("this document should have been refused")
                .to_string()
        };
        assert!(
            refused(&text.replace("[\"ss03\",[58992],null]", "[null,[58992],null]"))
                .contains("answered twice under every configuration")
        );
        assert!(refused(&text.replace("\"refused\"", "\"ignored\"")).contains("\"ignored\""));
        assert!(
            refused(&text.replace("ams-settle-answers/1", "ams-kern-request/1"))
                .contains("format marker is \"ams-kern-request/1\"")
        );
        assert!(
            refused(&text.replace("[null,[58992],[]]", "[null,[58992]]"))
                .contains("expected an array of 3 entries, got 2")
        );
    }
}
