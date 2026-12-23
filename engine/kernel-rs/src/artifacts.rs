//! Produces the four outputs of one configuration's fold: `settlement-<config>.tsv`, `joins-<config>.tsv`, the windows enumeration, and the table digest ([`table_digest`]). Separators, the `-` for an absent slot, and every ordering match the writers and readers in `engine/pipeline/table.py`. `engine/test_windows.py` reads a built artifact back through `table.read_windows` and `table.read_join_tsv`, writes it again with `DecisionTable.write_tsv` and `JoinTable.write_tsv`, and requires the same bytes and the same `table.table_digest`.
//!
//! The windows payload is written uncompressed, and its head line always comes first. With no previous rows the payload is the whole enumeration, the head line, the column line and every row, which the build crate (`engine/build-rs/src/windows_parts.rs`) packs into a new base of the configuration's windows output, gzipped with a zeroed timestamp. With previous rows, the base and segments the output's head lists ([`crate::row_merge`]), the payload is the head line and then only the rows that differ from them, an upsert for a row whose key is new or whose outcome changed and a tombstone for a key that is gone, which it packs into the output's next segment. Either way it keeps the head line as the output's head file, which every reader of the head reads, and the materialized form of the output, its head file's line, the column line and its merged rows, is the whole enumeration this build would have written. This keeps the compressor out of the crate, whose only dependency is serde_json, and makes the decompressed bytes the artifact's identity.
//!
//! The digest is not written to a file. `build-tables` prints it on stdout as one JSON line per configuration, and the caller keeps it. No other step reads it, and a file would be one more copy that could go stale.
//!
//! [`table_digest`] feeds SHA-256 section by section and reuses one line buffer for the window, join, and cell rows, so its memory does not grow with the number of windows. Writing and hashing the windows share the row formatter but are separate passes.

use std::fmt::Write as _;
use std::io::Write as _;
use std::path::Path;
use std::rc::Rc;

use crate::emit::{escape_into, json_string};
use crate::fold::{DecisionTable, JoinRow, JoinTable, Rule};
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::row_merge;
use crate::sha256;
use crate::stream::{TransitionRow, cell_key};
use crate::types::{CellId, adjustment_text};

/// The marker the windows head line carries, `table.WINDOWS_FORMAT`.
pub const WINDOWS_FORMAT: &str = "ams-windows/3";

/// The column line that precedes the window rows, `table.WINDOWS_COLUMNS`.
const WINDOWS_COLUMNS: [&str; 7] = [
    "input",
    "left",
    "lookahead1",
    "lookahead2",
    "lookahead3",
    "lookahead4",
    "outcome",
];

/// One slot as the TSV and the digest write it: the members joined by spaces, or `-` for a slot the rule leaves unconstrained. An empty class is also written `-`, as Python's truthiness test on the tuple does.
fn slot_text(slot: &Option<Vec<Rc<str>>>) -> String {
    match slot {
        Some(members) if !members.is_empty() => members
            .iter()
            .map(|member| &**member)
            .collect::<Vec<&str>>()
            .join(" "),
        _ => "-".to_owned(),
    }
}

/// One rule's provenance as the TSV and the digest write it: the pointers joined by `; `, with empty pointers dropped and repeats removed in first-seen order.
fn provenance_text(rule: &Rule) -> String {
    let mut seen: Vec<&str> = Vec::new();
    for pointer in &rule.provenance {
        if !pointer.is_empty() && !seen.contains(&pointer.as_str()) {
            seen.push(pointer);
        }
    }
    seen.join("; ")
}

/// The nine tab-separated fields of one settlement row, shared by the TSV and the digest.
fn rule_line(rule: &Rule) -> String {
    [
        (*rule.input_glyph).to_owned(),
        slot_text(&rule.backtrack),
        slot_text(&rule.look1),
        slot_text(&rule.look2),
        slot_text(&rule.look3),
        slot_text(&rule.look4),
        (*rule.outcome).to_owned(),
        if rule.joint { "joint" } else { "-" }.to_owned(),
        provenance_text(rule),
    ]
    .join("\t")
}

/// `DecisionTable.write_tsv`: the config comment, the column line, then one line per rule in emission order.
pub fn settlement_tsv(decision: &DecisionTable) -> String {
    let mut out = format!("# settlement table, config {}\n", decision.config);
    out.push_str(
        "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n",
    );
    for rule in &decision.rules {
        out.push_str(&rule_line(rule));
        out.push('\n');
    }
    out
}

/// The column line that follows the config comment in every settlement TSV. [`read_settlement_tsv`] requires it.
const SETTLEMENT_COLUMNS: &str =
    "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance";

