//! Accessors over a loaded YAML document: a key's value on a value that may not be a mapping, a missing or empty value read as an empty mapping or list, a name or a list of names as a list ([`as_tuple`]), and the names a mapping or a list of strings holds. The stages that run after schema validation read documents whose shapes the schema guarantees, so these return empty for a missing key.

use crate::pyvalue::{Dict, Value};

/// `value.get(key)` when `value` is a mapping, else None.
pub fn get<'a>(value: &'a Value, key: &str) -> Option<&'a Value> {
    value.as_dict().and_then(|dict| dict.get(key))
}

/// `value.get(key)` followed by more keys, each when the value so far is a mapping.
pub fn path<'a>(value: &'a Value, keys: &[&str]) -> Option<&'a Value> {
    let mut current = value;
    for key in keys {
        current = get(current, key)?;
    }
    Some(current)
}

/// `(value or {}).items()` for a value the schema makes a mapping: its string-keyed entries, or none.
pub fn items(value: Option<&Value>) -> impl Iterator<Item = (&str, &Value)> {
    value
        .and_then(Value::as_dict)
        .into_iter()
        .flat_map(Dict::str_items)
}

/// `value or ()` for a value the schema makes a list: its items, or none.
pub fn list(value: Option<&Value>) -> &[Value] {
    value.and_then(Value::as_list).unwrap_or(&[])
}

/// A string value.
pub fn text(value: Option<&Value>) -> Option<&str> {
    value.and_then(Value::as_str)
}

/// `bool(value)` for a value that may be absent.
pub fn truthy(value: Option<&Value>) -> bool {
    value.is_some_and(Value::truthy)
}

/// `key in value` for a mapping.
pub fn has(value: &Value, key: &str) -> bool {
    value.as_dict().is_some_and(|dict| dict.contains(key))
}

/// A name or a list of names as a list: nothing for None, the one string for a string, and a list's strings.
pub fn as_tuple(value: Option<&Value>) -> Vec<String> {
    match value {
        None | Some(Value::None) => Vec::new(),
        Some(Value::Str(text)) => vec![text.clone()],
        Some(Value::List(items)) => items
            .iter()
            .filter_map(|item| item.as_str().map(str::to_string))
            .collect(),
        Some(_) => Vec::new(),
    }
}

/// The string keys of a mapping, in order.
pub fn keys(value: Option<&Value>) -> Vec<String> {
    items(value).map(|(key, _)| key.to_string()).collect()
}

/// The names `set(value or ())` holds for a value of the shapes a lint may meet before the schema has vouched for it: a mapping's string keys or a list's strings, and none for anything else.
pub fn names(value: Option<&Value>) -> Vec<String> {
    match value {
        Some(Value::Dict(_)) => keys(value),
        Some(Value::List(_)) => as_tuple(value),
        _ => Vec::new(),
    }
}

/// `f"{path}.{key}" if path else key`.
pub fn join(path: &str, key: &str) -> String {
    if path.is_empty() {
        key.to_string()
    } else {
        format!("{path}.{key}")
    }
}
