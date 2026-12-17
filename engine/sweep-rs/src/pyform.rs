//! The Python text forms the review corpus's files and unit identities are written in ([`crate::review_corpus`] writes the corpus), so a unit's identity, which its id is made from (`unit_ids.unit_id_for`), hashes the same text on every corpus its content appears on, and a manifest `build.refresh_assets` rewrites keeps the form it was written in; the snapshot's record and certificates ([`crate::snapshot`]) and the accept sweep's record ([`crate::accept_sweep`]) are written in them too, and the review control plane's files: the verdict store and its orphan documents ([`crate::verdict_store`]), the land's report ([`crate::land`]), the readiness answer ([`crate::review_status`]) and the accept's pointer ([`crate::accept_apply`]).
//!
//! [`Json`] is a JSON document as `json.dumps` writes one with its default `ensure_ascii`: [`Json::compact`] with `separators=(",", ":")`, as a unit's identity is hashed ([`crate::review_fragment::unit_identity`]), and [`Json::indented`] with `indent=1`, as the corpus's shards and manifest are written, and as `build._write_json` writes the manifest when `refresh_assets` rewrites it, where an item separator is `,` and a key separator `: `, each nested item on a line of its own indented one space a level, and an empty list or mapping `[]` or `{}`. A mapping keeps its keys in the order they are given, as a Python `dict` keeps its insertion order. [`Json::dumps`] writes any other form `json.dumps` takes without `separators`: `ensure_ascii` on or off, and no indent, with `", "` after an item and `": "` after a key, or an indent of any width. Strings are escaped as [`ams_kernel::emit::json_string`] escapes them with `ensure_ascii`, which is `json.dumps`'s escaping, and without it only the quote, the backslash and the control characters ([`escape`]). A time rounded to a tenth ([`Json::Tenths`], the accept sweep's record's `cost`) is written as Python's `repr` writes `round(x, 1)`: its whole part, a point and its tenths digit; any other float ([`Json::Float`]) as Python's `repr` writes it ([`py_float`]), held to CPython's own output by `tests/fixtures/control-plane/py-float-repr.txt`.
//!
//! [`parse`] reads a document into a [`Json`] whose mappings keep their keys in the order the text gives them, as `json.loads` keeps them in a `dict`, an integer as [`Json::Int`] and any other number as [`Json::Float`], for the files the control plane reads and writes again or reports on.
//!
//! [`Py`] is a value of the few Python types the corpus hashes the `repr` of (`None`, `int`, `str` and `tuple`), and [`Py::repr`] writes that `repr`: a string as [`crate::pystr::repr`] quotes it, which is Python's quoting for every character up to U+00FF, so a string holding a character past it is refused rather than written in a form Python might not write, an integer in decimal, and a tuple in parentheses with `, ` between its items and a trailing comma after a lone item. [`Py`]'s order is Python's where Python orders the two values: integers by value, strings by code point, tuples item by item with a shorter prefix first. Python refuses to order `None` against anything but itself and a value of one type against another; this places `None` first and then integers, strings and tuples, an order no reading here depends on, since none of them compares such a pair.

use std::cmp::Ordering;
use std::fmt::Write as _;

use ams_kernel::emit::json_string;
use serde::de::{self, DeserializeSeed as _};
use sha2::Digest as _;

/// A JSON document, written as `json.dumps` writes it.
#[derive(Clone, Debug, PartialEq)]
pub enum Json {
    Null,
    Bool(bool),
    Int(i64),
    /// A float, written as Python's `repr` writes it ([`py_float`]).
    Float(f64),
    /// A non-negative float rounded to one decimal place, held as its count of tenths.
    Tenths(u64),
    Str(String),
    List(Vec<Json>),
    Map(Vec<(String, Json)>),
}

/// How [`Json::write`] writes: `ensure_ascii`, the indent, and the separators after an item and after a key.
struct Form {
    ascii: bool,
    indent: Option<usize>,
    item: &'static str,
    key: &'static str,
}

/// `separators=(",", ":")`, as a unit's identity is hashed.
const COMPACT: Form = Form {
    ascii: true,
    indent: None,
    item: ",",
    key: ":",
};

