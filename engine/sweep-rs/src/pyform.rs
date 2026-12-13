//! The two Python text forms the review corpus's files and unit identities are written in ([`crate::review_corpus`] writes the corpus), so a unit's identity, which its id is made from (`unit_ids.unit_id_for`), hashes the same text on every corpus its content appears on, and a manifest `build.refresh_assets` rewrites keeps the form it was written in; the snapshot's record and certificates ([`crate::snapshot`]) and the accept sweep's record ([`crate::accept_sweep`]) are written in them too.
//!
//! [`Json`] is a JSON document as `json.dumps` writes one with its default `ensure_ascii`: [`Json::compact`] with `separators=(",", ":")`, as a unit's identity is hashed ([`crate::review_fragment::unit_identity`]), and [`Json::indented`] with `indent=1`, as the corpus's shards and manifest are written, and as `build._write_json` writes the manifest when `refresh_assets` rewrites it, where an item separator is `,` and a key separator `: `, each nested item on a line of its own indented one space a level, and an empty list or mapping `[]` or `{}`. A mapping keeps its keys in the order they are given, as a Python `dict` keeps its insertion order. Strings are escaped as [`ams_kernel::emit::json_string`] escapes them, which is `json.dumps`'s escaping. The one float a document here holds is a time rounded to a tenth ([`Json::Tenths`], the accept sweep's record's `cost`), which `json.dumps` writes as Python's `repr` writes `round(x, 1)`: its whole part, a point and its tenths digit.
//!
//! [`Py`] is a value of the few Python types the corpus hashes the `repr` of (`None`, `int`, `str` and `tuple`), and [`Py::repr`] writes that `repr`: a string as [`crate::pystr::repr`] quotes it, which is Python's quoting for every character up to U+00FF, so a string holding a character past it is refused rather than written in a form Python might not write, an integer in decimal, and a tuple in parentheses with `, ` between its items and a trailing comma after a lone item. [`Py`]'s order is Python's where Python orders the two values: integers by value, strings by code point, tuples item by item with a shorter prefix first. Python refuses to order `None` against anything but itself and a value of one type against another; this places `None` first and then integers, strings and tuples, an order no reading here depends on, since none of them compares such a pair.

use std::cmp::Ordering;
use std::fmt::Write as _;

use ams_kernel::emit::json_string;
use sha2::Digest as _;

/// A JSON document, written as `json.dumps` writes it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Json {
    Null,
    Bool(bool),
    Int(i64),
    /// A non-negative float rounded to one decimal place, held as its count of tenths.
    Tenths(u64),
    Str(String),
    List(Vec<Json>),
    Map(Vec<(String, Json)>),
}

impl Json {
    pub fn str(text: impl Into<String>) -> Self {
        Self::Str(text.into())
    }

    /// A string, or `null` for none.
    pub fn opt_str(text: Option<impl Into<String>>) -> Self {
        text.map_or(Self::Null, |text| Self::Str(text.into()))
    }

    pub fn strs<S: AsRef<str>>(items: &[S]) -> Self {
        Self::List(items.iter().map(|item| Self::str(item.as_ref())).collect())
    }

    pub fn int(value: usize) -> Self {
        Self::Int(i64::try_from(value).expect("a count fits an i64"))
    }

    /// `json.dumps(self, separators=(",", ":"))`.
    pub fn compact(&self) -> String {
        let mut out = String::new();
        self.write_compact(&mut out);
        out
    }

