//! The review corpus's table diff: for each settled configuration, the rows a build's settlement and join tables add, remove and change against the accepted snapshot's ([`crate::snapshot`]), and the certificates of both tables' rules. The corpus build ([`crate::review_corpus`]) and the accept's sweep ([`crate::accept_sweep`]) each run it in their own process ([`answer_lines`]) and read its answer, the corpus build finding its units in it ([`crate::review_units`]) and the sweep its changed letters. This docstring is the specification of the diff.
//!
//! # The request
//!
//! One JSON object, [`REQUEST_FORMAT`]: `{"format":…, "configs":[{"config":…, "old":…, "new":…}, …]}`, each object with exactly its fields. A configuration is a non-empty name, listed once, and the configurations are answered in the request's order. `old` names the snapshot's three files of the configuration, `{"settlement":…, "joins":…, "certificates":…}` ([`crate::snapshot::settlement_name`], [`crate::snapshot::joins_name`], [`crate::snapshot::certificates_name`]), or is `null` for a configuration the snapshot does not hold. `new` names the build's four, `{"settlement":…, "joins":…, "head":…, "head_file":…}`: its two tables, its windows output's head (`table.windows_head_path`) and its head file (`table.windows_head_file`). The request's writer names every path ([`request_for`], for the corpus build and the accept's sweep alike), so the diff itself names no file. A file whose name ends in `.gz` is read gzipped ([`crate::gzip`]), as a snapshot holds its tables, and any other as it is, as a build writes them; every file is UTF-8.
//!
//! # The tables
//!
//! A table is read in exactly the form the kernel writes it (`artifacts::settlement_tsv`, `artifacts::join_tsv`): its config comment naming the configuration (`# settlement table, config <config>`, `# join table, config <config>`), its column line, then one row a line. Lines end in a newline, which the last line may lack, and no line holds a carriage return. A row is never blank, never a comment and never the column line again. A settlement row has nine tab-separated fields: the input, five slots (backtrack and the four lookaheads), the outcome, the joint flag and the provenance. The input and the outcome are non-empty, the flag is `joint` or `-`, and the provenance is any text, compared as it is written. A slot is `-`, unconstrained, or its members separated by single spaces, none empty and none named twice; a slot is a set, so its members are compared and written in byte order whatever order the file lists them in. A join row has four: the left and right cells, the junction and the extension, the first three non-empty and the extension an integer written as Python's `str` writes one, within 64 bits. No two rows of a table share a key: a settlement row's key is its input and its five slots, a join row's its left and right. [What this refuses](#what-this-refuses) lists what else a table must not hold.
//!
//! # Which configurations are diffed
//!
//! A configuration the snapshot does not hold, whose build has no settlement table, is `absent`. One the snapshot holds, whose build has both tables, each holding the same bytes as the snapshot's once unpacked, is `same`. Otherwise both sides are read, a missing build table as one with no rows, as is every table of a configuration the snapshot does not hold, and the configuration is `unchanged` when the diff below has no entry, and `changed` otherwise.
//!
//! # The settlement diff
//!
//! A row whose key both sides hold is passed over when its value (outcome, joint flag, provenance) is the same on both, and is otherwise a `changed` entry, or a `provenance-only` one when only the provenance differs. A row only the snapshot holds is `removed`, and a row only the build holds `added`. Removals and additions are then grouped by input: each group of removals, by the order its input first appears among them, holds its rows in the snapshot's order, and each group of additions holds its rows in the build's order. An input with both a removal group and an addition group is paired into one `regrouped` entry, whose members are its removals and then its additions and whose key is its first removal's. The entries come in this order: the changed and provenance-only entries in the snapshot's row order; the regrouped entries by input in byte order; the removal groups not paired, in their order; then the addition groups not paired, in theirs.
//!
//! # The join diff
//!
//! In the snapshot's row order, a row both sides hold with another value (junction or extension) is `changed` and a row only the snapshot holds is `removed`; then, in the build's row order, each row only the build holds is `added`. Join rows are never paired.
//!
//! # Certificates
//!
//! A `changed` configuration carries the certificates of both tables' rules. The snapshot's are its certificates file read whole, one JSON object a line, `{"rule":…, "text":…, "under":…}` and no other field, as a take writes it ([`crate::snapshot`]): `rule` is the line's index, `text` null or a list of code points, `under` null or a configuration. There must be one for each of the snapshot's rules, and each is paired with its rule's input. A configuration the snapshot does not hold has none.
//!
//! The build's are read only where some settlement row changed, from its windows head, as `table.read_windows_head` reads it. The head is the segment format's (`row_delta.parse_head`, read by [`crate::windows::read_head`]): exactly the fields `row_delta.Head.document` writes, its format, the output its file is named for, its generation and content as integers, its merge by key, its base and segments each exactly `row_delta.Part.document`'s fields and named for the output and the generation, and its stamps. The head file must be the one the `head_file` stamp names, by name, size and SHA-256 (`table._head_file_bytes`), and unpack to one line ending in its newline: this format's marker (`table.WINDOWS_FORMAT`), a tab and a JSON object holding at least the keys `table._windows_of` reads without a default, and `certificates`, holding no key twice, with nothing after it. Its `config` must be the configuration and its `inputs` the head's `inputs` stamp. Its rules are each the nine fields `artifacts::write_windows` writes, with their types (an input and an outcome string, five slots each null or a list of strings, a provenance list of strings, a boolean flag), and their inputs must be the build's settlement rows' inputs, in order; its certificates must be one token list a rule. The values of the keys this diff does not read are not checked, and the line is read as it streams, keeping only what the diff reads. Each certificate is spelled as the take spells it ([`Spelling::certificate`]), and as the witness stage spells a certificate's tokens (`witness._token_text`), over the `ams-spec/1` dump the caller names: a guard certificate ([`ams_kernel::certificate::GUARD_MARKER`] and a configuration) drops those two tokens; a token list left empty has no text; a boundary label (`table.BOUNDARY_LEFT_LABELS` of the registry's boundary tokens) is its token's code point, and any other token must name a rune, whose sequence's members, or the rune itself when it has none, each give their code point. A rune with no code point, a token naming nothing, and a code point outside Unicode's range do not spell out. Each certificate is paired with its rule's input and outcome.
//!
//! The spec is read only when a certificate is spelled. Without a spec, the answer stops at the first configuration whose build certificates would be spelled, with an `unspelled` line naming it, and the caller asks again from that configuration with the spec, so a caller that holds no spec loads one only when a settlement row changed.
//!
//! # What this refuses
//!
//! Beside what the sections above require, this refuses each of these, none of which the kernel's writers or the take ([`crate::snapshot`]) writes:
//!
//! - In a table: a config comment or column line missing or naming another configuration, an empty file among them; below the column line, a comment line, a column line again, a blank line, a line of whitespace alone, or a data row whose first field begins with `#` or is the column line's first field (`input`, `left`); a carriage return anywhere; an empty input, outcome, cell or junction; a slot with an empty member, an empty slot field among them, or a member named twice; a joint flag other than `joint` or `-`; an extension written otherwise than as the kernel writes an integer (`+1`, `01`, `-0`, ` 2`, `1_0`), or beyond 64 bits; two rows with one key.
//! - In a snapshot's certificates file: a field besides `rule`, `text` and `under`; a `rule` other than its line's index; a `text` other than null or a list of code points; an `under` other than null or a string.
//! - In a head: a field besides the ones `row_delta.Head.document` or `Part.document` writes, or a count written as a string.
//! - In a head file: more than one line, or a line without its newline; a head line naming another configuration; a key twice; no `certificates`, or a count of them other than the rules'; a rule whose fields are not the types above.
//! - In any gzip file ([`crate::gzip`]): an empty file, and zero bytes after the last member.
//!
//! The values of the head line's keys this diff does not read (`cells`, `deep_classes`, `imports`, `cited_provenance`, `fold_order`, `buckets` and the cells beside a boundary) are not checked.
//!
//! # The answer
//!
//! Lines of JSON, one a configuration, in the request's order, each given to the caller as soon as it is decided ([`answer_lines`]): `{"config":…, "state":…}` with `state` one of `absent`, `same`, `unchanged` and `unspelled`, the last ending the answer, or, for `changed`, `{"config":…, "state":"changed", "settlement":[…], "joins":[…], "old":[…], "new":[…]}`.
//!
//! - A settlement entry is `[bucket, key, old, new, paired]`: the bucket's name ([`Bucket`]); the key `[input, backtrack, look1, look2, look3, look4]`, a slot `null` or its members in byte order; each value `[outcome, joint, provenance]` with `joint` a boolean, or `null` for a side without one; and `paired`, the members of a regrouped entry, each an entry of its own with no members, or `[]`. A regrouped entry has no value on either side.
//! - A join entry is `[bucket, [left, right], old, new]`, each value `[junction, extension]` or `null`.
//! - `old` is the snapshot's certificates, `[input, text]` a rule in rule order, `text` null or a list of code points.
//! - `new` is the build's, `[input, outcome, text]` a rule in rule order, or `[]` when no settlement row changed.
//!
//! The answer depends on nothing but the inputs: one thread reads, diffs and answers each configuration in turn.
//!
//! # Errors
//!
//! A request, a table, a certificates file, a head or a head file that is not what this docstring describes, a file that cannot be read, a spec that does not parse, a certificate that does not spell out, a snapshot whose certificates do not count its rules and a head whose rules are not the build table's end the answer with a one-line message naming the file, which the caller's subcommand exits 1 with ([`remedied`] adds what mends it). The lines already given stay given, so a caller reading the answer as it comes has the configurations before the failure.

use std::borrow::Cow;
use std::path::Path;

use ams_kernel::certificate::GUARD_MARKER;
use ams_kernel::hash::{HashMap, HashSet};
use serde_json::{Map, Value};

use crate::gzip;

/// The value of every request's `format` key.
pub const REQUEST_FORMAT: &str = "ams-table-diff-request/1";

/// `table.WINDOWS_MARKER`: the head line's opening, the format and a tab.
const WINDOWS_MARKER: &str = "# ams-windows/3\t";

/// The keys of the head line that `table._windows_of` reads without a default, and `certificates`, which this diff reads.
pub(crate) const HEAD_LINE_KEYS: &[&str] = &[
    "config",
    "inputs",
    "cells",
    "rules",
    "identity_guard_rules",
    "cited_provenance",
    "deep_classes",
    "certificates",
];

/// `table.BOUNDARY_LEFT_LABELS`: the label a certificate spells each registry boundary token with.
const BOUNDARY_LABELS: [(&str, &str); 4] = [
    ("edge", "#EDGE"),
    ("space", "space"),
    ("zwnj", "uni200C"),
    ("namer-dot", "periodcentered"),
];

const SETTLEMENT_COMMENT: &str = "# settlement table, config ";
const SETTLEMENT_COLUMNS: &str =
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance";
const JOIN_COMMENT: &str = "# join table, config ";
const JOIN_COLUMNS: &str = "left\tright\tjunction\textension";

/// The largest Unicode scalar range a certificate's code point may take.
const MAX_CODE_POINT: u32 = 0x10_FFFF;

/// Answers `request`, a request document's text, with the spec dump at `spec` when one is given, for a caller in this process (`review_corpus`): each configuration's line of the answer [`run`] writes, without its newline, goes to `each` as soon as it is decided, until the answer ends or `each` returns false. A failure is the message [`run`] exits with.
pub(crate) fn answer_lines(
    request: &str,
    spec: Option<&str>,
    mut each: impl FnMut(&[u8]) -> Result<bool, String>,
) -> Result<(), String> {
    let request =
        parse_request(request).map_err(|error| format!("the table diff's request: {error}"))?;
    let mut spelling = LazySpelling {
        path: spec,
        loaded: None,
    };
    for files in &request.configs {
        let (line, stop) = answer(files, &mut spelling)?;
        if !each(&line)? || stop {
            break;
        }
    }
    Ok(())
}