/// `indent=1`, as the corpus's shards and manifest are written.
const INDENTED: Form = Form {
    ascii: true,
    indent: Some(1),
    item: ",",
    key: ": ",
};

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
        self.write(&mut out, &COMPACT, 0);
        out
    }

    /// `json.dumps(self, indent=1)`, written at nesting `level`, which is 0 for a whole document.
    pub fn indented(&self, out: &mut String, level: usize) {
        self.write(out, &INDENTED, level);
    }

    /// `json.dumps(self, ensure_ascii=ascii, indent=indent)` with its default separators: `", "` and `": "` with no indent, `","` and `": "` with one.
    pub fn dumps(&self, ascii: bool, indent: Option<usize>) -> String {
        self.dumps_at(ascii, indent, 0)
    }

    /// [`Json::dumps`] of a value that sits `level` deep in an indented document, its lines indented as they are there, for a writer that writes a long list one item at a time.
    pub fn dumps_at(&self, ascii: bool, indent: Option<usize>, level: usize) -> String {
        let form = Form {
            ascii,
            indent,
            item: if indent.is_some() { "," } else { ", " },
            key: ": ",
        };
        let mut out = String::new();
        self.write(&mut out, &form, level);
        out
    }

    fn write(&self, out: &mut String, form: &Form, level: usize) {
        match self {
            Self::Null => out.push_str("null"),
            Self::Bool(true) => out.push_str("true"),
            Self::Bool(false) => out.push_str("false"),
            Self::Int(value) => {
                let _ = write!(out, "{value}");
            }
            Self::Float(value) => out.push_str(&py_float(*value)),
            Self::Tenths(tenths) => {
                let _ = write!(out, "{}.{}", tenths / 10, tenths % 10);
            }
            Self::Str(text) => escape(out, text, form.ascii),
            Self::List(items) if items.is_empty() => out.push_str("[]"),
            Self::Map(items) if items.is_empty() => out.push_str("{}"),
            Self::List(items) => {
                out.push('[');
                for (at, item) in items.iter().enumerate() {
                    separate(out, at, form, level + 1);
                    item.write(out, form, level + 1);
                }
                close(out, form, level);
                out.push(']');
            }
            Self::Map(items) => {
                out.push('{');
                for (at, (key, value)) in items.iter().enumerate() {
                    separate(out, at, form, level + 1);
                    escape(out, key, form.ascii);
                    out.push_str(form.key);
                    value.write(out, form, level + 1);
                }
                close(out, form, level);
                out.push('}');
            }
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

    /// A mapping's value under `key`, as `dict.get` finds it: none when it lacks the key or is not a mapping.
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

    pub fn as_map(&self) -> Option<&[(String, Self)]> {
        match self {
            Self::Map(items) => Some(items),
            _ => None,
        }
    }

    pub fn is_map(&self) -> bool {
        matches!(self, Self::Map(_))
    }

    /// Whether Python reads the value as false: `None`, `False`, a zero, an empty string, list or mapping.
    pub fn falsy(&self) -> bool {
        match self {
            Self::Null => true,
            Self::Bool(value) => !value,
            Self::Int(value) => *value == 0,
            Self::Float(value) => *value == 0.0,
            Self::Tenths(tenths) => *tenths == 0,
            Self::Str(text) => text.is_empty(),
            Self::List(items) => items.is_empty(),
            Self::Map(items) => items.is_empty(),
        }
    }

    /// Whether Python's `==` holds between the two values as `json.loads` reads them: an integer and a float compare exactly, as Python compares them, a boolean as 0 or 1, and mappings whatever their key order.
    pub fn py_eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Null, Self::Null) => true,
            (Self::Str(left), Self::Str(right)) => left == right,
            (Self::List(left), Self::List(right)) => {
                left.len() == right.len() && left.iter().zip(right).all(|(a, b)| a.py_eq(b))
            }
            (Self::Map(left), Self::Map(right)) => {
                left.len() == right.len()
                    && left
                        .iter()
                        .all(|(key, value)| other.get(key).is_some_and(|found| value.py_eq(found)))
            }
            (Self::Float(left), Self::Float(right)) => left == right,
            (Self::Float(float), other) | (other, Self::Float(float)) => other
                .integer()
                .is_some_and(|integer| float_is(*float, integer)),
            _ => match (self.integer(), other.integer()) {
                (Some(left), Some(right)) => left == right,
                _ => false,
            },
        }
    }

    /// The value as an integer where Python takes it as one in a comparison: an integer, and a boolean as 0 or 1.
    fn integer(&self) -> Option<i64> {
        match self {
            Self::Int(value) => Some(*value),
            Self::Bool(value) => Some(i64::from(*value)),
            _ => None,
        }
    }

    /// The value as Python's `str` writes a scalar into a message: a string as itself, `None`, `True`, `False`, an integer in decimal and a float by [`py_float`]; a list or mapping, which no writer puts where a message quotes one, as its JSON.
    pub fn py_str(&self) -> String {
        match self {
            Self::Str(text) => text.clone(),
            Self::Null => "None".to_owned(),
            Self::Bool(true) => "True".to_owned(),
            Self::Bool(false) => "False".to_owned(),
            Self::Int(value) => value.to_string(),
            Self::Float(value) => py_float(*value),
            Self::Tenths(_) | Self::List(_) | Self::Map(_) => self.dumps(false, None),
        }
    }
}

