//! The values a YAML document reads to (null, booleans, integers, floats, strings, lists and mappings), with the few Python conventions the loader's messages print them in: `repr`-style quoting (`'sole'`, `True`, `None`, `[1, 2]`), the type names a type error names (`str`, `int`, `dict`), and Python's equality between a mapping's keys (`1 == 1.0 == True`).
//!
//! A [`Dict`] keeps insertion order. The YAML reader refuses a key a mapping already holds, so no load replaces a value.

use std::collections::HashMap;
use std::fmt::Write as _;

/// An error the loader raises outside its own issues: a class name and the message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PyErr {
    pub kind: &'static str,
    pub message: String,
}

impl PyErr {
    pub fn new(kind: &'static str, message: impl Into<String>) -> Self {
        PyErr {
            kind,
            message: message.into(),
        }
    }

    pub fn type_error(message: impl Into<String>) -> Self {
        PyErr::new("TypeError", message)
    }

    pub fn value_error(message: impl Into<String>) -> Self {
        PyErr::new("ValueError", message)
    }
}

impl std::fmt::Display for PyErr {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

/// An integer, as the YAML 1.2 core schema reads one.
pub type Int = i64;

/// `format(value, "04X")`: upper-case hexadecimal, zero-padded to four digits, with a minus sign before the digits.
pub fn hex4(value: Int) -> String {
    if value < 0 {
        format!("-{:03X}", value.unsigned_abs())
    } else {
        format!("{value:04X}")
    }
}

/// A value of a loaded document.
#[derive(Clone, Debug, Default)]
pub enum Value {
    #[default]
    None,
    Bool(bool),
    Int(Int),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Dict(Dict),
}

/// A mapping: insertion-ordered, keyed by Python equality. A string, a number and None are looked up by hash; only a collection key is compared with each key in turn.
#[derive(Clone, Debug, Default)]
pub struct Dict {
    entries: Vec<(Value, Value)>,
    by_str: HashMap<String, usize>,
    by_scalar: HashMap<ScalarKey, usize>,
}

/// The hash key of a scalar other than a string: an integer stands for every number equal to it (`1`, `1.0`, `True`), the bits of a float for a float no integer equals, and None for itself.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
enum ScalarKey {
    None,
    Int(Int),
    Float(u64),
}

/// How a key is looked up.
enum Lookup<'a> {
    Str(&'a str),
    Scalar(ScalarKey),
    /// A NaN, which equals no key.
    Unequal,
    Collection,
}

fn lookup(key: &Value) -> Lookup<'_> {
    const BOUND: f64 = 9_223_372_036_854_775_808.0;
    match key {
        Value::Str(text) => Lookup::Str(text),
        Value::None => Lookup::Scalar(ScalarKey::None),
        Value::Bool(flag) => Lookup::Scalar(ScalarKey::Int(Int::from(*flag))),
        Value::Int(int) => Lookup::Scalar(ScalarKey::Int(*int)),
        Value::Float(float) if float.is_nan() => Lookup::Unequal,
        Value::Float(float) if float.fract() == 0.0 && (-BOUND..BOUND).contains(float) => {
            Lookup::Scalar(ScalarKey::Int(*float as Int))
        }
        Value::Float(float) => Lookup::Scalar(ScalarKey::Float(float.to_bits())),
        Value::List(_) | Value::Dict(_) => Lookup::Collection,
    }
}