/// The request over every settled configuration between the snapshot in `snapshot`, which holds the configurations `held`, and the build in `new`: the snapshot's three files of each configuration it holds, and the build's two tables, windows head and head file. The corpus build and the accept's sweep both ask the diff this way.
pub(crate) fn request_for(snapshot: &Path, held: &[String], new: &Path) -> String {
    let path = |path: std::path::PathBuf| crate::pyform::Json::str(path.to_string_lossy());
    let configs = crate::review_units::SETTLED_CONFIGS
        .iter()
        .map(|config| {
            let old = if held.iter().any(|known| known == config) {
                crate::pyform::Json::Map(vec![
                    (
                        "settlement".into(),
                        path(snapshot.join(crate::snapshot::settlement_name(config))),
                    ),
                    (
                        "joins".into(),
                        path(snapshot.join(crate::snapshot::joins_name(config))),
                    ),
                    (
                        "certificates".into(),
                        path(snapshot.join(crate::snapshot::certificates_name(config))),
                    ),
                ])
            } else {
                crate::pyform::Json::Null
            };
            crate::pyform::Json::Map(vec![
                ("config".into(), crate::pyform::Json::str(*config)),
                ("old".into(), old),
                (
                    "new".into(),
                    crate::pyform::Json::Map(vec![
                        (
                            "settlement".into(),
                            path(new.join(format!("settlement-{config}.tsv"))),
                        ),
                        (
                            "joins".into(),
                            path(new.join(format!("joins-{config}.tsv"))),
                        ),
                        (
                            "head".into(),
                            path(new.join(crate::windows::head_name(config))),
                        ),
                        (
                            "head_file".into(),
                            path(new.join(crate::windows::head_file_name(config))),
                        ),
                    ]),
                ),
            ])
        })
        .collect();
    crate::pyform::Json::Map(vec![
        ("format".into(), crate::pyform::Json::str(REQUEST_FORMAT)),
        ("configs".into(), crate::pyform::Json::List(configs)),
    ])
    .compact()
}

/// A refusal of the diff with what mends it where its own message says nothing : a refused file of the build is mended by rebuilding it, and one of the snapshot by taking the snapshot again, the longer directory first. A message that names a file of neither, or already says what mends it, is the diff's alone.
pub(crate) fn remedied(message: String, snapshot: Option<&str>, new: &str) -> String {
    const REMEDIES: [&str; 2] = [
        "run `uv run python -m engine.pipeline.run_build`",
        "take the snapshot again",
    ];
    if REMEDIES.iter().any(|remedy| message.contains(remedy)) {
        return message;
    }
    let mut sides = vec![(
        format!("{new}/"),
        "rebuild it with `uv run python -m engine.pipeline.run_build`",
    )];
    if let Some(snapshot) = snapshot {
        sides.push((format!("{snapshot}/"), "take the snapshot again"));
    }
    sides.sort_by_key(|(directory, _)| std::cmp::Reverse(directory.len()));
    for (directory, remedy) in sides {
        if message.contains(&directory) {
            return format!("{message}; {remedy}");
        }
    }
    message
}

// ---------------------------------------------------------------- the request

/// One parsed request.
#[derive(Debug, PartialEq, Eq)]
struct Request {
    configs: Vec<ConfigFiles>,
}

/// One configuration's files, as the request names them.
#[derive(Debug, PartialEq, Eq)]
struct ConfigFiles {
    config: String,
    old: Option<OldFiles>,
    new: NewFiles,
}

/// The snapshot's files of one configuration.
#[derive(Debug, PartialEq, Eq)]
struct OldFiles {
    settlement: String,
    joins: String,
    certificates: String,
}

/// The build's files of one configuration.
#[derive(Debug, PartialEq, Eq)]
struct NewFiles {
    settlement: String,
    joins: String,
    head: String,
    head_file: String,
}

/// A JSON value's kind, for a refusal.
pub(crate) fn shape(value: &Value) -> &'static str {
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
pub(crate) fn record<'v>(
    value: &'v Value,
    what: &str,
    fields: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    if let Some(stray) = map.keys().find(|key| !fields.contains(&key.as_str())) {
        return Err(format!(
            "{what} holds {stray:?}, which is not one of its fields"
        ));
    }
    if let Some(missing) = fields.iter().find(|field| !map.contains_key(**field)) {
        return Err(format!("{what} has no {missing:?}"));
    }
    Ok(map)
}

pub(crate) fn string_of<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

pub(crate) fn list_of<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| format!("{what} is {}, not a list", shape(value)))
}

pub(crate) fn count_of(value: &Value, what: &str) -> Result<u64, String> {
    value
        .as_u64()
        .ok_or_else(|| format!("{what} is not a non-negative integer"))
}

fn path_of(map: &Map<String, Value>, field: &str, what: &str) -> Result<String, String> {
    let path = string_of(&map[field], &format!("{what}.{field}"))?;
    if path.is_empty() {
        return Err(format!("{what}.{field} is empty"));
    }
    Ok(path.to_owned())
}

/// Parses one request, as the module docstring says.
fn parse_request(text: &str) -> Result<Request, String> {
    let value: Value = serde_json::from_str(text)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let top = record(&value, "the request", &["format", "configs"])?;
    if top["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top["format"]
        ));
    }
    let mut seen: HashSet<String> = HashSet::default();
    let mut configs = Vec::new();
    for (position, item) in list_of(&top["configs"], "configs")?.iter().enumerate() {
        let what = format!("configs[{position}]");
        let entry = record(item, &what, &["config", "old", "new"])?;
        let config = string_of(&entry["config"], &format!("{what}.config"))?;
        if config.is_empty() || config.contains(['\t', '\n', '\r']) {
            return Err(format!(
                "{what}.config {config:?} is not a configuration's name"
            ));
        }
        if !seen.insert(config.to_owned()) {
            return Err(format!("{what} lists {config} a second time"));
        }
        let old = if entry["old"].is_null() {
            None
        } else {
            let old_what = format!("{what}.old");
            let files = record(
                &entry["old"],
                &old_what,
                &["settlement", "joins", "certificates"],
            )?;
            Some(OldFiles {
                settlement: path_of(files, "settlement", &old_what)?,
                joins: path_of(files, "joins", &old_what)?,
                certificates: path_of(files, "certificates", &old_what)?,
            })
        };
        let new_what = format!("{what}.new");
        let files = record(
            &entry["new"],
            &new_what,
            &["settlement", "joins", "head", "head_file"],
        )?;
        configs.push(ConfigFiles {
            config: config.to_owned(),
            old,
            new: NewFiles {
                settlement: path_of(files, "settlement", &new_what)?,
                joins: path_of(files, "joins", &new_what)?,
                head: path_of(files, "head", &new_what)?,
                head_file: path_of(files, "head_file", &new_what)?,
            },
        });
    }
    Ok(Request { configs })
}

// ---------------------------------------------------------------- the files

/// A file's bytes, unpacked when its name ends in `.gz`.
pub(crate) fn unpacked(path: &str) -> Result<Vec<u8>, String> {
    let raw = std::fs::read(path).map_err(|error| format!("{path}: {error}"))?;
    if path.ends_with(".gz") {
        gzip::gunzip(&raw).map_err(|error| format!("{path}: {error}"))
    } else {
        Ok(raw)
    }
}

pub(crate) fn utf8(path: &str, bytes: Vec<u8>) -> Result<String, String> {
    String::from_utf8(bytes).map_err(|error| format!("{path}: not UTF-8 ({error})"))
}

/// A file's last path component.
pub(crate) fn file_name(path: &str) -> &str {
    Path::new(path)
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or(path)
}

/// The lines of a table or a certificates file: no carriage return anywhere, lines ending in a newline that the last may lack.
fn lines_of(text: &str) -> Result<std::str::Split<'_, char>, String> {
    if text.contains('\r') {
        return Err("a line holds a carriage return".to_owned());
    }
    Ok(text.strip_suffix('\n').unwrap_or(text).split('\n'))
}

/// A settlement row's key: its input and its five slots, each a set held as its canonical text, its members in byte order joined by single spaces, which is the file's own text wherever the file lists them in that order.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
struct SettlementKey<'t> {
    input: &'t str,
    slots: [Option<Cow<'t, str>>; 5],
}

/// A settlement row's value.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct SettlementValue<'t> {
    outcome: &'t str,
    joint: bool,
    provenance: &'t str,
}

/// A join row's key.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
struct JoinKey<'t> {
    left: &'t str,
    right: &'t str,
}

/// A join row's value.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct JoinValue<'t> {
    junction: &'t str,
    extension: i64,
}

type Rows<K, V> = Vec<(K, V)>;

/// The rows of a table's text after its config comment and column line, which must be `comment` with `config` and `columns`, each refused when it is blank, a comment or the column line again, and read by `row`, which is handed the line's fields.
fn table_rows<'t, K, V>(
    text: &'t str,
    comment: &str,
    config: &str,
    columns: &str,
    row: impl Fn(&[&'t str]) -> Result<(K, V), String>,
) -> Result<Rows<K, V>, String> {
    let mut lines = lines_of(text)?;
    match lines.next() {
        Some(line) if line.strip_prefix(comment) == Some(config) => {}
        _ => return Err(format!("line 1 is not `{comment}{config}`")),
    }
    if lines.next() != Some(columns) {
        return Err("line 2 is not the column line".to_owned());
    }
    let first_column = columns.split('\t').next().unwrap_or(columns);
    let mut rows = Vec::new();
    for (number, line) in (3usize..).zip(lines) {
        if line.is_empty() {
            return Err(format!("line {number} is blank"));
        }
        if line.starts_with('#') {
            return Err(format!("line {number} is a comment below the column line"));
        }
        if line
            .strip_prefix(first_column)
            .is_some_and(|rest| rest.starts_with('\t'))
        {
            return Err(format!(
                "line {number} repeats the column line's first field"
            ));
        }
        let fields: Vec<&str> = line.split('\t').collect();
        rows.push(row(&fields).map_err(|error| format!("line {number}: {error}"))?);
    }
    Ok(rows)
}

/// One slot's field: `None` for `-`, otherwise its canonical text ([`SettlementKey`]), borrowed when the field lists its members in byte order already.
fn slot_of(field: &str) -> Result<Option<Cow<'_, str>>, String> {
    if field == "-" {
        return Ok(None);
    }
    let mut ordered = true;
    let mut previous: Option<&str> = None;
    for member in field.split(' ') {
        if member.is_empty() {
            return Err(format!("the slot {field:?} has an empty member"));
        }
        match previous.map(|previous| previous.cmp(member)) {
            Some(std::cmp::Ordering::Equal) => {
                return Err(format!("the slot {field:?} names {member} twice"));
            }
            Some(std::cmp::Ordering::Greater) => ordered = false,
            _ => {}
        }
        previous = Some(member);
    }
    if ordered {
        return Ok(Some(Cow::Borrowed(field)));
    }
    let mut members: Vec<&str> = field.split(' ').collect();
    members.sort_unstable();
    if let Some(pair) = members.windows(2).find(|pair| pair[0] == pair[1]) {
        return Err(format!("the slot {field:?} names {} twice", pair[0]));
    }
    Ok(Some(Cow::Owned(members.join(" "))))
}

/// A settlement table's rows in file order, as the module docstring says.
fn read_settlement<'t>(
    text: &'t str,
    config: &str,
) -> Result<Rows<SettlementKey<'t>, SettlementValue<'t>>, String> {
    table_rows(
        text,
        SETTLEMENT_COMMENT,
        config,
        SETTLEMENT_COLUMNS,
        |fields| {
            let &[
                input,
                backtrack,
                look1,
                look2,
                look3,
                look4,
                outcome,
                joint,
                provenance,
            ] = fields
            else {
                return Err(format!(
                    "a settlement row has {} fields, not 9",
                    fields.len()
                ));
            };
            if input.is_empty() || outcome.is_empty() {
                return Err("a settlement row has an empty input or outcome".to_owned());
            }
            let joint = match joint {
                "joint" => true,
                "-" => false,
                other => return Err(format!("the joint flag is {other:?}, not joint or -")),
            };
            Ok((
                SettlementKey {
                    input,
                    slots: [
                        slot_of(backtrack)?,
                        slot_of(look1)?,
                        slot_of(look2)?,
                        slot_of(look3)?,
                        slot_of(look4)?,
                    ],
                },
                SettlementValue {
                    outcome,
                    joint,
                    provenance,
                },
            ))
        },
    )
}