/// Whether the float `float` equals the integer `integer` exactly, as Python's `==` between a float and an int decides it.
fn float_is(float: f64, integer: i64) -> bool {
    // 2^63 is the first float past every i64, and every float in range with no fraction is an integer i64 holds exactly.
    const PAST_I64: f64 = 9_223_372_036_854_775_808.0;
    #[allow(clippy::cast_possible_truncation)]
    let exact =
        float.fract() == 0.0 && (-PAST_I64..PAST_I64).contains(&float) && float as i64 == integer;
    exact
}

/// Writes what goes before the item at `at` of a list or mapping at `level`: the item separator after the first, and with an indent a line break and the level's indentation.
fn separate(out: &mut String, at: usize, form: &Form, level: usize) {
    if at > 0 {
        out.push_str(form.item);
    }
    if let Some(width) = form.indent {
        out.push('\n');
        out.push_str(&" ".repeat(width * level));
    }
}

/// Writes what goes before a non-empty list's or mapping's closing bracket at `level`.
fn close(out: &mut String, form: &Form, level: usize) {
    if let Some(width) = form.indent {
        out.push('\n');
        out.push_str(&" ".repeat(width * level));
    }
}

/// Appends `text` quoted and escaped as `json.dumps` escapes a string: with `ensure_ascii` as [`json_string`] escapes it, and without it the quote, the backslash and the control characters below U+0020 alone (`\b`, `\t`, `\n`, `\f` and `\r` by name, the rest as `\u00XX`), every other character as itself.
pub fn escape(out: &mut String, text: &str, ascii: bool) {
    if ascii {
        out.push_str(&json_string(text));
        return;
    }
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\u{c}' => out.push_str("\\f"),
            '\r' => out.push_str("\\r"),
            _ if u32::from(ch) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", u32::from(ch));
            }
            _ => out.push(ch),
        }
    }
    out.push('"');
}

/// A float as Python's `repr` writes it: the shortest digits that read back as the same float, and where two such strings of that length are equally near the float, the one whose last digit is even, as CPython's `_Py_dg_dtoa` chooses; in positional notation with at least one digit after the point for a decimal exponent from -4 to 15, and otherwise in scientific notation with a signed exponent of at least two digits. Infinities and NaN, which JSON cannot carry and no writer here writes, are written as Python writes them.
pub fn py_float(value: f64) -> String {
    if value.is_nan() {
        return "NaN".to_owned();
    }
    if value.is_infinite() {
        return if value > 0.0 { "Infinity" } else { "-Infinity" }.to_owned();
    }
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0"
        } else {
            "0.0"
        }
        .to_owned();
    }
    let sign = if value < 0.0 { "-" } else { "" };
    let (digits, exponent) = shortest_digits(value.abs());
    let digits = even_on_a_tie(value.abs(), digits, exponent);
    let mut text = String::from(sign);
    if (-4..16).contains(&exponent) {
        let point = exponent + 1;
        if point <= 0 {
            text.push_str("0.");
            text.push_str(&"0".repeat(usize::try_from(-point).expect("a small shift")));
            text.push_str(&digits);
        } else {
            let point = usize::try_from(point).expect("a small shift");
            if digits.len() <= point {
                text.push_str(&digits);
                text.push_str(&"0".repeat(point - digits.len()));
                text.push_str(".0");
            } else {
                text.push_str(&digits[..point]);
                text.push('.');
                text.push_str(&digits[point..]);
            }
        }
    } else {
        text.push_str(&digits[..1]);
        if digits.len() > 1 {
            text.push('.');
            text.push_str(&digits[1..]);
        }
        let _ = write!(
            text,
            "e{}{:02}",
            if exponent < 0 { '-' } else { '+' },
            exponent.unsigned_abs()
        );
    }
    text
}

