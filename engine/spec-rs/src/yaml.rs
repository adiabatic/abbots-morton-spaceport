//! The YAML reader: `saphyr-parser`'s event stream composed into a node tree with each node's line, and each scalar typed by the YAML 1.2 core schema as `saphyr` types it (`Scalar::parse_from_cow_and_metadata`). A plain scalar is null (`~`, `null`, empty), a boolean (`true`, `false` in three casings), an integer (decimal, `0x` hexadecimal, `0o` octal) or a float (`.inf`, `.nan`, decimal with an optional exponent), and a string otherwise; a quoted scalar is a string. The YAML 1.1 forms a YAML 1.1 reader types (`yes`/`no`/`on`/`off`, `1_000`, `1:30`, timestamps, `<<` merge keys) are strings here.
//!
//! [`compose`] refuses what YAML 1.1 and 1.2 read differently or the store never writes: a plain integer with a leading zero (`017`, octal 15 in YAML 1.1 and 17 in 1.2), an integer outside the 64-bit range, a tag on any node (`!!str`, `!local`) and a `%` directive. It refuses, too, a second document, a document nested past [`MAX_DEPTH`] levels and an alias to a collection that holds it, and [`crate::lines::read`] refuses a key a mapping already holds and a document whose aliases expand past [`MAX_NODES`] nodes. Each is a [`YamlError`] at a line, as is any syntax error the parser reports, so no input ends the process.
//!
//! An alias is the node its anchor names, so the line index walks an aliased node at the anchor's lines.
//!
//! [`compose_all`] reads a stream of `---`-separated documents, for a reader of files that may hold several (the font compile's glyph files, `engine/build-rs/src/font_data.rs`), and refuses in each document what [`compose`] refuses in its one.

use std::borrow::Cow;
use std::collections::HashMap;
use std::rc::Rc;

use saphyr::Scalar;
use saphyr_parser::{Event, Parser, ScalarStyle, Span, Tag};

use crate::pyvalue::{Value, str_repr};

/// The deepest nesting of collections a document may have.
pub const MAX_DEPTH: usize = 1000;
/// The most nodes a document may expand to through its aliases, a key counted as a node: about a hundred times the store's largest file, so a hostile one costs the line index tens of megabytes at most.
pub const MAX_NODES: usize = 200_000;

/// Why a text is not a document the loader reads: the message, the line (1-based) it is at, and the key path of the mapping it names, empty for the document or for no mapping.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct YamlError {
    pub message: String,
    pub line: Option<usize>,
    pub path: String,
}

impl YamlError {
    pub fn new(message: impl Into<String>, line: Option<usize>) -> Self {
        YamlError {
            message: message.into(),
            line,
            path: String::new(),
        }
    }

    /// The error, naming the mapping at a key path.
    pub fn at(self, path: &str) -> Self {
        YamlError {
            path: path.to_string(),
            ..self
        }
    }
}

impl std::fmt::Display for YamlError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

/// A composed node: its first line, its span in characters, and its content.
#[derive(Debug)]
pub struct Node {
    pub line: usize,
    pub start: usize,
    pub end: usize,
    pub data: NodeData,
}

#[derive(Debug)]
pub enum NodeData {
    /// A scalar's text as written (without quotes) and its typed value.
    Scalar {
        text: String,
        value: Value,
    },
    Sequence(Vec<Rc<Node>>),
    Mapping(Vec<(Rc<Node>, Rc<Node>)>),
}

enum Frame {
    Sequence {
        span: Span,
        anchor: usize,
        items: Vec<Rc<Node>>,
    },
    Mapping {
        span: Span,
        anchor: usize,
        pairs: Vec<(Rc<Node>, Rc<Node>)>,
        key: Option<Rc<Node>>,
    },
}

/// The typed value of one untagged scalar, as the YAML 1.2 core schema reads it.
pub fn scalar_value(text: &str, style: ScalarStyle) -> Value {
    match Scalar::parse_from_cow_and_metadata(Cow::Borrowed(text), style, None) {
        Some(Scalar::Null) => Value::None,
        Some(Scalar::Boolean(flag)) => Value::Bool(flag),
        Some(Scalar::Integer(int)) => Value::Int(int),
        Some(Scalar::FloatingPoint(float)) => Value::Float(float.into_inner()),
        Some(Scalar::String(_)) | None => Value::str(text),
    }
}

/// The value a plain scalar reads to.
pub fn plain_value(text: &str) -> Value {
    scalar_value(text, ScalarStyle::Plain)
}