/// The rules of the settlement TSV at `path` ([`read_settlement_tsv`]). With `wanted`, the SHA-256 of the table the caller means in lowercase hex, a file of any other bytes is an error, and the bytes hashed are the bytes parsed, so a table edited or replaced after its build is refused whatever its rules say.
pub fn read_settlement_at(path: &Path, wanted: Option<&str>) -> Result<Vec<Rule>, String> {
    let read = || {
        let bytes = std::fs::read(path).map_err(|error| error.to_string())?;
        if let Some(wanted) = wanted {
            let held = sha256::digest_hex(&bytes);
            if held != wanted {
                return Err(format!(
                    "the file's SHA-256 is {held}, where --settlement-sha256= names {wanted}, so it is not the table the caller means"
                ));
            }
        }
        let text = std::str::from_utf8(&bytes).map_err(|error| error.to_string())?;
        read_settlement_tsv(text)
    };
    read().map_err(|error| format!("{}: {error}", path.display()))
}

/// The inverse of [`settlement_tsv`]: the rules of a persisted `settlement-<config>.tsv` in file order, which is the emission order of the shipped GSUB. The string replay ([`crate::replay`], through `fanout::run_config_replay`) and the `replay-emitted` walk read a build's rules through this instead of recomputing the fixpoint. A round-trip test over the fixture's tables checks it against the writer. It fails on input the writer would not produce: a missing config comment, a different column line, a row that is not nine fields, or a joint flag other than `joint` or `-`.
///
/// Every label is allocated once per table and shared by each rule that names it.
///
/// A `-` reads back as an unconstrained slot, so a rule whose class was empty would read back unconstrained. A folded table has no such rule: it would match no window, and the fold fails on a rule that no row first-matches.
pub fn read_settlement_tsv(text: &str) -> Result<Vec<Rule>, String> {
    let mut lines = text.lines();
    match lines.next() {
        Some(head) if head.starts_with("# settlement table, config ") => {}
        _ => return Err("not a settlement table: no config comment on the first line".to_owned()),
    }
    if lines.next() != Some(SETTLEMENT_COLUMNS) {
        return Err("not a settlement table: the second line is not the column line".to_owned());
    }
    let mut rules: Vec<Rule> = Vec::new();
    let mut names: HashMap<&str, Rc<str>> = HashMap::default();
    for (position, line) in lines.enumerate() {
        let fields: Vec<&str> = line.split('\t').collect();
        let [
            input,
            backtrack,
            look1,
            look2,
            look3,
            look4,
            outcome,
            joint,
            provenance,
        ] = fields.as_slice()
        else {
            return Err(format!(
                "settlement row {} has {} tab-separated fields, expected 9",
                position + 1,
                fields.len()
            ));
        };
        let joint = match *joint {
            "joint" => true,
            "-" => false,
            other => {
                return Err(format!(
                    "settlement row {} has joint flag {other:?}, expected joint or -",
                    position + 1
                ));
            }
        };
        rules.push(Rule {
            input_glyph: intern(&mut names, input),
            backtrack: slot_members(&mut names, backtrack),
            look1: slot_members(&mut names, look1),
            look2: slot_members(&mut names, look2),
            look3: slot_members(&mut names, look3),
            look4: slot_members(&mut names, look4),
            outcome: intern(&mut names, outcome),
            provenance: provenance
                .split("; ")
                .filter(|pointer| !pointer.is_empty())
                .map(str::to_owned)
                .collect(),
            joint,
        });
    }
    Ok(rules)
}

/// One slot's members as [`slot_text`] wrote them, or `None` for the `-` of an unconstrained slot.
fn slot_members<'t>(names: &mut HashMap<&'t str, Rc<str>>, text: &'t str) -> Option<Vec<Rc<str>>> {
    if text == "-" {
        return None;
    }
    Some(
        text.split(' ')
            .map(|member| intern(names, member))
            .collect(),
    )
}

/// The one shared allocation of `text` among the labels [`read_settlement_tsv`] has read.
fn intern<'t>(names: &mut HashMap<&'t str, Rc<str>>, text: &'t str) -> Rc<str> {
    Rc::clone(names.entry(text).or_insert_with(|| Rc::from(text)))
}

/// The comment that opens every join TSV, before its configuration.
const JOIN_COMMENT: &str = "# join table, config ";

/// The column line that follows the config comment in every join TSV, `table.JOIN_COLUMNS`. [`read_join_tsv`] requires it.
const JOIN_COLUMNS: &str = "left\tright\tjunction\textension";