    fn write_compact(&self, out: &mut String) {
        match self {
            Self::List(items) => {
                out.push('[');
                for (at, item) in items.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    item.write_compact(out);
                }
                out.push(']');
            }
            Self::Map(items) => {
                out.push('{');
                for (at, (key, value)) in items.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    out.push_str(&json_string(key));
                    out.push(':');
                    value.write_compact(out);
                }
                out.push('}');
            }
            scalar => scalar.write_scalar(out),
        }
    }

    fn write_scalar(&self, out: &mut String) {
        match self {
            Self::Null => out.push_str("null"),
            Self::Bool(true) => out.push_str("true"),
            Self::Bool(false) => out.push_str("false"),
            Self::Int(value) => {
                let _ = write!(out, "{value}");
            }
            Self::Tenths(tenths) => {
                let _ = write!(out, "{}.{}", tenths / 10, tenths % 10);
            }
            Self::Str(text) => out.push_str(&json_string(text)),
            Self::List(_) | Self::Map(_) => unreachable!("a container is not a scalar"),
        }
    }

    /// `json.dumps(self, indent=1)`, written at nesting `level`, which is 0 for a whole document.
    pub fn indented(&self, out: &mut String, level: usize) {
        match self {
            Self::List(items) if items.is_empty() => out.push_str("[]"),
            Self::Map(items) if items.is_empty() => out.push_str("{}"),
            Self::List(items) => {
                out.push('[');
                for (at, item) in items.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    newline(out, level + 1);
                    item.indented(out, level + 1);
                }
                newline(out, level);
                out.push(']');
            }
            Self::Map(items) => {
                out.push('{');
                for (at, (key, value)) in items.iter().enumerate() {
                    if at > 0 {
                        out.push(',');
                    }
                    newline(out, level + 1);
                    out.push_str(&json_string(key));
                    out.push_str(": ");
                    value.indented(out, level + 1);
                }
                newline(out, level);
                out.push('}');
            }
            scalar => scalar.write_scalar(out),
        }
    }

    /// A Python value as `json.dumps` writes it: `None` as `null` and a tuple as a list.
    pub fn from_py(value: &Py) -> Self {
        match value {
            Py::None => Self::Null,
            Py::Int(value) => Self::Int(*value),
            Py::Str(text) => Self::Str(text.clone()),
            Py::Tuple(items) => Self::List(items.iter().map(Self::from_py).collect()),
        }
    }

    /// A mapping's value under `key`, or none when it lacks the key or is not a mapping.
    pub fn get(&self, key: &str) -> Option<&Self> {
        match self {
            Self::Map(items) => items
                .iter()
                .find(|(name, _)| name == key)
                .map(|(_, value)| value),
            _ => None,
        }
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Self::Str(text) => Some(text),
            _ => None,
        }
    }

    pub fn as_int(&self) -> Option<i64> {
        match self {
            Self::Int(value) => Some(*value),
            _ => None,
        }
    }

    pub fn as_list(&self) -> Option<&[Self]> {
        match self {
            Self::List(items) => Some(items),
            _ => None,
        }
    }

    pub fn is_map(&self) -> bool {
        matches!(self, Self::Map(_))
    }
}

fn newline(out: &mut String, level: usize) {
    out.push('\n');
    for _ in 0..level {
        out.push(' ');
    }
}

/// A Python value whose `repr` is hashed or sorted on.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Py {
    None,
    Int(i64),
    Str(String),
    Tuple(Vec<Py>),
}

impl Py {
    pub fn str(text: impl Into<String>) -> Self {
        Self::Str(text.into())
    }

    pub fn pair(first: Py, second: Py) -> Self {
        Self::Tuple(vec![first, second])
    }

    /// `repr(self)`, refusing a string that holds a character past U+00FF, where [`crate::pystr::repr`] stops being Python's.
    pub fn repr(&self) -> Result<String, String> {
        let mut out = String::new();
        self.write_repr(&mut out)?;
        Ok(out)
    }

    fn write_repr(&self, out: &mut String) -> Result<(), String> {
        match self {
            Self::None => out.push_str("None"),
            Self::Int(value) => {
                let _ = write!(out, "{value}");
            }
            Self::Str(text) => {
                if let Some(past) = text.chars().find(|&ch| u32::from(ch) > 0xFF) {
                    return Err(format!(
                        "{text:?} holds U+{:04X}, past U+00FF, whose Python `repr` the review corpus does not reproduce",
                        u32::from(past)
                    ));
                }
                out.push_str(&crate::pystr::repr(text));
            }
            Self::Tuple(items) => {
                out.push('(');
                for (at, item) in items.iter().enumerate() {
                    if at > 0 {
                        out.push_str(", ");
                    }
                    item.write_repr(out)?;
                }
                if items.len() == 1 {
                    out.push(',');
                }
                out.push(')');
            }
        }
        Ok(())
    }

    fn rank(&self) -> u8 {
        match self {
            Self::None => 0,
            Self::Int(_) => 1,
            Self::Str(_) => 2,
            Self::Tuple(_) => 3,
        }
    }
}

