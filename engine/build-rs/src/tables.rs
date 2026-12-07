//! A settlement configuration's tables as the glyph chain reads them from a build directory: its windows head, its head file and its join table, which `run_build.build_tables` leaves and `table.read_windows_head` and `table.read_join_tsv` read back.
//!
//! **The windows head** (`table.windows_head_path`) is the segment format's head (`row_delta.Head.document`): one JSON object with exactly the fields `format` (`ams-row-delta-head/1`), `output` (the head's file name less `.head`), `generation` and `content` (counts), `stamps`, `base` and `segments` (each part exactly `row_delta.Part.document`'s fields, named for the output and the generation) and `merge`, which must be `key`. Its stamps must hold `inputs`, the build's stamp, which must be the one the caller names, and `head_file`, exactly `{"name", "size", "sha256"}`. The parts themselves are not read: the glyph chain reads no window row.
//!
//! **The head file** (`table.windows_head_file`) must be the one the `head_file` stamp names, by name, size and SHA-256, checked before it is unpacked ([`crate::gzip`]), so a head file a build left without committing its head reads as a missing build, as `table._head_file_bytes` refuses it. It unpacks to one line ending in its newline: the marker `# ams-windows/3`, a tab and a JSON object holding no key twice, with nothing after it. The object must hold the keys `table._windows_of` reads without a default (`config`, `inputs`, `cells`, `rules`, `identity_guard_rules`, `cited_provenance`, `deep_classes`), and its `config` must be the configuration and its `inputs` the head's `inputs` stamp. Of its values the glyph chain keeps, as the line streams:
//!
//! - `cells`, the reachable cells, each `[rune, stance, entry, exit, [adjustments]]` with `entry` and `exit` a height or null;
//! - `rules`, each the nine fields `artifacts::write_windows` writes (an input and an outcome string, five slots each null or a list of strings, a provenance list of strings, a boolean flag), of which it keeps the count and the provenance;
//! - `cited_provenance`, a list of strings;
//! - each of `table.BESIDE_KEYS` the line holds, a list of labels, kept sorted with no repeat, as `table._windows_of` keeps a `frozenset`; a key the line lacks is absent, as `None` is there.
//!
//! The values of every other key are skipped unread.
//!
//! **The join table** (`joins-<config>.tsv`) is read by the kernel's reader (`ams_kernel::artifacts::read_join_tsv`), which the kern stage's own collection reads it with, and must name the configuration.

use std::path::Path;

use ams_kernel::fold::JoinTable;
use ams_kernel::hash::HashSet;
use ams_kernel::kern_input::{BESIDE_KEYS, KernCell};
use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::gzip;

/// `row_delta.HEAD_FORMAT`.
const HEAD_FORMAT: &str = "ams-row-delta-head/1";
/// `table.WINDOWS_MARKER`: the head line's opening, the format and a tab.
const WINDOWS_MARKER: &str = "# ams-windows/3\t";
/// `table.INPUTS_STAMP` and `table.HEAD_FILE_STAMP`.
const INPUTS_STAMP: &str = "inputs";
const HEAD_FILE_STAMP: &str = "head_file";
const HEAD_FIELDS: &[&str] = &[
    "format",
    "output",
    "generation",
    "content",
    "stamps",
    "base",
    "segments",
    "merge",
];
const PART_FIELDS: &[&str] = &["name", "size", "sha256", "rows", "rows_bytes"];
const HEAD_FILE_FIELDS: &[&str] = &["name", "size", "sha256"];
/// The keys of the head line `table._windows_of` reads without a default.
const HEAD_LINE_KEYS: &[&str] = &[
    "config",
    "inputs",
    "cells",
    "rules",
    "identity_guard_rules",
    "cited_provenance",
    "deep_classes",
];

/// The paths of one configuration's three files, as the caller names them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TablePaths {
    pub config: String,
    pub head: String,
    pub head_file: String,
    pub joins: String,
}

/// One configuration's tables, as the module docstring says.
#[derive(Debug)]
pub struct Table {
    pub config: String,
    /// The reachable cells, in the head's order with no repeat.
    pub cells: Vec<KernCell>,
    /// Each of [`BESIDE_KEYS`]' lists, sorted with no repeat, or `None` where the head lacks the key.
    pub beside: [Option<Vec<String>>; 6],
    /// The cited provenance and every rule's provenance, which the dead-policy check counts as exercised.
    pub cited: HashSet<String>,
    /// How many rules the head holds.
    pub rules: usize,
}

