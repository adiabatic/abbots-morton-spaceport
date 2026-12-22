//! What the readers of the crate's JSON documents and files share: a JSON value's kind, for a refusal ([`shape`]), an object read as exactly its fields ([`record`]), a value read as a string, a list or a count, a file's bytes, unpacked when its name ends in `.gz` ([`unpacked`]), its text as UTF-8 ([`utf8`]), and its name ([`file_name`]). The table diff ([`crate::table_diff`]), the windows output's reader ([`crate::windows`]), the snapshot ([`crate::snapshot`]), the accept's sweep ([`crate::accept_sweep`]) and the corpus build ([`crate::review_corpus`]) read with them.

use std::path::Path;

use serde_json::{Map, Value};

use crate::gzip;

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