/// An extension as Python's `str` writes an `int`: an optional minus sign and digits without a leading zero, `0` alone unsigned.
fn extension_of(field: &str) -> Option<i64> {
    let digits = field.strip_prefix('-').unwrap_or(field);
    let canonical = !digits.is_empty()
        && digits.bytes().all(|byte| byte.is_ascii_digit())
        && (!digits.starts_with('0') || (digits == "0" && digits.len() == field.len()));
    if !canonical {
        return None;
    }
    field.parse().ok()
}

/// A join table's rows in file order, as the module docstring says.
fn read_joins<'t>(text: &'t str, config: &str) -> Result<Rows<JoinKey<'t>, JoinValue<'t>>, String> {
    table_rows(text, JOIN_COMMENT, config, JOIN_COLUMNS, |fields| {
        let &[left, right, junction, extension] = fields else {
            return Err(format!("a join row has {} fields, not 4", fields.len()));
        };
        if left.is_empty() || right.is_empty() || junction.is_empty() {
            return Err("a join row has an empty cell or junction".to_owned());
        }
        let Some(extension) = extension_of(extension) else {
            return Err(format!(
                "the extension {extension:?} is not an integer as Python writes one"
            ));
        };
        Ok((
            JoinKey { left, right },
            JoinValue {
                junction,
                extension,
            },
        ))
    })
}

/// Each row's place by its key. A key held twice is refused, naming both lines.
fn index_of<K: std::hash::Hash + Eq, V>(rows: &[(K, V)]) -> Result<HashMap<&K, usize>, String> {
    let mut index: HashMap<&K, usize> =
        HashMap::with_capacity_and_hasher(rows.len(), Default::default());
    for (position, (key, _)) in rows.iter().enumerate() {
        if let Some(first) = index.insert(key, position) {
            return Err(format!(
                "line {} holds the key of line {}",
                position + 3,
                first + 3
            ));
        }
    }
    Ok(index)
}

/// A snapshot's certificates file, as the module docstring says: one text, or none, a rule.
fn read_certificates(text: &str) -> Result<Vec<Option<Vec<u32>>>, String> {
    let mut certificates = Vec::new();
    if text.is_empty() {
        return Ok(certificates);
    }
    for (position, line) in lines_of(text)?.enumerate() {
        let what = format!("line {}", position + 1);
        let value: Value =
            serde_json::from_str(line).map_err(|error| format!("{what} is not JSON: {error}"))?;
        let fields = record(&value, &what, &["rule", "text", "under"])?;
        if fields["rule"].as_u64() != u64::try_from(position).ok() {
            return Err(format!("{what} is not rule {position}'s certificate"));
        }
        if !fields["under"].is_null() {
            string_of(&fields["under"], &format!("{what}'s under"))?;
        }
        let text = &fields["text"];
        certificates.push(if text.is_null() {
            None
        } else {
            Some(code_points(text, &what)?)
        });
    }
    Ok(certificates)
}

/// A certificate's text: a list of code points.
fn code_points(value: &Value, what: &str) -> Result<Vec<u32>, String> {
    list_of(value, &format!("{what}'s text"))?
        .iter()
        .map(|point| {
            point
                .as_u64()
                .and_then(|point| u32::try_from(point).ok())
                .filter(|point| *point <= MAX_CODE_POINT)
                .ok_or_else(|| format!("{what}'s text holds {point}, which is not a code point"))
        })
        .collect()
}

/// What the diff reads of a build's head line: each rule's input and certificate tokens.
#[derive(Debug)]
struct HeadRules {
    stamp: String,
    inputs: Vec<String>,
    certificates: Vec<Vec<String>>,
}

/// A windows head's `inputs` stamp, the head read and checked as [`read_head`] reads it, for the build's tables' stamp ([`crate::review_corpus::tables_stamp`]).
pub(crate) fn head_inputs(head_path: &str) -> Result<String, String> {
    head_document(head_path).map(|(_, inputs)| inputs)
}

/// A windows head read and checked as the module docstring says ([`crate::windows::read_head`]): its stamps and its `inputs` stamp.
fn head_document(head_path: &str) -> Result<(Map<String, Value>, String), String> {
    crate::windows::read_head(head_path).map(|head| (head.stamps, head.inputs))
}

/// What [`build_head_rules`] reads of a build's head line: its `inputs` stamp, and each rule's input and certificate tokens.
pub(crate) type BuildHeadRules = (String, Vec<String>, Vec<Vec<String>>);

/// A build's windows head and head file read as [`read_head`] reads them, for the snapshot ([`crate::snapshot`]): the `inputs` stamp its head line records, and each rule's input and certificate tokens, in rule order.
pub(crate) fn build_head_rules(
    config: &str,
    head: &str,
    head_file: &str,
) -> Result<BuildHeadRules, String> {
    let files = NewFiles {
        settlement: String::new(),
        joins: String::new(),
        head: head.to_owned(),
        head_file: head_file.to_owned(),
    };
    read_head(config, &files).map(|rules| (rules.stamp, rules.inputs, rules.certificates))
}

/// A build's windows head and head file, as the module docstring says.
fn read_head(config: &str, files: &NewFiles) -> Result<HeadRules, String> {
    let head_path = files.head.as_str();
    let at = |error: String| format!("{head_path}: {error}");
    let (stamps, inputs) = head_document(head_path)?;
    let inputs = inputs.as_str();
    let head_file = files.head_file.as_str();
    let raw = crate::windows::checked_head_file(&stamps, Path::new(head_file)).map_err(
        |fault| match fault {
            crate::windows::HeadFileFault::Stamp(error) => at(error),
            crate::windows::HeadFileFault::Unnamed => at(format!(
                "the head names no head file {}",
                file_name(head_file)
            )),
            crate::windows::HeadFileFault::Read(error) => error,
            crate::windows::HeadFileFault::Uncommitted => format!(
                "{head_file} is not the head file its head records: the build that wrote it never committed"
            ),
        },
    )?;
    let line = utf8(
        head_file,
        gzip::gunzip(&raw).map_err(|error| format!("{head_file}: {error}"))?,
    )?;
    drop(raw);
    let Some(line) = line.strip_suffix('\n').filter(|line| !line.contains('\n')) else {
        return Err(format!("{head_file} is not one line"));
    };
    let Some(payload) = line.strip_prefix(WINDOWS_MARKER) else {
        return Err(format!("{head_file} is not an ams-windows/3 head line"));
    };
    let at = |error: String| format!("{head_file}: the head line {error}");
    let mut reader = serde_json::Deserializer::from_str(payload);
    let line = serde::Deserializer::deserialize_map(&mut reader, head_line::LineVisitor)
        .and_then(|line| reader.end().map(|()| line))
        .map_err(|error| at(format!("does not read: {error}")))?;
    if let Some(missing) = HEAD_LINE_KEYS
        .iter()
        .find(|key| !line.keys.iter().any(|seen| seen == *key))
    {
        return Err(at(format!("has no {missing:?}")));
    }
    let (Some(found), Some(stamped), Some(rules), Some(certificates)) =
        (line.config, line.inputs, line.rules, line.certificates)
    else {
        unreachable!("every key the head line must hold was read")
    };
    if found != config {
        return Err(at(format!("is {found}'s, not {config}'s")));
    }
    if stamped != inputs {
        return Err(at(format!(
            "is stamped {stamped:?} where its head records {inputs:?}"
        )));
    }
    if certificates.len() != rules.len() {
        return Err(at(format!(
            "carries {} certificates for {} rules",
            certificates.len(),
            rules.len()
        )));
    }
    Ok(HeadRules {
        stamp: stamped,
        inputs: rules,
        certificates,
    })
}

/// The head line read as it streams, keeping only what the diff reads: a configuration's line is megabytes of JSON, mostly rules whose slots list every member, and a tree of it would hold several times that.
mod head_line {
    use std::fmt;

    use serde::de::{self, Deserialize, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor};

    /// The keys the line held, in order, and the values of the four the diff reads: `config`, `inputs`, each rule's input, and each rule's certificate tokens.
    #[derive(Default)]
    pub struct Line {
        pub keys: Vec<String>,
        pub config: Option<String>,
        pub inputs: Option<String>,
        pub rules: Option<Vec<String>>,
        pub certificates: Option<Vec<Vec<String>>>,
    }

    /// Reads the line's object, refusing a key it holds twice and skipping the values of the keys the diff does not read.
    pub struct LineVisitor;

    impl<'de> Visitor<'de> for LineVisitor {
        type Value = Line;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Line, A::Error> {
            let mut line = Line::default();
            while let Some(key) = map.next_key::<String>()? {
                if line.keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                match key.as_str() {
                    "config" => line.config = Some(map.next_value()?),
                    "inputs" => line.inputs = Some(map.next_value()?),
                    "rules" => line.rules = Some(map.next_value::<Rules>()?.0),
                    "certificates" => line.certificates = Some(map.next_value()?),
                    _ => {
                        map.next_value::<IgnoredAny>()?;
                    }
                }
                line.keys.push(key);
            }
            Ok(line)
        }
    }

    /// Each rule's input, every rule checked to be the nine fields `artifacts::write_windows` writes: `[input, five slots, outcome, provenance, joint]`, each slot null or a list of strings, the outcome a string, the provenance a list of strings and the flag a boolean.
    struct Rules(Vec<String>);

    impl<'de> Deserialize<'de> for Rules {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RulesVisitor;
            impl<'de> Visitor<'de> for RulesVisitor {
                type Value = Rules;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a list of rules")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
                    let mut inputs = Vec::new();
                    while let Some(rule) = seq.next_element::<RuleInput>()? {
                        inputs.push(rule.0);
                    }
                    Ok(Rules(inputs))
                }
            }
            deserializer.deserialize_seq(RulesVisitor)
        }
    }

    struct RuleInput(String);

    impl<'de> Deserialize<'de> for RuleInput {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RuleVisitor;
            impl<'de> Visitor<'de> for RuleVisitor {
                type Value = RuleInput;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a rule's nine fields")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<RuleInput, A::Error> {
                    let short = |read: usize| de::Error::invalid_length(read, &RuleVisitor);
                    let input: String = seq.next_element()?.ok_or_else(|| short(0))?;
                    for read in 1..6 {
                        seq.next_element::<Option<Vec<AnyString>>>()?
                            .ok_or_else(|| short(read))?;
                    }
                    seq.next_element::<AnyString>()?.ok_or_else(|| short(6))?;
                    seq.next_element::<Vec<AnyString>>()?
                        .ok_or_else(|| short(7))?;
                    seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
                    if seq.next_element::<IgnoredAny>()?.is_some() {
                        return Err(de::Error::invalid_length(10, &RuleVisitor));
                    }
                    Ok(RuleInput(input))
                }
            }
            deserializer.deserialize_seq(RuleVisitor)
        }
    }

    /// A string whose text the diff does not keep.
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
}

// ---------------------------------------------------------------- spelling

/// What spelling a certificate reads of the spec: each boundary label's code point, or why the registry's boundary tokens give none, and each rune's code point and sequence.
pub(crate) struct Spelling {
    boundary: Result<HashMap<String, i64>, String>,
    runes: HashMap<String, (Option<i64>, Vec<String>)>,
}

impl Spelling {
    pub(crate) fn of(spec: &ams_kernel::model::Spec) -> Self {
        let resolve = |symbol| spec.symbols.resolve(symbol).to_owned();
        let mut boundary: HashMap<String, i64> = HashMap::default();
        let mut unlabeled = None;
        for (name, token) in &spec.root.registry.boundary_tokens {
            let name = resolve(*name);
            match BOUNDARY_LABELS.iter().find(|(kind, _)| *kind == name) {
                Some((_, label)) => {
                    boundary.insert((*label).to_owned(), token.codepoint);
                }
                None => {
                    unlabeled = Some(format!("the boundary token {name} has no label"));
                }
            }
        }
        let runes = spec
            .root
            .runes
            .iter()
            .map(|(name, rune)| {
                let sequence = rune
                    .sequence
                    .as_ref()
                    .map(|parts| parts.iter().map(|part| resolve(*part)).collect())
                    .unwrap_or_default();
                (resolve(*name), (rune.codepoint, sequence))
            })
            .collect();
        Self {
            boundary: unlabeled.map_or(Ok(boundary), Err),
            runes,
        }
    }