fn shape(value: &Value) -> &'static str {
    match value {
        Value::Null => "null",
        Value::Bool(_) => "a boolean",
        Value::Number(_) => "a number",
        Value::String(_) => "a string",
        Value::Array(_) => "a list",
        Value::Object(_) => "an object",
    }
}

/// `value` as an object holding exactly `fields`.
fn record<'v>(
    value: &'v Value,
    what: &str,
    fields: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    let mut held: Vec<&str> = map.keys().map(String::as_str).collect();
    held.sort_unstable();
    let mut wanted = fields.to_vec();
    wanted.sort_unstable();
    if held != wanted {
        return Err(format!(
            "{what} holds the fields {held:?}, where the writer writes exactly {wanted:?}"
        ));
    }
    Ok(map)
}

fn count_of(value: &Value, what: &str) -> Result<u64, String> {
    value
        .as_u64()
        .ok_or_else(|| format!("{what} is {}, not a count", shape(value)))
}

fn string_of<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

fn file_name(path: &str) -> &str {
    Path::new(path)
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or(path)
}

/// One part of a head (`row_delta.Part.parse`), which must be named `name`.
fn check_part(value: &Value, what: &str, name: &str) -> Result<(), String> {
    let part = record(value, what, PART_FIELDS)?;
    if string_of(&part["name"], &format!("{what}.name"))? != name {
        return Err(format!("{what} is not named {name}"));
    }
    count_of(&part["size"], &format!("{what}.size"))?;
    string_of(&part["sha256"], &format!("{what}.sha256"))?;
    count_of(&part["rows"], &format!("{what}.rows"))?;
    count_of(&part["rows_bytes"], &format!("{what}.rows_bytes"))?;
    Ok(())
}

/// The head's `inputs` stamp and the head file's line, checked as the module docstring says.
fn head_line(paths: &TablePaths, inputs: &str) -> Result<String, String> {
    let head_path = paths.head.as_str();
    let text =
        std::fs::read_to_string(head_path).map_err(|error| format!("{head_path}: {error}"))?;
    let value: Value =
        serde_json::from_str(&text).map_err(|error| format!("{head_path}: not JSON: {error}"))?;
    let at = |error: String| format!("{head_path}: {error}");
    let head = record(&value, "the head", HEAD_FIELDS).map_err(at)?;
    if head["format"].as_str() != Some(HEAD_FORMAT) {
        return Err(at(format!("not an {HEAD_FORMAT} head")));
    }
    let Some(output) = file_name(head_path).strip_suffix(".head") else {
        return Err(at("a head's name ends in .head".to_owned()));
    };
    if head["output"].as_str() != Some(output) {
        return Err(at(format!(
            "the head names the output {}, not {output}",
            head["output"]
        )));
    }
    let generation = count_of(&head["generation"], "generation").map_err(at)?;
    count_of(&head["content"], "content").map_err(at)?;
    if head["merge"].as_str() != Some("key") {
        return Err(at(format!(
            "the head merges its parts by {}",
            head["merge"]
        )));
    }
    check_part(
        &head["base"],
        "base",
        &format!("{output}.{generation}.base"),
    )
    .map_err(at)?;
    let Value::Array(segments) = &head["segments"] else {
        return Err(at("the head's segments are not a list".to_owned()));
    };
    for (number, segment) in (1usize..).zip(segments) {
        check_part(
            segment,
            &format!("segment {number}"),
            &format!("{output}.{generation}.{number}.delta"),
        )
        .map_err(at)?;
    }
    let Value::Object(stamps) = &head["stamps"] else {
        return Err(at("the head's stamps are not an object".to_owned()));
    };
    let stamped = match stamps.get(INPUTS_STAMP) {
        Some(Value::String(stamped)) => stamped.as_str(),
        _ => return Err(at(format!("the head records no {INPUTS_STAMP} stamp"))),
    };
    if stamped != inputs {
        return Err(at(format!(
            "the head is stamped {stamped:?} where the build is stamped {inputs:?}"
        )));
    }
    let null = Value::Null;
    let recorded = record(
        stamps.get(HEAD_FILE_STAMP).unwrap_or(&null),
        &format!("the {HEAD_FILE_STAMP} stamp"),
        HEAD_FILE_FIELDS,
    )
    .map_err(at)?;
    let head_file = paths.head_file.as_str();
    if recorded["name"].as_str() != Some(file_name(head_file)) {
        return Err(at(format!(
            "the head names no head file {}",
            file_name(head_file)
        )));
    }
    let raw = std::fs::read(head_file).map_err(|error| format!("{head_file}: {error}"))?;
    let digest: String = sha2::Sha256::digest(&raw)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    if recorded["size"].as_u64() != u64::try_from(raw.len()).ok()
        || recorded["sha256"].as_str() != Some(digest.as_str())
    {
        return Err(format!(
            "{head_file} is not the head file its head records: the build that wrote it never committed"
        ));
    }
    let unpacked = gzip::gunzip(&raw).map_err(|error| format!("{head_file}: {error}"))?;
    drop(raw);
    let line = String::from_utf8(unpacked)
        .map_err(|error| format!("{head_file}: the head line is not UTF-8: {error}"))?;
    Ok(line)
}

