//! A JSON writer whose text is Python's `json.dumps(value, separators=(",", ":"))`: compact, ASCII, with every character outside space to tilde escaped as `\uXXXX` in lowercase hex (a surrogate pair past U+FFFF), and `\"`, `\\`, `\n`, `\r`, `\t`, `\b` and `\f` in their short forms. Objects keep the order the caller writes them in.

use std::fmt::Write as _;

/// Appends `text` as a JSON string.
pub fn write_str(out: &mut String, text: &str) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(ch),
            _ => {
                let mut units = [0u16; 2];
                for unit in ch.encode_utf16(&mut units) {
                    let _ = write!(out, "\\u{unit:04x}");
                }
            }
        }
    }
    out.push('"');
}

/// Returns `text` as a JSON string.
pub fn string(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + 2);
    write_str(&mut out, text);
    out
}

/// A writer for one compact JSON document, which places the commas.
#[derive(Default)]
pub struct Writer {
    pub out: String,
    first: Vec<bool>,
}

impl Writer {
    pub fn new() -> Self {
        Writer::default()
    }

    fn separate(&mut self) {
        if let Some(first) = self.first.last_mut() {
            if *first {
                *first = false;
            } else {
                self.out.push(',');
            }
        }
    }

    pub fn begin_object(&mut self) {
        self.separate();
        self.out.push('{');
        self.first.push(true);
    }

    pub fn end_object(&mut self) {
        self.first.pop();
        self.out.push('}');
    }

    pub fn begin_array(&mut self) {
        self.separate();
        self.out.push('[');
        self.first.push(true);
    }

    pub fn end_array(&mut self) {
        self.first.pop();
        self.out.push(']');
    }

    /// Writes an object key; the value written next belongs to it.
    pub fn key(&mut self, key: &str) {
        self.separate();
        write_str(&mut self.out, key);
        self.out.push(':');
        if let Some(first) = self.first.last_mut() {
            *first = true;
        }
    }

    pub fn str(&mut self, text: &str) {
        self.separate();
        write_str(&mut self.out, text);
    }

    pub fn opt_str(&mut self, text: Option<&str>) {
        match text {
            Some(text) => self.str(text),
            None => self.null(),
        }
    }

    pub fn int(&mut self, value: impl std::fmt::Display) {
        self.separate();
        let _ = write!(self.out, "{value}");
    }

    pub fn opt_int<T: std::fmt::Display>(&mut self, value: Option<T>) {
        match value {
            Some(value) => self.int(value),
            None => self.null(),
        }
    }

    pub fn bool(&mut self, value: bool) {
        self.separate();
        self.out.push_str(if value { "true" } else { "false" });
    }

    pub fn null(&mut self) {
        self.separate();
        self.out.push_str("null");
    }

    /// Writes text that is already one JSON value.
    pub fn raw(&mut self, json: &str) {
        self.separate();
        self.out.push_str(json);
    }

    pub fn str_array<S: AsRef<str>>(&mut self, items: &[S]) {
        self.begin_array();
        for item in items {
            self.str(item.as_ref());
        }
        self.end_array();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strings_escape_as_python_does() {
        assert_eq!(
            string("a\"\\\n\u{7f}\u{e9}\u{1F600}\u{1}"),
            "\"a\\\"\\\\\\n\\u007f\\u00e9\\ud83d\\ude00\\u0001\""
        );
    }

    #[test]
    fn the_writer_places_commas() {
        let mut writer = Writer::new();
        writer.begin_object();
        writer.key("a");
        writer.begin_array();
        writer.int(1);
        writer.null();
        writer.end_array();
        writer.key("b");
        writer.bool(true);
        writer.end_object();
        assert_eq!(writer.out, "{\"a\":[1,null],\"b\":true}");
    }
}