impl Dict {
    pub fn new() -> Self {
        Dict::default()
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    fn position(&self, key: &Value) -> Option<usize> {
        match lookup(key) {
            Lookup::Str(text) => self.by_str.get(text).copied(),
            Lookup::Scalar(scalar) => self.by_scalar.get(&scalar).copied(),
            Lookup::Unequal => None,
            Lookup::Collection => self.entries.iter().position(|(existing, _)| {
                matches!(existing, Value::List(_) | Value::Dict(_)) && py_eq(existing, key)
            }),
        }
    }

    /// `dict[key] = value`: replaces the value in place when an equal key is present.
    pub fn insert(&mut self, key: Value, value: Value) {
        match self.position(&key) {
            Some(index) => self.entries[index].1 = value,
            None => {
                let index = self.entries.len();
                match lookup(&key) {
                    Lookup::Str(text) => {
                        self.by_str.insert(text.to_string(), index);
                    }
                    Lookup::Scalar(scalar) => {
                        self.by_scalar.insert(scalar, index);
                    }
                    Lookup::Unequal | Lookup::Collection => {}
                }
                self.entries.push((key, value));
            }
        }
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        self.by_str.get(key).map(|&index| &self.entries[index].1)
    }

    pub fn get_mut(&mut self, key: &str) -> Option<&mut Value> {
        match self.by_str.get(key) {
            Some(&index) => Some(&mut self.entries[index].1),
            None => None,
        }
    }

    pub fn get_value(&self, key: &Value) -> Option<&Value> {
        self.position(key).map(|index| &self.entries[index].1)
    }

    pub fn contains(&self, key: &str) -> bool {
        self.by_str.contains_key(key)
    }

    pub fn contains_value(&self, key: &Value) -> bool {
        self.position(key).is_some()
    }

    /// `dict.pop(key)`.
    pub fn remove(&mut self, key: &str) -> Option<Value> {
        let index = self.by_str.remove(key)?;
        let (_, value) = self.entries.remove(index);
        for slot in self.by_str.values_mut().chain(self.by_scalar.values_mut()) {
            if *slot > index {
                *slot -= 1;
            }
        }
        Some(value)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&Value, &Value)> {
        self.entries.iter().map(|(key, value)| (key, value))
    }

    pub fn keys(&self) -> impl Iterator<Item = &Value> {
        self.entries.iter().map(|(key, _)| key)
    }

    pub fn values(&self) -> impl Iterator<Item = &Value> {
        self.entries.iter().map(|(_, value)| value)
    }

    /// The entries whose key is a string, in order; the loader's documents have only string keys once their keys are checked.
    pub fn str_items(&self) -> impl Iterator<Item = (&str, &Value)> {
        self.entries.iter().filter_map(|(key, value)| match key {
            Value::Str(text) => Some((text.as_str(), value)),
            _ => None,
        })
    }
}

impl FromIterator<(Value, Value)> for Dict {
    fn from_iter<T: IntoIterator<Item = (Value, Value)>>(iter: T) -> Self {
        let mut dict = Dict::new();
        for (key, value) in iter {
            dict.insert(key, value);
        }
        dict
    }
}

impl Value {
    pub fn str(text: impl Into<String>) -> Value {
        Value::Str(text.into())
    }

    pub fn int(value: Int) -> Value {
        Value::Int(value)
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(text) => Some(text),
            _ => None,
        }
    }

    pub fn as_dict(&self) -> Option<&Dict> {
        match self {
            Value::Dict(dict) => Some(dict),
            _ => None,
        }
    }

    pub fn as_dict_mut(&mut self) -> Option<&mut Dict> {
        match self {
            Value::Dict(dict) => Some(dict),
            _ => None,
        }
    }

    pub fn as_list(&self) -> Option<&[Value]> {
        match self {
            Value::List(items) => Some(items),
            _ => None,
        }
    }

    pub fn is_none(&self) -> bool {
        matches!(self, Value::None)
    }

    /// The Python type name a type error names.
    pub fn type_name(&self) -> &'static str {
        match self {
            Value::None => "NoneType",
            Value::Bool(_) => "bool",
            Value::Int(_) => "int",
            Value::Float(_) => "float",
            Value::Str(_) => "str",
            Value::List(_) => "list",
            Value::Dict(_) => "dict",
        }
    }

    /// Python truthiness.
    pub fn truthy(&self) -> bool {
        match self {
            Value::None => false,
            Value::Bool(value) => *value,
            Value::Int(value) => *value != 0,
            Value::Float(value) => *value != 0.0,
            Value::Str(text) => !text.is_empty(),
            Value::List(items) => !items.is_empty(),
            Value::Dict(dict) => !dict.is_empty(),
        }
    }

    /// `repr(value)`.
    pub fn repr(&self) -> String {
        let mut out = String::new();
        self.write_repr(&mut out);
        out
    }

    pub fn write_repr(&self, out: &mut String) {
        match self {
            Value::None => out.push_str("None"),
            Value::Bool(true) => out.push_str("True"),
            Value::Bool(false) => out.push_str("False"),
            Value::Int(value) => {
                let _ = write!(out, "{value}");
            }
            Value::Float(value) => out.push_str(&float_repr(*value)),
            Value::Str(text) => out.push_str(&str_repr(text)),
            Value::List(items) => {
                out.push('[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push_str(", ");
                    }
                    item.write_repr(out);
                }
                out.push(']');
            }
            Value::Dict(dict) => {
                out.push('{');
                for (index, (key, value)) in dict.iter().enumerate() {
                    if index > 0 {
                        out.push_str(", ");
                    }
                    key.write_repr(out);
                    out.push_str(": ");
                    value.write_repr(out);
                }
                out.push('}');
            }
        }
    }

    /// `str(value)`: the text itself for a string, and the `repr` for everything else.
    pub fn py_str(&self) -> String {
        match self {
            Value::Str(text) => text.clone(),
            other => other.repr(),
        }
    }
}