/// `JoinTable.write_tsv`.
pub fn join_tsv(joins: &JoinTable) -> String {
    let mut out = format!("{JOIN_COMMENT}{}\n", joins.config);
    out.push_str(JOIN_COLUMNS);
    out.push('\n');
    for row in &joins.rows {
        let _ = writeln!(
            out,
            "{}\t{}\t{}\t{}",
            row.left, row.right, row.junction, row.extension
        );
    }
    out
}

/// The inverse of [`join_tsv`], `table.read_join_tsv`: a join TSV's configuration and rows in file order. The kern stage's break collection reads each configuration's join rows through this ([`crate::kern_breaks`]), from the file a build wrote or from the pipe `kernel_exec.resolve_kern` writes them into. A round-trip test over the fixture's tables checks it against the writer. It fails on input the writer would not produce: a missing config comment, a different column line, a row that is not four fields, or an extension that is not an integer. Every label is allocated once per table and shared by each row that names it.
pub fn read_join_tsv(text: &str) -> Result<JoinTable, String> {
    let mut lines = text.lines();
    let Some(config) = lines
        .next()
        .and_then(|head| head.strip_prefix(JOIN_COMMENT))
    else {
        return Err("not a join table: no config comment on the first line".to_owned());
    };
    if lines.next() != Some(JOIN_COLUMNS) {
        return Err("not a join table: the second line is not the column line".to_owned());
    }
    let mut rows = Vec::new();
    let mut names: HashMap<&str, Rc<str>> = HashMap::default();
    for (position, line) in lines.enumerate() {
        let number = position + 3;
        let fields: Vec<&str> = line.split('\t').collect();
        let [left, right, junction, extension] = fields.as_slice() else {
            return Err(format!(
                "line {number} has {} tab-separated fields, expected 4",
                fields.len()
            ));
        };
        let extension = extension.parse::<i64>().map_err(|_| {
            format!("line {number} has the extension {extension:?}, which is not an integer")
        })?;
        rows.push(JoinRow {
            left: intern(&mut names, left),
            right: intern(&mut names, right),
            junction: (*junction).to_owned(),
            extension,
        });
    }
    Ok(JoinTable {
        config: config.to_owned(),
        rows,
    })
}

/// The cells of one table, sorted by `table._cell_key` and deduplicated, as the windows head and the digest both list them. The deduplication matches `DecisionTable._cells`, which is a `frozenset`.
fn sorted_cells<'a>(index: &SpecIndex, cells: &'a [CellId]) -> Vec<&'a CellId> {
    let mut keyed: Vec<(crate::stream::CellKey, &CellId)> = cells
        .iter()
        .map(|cell| (cell_key(index, cell), cell))
        .collect();
    keyed.sort_by(|left, right| left.0.cmp(&right.0));
    // Deduplicate across the whole list. The sort key is the label view, and an adjacent-only dedup would be correct only if `_cell_key` were injective, which this code does not assume.
    let mut counted: HashSet<&CellId> = HashSet::default();
    keyed.retain(|(_, cell)| counted.insert(*cell));
    keyed.into_iter().map(|(_, cell)| cell).collect()
}

