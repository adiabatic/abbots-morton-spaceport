//! The text forms the glyph chain's files and messages are written in, as Python writes them: JSON as `json.dumps` writes it with its default `ensure_ascii`, compact (`separators=(",", ":")`, the form of the kern request and of this binary's answers) or indented (`indent=N`, the form of `kern-classes.json`, the glyph-facts sidecar and `pipeline_summary.json`), and the `repr` of the few Python values a defect's signature or message quotes: a cell (`model.CellId`), a list of integer pairs, and a string.
//!
//! A JSON string is written with the seven short escapes Python uses, every other control character and DEL as a four-digit lowercase `\u` escape, and every non-ASCII code point as one, an astral one as its UTF-16 surrogate pair. An indented document puts each list item and object member on a line of its own, indented by `N` spaces a level, with `,` ending a line and `: ` after a key, and writes an empty list or object as `[]` or `{}`, as `json.dumps` does. Object members keep the order they are given in: a writer that wants `sort_keys` sorts them first.
//!
//! `repr` is written only for text of printable ASCII with no quotation mark or backslash, which is every name a rune file or the kernel spells (a rune, a stance, a height, an adjustment token); [`checked_name`] refuses any other, so a name `repr` would escape never reaches a message.

use std::fmt::Write as _;

/// A JSON value with its object members in their given order.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Json {
    Null,
    Bool(bool),
    Int(i64),
    Str(String),
    List(Vec<Json>),
    Object(Vec<(String, Json)>),
}

impl Json {
    pub fn str(text: &str) -> Self {
        Self::Str(text.to_owned())
    }

    pub fn strs<'a>(texts: impl IntoIterator<Item = &'a str>) -> Self {
        Self::List(texts.into_iter().map(Self::str).collect())
    }

    pub fn optional_str(text: Option<&str>) -> Self {
        text.map_or(Self::Null, Self::str)
    }

    /// An integer, which every count this crate writes fits.
    pub fn count(value: usize) -> Self {
        Self::Int(i64::try_from(value).expect("a count fits an i64"))
    }
}

/// Appends `text` as a JSON string, quotes included, escaped as `json.dumps` escapes it with `ensure_ascii`.
pub fn push_string(out: &mut String, text: &str) {
    out.push('"');
    for character in text.chars() {
        match character {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(character),
            _ => {
                let mut units = [0u16; 2];
                for unit in character.encode_utf16(&mut units) {
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
        }
    }
    out.push('"');
}

/// `text` as a JSON string.
#[cfg(test)]
pub fn string(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    push_string(&mut out, text);
    out
}

/// Appends `value` in the compact form, `json.dumps(value, separators=(",", ":"))`.
pub fn push_compact(out: &mut String, value: &Json) {
    match value {
        Json::Null => out.push_str("null"),
        Json::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Json::Int(number) => {
            let _ = write!(out, "{number}");
        }
        Json::Str(text) => push_string(out, text),
        Json::List(items) => {
            out.push('[');
            for (position, item) in items.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                push_compact(out, item);
            }
            out.push(']');
        }
        Json::Object(members) => {
            out.push('{');
            for (position, (key, item)) in members.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                push_string(out, key);
                out.push(':');
                push_compact(out, item);
            }
            out.push('}');
        }
    }
}

/// `value` in the compact form.
#[cfg(test)]
pub fn compact(value: &Json) -> String {
    let mut out = String::new();
    push_compact(&mut out, value);
    out
}

/// `value` indented by `indent` spaces a level, `json.dumps(value, indent=indent)`, with no trailing newline.
pub fn indented(value: &Json, indent: usize) -> String {
    let mut out = String::new();
    push_indented(&mut out, value, indent, 0);
    out
}

fn newline(out: &mut String, indent: usize, level: usize) {
    out.push('\n');
    for _ in 0..indent * level {
        out.push(' ');
    }
}

fn push_indented(out: &mut String, value: &Json, indent: usize, level: usize) {
    match value {
        Json::List(items) if !items.is_empty() => {
            out.push('[');
            for (position, item) in items.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                newline(out, indent, level + 1);
                push_indented(out, item, indent, level + 1);
            }
            newline(out, indent, level);
            out.push(']');
        }
        Json::Object(members) if !members.is_empty() => {
            out.push('{');
            for (position, (key, item)) in members.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                newline(out, indent, level + 1);
                push_string(out, key);
                out.push_str(": ");
                push_indented(out, item, indent, level + 1);
            }
            newline(out, indent, level);
            out.push('}');
        }
        _ => push_compact(out, value),
    }
}