/// The shortest digits that read back as the positive float `value`, as Rust's `{:e}` writes them, and the decimal exponent of the first.
fn shortest_digits(value: f64) -> (String, i32) {
    let scientific = format!("{value:e}");
    let (mantissa, exponent) = scientific
        .split_once('e')
        .expect("Rust writes an exponent in `{:e}`");
    (
        mantissa.chars().filter(char::is_ascii_digit).collect(),
        exponent.parse().expect("an exponent is an integer"),
    )
}

/// The shortest digits of the positive float `value` with the tie between two candidates of that length broken to the even last digit: when the float's exact decimal expansion, which Rust writes in full at 800 digits of precision, a double having at most 767 significant digits, is exactly halfway between the first `digits.len()` digits and the next number up at that length, the even one of the two; otherwise `digits` as they are. Such a tie needs the expansion to end one digit past the shortest, which only happens at 15 digits or more.
fn even_on_a_tie(value: f64, digits: String, exponent: i32) -> String {
    let length = digits.len();
    if length < 15 {
        return digits;
    }
    let exact = format!("{value:.800e}");
    let (mantissa, exact_exponent) = exact
        .split_once('e')
        .expect("Rust writes an exponent in `{:e}`");
    if exact_exponent.parse::<i32>() != Ok(exponent) {
        return digits;
    }
    let expansion: Vec<u8> = mantissa.bytes().filter(u8::is_ascii_digit).collect();
    if expansion[length] != b'5' || expansion[length + 1..].iter().any(|digit| *digit != b'0') {
        return digits;
    }
    let below = &expansion[..length];
    if below[length - 1].is_multiple_of(2) {
        return String::from_utf8(below.to_vec()).expect("digits are ASCII");
    }
    let mut above = below.to_vec();
    for digit in above.iter_mut().rev() {
        if *digit == b'9' {
            *digit = b'0';
        } else {
            *digit += 1;
            return String::from_utf8(above).expect("digits are ASCII");
        }
    }
    digits
}

/// `round(value, 3)` as Python rounds a float to three places, correctly rounded from its exact binary value.
pub fn round3(value: f64) -> f64 {
    format!("{value:.3}").parse().unwrap_or(value)
}

/// What [`parse`] does with a key a mapping holds twice: refuse it, as the store's readers do, since no writer writes one, or take the first place and the last value, as `json.loads` does, for files the readiness check reads and must report on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dups {
    Refuse,
    LastWins,
}

/// Reads `bytes` as one JSON document into a [`Json`] whose mappings keep the order the text gives their keys, as Python's `dict` keeps it, so a document read and written again keeps its order. Text that is not UTF-8, a byte-order mark, `NaN`, `Infinity`, an escaped lone surrogate, an integer past `i64` and nesting past 128 are refused, as `serde_json` refuses them: Python reads each of them, and no writer here writes one.
pub fn parse(bytes: &[u8], dups: Dups) -> Result<Json, String> {
    let mut reader = serde_json::Deserializer::from_slice(bytes);
    let value = Seeded(dups)
        .deserialize(&mut reader)
        .map_err(|error| error.to_string())?;
    reader.end().map_err(|error| error.to_string())?;
    Ok(value)
}

/// The key under which `serde_json`, built with its `arbitrary_precision` feature as another crate in this build asks, hands a number over as its text.
const NUMBER_TOKEN: &str = "$serde_json::private::Number";

/// A number from its JSON text, read as Python's `json.loads` reads it: an integer when it holds no fraction and no exponent, and a float otherwise.
fn number<E: de::Error>(text: &str) -> Result<Json, E> {
    if text.contains(['.', 'e', 'E']) {
        text.parse::<f64>()
            .map(Json::Float)
            .map_err(|_| E::custom(format!("the number {text} does not read")))
    } else {
        text.parse::<i64>()
            .map(Json::Int)
            .map_err(|_| E::custom(format!("the integer {text} is past what this reader holds")))
    }
}

/// The seed that carries [`Dups`] into each nested value.
#[derive(Clone, Copy)]
struct Seeded(Dups);

impl<'de> de::DeserializeSeed<'de> for Seeded {
    type Value = Json;

