//! How the pin checker's messages quote text, strings, lists and tuples: as Python's `repr` writes them, the form `engine/validation/check.py`'s messages give, so the two checkers' messages read alike.
//!
//! [`repr`] quotes text in single quotes, or in double quotes when it holds a single quote and no double quote, and escapes with a backslash the quote, the backslash, a tab, a line feed and a carriage return. It writes as an escape (`\xhh`, `\uhhhh` or `\Uhhhhhhhh`) a control character, a space other than U+0020, a private-use character (the Quikscript letters among them), and the zero-width and direction format characters (U+00AD, U+200B to U+200F, U+202A to U+202E, U+2060 to U+2064, U+2066 to U+206F, U+FEFF), and every other character as itself. Python's `repr` escapes the same characters and a few others as well: the unassigned code points, the surrogates, and the rarer format characters (Arabic number signs, the tag characters and the like). A message that quotes one of those differs from Python's, and no pin page holds one.

/// Whether [`repr`] writes `ch` as an escape.
fn escaped(ch: char) -> bool {
    let point = u32::from(ch);
    ch.is_control()
        || (ch.is_whitespace() && ch != ' ')
        || (0xE000..=0xF8FF).contains(&point)
        || point >= 0xF_0000
        || matches!(point, 0xAD | 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x2064 | 0x2066..=0x206F | 0xFEFF)
}

/// `repr(text)`, as the module docstring says.
pub fn repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for ch in text.chars() {
        let point = u32::from(ch);
        match ch {
            _ if ch == quote || ch == '\\' => {
                out.push('\\');
                out.push(ch);
            }
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ if !escaped(ch) => out.push(ch),
            _ if point <= 0xff => out.push_str(&format!("\\x{point:02x}")),
            _ if point <= 0xffff => out.push_str(&format!("\\u{point:04x}")),
            _ => out.push_str(&format!("\\U{point:08x}")),
        }
    }
    out.push(quote);
    out
}

/// `repr` of an optional string: `None`, or the string's [`repr`].
pub fn repr_option(text: Option<&str>) -> String {
    text.map_or_else(|| "None".to_owned(), repr)
}

/// `repr` of a list of strings.
pub fn repr_list<S: AsRef<str>>(items: &[S]) -> String {
    let parts: Vec<String> = items.iter().map(|item| repr(item.as_ref())).collect();
    format!("[{}]", parts.join(", "))
}

/// `repr` of a tuple of integers, with the trailing comma of a one-element tuple.
pub fn repr_int_tuple<I: std::fmt::Display>(items: &[I]) -> String {
    match items {
        [only] => format!("({only},)"),
        _ => {
            let parts: Vec<String> = items.iter().map(ToString::to_string).collect();
            format!("({})", parts.join(", "))
        }
    }
}

/// `repr` of a boolean.
pub fn repr_bool(value: bool) -> &'static str {
    if value { "True" } else { "False" }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The quotes and the escapes, over the characters the pin pages put into messages: the Quikscript letters, the ZWNJ, a variation selector, the middle dot, the lozenge and a curly apostrophe.
    #[test]
    fn repr_quotes_and_escapes_as_python_does() {
        assert_eq!(repr("·Pea ~x~ ◊ZWNJ ’"), "'·Pea ~x~ ◊ZWNJ ’'");
        assert_eq!(repr("J'ai"), "\"J'ai\"");
        assert_eq!(repr("J'ai \""), "'J\\'ai \"'");
        assert_eq!(repr("a\\b\tc\nd\re"), "'a\\\\b\\tc\\nd\\re'");
        assert_eq!(repr("\u{0}\u{1f}\u{7f}\u{85}"), "'\\x00\\x1f\\x7f\\x85'");
        assert_eq!(repr("\u{a0}\u{ad}é\u{3000}"), "'\\xa0\\xadé\\u3000'");
        assert_eq!(
            repr("\u{e650}\u{200c}\u{fe00}\u{fe01}"),
            "'\\ue650\\u200c\u{fe00}\u{fe01}'"
        );
        assert_eq!(repr("\u{100000}"), "'\\U00100000'");
        assert_eq!(repr(""), "''");
    }

    #[test]
    fn small_reprs() {
        assert_eq!(repr_int_tuple(&[0]), "(0,)");
        assert_eq!(repr_int_tuple(&[0, -50, 350]), "(0, -50, 350)");
        assert_eq!(repr_int_tuple::<u32>(&[]), "()");
        assert_eq!(repr_list(&["a", "b'"]), "['a', \"b'\"]");
        assert_eq!(repr_list::<&str>(&[]), "[]");
        assert_eq!(repr_option(None), "None");
        assert_eq!(repr_bool(false), "False");
    }
}