/// `name` when it is printable ASCII with no quotation mark or backslash, the text `repr` writes between single quotes as it is; otherwise the refusal naming `what`.
pub fn checked_name<'t>(name: &'t str, what: &str) -> Result<&'t str, String> {
    if name
        .bytes()
        .all(|byte| (b' '..=b'~').contains(&byte) && byte != b'\'' && byte != b'"' && byte != b'\\')
    {
        Ok(name)
    } else {
        Err(format!(
            "{what} {name:?} holds a character outside printable ASCII, a quotation mark or a backslash, which no rune file writes"
        ))
    }
}

/// `repr(text)` for a name [`checked_name`] admits.
pub fn repr(text: &str) -> String {
    format!("'{text}'")
}

/// `repr` of an optional name: `None` or the quoted name.
pub fn repr_optional(text: Option<&str>) -> String {
    text.map_or_else(|| "None".to_owned(), repr)
}

/// `repr` of a tuple of names: `()`, `('a',)` or `('a', 'b')`.
pub fn repr_tuple(items: &[String]) -> String {
    match items {
        [] => "()".to_owned(),
        [one] => format!("({},)", repr(one)),
        _ => format!(
            "({})",
            items
                .iter()
                .map(|item| repr(item))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// The highest code point [`repr_text`] quotes: the end of Latin-1, through which Python's `repr` escapes a character exactly when it is a control character (U+0000 to U+001F and U+007F to U+009F), the no-break space or the soft hyphen.
pub const QUOTED_THROUGH: char = '\u{ff}';

/// What [`repr_text`] writes in place of a text that holds a character past [`QUOTED_THROUGH`], whose `repr` would need Python's Unicode database.
pub const UNQUOTED: &str =
    "<a text holding a character past U+00FF, which this message does not quote>";

/// `repr(text)` as Python writes it for text through U+00FF ([`QUOTED_THROUGH`]): between single quotes, or between double quotes when the text holds a single quotation mark and no double one, with a backslash and the enclosing quotation mark escaped; a tab, a newline and a carriage return as `\t`, `\n` and `\r`; any other control character, the no-break space and the soft hyphen as `\xNN`; every other character as itself. A text holding a character past U+00FF is not quoted: [`UNQUOTED`] stands in its place. Every label the emitter quotes is printable ASCII ([`crate::tables::admissible_label`]); a provenance string, which the emitter quotes inside a line of the feature text, is a rune file's path and a key path, ASCII in every rune file.
pub fn repr_text(text: &str) -> String {
    if text.chars().any(|character| character > QUOTED_THROUGH) {
        return UNQUOTED.to_owned();
    }
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for character in text.chars() {
        match character {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ if character == quote => {
                out.push('\\');
                out.push(quote);
            }
            '\u{0}'..='\u{1f}' | '\u{7f}'..='\u{a0}' | '\u{ad}' => {
                let _ = write!(out, "\\x{:02x}", u32::from(character));
            }
            _ => out.push(character),
        }
    }
    out.push(quote);
    out
}

/// `repr` of a list of texts, `['a', 'b']`, each as [`repr_text`] writes it.
pub fn repr_list<S: AsRef<str>>(items: &[S]) -> String {
    let items: Vec<String> = items.iter().map(|item| repr_text(item.as_ref())).collect();
    format!("[{}]", items.join(", "))
}

/// `repr` of a tuple of texts, `()`, `('a',)` or `('a', 'b')`, each as [`repr_text`] writes it.
pub fn repr_texts<S: AsRef<str>>(items: &[S]) -> String {
    match items {
        [] => "()".to_owned(),
        [one] => format!("({},)", repr_text(one.as_ref())),
        _ => {
            let items: Vec<String> = items.iter().map(|item| repr_text(item.as_ref())).collect();
            format!("({})", items.join(", "))
        }
    }
}

/// `repr` of a list of integer pairs, `[(3, 5), (4, 5)]`.
pub fn repr_pairs(pairs: &[(i64, i64)]) -> String {
    let items: Vec<String> = pairs.iter().map(|(a, b)| format!("({a}, {b})")).collect();
    format!("[{}]", items.join(", "))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strings_escape_as_python_writes_them() {
        assert_eq!(string("plain"), "\"plain\"");
        assert_eq!(
            string("q\"b\\n\nr\rt\tb\u{8}f\u{c}"),
            "\"q\\\"b\\\\n\\nr\\rt\\tb\\bf\\f\""
        );
        assert_eq!(string("\u{1}\u{7f}"), "\"\\u0001\\u007f\"");
        assert_eq!(string("\u{b7}Zoo"), "\"\\u00b7Zoo\"");
        assert_eq!(string("\u{1F600}"), "\"\\ud83d\\ude00\"");
        assert_eq!(string("a/b"), "\"a/b\"");
    }

    #[test]
    fn a_document_indents_as_json_dumps_does() {
        let document = Json::Object(vec![
            ("format".to_owned(), Json::str("f")),
            ("empty".to_owned(), Json::List(Vec::new())),
            ("none".to_owned(), Json::Object(Vec::new())),
            (
                "values".to_owned(),
                Json::List(vec![Json::List(vec![
                    Json::str("a"),
                    Json::Int(-2),
                    Json::Bool(true),
                    Json::Null,
                ])]),
            ),
        ]);
        assert_eq!(
            indented(&document, 1),
            "{\n \"format\": \"f\",\n \"empty\": [],\n \"none\": {},\n \"values\": [\n  [\n   \"a\",\n   -2,\n   true,\n   null\n  ]\n ]\n}"
        );
        assert_eq!(
            compact(&document),
            "{\"format\":\"f\",\"empty\":[],\"none\":{},\"values\":[[\"a\",-2,true,null]]}"
        );
        assert_eq!(indented(&Json::Int(3), 2), "3");
    }

    #[test]
    fn reprs_are_python_s() {
        assert_eq!(repr_optional(None), "None");
        assert_eq!(repr_optional(Some("x-height")), "'x-height'");
        assert_eq!(repr_tuple(&[]), "()");
        assert_eq!(repr_tuple(&["locked".to_owned()]), "('locked',)");
        assert_eq!(
            repr_tuple(&["en-ext-1".to_owned(), "locked".to_owned()]),
            "('en-ext-1', 'locked')"
        );
        assert_eq!(repr_pairs(&[]), "[]");
        assert_eq!(repr_pairs(&[(3, 5), (-1, 0)]), "[(3, 5), (-1, 0)]");
    }

    #[test]
    fn texts_repr_as_python_writes_them() {
        assert_eq!(repr_text("qsTea"), "'qsTea'");
        assert_eq!(
            repr_text("    ignore sub qsTea' qsIt;"),
            "\"    ignore sub qsTea' qsIt;\""
        );
        assert_eq!(repr_text("both ' and \""), "'both \\' and \"'");
        assert_eq!(repr_text("a\\b\tc\u{1}"), "'a\\\\b\\tc\\x01'");
        // The edges of the range: DEL and the C1 controls, the no-break space and the soft hyphen are escaped, the rest of Latin-1 written as itself, and a text past U+00FF not quoted.
        assert_eq!(repr_text("~\u{7f}\u{80}\u{9f}"), "'~\\x7f\\x80\\x9f'");
        assert_eq!(
            repr_text("\u{a0}\u{a1}\u{ac}\u{ad}\u{ae}"),
            "'\\xa0\u{a1}\u{ac}\\xad\u{ae}'"
        );
        assert_eq!(
            repr_text("ignore sub \u{b7}Tea \"q\" x'"),
            "'ignore sub \u{b7}Tea \"q\" x\\''"
        );
        assert_eq!(repr_text("\u{ff}"), "'\u{ff}'");
        assert_eq!(repr_text("\u{100}"), UNQUOTED);
        assert_eq!(repr_list(&["a", "\u{2014}"]), format!("['a', {UNQUOTED}]"));
        assert_eq!(repr_list::<&str>(&[]), "[]");
        assert_eq!(repr_list(&["ss03", "ss05"]), "['ss03', 'ss05']");
        assert_eq!(repr_texts(&["qsTea"]), "('qsTea',)");
        assert_eq!(repr_texts(&["qsTea", "qsOy"]), "('qsTea', 'qsOy')");
    }

    #[test]
    fn a_name_repr_would_escape_is_refused() {
        assert_eq!(checked_name("qsTea", "a rune"), Ok("qsTea"));
        assert!(checked_name("it's", "a rune").is_err());
        assert!(checked_name("back\\slash", "a rune").is_err());
        assert!(checked_name("\u{b7}Tea", "a rune").is_err());
        assert!(checked_name("tab\there", "a rune").is_err());
    }
}