    fn deserialize<D: de::Deserializer<'de>>(self, deserializer: D) -> Result<Json, D::Error> {
        deserializer.deserialize_any(self)
    }
}

impl<'de> de::Visitor<'de> for Seeded {
    type Value = Json;

    fn expecting(&self, formatter: &mut std::fmt::Formatter) -> std::fmt::Result {
        formatter.write_str("a JSON value")
    }

    fn visit_unit<E>(self) -> Result<Json, E> {
        Ok(Json::Null)
    }

    fn visit_bool<E>(self, value: bool) -> Result<Json, E> {
        Ok(Json::Bool(value))
    }

    fn visit_i64<E>(self, value: i64) -> Result<Json, E> {
        Ok(Json::Int(value))
    }

    fn visit_u64<E: de::Error>(self, value: u64) -> Result<Json, E> {
        i64::try_from(value).map(Json::Int).map_err(|_| {
            E::custom(format!(
                "the integer {value} is past what this reader holds"
            ))
        })
    }

    fn visit_f64<E>(self, value: f64) -> Result<Json, E> {
        Ok(Json::Float(value))
    }

    fn visit_str<E>(self, value: &str) -> Result<Json, E> {
        Ok(Json::Str(value.to_owned()))
    }

    fn visit_string<E>(self, value: String) -> Result<Json, E> {
        Ok(Json::Str(value))
    }