/// Python's `==` between two values: numbers by value (a `bool` counts as 0 or 1), strings, lists and mappings item by item.
pub fn py_eq(one: &Value, two: &Value) -> bool {
    use Value::*;
    match (one, two) {
        (None, None) => true,
        (Str(a), Str(b)) => a == b,
        (List(a), List(b)) => a.len() == b.len() && a.iter().zip(b).all(|(x, y)| py_eq(x, y)),
        (Dict(a), Dict(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(key, value)| b.get_value(key).is_some_and(|other| py_eq(value, other)))
        }
        _ => match (number(one), number(two)) {
            (Some(Number::Int(a)), Some(Number::Int(b))) => a == b,
            (Some(Number::Int(a)), Some(Number::Float(b)))
            | (Some(Number::Float(b)), Some(Number::Int(a))) => {
                b.fract() == 0.0 && (b as i128) == a as i128 && (a as f64) == b
            }
            (Some(Number::Float(a)), Some(Number::Float(b))) => a == b,
            _ => false,
        },
    }
}

enum Number {
    Int(Int),
    Float(f64),
}

fn number(value: &Value) -> Option<Number> {
    match value {
        Value::Bool(flag) => Some(Number::Int(*flag as Int)),
        Value::Int(int) => Some(Number::Int(*int)),
        Value::Float(float) => Some(Number::Float(*float)),
        _ => None,
    }
}

/// `repr(float)`: the shortest digits that read back to the same float, in exponent form when the decimal exponent is below -4 or at least 16.
pub fn float_repr(value: f64) -> String {
    if value.is_nan() {
        return "nan".to_string();
    }
    if value.is_infinite() {
        return if value > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    if value == 0.0 {
        return if value.is_sign_negative() {
            "-0.0"
        } else {
            "0.0"
        }
        .to_string();
    }
    let scientific = format!("{:e}", value.abs());
    let (mantissa, exponent) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let exponent: i32 = exponent.parse().unwrap_or(0);
    let digits: String = mantissa.chars().filter(|ch| ch.is_ascii_digit()).collect();
    let sign = if value < 0.0 { "-" } else { "" };
    let decpt = exponent + 1;
    if !(-4 < decpt && decpt <= 16) {
        let (first, rest) = digits.split_at(1);
        let fraction = if rest.is_empty() {
            String::new()
        } else {
            format!(".{rest}")
        };
        let exp_sign = if exponent < 0 { '-' } else { '+' };
        return format!("{sign}{first}{fraction}e{exp_sign}{:02}", exponent.abs());
    }
    if decpt <= 0 {
        return format!("{sign}0.{}{digits}", "0".repeat((-decpt) as usize));
    }
    let decpt = decpt as usize;
    if digits.len() <= decpt {
        format!("{sign}{digits}{}.0", "0".repeat(decpt - digits.len()))
    } else {
        format!("{sign}{}.{}", &digits[..decpt], &digits[decpt..])
    }
}

/// Whether [`str_repr`] writes a character as an escape: a control character (U+0000–U+001F, U+007F–U+009F), a Unicode whitespace character other than U+0020, a zero-width or bidirectional format character (U+00AD, U+200B–U+200F, U+2028–U+202F, U+2060–U+206F, U+FEFF), or a private-use character (U+E000–U+F8FF, planes 15 and 16).
pub fn escaped(ch: char) -> bool {
    let code = ch as u32;
    code < 0x20
        || (0x7f..0xa0).contains(&code)
        || (ch.is_whitespace() && ch != ' ')
        || code == 0xad
        || (0x200b..=0x200f).contains(&code)
        || (0x2028..=0x202f).contains(&code)
        || (0x2060..=0x206f).contains(&code)
        || code == 0xfeff
        || (0xe000..=0xf8ff).contains(&code)
        || code >= 0xf0000
}

/// `repr(str)`: single quotes unless the text holds a single quote and no double one, with a backslash before the quote and the backslash, `\t`, `\n` and `\r`, and every other character [`escaped`] names as `\xNN`, `\uNNNN` or `\UNNNNNNNN` by its code point.
pub fn str_repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for ch in text.chars() {
        match ch {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ if ch == quote => {
                out.push('\\');
                out.push(ch);
            }
            _ if escaped(ch) => {
                let _ = match ch as u32 {
                    code @ ..0x100 => write!(out, "\\x{code:02x}"),
                    code @ ..0x10000 => write!(out, "\\u{code:04x}"),
                    code => write!(out, "\\U{code:08x}"),
                };
            }
            _ => out.push(ch),
        }
    }
    out.push(quote);
    out
}

