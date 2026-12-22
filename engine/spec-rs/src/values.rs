//! The loader's YAML reader for a text it does not load: `ams-spec read-yaml` reads each text as the loader reads a file ([`crate::lines::read`] after `\r\n` and a lone `\r` become `\n`), with the reader's refusals, and writes the value as JSON, so a Python caller that hashes or checks a rune file, the registry or the kern glyph file can read it as the loader does, in one process for many texts.
//!
//! The answer is one `ams-spec-yaml/1` document: `{"format": "ams-spec-yaml/1", "texts": [...]}`, one entry a text in the order given, either `{"documents": [...]}`, the text's documents as JSON values (none for a text that holds no document, one otherwise, since the reader refuses a second), or `{"error": <message>, "line": <line or null>}` for a text the reader refuses or whose value JSON cannot carry as it is.
//!
//! A mapping key is written as Python's `json.dumps` writes it: a string as itself, an integer in decimal, a boolean as `true` or `false`, and null as `null`. A key of any other type (a float, or a collection, which the reader reports as a key error) is refused, and so is a mapping two of whose keys would be written alike (`1` and `'1'`), since a JSON object holds one value a name. A float is written as Python's `repr` writes it, and an infinity or a NaN as Python's `json` module writes one (`Infinity`, `-Infinity`, `NaN`).
//!
//! # The font compile's files
//!
//! `ams-spec read-glyph-files` ([`read_glyph_files`]) reads each text as the font compile reads a glyph file or the glyph-name map (`engine/build-rs/src/font_data.rs`), through [`compose_all`], so a caller can tell whether a file still says what a font was compiled from. The answer is one `ams-spec-glyph-files/1` document, `{"format": …, "texts": [...]}`, one entry a text in the order given: `{"documents": [...], "shared_bitmaps": [...]}`, or the `error` entry above for a text refused.
//!
//! - `documents` holds every document of the text, null for an empty one, as `read-yaml` writes a value but for a float, which is the list `[<its value>, <its text>]`, since the compile holds the metadata's `version` to the digits it is written with. A list of the text's never reads as one, because no other list holds a bare JSON float.
//! - `shared_bitmaps` holds a list for every document of the text, in order, empty for one that shares nothing: for each `bitmap` more than one glyph record of the document reaches, those records' names in the document's order, the lists in the order of their first names. They stay apart by document because a later document's record takes the place of an earlier one's of its name, so the font depends on which document shares. A record reaches another's bitmap through an alias, of the bitmap or of anything that holds it. The compile tells one bitmap from a copy of it by its node and not by its rows (`BitmapId` there): an accented letter takes its accent's adjustments from the combining mark that shares the accent's bitmap, so writing out an alias can move the accent though `documents` stays the same.
//!
//! Beside what [`compose_all`] refuses, this refuses a key that is not a string and a key a mapping holds twice, as the compile does, and a document that expands past [`crate::yaml::MAX_NODES`] nodes. What a record's fields may hold is the compile's to check: `documents` differs wherever such a value does.

use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;
use std::rc::Rc;

use crate::json::{Writer, write_str};
use crate::lines::{self, line_for};
use crate::pyio::universal_newlines;
use crate::pyvalue::{Value, float_repr, str_repr};
use crate::yaml::{Node, NodeData, compose_all, spend};

pub const FORMAT: &str = "ams-spec-yaml/1";
pub const GLYPH_FILES_FORMAT: &str = "ams-spec-glyph-files/1";

/// A text the reader refuses, or whose value JSON cannot carry: the message and the line it names.
type Refusal = (String, Option<usize>);

/// The `ams-spec-yaml/1` document for `texts`, with a trailing newline.
pub fn read_texts(texts: &[String]) -> String {
    answer(FORMAT, texts, |w, text| {
        let json = documents(text)?;
        w.key("documents");
        w.raw(&json);
        Ok(())
    })
}