/// Refuses a plain integer the two YAML versions read differently: one with a leading zero, and one outside the 64-bit range, which YAML 1.2 does not read as an integer.
fn check_integer(text: &str, value: &Value, line: usize) -> Result<(), YamlError> {
    let digits = text.strip_prefix(['-', '+']).unwrap_or(text);
    let decimal = !digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit());
    if decimal && digits.len() > 1 && digits.starts_with('0') {
        return Err(YamlError::new(
            format!(
                "the integer {text} has a leading zero: write it without leading zeros, or quoted if a string is meant"
            ),
            Some(line),
        ));
    }
    let radix = |prefix: &str, digit: fn(&u8) -> bool| {
        text.strip_prefix(prefix)
            .is_some_and(|rest| !rest.is_empty() && rest.as_bytes().iter().all(digit))
    };
    let integer = decimal
        || radix("0x", u8::is_ascii_hexdigit)
        || radix("0o", |byte| (b'0'..=b'7').contains(byte));
    if integer && !matches!(value, Value::Int(_)) {
        return Err(YamlError::new(
            format!("the integer {text} is outside the 64-bit range"),
            Some(line),
        ));
    }
    Ok(())
}

/// Refuses a tag on a node.
fn check_tag(tag: Option<&Cow<'_, Tag>>, line: usize) -> Result<(), YamlError> {
    let Some(tag) = tag else {
        return Ok(());
    };
    let written = match tag.handle.as_str() {
        "tag:yaml.org,2002:" => format!("!!{}", tag.suffix),
        handle if handle.starts_with('!') || tag.suffix.starts_with('!') => {
            format!("{handle}{}", tag.suffix)
        }
        handle => format!("!<{handle}{}>", tag.suffix),
    };
    Err(YamlError::new(
        format!("the tag {written} is not allowed: write the value without it"),
        Some(line),
    ))
}

/// Refuses a `%` directive in the text before a document's `---`: the characters from `from`, where the previous document ended (0 for the first), to `start`, where the `---` starts.
fn check_directives(text: &str, from: usize, start: usize) -> Result<(), YamlError> {
    let lines_before = text.chars().take(from).filter(|ch| *ch == '\n').count();
    let preamble: String = text
        .chars()
        .skip(from)
        .take(start.saturating_sub(from))
        .collect();
    for (number, line) in preamble.lines().enumerate() {
        let line = line.trim_start_matches('\u{feff}');
        if line.starts_with('%') {
            return Err(YamlError::new(
                format!(
                    "the directive {} is not allowed: remove it",
                    str_repr(line.trim_end())
                ),
                Some(lines_before + number + 1),
            ));
        }
    }
    Ok(())
}

/// Composes a text's one document, or None for a text that holds none.
pub fn compose(text: &str) -> Result<Option<Rc<Node>>, YamlError> {
    Ok(compose_stream(text, true)?.into_iter().next().flatten())
}

/// Composes every document of a text, in order, each None for an empty one, where [`compose`] refuses a second. An anchor names a node of its own document only. Each document is refused as [`compose`] refuses one.
pub fn compose_all(text: &str) -> Result<Vec<Option<Rc<Node>>>, YamlError> {
    compose_stream(text, false)
}

