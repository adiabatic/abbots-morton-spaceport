//! The schema check: Draft 2020-12 validation over the closed keyword vocabulary of the JSON Schema files under `engine/schema/`, with strict integers (a `bool` or a `float` is never an `integer`) and every error adapted to the YAML key path and message the loader reports.
//!
//! Errors come in this order: each schema's keywords in the order the file writes them, a mapping's properties in the schema's order and its extra keys in the document's.
//!
//! The contract check that runs before any document: the closed vocabulary (`KEYWORDS`, beside the keywords it reads past, `IGNORED`), the five types, `$id` and `$schema` at the root only, Draft 2020-12 as the dialect, and root-local `$ref`s that name a schema. [`meta_problem`] checks the shapes of the keywords in the vocabulary where the Draft 2020-12 meta-schema would refuse them.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value as J};

use crate::lines::KEY_TYPE_ERROR;
use crate::pyvalue::{PyErr, Value, float_repr, str_list_repr, str_repr};
use regex::Regex;

const KEYWORDS: &[&str] = &[
    "type",
    "enum",
    "const",
    "pattern",
    "minimum",
    "items",
    "minItems",
    "maxItems",
    "minProperties",
    "properties",
    "patternProperties",
    "additionalProperties",
    "required",
    "propertyNames",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "if",
    "then",
    "$ref",
    "$defs",
];
const IGNORED: &[&str] = &["$schema", "$id", "title", "description"];
const TYPES: &[&str] = &["object", "array", "string", "integer", "boolean"];
const SCHEMA_MAPS: &[&str] = &["$defs", "properties", "patternProperties"];
const SCHEMA_ARRAYS: &[&str] = &["allOf", "anyOf", "oneOf"];
const SCHEMA_VALUES: &[&str] = &[
    "items",
    "additionalProperties",
    "propertyNames",
    "not",
    "if",
    "then",
];
const DRAFT_2020_12: &str = "https://json-schema.org/draft/2020-12/schema";

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
enum Part {
    Key(String),
    Index(usize),
}

/// One schema file, checked against the contract and ready to validate documents.
#[derive(Debug)]
pub struct Schema {
    name: String,
    root: J,
    entry: J,
    patterns: HashMap<String, Regex>,
}

/// A validator over one schema: the file's root, or one of its `$defs` (`for_definition`).
pub struct Checker<'s> {
    schema: &'s Schema,
    entry: std::borrow::Cow<'s, J>,
}

struct Failure<'s> {
    path: Vec<Part>,
    keyword: Option<&'s str>,
    limit: Option<&'s J>,
    instance: Value,
    schema: Option<&'s Map<String, J>>,
}

enum Sink<'s> {
    Probe(bool),
    Collect(Vec<Failure<'s>>),
}

impl<'s> Sink<'s> {
    fn done(&self) -> bool {
        matches!(self, Sink::Probe(true))
    }

    fn fail(
        &mut self,
        path: &[Part],
        keyword: Option<&'s str>,
        limit: Option<&'s J>,
        instance: &Value,
        schema: Option<&'s Map<String, J>>,
    ) {
        match self {
            Sink::Probe(failed) => *failed = true,
            Sink::Collect(failures) => failures.push(Failure {
                path: path.to_vec(),
                keyword,
                limit,
                instance: instance.clone(),
                schema,
            }),
        }
    }
}

impl Schema {
    /// Reads, parses and contract-checks one schema file, refusing with an `OSError` for a missing file and a `ValueError` for a contract violation.
    pub fn load(path: &std::path::Path, label: &str, name: &str) -> Result<Schema, PyErr> {
        let text = crate::pyio::read_text(path, label)?;
        let root: J = serde_json::from_str(&text)
            .map_err(|error| PyErr::new("JSONDecodeError", format!("{name}: {error}")))?;
        Schema::new(root, name)
    }

    /// Contract-checks a parsed schema, named `name` in its errors.
    pub fn new(root: J, name: &str) -> Result<Schema, PyErr> {
        let mut entry = root.clone();
        if let J::Object(map) = &mut entry {
            map.shift_remove("$schema");
        }
        let mut schema = Schema {
            name: name.to_string(),
            root,
            entry,
            patterns: HashMap::new(),
        };
        schema.check_contract()?;
        Ok(schema)
    }

    fn contract_error(&self, message: String) -> PyErr {
        PyErr::value_error(format!("{}: {message}", self.name))
    }

    fn check_contract(&mut self) -> Result<(), PyErr> {
        let mut schema_paths: HashSet<Vec<Part>> = HashSet::new();
        let mut references: Vec<String> = Vec::new();
        let mut patterns: Vec<String> = Vec::new();
        let root = self.root.clone();
        self.walk_contract(
            &root,
            &mut Vec::new(),
            &mut schema_paths,
            &mut references,
            &mut patterns,
        )?;
        if let Some(problem) = meta_problem(&root) {
            return Err(self.contract_error(format!("invalid JSON Schema: {problem}")));
        }
        for reference in &references {
            if reference != "#" && !reference.starts_with("#/") {
                return Err(self.contract_error(format!(
                    "only root-local JSON Pointer $refs are supported: {}",
                    str_repr(reference)
                )));
            }
            let mut target = &root;
            let mut target_path = Vec::new();
            for token in pointer_tokens(reference) {
                let next = match target {
                    J::Object(map) if map.contains_key(&token) => {
                        target_path.push(Part::Key(token.clone()));
                        &map[&token]
                    }
                    J::Array(items)
                        if !token.is_empty()
                            && token.chars().all(|ch| ch.is_ascii_digit())
                            && token
                                .parse::<usize>()
                                .is_ok_and(|index| index < items.len()) =>
                    {
                        let index: usize = token.parse().unwrap_or(0);
                        target_path.push(Part::Index(index));
                        &items[index]
                    }
                    _ => {
                        return Err(
                            self.contract_error(format!("dangling $ref {}", str_repr(reference)))
                        );
                    }
                };
                target = next;
            }
            if !schema_paths.contains(&target_path) {
                return Err(self.contract_error(format!(
                    "$ref {} does not name a schema",
                    str_repr(reference)
                )));
            }
        }
        for pattern in patterns {
            let compiled = Regex::new(&pattern).map_err(|problem| {
                self.contract_error(format!(
                    "unsupported pattern {}: {problem}",
                    str_repr(&pattern)
                ))
            })?;
            self.patterns.insert(pattern, compiled);
        }
        Ok(())
    }