/// Writes the uncompressed windows payload to `path`: a head line with the format marker and a JSON head, then, with no `previous` rows, the column line and one row per enumerated window, and with them, the rows that differ, merged by key.
///
/// The head's keys, in order, are `config`, `inputs` (the fingerprint of the sources the table was built from), `identity_guard_rules`, `cited_provenance`, `cells`, `deep_classes`, `rules`, `certificates`, `imports`, `fold_order`, `buckets`, `zwnj_before`, `zwnj_after`, `edge_before`, `edge_after`, `namer_dot_before`, and `namer_dot_after`, and in the table `every-set` a last one, `passed_over`, the count of the windows the enumeration left without a row because their letters disagree on a set and their records conflict ([`crate::stream::FixpointProduct::passed_over`]). The set-valued ones are sorted here. `table.read_windows` reads the keys by name. `certificates` holds one token list per rule, in rule order: the strings from [`crate::certificate`] that should make each rule fire, which the build's witness stage settles; a guard rule's list starts with [`crate::certificate::GUARD_MARKER`] and the configuration it settles under. `imports` holds the windows the table took from other configurations ([`crate::crossconfig`]), in key order, each as its six labels, its outcome, and the configuration it is live in. `fold_order`, the build's configurations in the order the emitter folds them, and `buckets`, one per rule in rule order, are where the exchange expects the emitter to ship the rules ([`crate::crossconfig::Spellings::fold_order`], [`crate::crossconfig::rule_buckets`]), which the emission checks (`fold` in engine/build-rs/src/emit_gsub.rs); both are empty outside a table build. These four are left out of `table.table_digest` and `table.windows_digest` because they are evidence about the rules, not part of the rules; the rules an import shapes are in both digests. `zwnj_before` and `zwnj_after` are the cells settled immediately before and after a ZWNJ ([`crate::fold::boundary_cells`]), which the kern stage's break collection ([`crate::kern_breaks`]) takes as the breaks a ZWNJ separates, and the `edge_` and `namer_dot_` pairs are the same sets beside the run edge and the namer dot, which it takes as the cells a non-letter glyph stands beside; all six are a function of the window rows, which both digests cover, so neither digest reads them.
///
/// With `previous`, the configuration's previous rows ([`row_merge::KeyedMerge`]), its own rows are merged against them in key order and only the rows that differ are written, each as a segment row: `+\t<row>` for a key the previous rows lack or hold with another outcome, and `-\t<six key fields>` for a key they hold that this table lacks. A row that is the same is written not at all. The table's own rows must strictly ascend by key, as every part's do, and a refusal names what failed. There is no size test: however many rows differ, they are all written as rows that differ.
///
/// `path` may name `/dev/fd/N`, a pipe the process inherits, as `kernel_exec.stream_payloads` hands one. Returns the bytes the file took, counted beneath the buffer, which `build-tables` answers beside the digest so that a caller reading the payload from a pipe can check that it received every one.
pub fn write_windows(
    index: &SpecIndex,
    decision: &DecisionTable,
    inputs: &str,
    path: &Path,
    previous: Option<&mut row_merge::KeyedMerge<'_>>,
) -> Result<u64, String> {
    let fail = |error: std::io::Error| format!("{}: {error}", path.display());
    let file = std::fs::File::create(path).map_err(fail)?;
    let mut out = std::io::BufWriter::with_capacity(
        1 << 20,
        Counted {
            sink: file,
            bytes: 0,
        },
    );
    let mut line = String::new();
    line.push_str("# ");
    line.push_str(WINDOWS_FORMAT);
    line.push('\t');
    head_into(&mut line, index, decision, inputs);
    line.push('\n');
    let Some(previous) = previous else {
        line.push_str(&WINDOWS_COLUMNS.join("\t"));
        line.push('\n');
        out.write_all(line.as_bytes()).map_err(fail)?;
        for row in &decision.transitions {
            line.clear();
            window_line_into(&mut line, &row, decision);
            out.write_all(line.as_bytes()).map_err(fail)?;
        }
        out.flush().map_err(fail)?;
        return Ok(out.get_ref().bytes);
    };
    out.write_all(line.as_bytes()).map_err(fail)?;
    let mut prior = Vec::new();
    let mut held = previous.next_into(&mut prior)?;
    let mut last: Option<TransitionRow> = None;
    for row in &decision.transitions {
        if let Some(before) = &last
            && row.key(&decision.labels) <= before.key(&decision.labels)
        {
            return Err(format!(
                "{}: the table's rows are not in strictly ascending key order: {:?} follows {:?}",
                decision.config,
                row.key(&decision.labels),
                before.key(&decision.labels)
            ));
        }
        last = Some(row);
        line.clear();
        window_line_into(&mut line, &row, decision);
        let key = &line.as_bytes()[..line.rfind('\t').expect("a window row has seven fields")];
        while held && row_merge::compare_keys(prior_key(&prior), key) == std::cmp::Ordering::Less {
            write_tombstone(&mut out, prior_key(&prior)).map_err(fail)?;
            held = previous.next_into(&mut prior)?;
        }
        if held && prior_key(&prior) == key {
            if prior != line.as_bytes() {
                write_upsert(&mut out, line.as_bytes()).map_err(fail)?;
            }
            held = previous.next_into(&mut prior)?;
        } else {
            write_upsert(&mut out, line.as_bytes()).map_err(fail)?;
        }
    }
    while held {
        write_tombstone(&mut out, prior_key(&prior)).map_err(fail)?;
        held = previous.next_into(&mut prior)?;
    }
    out.flush().map_err(fail)?;
    Ok(out.get_ref().bytes)
}

/// A sink beside the count of the bytes it took.
struct Counted<W> {
    sink: W,
    bytes: u64,
}

impl<W: std::io::Write> std::io::Write for Counted<W> {
    fn write(&mut self, buffer: &[u8]) -> std::io::Result<usize> {
        let taken = self.sink.write(buffer)?;
        self.bytes += taken as u64;
        Ok(taken)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.sink.flush()
    }
}