    /// The code points a certificate's tokens spell, as the module docstring says.
    pub(crate) fn spell(&self, tokens: &[String]) -> Result<Vec<u32>, String> {
        let boundary = self.boundary.as_ref().map_err(Clone::clone)?;
        let point = |value: i64| {
            u32::try_from(value)
                .ok()
                .filter(|value| *value <= MAX_CODE_POINT)
                .ok_or_else(|| format!("{value} is not a code point"))
        };
        let mut values = Vec::with_capacity(tokens.len());
        for token in tokens {
            if let Some(value) = boundary.get(token) {
                values.push(point(*value)?);
                continue;
            }
            let Some((_, sequence)) = self.runes.get(token) else {
                return Err(format!("{token:?} names no rune"));
            };
            let own = [token.clone()];
            let parts: &[String] = if sequence.is_empty() { &own } else { sequence };
            for part in parts {
                let Some((codepoint, _)) = self.runes.get(part) else {
                    return Err(format!("{token} names {part:?}, which names no rune"));
                };
                let Some(codepoint) = codepoint else {
                    return Err(format!(
                        "ligature rune {token} names {part}, which carries no code point"
                    ));
                };
                values.push(point(*codepoint)?);
            }
        }
        Ok(values)
    }

    /// The text a window diff's witness spells ([`crate::window_diff`]): a boundary label its boundary token's code point, any other label its base rune's letters, a ligature's components, or none for a label that spells nothing.
    pub(crate) fn witness(&self, labels: &[String]) -> Result<Option<Vec<u32>>, String> {
        let boundary = self.boundary.as_ref().map_err(Clone::clone)?;
        let mut values = Vec::new();
        for label in labels {
            if let Some(value) = boundary.get(label) {
                values.push(*value);
                continue;
            }
            let base = label.split('.').next().unwrap_or(label);
            let Some((_, sequence)) = self.runes.get(base) else {
                return Ok(None);
            };
            let own = [base.to_owned()];
            let parts: &[String] = if sequence.is_empty() { &own } else { sequence };
            for part in parts {
                let Some((Some(codepoint), _)) = self.runes.get(part) else {
                    return Ok(None);
                };
                values.push(*codepoint);
            }
        }
        values
            .into_iter()
            .map(|value| {
                u32::try_from(value)
                    .ok()
                    .filter(|value| char::from_u32(*value).is_some())
                    .ok_or_else(|| format!("{value} is not a character's code point"))
            })
            .collect::<Result<Vec<u32>, String>>()
            .map(Some)
    }

    /// A certificate's text: none for a token list left empty once a guard's marker and configuration are dropped.
    fn certificate(&self, tokens: &[String]) -> Result<Option<Vec<u32>>, String> {
        let tokens = if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
            tokens.get(2..).unwrap_or(&[])
        } else {
            tokens
        };
        if tokens.is_empty() {
            Ok(None)
        } else {
            self.spell(tokens).map(Some)
        }
    }
}

/// The spec `--spec=` names, read the first time a certificate is spelled.
struct LazySpelling<'a> {
    path: Option<&'a str>,
    loaded: Option<Spelling>,
}

impl LazySpelling<'_> {
    /// The spelling, or `None` when no spec was given.
    fn get(&mut self) -> Result<Option<&Spelling>, String> {
        let Some(path) = self.path else {
            return Ok(None);
        };
        if self.loaded.is_none() {
            let text = crate::read_input(path)?;
            let spec =
                ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{path}: {error}"))?;
            self.loaded = Some(Spelling::of(&spec));
        }
        Ok(self.loaded.as_ref())
    }
}

// ---------------------------------------------------------------- the diff

/// A diff entry's bucket, the `kinds` a corpus unit carries (`build.DIFF_BUCKETS`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Bucket {
    Added,
    Removed,
    Regrouped,
    Changed,
    ProvenanceOnly,
}

impl Bucket {
    fn name(self) -> &'static str {
        match self {
            Bucket::Added => "added",
            Bucket::Removed => "removed",
            Bucket::Regrouped => "regrouped",
            Bucket::Changed => "changed",
            Bucket::ProvenanceOnly => "provenance-only",
        }
    }
}

/// One settlement entry, as the module docstring's answer writes it.
#[derive(Debug, PartialEq, Eq)]
struct SettlementEntry<'r, 't> {
    bucket: Bucket,
    key: &'r SettlementKey<'t>,
    old: Option<&'r SettlementValue<'t>>,
    new: Option<&'r SettlementValue<'t>>,
    paired: Vec<SettlementEntry<'r, 't>>,
}

/// One join entry, as the module docstring's answer writes it.
#[derive(Debug, PartialEq, Eq)]
struct JoinEntry<'r, 't> {
    bucket: Bucket,
    key: &'r JoinKey<'t>,
    old: Option<&'r JoinValue<'t>>,
    new: Option<&'r JoinValue<'t>>,
}

/// Entries grouped by input, each group in the entries' order and the groups by where their input first appears.
fn by_input<'r, 't>(
    entries: Vec<SettlementEntry<'r, 't>>,
) -> (Vec<Vec<SettlementEntry<'r, 't>>>, HashMap<&'t str, usize>) {
    let mut groups: Vec<Vec<SettlementEntry<'r, 't>>> = Vec::new();
    let mut at: HashMap<&'t str, usize> = HashMap::default();
    for entry in entries {
        let place = *at.entry(entry.key.input).or_insert_with(|| {
            groups.push(Vec::new());
            groups.len() - 1
        });
        groups[place].push(entry);
    }
    (groups, at)
}

/// The settlement diff, as the module docstring says.
fn diff_settlement<'r, 't>(
    old: &'r [(SettlementKey<'t>, SettlementValue<'t>)],
    old_index: &HashMap<&SettlementKey<'t>, usize>,
    new: &'r [(SettlementKey<'t>, SettlementValue<'t>)],
    new_index: &HashMap<&SettlementKey<'t>, usize>,
) -> Vec<SettlementEntry<'r, 't>> {
    let mut entries = Vec::new();
    let mut removed = Vec::new();
    for (key, value) in old {
        let entry = |bucket, new| SettlementEntry {
            bucket,
            key,
            old: Some(value),
            new,
            paired: Vec::new(),
        };
        match new_index.get(key) {
            Some(&place) => {
                let theirs = &new[place].1;
                if value == theirs {
                    continue;
                }
                let bucket = if (value.outcome, value.joint) == (theirs.outcome, theirs.joint) {
                    Bucket::ProvenanceOnly
                } else {
                    Bucket::Changed
                };
                entries.push(entry(bucket, Some(theirs)));
            }
            None => removed.push(entry(Bucket::Removed, None)),
        }
    }
    let added: Vec<SettlementEntry<'r, 't>> = new
        .iter()
        .filter(|(key, _)| !old_index.contains_key(key))
        .map(|(key, value)| SettlementEntry {
            bucket: Bucket::Added,
            key,
            old: None,
            new: Some(value),
            paired: Vec::new(),
        })
        .collect();
    let (mut removed, removed_at) = by_input(removed);
    let (mut added, added_at) = by_input(added);
    let mut paired: Vec<&str> = removed_at
        .keys()
        .copied()
        .filter(|input| added_at.contains_key(input))
        .collect();
    paired.sort_unstable();
    for input in paired {
        let mut members = std::mem::take(&mut removed[removed_at[input]]);
        members.append(&mut added[added_at[input]]);
        entries.push(SettlementEntry {
            bucket: Bucket::Regrouped,
            key: members[0].key,
            old: None,
            new: None,
            paired: members,
        });
    }
    // A paired group was emptied above, so extending by every group adds exactly the groups not paired, each in its order.
    entries.extend(removed.into_iter().flatten());
    entries.extend(added.into_iter().flatten());
    entries
}

/// The join diff, as the module docstring says.
fn diff_joins<'r, 't>(
    old: &'r [(JoinKey<'t>, JoinValue<'t>)],
    old_index: &HashMap<&JoinKey<'t>, usize>,
    new: &'r [(JoinKey<'t>, JoinValue<'t>)],
    new_index: &HashMap<&JoinKey<'t>, usize>,
) -> Vec<JoinEntry<'r, 't>> {
    let mut entries = Vec::new();
    for (key, value) in old {
        match new_index.get(key) {
            Some(&place) if new[place].1 == *value => {}
            Some(&place) => entries.push(JoinEntry {
                bucket: Bucket::Changed,
                key,
                old: Some(value),
                new: Some(&new[place].1),
            }),
            None => entries.push(JoinEntry {
                bucket: Bucket::Removed,
                key,
                old: Some(value),
                new: None,
            }),
        }
    }
    for (key, value) in new {
        if !old_index.contains_key(key) {
            entries.push(JoinEntry {
                bucket: Bucket::Added,
                key,
                old: None,
                new: Some(value),
            });
        }
    }
    entries
}

// ---------------------------------------------------------------- one configuration

/// A table's text, or none for a side that does not have the table.
fn table_text(path: Option<&str>) -> Result<Option<String>, String> {
    path.map(|path| unpacked(path).and_then(|bytes| utf8(path, bytes)))
        .transpose()
}