    fn visit_seq<A: de::SeqAccess<'de>>(self, mut seq: A) -> Result<Json, A::Error> {
        let mut items = Vec::new();
        while let Some(item) = seq.next_element_seed(self)? {
            items.push(item);
        }
        Ok(Json::List(items))
    }

    fn visit_map<A: de::MapAccess<'de>>(self, mut map: A) -> Result<Json, A::Error> {
        let mut entries: Vec<(String, Json)> = Vec::new();
        while let Some(key) = map.next_key::<String>()? {
            if entries.is_empty() && key == NUMBER_TOKEN {
                return number(&map.next_value::<String>()?);
            }
            let value = map.next_value_seed(self)?;
            match entries.iter_mut().find(|(name, _)| *name == key) {
                Some(_) if self.0 == Dups::Refuse => {
                    return Err(de::Error::custom(format!(
                        "a mapping holds the key {key:?} twice"
                    )));
                }
                Some(found) => found.1 = value,
                None => entries.push((key, value)),
            }
        }
        Ok(Json::Map(entries))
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

    /// Key order is kept, a repeated key is refused or taken as Python takes it, and what Python reads but no writer writes is refused.
    #[test]
    fn a_document_reads_in_its_own_order() {
        let read = parse(
            br#"{"b": 1, "a": [true, null, "x"], "c": {"z": 0.5, "y": -2}}"#,
            Dups::Refuse,
        )
        .unwrap();
        assert_eq!(
            read,
            Json::Map(vec![
                ("b".into(), Json::Int(1)),
                (
                    "a".into(),
                    Json::List(vec![Json::Bool(true), Json::Null, Json::str("x")])
                ),
                (
                    "c".into(),
                    Json::Map(vec![
                        ("z".into(), Json::Float(0.5)),
                        ("y".into(), Json::Int(-2))
                    ])
                ),
            ])
        );
        assert!(
            parse(br#"{"a": 1, "a": 2}"#, Dups::Refuse)
                .unwrap_err()
                .contains("twice")
        );
        assert_eq!(
            parse(br#"{"a": 1, "b": 2, "a": 3}"#, Dups::LastWins).unwrap(),
            Json::Map(vec![("a".into(), Json::Int(3)), ("b".into(), Json::Int(2))])
        );
        for refused in [
            &b"\xef\xbb\xbf{}"[..],
            b"NaN",
            b"[Infinity]",
            br#""\ud800""#,
            b"{} x",
            b"\xff",
        ] {
            assert!(parse(refused, Dups::LastWins).is_err(), "{refused:?}");
        }
    }

    /// The writer's forms: `json.dumps` with its default separators, with `indent=1`, and with and without `ensure_ascii`.
    #[test]
    fn a_value_writes_as_json_dumps_writes_it() {
        let value = Json::Map(vec![
            ("é".into(), Json::str("q\"\\\n\t\u{1}\u{7f}é\u{1F600}")),
            (
                "list".into(),
                Json::List(vec![Json::Int(-3), Json::Null, Json::Bool(false)]),
            ),
            ("empty".into(), Json::List(vec![])),
            ("map".into(), Json::Map(vec![])),
        ]);
        assert_eq!(
            value.dumps(false, None),
            "{\"é\": \"q\\\"\\\\\\n\\t\\u0001\u{7f}é\u{1F600}\", \"list\": [-3, null, false], \"empty\": [], \"map\": {}}"
        );
        assert_eq!(
            value.dumps(true, None),
            "{\"\\u00e9\": \"q\\\"\\\\\\n\\t\\u0001\\u007f\\u00e9\\ud83d\\ude00\", \"list\": [-3, null, false], \"empty\": [], \"map\": {}}"
        );
        assert_eq!(
            Json::Map(vec![(
                "a".into(),
                Json::List(vec![
                    Json::Int(1),
                    Json::Map(vec![("b".into(), Json::Null)])
                ])
            )])
            .dumps(false, Some(1)),
            "{\n \"a\": [\n  1,\n  {\n   \"b\": null\n  }\n ]\n}"
        );
    }

    /// Floats as Python's `repr` writes them, and three-place rounding.
    #[test]
    fn a_float_writes_as_python_writes_it() {
        for (value, text) in [
            (0.0, "0.0"),
            (1.0, "1.0"),
            (0.1, "0.1"),
            (0.004, "0.004"),
            (1234.5, "1234.5"),
            (1e-4, "0.0001"),
            (1e-5, "1e-05"),
            (1.5e-7, "1.5e-07"),
            (1e16, "1e+16"),
            (123_456_789_012_345.6, "123456789012345.6"),
            (-2.5, "-2.5"),
        ] {
            assert_eq!(py_float(value), text);
        }
        assert_eq!(py_float(round3(0.123_456)), "0.123");
        assert_eq!(py_float(round3(2.0004)), "2.0");
        assert_eq!(py_float(round3(0.0)), "0.0");
    }

    /// Python's equality across the number types, and mappings compared whatever their order.
    #[test]
    fn values_compare_as_python_compares_them() {
        assert!(Json::Int(1).py_eq(&Json::Float(1.0)) && Json::Bool(true).py_eq(&Json::Int(1)));
        assert!(!Json::str("1").py_eq(&Json::Int(1)) && !Json::Null.py_eq(&Json::str("")));
        let left = Json::Map(vec![("a".into(), Json::Int(1)), ("b".into(), Json::Null)]);
        let right = Json::Map(vec![
            ("b".into(), Json::Null),
            ("a".into(), Json::Float(1.0)),
        ]);
        assert!(left.py_eq(&right));
        assert!(Json::Map(vec![]).falsy() && Json::Float(-0.0).falsy() && !Json::str(" ").falsy());
    }

    /// `py_float` writes every float of `tests/fixtures/control-plane/py-float-repr.txt` as CPython's `repr` wrote it: random bits, ties between the two shortest candidates, which CPython breaks to the even digit, and the edges of the exponent form.
    #[test]
    fn floats_write_as_cpython_wrote_them() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/control-plane/py-float-repr.txt");
        let text = std::fs::read_to_string(path).expect("the floats");
        let mut count = 0;
        for line in text.lines() {
            let (bits, repr) = line.split_once(' ').expect("bits and a repr");
            let value = f64::from_bits(u64::from_str_radix(bits, 16).expect("hexadecimal bits"));
            assert_eq!(py_float(value), repr, "{bits}");
            count += 1;
        }
        assert!(count > 2900);
        // 1216170762708389.25, written as the nearest shorter literal, which reads as it.
        assert_eq!(py_float(1_216_170_762_708_389.2), "1216170762708389.2");
    }

    /// An integer and a float compare exactly, past 2^53 too, as Python compares them.
    #[test]
    fn integers_and_floats_compare_exactly() {
        let big = 9_007_199_254_740_993_i64;
        #[allow(clippy::cast_precision_loss)]
        let rounded = big as f64;
        assert!(!Json::Int(big).py_eq(&Json::Float(rounded)));
        assert!(Json::Int(big - 1).py_eq(&Json::Float(rounded)));
        assert!(
            Json::Bool(true).py_eq(&Json::Float(1.0)) && !Json::Int(1).py_eq(&Json::Float(1.5))
        );
        assert!(!Json::Int(i64::MAX).py_eq(&Json::Float(9_223_372_036_854_775_808.0)));
    }
}