/// `repr` of a list of strings, as `f"{names}"` prints a `list[str]`.
pub fn str_list_repr<S: AsRef<str>>(items: &[S]) -> String {
    let inner: Vec<String> = items.iter().map(|item| str_repr(item.as_ref())).collect();
    format!("[{}]", inner.join(", "))
}

/// `str.strip()`: the text without the whitespace at either end.
pub fn strip(text: &str) -> &str {
    text.trim_matches(|ch: char| ch.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&ch))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn float_repr_prints_as_python_does() {
        let cases = [
            (1e16, "1e+16"),
            (1e15, "1000000000000000.0"),
            (0.0001, "0.0001"),
            (0.00001, "1e-05"),
            (1.5e-7, "1.5e-07"),
            (-0.0, "-0.0"),
            (2.5, "2.5"),
            (1500.0, "1500.0"),
        ];
        for (value, text) in cases {
            assert_eq!(float_repr(value), text, "{value}");
        }
    }

    #[test]
    fn str_repr_quotes_as_python_does() {
        assert_eq!(str_repr("sole"), "'sole'");
        assert_eq!(str_repr("a'b"), "\"a'b\"");
        assert_eq!(str_repr("a'\"b"), "'a\\'\"b'");
        assert_eq!(str_repr("a\nb\\"), "'a\\nb\\\\'");
        assert_eq!(
            str_repr("a\u{a0}b\u{200b}c\u{ad}d\u{e650}e\u{3000}\u{2029}\u{10fffd} é"),
            "'a\\xa0b\\u200bc\\xadd\\ue650e\\u3000\\u2029\\U0010fffd é'"
        );
        assert_eq!(
            Value::List(vec![Value::str("x"), Value::None, Value::Bool(true)]).repr(),
            "['x', None, True]"
        );
    }

    #[test]
    fn keys_compare_as_python_does() {
        let mut dict = Dict::new();
        dict.insert(Value::int(1), Value::str("a"));
        dict.insert(Value::Bool(true), Value::str("b"));
        dict.insert(Value::Float(1.0), Value::str("c"));
        assert_eq!(dict.len(), 1);
        assert!(!py_eq(&Value::int(1), &Value::str("1")));
        assert!(!py_eq(&Value::Float(1.5), &Value::int(1)));
        dict.insert(Value::Float(-0.0), Value::str("d"));
        dict.insert(Value::int(0), Value::str("e"));
        dict.insert(Value::Bool(false), Value::str("f"));
        dict.insert(Value::Float(0.5), Value::str("g"));
        dict.insert(Value::Float(f64::NAN), Value::str("h"));
        dict.insert(Value::Float(f64::NAN), Value::str("i"));
        dict.insert(Value::None, Value::str("j"));
        dict.insert(Value::str("1"), Value::str("k"));
        assert_eq!(
            Value::Dict(dict.clone()).repr(),
            "{1: 'c', -0.0: 'f', 0.5: 'g', nan: 'h', nan: 'i', None: 'j', '1': 'k'}"
        );
        assert_eq!(
            dict.remove("1").map(|value| value.repr()),
            Some("'k'".into())
        );
        assert_eq!(
            dict.get_value(&Value::None).map(Value::repr),
            Some("'j'".into())
        );
        assert_eq!(
            dict.get_value(&Value::Float(0.0)).map(Value::repr),
            Some("'f'".into())
        );
    }

    #[test]
    fn hex_pads_and_signs() {
        assert_eq!(hex4(0xE670), "E670");
        assert_eq!(hex4(0x20), "0020");
        assert_eq!(hex4(-5), "-005");
    }
}