/// Reads one configuration's tables, as the module docstring says: what its head line holds, and its join table. `inputs` is the stamp the build's heads must carry.
pub fn read_table(paths: &TablePaths, inputs: &str) -> Result<(Table, JoinTable), String> {
    let line = head_line(paths, inputs)?;
    let head_file = paths.head_file.as_str();
    let Some(body) = line.strip_suffix('\n').filter(|body| !body.contains('\n')) else {
        return Err(format!("{head_file} is not one line"));
    };
    let Some(payload) = body.strip_prefix(WINDOWS_MARKER) else {
        return Err(format!("{head_file} is not an ams-windows/3 head line"));
    };
    let at = |error: String| format!("{head_file}: the head line {error}");
    let mut reader = serde_json::Deserializer::from_str(payload);
    let read = serde::Deserializer::deserialize_map(&mut reader, head_line::LineVisitor)
        .and_then(|read| reader.end().map(|()| read))
        .map_err(|error| at(format!("does not read: {error}")))?;
    drop(line);
    if let Some(missing) = HEAD_LINE_KEYS
        .iter()
        .find(|key| !read.keys.iter().any(|seen| seen == *key))
    {
        return Err(at(format!("has no {missing:?}")));
    }
    let (Some(found), Some(stamped), Some(cells), Some(rules), Some(cited)) =
        (read.config, read.inputs, read.cells, read.rules, read.cited)
    else {
        unreachable!("every key the head line must hold was read")
    };
    if found != paths.config {
        return Err(at(format!("is {found}'s, not {}'s", paths.config)));
    }
    if stamped != inputs {
        return Err(at(format!(
            "is stamped {stamped:?} where its head records {inputs:?}"
        )));
    }
    let mut seen: HashSet<KernCell> = HashSet::default();
    let cells: Vec<KernCell> = cells
        .into_iter()
        .filter(|cell| seen.insert(cell.clone()))
        .collect();
    let mut cited_all: HashSet<String> = cited.into_iter().collect();
    cited_all.extend(rules.provenance);
    let beside = read.beside.map(|list| {
        list.map(|mut labels| {
            labels.sort_unstable();
            labels.dedup();
            labels
        })
    });
    let text = std::fs::read_to_string(&paths.joins)
        .map_err(|error| format!("{}: {error}", paths.joins))?;
    let joins = ams_kernel::artifacts::read_join_tsv(&text)
        .map_err(|error| format!("{}: {error}", paths.joins))?;
    if joins.config != paths.config {
        return Err(format!(
            "{}: the join table is {}'s, not {}'s",
            paths.joins, joins.config, paths.config
        ));
    }
    let table = Table {
        config: paths.config.clone(),
        cells,
        beside,
        cited: cited_all,
        rules: rules.count,
    };
    Ok((table, joins))
}

/// The position of `key` in [`BESIDE_KEYS`].
fn beside_position(key: &str) -> Option<usize> {
    BESIDE_KEYS.iter().position(|known| *known == key)
}

/// The head line read as it streams, keeping only what the glyph chain reads: a configuration's line is megabytes of JSON, mostly rules whose slots list every member, and a tree of it would hold several times that.
mod head_line {
    use std::fmt;

    use ams_kernel::kern_input::KernCell;
    use serde::de::{self, Deserialize, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor};

    use super::beside_position;

    /// The keys the line held, in order, and the values the glyph chain reads.
    #[derive(Default)]
    pub struct Line {
        pub keys: Vec<String>,
        pub config: Option<String>,
        pub inputs: Option<String>,
        pub cells: Option<Vec<KernCell>>,
        pub rules: Option<Rules>,
        pub cited: Option<Vec<String>>,
        pub beside: [Option<Vec<String>>; 6],
    }

