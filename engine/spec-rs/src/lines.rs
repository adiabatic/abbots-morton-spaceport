//! A file's document and the line index the loader's issues cite: every key path mapped to the line it starts on, the written path of each key whose value prints differently (`0x10:` is checked as `16`), and a "keys must be strings" error for each collection used as a key, in which case the document is not built.
//!
//! The walk that builds the index visits every node of the document's expansion through its aliases before the document is built, so it is the walk that refuses a key its mapping already holds and a document that expands past [`crate::yaml::MAX_NODES`] nodes.

use std::cell::OnceCell;
use std::rc::Rc;

pub use crate::ordered::OrderedMap;
use crate::pyvalue::{Dict, Value, str_repr, strip};
use crate::yaml::{Node, NodeData, YamlError, compose, construct, duplicate, spend};

/// The message prefix of a non-string key.
pub const KEY_TYPE_ERROR: &str = "keys must be strings";

/// A read file: whether it holds a document, its document (None when it holds none, or when a key was a collection) and its line index.
#[derive(Clone, Debug, Default)]
pub struct Read {
    pub document: bool,
    pub data: Value,
    pub lines: OrderedMap<usize>,
    pub key_paths: OrderedMap<String>,
    pub key_errors: Vec<(String, String)>,
}

/// The text a walk cites collection keys from, with the byte offset of each character, built at the first collection key.
struct Source<'a> {
    text: &'a str,
    offsets: OnceCell<Vec<usize>>,
}

impl Source<'_> {
    /// The text from character `start` up to character `end`.
    fn span(&self, start: usize, end: usize) -> &str {
        let offsets = self.offsets.get_or_init(|| {
            self.text
                .char_indices()
                .map(|(offset, _)| offset)
                .chain([self.text.len()])
                .collect()
        });
        let at = |index: usize| offsets[index.min(offsets.len() - 1)];
        &self.text[at(start)..at(end.max(start))]
    }
}

/// Reads one text.
pub fn read(text: &str) -> Result<Read, YamlError> {
    let mut read = Read::default();
    let Some(root) = compose(text)? else {
        return Ok(read);
    };
    read.document = true;
    let source = Source {
        text,
        offsets: OnceCell::new(),
    };
    walk(&mut read, &source, &root, "", "", &mut 0)?;
    if read.key_errors.is_empty() {
        read.data = construct(&root);
    }
    Ok(read)
}

fn join_key(path: &str, key: &str) -> String {
    if path.is_empty() {
        key.to_string()
    } else {
        format!("{path}.{key}")
    }
}

fn walk(
    read: &mut Read,
    source: &Source,
    node: &Rc<Node>,
    path: &str,
    check_path: &str,
    budget: &mut usize,
) -> Result<(), YamlError> {
    spend(budget, node.line)?;
    read.lines.setdefault(path.to_string(), node.line);
    if check_path != path {
        read.key_paths
            .insert(check_path.to_string(), path.to_string());
    }
    match &node.data {
        NodeData::Mapping(pairs) => {
            let mut seen = Dict::new();
            for (key_node, value_node) in pairs {
                spend(budget, key_node.line)?;
                let (spelling, key) = match &key_node.data {
                    NodeData::Scalar { text, value } => {
                        if let Some(&Value::Int(first)) = seen.get_value(value) {
                            return Err(duplicate(value, first as usize, key_node.line).at(path));
                        }
                        seen.insert(value.clone(), Value::Int(key_node.line as i64));
                        (text.clone(), value.py_str())
                    }
                    _ => {
                        let spelling = strip(source.span(key_node.start, key_node.end)).to_string();
                        read.key_errors.push((
                            join_key(path, &spelling),
                            format!(
                                "{KEY_TYPE_ERROR}, got collection key {}",
                                str_repr(&spelling)
                            ),
                        ));
                        (spelling.clone(), spelling)
                    }
                };
                let child = join_key(path, &spelling);
                let check_child = join_key(check_path, &key);
                read.lines.insert(child.clone(), key_node.line);
                walk(read, source, value_node, &child, &check_child, budget)?;
            }
        }
        NodeData::Sequence(items) => {
            for (position, item) in items.iter().enumerate() {
                walk(
                    read,
                    source,
                    item,
                    &format!("{path}[{position}]"),
                    &format!("{check_path}[{position}]"),
                    budget,
                )?;
            }
        }
        NodeData::Scalar { .. } => {}
    }
    Ok(())
}