/// The documents of a text, refusing a second one when `single`.
fn compose_stream(text: &str, single: bool) -> Result<Vec<Option<Rc<Node>>>, YamlError> {
    let mut stack: Vec<Frame> = Vec::new();
    let mut anchors: HashMap<usize, Rc<Node>> = HashMap::new();
    let mut documents: Vec<Option<Rc<Node>>> = Vec::new();
    let mut previous_end = 0;
    for item in Parser::new_from_str(text) {
        let (event, span) =
            item.map_err(|error| YamlError::new(error.info(), Some(error.marker().line())))?;
        let line = span.start.line();
        let node = match event {
            Event::DocumentStart(explicit) => {
                if single && !documents.is_empty() {
                    return Err(YamlError::new(
                        "a file holds one YAML document, and this is a second",
                        Some(line),
                    ));
                }
                if explicit {
                    check_directives(text, previous_end, span.start.index())?;
                }
                anchors.clear();
                documents.push(None);
                continue;
            }
            Event::DocumentEnd => {
                previous_end = span.end.index();
                continue;
            }
            Event::Scalar(scalar, style, anchor, tag) => {
                check_tag(tag.as_ref(), line)?;
                let value = scalar_value(&scalar, style);
                if style == ScalarStyle::Plain {
                    check_integer(&scalar, &value, line)?;
                }
                let node = Rc::new(Node {
                    line,
                    start: span.start.index(),
                    end: span.end.index(),
                    data: NodeData::Scalar {
                        text: scalar.into_owned(),
                        value,
                    },
                });
                if anchor > 0 {
                    anchors.insert(anchor, node.clone());
                }
                node
            }
            Event::SequenceStart(anchor, ref tag) | Event::MappingStart(anchor, ref tag) => {
                check_tag(tag.as_ref(), line)?;
                if stack.len() >= MAX_DEPTH {
                    return Err(YamlError::new(
                        format!("the document nests deeper than {MAX_DEPTH} levels"),
                        Some(line),
                    ));
                }
                stack.push(if matches!(event, Event::SequenceStart(..)) {
                    Frame::Sequence {
                        span,
                        anchor,
                        items: Vec::new(),
                    }
                } else {
                    Frame::Mapping {
                        span,
                        anchor,
                        pairs: Vec::new(),
                        key: None,
                    }
                });
                continue;
            }
            Event::SequenceEnd | Event::MappingEnd => {
                let (start, anchor, data) = match stack.pop() {
                    Some(Frame::Sequence {
                        span,
                        anchor,
                        items,
                    }) => (span.start, anchor, NodeData::Sequence(items)),
                    Some(Frame::Mapping {
                        span,
                        anchor,
                        pairs,
                        ..
                    }) => (span.start, anchor, NodeData::Mapping(pairs)),
                    None => continue,
                };
                let node = Rc::new(Node {
                    line: start.line(),
                    start: start.index(),
                    end: span.end.index(),
                    data,
                });
                if anchor > 0 {
                    anchors.insert(anchor, node.clone());
                }
                node
            }
            Event::Alias(anchor) => match anchors.get(&anchor) {
                Some(node) => node.clone(),
                None => {
                    return Err(YamlError::new(
                        if single {
                            "an alias names a collection that holds it"
                        } else {
                            "an alias names a collection that holds it, or an anchor of another document"
                        },
                        Some(line),
                    ));
                }
            },
            _ => continue,
        };
        match stack.last_mut() {
            None => {
                if let Some(slot) = documents.last_mut() {
                    *slot = Some(node);
                }
            }
            Some(Frame::Sequence { items, .. }) => items.push(node),
            Some(Frame::Mapping { pairs, key, .. }) => match key.take() {
                None => *key = Some(node),
                Some(key_node) => pairs.push((key_node, node)),
            },
        }
    }
    Ok(documents)
}

/// Counts one more node of a document's expansion, refusing the one past [`MAX_NODES`].
pub fn spend(budget: &mut usize, line: usize) -> Result<(), YamlError> {
    *budget += 1;
    if *budget > MAX_NODES {
        return Err(YamlError::new(
            format!("the document's aliases expand it past {MAX_NODES} nodes"),
            Some(line),
        ));
    }
    Ok(())
}

/// Builds a node's value. [`crate::lines::read`] walks the node first, spending a node of the [`MAX_NODES`] budget on every node this visits and refusing a key its mapping already holds.
pub fn construct(node: &Node) -> Value {
    match &node.data {
        NodeData::Scalar { value, .. } => value.clone(),
        NodeData::Sequence(items) => {
            Value::List(items.iter().map(|item| construct(item)).collect())
        }
        NodeData::Mapping(pairs) => Value::Dict(
            pairs
                .iter()
                .map(|(key, value)| (construct(key), construct(value)))
                .collect(),
        ),
    }
}