impl PartialOrd for Py {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Py {
    fn cmp(&self, other: &Self) -> Ordering {
        match (self, other) {
            (Self::Int(left), Self::Int(right)) => left.cmp(right),
            (Self::Str(left), Self::Str(right)) => left.cmp(right),
            (Self::Tuple(left), Self::Tuple(right)) => left.cmp(right),
            _ => self.rank().cmp(&other.rank()),
        }
    }
}

/// The SHA-256 of `bytes` in lowercase hexadecimal (`hashlib.sha256(...).hexdigest()`).
pub fn sha256_hex(bytes: &[u8]) -> String {
    hex(&sha2::Sha256::digest(bytes))
}

/// The SHA-1 of `bytes` in lowercase hexadecimal (`hashlib.sha1(...).hexdigest()`).
pub fn sha1_hex(bytes: &[u8]) -> String {
    hex(&sha1::Sha1::digest(bytes))
}

pub fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        let _ = write!(out, "{byte:02x}");
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `json.dumps(value, indent=1)` and `json.dumps(value, separators=(",", ":"))` of one document holding every kind of value, empty containers and escapes among them, as Python 3.15 writes them.
    #[test]
    fn json_is_written_as_python_writes_it() {
        let document = Json::Map(vec![
            (
                "a".into(),
                Json::List(vec![Json::Int(-1), Json::Null, Json::Bool(true)]),
            ),
            ("b".into(), Json::List(Vec::new())),
            ("c".into(), Json::Map(Vec::new())),
            (
                "d".into(),
                Json::Map(vec![("e\u{e650}".into(), Json::str("\u{b7}Pea \"x\"\n"))]),
            ),
        ]);
        let mut indented = String::new();
        document.indented(&mut indented, 0);
        assert_eq!(
            indented,
            "{\n \"a\": [\n  -1,\n  null,\n  true\n ],\n \"b\": [],\n \"c\": {},\n \"d\": {\n  \"e\\ue650\": \"\\u00b7Pea \\\"x\\\"\\n\"\n }\n}"
        );
        assert_eq!(
            document.compact(),
            "{\"a\":[-1,null,true],\"b\":[],\"c\":{},\"d\":{\"e\\ue650\":\"\\u00b7Pea \\\"x\\\"\\n\"}}"
        );
    }

    /// `repr` of tuples nested and alone, of `None`, of negative integers and of strings, and the digests of the two forms the corpus hashes, as Python writes and hashes them.
    #[test]
    fn reprs_and_digests_are_pythons() {
        let point = |x, y| Py::pair(Py::Int(x), Py::Int(y));
        let value = Py::Tuple(vec![
            Py::Tuple(vec![point(0, -50)]),
            Py::Tuple(Vec::new()),
            Py::Int(3),
            Py::None,
            Py::str("qsTea.half"),
        ]);
        assert_eq!(
            value.repr().as_deref(),
            Ok("(((0, -50),), (), 3, None, 'qsTea.half')")
        );
        assert_eq!(
            Py::str("\u{e9}\u{ad}\u{7f}").repr().as_deref(),
            Ok("'\u{e9}\\xad\\x7f'")
        );
        assert!(Py::str("qsTea\u{2019}").repr().is_err());
        assert_eq!(
            sha1_hex(
                Py::Tuple(vec![
                    Py::Tuple(Vec::new()),
                    Py::Tuple(Vec::new()),
                    Py::Int(0)
                ])
                .repr()
                .expect("a repr")
                .as_bytes()
            ),
            "f923c43ec75ace57044e02fb709f5c2deba35653"
        );
        assert_eq!(
            sha256_hex(b"ams-review-accept-sweep: no finds"),
            "9e14762eeb3bdcf52df5a9ba5f31013088f5638e4583bd193facecb0dada3e3d"
        );
    }

    /// Integers, strings and tuples order as Python orders them, a shorter tuple before a longer one it begins.
    #[test]
    fn values_order_as_python_orders_them() {
        let mut values = vec![
            Py::Tuple(vec![Py::Int(1), Py::Int(0)]),
            Py::Tuple(vec![Py::Int(1)]),
            Py::Tuple(vec![Py::Int(-2), Py::Int(9)]),
        ];
        values.sort();
        assert_eq!(
            values,
            vec![
                Py::Tuple(vec![Py::Int(-2), Py::Int(9)]),
                Py::Tuple(vec![Py::Int(1)]),
                Py::Tuple(vec![Py::Int(1), Py::Int(0)]),
            ]
        );
        assert!(Py::str("Z") < Py::str("a"));
    }
}