/// The key of a previous row the merge yielded: everything before its last tab.
fn prior_key(row: &[u8]) -> &[u8] {
    let end = row
        .iter()
        .rposition(|byte| *byte == b'\t')
        .expect("the merge yields window rows");
    &row[..end]
}

fn write_upsert(out: &mut impl std::io::Write, row: &[u8]) -> std::io::Result<()> {
    out.write_all(&[row_merge::UPSERT, b'\t'])?;
    out.write_all(row)
}

fn write_tombstone(out: &mut impl std::io::Write, key: &[u8]) -> std::io::Result<()> {
    out.write_all(&[row_merge::TOMBSTONE, b'\t'])?;
    out.write_all(key)?;
    out.write_all(b"\n")
}

fn head_into(out: &mut String, index: &SpecIndex, decision: &DecisionTable, inputs: &str) {
    let mut cited: Vec<&str> = decision
        .cited_provenance
        .iter()
        .map(String::as_str)
        .collect();
    cited.sort_unstable();
    cited.dedup();
    let cited: Vec<String> = cited.iter().map(|pointer| json_string(pointer)).collect();
    let cells: Vec<String> = sorted_cells(index, &decision.cells)
        .into_iter()
        .map(|cell| cell_json(index, cell))
        .collect();
    let mut classes: Vec<&(String, Vec<String>)> = decision.deep_classes.iter().collect();
    classes.sort();
    let classes: Vec<String> = classes
        .iter()
        .map(|(token, members)| {
            let quoted: Vec<String> = members.iter().map(|member| json_string(member)).collect();
            format!("[{},[{}]]", json_string(token), quoted.join(","))
        })
        .collect();
    let rules: Vec<String> = decision.rules.iter().map(rule_json).collect();
    let certificates: Vec<String> = decision
        .certificates
        .iter()
        .map(|tokens| {
            let quoted: Vec<String> = tokens.iter().map(|token| json_string(token)).collect();
            format!("[{}]", quoted.join(","))
        })
        .collect();
    let imports: Vec<String> = decision
        .imports
        .iter()
        .map(|fields| {
            let quoted: Vec<String> = fields.iter().map(|field| json_string(field)).collect();
            format!("[{}]", quoted.join(","))
        })
        .collect();
    let fold_order: Vec<String> = decision
        .fold_order
        .iter()
        .map(|token| json_string(token))
        .collect();
    let buckets: Vec<String> = decision
        .buckets
        .iter()
        .map(|bucket| bucket.to_string())
        .collect();
    let labels = |cells: &[String]| -> String {
        let quoted: Vec<String> = cells.iter().map(|label| json_string(label)).collect();
        quoted.join(",")
    };
    let _ = write!(
        out,
        "{{\"config\":{},\"inputs\":{},\"identity_guard_rules\":{},\"cited_provenance\":[{}],\"cells\":[{}],\"deep_classes\":[{}],\"rules\":[{}],\"certificates\":[{}],\"imports\":[{}],\"fold_order\":[{}],\"buckets\":[{}],\"zwnj_before\":[{}],\"zwnj_after\":[{}],\"edge_before\":[{}],\"edge_after\":[{}],\"namer_dot_before\":[{}],\"namer_dot_after\":[{}]",
        json_string(&decision.config),
        json_string(inputs),
        decision.identity_guard_rules,
        cited.join(","),
        cells.join(","),
        classes.join(","),
        rules.join(","),
        certificates.join(","),
        imports.join(","),
        fold_order.join(","),
        buckets.join(","),
        labels(&decision.zwnj_before),
        labels(&decision.zwnj_after),
        labels(&decision.edge_before),
        labels(&decision.edge_after),
        labels(&decision.namer_dot_before),
        labels(&decision.namer_dot_after)
    );
    if let Some(passed_over) = decision.passed_over {
        let _ = write!(out, ",\"passed_over\":{passed_over}");
    }
    out.push('}');
}

/// One cell as the windows head writes it and `table.read_windows` reads it: the rune, the stance, the two heights with `null` for an absent side, and the adjustment tokens.
fn cell_json(index: &SpecIndex, cell: &CellId) -> String {
    let adjustments: Vec<String> = cell
        .adjustments
        .iter()
        .map(|token| json_string(&adjustment_text(index, *token)))
        .collect();
    format!(
        "[{},{},{},{},[{}]]",
        json_string(index.resolve(cell.rune)),
        json_string(index.resolve(cell.stance)),
        cell.entry.map_or_else(
            || "null".to_owned(),
            |height| json_string(index.resolve(height))
        ),
        cell.exit.map_or_else(
            || "null".to_owned(),
            |height| json_string(index.resolve(height))
        ),
        adjustments.join(",")
    )
}