/// The `ams-spec-glyph-files/1` document for `texts`, with a trailing newline, as the module docs' **The font compile's files** says.
pub fn read_glyph_files(texts: &[String]) -> String {
    answer(GLYPH_FILES_FORMAT, texts, |w, text| {
        let documents = compose_all(text).map_err(|error| (error.message, error.line))?;
        let json = nodes_json(&documents)?;
        w.key("documents");
        w.raw(&json);
        w.key("shared_bitmaps");
        w.begin_array();
        for root in &documents {
            w.begin_array();
            for names in root.as_deref().map(shared_bitmaps).unwrap_or_default() {
                w.begin_array();
                for name in names {
                    w.str(name);
                }
                w.end_array();
            }
            w.end_array();
        }
        w.end_array();
        Ok(())
    })
}

/// A document of the format `format` with one entry a text: what `entry` writes of it, or its refusal. An `entry` that refuses has written nothing.
fn answer(
    format: &str,
    texts: &[String],
    entry: impl Fn(&mut Writer, &str) -> Result<(), Refusal>,
) -> String {
    let mut w = Writer::new();
    w.begin_object();
    w.key("format");
    w.str(format);
    w.key("texts");
    w.begin_array();
    for text in texts {
        w.begin_object();
        if let Err((message, line)) = entry(&mut w, text) {
            w.key("error");
            w.str(&message);
            w.key("line");
            w.opt_int(line);
        }
        w.end_object();
    }
    w.end_array();
    w.end_object();
    w.out.push('\n');
    w.out
}

/// A glyph file's documents as a JSON array.
fn nodes_json(documents: &[Option<Rc<Node>>]) -> Result<String, Refusal> {
    let mut out = String::from("[");
    for (position, root) in documents.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        match root {
            Some(root) => node_json(&mut out, root, &mut 0)?,
            None => out.push_str("null"),
        }
    }
    out.push(']');
    Ok(out)
}