    fn walk_contract(
        &self,
        schema: &J,
        path: &mut Vec<Part>,
        schema_paths: &mut HashSet<Vec<Part>>,
        references: &mut Vec<String>,
        patterns: &mut Vec<String>,
    ) -> Result<(), PyErr> {
        let map = match schema {
            J::Bool(_) => {
                schema_paths.insert(path.clone());
                return Ok(());
            }
            J::Object(map) => map,
            _ => return Ok(()),
        };
        schema_paths.insert(path.clone());
        for (keyword, value) in map {
            if !KEYWORDS.contains(&keyword.as_str()) && !IGNORED.contains(&keyword.as_str()) {
                return Err(self.contract_error(format!(
                    "unsupported JSON Schema keyword {}",
                    str_repr(keyword)
                )));
            }
            if keyword == "type" && !value.as_str().is_some_and(|name| TYPES.contains(&name)) {
                return Err(self.contract_error(format!("unsupported type {}", json_repr(value))));
            }
            if (keyword == "$id" || keyword == "$schema") && !path.is_empty() {
                return Err(
                    self.contract_error(format!("{keyword} is supported only at the schema root"))
                );
            }
            if keyword == "$schema" && value.as_str() != Some(DRAFT_2020_12) {
                return Err(
                    self.contract_error("$schema must name JSON Schema Draft 2020-12".to_string())
                );
            }
            if keyword == "pattern"
                && let Some(pattern) = value.as_str()
            {
                patterns.push(pattern.to_string());
            }
            if keyword == "patternProperties"
                && let Some(children) = value.as_object()
            {
                patterns.extend(children.keys().cloned());
            }
            if keyword == "$ref" {
                if let Some(reference) = value.as_str() {
                    references.push(reference.to_string());
                }
            } else if SCHEMA_MAPS.contains(&keyword.as_str()) {
                if let Some(children) = value.as_object() {
                    for (name, child) in children {
                        path.push(Part::Key(keyword.clone()));
                        path.push(Part::Key(name.clone()));
                        self.walk_contract(child, path, schema_paths, references, patterns)?;
                        path.truncate(path.len() - 2);
                    }
                }
            } else if SCHEMA_ARRAYS.contains(&keyword.as_str()) {
                if let Some(children) = value.as_array() {
                    for (index, child) in children.iter().enumerate() {
                        path.push(Part::Key(keyword.clone()));
                        path.push(Part::Index(index));
                        self.walk_contract(child, path, schema_paths, references, patterns)?;
                        path.truncate(path.len() - 2);
                    }
                }
            } else if SCHEMA_VALUES.contains(&keyword.as_str()) {
                path.push(Part::Key(keyword.clone()));
                self.walk_contract(value, path, schema_paths, references, patterns)?;
                path.pop();
            }
        }
        Ok(())
    }

    /// A validator over the whole schema.
    pub fn checker(&self) -> Checker<'_> {
        Checker {
            schema: self,
            entry: std::borrow::Cow::Borrowed(&self.entry),
        }
    }

    /// `for_definition(name)`: a validator over one of the schema's `$defs`, a `ValueError` for a name it lacks.
    pub fn for_definition(&self, name: &str) -> Result<Checker<'_>, PyErr> {
        let known = self
            .root
            .get("$defs")
            .and_then(J::as_object)
            .is_some_and(|defs| defs.contains_key(name));
        if !known {
            return Err(
                self.contract_error(format!("unknown schema definition {}", str_repr(name)))
            );
        }
        let pointer = format!(
            "#/$defs/{}",
            percent_encode(&name.replace('~', "~0").replace('/', "~1"))
        );
        let mut entry = Map::new();
        entry.insert("$ref".to_string(), J::String(pointer));
        Ok(Checker {
            schema: self,
            entry: std::borrow::Cow::Owned(J::Object(entry)),
        })
    }

    fn resolve(&self, reference: &str) -> &J {
        let mut target = &self.root;
        for token in pointer_tokens(reference) {
            target = match target {
                J::Object(map) => &map[&token],
                J::Array(items) => &items[token.parse::<usize>().unwrap_or(0)],
                _ => target,
            };
        }
        target
    }

    fn regex(&self, pattern: &str) -> &Regex {
        &self.patterns[pattern]
    }
}

fn pointer_tokens(reference: &str) -> Vec<String> {
    let fragment = percent_decode(&reference[1..]);
    if fragment.is_empty() {
        return Vec::new();
    }
    fragment[1..]
        .split('/')
        .map(|token| token.replace("~1", "/").replace("~0", "~"))
        .collect()
}