/// One rule as the windows head writes it, matching `table._rule_row`: the input, the five slots as member arrays or `null`, the outcome, the provenance unchanged, and the joint flag.
fn rule_json(rule: &Rule) -> String {
    let mut out = String::new();
    out.push('[');
    escape_into(&mut out, &rule.input_glyph);
    for slot in [
        &rule.backtrack,
        &rule.look1,
        &rule.look2,
        &rule.look3,
        &rule.look4,
    ] {
        out.push(',');
        match slot {
            None => out.push_str("null"),
            Some(members) => {
                out.push('[');
                for (position, member) in members.iter().enumerate() {
                    if position > 0 {
                        out.push(',');
                    }
                    escape_into(&mut out, member);
                }
                out.push(']');
            }
        }
    }
    out.push(',');
    escape_into(&mut out, &rule.outcome);
    out.push_str(",[");
    for (position, pointer) in rule.provenance.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        escape_into(&mut out, pointer);
    }
    out.push(']');
    out.push_str(if rule.joint { ",true]" } else { ",false]" });
    out
}

/// `table.table_digest`: one hash that shows whether two builds of one configuration agree on the ordered rules with their provenance and joint flags, every enumerated window row, the join rows, the reachable cells, the cited provenance, and the identity-guard count.
///
/// Only the cells section uses Python reprs instead of tab-joined text: an absent height is the string `None` and the adjustments are a tuple repr, because the Python function interpolates the dataclass fields into an f-string.
pub fn table_digest(index: &SpecIndex, decision: &DecisionTable, joins: &JoinTable) -> String {
    let mut digest = sha256::Sha256::new();
    let mut line = String::new();
    let _ = writeln!(&mut line, "config\t{}", decision.config);
    digest.update(line.as_bytes());
    for rule in &decision.rules {
        digest.update(rule_line(rule).as_bytes());
        digest.update(b"\n");
    }
    digest.update(b"--windows--\n");
    for row in &decision.transitions {
        line.clear();
        window_line_into(&mut line, &row, decision);
        digest.update(line.as_bytes());
    }
    digest.update(b"--joins--\n");
    for row in &joins.rows {
        line.clear();
        let _ = writeln!(
            &mut line,
            "{}\t{}\t{}\t{}",
            row.left, row.right, row.junction, row.extension
        );
        digest.update(line.as_bytes());
    }
    digest.update(b"--cells--\n");
    for cell in sorted_cells(index, &decision.cells) {
        let adjustments: Vec<String> = cell
            .adjustments
            .iter()
            .map(|token| crate::stream::python_repr(&adjustment_text(index, *token)))
            .collect();
        line.clear();
        let _ = writeln!(
            &mut line,
            "{}\t{}\t{}\t{}\t{}",
            index.resolve(cell.rune),
            index.resolve(cell.stance),
            cell.entry.map_or("None", |height| index.resolve(height)),
            cell.exit.map_or("None", |height| index.resolve(height)),
            crate::stream::python_tuple(&adjustments)
        );
        digest.update(line.as_bytes());
    }
    digest.update(b"--provenance--\n");
    let mut cited: Vec<&str> = decision
        .cited_provenance
        .iter()
        .map(String::as_str)
        .collect();
    cited.sort_unstable();
    cited.dedup();
    for pointer in cited {
        digest.update(pointer.as_bytes());
        digest.update(b"\n");
    }
    line.clear();
    let _ = writeln!(&mut line, "--guards--\t{}", decision.identity_guard_rules);
    digest.update(line.as_bytes());
    digest.finish()
}