/// One configuration's answer line, and whether it ends the answer.
fn answer(files: &ConfigFiles, spelling: &mut LazySpelling<'_>) -> Result<(Vec<u8>, bool), String> {
    let config = files.config.as_str();
    let state_line = |state: &str| {
        let mut line = Vec::new();
        line.extend_from_slice(b"{\"config\":");
        push_string(&mut line, config);
        line.extend_from_slice(b",\"state\":");
        push_string(&mut line, state);
        line.push(b'}');
        line
    };
    let has_settlement = Path::new(&files.new.settlement).is_file();
    let has_joins = Path::new(&files.new.joins).is_file();
    let old = files.old.as_ref();
    if old.is_none() && !has_settlement {
        return Ok((state_line("absent"), false));
    }
    let mut old_settlement: Option<Vec<u8>> = None;
    let mut new_settlement: Option<Vec<u8>> = None;
    let mut old_joins: Option<Vec<u8>> = None;
    let mut new_joins: Option<Vec<u8>> = None;
    if let (Some(old), true, true) = (old, has_settlement, has_joins) {
        let (left, right) = (unpacked(&old.settlement)?, unpacked(&files.new.settlement)?);
        let same = left == right;
        old_settlement = Some(left);
        new_settlement = Some(right);
        if same {
            let (left, right) = (unpacked(&old.joins)?, unpacked(&files.new.joins)?);
            if left == right {
                return Ok((state_line("same"), false));
            }
            old_joins = Some(left);
            new_joins = Some(right);
        }
    }
    let text = |bytes: Option<Vec<u8>>, path: Option<&str>| -> Result<Option<String>, String> {
        match (bytes, path) {
            (Some(bytes), Some(path)) => utf8(path, bytes).map(Some),
            (_, path) => table_text(path),
        }
    };
    let old_settlement = text(old_settlement, old.map(|old| old.settlement.as_str()))?;
    let new_settlement = text(
        new_settlement,
        has_settlement.then_some(files.new.settlement.as_str()),
    )?;
    let old_joins = text(old_joins, old.map(|old| old.joins.as_str()))?;
    let new_joins = text(new_joins, has_joins.then_some(files.new.joins.as_str()))?;

    let old_settlement_path = old.map_or("", |old| old.settlement.as_str());
    let old_joins_path = old.map_or("", |old| old.joins.as_str());
    let in_file = |path: &str| {
        let path = path.to_owned();
        move |error: String| format!("{path}: {error}")
    };
    let old_rows = match &old_settlement {
        Some(text) => read_settlement(text, config).map_err(in_file(old_settlement_path))?,
        None => Vec::new(),
    };
    let new_rows = match &new_settlement {
        Some(text) => read_settlement(text, config).map_err(in_file(&files.new.settlement))?,
        None => Vec::new(),
    };
    let old_join_rows = match &old_joins {
        Some(text) => read_joins(text, config).map_err(in_file(old_joins_path))?,
        None => Vec::new(),
    };
    let new_join_rows = match &new_joins {
        Some(text) => read_joins(text, config).map_err(in_file(&files.new.joins))?,
        None => Vec::new(),
    };
    let old_index = index_of(&old_rows).map_err(in_file(old_settlement_path))?;
    let new_index = index_of(&new_rows).map_err(in_file(&files.new.settlement))?;
    let old_join_index = index_of(&old_join_rows).map_err(in_file(old_joins_path))?;
    let new_join_index = index_of(&new_join_rows).map_err(in_file(&files.new.joins))?;
    let settlement = diff_settlement(&old_rows, &old_index, &new_rows, &new_index);
    let joins = diff_joins(
        &old_join_rows,
        &old_join_index,
        &new_join_rows,
        &new_join_index,
    );
    if settlement.is_empty() && joins.is_empty() {
        return Ok((state_line("unchanged"), false));
    }
    let spelled = if settlement.is_empty() {
        None
    } else {
        match spelling.get()? {
            Some(spelling) => Some(spelling),
            None => return Ok((state_line("unspelled"), true)),
        }
    };

    let old_certificates = match old {
        Some(old) => {
            let path = old.certificates.as_str();
            let certificates = read_certificates(&utf8(path, unpacked(path)?)?)
                .map_err(|error| format!("{path}: {error}"))?;
            if certificates.len() != old_rows.len() {
                return Err(format!(
                    "{path} holds {} {config} certificates for {} rules; take the snapshot again",
                    certificates.len(),
                    old_rows.len()
                ));
            }
            certificates
        }
        None => Vec::new(),
    };
    let mut new_certificates: Vec<Option<Vec<u32>>> = Vec::new();
    if let Some(spelling) = spelled {
        let head = read_head(config, &files.new).map_err(|error| {
            format!("the {config} windows head does not read ({error}); run `uv run python -m engine.pipeline.run_build`")
        })?;
        if !head
            .inputs
            .iter()
            .map(String::as_str)
            .eq(new_rows.iter().map(|(key, _)| key.input))
        {
            let table = Path::new(&files.new.settlement);
            let build = table.parent().map_or_else(
                || ".".to_owned(),
                |directory| directory.display().to_string(),
            );
            return Err(if table.is_file() {
                format!(
                    "{build}'s {config} settlement table and windows head hold different rules; run `uv run python -m engine.pipeline.run_build`"
                )
            } else {
                format!(
                    "{build} holds a {config} windows head but no {config} settlement table; run `uv run python -m engine.pipeline.run_build`"
                )
            });
        }
        for (position, tokens) in head.certificates.iter().enumerate() {
            new_certificates.push(spelling.certificate(tokens).map_err(|error| {
                format!("{config}: rule {position}'s certificate {tokens:?} does not spell out ({error})")
            })?);
        }
    }

    let mut line = state_line("changed");
    line.pop();
    line.extend_from_slice(b",\"settlement\":[");
    for (position, entry) in settlement.iter().enumerate() {
        if position > 0 {
            line.push(b',');
        }
        push_settlement_entry(&mut line, entry);
    }
    line.extend_from_slice(b"],\"joins\":[");
    for (position, entry) in joins.iter().enumerate() {
        if position > 0 {
            line.push(b',');
        }
        push_join_entry(&mut line, entry);
    }
    line.extend_from_slice(b"],\"old\":[");
    for (position, ((key, _), text)) in old_rows.iter().zip(&old_certificates).enumerate() {
        if position > 0 {
            line.push(b',');
        }
        line.push(b'[');
        push_string(&mut line, key.input);
        line.push(b',');
        push_text(&mut line, text.as_deref());
        line.push(b']');
    }
    line.extend_from_slice(b"],\"new\":[");
    for (position, ((key, value), text)) in new_rows.iter().zip(&new_certificates).enumerate() {
        if position > 0 {
            line.push(b',');
        }
        line.push(b'[');
        push_string(&mut line, key.input);
        line.push(b',');
        push_string(&mut line, value.outcome);
        line.push(b',');
        push_text(&mut line, text.as_deref());
        line.push(b']');
    }
    line.extend_from_slice(b"]}");
    Ok((line, false))
}

// ---------------------------------------------------------------- writing JSON

/// `text` as a JSON string: quotation marks, backslashes and control characters escaped, everything else as its UTF-8.
fn push_string(out: &mut Vec<u8>, text: &str) {
    out.push(b'"');
    for character in text.chars() {
        match character {
            '"' => out.extend_from_slice(b"\\\""),
            '\\' => out.extend_from_slice(b"\\\\"),
            '\n' => out.extend_from_slice(b"\\n"),
            '\r' => out.extend_from_slice(b"\\r"),
            '\t' => out.extend_from_slice(b"\\t"),
            control if u32::from(control) < 0x20 => {
                out.extend_from_slice(format!("\\u{:04x}", u32::from(control)).as_bytes());
            }
            other => {
                let mut buffer = [0u8; 4];
                out.extend_from_slice(other.encode_utf8(&mut buffer).as_bytes());
            }
        }
    }
    out.push(b'"');
}

fn push_text(out: &mut Vec<u8>, text: Option<&[u32]>) {
    let Some(points) = text else {
        out.extend_from_slice(b"null");
        return;
    };
    out.push(b'[');
    for (position, point) in points.iter().enumerate() {
        if position > 0 {
            out.push(b',');
        }
        out.extend_from_slice(point.to_string().as_bytes());
    }
    out.push(b']');
}

fn push_settlement_entry(out: &mut Vec<u8>, entry: &SettlementEntry<'_, '_>) {
    out.push(b'[');
    push_string(out, entry.bucket.name());
    out.extend_from_slice(b",[");
    push_string(out, entry.key.input);
    for slot in &entry.key.slots {
        out.push(b',');
        match slot {
            None => out.extend_from_slice(b"null"),
            Some(members) => {
                out.push(b'[');
                for (position, member) in members.split(' ').enumerate() {
                    if position > 0 {
                        out.push(b',');
                    }
                    push_string(out, member);
                }
                out.push(b']');
            }
        }
    }
    out.push(b']');
    for value in [entry.old, entry.new] {
        out.push(b',');
        match value {
            None => out.extend_from_slice(b"null"),
            Some(value) => {
                out.push(b'[');
                push_string(out, value.outcome);
                out.extend_from_slice(if value.joint { b",true," } else { b",false," });
                push_string(out, value.provenance);
                out.push(b']');
            }
        }
    }
    out.extend_from_slice(b",[");
    for (position, member) in entry.paired.iter().enumerate() {
        if position > 0 {
            out.push(b',');
        }
        push_settlement_entry(out, member);
    }
    out.extend_from_slice(b"]]");
}