/// The line of the longest prefix of `path` the index holds, trimming one `.key` or `[N]` at a time, and the document's line when none is held.
pub fn line_for(lines: &OrderedMap<usize>, path: &str) -> Option<usize> {
    let mut candidate = path.to_string();
    while !candidate.is_empty() {
        if let Some(&line) = lines.get(&candidate) {
            return Some(line);
        }
        let trimmed = trim_last(&candidate);
        if trimmed == candidate {
            break;
        }
        candidate = trimmed;
    }
    lines.get("").copied()
}

/// The path without its last `.key` or `[N]`.
fn trim_last(candidate: &str) -> String {
    if let Some(open) = candidate.strip_suffix(']').and_then(|rest| rest.rfind('['))
        && candidate[open + 1..candidate.len() - 1]
            .chars()
            .all(|ch| ch.is_ascii_digit())
        && candidate.len() > open + 2
    {
        return candidate[..open].to_string();
    }
    match candidate.rfind('.') {
        Some(dot) if dot + 1 < candidate.len() && !candidate[dot + 1..].contains(['[', ']']) => {
            candidate[..dot].to_string()
        }
        _ => candidate.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trimming_removes_one_trailing_segment() {
        assert_eq!(trim_last("a.b[3]"), "a.b");
        assert_eq!(trim_last("a.b"), "a");
        assert_eq!(trim_last("a"), "a");
        assert_eq!(trim_last("[0]"), "");
        assert_eq!(trim_last("a.b]"), "a.b]");
    }

    #[test]
    fn every_key_and_item_has_its_line() {
        let read =
            read("rune: qsIt\nstances:\n  sole:\n    bitmap:\n    - '#'\n    - '#'\n0x10: x\n")
                .unwrap();
        assert_eq!(read.lines.get("stances.sole.bitmap[1]"), Some(&6));
        assert_eq!(read.lines.get("0x10"), Some(&7));
        assert_eq!(read.key_paths.get("16").map(String::as_str), Some("0x10"));
        assert_eq!(line_for(&read.lines, "stances.sole.surface.exits"), Some(3));
        assert_eq!(line_for(&read.lines, "policy"), Some(1));
        let keyed = super::read("a:\n  ? [x]\n  : 1\n").unwrap();
        assert_eq!(
            keyed.key_errors,
            vec![(
                "a.[x]".to_string(),
                "keys must be strings, got collection key '[x]'".to_string()
            )]
        );
        assert!(keyed.data.is_none());
    }

    #[test]
    fn a_key_twice_is_refused_at_its_mapping() {
        let error = read("a: 1\nb:\n  c: 1\n  d: 2\n  0x1: 3\n  1.0: 4\n").unwrap_err();
        assert_eq!(
            (error.message.as_str(), error.line, error.path.as_str()),
            (
                "the key 1.0 is already in this mapping, at line 5",
                Some(6),
                "b"
            )
        );
        let error = read("a: 1\nb: 2\na: 3\n").unwrap_err();
        assert_eq!((error.line, error.path.as_str()), (Some(3), ""));
        let error = read("a:\n- x: 1\n  x: 2\n").unwrap_err();
        assert_eq!(error.path, "a[0]");
        let flat: String = (0..60_000).map(|key| format!("k{key}: {key}\n")).collect();
        assert_eq!(read(&flat).unwrap().lines.len(), 60_001);
        let numbers: String = (0..60_000).map(|key| format!("{key}: x\n")).collect();
        let error = read(&format!("{numbers}5.0: y\n")).unwrap_err();
        assert_eq!(error.line, Some(60_001));
    }
}