fn node_json(out: &mut String, node: &Node, budget: &mut usize) -> Result<(), Refusal> {
    spend(budget, node.line).map_err(|error| (error.message, error.line))?;
    match &node.data {
        NodeData::Scalar {
            text,
            value: Value::Float(float),
        } => {
            out.push('[');
            out.push_str(&float_json(*float));
            out.push(',');
            write_str(out, text);
            out.push(']');
        }
        NodeData::Scalar { value, .. } => value_json(out, value)?,
        NodeData::Sequence(items) => {
            out.push('[');
            for (position, item) in items.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                node_json(out, item, budget)?;
            }
            out.push(']');
        }
        NodeData::Mapping(pairs) => {
            let mut seen: HashMap<&str, usize> = HashMap::new();
            out.push('{');
            for (position, (key, value)) in pairs.iter().enumerate() {
                let Some(name) = string_of(key) else {
                    return Err((
                        "a mapping has a key that is not a string".to_string(),
                        Some(key.line),
                    ));
                };
                if let Some(first) = seen.insert(name, key.line) {
                    return Err((
                        format!(
                            "the key {} is already in this mapping, at line {first}",
                            str_repr(name)
                        ),
                        Some(key.line),
                    ));
                }
                if position > 0 {
                    out.push(',');
                }
                write_str(out, name);
                out.push(':');
                node_json(out, value, budget)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

/// The string a node is, or None for any other node.
fn string_of(node: &Node) -> Option<&str> {
    match &node.data {
        NodeData::Scalar {
            value: Value::Str(text),
            ..
        } => Some(text),
        _ => None,
    }
}

/// The value a mapping gives the key `name`, or None for a node that is no mapping or holds no such key.
fn member<'n>(node: &'n Node, name: &str) -> Option<&'n Rc<Node>> {
    match &node.data {
        NodeData::Mapping(pairs) => pairs
            .iter()
            .find(|(key, _)| string_of(key) == Some(name))
            .map(|(_, value)| value),
        _ => None,
    }
}

/// The glyph names of a document that reach one `bitmap` node, for each such node more than one reaches, as the module docs order them.
fn shared_bitmaps(root: &Node) -> Vec<Vec<&str>> {
    let Some(NodeData::Mapping(records)) = member(root, "glyphs").map(|glyphs| &glyphs.data) else {
        return Vec::new();
    };
    let mut at: HashMap<*const Node, usize> = HashMap::new();
    let mut names: Vec<Vec<&str>> = Vec::new();
    for (key, record) in records {
        if let (Some(name), Some(bitmap)) = (string_of(key), member(record, "bitmap")) {
            let position = *at.entry(Rc::as_ptr(bitmap)).or_insert_with(|| {
                names.push(Vec::new());
                names.len() - 1
            });
            names[position].push(name);
        }
    }
    names.retain(|names| names.len() > 1);
    names
}

/// One text's documents as a JSON array, or why it has none JSON can carry.
fn documents(text: &str) -> Result<String, Refusal> {
    let text = universal_newlines(text);
    let read = lines::read(&text).map_err(|error| (error.message, error.line))?;
    if let Some((path, message)) = read.key_errors.first() {
        return Err((format!("{path}: {message}"), line_for(&read.lines, path)));
    }
    if !read.document {
        return Ok("[]".to_string());
    }
    let mut out = String::from("[");
    value_json(&mut out, &read.data)?;
    out.push(']');
    Ok(out)
}

fn value_json(out: &mut String, value: &Value) -> Result<(), Refusal> {
    match value {
        Value::None => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Int(int) => {
            let _ = write!(out, "{int}");
        }
        Value::Float(float) => out.push_str(&float_json(*float)),
        Value::Str(text) => write_str(out, text),
        Value::List(items) => {
            out.push('[');
            for (position, item) in items.iter().enumerate() {
                if position > 0 {
                    out.push(',');
                }
                value_json(out, item)?;
            }
            out.push(']');
        }
        Value::Dict(dict) => {
            let mut seen = HashSet::new();
            out.push('{');
            for (position, (key, item)) in dict.iter().enumerate() {
                let name = key_name(key)?;
                if !seen.insert(name.clone()) {
                    return Err((
                        format!(
                            "the mapping key {} is written as {} in JSON, as another key of its mapping is",
                            key.repr(),
                            str_repr(&name)
                        ),
                        None,
                    ));
                }
                if position > 0 {
                    out.push(',');
                }
                write_str(out, &name);
                out.push(':');
                value_json(out, item)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

/// A mapping key as Python's `json.dumps` writes it, or a refusal for a key of a type it is not written for here.
fn key_name(key: &Value) -> Result<String, Refusal> {
    match key {
        Value::Str(text) => Ok(text.clone()),
        Value::Int(int) => Ok(int.to_string()),
        Value::Bool(flag) => Ok(if *flag { "true" } else { "false" }.to_string()),
        Value::None => Ok("null".to_string()),
        other => Err((
            format!(
                "the mapping key {} is a {}, which JSON does not write as a key",
                other.repr(),
                other.type_name()
            ),
            None,
        )),
    }
}

fn float_json(float: f64) -> String {
    if float.is_nan() {
        "NaN".to_string()
    } else if float.is_infinite() {
        if float > 0.0 { "Infinity" } else { "-Infinity" }.to_string()
    } else {
        float_repr(float)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::yaml::MAX_NODES;

    fn answer(text: &str) -> Result<String, Refusal> {
        documents(text)
    }

    #[test]
    fn a_text_reads_to_its_documents() {
        assert_eq!(answer("").unwrap(), "[]");
        assert_eq!(answer("# a comment\n").unwrap(), "[]");
        assert_eq!(answer("---\n").unwrap(), "[null]");
        assert_eq!(
            answer("a: [1, -2, 0x10, true, null, ~, 'x']\n").unwrap(),
            r#"[{"a":[1,-2,16,true,null,null,"x"]}]"#
        );
        assert_eq!(
            answer("a: 1.5\nb: 1e20\nc: .inf\nd: -.inf\ne: .nan\nf: 2.0\n").unwrap(),
            r#"[{"a":1.5,"b":1e+20,"c":Infinity,"d":-Infinity,"e":NaN,"f":2.0}]"#
        );
        assert_eq!(answer("a:\r\n  b: c\r\n").unwrap(), r#"[{"a":{"b":"c"}}]"#);
        assert_eq!(answer("why: ·Pea\n").unwrap(), r#"[{"why":"\u00b7Pea"}]"#);
    }

    #[test]
    fn the_yaml_1_1_forms_are_strings() {
        assert_eq!(
            answer("[yes, on, 1_000, 1:30, 2001-12-14, <<]\n").unwrap(),
            r#"[["yes","on","1_000","1:30","2001-12-14","<<"]]"#
        );
    }

    #[test]
    fn keys_are_written_as_python_writes_them() {
        assert_eq!(
            answer("{a: 1, 2: 2, true: 3, null: 4}\n").unwrap(),
            r#"[{"a":1,"2":2,"true":3,"null":4}]"#
        );
        let (message, _) = answer("{1.5: a}\n").unwrap_err();
        assert!(message.contains("is a float"), "{message}");
        let (message, _) = answer("{1: a, '1': b}\n").unwrap_err();
        assert!(
            message.contains("as another key of its mapping is"),
            "{message}"
        );
    }

    #[test]
    fn the_reader_refuses_what_the_loader_refuses() {
        for (text, line) in [
            ("a: 1\na: 2\n", Some(2)),
            ("a: 010\n", Some(1)),
            ("a: !!str 1\n", Some(1)),
            ("%YAML 1.2\n---\na: 1\n", Some(1)),
            ("a: 1\n---\nb: 2\n", Some(2)),
            ("a: [1\n", Some(2)),
        ] {
            let (message, at) = answer(text).unwrap_err();
            assert!(!message.is_empty());
            assert_eq!(at, line, "{text:?}: {message}");
        }
        let (message, line) = answer("a:\n  ? [1, 2]\n  : b\n").unwrap_err();
        assert!(message.contains("keys must be strings"), "{message}");
        assert_eq!(line, Some(2));
    }

    #[test]
    fn the_document_lists_every_text_in_order() {
        let texts = vec!["a: 1\n".to_string(), "a: 1\na: 1\n".to_string()];
        let written = read_texts(&texts);
        assert!(written.starts_with(
            r#"{"format":"ams-spec-yaml/1","texts":[{"documents":[{"a":1}]},{"error":"#
        ));
        assert!(written.ends_with("}]}\n"));
    }

    /// One text's entry of [`read_glyph_files`], parsed.
    fn glyph_file(text: &str) -> serde_json::Value {
        let written = read_glyph_files(&[text.to_string()]);
        let mut document: serde_json::Value = serde_json::from_str(&written).unwrap();
        assert_eq!(document["format"], GLYPH_FILES_FORMAT);
        document["texts"][0].take()
    }

    #[test]
    fn a_glyph_file_reads_to_every_document_with_its_floats_as_written() {
        assert_eq!(
            glyph_file(
                "metadata: {version: 17.100, x: 0x10}\n---\n---\nglyphs: {'5': {bitmap: ['#']}}\n"
            ),
            serde_json::json!({
                "documents": [
                    {"metadata": {"version": [17.1, "17.100"], "x": 16}},
                    null,
                    {"glyphs": {"5": {"bitmap": ["#"]}}},
                ],
                "shared_bitmaps": [[], [], []],
            })
        );
        assert_eq!(
            glyph_file(""),
            serde_json::json!({"documents": [], "shared_bitmaps": []})
        );
    }

    /// The names follow the node, through an alias of the bitmap, of the whole record or of one inside another anchor, and never the rows: a copy shares nothing. An anchor's name and an alias of anything but a bitmap say nothing here.
    #[test]
    fn the_records_that_reach_one_bitmap_are_named_together() {
        let shared = |text: &str| glyph_file(text)["shared_bitmaps"].take();
        let marks = |acute: &str, anchor: &str| {
            format!(
                "glyphs:\n  grave: {{bitmap: &{anchor} ['# ', ' #']}}\n  acute: &R {{bitmap: [' #']}}\n  uni0300: {{bitmap: *{anchor}, is_mark: true}}\n  uni0301: {acute}\n"
            )
        };
        assert_eq!(
            shared(&marks("*R", "GRAVE")),
            serde_json::json!([[["grave", "uni0300"], ["acute", "uni0301"]]])
        );
        assert_eq!(shared(&marks("*R", "OTHER")), shared(&marks("*R", "GRAVE")));
        assert_eq!(
            shared(&marks("{bitmap: [' #']}", "GRAVE")),
            serde_json::json!([[["grave", "uni0300"]]])
        );
        assert_eq!(
            shared(
                "glyphs:\n  a: {bitmap: ['#'], kerning: &K [x]}\n  b: {bitmap: ['#'], kerning: *K}\n"
            ),
            serde_json::json!([[]])
        );
        // An anchor holds within its document, so two documents share nothing with each other, and each keeps its own list, an empty document among them.
        assert_eq!(
            shared(
                "glyphs: {a: {bitmap: &A ['#']}, b: {bitmap: *A}}\n---\n---\nglyphs: {c: {bitmap: &A ['#']}, d: {bitmap: *A}}\n"
            ),
            serde_json::json!([[["a", "b"]], [], [["c", "d"]]])
        );
        for text in [
            "[1]\n",
            "glyphs:\n",
            "glyphs: [a]\n",
            "glyphs: {a: }\n",
            "a: 97\n",
        ] {
            assert_eq!(shared(text), serde_json::json!([[]]), "{text:?}");
        }
    }

    /// A float's form is no other value's: not the mapping's or the list's that spells the same parts, whose own float is written as one again.
    #[test]
    fn a_float_is_written_as_no_other_value_is() {
        let written = |value: &str| read_glyph_files(&[format!("version: {value}\n")]);
        let float = written("17.009");
        for other in [
            "{float: '17.009'}",
            "{'17.009': 17.009}",
            "[17.009, '17.009']",
            "['17.009', '17.009']",
            "'17.009'",
            "17.0090",
        ] {
            assert_ne!(written(other), float, "{other}");
        }
    }

    /// A document's aliases expand it to at most [`MAX_NODES`] nodes, counted over the whole document, through lists and mappings alike: each item here is far below the limit, and too many of them together are refused. Another document of the text has a count of its own.
    #[test]
    fn a_glyph_file_that_expands_past_the_limit_is_refused() {
        let document = |form: &str, copies: usize| {
            let thousand = vec!["1"; 1_000].join(", ");
            let copies: Vec<String> = (0..copies)
                .map(|at| match form {
                    "list" => "*K".to_string(),
                    _ => format!("k{at}: *K"),
                })
                .collect();
            let copies = copies.join(", ");
            match form {
                "list" => format!("one: &K [{thousand}]\nall: [{copies}]\n"),
                _ => format!("one: &K [{thousand}]\nall: {{{copies}}}\n"),
            }
        };
        for form in ["list", "mapping"] {
            let fits = document(form, 150);
            assert!(glyph_file(&fits).get("error").is_none(), "{form}");
            assert!(
                glyph_file(&format!("{fits}---\n{fits}"))
                    .get("error")
                    .is_none(),
                "{form}"
            );
            let entry = glyph_file(&document(form, 250));
            assert_eq!(
                entry["error"],
                format!("the document's aliases expand it past {MAX_NODES} nodes"),
                "{form}"
            );
            assert!(entry["line"].is_number() && entry.get("documents").is_none());
        }
    }

    #[test]
    fn a_glyph_file_the_compile_refuses_to_read_is_refused() {
        for (text, line) in [
            ("glyphs:\n  A: {bitmap: ['##']}\n  A: {bitmap: ['#']}\n", 3),
            ("glyphs:\n  A: {top_mark_y: 011}\n", 2),
            ("glyphs:\n  5: {bitmap: ['#']}\n", 2),
            ("a: 1\n---\nb: !!str 2\n", 3),
            ("glyphs:\n  A: {bitmap: *NONE}\n", 2),
        ] {
            let entry = glyph_file(text);
            assert!(entry["error"].is_string(), "{text:?}: {entry}");
            assert_eq!(entry["line"], line, "{text:?}: {entry}");
            assert!(entry.get("documents").is_none(), "{text:?}: {entry}");
        }
    }
}