/// The error for a key a mapping holds twice.
pub fn duplicate(key: &Value, first: usize, line: usize) -> YamlError {
    YamlError::new(
        format!(
            "the key {} is already in this mapping, at line {first}",
            key.repr()
        ),
        Some(line),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn load(text: &str) -> Result<Value, YamlError> {
        Ok(compose(text)?.map_or(Value::None, |node| construct(&node)))
    }

    fn refusal(text: &str) -> (String, Option<usize>) {
        let error = load(text).unwrap_err();
        (error.message, error.line)
    }

    #[test]
    fn scalars_read_by_the_yaml_1_2_core_schema() {
        let value = load("[0x20, 0o17, 17, -3, +4, 0, -0, 1.5, 01.5, .inf, ~, null, '', true, False, yes, on, '017', 1_000, 1:30, 2001-12-14, -0x10, 'x', 9223372036854775807, -9223372036854775808]").unwrap();
        assert_eq!(
            value.repr(),
            "[32, 15, 17, -3, 4, 0, 0, 1.5, 1.5, inf, None, None, '', True, False, 'yes', 'on', '017', '1_000', '1:30', '2001-12-14', '-0x10', 'x', 9223372036854775807, -9223372036854775808]"
        );
    }

    #[test]
    fn nodes_carry_their_lines_and_aliases_their_anchors() {
        let node = compose("a: &shared\n  b: 1\nc:\n- *shared\n")
            .unwrap()
            .unwrap();
        let NodeData::Mapping(pairs) = &node.data else {
            panic!()
        };
        assert_eq!(pairs[0].0.line, 1);
        assert_eq!(pairs[0].1.line, 1);
        let NodeData::Sequence(items) = &pairs[1].1.data else {
            panic!()
        };
        assert!(Rc::ptr_eq(&items[0], &pairs[0].1));
        assert_eq!(
            load("a: &shared\n  b: 1\nc:\n- *shared\n").unwrap().repr(),
            "{'a': {'b': 1}, 'c': [{'b': 1}]}"
        );
    }

    #[test]
    fn what_the_two_yaml_versions_read_differently_is_refused() {
        assert_eq!(
            refusal("a: 1\nb: [2, -017]\n"),
            (
                "the integer -017 has a leading zero: write it without leading zeros, or quoted if a string is meant".into(),
                Some(2)
            )
        );
        assert_eq!(refusal("a: 00\n").1, Some(1));
        assert_eq!(
            refusal("a:\n  b: 9223372036854775808\n"),
            (
                "the integer 9223372036854775808 is outside the 64-bit range".into(),
                Some(2)
            )
        );
        assert!(refusal("a: 0x10000000000000000\n").0.contains("64-bit"));
        assert!(refusal("a: -9223372036854775809\n").0.contains("64-bit"));
        assert_eq!(
            refusal("a: !!int 3\n"),
            (
                "the tag !!int is not allowed: write the value without it".into(),
                Some(1)
            )
        );
        assert!(refusal("a: !!str 3\n").0.contains("!!str"));
        assert!(refusal("a: !local x\n").0.contains("!local"));
        assert!(refusal("a: ! x\n").0.contains("the tag !"));
        assert!(refusal("a:\n  b: !!map\n    c: 1\n").0.contains("!!map"));
        assert!(refusal("- !!seq [1]\n").0.contains("!!seq"));
        assert_eq!(
            refusal("# a comment\n%YAML 1.2\n---\na: 1\n"),
            (
                "the directive '%YAML 1.2' is not allowed: remove it".into(),
                Some(2)
            )
        );
        assert!(
            refusal("%TAG !e! tag:example.com,2000:\n---\na: 1\n")
                .0
                .contains("%TAG")
        );
        assert_eq!(
            load("---\na: \"x\n  %y\"\n").unwrap().repr(),
            "{'a': 'x %y'}"
        );
    }

    /// Every document of a stream, an empty one as None, each with anchors of its own; a directive between two documents is refused at its line, and each document as [`compose`] refuses one.
    #[test]
    fn a_stream_composes_into_its_documents() {
        let documents = compose_all("a: &x 1\nb: *x\n---\n---\nc: [2]\n").unwrap();
        let values: Vec<String> = documents
            .iter()
            .map(|document| {
                document
                    .as_ref()
                    .map_or(Value::None, |node| construct(node))
                    .repr()
            })
            .collect();
        assert_eq!(values, ["{'a': 1, 'b': 1}", "None", "{'c': [2]}"]);
        assert!(compose_all("").unwrap().is_empty());
        assert_eq!(
            compose_all("a: &x 1\n---\nb: *x\n").unwrap_err().message,
            "an alias names a collection that holds it, or an anchor of another document"
        );
        let error = compose_all("a: 1\n...\n%YAML 1.2\n---\nb: 2\n").unwrap_err();
        assert_eq!(
            (error.message.as_str(), error.line),
            (
                "the directive '%YAML 1.2' is not allowed: remove it",
                Some(3)
            )
        );
        assert!(
            compose_all("a: 1\n---\nb: 017\n")
                .unwrap_err()
                .message
                .contains("leading zero")
        );
        assert!(
            compose("a: 1\n---\nb: 2\n")
                .unwrap_err()
                .message
                .contains("second")
        );
    }

    #[test]
    fn hostile_input_is_refused_cleanly() {
        let deep = format!("{}x", "- ".repeat(MAX_DEPTH + 5));
        assert!(load(&deep).unwrap_err().message.contains("nests deeper"));
        let flow = format!("{}{}", "[".repeat(300), "]".repeat(300));
        assert!(load(&flow).is_err());
        assert!(load("a: [*nope]\n").is_err());
        assert!(load("a: 1\n---\nb: 2\n").is_err());
        assert!(load("a: [\n").is_err());
    }
}