    /// Reads the line's object, refusing a key it holds twice and skipping the values of the keys the glyph chain does not read.
    pub struct LineVisitor;

    impl<'de> Visitor<'de> for LineVisitor {
        type Value = Line;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Line, A::Error> {
            let mut line = Line::default();
            while let Some(key) = map.next_key::<String>()? {
                if line.keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                match key.as_str() {
                    "config" => line.config = Some(map.next_value()?),
                    "inputs" => line.inputs = Some(map.next_value()?),
                    "cells" => {
                        let cells: Vec<Cell> = map.next_value()?;
                        line.cells = Some(cells.into_iter().map(|cell| cell.0).collect());
                    }
                    "rules" => line.rules = Some(map.next_value()?),
                    "cited_provenance" => line.cited = Some(map.next_value()?),
                    other => match beside_position(other) {
                        Some(position) => line.beside[position] = Some(map.next_value()?),
                        None => {
                            map.next_value::<IgnoredAny>()?;
                        }
                    },
                }
                line.keys.push(key);
            }
            Ok(line)
        }
    }

    /// A cell, `[rune, stance, entry, exit, [adjustments]]`.
    struct Cell(KernCell);

    impl<'de> Deserialize<'de> for Cell {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            let (rune, stance, entry, exit, adjustments) =
                <(String, String, Option<String>, Option<String>, Vec<String>)>::deserialize(
                    deserializer,
                )?;
            Ok(Cell(KernCell {
                rune,
                stance,
                entry,
                exit,
                adjustments,
            }))
        }
    }

    /// How many rules the line holds and every provenance string they carry, each rule checked to be the nine fields `artifacts::write_windows` writes: `[input, five slots, outcome, provenance, joint]`, each slot null or a list of strings, the input and the outcome strings, the provenance a list of strings and the flag a boolean.
    #[derive(Default)]
    pub struct Rules {
        pub count: usize,
        pub provenance: Vec<String>,
    }

    impl<'de> Deserialize<'de> for Rules {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RulesVisitor;
            impl<'de> Visitor<'de> for RulesVisitor {
                type Value = Rules;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a list of rules")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
                    let mut rules = Rules::default();
                    while let Some(rule) = seq.next_element::<Rule>()? {
                        rules.count += 1;
                        rules.provenance.extend(rule.0);
                    }
                    Ok(rules)
                }
            }
            deserializer.deserialize_seq(RulesVisitor)
        }
    }

    /// One rule's provenance.
    struct Rule(Vec<String>);

    impl<'de> Deserialize<'de> for Rule {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RuleVisitor;
            impl<'de> Visitor<'de> for RuleVisitor {
                type Value = Rule;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a rule's nine fields")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rule, A::Error> {
                    let short = |read: usize| de::Error::invalid_length(read, &RuleVisitor);
                    seq.next_element::<AnyString>()?.ok_or_else(|| short(0))?;
                    for read in 1..6 {
                        seq.next_element::<Option<Vec<AnyString>>>()?
                            .ok_or_else(|| short(read))?;
                    }
                    seq.next_element::<AnyString>()?.ok_or_else(|| short(6))?;
                    let provenance: Vec<String> = seq.next_element()?.ok_or_else(|| short(7))?;
                    seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
                    if seq.next_element::<IgnoredAny>()?.is_some() {
                        return Err(de::Error::invalid_length(10, &RuleVisitor));
                    }
                    Ok(Rule(provenance))
                }
            }
            deserializer.deserialize_seq(RuleVisitor)
        }
    }

    /// A string whose text is not kept.
    struct AnyString;

    impl<'de> Deserialize<'de> for AnyString {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct StringVisitor;
            impl Visitor<'_> for StringVisitor {
                type Value = AnyString;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a string")
                }

                fn visit_str<E: de::Error>(self, _text: &str) -> Result<AnyString, E> {
                    Ok(AnyString)
                }
            }
            deserializer.deserialize_str(StringVisitor)
        }
    }
}

#[cfg(test)]
mod tests {
    use std::path::PathBuf;

    use super::*;

    const LINE: &str = r#"{"config":"default","inputs":"stamp","identity_guard_rules":0,"cited_provenance":["c"],"cells":[["qsIt","sole",null,"baseline",[]],["qsIt","sole",null,"baseline",[]],["qsTea","full","baseline",null,["locked"]]],"deep_classes":[],"rules":[["qsIt",null,["a","b"],null,null,null,"out",["p","q"],false]],"certificates":[[]],"zwnj_before":["b","a","a"],"edge_after":[]}"#;
    const JOINS: &str = "# join table, config default\nleft\tright\tjunction\textension\nqsIt.sole\tqsTea.full\tbreak\t0\n";