fn percent_decode(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        if bytes[index] == b'%'
            && index + 2 < bytes.len()
            && bytes[index + 1].is_ascii_hexdigit()
            && bytes[index + 2].is_ascii_hexdigit()
            && let Ok(byte) = u8::from_str_radix(&text[index + 1..index + 3], 16)
        {
            out.push(byte);
            index += 3;
            continue;
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn percent_encode(text: &str) -> String {
    let mut out = String::new();
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"_.-~".contains(&byte) {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// Checks the shapes of the vocabulary's keywords where the Draft 2020-12 meta-schema would refuse them.
pub fn meta_problem(schema: &J) -> Option<String> {
    let map = match schema {
        J::Bool(_) => return None,
        J::Object(map) => map,
        other => {
            return Some(format!(
                "{} is not of type 'object', 'boolean'",
                json_repr(other)
            ));
        }
    };
    for (keyword, value) in map {
        let problem = match keyword.as_str() {
            "pattern" if !value.is_string() => {
                Some(format!("{} is not of type 'string'", json_repr(value)))
            }
            "required" => match value.as_array() {
                None => Some(format!("{} is not of type 'array'", json_repr(value))),
                Some(items) => items
                    .iter()
                    .find(|item| !item.is_string())
                    .map(|item| format!("{} is not of type 'string'", json_repr(item))),
            },
            "enum" if !value.is_array() => {
                Some(format!("{} is not of type 'array'", json_repr(value)))
            }
            "minimum" if !value.is_number() => {
                Some(format!("{} is not of type 'number'", json_repr(value)))
            }
            "minItems" | "maxItems" | "minProperties" => {
                match value.as_f64().filter(|count| count.fract() == 0.0) {
                    Some(count) if count < 0.0 => Some(format!(
                        "{} is less than the minimum of 0",
                        json_repr(value)
                    )),
                    Some(_) => None,
                    None => Some(format!("{} is not of type 'integer'", json_repr(value))),
                }
            }
            "$ref" if !value.is_string() => {
                Some(format!("{} is not of type 'string'", json_repr(value)))
            }
            "properties" | "patternProperties" | "$defs" => match value.as_object() {
                None => Some(format!("{} is not of type 'object'", json_repr(value))),
                Some(children) => children.values().find_map(meta_problem),
            },
            "allOf" | "anyOf" | "oneOf" => match value.as_array() {
                None => Some(format!("{} is not of type 'array'", json_repr(value))),
                Some(items) if items.is_empty() => Some("[] should be non-empty".to_string()),
                Some(items) => items.iter().find_map(meta_problem),
            },
            "items" | "additionalProperties" | "propertyNames" | "not" | "if" | "then" => {
                meta_problem(value)
            }
            _ => None,
        };
        if problem.is_some() {
            return problem;
        }
    }
    None
}

/// The Python `repr` of a JSON value as `json.loads` decodes it.
pub fn json_repr(value: &J) -> String {
    match value {
        J::Null => "None".to_string(),
        J::Bool(true) => "True".to_string(),
        J::Bool(false) => "False".to_string(),
        J::Number(number) => match (number.as_i64(), number.as_u64(), number.as_f64()) {
            (Some(int), _, _) => int.to_string(),
            (_, Some(int), _) => int.to_string(),
            (_, _, Some(float)) => float_repr(float),
            _ => number.to_string(),
        },
        J::String(text) => str_repr(text),
        J::Array(items) => format!(
            "[{}]",
            items.iter().map(json_repr).collect::<Vec<_>>().join(", ")
        ),
        J::Object(map) => format!(
            "{{{}}}",
            map.iter()
                .map(|(key, item)| format!("{}: {}", str_repr(key), json_repr(item)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// `str()` of a JSON number, as `f"{limit}"` prints a schema's `minimum`.
fn json_str(value: &J) -> String {
    match value {
        J::String(text) => text.clone(),
        other => json_repr(other),
    }
}

fn is_type(instance: &Value, name: &str) -> bool {
    match name {
        "object" => matches!(instance, Value::Dict(_)),
        "array" => matches!(instance, Value::List(_)),
        "string" => matches!(instance, Value::Str(_)),
        "integer" => matches!(instance, Value::Int(_)),
        "boolean" => matches!(instance, Value::Bool(_)),
        "number" => matches!(instance, Value::Int(_) | Value::Float(_)),
        "null" => matches!(instance, Value::None),
        _ => false,
    }
}

/// JSON Schema's equality between an instance and a schema value: strings only equal strings, a `bool` only a `bool`, sequences and mappings item by item, and numbers by value.
fn json_equal(instance: &Value, value: &J) -> bool {
    match (instance, value) {
        (Value::Str(a), J::String(b)) => a == b,
        (Value::Str(_), _) | (_, J::String(_)) => false,
        (Value::List(items), J::Array(others)) => {
            items.len() == others.len() && items.iter().zip(others).all(|(a, b)| json_equal(a, b))
        }
        (Value::Dict(dict), J::Object(map)) => {
            dict.len() == map.len()
                && map
                    .iter()
                    .all(|(key, item)| dict.get(key).is_some_and(|value| json_equal(value, item)))
        }
        (Value::Bool(a), J::Bool(b)) => a == b,
        (Value::Bool(_), _) | (_, J::Bool(_)) => false,
        (Value::None, J::Null) => true,
        (Value::Int(int), J::Number(number)) => match (number.as_i64(), number.as_f64()) {
            (Some(b), _) => *int == b,
            (_, Some(b)) => *int as f64 == b,
            _ => false,
        },
        (Value::Float(a), J::Number(number)) => number.as_f64() == Some(*a),
        _ => false,
    }
}

fn number_below(instance: &Value, limit: &J) -> bool {
    match instance {
        Value::Int(int) => match limit.as_i64() {
            Some(b) => *int < b,
            None => (*int as f64) < limit.as_f64().unwrap_or(f64::NAN),
        },
        Value::Float(float) => *float < limit.as_f64().unwrap_or(f64::NAN),
        _ => false,
    }
}

fn schema_path(parts: &[Part]) -> String {
    let mut path = String::new();
    for part in parts {
        match part {
            Part::Index(index) => path.push_str(&format!("[{index}]")),
            Part::Key(key) => {
                if !path.is_empty() {
                    path.push('.');
                }
                path.push_str(key);
            }
        }
    }
    path
}

impl<'s> Checker<'s> {
    /// The (key path, message) pairs for every key that is not a string, or, when every key is, for every schema error, without repeats.
    pub fn check(&self, value: &Value) -> Vec<(String, String)> {
        let mut errors = Vec::new();
        check_keys(value, "", &mut errors);
        if !errors.is_empty() {
            return errors;
        }
        let mut sink = Sink::Collect(Vec::new());
        self.visit(&self.entry, value, &mut Vec::new(), &mut sink);
        let Sink::Collect(failures) = sink else {
            unreachable!()
        };
        let mut seen = HashSet::new();
        for failure in failures {
            for diagnostic in self.diagnostics(failure, value) {
                if seen.insert(diagnostic.clone()) {
                    errors.push(diagnostic);
                }
            }
        }
        errors
    }

    fn is_valid<'a>(&'a self, schema: &'a J, instance: &Value) -> bool {
        let mut sink = Sink::Probe(false);
        self.visit(schema, instance, &mut Vec::new(), &mut sink);
        !sink.done()
    }

    fn visit<'a>(
        &'a self,
        schema: &'a J,
        instance: &Value,
        path: &mut Vec<Part>,
        sink: &mut Sink<'a>,
    ) {
        let schema_ref: &'a J = schema;
        let map = match schema_ref {
            J::Bool(true) => return,
            J::Bool(false) => {
                sink.fail(path, None, None, instance, None);
                return;
            }
            J::Object(map) => map,
            _ => return,
        };
        let owner: &'a Schema = self.schema;
        for (keyword, limit) in map {
            if sink.done() {
                return;
            }
            let keyword: &'a str = keyword.as_str();
            match keyword {
                "$ref" => {
                    if let Some(reference) = limit.as_str() {
                        let target: &'a J = owner.resolve(reference);
                        self.visit(target, instance, path, sink);
                    }
                }
                "type" => {
                    if !is_type(instance, limit.as_str().unwrap_or("")) {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "enum" => {
                    let items = limit.as_array().map(Vec::as_slice).unwrap_or(&[]);
                    if !items.iter().any(|item| json_equal(instance, item)) {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "const" => {
                    if !json_equal(instance, limit) {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "pattern" => {
                    if let (Value::Str(text), Some(pattern)) = (instance, limit.as_str())
                        && !owner.regex(pattern).is_match(text)
                    {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "minimum" => {
                    if is_type(instance, "number") && number_below(instance, limit) {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "minItems" | "maxItems" => {
                    if let Value::List(items) = instance {
                        let bound = limit.as_f64().unwrap_or(0.0) as usize;
                        let out = if keyword == "minItems" {
                            items.len() < bound
                        } else {
                            items.len() > bound
                        };
                        if out {
                            sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                        }
                    }
                }
                "minProperties" => {
                    if let Value::Dict(dict) = instance
                        && dict.len() < limit.as_f64().unwrap_or(0.0) as usize
                    {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "required" => {
                    if let Value::Dict(dict) = instance {
                        for name in limit.as_array().map(Vec::as_slice).unwrap_or(&[]) {
                            if let Some(name) = name.as_str()
                                && !dict.contains(name)
                            {
                                sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                            }
                        }
                    }
                }
                "properties" => {
                    if let (Value::Dict(dict), Some(properties)) = (instance, limit.as_object()) {
                        for (name, subschema) in properties {
                            if let Some(child) = dict.get(name) {
                                path.push(Part::Key(name.clone()));
                                self.visit(subschema, child, path, sink);
                                path.pop();
                            }
                        }
                    }
                }
                "patternProperties" => {
                    if let (Value::Dict(dict), Some(patterns)) = (instance, limit.as_object()) {
                        for (pattern, subschema) in patterns {
                            for (key, child) in dict.str_items() {
                                if owner.regex(pattern).is_match(key) {
                                    path.push(Part::Key(key.to_string()));
                                    self.visit(subschema, child, path, sink);
                                    path.pop();
                                }
                            }
                        }
                    }
                }
                "additionalProperties" => {
                    if let Value::Dict(dict) = instance {
                        let properties = map.get("properties").and_then(J::as_object);
                        let patterns = map.get("patternProperties").and_then(J::as_object);
                        let extras: Vec<(&str, &Value)> = dict
                            .str_items()
                            .filter(|(key, _)| {
                                !properties.is_some_and(|properties| properties.contains_key(*key))
                                    && !patterns.is_some_and(|patterns| {
                                        patterns
                                            .keys()
                                            .any(|pattern| owner.regex(pattern).is_match(key))
                                    })
                            })
                            .collect();
                        match limit {
                            J::Object(_) => {
                                for (key, child) in extras {
                                    path.push(Part::Key(key.to_string()));
                                    self.visit(limit, child, path, sink);
                                    path.pop();
                                }
                            }
                            J::Bool(false) if !extras.is_empty() => {
                                sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                            }
                            _ => {}
                        }
                    }
                }
                "propertyNames" => {
                    if let Value::Dict(dict) = instance {
                        for key in dict.keys() {
                            self.visit(limit, key, path, sink);
                        }
                    }
                }
                "items" => {
                    if let (Value::List(items), J::Bool(false)) = (instance, limit) {
                        if !items.is_empty() {
                            sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                        }
                    } else if let Value::List(items) = instance {
                        for (index, item) in items.iter().enumerate() {
                            path.push(Part::Index(index));
                            self.visit(limit, item, path, sink);
                            path.pop();
                        }
                    }
                }
                "allOf" => {
                    for subschema in limit.as_array().map(Vec::as_slice).unwrap_or(&[]) {
                        self.visit(subschema, instance, path, sink);
                    }
                }
                "anyOf" => {
                    let alternatives = limit.as_array().map(Vec::as_slice).unwrap_or(&[]);
                    if !alternatives
                        .iter()
                        .any(|subschema| self.is_valid(subschema, instance))
                    {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "oneOf" => {
                    let alternatives = limit.as_array().map(Vec::as_slice).unwrap_or(&[]);
                    let matched = alternatives
                        .iter()
                        .filter(|subschema| self.is_valid(subschema, instance))
                        .count();
                    if matched != 1 {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "not" => {
                    if self.is_valid(limit, instance) {
                        sink.fail(path, Some(keyword), Some(limit), instance, Some(map));
                    }
                }
                "if" => {
                    if self.is_valid(limit, instance)
                        && let Some(then) = map.get("then")
                    {
                        self.visit(then, instance, path, sink);
                    }
                }
                _ => {}
            }
        }
    }

    /// The key paths and messages one error adapts to.
    fn diagnostics(&self, failure: Failure<'_>, document: &Value) -> Vec<(String, String)> {
        let mut parts = failure.path.clone();
        let mut document_value = document;
        for part in &parts {
            document_value = match (document_value, part) {
                (Value::Dict(dict), Part::Key(key)) => dict.get(key).unwrap_or(document_value),
                (Value::List(items), Part::Index(index)) => &items[*index],
                _ => document_value,
            };
        }
        let instance = &failure.instance;
        if let (Value::Dict(dict), Value::Str(key)) = (document_value, instance)
            && dict.contains(key)
        {
            parts.push(Part::Key(key.clone()));
        }
        let path = schema_path(&parts);
        let (Some(keyword), Some(limit)) = (failure.keyword, failure.limit) else {
            return vec![(
                path,
                format!("False schema does not allow {}", instance.repr()),
            )];
        };
        if keyword == "required"
            && let (Value::Dict(dict), Some(names)) = (instance, limit.as_array())
        {
            return names
                .iter()
                .filter_map(J::as_str)
                .filter(|name| !dict.contains(name))
                .map(|name| {
                    let mut child = parts.clone();
                    child.push(Part::Key(name.to_string()));
                    (
                        schema_path(&child),
                        format!("missing required key {}", str_repr(name)),
                    )
                })
                .collect();
        }
        if keyword == "additionalProperties"
            && limit == &J::Bool(false)
            && let (Value::Dict(dict), Some(schema)) = (instance, failure.schema)
        {
            let properties = schema.get("properties").and_then(J::as_object);
            let patterns = schema.get("patternProperties").and_then(J::as_object);
            let mut known: Vec<&str> = properties
                .into_iter()
                .flat_map(|map| map.keys())
                .chain(patterns.into_iter().flat_map(|map| map.keys()))
                .map(String::as_str)
                .collect();
            known.sort();
            known.dedup();
            let known = str_list_repr(&known);
            return dict
                .str_items()
                .filter(|(key, _)| {
                    !properties.is_some_and(|map| map.contains_key(*key))
                        && !patterns.is_some_and(|map| {
                            map.keys()
                                .any(|pattern| self.schema.regex(pattern).is_match(key))
                        })
                })
                .map(|(key, _)| {
                    let mut child = parts.clone();
                    child.push(Part::Key(key.to_string()));
                    (
                        schema_path(&child),
                        format!(
                            "unknown key {} (closed vocabulary; expected one of {known})",
                            str_repr(key)
                        ),
                    )
                })
                .collect();
        }
        let message = match keyword {
            "type" => format!(
                "expected {}, got {} ({})",
                json_str(limit),
                instance.type_name(),
                instance.repr()
            ),
            "const" => format!("must be {}, got {}", json_repr(limit), instance.repr()),
            "enum" => format!(
                "must be one of {}, got {}",
                json_repr(limit),
                instance.repr()
            ),
            "pattern" => format!(
                "{} does not match required pattern {}",
                instance.repr(),
                json_repr(limit)
            ),
            "minimum" => format!("must be >= {}, got {}", json_str(limit), instance.py_str()),
            "minItems" => format!("must have at least {} items", json_str(limit)),
            "maxItems" => format!("must have at most {} items", json_str(limit)),
            "minProperties" => format!("must have at least {} keys", json_str(limit)),
            "anyOf" => "does not satisfy any permitted alternative".to_string(),
            "oneOf" => {
                let alternatives = limit.as_array().map(Vec::as_slice).unwrap_or(&[]);
                let matched = alternatives
                    .iter()
                    .filter(|subschema| self.is_valid(subschema, instance))
                    .count();
                format!(
                    "must satisfy exactly one of {} alternatives, matched {matched}",
                    alternatives.len()
                )
            }
            "not" => "matches a forbidden form".to_string(),
            "items" => {
                let items = instance.as_list().unwrap_or(&[]);
                let rest = if items.len() == 1 {
                    items[0].repr()
                } else {
                    instance.repr()
                };
                format!(
                    "Expected at most 0 items but found {} extra: {rest}",
                    items.len()
                )
            }
            _ => String::new(),
        };
        vec![(path, message)]
    }
}

/// The keys-must-be-strings check that runs before schema validation: a (key path, message) pair for every key that is not a string, at any depth.
fn check_keys(item: &Value, path: &str, errors: &mut Vec<(String, String)>) {
    match item {
        Value::Dict(dict) => {
            for (key, child) in dict.iter() {
                let key_path = if path.is_empty() {
                    key.py_str()
                } else {
                    format!("{path}.{}", key.py_str())
                };
                if !matches!(key, Value::Str(_)) {
                    errors.push((
                        key_path.clone(),
                        format!("{KEY_TYPE_ERROR}, got {}", key.repr()),
                    ));
                }
                check_keys(child, &key_path, errors);
            }
        }
        Value::List(items) => {
            for (index, child) in items.iter().enumerate() {
                check_keys(child, &format!("{path}[{index}]"), errors);
            }
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::pyvalue::Dict;

    fn schema(json: &str) -> Schema {
        Schema::new(serde_json::from_str(json).unwrap(), "test.schema.json").unwrap()
    }

    fn dict(entries: &[(&str, Value)]) -> Value {
        Value::Dict(
            entries
                .iter()
                .map(|(key, value)| (Value::str(*key), value.clone()))
                .collect::<Dict>(),
        )
    }

    #[test]
    fn integers_are_strict() {
        let checker = schema(r#"{"type": "integer"}"#);
        for value in [Value::Bool(true), Value::Float(1.0), Value::str("1")] {
            let errors = checker.checker().check(&value);
            assert_eq!(errors.len(), 1, "{value:?}");
            assert!(
                errors[0].1.starts_with("expected integer, got "),
                "{errors:?}"
            );
        }
        assert_eq!(
            checker.checker().check(&Value::Bool(false))[0].1,
            "expected integer, got bool (False)"
        );
        assert!(checker.checker().check(&Value::int(3)).is_empty());
    }

    #[test]
    fn closed_mappings_name_each_unknown_key() {
        let checker = schema(
            r#"{"type": "object", "properties": {"a": {}}, "patternProperties": {"^x": {}}, "additionalProperties": false}"#,
        );
        let errors = checker.checker().check(&dict(&[
            ("b", Value::None),
            ("a", Value::None),
            ("c", Value::None),
        ]));
        assert_eq!(
            errors,
            vec![
                (
                    "b".to_string(),
                    "unknown key 'b' (closed vocabulary; expected one of ['^x', 'a'])".to_string()
                ),
                (
                    "c".to_string(),
                    "unknown key 'c' (closed vocabulary; expected one of ['^x', 'a'])".to_string()
                ),
            ]
        );
    }

    #[test]
    fn required_keys_and_property_names_name_the_child() {
        let checker = schema(
            r#"{"type": "object", "required": ["a", "b"], "propertyNames": {"pattern": "^[a-z]+$"}}"#,
        );
        let errors = checker.checker().check(&dict(&[("Q", Value::int(1))]));
        assert_eq!(
            errors,
            vec![
                ("a".to_string(), "missing required key 'a'".to_string()),
                ("b".to_string(), "missing required key 'b'".to_string()),
                (
                    "Q".to_string(),
                    "'Q' does not match required pattern '^[a-z]+$'".to_string()
                ),
            ]
        );
    }

    #[test]
    fn combinators_report_one_adapted_error() {
        let checker = schema(
            r#"{"oneOf": [{"type": "string"}, {"type": "string"}], "not": {"type": "string"}}"#,
        );
        assert_eq!(
            checker.checker().check(&Value::str("x")),
            vec![
                (
                    String::new(),
                    "must satisfy exactly one of 2 alternatives, matched 2".to_string()
                ),
                (String::new(), "matches a forbidden form".to_string()),
            ]
        );
        let any = schema(r#"{"anyOf": [{"const": "safe"}, {"enum": [1, true]}]}"#);
        assert_eq!(any.checker().check(&Value::int(1)), vec![]);
        assert_eq!(
            any.checker().check(&Value::str("x"))[0].1,
            "does not satisfy any permitted alternative"
        );
        let conditional =
            schema(r#"{"if": {"required": ["over"]}, "then": {"required": ["cell"]}}"#);
        assert_eq!(
            conditional.checker().check(&dict(&[("over", Value::None)])),
            vec![(
                "cell".to_string(),
                "missing required key 'cell'".to_string()
            )]
        );
    }

    #[test]
    fn non_string_keys_are_reported_before_validation() {
        let checker = schema(r#"{"type": "string"}"#);
        let mut inner = Dict::new();
        inner.insert(Value::int(17), Value::None);
        let value = dict(&[("a", Value::Dict(inner))]);
        assert_eq!(
            checker.checker().check(&value),
            vec![(
                "a.17".to_string(),
                "keys must be strings, got 17".to_string()
            )]
        );
    }

    #[test]
    fn the_contract_is_checked_before_any_document() {
        let refuse = |json: &str| {
            Schema::new(serde_json::from_str(json).unwrap(), "x.json")
                .unwrap_err()
                .message
        };
        assert_eq!(
            refuse(r#"{"format": "date"}"#),
            "x.json: unsupported JSON Schema keyword 'format'"
        );
        assert_eq!(
            refuse(r#"{"type": "number"}"#),
            "x.json: unsupported type 'number'"
        );
        assert_eq!(
            refuse(r#"{"type": ["integer", "string"]}"#),
            "x.json: unsupported type ['integer', 'string']"
        );
        assert_eq!(
            refuse(r#"{"items": {"$id": "x"}}"#),
            "x.json: $id is supported only at the schema root"
        );
        assert_eq!(
            refuse(r#"{"$schema": "http://json-schema.org/draft-07/schema#"}"#),
            "x.json: $schema must name JSON Schema Draft 2020-12"
        );
        assert_eq!(
            refuse(r##"{"$ref": "other.json#/x"}"##),
            "x.json: only root-local JSON Pointer $refs are supported: 'other.json#/x'"
        );
        assert_eq!(
            refuse(r##"{"$ref": "#/$defs/missing"}"##),
            "x.json: dangling $ref '#/$defs/missing'"
        );
        assert_eq!(
            refuse(r##"{"$ref": "#/$defs/a/enum", "$defs": {"a": {"enum": [1]}}}"##),
            "x.json: $ref '#/$defs/a/enum' does not name a schema"
        );
        assert!(
            Schema::new(
                serde_json::from_str(
                    r##"{"$ref": "#/$defs/a~1b", "$defs": {"a/b": {"type": "string"}}}"##
                )
                .unwrap(),
                "x"
            )
            .is_ok()
        );
    }

    #[test]
    fn a_definition_validates_alone() {
        let checker = schema(
            r##"{"$defs": {"by": {"type": "integer", "minimum": -64, "not": {"minimum": 65}}}}"##,
        );
        let by = checker.for_definition("by").unwrap();
        assert_eq!(
            by.check(&Value::str("x")),
            vec![
                (String::new(), "expected integer, got str ('x')".to_string()),
                (String::new(), "matches a forbidden form".to_string()),
            ]
        );
        assert_eq!(
            by.check(&Value::int(-65)),
            vec![(String::new(), "must be >= -64, got -65".to_string())]
        );
        assert!(checker.for_definition("nope").is_err());
    }

    fn refused(json: &str) -> String {
        Schema::new(serde_json::from_str(json).unwrap(), "synthetic.schema.json")
            .unwrap_err()
            .message
    }

    #[test]
    fn the_vocabulary_and_the_dialect_are_closed() {
        for json in [
            r#"{"maximum": 10}"#,
            r#"{"$defs": {"unused": {"format": "uri"}}}"#,
            r#"{"properties": {"name": {"default": "name"}}}"#,
            r#"{"patternProperties": {"^name": {"typo": true}}}"#,
            r#"{"items": {"type": "integer", "maximum": 10}}"#,
            r#"{"if": {"required": ["flag"]}, "then": {"else": {"type": "string"}}}"#,
        ] {
            assert!(
                refused(json).contains("unsupported JSON Schema keyword"),
                "{json}"
            );
        }
        for json in [
            r#"{"type": "number"}"#,
            r#"{"type": "null"}"#,
            r#"{"type": ["integer", "string"]}"#,
        ] {
            assert!(refused(json).contains("unsupported type"), "{json}");
        }
        assert!(refused(r#"{"properties": {"value": {"$schema": "https://json-schema.org/draft/2020-12/schema"}}}"#).contains("only at the schema root"));
        assert!(
            refused(
                r#"{"$defs": {"unused": {"$id": "https://example.invalid/child.schema.json"}}}"#
            )
            .contains("only at the schema root")
        );
    }

    #[test]
    fn references_must_resolve_locally_to_a_schema() {
        for reference in [
            "#/$defs/missing",
            "#/properties/missing",
            "#named-anchor",
            "#%2F%24defs%2Fvalue",
            "other.schema.json#/$defs/value",
            "https://example.invalid/schema.json#/$defs/value",
            "file:///schema.json#/$defs/value",
        ] {
            let json = format!(
                r#"{{"$defs": {{"value": {{"type": "integer"}}, "unused": {{"$ref": "{reference}"}}}}}}"#
            );
            assert!(refused(&json).contains("ref"), "{reference}");
        }
        for json in [
            r##"{"required": ["value"], "$ref": "#/required/0"}"##,
            r##"{"allOf": [{"$ref": "other.schema.json#/$defs/value"}]}"##,
            r##"{"anyOf": [{"$ref": "#/$defs/missing"}, {"type": "integer"}]}"##,
        ] {
            assert!(refused(json).contains("ref"), "{json}");
        }
    }

    #[test]
    fn member_names_are_not_keywords_and_pointers_unescape() {
        let names = schema(
            r##"{"type": "object", "additionalProperties": false,
                "properties": {"type": {"$ref": "#/$defs/type"}, "title": {"$ref": "#/$defs/title"}, "description": {"$ref": "#/$defs/description"}, "$id": {"$ref": "#/$defs/$id"}, "default": {"$ref": "#/$defs/default"}, "otherwise": {"$ref": "#/$defs/otherwise"}},
                "$defs": {"type": {"type": "integer"}, "title": {"type": "integer"}, "description": {"type": "integer"}, "$id": {"type": "integer"}, "default": {"type": "integer"}, "otherwise": {"type": "integer"}}}"##,
        );
        let all = dict(&[
            ("type", Value::int(1)),
            ("title", Value::int(1)),
            ("description", Value::int(1)),
            ("$id", Value::int(1)),
            ("default", Value::int(1)),
            ("otherwise", Value::int(1)),
        ]);
        assert!(names.checker().check(&all).is_empty());
        for name in ["title", "description"] {
            assert!(
                !names
                    .checker()
                    .check(&dict(&[(name, Value::str("wrong"))]))
                    .is_empty(),
                "{name}"
            );
        }
        let pointers = schema(
            r##"{"type": "object", "properties": {
                "source": {"type": "string", "pattern": "^valid$"},
                "copy": {"$ref": "#/properties/source"},
                "escaped": {"$ref": "#/$defs/slash~1name~0"},
                "encoded": {"$ref": "#/$defs/%73lash~1name~0"}},
                "$defs": {"slash/name~": {"type": "integer"}}}"##,
        );
        let good = dict(&[
            ("copy", Value::str("valid")),
            ("escaped", Value::int(1)),
            ("encoded", Value::int(2)),
        ]);
        assert!(pointers.checker().check(&good).is_empty());
        let bad = dict(&[
            ("copy", Value::str("wrong")),
            ("escaped", Value::str("wrong")),
            ("encoded", Value::str("wrong")),
        ]);
        let paths: Vec<String> = pointers
            .checker()
            .check(&bad)
            .into_iter()
            .map(|(path, _)| path)
            .collect();
        assert_eq!(paths, ["copy", "escaped", "encoded"]);
        assert!(
            pointers
                .for_definition("slash/name~")
                .unwrap()
                .check(&Value::int(1))
                .is_empty()
        );
        assert!(
            !pointers
                .for_definition("slash/name~")
                .unwrap()
                .check(&Value::str("wrong"))
                .is_empty()
        );
    }

    #[test]
    fn combinators_and_siblings_apply_standard_validation() {
        let cases: [(&str, Value, Value); 4] = [
            (
                r#"{"anyOf": [{"type": "integer"}, {"type": "string", "pattern": "^x$"}]}"#,
                Value::str("x"),
                Value::str("y"),
            ),
            (
                r#"{"oneOf": [{"type": "integer"}, {"minimum": 1}]}"#,
                Value::int(-1),
                Value::int(1),
            ),
            (
                r#"{"allOf": [{"type": "integer"}, {"minimum": 1}]}"#,
                Value::int(1),
                Value::int(0),
            ),
            (
                r#"{"type": "integer", "not": {"const": 1}}"#,
                Value::int(2),
                Value::int(1),
            ),
        ];
        for (json, valid, invalid) in cases {
            let checker = schema(json);
            assert!(checker.checker().check(&valid).is_empty(), "{json}");
            assert!(!checker.checker().check(&invalid).is_empty(), "{json}");
        }
        let siblings = schema(
            r##"{"$defs": {"positive": {"type": "integer", "minimum": 1}}, "$ref": "#/$defs/positive", "const": 2}"##,
        );
        assert!(siblings.checker().check(&Value::int(2)).is_empty());
        assert!(!siblings.checker().check(&Value::int(1)).is_empty());
        assert!(!siblings.checker().check(&Value::int(0)).is_empty());
        assert!(
            !schema(r#"{"const": true}"#)
                .checker()
                .check(&Value::int(1))
                .is_empty()
        );
        assert!(
            !schema(r#"{"enum": [1]}"#)
                .checker()
                .check(&Value::Bool(true))
                .is_empty()
        );
        let root = schema(
            r##"{"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "integer", "$defs": {"root": {"$ref": "#"}}}"##,
        );
        let by_root = root.for_definition("root").unwrap();
        assert!(by_root.check(&Value::int(1)).is_empty());
        assert!(!by_root.check(&Value::Bool(true)).is_empty());
        assert!(!by_root.check(&Value::Float(1.0)).is_empty());
    }

    #[test]
    fn a_keyword_of_the_wrong_shape_and_a_false_subschema_are_reported() {
        assert_eq!(
            refused(r#"{"required": "x"}"#),
            "synthetic.schema.json: invalid JSON Schema: 'x' is not of type 'array'"
        );
        assert_eq!(
            refused(r#"{"$ref": 5}"#),
            "synthetic.schema.json: invalid JSON Schema: 5 is not of type 'string'"
        );
        assert!(Schema::new(serde_json::from_str(r#"{"minItems": 2.0}"#).unwrap(), "x").is_ok());
        let checker = schema(r#"{"type": "object", "properties": {"a": false}}"#);
        assert_eq!(
            checker.checker().check(&dict(&[("a", Value::int(1))])),
            vec![("a".to_string(), "False schema does not allow 1".to_string())]
        );
    }

    #[test]
    fn items_false_refuses_any_item_once() {
        let checker = schema(r#"{"type": "array", "items": false}"#);
        assert!(checker.checker().check(&Value::List(vec![])).is_empty());
        let two = Value::List(vec![Value::str("qsDay"), Value::str("qsEat")]);
        assert_eq!(
            checker.checker().check(&two),
            vec![(
                String::new(),
                "Expected at most 0 items but found 2 extra: ['qsDay', 'qsEat']".to_string()
            )]
        );
        let one = Value::List(vec![Value::str("qsDay")]);
        assert_eq!(
            checker.checker().check(&one)[0].1,
            "Expected at most 0 items but found 1 extra: 'qsDay'"
        );
    }

    #[test]
    fn property_names_report_the_invalid_child() {
        let checker = schema(
            r#"{"type": "object", "propertyNames": {"anyOf": [{"pattern": "^allowed-"}, {"const": "other"}]}}"#,
        );
        assert!(
            checker
                .checker()
                .check(&dict(&[
                    ("allowed-value", Value::int(1)),
                    ("other", Value::int(2))
                ]))
                .is_empty()
        );
        let errors = checker
            .checker()
            .check(&dict(&[("unexpected", Value::int(1))]));
        assert_eq!(
            errors,
            vec![(
                "unexpected".to_string(),
                "does not satisfy any permitted alternative".to_string()
            )]
        );
    }

    /// A schema with an annotation at every position a schema sits (the root, under `properties`, inside `anyOf`, under `$defs`), as `engine/test_fingerprint.py`'s `SCHEMA` has them, and the same schema without them, as `fingerprint._projected_schema` leaves it.
    const ANNOTATED: &str = r##"{"title": "Rune file", "description": "One rune per file.", "type": "object",
        "properties": {"rune": {"type": "string", "description": "The family name."}, "stances": {"type": "array", "items": {"$ref": "#/$defs/stance"}, "minItems": 1}},
        "anyOf": [{"required": ["rune"], "description": "A named rune."}],
        "$defs": {"stance": {"type": "object", "title": "Stance", "description": "One stance.", "minProperties": 0}}}"##;
    const PROJECTED: &str = r##"{"type": "object",
        "properties": {"rune": {"type": "string"}, "stances": {"type": "array", "items": {"$ref": "#/$defs/stance"}, "minItems": 1}},
        "anyOf": [{"required": ["rune"]}],
        "$defs": {"stance": {"type": "object", "minProperties": 0}}}"##;

    #[test]
    fn annotations_change_no_check() {
        for annotation in ["title", "description"] {
            assert!(IGNORED.contains(&annotation) && !KEYWORDS.contains(&annotation));
        }
        let (annotated, projected) = (schema(ANNOTATED), schema(PROJECTED));
        let values = [
            dict(&[
                ("rune", Value::str("qsPea")),
                ("stances", Value::List(vec![dict(&[])])),
            ]),
            dict(&[("rune", Value::int(1)), ("stances", Value::List(vec![]))]),
            dict(&[("stances", Value::List(vec![Value::int(1)]))]),
        ];
        for value in &values {
            assert_eq!(
                annotated.checker().check(value),
                projected.checker().check(value),
                "{value:?}"
            );
        }
        assert!(!annotated.checker().check(&values[1]).is_empty());
    }

    #[test]
    fn an_evaluated_keyword_changes_the_check() {
        let cases: [(&str, Value, &str); 4] = [
            (
                r#"{"type": "array", "minItems": 1}"#,
                Value::List(vec![Value::str("qsPea")]),
                r#"{"type": "array", "minItems": 2}"#,
            ),
            (
                r#"{"type": "string", "pattern": "^qs"}"#,
                Value::str("qsPea"),
                r#"{"type": "string", "pattern": "^other$"}"#,
            ),
            (
                r#"{"type": "integer", "minimum": 0}"#,
                Value::int(0),
                r#"{"type": "integer", "minimum": 1}"#,
            ),
            (
                r#"{"type": "object", "required": ["rune"]}"#,
                dict(&[("rune", Value::str("qsPea"))]),
                r#"{"type": "object", "required": ["stances"]}"#,
            ),
        ];
        for (json, value, edited) in cases {
            assert!(schema(json).checker().check(&value).is_empty(), "{json}");
            assert!(
                !schema(edited).checker().check(&value).is_empty(),
                "{edited}"
            );
        }
    }

    fn checkout_schema(name: &str) -> Schema {
        let directory = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../schema");
        Schema::load(&directory.join(name), name, name).unwrap()
    }

    fn yaml(text: &str) -> Value {
        crate::lines::read(text).unwrap().data
    }

    const MINIMAL_RUNE: &str = "rune: qsIt
codepoint: 0xE670
ductus:
  sole: |
    A vertical stroke.
stances:
  sole:
    motion: sole
    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]
    surface:
      entries:
        baseline: {x: 0}
      exits:
        baseline: {x: 1, unjoined: safe}
";

    #[test]
    fn the_rune_schema_refuses_broken_documents() {
        let rune = checkout_schema("rune.schema.json");
        assert_eq!(rune.checker().check(&yaml(MINIMAL_RUNE)), vec![]);
        for text in [
            MINIMAL_RUNE.replace("rune: qsIt\n", ""),
            MINIMAL_RUNE.replace(
                "codepoint: 0xE670",
                "codepoint: 0xE670\nsequence: [qsIt, qsDay]",
            ),
            MINIMAL_RUNE.replace("sole", "before-day"),
            MINIMAL_RUNE.replace("{x: 0}", "{x: 0, anchor: 3}"),
            format!(
                "{MINIMAL_RUNE}policy:\n  refuse:\n  - {{exit: baseline, when: {{left2: {{family: qsDay}}}}}}\n"
            ),
            format!(
                "{MINIMAL_RUNE}policy:\n  refuse:\n  - {{exit: baseline, when: {{right: {{family: qsDay, then: {{family: qsMay}}}}}}}}\n"
            ),
            format!(
                "{MINIMAL_RUNE}policy:\n  prefer:\n  - {{stance: sole, mode: absolute, when: {{word: final}}}}\n"
            ),
        ] {
            assert!(!rune.checker().check(&yaml(&text)).is_empty(), "{text}");
        }
    }

    #[test]
    fn the_kern_schema_takes_the_documented_forms_and_nothing_a_kern_record_cannot_say() {
        let rune = checkout_schema("rune.schema.json");
        let kern = rune.for_definition("kernRecord").unwrap();
        for record in [
            "{right: {family: qsBay}, by: -2}",
            "{stance: flipped, right: {family: qsPea}, by: -2}",
            "{stance: flipped, right: {family: qsTea, stance: half}, by: -1}",
            "{entry: none, right: {family: [qsTea, qsOut_qsTea]}, by: 0}",
            "{entry: baseline, bitmap: shortened-top, right: {class: talls}, by: 1, why: A note.}",
            "{right: {family: qsTea, exit: none, bitmap: padded-left-1}, by: -1}",
            "{right: {class: can-enter-at-baseline, except: [{family: qsNo}, {stance: half}]}, by: -1}",
        ] {
            assert_eq!(kern.check(&yaml(record)), vec![], "{record}");
        }
        for (record, message) in [
            (
                "{right: {family: qsBay}, by: -2, when: {right: {family: qsBay}}}",
                "unknown key 'when'",
            ),
            (
                "{right: {family: qsBay, then: {family: qsTea}}, by: -2}",
                "unknown key 'then'",
            ),
            ("{right: {is: boundary}, by: -2}", "unknown key 'is'"),
            (
                "{right: {family: qsBay}, by: -2, exit: baseline}",
                "unknown key 'exit'",
            ),
            (
                "{right: {family: qsBay, except: [{except: [{family: qsTea}]}]}, by: -2}",
                "unknown key 'except'",
            ),
            ("{right: {family: qsBay}}", "missing required key 'by'"),
            ("{by: -2}", "missing required key 'right'"),
            ("{right: {family: qsBay}, by: 1.5}", "expected integer"),
            ("{right: {}, by: -2}", "at least 1 keys"),
        ] {
            let errors = kern.check(&yaml(record));
            assert!(
                errors.iter().any(|(_, text)| text.contains(message)),
                "{record}: {errors:?}"
            );
        }
    }

    #[test]
    fn the_checkout_s_schemas_keep_the_contract() {
        let directory = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../schema");
        Schema::load(
            &directory.join("rune.schema.json"),
            "rune",
            "rune.schema.json",
        )
        .unwrap();
        Schema::load(
            &directory.join("script.schema.json"),
            "script",
            "script.schema.json",
        )
        .unwrap();
    }
}