/// One window row as seven tab-separated fields (six labels and the outcome) plus a newline, shared by the windows body and the digest.
fn window_line_into(out: &mut String, row: &TransitionRow, decision: &DecisionTable) {
    for label in row.key(&decision.labels) {
        out.push_str(label);
        out.push('\t');
    }
    out.push_str(decision.outcome(row));
    out.push('\n');
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures;

    /// The reader inverts the writer on a real fold: every rule of the fixture's table reads back unchanged and in order, and writing the rules again gives the same bytes.
    #[test]
    fn a_settlement_table_reads_back_into_the_rules_that_wrote_it() {
        use crate::fixpoint::{EnumerationModes, enumerate_transitions};
        use crate::fold::fold_product;

        let index = fixtures::mini();
        let product = enumerate_transitions(&index, &[], EnumerationModes::default())
            .expect("the fixture's fixpoint closes");
        let folded = fold_product(&index, product).expect("and folds");
        let text = settlement_tsv(&folded.decision);
        let rules = read_settlement_tsv(&text).expect("the writer's own bytes read back");
        assert_eq!(rules, folded.decision.rules);
        let again = DecisionTable {
            rules,
            ..folded.decision
        };
        assert_eq!(settlement_tsv(&again), text);
    }

    /// The join reader inverts the join writer on a real fold: the fixture's join table reads back as its configuration and its rows, in order, and writing them again gives the same bytes.
    #[test]
    fn a_join_table_reads_back_into_the_rows_that_wrote_it() {
        use crate::fixpoint::{EnumerationModes, enumerate_transitions};
        use crate::fold::fold_product;

        let index = fixtures::mini();
        let product = enumerate_transitions(&index, &[], EnumerationModes::default())
            .expect("the fixture's fixpoint closes");
        let joins = fold_product(&index, product).expect("and folds").joins;
        assert!(
            joins.rows.iter().any(|row| row.junction == "break")
                && joins.rows.iter().any(|row| row.junction != "break"),
            "the fixture's join table holds a break and a join"
        );
        let text = join_tsv(&joins);
        let read = read_join_tsv(&text).expect("the writer's own bytes read back");
        assert_eq!((&read.config, &read.rows), (&joins.config, &joins.rows));
        assert_eq!(join_tsv(&read), text);
    }

    /// The join reader fails on a file with no config comment, on a column line that differs from the writer's, on a row that is not four fields and on an extension that is not an integer, naming the line as `table.read_join_tsv` numbers it.
    #[test]
    fn a_join_table_the_writer_could_not_have_written_is_refused() {
        let good = "# join table, config ss03\nleft\tright\tjunction\textension\nqsPea\tqsTea\tbreak\t0\nqsPea.ex\tqsTea.en\tbaseline\t-1\n";
        let read = read_join_tsv(good).expect("two rows");
        assert_eq!(read.config, "ss03");
        assert_eq!(read.rows.len(), 2);
        assert_eq!(read.rows[1].extension, -1);
        assert!(read_join_tsv("").unwrap_err().contains("no config comment"));
        assert!(
            read_join_tsv("# join table, config default\nleft\tright\n")
                .unwrap_err()
                .contains("column line")
        );
        let short =
            "# join table, config default\nleft\tright\tjunction\textension\nqsPea\tqsTea\tbreak\n";
        assert!(read_join_tsv(short).unwrap_err().contains("line 3 has 3"));
        let wide = "# join table, config default\nleft\tright\tjunction\textension\nqsPea\tqsTea\tbreak\twide\n";
        assert!(read_join_tsv(wide).unwrap_err().contains("\"wide\""));
    }

    /// With previous rows, the windows payload is the head line and exactly the rows that differ, by key: an upsert for the row the previous rows lack, one for the row whose outcome they hold another way, and a tombstone for the key the table lacks, and nothing for a row that is the same. Merged over the previous rows, the segment gives the table's own rows, which is the whole payload's body.
    #[test]
    fn the_rows_that_differ_are_written_and_merge_back_into_the_table() {
        use crate::fixpoint::{EnumerationModes, enumerate_transitions};
        use crate::fold::fold_product;
        use crate::row_merge::KeyedMerge;
        use std::io::BufRead;

        let index = fixtures::mini();
        let product = enumerate_transitions(&index, &[], EnumerationModes::default())
            .expect("the fixture's fixpoint closes");
        let decision = fold_product(&index, product).expect("and folds").decision;
        let root = std::env::temp_dir().join(format!("ams-windows-delta-{}", std::process::id()));
        std::fs::create_dir_all(&root).expect("a scratch directory");
        let whole = root.join("whole.tsv");
        let whole_bytes =
            write_windows(&index, &decision, "stamp", &whole, None).expect("the whole payload");
        assert_eq!(
            whole_bytes,
            std::fs::metadata(&whole).expect("it stats").len(),
            "the count is every byte of the whole payload"
        );
        let text = std::fs::read_to_string(&whole).expect("it reads back");
        let rows: Vec<&str> = text.lines().skip(2).collect();
        let (dropped, changed, stray_after) = (rows[2], rows[5], rows[7]);
        let (changed_key, changed_outcome) = changed.rsplit_once('\t').expect("a window row");
        let (stray_key, stray_outcome) = stray_after.rsplit_once('\t').expect("a window row");
        let stray_key = format!("{stray_key}~");
        let mut previous = String::new();
        for row in &rows {
            if *row == dropped {
                continue;
            }
            if *row == changed {
                previous.push_str(&format!("{changed_key}\t{changed_outcome}.before\n"));
            } else {
                previous.push_str(row);
                previous.push('\n');
            }
            if *row == stray_after {
                previous.push_str(&format!("{stray_key}\t{stray_outcome}\n"));
            }
        }
        let previous_rows = previous.lines().count() as u64;
        let mut merge = KeyedMerge::new(
            "default",
            (Box::new(previous.as_bytes()), previous_rows),
            Vec::new(),
        )
        .expect("the previous rows open");
        let delta = root.join("delta.tsv");
        let delta_bytes = write_windows(&index, &decision, "stamp", &delta, Some(&mut merge))
            .expect("the rows that differ");
        let written = std::fs::read_to_string(&delta).expect("it reads back");
        assert_eq!(
            delta_bytes,
            written.len() as u64,
            "the count is every byte of the rows that differ"
        );
        let mut lines = written.lines();
        assert_eq!(
            lines.next(),
            text.lines().next(),
            "the head line comes first, as in the whole payload"
        );
        let mut expected = vec![
            format!("+\t{dropped}"),
            format!("+\t{changed}"),
            format!("-\t{stray_key}"),
        ];
        expected.sort_by(|left, right| {
            crate::row_merge::compare_keys(&left.as_bytes()[2..], &right.as_bytes()[2..])
        });
        assert_eq!(lines.map(str::to_owned).collect::<Vec<_>>(), expected);
        let segment: String = written
            .lines()
            .skip(1)
            .map(|line| format!("{line}\n"))
            .collect();
        let mut merged = KeyedMerge::new(
            "default",
            (Box::new(previous.as_bytes()), previous_rows),
            vec![(
                Box::new(segment.as_bytes()) as Box<dyn BufRead>,
                expected.len() as u64,
            )],
        )
        .expect("the parts merge");
        let mut line = Vec::new();
        let mut body = String::new();
        while merged.next_into(&mut line).expect("the merge reads") {
            body.push_str(std::str::from_utf8(&line).expect("text"));
        }
        assert_eq!(
            body,
            text.lines()
                .skip(2)
                .map(|row| format!("{row}\n"))
                .collect::<String>()
        );
        std::fs::remove_dir_all(&root).expect("the scratch directory is removable");
    }

    /// The reader fails on a file with no config comment, on a column line that differs from the writer's, and on a row with fewer than nine fields.
    #[test]
    fn a_settlement_table_the_writer_could_not_have_written_is_refused() {
        let good = "# settlement table, config default\n".to_owned()
            + SETTLEMENT_COLUMNS
            + "\nqsPea\t-\tqsTea qsIt\t-\t-\t-\tqsPea.half\t-\ta:b\n";
        let rules = read_settlement_tsv(&good).expect("one rule");
        assert_eq!(rules.len(), 1);
        assert_eq!(rules[0].backtrack, None);
        assert_eq!(
            rules[0].look1,
            Some(vec![Rc::from("qsTea"), Rc::from("qsIt")])
        );
        assert_eq!(rules[0].provenance, vec!["a:b".to_owned()]);
        assert!(!rules[0].joint);
        assert!(read_settlement_tsv("input\tbacktrack\n").is_err());
        assert!(read_settlement_tsv("# settlement table, config default\ninput\n").is_err());
        let short = "# settlement table, config default\n".to_owned()
            + SETTLEMENT_COLUMNS
            + "\nqsPea\t-\t-\n";
        assert!(read_settlement_tsv(&short).unwrap_err().contains("row 1"));
    }

    /// The cell list that the windows head and the digest share matches `DecisionTable._cells`, a frozenset: it is sorted into `_cell_key` order and lists a repeated cell once.
    #[test]
    fn the_cell_vocabulary_is_sorted_and_spells_a_cell_once() {
        let index = fixtures::mini();
        let pea = CellId {
            rune: fixtures::sym(&index, "qsPea"),
            stance: fixtures::sym(&index, "half"),
            entry: None,
            exit: Some(fixtures::sym(&index, "baseline")),
            adjustments: Vec::new(),
        };
        let tea = CellId {
            rune: fixtures::sym(&index, "qsTea"),
            stance: fixtures::sym(&index, "half"),
            entry: None,
            exit: None,
            adjustments: Vec::new(),
        };
        let counted = [tea.clone(), pea.clone(), pea.clone()];
        let spelled = sorted_cells(&index, &counted);
        assert_eq!(spelled, [&pea, &tea]);
    }
}