    fn scratch(name: &str) -> PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/tables")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        directory
    }

    /// Writes a head file holding `line`, its windows head stamped `stamp`, and the join table, and returns their paths.
    fn written(name: &str, line: &str, stamp: &str) -> TablePaths {
        let directory = scratch(name);
        let packed = gzip::pack(format!("{WINDOWS_MARKER}{line}\n").as_bytes());
        let head_file = directory.join("windows-default.head.json.gz");
        std::fs::write(&head_file, &packed).expect("writable");
        let digest: String = sha2::Sha256::digest(&packed)
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let head = serde_json::json!({
            "format": HEAD_FORMAT,
            "output": "windows-default.tsv.gz",
            "generation": 2,
            "content": 0,
            "stamps": {"inputs": stamp, "head_file": {"name": "windows-default.head.json.gz", "size": packed.len(), "sha256": digest}},
            "base": {"name": "windows-default.tsv.gz.2.base", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0},
            "segments": [{"name": "windows-default.tsv.gz.2.1.delta", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0}],
            "merge": "key",
        });
        let head_path = directory.join("windows-default.tsv.gz.head");
        std::fs::write(&head_path, head.to_string()).expect("writable");
        let joins = directory.join("joins-default.tsv");
        std::fs::write(&joins, JOINS).expect("writable");
        let text = |path: &Path| path.to_str().expect("Unicode").to_owned();
        TablePaths {
            config: "default".to_owned(),
            head: text(&head_path),
            head_file: text(&head_file),
            joins: text(&joins),
        }
    }

    /// The cells come once each in the head's order, the beside lists sorted with no repeat and absent where the head lacks them, the cited provenance with every rule's, and the join rows.
    #[test]
    fn a_head_reads_as_the_glyph_chain_keeps_it() {
        let (table, joins) = read_table(&written("whole", LINE, "stamp"), "stamp").expect("reads");
        assert_eq!(table.cells.len(), 2);
        assert_eq!(table.cells[1].adjustments, ["locked"]);
        assert_eq!(table.beside[0], Some(vec!["a".to_owned(), "b".to_owned()]));
        assert_eq!(table.beside[1], None);
        assert_eq!(table.beside[3], Some(Vec::new()));
        let mut cited: Vec<&String> = table.cited.iter().collect();
        cited.sort();
        assert_eq!(cited, ["c", "p", "q"]);
        assert_eq!(table.rules, 1);
        assert_eq!(joins.rows.len(), 1);
    }

    /// A head line the writers never write, a stamp other than the build's, and a head file other than the one the head records are refused by name.
    #[test]
    fn a_table_the_build_never_left_is_refused() {
        let refusal = |name: &str, line: &str, stamp: &str| {
            read_table(&written(name, line, stamp), "stamp").expect_err("refused")
        };
        assert!(
            refusal("stamp", LINE, "other")
                .contains("the head is stamped \"other\" where the build is stamped \"stamp\"")
        );
        assert!(
            refusal("config", &LINE.replace("\"default\"", "\"ss03\""), "stamp")
                .contains("is ss03's, not default's")
        );
        assert!(
            refusal(
                "twice",
                &LINE.replace(
                    "\"edge_after\":[]",
                    "\"edge_after\":[],\"config\":\"default\""
                ),
                "stamp"
            )
            .contains("holds \"config\" twice")
        );
        assert!(
            refusal(
                "missing",
                &LINE.replace("\"deep_classes\":[],", ""),
                "stamp"
            )
            .contains("has no \"deep_classes\"")
        );
        assert!(
            refusal("rule", &LINE.replace(",false]]", "]]"), "stamp").contains("does not read")
        );
        assert!(
            refusal(
                "inputs",
                &LINE.replace("\"inputs\":\"stamp\"", "\"inputs\":\"other\""),
                "stamp"
            )
            .contains("is stamped \"other\" where its head records \"stamp\"")
        );
        let paths = written("digest", LINE, "stamp");
        std::fs::write(&paths.head_file, gzip::pack(b"other\n")).expect("writable");
        assert!(read_table(&paths, "stamp").expect_err("refused").ends_with(
            "is not the head file its head records: the build that wrote it never committed"
        ));
    }
}