fn push_join_entry(out: &mut Vec<u8>, entry: &JoinEntry<'_, '_>) {
    out.push(b'[');
    push_string(out, entry.bucket.name());
    out.extend_from_slice(b",[");
    push_string(out, entry.key.left);
    out.push(b',');
    push_string(out, entry.key.right);
    out.push(b']');
    for value in [entry.old, entry.new] {
        out.push(b',');
        match value {
            None => out.extend_from_slice(b"null"),
            Some(value) => {
                out.push(b'[');
                push_string(out, value.junction);
                out.push(b',');
                out.extend_from_slice(value.extension.to_string().as_bytes());
                out.push(b']');
            }
        }
    }
    out.push(b']');
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::windows::HEAD_FORMAT;
    use sha2::Digest as _;

    const HEADER: &str = "# settlement table, config default\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n";
    const JOIN_HEADER: &str = "# join table, config default\nleft\tright\tjunction\textension\n";

    /// Tables in which ·It's outcome changes, ·May's row goes, ·Oy's arrives, ·Pea's one row splits in two, and ·Tea's stays.
    const SETTLEMENT_OLD: &str = "qsIt\tqsTea.half.ex-y5\t-\t-\t-\t-\tqsIt.sole.en-y5\t-\tglyph_data/runes/qsIt.yaml:policy.extend[0]\nqsMay\tqsPea.full.ex-y0\tqsIt\t-\t-\t-\tqsMay.loop.en-y0\t-\t\nqsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\t-\told-pointer\nqsTea\tqsOy.sole.ex-y0\t-\t-\t-\t-\tqsTea.full.en-y0\t-\t\n";
    const SETTLEMENT_NEW: &str = "qsIt\tqsTea.half.ex-y5\t-\t-\t-\t-\tqsIt.sole.en-y5.en-ext-1\t-\tglyph_data/runes/qsIt.yaml:policy.extend[0]\nqsOy\t-\t-\t-\t-\t-\tqsOy.sole\t-\t\nqsPea\tspace\t-\t-\t-\t-\tqsPea.full\t-\tnew-pointer\nqsPea\tuni200C\t-\t-\t-\t-\tqsPea.full.locked\t-\tnew-pointer\nqsTea\tqsOy.sole.ex-y0\t-\t-\t-\t-\tqsTea.full.en-y0\t-\t\n";

    fn settlement(rows: &str) -> String {
        format!("{HEADER}{rows}")
    }

    /// Each entry as its bucket, input and (old, new) outcomes, and a regrouped entry's members after it.
    fn summary(entries: &[SettlementEntry<'_, '_>]) -> Vec<String> {
        fn outcome<'t>(value: Option<&SettlementValue<'t>>) -> &'t str {
            value.map_or("-", |value| value.outcome)
        }
        let mut lines = Vec::new();
        for entry in entries {
            lines.push(format!(
                "{} {} {}>{}",
                entry.bucket.name(),
                entry.key.input,
                outcome(entry.old),
                outcome(entry.new)
            ));
            for member in &entry.paired {
                lines.push(format!("  {} {}", member.bucket.name(), member.key.input));
            }
        }
        lines
    }

    fn diff(old: &str, new: &str) -> Vec<String> {
        let (old, new) = (settlement(old), settlement(new));
        let old_rows = read_settlement(&old, "default").expect("old rows");
        let new_rows = read_settlement(&new, "default").expect("new rows");
        let old_index = index_of(&old_rows).expect("old keys");
        let new_index = index_of(&new_rows).expect("new keys");
        summary(&diff_settlement(
            &old_rows, &old_index, &new_rows, &new_index,
        ))
    }

    #[test]
    fn the_settlement_diff_buckets_pairs_and_orders_its_entries() {
        assert_eq!(
            diff(SETTLEMENT_OLD, SETTLEMENT_NEW),
            [
                "changed qsIt qsIt.sole.en-y5>qsIt.sole.en-y5.en-ext-1",
                "regrouped qsPea ->-",
                "  removed qsPea",
                "  added qsPea",
                "  added qsPea",
                "removed qsMay qsMay.loop.en-y0>-",
                "added qsOy ->qsOy.sole",
            ]
        );
        assert_eq!(diff(SETTLEMENT_OLD, SETTLEMENT_OLD), Vec::<String>::new());
    }

    /// Each of a settlement row's five slots lands in its own place in the key, the backtrack first and the four lookaheads in order, and the answer writes them in that order, so two slots transposed anywhere fail here.
    #[test]
    fn each_slot_lands_in_its_place_in_the_key_and_the_answer() {
        let text = settlement("qsPea\tb1\tl1\tl2b l2\tl3\tl4\tqsPea.full\t-\tp\n");
        let rows = read_settlement(&text, "default").expect("a row with every slot set");
        let (key, value) = &rows[0];
        assert_eq!(
            key.slots.each_ref().map(|slot| slot.as_deref()),
            [
                Some("b1"),
                Some("l1"),
                Some("l2 l2b"),
                Some("l3"),
                Some("l4")
            ]
        );
        let entry = SettlementEntry {
            bucket: Bucket::Removed,
            key,
            old: Some(value),
            new: None,
            paired: Vec::new(),
        };
        let mut out = Vec::new();
        push_settlement_entry(&mut out, &entry);
        assert_eq!(
            String::from_utf8(out).expect("UTF-8"),
            "[\"removed\",[\"qsPea\",[\"b1\"],[\"l1\"],[\"l2\",\"l2b\"],[\"l3\"],[\"l4\"]],[\"qsPea.full\",false,\"p\"],null,[]]"
        );
    }

    /// A slot is a set: listing its members in another order moves no row, and a row whose only change is its provenance is provenance-only.
    #[test]
    fn slots_compare_as_sets_and_provenance_alone_is_its_own_bucket() {
        let old = "qsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\t-\told\n";
        assert_eq!(
            diff(
                old,
                "qsPea\tuni200C space\t-\t-\t-\t-\tqsPea.full\t-\told\n"
            ),
            Vec::<String>::new()
        );
        assert_eq!(
            diff(
                old,
                "qsPea\tuni200C space\t-\t-\t-\t-\tqsPea.full\t-\tnew\n"
            ),
            ["provenance-only qsPea qsPea.full>qsPea.full"]
        );
        assert_eq!(
            diff(
                old,
                "qsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\tjoint\told\n"
            ),
            ["changed qsPea qsPea.full>qsPea.full"]
        );
    }

    /// Regrouped inputs come in byte order, and the groups not paired in the order their inputs first appear, each holding its rows in its side's order.
    #[test]
    fn regrouped_inputs_sort_and_unpaired_groups_keep_their_first_appearance() {
        let old = "qsZoo\ta\t-\t-\t-\t-\tz1\t-\t\nqsBay\ta\t-\t-\t-\t-\tb1\t-\t\nqsMay\ta\t-\t-\t-\t-\tm1\t-\t\nqsBay\tb\t-\t-\t-\t-\tb2\t-\t\nqsAh\ta\t-\t-\t-\t-\ta1\t-\t\n";
        let new = "qsAh\tc\t-\t-\t-\t-\ta2\t-\t\nqsOy\ta\t-\t-\t-\t-\to1\t-\t\nqsZoo\tc\t-\t-\t-\t-\tz2\t-\t\nqsIt\ta\t-\t-\t-\t-\ti1\t-\t\nqsOy\tb\t-\t-\t-\t-\to2\t-\t\n";
        assert_eq!(
            diff(old, new),
            [
                "regrouped qsAh ->-",
                "  removed qsAh",
                "  added qsAh",
                "regrouped qsZoo ->-",
                "  removed qsZoo",
                "  added qsZoo",
                "removed qsBay b1>-",
                "removed qsBay b2>-",
                "removed qsMay m1>-",
                "added qsOy ->o1",
                "added qsOy ->o2",
                "added qsIt ->i1",
            ]
        );
    }

    #[test]
    fn the_join_diff_keeps_the_snapshot_s_order_then_the_build_s() {
        let old = format!("{JOIN_HEADER}a\tb\tbreak\t0\nc\td\ty5\t0\ne\tf\ty0\t1\n");
        let new = format!("{JOIN_HEADER}g\th\ty0\t0\ne\tf\ty0\t1\nc\td\ty5\t-1\n");
        let old_rows = read_joins(&old, "default").expect("old rows");
        let new_rows = read_joins(&new, "default").expect("new rows");
        let old_index = index_of(&old_rows).expect("old keys");
        let new_index = index_of(&new_rows).expect("new keys");
        let entries = diff_joins(&old_rows, &old_index, &new_rows, &new_index);
        let found: Vec<(&str, &str, Option<i64>, Option<i64>)> = entries
            .iter()
            .map(|entry| {
                (
                    entry.bucket.name(),
                    entry.key.left,
                    entry.old.map(|value| value.extension),
                    entry.new.map(|value| value.extension),
                )
            })
            .collect();
        assert_eq!(
            found,
            [
                ("removed", "a", Some(0), None),
                ("changed", "c", Some(0), Some(-1)),
                ("added", "g", None, Some(0)),
            ]
        );
    }

    /// A table is read only in the form the kernel writes it: anything else is refused, naming the line.
    #[test]
    fn a_table_not_in_the_kernel_s_form_is_refused() {
        let row = "qsIt\t-\t-\t-\t-\t-\tqsIt.sole\t-\t\n";
        let unterminated = settlement(row.trim_end_matches('\n'));
        assert_eq!(
            read_settlement(&unterminated, "default")
                .expect("no final newline")
                .len(),
            1
        );
        assert!(
            read_settlement(&settlement(""), "default")
                .expect("no rows")
                .is_empty()
        );
        let cases = [
            (row.to_owned(), "line 1"),
            (
                settlement(row).replace("config default", "config ss03"),
                "line 1",
            ),
            (settlement(row).replacen("input\t", "inputs\t", 1), "line 2"),
            (settlement(&format!("{row}\n{row}")), "line 4 is blank"),
            (
                settlement(&format!("# a note\n{row}")),
                "line 3 is a comment",
            ),
            (settlement(&format!("{row}input\tx\n")), "line 4 repeats"),
            (
                settlement(&row.replace("\t-\t\n", "\tyes\t\n")),
                "joint flag",
            ),
            (settlement(&row.replacen("\t-\t-", "\t-", 1)), "8 fields"),
            (
                settlement(&row.replacen("qsIt\t-", "qsIt\ta  b", 1)),
                "empty member",
            ),
            (
                settlement(&row.replacen("qsIt\t-", "qsIt\t", 1)),
                "empty member",
            ),
            (
                settlement(&row.replacen("qsIt\t-", "qsIt\ta b a", 1)),
                "names a twice",
            ),
            (settlement(&row.replacen("qsIt\t", "\t", 1)), "empty input"),
            (settlement(row).replace('\n', "\r\n"), "carriage return"),
        ];
        for (text, expected) in cases {
            let error = read_settlement(&text, "default").expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
        let twice = settlement(&format!(
            "{row}{}",
            row.replacen("\t-\t\n", "\t-\tother\n", 1)
        ));
        let rows = read_settlement(&twice, "default").expect("the rows read");
        let error = index_of(&rows).expect_err("a key twice");
        assert!(error.contains("line 4 holds the key of line 3"), "{error}");
        let reordered =
            settlement("qsIt\ta b\t-\t-\t-\t-\tx\t-\t\nqsIt\tb a\t-\t-\t-\t-\ty\t-\t\n");
        let rows = read_settlement(&reordered, "default").expect("the rows read");
        assert!(
            index_of(&rows).is_err(),
            "one set listed in two orders is one key"
        );
        for extension in ["+1", "01", "-0", "1.0", " 1", "1_0", "", "x"] {
            let text = format!("{JOIN_HEADER}a\tb\ty0\t{extension}\n");
            assert!(read_joins(&text, "default").is_err(), "{extension:?}");
        }
        for (extension, value) in [("0", 0), ("12", 12), ("-3", -3)] {
            let text = format!("{JOIN_HEADER}a\tb\ty0\t{extension}\n");
            assert_eq!(
                read_joins(&text, "default").expect(extension)[0]
                    .1
                    .extension,
                value
            );
        }
        let repeated = format!("{JOIN_HEADER}left\tx\ty\t0\n");
        let error = read_joins(&repeated, "default").expect_err("a column line");
        assert!(error.contains("repeats"), "{error}");
    }

    #[test]
    fn a_certificates_file_holds_one_record_a_rule_in_rule_order() {
        let text = "{\"rule\":0,\"text\":[58998,32],\"under\":null}\n{\"rule\":1,\"text\":null,\"under\":\"ss03\"}\n";
        assert_eq!(
            read_certificates(text).expect("two rules"),
            [Some(vec![58998, 32]), None]
        );
        assert!(read_certificates("").expect("no rule").is_empty());
        for (line, expected) in [
            ("{\"rule\":1,\"text\":null,\"under\":null}", "not rule 0"),
            ("{\"rule\":0,\"text\":null}", "has no \"under\""),
            (
                "{\"rule\":0,\"text\":null,\"under\":null,\"extra\":1}",
                "not one of its fields",
            ),
            (
                "{\"rule\":0,\"text\":[-1],\"under\":null}",
                "not a code point",
            ),
            (
                "{\"rule\":0,\"text\":[1114112],\"under\":null}",
                "not a code point",
            ),
            ("{\"rule\":0,\"text\":\"ab\",\"under\":null}", "not a list"),
            ("{\"rule\":0,\"text\":null,\"under\":3}", "not a string"),
            ("", "not JSON"),
        ] {
            let error = read_certificates(&format!("{line}\n")).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
    }

    /// A spec dump with the boundary tokens the script registry declares, two letters, a ligature of them, a ligature naming a letter with no code point, and that letter.
    fn spec_dump() -> String {
        let rune = |name: &str, codepoint: &str, sequence: &str| {
            format!(
                "\"{name}\":{{\"name\":\"{name}\",\"codepoint\":{codepoint},\"sequence\":{sequence},\"ductus\":{{}},\"notes\":null,\"mono\":null,\"stances\":{{\"bare\":{{\"name\":\"bare\",\"motion\":\"flat\",\"traits\":[],\"bitmap\":{{\"rows\":[],\"y_offset\":0}},\"bitmaps\":{{}},\"surface\":{{\"entries\":{{}},\"exits\":{{}},\"pairings\":{{\"never\":[],\"only\":null}},\"cells\":[],\"unlocks\":[],\"require\":[]}}}}}},\"policy\":{{\"order\":[],\"refuse\":[],\"prefer\":[],\"extend\":[],\"contract\":[],\"resolve\":[],\"groups\":{{}}}}}}"
            )
        };
        let runes = [
            rune("qsAh", "58998", "null"),
            rune("qsBay", "58999", "null"),
            rune("qsBay_qsAh", "null", "[\"qsBay\",\"qsAh\"]"),
            rune("qsBay_qsNone", "null", "[\"qsBay\",\"qsNone\"]"),
            rune("qsNone", "null", "null"),
        ]
        .join(",");
        format!(
            "{{\"format\":\"ams-spec/1\",\"runes\":{{{runes}}},\"registry\":{{\"heights\":{{}},\"boundary_tokens\":{{\"space\":{{\"codepoint\":32,\"splits_runs\":true}},\"zwnj\":{{\"codepoint\":8204,\"splits_runs\":true}},\"namer-dot\":{{\"codepoint\":183,\"splits_runs\":false}}}},\"features\":{{}},\"interactions\":[],\"predicate_classes\":{{}},\"families\":{{}}}}}}"
        )
    }

    fn tokens(line: &[&str]) -> Vec<String> {
        line.iter().map(|token| (*token).to_owned()).collect()
    }

    /// A certificate's spelling: a boundary label is its token's code point, a ligature its components', a guard's marker and configuration are dropped, and a list left empty spells nothing.
    #[test]
    fn a_certificate_spells_as_snapshot_certificate_text_spells_it() {
        let spec = ams_kernel::parse::parse_spec(&spec_dump()).expect("the test dump parses");
        let spelling = Spelling::of(&spec);
        assert_eq!(
            spelling.certificate(&tokens(&[
                "space",
                "qsBay_qsAh",
                "uni200C",
                "qsAh",
                "periodcentered"
            ])),
            Ok(Some(vec![32, 58999, 58998, 8204, 58998, 183]))
        );
        assert_eq!(
            spelling.certificate(&tokens(&["#guard", "ss03", "qsBay"])),
            Ok(Some(vec![58999]))
        );
        assert_eq!(spelling.certificate(&tokens(&["#guard", "ss03"])), Ok(None));
        assert_eq!(spelling.certificate(&tokens(&["#guard"])), Ok(None));
        assert_eq!(spelling.certificate(&[]), Ok(None));
        for (line, expected) in [
            (&["qsNowhere"][..], "names no rune"),
            (&["qsNone"], "carries no code point"),
            (&["qsBay_qsNone"], "carries no code point"),
            (&["#EDGE"], "names no rune"),
        ] {
            let error = spelling.certificate(&tokens(line)).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
    }

    /// This test's own scratch directory under `target/`, cleared first.
    fn scratch(name: &str) -> std::path::PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/table-diff")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
        directory
    }

    fn write(path: &Path, bytes: &[u8]) -> String {
        std::fs::write(path, bytes).expect("the scratch directory takes a file");
        path.to_str().expect("a scratch path is Unicode").to_owned()
    }

    /// A build's windows head and head file for `config`, stamped `inputs`, whose head line holds `line`'s keys after `config` and `inputs`, as `run_build` and `row_delta` write them.
    fn head(directory: &Path, config: &str, inputs: &str, line: &str) -> (String, String) {
        let packed = gzip::pack(
            format!("{WINDOWS_MARKER}{{\"config\":\"{config}\",\"inputs\":\"{inputs}\",{line}}}\n")
                .as_bytes(),
        );
        let name = format!("windows-{config}.head.json.gz");
        let digest: String = sha2::Sha256::digest(&packed)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let output = format!("windows-{config}.tsv.gz");
        let document = format!(
            "{{\"format\":\"{HEAD_FORMAT}\",\"output\":\"{output}\",\"generation\":2,\"content\":5,\"stamps\":{{\"inputs\":\"{inputs}\",\"table_digest\":\"d\",\"head_file\":{{\"name\":\"{name}\",\"size\":{},\"sha256\":\"{digest}\"}}}},\"base\":{{\"name\":\"{output}.2.base\",\"size\":1,\"sha256\":\"s\",\"rows\":1,\"rows_bytes\":1}},\"segments\":[{{\"name\":\"{output}.2.1.delta\",\"size\":1,\"sha256\":\"s\",\"rows\":1,\"rows_bytes\":1}}],\"merge\":\"key\"}}",
            packed.len()
        );
        (
            write(
                &directory.join(format!("{output}.head")),
                document.as_bytes(),
            ),
            write(&directory.join(name), &packed),
        )
    }

    const HEAD_LINE: &str = "\"identity_guard_rules\":0,\"cited_provenance\":[],\"cells\":[],\"deep_classes\":[],\"rules\":[[\"qsAh\",null,[\"qsBay\"],null,null,null,\"qsAh.x\",[\"p\"],false],[\"qsBay\",null,null,null,null,null,\"qsBay.x\",[],true]],\"certificates\":[[\"qsAh\",\"qsBay\"],[\"#guard\",\"ss03\"]]";

    fn new_files(head: String, head_file: String) -> NewFiles {
        NewFiles {
            settlement: String::new(),
            joins: String::new(),
            head,
            head_file,
        }
    }

    /// A head and head file as a build writes them read back to their rules' inputs and certificates; every way the pair can be another build's, or not the segment format's, is refused.
    #[test]
    fn a_head_is_read_only_as_the_build_committed_it() {
        let directory = scratch("head");
        let (head_path, head_file) = head(&directory, "default", "stamp", HEAD_LINE);
        let read = read_head("default", &new_files(head_path.clone(), head_file.clone()))
            .expect("a committed head");
        assert_eq!(read.inputs, ["qsAh", "qsBay"]);
        assert_eq!(
            read.certificates,
            [tokens(&["qsAh", "qsBay"]), tokens(&["#guard", "ss03"])]
        );
        assert!(
            read_head("ss03", &new_files(head_path.clone(), head_file.clone()))
                .expect_err("another configuration's line")
                .contains("not ss03's")
        );
        let document = std::fs::read_to_string(&head_path).expect("the head");
        let edits = [
            ("\"generation\":2", "\"generation\":\"2\"", "generation"),
            ("\"merge\":\"key\"", "\"merge\":\"rows\"", "merges"),
            (".2.base", ".3.base", "not named"),
            (".2.1.delta", ".2.2.delta", "not named"),
            (
                "\"rows_bytes\":1}],",
                "\"rows_bytes\":1,\"extra\":1}],",
                "not one of its fields",
            ),
            ("\"inputs\":\"stamp\"", "\"inputs\":\"other\"", "stamped"),
            ("\"size\":", "\"size\":1", "never committed"),
            (
                "windows-default.head.json.gz",
                "windows-ss03.head.json.gz",
                "names no head file",
            ),
            (
                "\"output\":\"windows-default.tsv.gz\"",
                "\"output\":\"windows-default.tsv\"",
                "output",
            ),
        ];
        for (from, to, expected) in edits {
            let edited = directory.join("edited");
            std::fs::create_dir_all(&edited).expect("a directory");
            let path = write(
                &edited.join("windows-default.tsv.gz.head"),
                document.replacen(from, to, 1).as_bytes(),
            );
            let error =
                read_head("default", &new_files(path, head_file.clone())).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
        let lines = [
            (HEAD_LINE.replace("\"cells\":[],", ""), "no \"cells\""),
            (
                HEAD_LINE.replace(",[\"#guard\",\"ss03\"]", ""),
                "1 certificates for 2 rules",
            ),
            (
                HEAD_LINE.replace("\"qsAh.x\",[\"p\"],false", "\"qsAh.x\",[\"p\"]"),
                "nine fields",
            ),
            (
                HEAD_LINE.replace("\"qsAh.x\",[\"p\"],false", "\"qsAh.x\",[\"p\"],false,0"),
                "nine fields",
            ),
            (
                HEAD_LINE.replace("[\"p\"],false", "\"p\",false"),
                "expected a sequence",
            ),
            (
                HEAD_LINE.replace("null,[\"qsBay\"]", "null,\"qsBay\""),
                "expected a sequence",
            ),
            (
                HEAD_LINE.replace("[\"qsAh\",\"qsBay\"]", "[\"qsAh\",3]"),
                "expected a string",
            ),
            (
                HEAD_LINE.replace("\"cells\":[]", "\"cells\":[],\"cells\":[]"),
                "holds \"cells\" twice",
            ),
            (
                format!("{HEAD_LINE}}} {{\"after\":1"),
                "trailing characters",
            ),
        ];
        for (line, expected) in lines {
            let edited = scratch("head-line");
            let (path, file) = head(&edited, "default", "stamp", &line);
            let error = read_head("default", &new_files(path, file)).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
    }

    /// One configuration's answer through every state: a configuration neither side has, one whose tables are the same bytes, one whose rows are the same with a slot's members listed in another order, one whose joins alone changed, and one whose settlement changed, which needs the spec and stops the answer without it.
    #[test]
    fn a_configuration_is_answered_in_the_state_its_files_put_it_in() {
        let directory = scratch("answer");
        let old_dir = directory.join("old");
        let new_dir = directory.join("new");
        std::fs::create_dir_all(&old_dir).expect("old");
        std::fs::create_dir_all(&new_dir).expect("new");
        let rows =
            "qsAh\t-\tqsBay\t-\t-\t-\tqsAh.x\t-\tp\nqsBay\ta b\t-\t-\t-\t-\tqsBay.x\tjoint\t\n";
        let joins = "qsAh.x\tqsBay.x\ty5\t0\n";
        let files = |name: &str,
                     old_rows: &str,
                     old_joins: &str,
                     new_rows: &str,
                     new_joins: &str| {
            let old = OldFiles {
                settlement: write(&old_dir.join(format!("{name}-s.tsv.gz")), &gzip::pack(settlement(old_rows).as_bytes())),
                joins: write(&old_dir.join(format!("{name}-j.tsv.gz")), &gzip::pack(format!("{JOIN_HEADER}{old_joins}").as_bytes())),
                certificates: write(
                    &old_dir.join(format!("{name}-c.ndjson.gz")),
                    &gzip::pack(b"{\"rule\":0,\"text\":[58998,58999],\"under\":null}\n{\"rule\":1,\"text\":null,\"under\":\"ss03\"}\n"),
                ),
            };
            let (head_path, head_file) = head(&new_dir, "default", "stamp", HEAD_LINE);
            ConfigFiles {
                config: "default".to_owned(),
                old: Some(old),
                new: NewFiles {
                    settlement: write(
                        &new_dir.join(format!("{name}-s.tsv")),
                        settlement(new_rows).as_bytes(),
                    ),
                    joins: write(
                        &new_dir.join(format!("{name}-j.tsv")),
                        format!("{JOIN_HEADER}{new_joins}").as_bytes(),
                    ),
                    head: head_path,
                    head_file,
                },
            }
        };
        let spec = write(&directory.join("spec.json"), spec_dump().as_bytes());
        let mut with_spec = LazySpelling {
            path: Some(&spec),
            loaded: None,
        };
        let mut without = LazySpelling {
            path: None,
            loaded: None,
        };
        let line = |files: &ConfigFiles, spelling: &mut LazySpelling<'_>| {
            let (line, stop) = answer(files, spelling).expect("an answer");
            (String::from_utf8(line).expect("UTF-8"), stop)
        };
        let same = files("same", rows, joins, rows, joins);
        assert_eq!(
            line(&same, &mut without),
            (
                "{\"config\":\"default\",\"state\":\"same\"}".to_owned(),
                false
            )
        );
        let mut absent = files("absent", rows, joins, rows, joins);
        absent.old = None;
        absent.new.settlement = directory
            .join("nowhere.tsv")
            .to_str()
            .expect("Unicode")
            .to_owned();
        assert_eq!(
            line(&absent, &mut without).0,
            "{\"config\":\"default\",\"state\":\"absent\"}"
        );
        let reordered = files("reordered", rows, joins, &rows.replace("a b", "b a"), joins);
        assert_eq!(
            line(&reordered, &mut without).0,
            "{\"config\":\"default\",\"state\":\"unchanged\"}"
        );
        let joins_only = files("joins", rows, joins, rows, &joins.replace("\t0\n", "\t1\n"));
        assert_eq!(
            line(&joins_only, &mut without),
            (
                "{\"config\":\"default\",\"state\":\"changed\",\"settlement\":[],\"joins\":[[\"changed\",[\"qsAh.x\",\"qsBay.x\"],[\"y5\",0],[\"y5\",1]]],\"old\":[[\"qsAh\",[58998,58999]],[\"qsBay\",null]],\"new\":[]}".to_owned(),
                false
            )
        );
        let moved = files("moved", rows, joins, &rows.replace("\tp\n", "\tq\n"), joins);
        assert_eq!(
            line(&moved, &mut without),
            (
                "{\"config\":\"default\",\"state\":\"unspelled\"}".to_owned(),
                true
            )
        );
        assert_eq!(
            line(&moved, &mut with_spec),
            (
                "{\"config\":\"default\",\"state\":\"changed\",\"settlement\":[[\"provenance-only\",[\"qsAh\",null,[\"qsBay\"],null,null,null],[\"qsAh.x\",false,\"p\"],[\"qsAh.x\",false,\"q\"],[]]],\"joins\":[],\"old\":[[\"qsAh\",[58998,58999]],[\"qsBay\",null]],\"new\":[[\"qsAh\",\"qsAh.x\",[58998,58999]],[\"qsBay\",\"qsBay.x\",null]]}".to_owned(),
                false
            )
        );
        let renamed = files(
            "renamed",
            rows,
            joins,
            &rows.replace("qsBay\ta b", "qsOy\ta b"),
            joins,
        );
        let error = answer(&renamed, &mut with_spec).expect_err("other rules than the head's");
        assert!(error.contains("hold different rules"), "{error}");
        let short = files(
            "short",
            &rows[..rows.find('\n').expect("two rows") + 1],
            joins,
            rows,
            joins,
        );
        let error = answer(&short, &mut with_spec).expect_err("two certificates for one rule");
        assert!(
            error.contains("2 default certificates for 1 rules"),
            "{error}"
        );
    }

    /// Each check that ties a head to its head file and to its build's table refuses on its own, the others passing: the head file's bytes changed after the head recorded them, its size recorded wrong, its SHA-256 recorded wrong, the head line stamped other than the head, and the head's rules not the table's.
    #[test]
    fn each_head_check_refuses_on_its_own() {
        let directory = scratch("head-checks");
        let (head_path, head_file) = head(&directory, "default", "stamp", HEAD_LINE);
        let read = |head_path: &str| {
            read_head(
                "default",
                &new_files(head_path.to_owned(), head_file.clone()),
            )
        };
        read(&head_path).expect("the committed head");
        let packed = std::fs::read(&head_file).expect("the head file");
        let mut tampered = packed.clone();
        let last = tampered.len() - 1;
        tampered[last] ^= 1;
        std::fs::write(&head_file, &tampered).expect("a tampered head file");
        let error = read(&head_path).expect_err("tampered bytes");
        assert!(error.contains("never committed"), "{error}");
        std::fs::write(&head_file, &packed).expect("the head file again");
        read(&head_path).expect("the committed head again");

        let digest: String = sha2::Sha256::digest(&packed)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let recorded = format!("\"size\":{},\"sha256\":\"{digest}\"", packed.len());
        let document = std::fs::read_to_string(&head_path).expect("the head");
        assert!(document.contains(&recorded));
        let edited = directory.join("edited");
        std::fs::create_dir_all(&edited).expect("a directory");
        for (to, expected) in [
            (
                format!("\"size\":{},\"sha256\":\"{digest}\"", packed.len() + 1),
                "never committed",
            ),
            (
                format!(
                    "\"size\":{},\"sha256\":\"{}\"",
                    packed.len(),
                    "0".repeat(64)
                ),
                "never committed",
            ),
        ] {
            let path = write(
                &edited.join("windows-default.tsv.gz.head"),
                document.replacen(&recorded, &to, 1).as_bytes(),
            );
            let error = read(&path).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
        let stamped = scratch("head-checks-stamp");
        let (path, file) = head(&stamped, "default", "other", HEAD_LINE);
        let document = std::fs::read_to_string(&path).expect("the head");
        write(
            Path::new(&path),
            document
                .replacen("\"inputs\":\"other\"", "\"inputs\":\"stamp\"", 1)
                .as_bytes(),
        );
        let error = read_head("default", &new_files(path, file)).expect_err("another stamp");
        assert!(
            error.contains("is stamped \"other\" where its head records \"stamp\""),
            "{error}"
        );

        let spec = write(&directory.join("spec.json"), spec_dump().as_bytes());
        let mut spelling = LazySpelling {
            path: Some(&spec),
            loaded: None,
        };
        let files = |rows: &str| ConfigFiles {
            config: "default".to_owned(),
            old: None,
            new: NewFiles {
                settlement: write(
                    &directory.join("settlement-default.tsv"),
                    settlement(rows).as_bytes(),
                ),
                joins: directory
                    .join("no-joins.tsv")
                    .to_str()
                    .expect("Unicode")
                    .to_owned(),
                head: head_path.clone(),
                head_file: head_file.clone(),
            },
        };
        let rows =
            "qsAh\t-\tqsBay\t-\t-\t-\tqsAh.x\t-\tp\nqsBay\t-\t-\t-\t-\t-\tqsBay.x\tjoint\t\n";
        let (line, _stop) = answer(&files(rows), &mut spelling).expect("the head's own rules");
        assert!(
            String::from_utf8(line)
                .expect("UTF-8")
                .contains("\"state\":\"changed\"")
        );
        for other in [
            rows.replace("qsBay\t-\t-", "qsOy\t-\t-"),
            rows.lines().next().expect("a row").to_owned() + "\n",
            format!("{rows}qsAh\t-\t-\t-\t-\t-\tqsAh.y\t-\t\n"),
        ] {
            let error =
                answer(&files(&other), &mut spelling).expect_err("other rules than the head's");
            assert!(error.contains("hold different rules"), "{error}");
        }
    }

    /// Strings are written as JSON that Python reads back as the same text.
    #[test]
    fn strings_escape_what_json_requires() {
        let mut out = Vec::new();
        push_string(&mut out, "a\"b\\c\nd\te\u{1}·\u{E650}");
        assert_eq!(
            String::from_utf8(out).expect("UTF-8"),
            "\"a\\\"b\\\\c\\nd\\te\\u0001·\u{E650}\""
        );
    }

    const ROW: &str = "qsPea\tspace uni200C\t-\t-\t-\t-\tqsPea.full\t-\tp\n";
    const JOIN: &str = "qsPea.full\tqsTea.full\ty5\t0\n";

    /// One configuration's request entry over the rows given, each side's files written under `directory`: the snapshot's gzipped, with one certificate a rule, and the build's plain. The build's windows head is named but not written, so only a configuration whose settlement rows changed reaches it.
    fn config_entry(
        directory: &Path,
        config: &str,
        old: Option<(&str, &str)>,
        new: (&str, &str),
    ) -> String {
        let settlement =
            |rows: &str| format!("{SETTLEMENT_COMMENT}{config}\n{SETTLEMENT_COLUMNS}\n{rows}");
        let joins = |rows: &str| format!("{JOIN_COMMENT}{config}\n{JOIN_COLUMNS}\n{rows}");
        let old_entry = old.map_or("null".to_owned(), |(rows, join_rows)| {
            let certificates: String = (0..rows.lines().count())
                .map(|rule| format!("{{\"rule\":{rule},\"text\":[58960],\"under\":null}}\n"))
                .collect();
            format!(
                "{{\"settlement\":{:?},\"joins\":{:?},\"certificates\":{:?}}}",
                write(
                    &directory.join(format!("settlement-{config}.tsv.gz")),
                    &gzip::pack(settlement(rows).as_bytes())
                ),
                write(
                    &directory.join(format!("joins-{config}.tsv.gz")),
                    &gzip::pack(joins(join_rows).as_bytes())
                ),
                write(
                    &directory.join(format!("certificates-{config}.ndjson.gz")),
                    &gzip::pack(certificates.as_bytes())
                ),
            )
        });
        let build = directory.join("build");
        std::fs::create_dir_all(&build).expect("a build directory");
        let new_entry = format!(
            "{{\"settlement\":{:?},\"joins\":{:?},\"head\":{:?},\"head_file\":{:?}}}",
            write(
                &build.join(format!("settlement-{config}.tsv")),
                settlement(new.0).as_bytes()
            ),
            write(
                &build.join(format!("joins-{config}.tsv")),
                joins(new.1).as_bytes()
            ),
            build
                .join(crate::windows::head_name(config))
                .to_str()
                .expect("Unicode"),
            build
                .join(crate::windows::head_file_name(config))
                .to_str()
                .expect("Unicode"),
        );
        format!("{{\"config\":{config:?},\"old\":{old_entry},\"new\":{new_entry}}}")
    }

    fn request(entries: &[String]) -> String {
        format!(
            "{{\"format\":\"{REQUEST_FORMAT}\",\"configs\":[{}]}}",
            entries.join(",")
        )
    }

    /// The lines [`answer_lines`] gives for `request` with the spec dump at `spec`, and its failure, if any.
    fn answered(request: &str, spec: Option<&str>) -> (Vec<String>, Option<String>) {
        let mut lines = Vec::new();
        let ended = answer_lines(request, spec, |line| {
            lines.push(String::from_utf8(line.to_vec()).expect("a UTF-8 line"));
            Ok(true)
        });
        (lines, ended.err())
    }

    /// Four configurations: one whose joins alone changed, one whose tables are the same bytes, one neither side has, and one whose rows are the same with a slot's members listed in another order, each answered in its own line.
    #[test]
    fn a_request_is_answered_a_line_a_configuration() {
        let directory = scratch("clean");
        let entries = [
            config_entry(
                &directory,
                "default",
                Some((ROW, JOIN)),
                (ROW, &JOIN.replace("\t0\n", "\t-1\n")),
            ),
            config_entry(&directory, "ss03", Some((ROW, JOIN)), (ROW, JOIN)),
            format!(
                "{{\"config\":\"ss04\",\"old\":null,\"new\":{{\"settlement\":{:?},\"joins\":\"j\",\"head\":\"h\",\"head_file\":\"f\"}}}}",
                directory.join("nowhere.tsv").to_str().expect("Unicode")
            ),
            config_entry(
                &directory,
                "ss05",
                Some((ROW, JOIN)),
                (&ROW.replace("space uni200C", "uni200C space"), JOIN),
            ),
        ];
        assert_eq!(
            answered(&request(&entries), None),
            (
                vec![
                    "{\"config\":\"default\",\"state\":\"changed\",\"settlement\":[],\"joins\":[[\"changed\",[\"qsPea.full\",\"qsTea.full\"],[\"y5\",0],[\"y5\",-1]]],\"old\":[[\"qsPea\",[58960]]],\"new\":[]}".to_owned(),
                    "{\"config\":\"ss03\",\"state\":\"same\"}".to_owned(),
                    "{\"config\":\"ss04\",\"state\":\"absent\"}".to_owned(),
                    "{\"config\":\"ss05\",\"state\":\"unchanged\"}".to_owned(),
                ],
                None
            )
        );
    }

    /// Without a spec, the answer stops at the first configuration whose build certificates it would spell, and answers none after it; with a spec that does not read, that configuration is refused.
    #[test]
    fn without_a_spec_the_answer_stops_at_the_first_configuration_to_spell() {
        let directory = scratch("unspelled");
        let entries = [
            config_entry(&directory, "default", Some((ROW, JOIN)), (ROW, JOIN)),
            config_entry(
                &directory,
                "ss03",
                Some((ROW, JOIN)),
                (&ROW.replace("\tp\n", "\tq\n"), JOIN),
            ),
            config_entry(
                &directory,
                "ss05",
                Some((ROW, JOIN)),
                (ROW, &JOIN.replace("y5", "y0")),
            ),
        ];
        assert_eq!(
            answered(&request(&entries), None),
            (
                vec![
                    "{\"config\":\"default\",\"state\":\"same\"}".to_owned(),
                    "{\"config\":\"ss03\",\"state\":\"unspelled\"}".to_owned(),
                ],
                None
            )
        );
        let (lines, error) = answered(&request(&entries), Some("/nonexistent/spec.json"));
        assert_eq!(lines, ["{\"config\":\"default\",\"state\":\"same\"}"]);
        assert!(error.is_some(), "a spec that does not read is a refusal");
    }

    /// A spec is read only to spell a certificate: given one that cannot be read, an answer that spells none, here a change to the joins alone, is answered as it is without one.
    #[test]
    fn a_spec_no_certificate_needs_is_never_read() {
        let directory = scratch("spec-unread");
        let entries = [config_entry(
            &directory,
            "default",
            Some((ROW, JOIN)),
            (ROW, &JOIN.replace("y5", "y0")),
        )];
        let without = answered(&request(&entries), None);
        let with = answered(&request(&entries), Some("/nonexistent/spec.json"));
        assert_eq!(with, without);
        assert!(with.0[0].contains("\"state\":\"changed\"") && with.1.is_none());
    }

    /// A request, a table or a file the diff refuses ends the answer with one message naming what is wrong, after the lines of the configurations before it.
    #[test]
    fn a_refused_input_ends_the_answer_after_the_lines_before_it() {
        let directory = scratch("refused");
        let good = config_entry(&directory, "default", Some((ROW, JOIN)), (ROW, JOIN));
        let flagged = config_entry(
            &directory,
            "ss03",
            Some((ROW, JOIN)),
            (&ROW.replace("\t-\tp\n", "\tyes\tp\n"), JOIN),
        );
        let missing = config_entry(
            &directory,
            "ss05",
            Some((ROW, JOIN)),
            (ROW, &JOIN.replace("y5", "y0")),
        )
        .replace("certificates-ss05", "certificates-gone");
        let cases: [(String, &str); 5] = [
            ("{".to_owned(), "not an ams-table-diff-request/1 request"),
            (
                "{\"format\":\"ams-table-diff-request/2\",\"configs\":[]}".to_owned(),
                "its format is",
            ),
            (request(&[good.clone(), good.clone()]), "a second time"),
            (
                request(&[good.clone(), flagged]),
                "the joint flag is \"yes\"",
            ),
            (request(&[missing]), "certificates-gone.ndjson.gz"),
        ];
        for (text, expected) in cases {
            let (_lines, error) = answered(&text, None);
            let error = error.expect(expected);
            assert!(
                error.contains(expected) && !error.contains('\n'),
                "{expected}: {error}"
            );
        }
        let build = directory.join("build");
        let missing_tables = format!(
            "{{\"config\":\"ss07\",\"old\":{{\"settlement\":\"/nonexistent/s.tsv.gz\",\"joins\":\"/nonexistent/j.tsv.gz\",\"certificates\":\"/nonexistent/c.ndjson.gz\"}},\"new\":{{\"settlement\":{:?},\"joins\":{:?},\"head\":\"h\",\"head_file\":\"f\"}}}}",
            write(
                &build.join("settlement-ss07.tsv"),
                format!("{SETTLEMENT_COMMENT}ss07\n{SETTLEMENT_COLUMNS}\n{ROW}").as_bytes()
            ),
            write(
                &build.join("joins-ss07.tsv"),
                format!("{JOIN_COMMENT}ss07\n{JOIN_COLUMNS}\n{JOIN}").as_bytes()
            ),
        );
        let (lines, error) = answered(&request(&[good, missing_tables]), None);
        assert_eq!(lines, ["{\"config\":\"default\",\"state\":\"same\"}"]);
        assert!(
            error.is_some(),
            "the configurations before the refusal stay answered"
        );
    }
}
