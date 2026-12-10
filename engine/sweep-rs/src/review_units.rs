//! The review corpus's units: the visible changes a table diff makes, folded across the configurations they hold under, and the glyph and kern changes beside them. This restates `engine/review/diff_units.py`'s `UnitFinder` (`add_config`, `scan`, `units` and what they call), `merge`, `glyph_units`, `kern_changes` and `kern_units`, and is their specification in the crate; `diff_units.py`'s module docstring says what each kind of unit is and why.
//!
//! **Input.** Each configuration whose rows changed comes from the table diff ([`crate::table_diff`]) as its settlement and join entries and both tables' certificates ([`ConfigDiff`], `table_diff.ConfigDiff`). [`Finder::add_config`] counts its rows, keeps its settlement entries by letter (an input's base label, the label up to its first dot) and each letter's buckets, and queues its part of the candidate scan: its changed letters in the order their first entry lists them, each with its spelling ([`SpecView::spelled`]) and its rules' certificate texts in either table, shortest first; the accept's sweep's texts under it; and its join rows, each with its cells' spellings and the kerning inventory's shortest text whose run in the new font holds the pair, where the new table holds it. [`Finder::scan`] writes one request (`review_scan.write_request`'s document), reads it as the scan reads every request ([`review_scan::parse_request`]), and runs it in this process ([`review_scan::run`]), its fonts' glyphs drawing alike or not as [`Fonts::unlike`] reads them.
//!
//! **The fold** ([`Finder::units`]). The cell changes, in (rune, old, new) order, each folded over the configurations whose candidates showed it ([`cover`]: of the texts the remaining configurations found, the first sixteen by (length, code points), the one that shows the change under the most remaining configurations, the first on a tie; a configuration whose own shortest texts do not hold a text is asked whether the text's two runs show the change); then the quiet letters, by rune, grouped by their text (the unattributed text, or else the first of the quiet certificate, the quiet text, the least certificate and the spelling), the attributed first; then the letters whose rows changed only in the records they credit, by rune, grouped by their shortest new certificate or spelling; then the join rows, by (left, right, `repr` of the old value, `repr` of the new), each folded over the configurations its text holds the pair under, then a unit with no text for the configurations no text was found for. A unit's configurations are listed in the settled configurations' order.
//!
//! **Merge** ([`merge`]). Join, settlement and glyph units with one text under one configuration set become one unit, and kern units with one text and configuration set become one among themselves; a quiet or provenance unit and a unit with no text stay as they are. A merged unit's members are ordered by kind (join, settlement, glyph, kern) and then by what each is ([`Subject::key`]); it takes the first member's kind, subject, configurations, text and how its text was found, the union of the members' kinds, sorted, each configuration's rows once each by (table, bucket, label) in the members' order, the first left glyph a member names, and every member's records once each.
//!
//! **Glyph units** ([`glyph_units`]), over each glyph [`crate::review_ink::Fonts::glyph_changes`] lists: the first of its side's eight shortest certificates (by length, code points, configuration and side) whose run in its side's font holds the glyph; else a code point either font's character map maps to it, alone, the lowest first, whose run holds it under some configuration; else the first of the kerning inventory's eight shortest texts holding it whose run holds it; listed under every configuration whose run of the text holds it in either font. Else its rune's letters alone under the overlay (`ss10`), when a run of them there holds it; else a unit with no text under every configuration.
//!
//! **Kern units** ([`kern_changes`], [`kern_units`]). Two `kern.tsv` tables are diffed by (leading side, following side): every pair whose value differs, a pair one table lacks counting as 0. A changed pair's text is the kerning inventory's witness of its pair where the inventory's pairs are the new table's rows side for side, else its two runes' letters; its configurations are the settled ones its row names, or `default`.
//!
//! **What this refuses that Python reads.** A kern table holding a row whose fields are not the eight `kern.TSV_COLUMNS` with an integer value written as Python's `str` writes one, a blank line, or two rows of one facing pair (the Python reader takes a value it cannot read as 0 and the last of two rows); and a kerning inventory that is there but does not parse as one or holds an index past its lists (the Python reader takes it as no inventory, or no witness).

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;

use serde_json::Value;

use crate::pyform::{Json, Py};
use crate::review_fragment::LETTERS;
use crate::review_ink::{Fonts, GlyphChange, Run, features_for};
use crate::review_scan;

/// The configurations the build settles, in the order a unit lists its configurations (`tablediff.SETTLED_CONFIGS`).
pub const SETTLED_CONFIGS: [&str; 6] = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];

/// The left glyph at a run's start (`diff_units.EDGE`).
pub const EDGE: &str = "#EDGE";

/// How many of a change's shortest texts the fold tries (`diff_units.FOLD_CANDIDATES`).
const FOLD_CANDIDATES: usize = 16;

/// How many of a glyph's shortest certificates, or kerning-inventory texts, are shaped (`diff_units.GLYPH_CERTIFICATE_TRIES`).
const GLYPH_TRIES: usize = 8;

/// The overlay configuration (`diff_units.OVERLAY_CONFIG`).
pub const OVERLAY: &str = "ss10";

/// The kind a substitution unit carries when its letter's own rows did not change (`diff_units.CONTEXT_KIND`).
pub const CONTEXT_KIND: &str = "context";

/// A text: its code points.
pub type Text = Vec<u32>;

/// Python's `(len(text), text)` order.
pub fn text_order(left: &[u32], right: &[u32]) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

/// A glyph or label's rune part (`diff_units.base_label`): the name up to its first dot.
pub fn base_label(name: &str) -> &str {
    name.split_once('.').map_or(name, |(head, _)| head)
}

// ---------------------------------------------------------------- the table diff's entries

/// A diff entry's bucket (`tablediff.DIFF_BUCKETS`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Bucket {
    Added,
    Removed,
    Regrouped,
    Changed,
    ProvenanceOnly,
}

impl Bucket {
    pub fn name(self) -> &'static str {
        match self {
            Self::Added => "added",
            Self::Removed => "removed",
            Self::Regrouped => "regrouped",
            Self::Changed => "changed",
            Self::ProvenanceOnly => "provenance-only",
        }
    }

    fn of(name: &str) -> Result<Self, String> {
        Ok(match name {
            "added" => Self::Added,
            "removed" => Self::Removed,
            "regrouped" => Self::Regrouped,
            "changed" => Self::Changed,
            "provenance-only" => Self::ProvenanceOnly,
            other => return Err(format!("{other:?} is not a bucket")),
        })
    }
}

/// A settlement row's key (`tablediff.SettlementKey`): its input and its five slots, each none or its members in byte order.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct SettlementKey {
    pub input: String,
    pub slots: [Option<Vec<String>>; 5],
}

impl SettlementKey {
    /// `SettlementKey.label`.
    pub fn label(&self) -> String {
        let part = |slot: &Option<Vec<String>>| {
            slot.as_ref()
                .map_or_else(|| "-".to_owned(), |members| members.join(" "))
        };
        let mut label = format!(
            "{} / {} / {} / {}",
            self.input,
            part(&self.slots[0]),
            part(&self.slots[1]),
            part(&self.slots[2])
        );
        for slot in &self.slots[3..] {
            if slot.is_some() {
                label.push_str(" / ");
                label.push_str(&part(slot));
            }
        }
        label
    }
}

/// A settlement row's value (`tablediff.SettlementValue`).
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct SettlementValue {
    pub outcome: String,
    pub joint: bool,
    pub provenance: String,
}

/// One settlement entry (`tablediff.SettlementDiffEntry`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SettlementEntry {
    pub bucket: Bucket,
    pub key: SettlementKey,
    pub old: Option<SettlementValue>,
    pub new: Option<SettlementValue>,
    pub paired: Vec<SettlementEntry>,
}

/// A join value (`tablediff.JoinValue`): the junction and the extension.
pub type JoinValue = (String, i64);

/// One join entry (`tablediff.JoinDiffEntry`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JoinEntry {
    pub bucket: Bucket,
    pub left: String,
    pub right: String,
    pub old: Option<JoinValue>,
    pub new: Option<JoinValue>,
}

impl JoinEntry {
    pub fn label(&self) -> String {
        format!("{} + {}", self.left, self.right)
    }
}

/// A changed row a unit stands for.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Entry {
    Settlement(Arc<SettlementEntry>),
    Join(Arc<JoinEntry>),
}

impl Entry {
    pub fn table(&self) -> &'static str {
        match self {
            Self::Settlement(_) => "settlement",
            Self::Join(_) => "join",
        }
    }

    pub fn bucket(&self) -> Bucket {
        match self {
            Self::Settlement(entry) => entry.bucket,
            Self::Join(entry) => entry.bucket,
        }
    }

    pub fn label(&self) -> String {
        match self {
            Self::Settlement(entry) => entry.key.label(),
            Self::Join(entry) => entry.label(),
        }
    }

    /// `diff_units._entry_key`.
    fn key(&self) -> (&'static str, Bucket, String) {
        (self.table(), self.bucket(), self.label())
    }
}

/// A certificate's (label, text) pair: a rule's input or outcome, and the text it spells, or none.
pub type Certificate = (String, Option<Text>);

/// One changed configuration's diff (`table_diff.ConfigDiff`).
#[derive(Debug)]
pub struct ConfigDiff {
    pub config: String,
    pub settlement: Vec<Arc<SettlementEntry>>,
    pub joins: Vec<Arc<JoinEntry>>,
    pub old_certificates: Vec<Certificate>,
    pub new_certificates: Vec<Certificate>,
    pub new_outcomes: Vec<Certificate>,
}

fn list<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| format!("{what} is not a list"))
}

fn string(value: &Value, what: &str) -> Result<String, String> {
    value
        .as_str()
        .map(str::to_owned)
        .ok_or_else(|| format!("{what} is not a string"))
}

fn text_of(value: &Value) -> Result<Option<Text>, String> {
    if value.is_null() {
        return Ok(None);
    }
    list(value, "a certificate's text")?
        .iter()
        .map(|point| {
            point
                .as_u64()
                .and_then(|point| u32::try_from(point).ok())
                .ok_or_else(|| "a certificate's text holds no code point".to_owned())
        })
        .collect::<Result<Text, String>>()
        .map(Some)
}

fn settlement_value(value: &Value) -> Result<Option<SettlementValue>, String> {
    if value.is_null() {
        return Ok(None);
    }
    let fields = list(value, "a settlement value")?;
    let [outcome, joint, provenance] = fields else {
        return Err("a settlement value is not three fields".to_owned());
    };
    Ok(Some(SettlementValue {
        outcome: string(outcome, "an outcome")?,
        joint: joint.as_bool().ok_or("a joint flag is not a boolean")?,
        provenance: string(provenance, "a provenance")?,
    }))
}

fn settlement_entry(value: &Value) -> Result<SettlementEntry, String> {
    let fields = list(value, "a settlement entry")?;
    let [bucket, key, old, new, paired] = fields else {
        return Err("a settlement entry is not five fields".to_owned());
    };
    let key_fields = list(key, "a settlement key")?;
    let [input, slots @ ..] = key_fields else {
        return Err("a settlement key is empty".to_owned());
    };
    let slots: Vec<Option<Vec<String>>> = slots
        .iter()
        .map(|slot| {
            if slot.is_null() {
                Ok(None)
            } else {
                list(slot, "a slot")?
                    .iter()
                    .map(|member| string(member, "a slot's member"))
                    .collect::<Result<Vec<String>, String>>()
                    .map(Some)
            }
        })
        .collect::<Result<_, String>>()?;
    let slots: [Option<Vec<String>>; 5] = slots
        .try_into()
        .map_err(|_| "a settlement key does not hold five slots".to_owned())?;
    Ok(SettlementEntry {
        bucket: Bucket::of(&string(bucket, "a bucket")?)?,
        key: SettlementKey {
            input: string(input, "an input")?,
            slots,
        },
        old: settlement_value(old)?,
        new: settlement_value(new)?,
        paired: list(paired, "a regrouped entry's members")?
            .iter()
            .map(settlement_entry)
            .collect::<Result<_, String>>()?,
    })
}

fn join_value(value: &Value) -> Result<Option<JoinValue>, String> {
    if value.is_null() {
        return Ok(None);
    }
    let fields = list(value, "a join value")?;
    let [junction, extension] = fields else {
        return Err("a join value is not two fields".to_owned());
    };
    Ok(Some((
        string(junction, "a junction")?,
        extension.as_i64().ok_or("an extension is not an integer")?,
    )))
}

fn join_entry(value: &Value) -> Result<JoinEntry, String> {
    let fields = list(value, "a join entry")?;
    let [bucket, key, old, new] = fields else {
        return Err("a join entry is not four fields".to_owned());
    };
    let [left, right] = list(key, "a join key")? else {
        return Err("a join key is not two cells".to_owned());
    };
    Ok(JoinEntry {
        bucket: Bucket::of(&string(bucket, "a bucket")?)?,
        left: string(left, "a cell")?,
        right: string(right, "a cell")?,
        old: join_value(old)?,
        new: join_value(new)?,
    })
}

/// A changed configuration's answer line of the table diff, as `table_diff.rs` writes it, as a [`ConfigDiff`]; the line comes from this crate, so its shape is only checked as far as reading it needs.
pub fn config_diff(record: &Value) -> Result<ConfigDiff, String> {
    let config = string(&record["config"], "a configuration")?;
    let within = |error: String| format!("the table diff's {config} answer: {error}");
    let settlement = list(&record["settlement"], "settlement")
        .and_then(|items| {
            items
                .iter()
                .map(|item| settlement_entry(item).map(Arc::new))
                .collect()
        })
        .map_err(within)?;
    let joins = list(&record["joins"], "joins")
        .and_then(|items| {
            items
                .iter()
                .map(|item| join_entry(item).map(Arc::new))
                .collect()
        })
        .map_err(within)?;
    let mut old_certificates = Vec::new();
    for item in list(&record["old"], "old").map_err(within)? {
        let [label, text] = list(item, "an old certificate").map_err(within)? else {
            return Err(within("an old certificate is not two fields".to_owned()));
        };
        old_certificates.push((
            string(label, "a label").map_err(within)?,
            text_of(text).map_err(within)?,
        ));
    }
    let (mut new_certificates, mut new_outcomes) = (Vec::new(), Vec::new());
    for item in list(&record["new"], "new").map_err(within)? {
        let [label, outcome, text] = list(item, "a new certificate").map_err(within)? else {
            return Err(within("a new certificate is not three fields".to_owned()));
        };
        let text = text_of(text).map_err(within)?;
        new_certificates.push((string(label, "a label").map_err(within)?, text.clone()));
        new_outcomes.push((string(outcome, "an outcome").map_err(within)?, text));
    }
    Ok(ConfigDiff {
        config,
        settlement,
        joins,
        old_certificates,
        new_certificates,
        new_outcomes,
    })
}

// ---------------------------------------------------------------- the spec

/// What the corpus reads of the spec: each rune's code point and sequence, and the boundary tokens' code points.
pub struct SpecView {
    runes: HashMap<String, (Option<i64>, Vec<String>)>,
    boundary: Vec<i64>,
}

impl SpecView {
    pub fn of(spec: &ams_kernel::model::Spec) -> Self {
        let resolve = |symbol| spec.symbols.resolve(symbol).to_owned();
        let runes = spec
            .root
            .runes
            .iter()
            .map(|(name, rune)| {
                let sequence = rune
                    .sequence
                    .as_ref()
                    .map(|parts| parts.iter().map(|part| resolve(*part)).collect())
                    .unwrap_or_default();
                (resolve(*name), (rune.codepoint, sequence))
            })
            .collect();
        let boundary = spec
            .root
            .registry
            .boundary_tokens
            .iter()
            .map(|(_, token)| token.codepoint)
            .collect();
        Self { runes, boundary }
    }

    /// The code points a settlement input or cell label spells (`diff_units.spelling`): its rune's, a ligature's components', or none for a label naming no rune with code points.
    pub fn spelling(&self, label: &str) -> Option<Vec<i64>> {
        let base = base_label(label);
        let (_, sequence) = self.runes.get(base)?;
        let own = [base.to_owned()];
        let parts: &[String] = if sequence.is_empty() { &own } else { sequence };
        parts
            .iter()
            .map(|part| self.runes.get(part).and_then(|(codepoint, _)| *codepoint))
            .collect()
    }

    /// The text a label spells (`diff_units.spelled`); a code point that is not a character is an error, which Python carries into the scan's request and the request refuses.
    pub fn spelled(&self, label: &str) -> Result<Option<Text>, String> {
        self.spelling(label)
            .map(|values| values.into_iter().map(code_point).collect())
            .transpose()
    }

    /// The alphabet's code points (`labels.spec_alphabet`): every rune's code point and every boundary token's, ascending.
    pub fn alphabet(&self) -> Result<Vec<u32>, String> {
        let mut points: Vec<i64> = self
            .runes
            .values()
            .filter_map(|(codepoint, _)| *codepoint)
            .chain(self.boundary.iter().copied())
            .collect();
        points.sort_unstable();
        points.into_iter().map(code_point).collect()
    }
}

fn code_point(value: i64) -> Result<u32, String> {
    u32::try_from(value)
        .ok()
        .filter(|point| char::from_u32(*point).is_some())
        .ok_or_else(|| format!("{value} is not a character's code point"))
}

// ---------------------------------------------------------------- substitutions

/// One visible substitution (`diff_units.Substitution`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Substitution {
    pub rune: String,
    pub left_before: String,
    pub left_after: String,
    pub old: String,
    pub new: String,
}

/// A rune and the cell each font settles it to (`diff_units.CellChange`), ordered by (rune, old, new).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct CellChange {
    pub rune: String,
    pub old: String,
    pub new: String,
}

impl CellChange {
    pub fn shown_by(&self, substitution: &Substitution) -> bool {
        self.rune == substitution.rune
            && self.old == substitution.old
            && self.new == substitution.new
    }
}

/// Each code point position a cluster of `run` starts at, with its first glyph and how many code points it covers (`diff_units._cluster_starts`), in position order.
pub fn cluster_starts(run: &Run, length: usize) -> BTreeMap<u32, (usize, usize)> {
    let mut starts = BTreeMap::new();
    let clusters = &run.clusters;
    for (index, &cluster) in clusters.iter().enumerate() {
        if starts.contains_key(&cluster) {
            continue;
        }
        let following = clusters[index + 1..]
            .iter()
            .find(|&&value| value != cluster)
            .map_or(length, |&value| value as usize);
        starts.insert(cluster, (index, following.saturating_sub(cluster as usize)));
    }
    starts
}

/// Every position where both runs start a cluster and the two glyphs differ, with its substitution, in position order (`diff_units.substitutions`).
pub fn substitutions(
    fonts: &Fonts,
    length: usize,
    before: &Run,
    after: &Run,
) -> Vec<(u32, Substitution)> {
    if before.names == after.names {
        return Vec::new();
    }
    let starts_before = cluster_starts(before, length);
    let starts_after = cluster_starts(after, length);
    let mut found = Vec::new();
    for (&position, &(glyph_before, span_before)) in &starts_before {
        let Some(&(glyph_after, span_after)) = starts_after.get(&position) else {
            continue;
        };
        let (old, new) = (before.names[glyph_before], after.names[glyph_after]);
        if old == new && span_before == span_after {
            continue;
        }
        let ruled = if span_after >= span_before { new } else { old };
        let left = |run: &Run, glyph: usize| {
            if glyph == 0 {
                EDGE.to_owned()
            } else {
                fonts.name(run.names[glyph - 1]).to_owned()
            }
        };
        found.push((
            position,
            Substitution {
                rune: base_label(fonts.name(ruled)).to_owned(),
                left_before: left(before, glyph_before),
                left_after: left(after, glyph_after),
                old: fonts.name(old).to_owned(),
                new: fonts.name(new).to_owned(),
            },
        ));
    }
    found
}

fn pairs(run: &Run) -> HashSet<(u32, u32)> {
    run.names
        .windows(2)
        .map(|pair| (pair[0], pair[1]))
        .collect()
}

// ---------------------------------------------------------------- units

/// What a unit is (`diff_units.Unit.kind`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Kind {
    Settlement,
    Quiet,
    Join,
    Provenance,
    Glyph,
    Kern,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Settlement => "settlement",
            Self::Quiet => "quiet",
            Self::Join => "join",
            Self::Provenance => "provenance",
            Self::Glyph => "glyph",
            Self::Kern => "kern",
        }
    }

    /// The class a unit of this kind stands in (`diff_units.CLASS_OF_KIND`).
    pub fn class_id(self) -> &'static str {
        match self {
            Self::Settlement | Self::Quiet => "settlement",
            Self::Join => "joins",
            Self::Provenance => "provenance-only",
            Self::Glyph => "glyphs",
            Self::Kern => "kerning",
        }
    }

    /// Whether a unit of this kind takes no verdict (`diff_units.NO_VERDICT_KINDS`).
    pub fn no_verdict(self) -> bool {
        matches!(self, Self::Provenance | Self::Kern)
    }

    /// `diff_units.KIND_PRECEDENCE`, for the kinds that merge.
    fn precedence(self) -> Option<u8> {
        match self {
            Self::Join => Some(0),
            Self::Settlement => Some(1),
            Self::Glyph => Some(2),
            Self::Kern => Some(3),
            Self::Quiet | Self::Provenance => None,
        }
    }
}

/// One changed join row (`diff_units.JoinChange`).
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct JoinChange {
    pub left: String,
    pub right: String,
    pub old: Option<JoinValue>,
    pub new: Option<JoinValue>,
}

impl JoinChange {
    pub fn bucket(&self) -> &'static str {
        match (&self.old, &self.new) {
            (None, _) => "added",
            (_, None) => "removed",
            _ => "changed",
        }
    }
}

/// One facing pair whose kern value moved (`diff_units.KernChange`).
#[derive(Clone, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct KernChange {
    pub leading_side: String,
    pub following_side: String,
    pub leading: String,
    pub following: String,
    pub old: Option<i64>,
    pub new: Option<i64>,
}

impl KernChange {
    pub fn bucket(&self) -> &'static str {
        match (self.old, self.new) {
            (None, _) => "added",
            (_, None) => "removed",
            _ => "changed",
        }
    }
}

/// What a unit is (`diff_units.Unit.subject`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Subject {
    Cell(CellChange),
    Join(JoinChange),
    Glyph(GlyphChange),
    Kern(KernChange),
    Letter(String),
}

pub fn join_value_py(value: &Option<JoinValue>) -> Py {
    value.as_ref().map_or(Py::None, |(junction, extension)| {
        Py::pair(Py::str(junction), Py::Int(*extension))
    })
}

fn kern_value_py(value: Option<i64>) -> Py {
    value.map_or(Py::None, Py::Int)
}

impl Subject {
    /// What a unit is as its id and the merge order read it (`diff_units._subject_key`).
    pub fn key(&self) -> Py {
        let strs = |items: &[&str]| items.iter().map(|item| Py::str(*item)).collect::<Vec<Py>>();
        Py::Tuple(match self {
            Self::Cell(cell) => strs(&["settlement", &cell.rune, &cell.old, &cell.new]),
            Self::Join(join) => {
                let mut key = strs(&["join", &join.left, &join.right]);
                key.push(join_value_py(&join.old));
                key.push(join_value_py(&join.new));
                key
            }
            Self::Glyph(glyph) => strs(&["glyph", &glyph.name, &glyph.old, &glyph.new]),
            Self::Kern(kern) => {
                let mut key = strs(&["kern", &kern.leading_side, &kern.following_side]);
                key.push(kern_value_py(kern.old));
                key.push(kern_value_py(kern.new));
                key
            }
            Self::Letter(rune) => strs(&["letter", rune]),
        })
    }
}

/// One review unit before it is written (`diff_units.Unit`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Unit {
    pub kind: Kind,
    pub subject: Subject,
    pub configs: Vec<String>,
    pub text: Option<Text>,
    pub kinds: Vec<String>,
    pub found_by: String,
    pub rows: Vec<(String, Vec<Entry>)>,
    pub unattributed: bool,
    pub lefts: Vec<(String, String)>,
    pub left: Option<String>,
    pub members: Vec<Unit>,
    pub records: Vec<String>,
}

impl Unit {
    fn new(
        kind: Kind,
        subject: Subject,
        configs: Vec<String>,
        text: Option<Text>,
        kinds: Vec<String>,
        found_by: &str,
    ) -> Self {
        Self {
            kind,
            subject,
            configs,
            text,
            kinds,
            found_by: found_by.to_owned(),
            rows: Vec::new(),
            unattributed: false,
            lefts: Vec::new(),
            left: None,
            members: Vec::new(),
            records: Vec::new(),
        }
    }

    /// The units this one shows: its members, or itself.
    pub fn parts(&self) -> Vec<&Unit> {
        if self.members.is_empty() {
            vec![self]
        } else {
            self.members.iter().collect()
        }
    }

    /// Whether the unit is shaped, compared and drawn with kerning on.
    pub fn kerning(&self) -> bool {
        self.kind == Kind::Kern
    }
}

/// `diff_units.merge`, as the module docstring says.
pub fn merge(units: Vec<Unit>) -> Vec<Unit> {
    let mut groups: Vec<Vec<Unit>> = Vec::new();
    let mut group_of: HashMap<(Text, Vec<String>, bool), usize> = HashMap::new();
    for unit in units {
        let key = match (&unit.text, unit.kind.precedence()) {
            (Some(text), Some(_)) => Some((text.clone(), unit.configs.clone(), unit.kerning())),
            _ => None,
        };
        match key {
            Some(key) => {
                let at = *group_of.entry(key).or_insert_with(|| {
                    groups.push(Vec::new());
                    groups.len() - 1
                });
                groups[at].push(unit);
            }
            None => groups.push(vec![unit]),
        }
    }
    let mut merged = Vec::with_capacity(groups.len());
    for mut group in groups {
        if group.len() == 1 {
            merged.extend(group);
            continue;
        }
        group.sort_by_cached_key(|unit| (unit.kind.precedence(), unit.subject.key()));
        let mut rows: Vec<(String, Vec<Entry>)> = Vec::new();
        let mut seen: Vec<HashSet<(&'static str, Bucket, String)>> = Vec::new();
        for unit in &group {
            for (config, entries) in &unit.rows {
                let at = match rows.iter().position(|(known, _)| known == config) {
                    Some(at) => at,
                    None => {
                        rows.push((config.clone(), Vec::new()));
                        seen.push(HashSet::new());
                        rows.len() - 1
                    }
                };
                for entry in entries {
                    if seen[at].insert(entry.key()) {
                        rows[at].1.push(entry.clone());
                    }
                }
            }
        }
        let kinds: BTreeSet<String> = group
            .iter()
            .flat_map(|unit| unit.kinds.iter().cloned())
            .collect();
        let mut records: Vec<String> = Vec::new();
        for record in group.iter().flat_map(|unit| unit.records.iter()) {
            if !records.contains(record) {
                records.push(record.clone());
            }
        }
        let primary = &group[0];
        let mut unit = Unit::new(
            primary.kind,
            primary.subject.clone(),
            primary.configs.clone(),
            primary.text.clone(),
            kinds.into_iter().collect(),
            &primary.found_by,
        );
        unit.rows = rows;
        unit.left = group.iter().find_map(|member| member.left.clone());
        unit.records = records;
        unit.members = group;
        merged.push(unit);
    }
    merged
}

// ---------------------------------------------------------------- the finder

/// What one configuration's diff held (`diff_units.ConfigCounts`): changed rows by bucket, the changed letters and the texts the scan shaped.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ConfigCounts {
    pub settlement: BTreeMap<&'static str, usize>,
    pub joins: BTreeMap<&'static str, usize>,
    pub letters: usize,
    pub texts: usize,
}

impl ConfigCounts {
    /// `ConfigCounts.record`.
    pub fn record(&self) -> Json {
        let counts = |map: &BTreeMap<&'static str, usize>| {
            Json::Map(
                map.iter()
                    .map(|(bucket, count)| ((*bucket).to_owned(), Json::int(*count)))
                    .collect(),
            )
        };
        Json::Map(vec![
            ("settlement".into(), counts(&self.settlement)),
            ("joins".into(), counts(&self.joins)),
            ("letters".into(), Json::int(self.letters)),
            ("texts".into(), Json::int(self.texts)),
        ])
    }
}

/// One letter's quiet record (`diff_units._QuietRecord`).
#[derive(Clone, Debug, Default)]
struct QuietRecord {
    unattributed: Option<Text>,
    quiet_certificate: Option<Text>,
    quiet: Option<Text>,
    certificate: Option<Text>,
}

/// The shortest texts one change was seen in under one configuration (`diff_units._Shortest`).
#[derive(Clone, Debug)]
struct Shortest {
    texts: BTreeSet<Text>,
}

/// What `add_config` keeps of a configuration until the scan answers (`diff_units._Queued`).
struct Queued {
    config: String,
    request: Json,
    joins: Vec<Arc<JoinEntry>>,
    changed: BTreeSet<String>,
    provenance: BTreeSet<String>,
    new_shortest: HashMap<String, Text>,
}

/// The kerning inventory's texts by configuration, each as its text and the glyph names its run holds (`diff_units.inventory_texts`).
pub type InventoryTexts = BTreeMap<String, Vec<(Text, Vec<String>)>>;

/// Where a join row's text came from, as the corpus names it (`diff_units.JOIN_SOURCES`).
fn join_source(source: review_scan::Source) -> &'static str {
    match source {
        review_scan::Source::Candidate => "a candidate text",
        review_scan::Source::Inventory => "the kerning inventory",
        review_scan::Source::Extended => "a text that settles the left cell, then the right letter",
        review_scan::Source::Search => "the bounded pair search",
    }
}

fn json_text(text: &[u32]) -> Result<Json, String> {
    text.iter()
        .map(|&point| char::from_u32(point))
        .collect::<Option<String>>()
        .map(Json::Str)
        .ok_or_else(|| crate::review_ink::spelled(text))
}

fn json_optional(text: Option<&Text>) -> Result<Json, String> {
    text.map_or(Ok(Json::Null), |text| json_text(text))
}

/// A join row's text by configuration, or none, and where it came from.
type JoinFinds = Vec<(String, Option<Text>, &'static str)>;

/// A quiet letter's group: whether its text is unattributed, and the text.
type QuietKey = (bool, Option<Text>);

/// Collects one diff's visible changes and folds them into units (`diff_units.UnitFinder`).
pub struct Finder<'a> {
    spec: &'a SpecView,
    fonts: &'a Fonts,
    universe: Vec<String>,
    inventory: &'a InventoryTexts,
    context: usize,
    pub counts: Vec<(String, ConfigCounts)>,
    queued: Vec<Queued>,
    substitutions: BTreeMap<CellChange, Vec<(String, Shortest)>>,
    lefts: HashMap<CellChange, BTreeSet<(String, String)>>,
    quiet: BTreeMap<String, Vec<(String, QuietRecord)>>,
    provenance: BTreeMap<String, Vec<(String, Option<Text>)>>,
    joins: Vec<(JoinChange, JoinFinds)>,
    join_index: HashMap<JoinChange, usize>,
    join_rows: HashMap<JoinChange, HashMap<String, Arc<JoinEntry>>>,
    rows: HashMap<String, HashMap<String, Vec<Entry>>>,
    bucket_kinds: HashMap<String, HashMap<String, BTreeSet<&'static str>>>,
}

impl<'a> Finder<'a> {
    pub fn new(
        spec: &'a SpecView,
        fonts: &'a Fonts,
        universe: &[&str],
        inventory: &'a InventoryTexts,
        context: usize,
    ) -> Self {
        Self {
            spec,
            fonts,
            universe: universe.iter().map(|config| (*config).to_owned()).collect(),
            inventory,
            context,
            counts: Vec::new(),
            queued: Vec::new(),
            substitutions: BTreeMap::new(),
            lefts: HashMap::new(),
            quiet: BTreeMap::new(),
            provenance: BTreeMap::new(),
            joins: Vec::new(),
            join_index: HashMap::new(),
            join_rows: HashMap::new(),
            rows: HashMap::new(),
            bucket_kinds: HashMap::new(),
        }
    }

    /// Takes one configuration's diff (`UnitFinder.add_config`).
    pub fn add_config(&mut self, diff: &ConfigDiff, extra_texts: &[Text]) -> Result<(), String> {
        let config = diff.config.clone();
        if self.counts.iter().any(|(known, _)| *known == config) {
            return Err(format!(
                "{config} is added already: a finder takes each configuration's diff once"
            ));
        }
        let mut counts = ConfigCounts::default();
        for entry in &diff.settlement {
            *counts.settlement.entry(entry.bucket.name()).or_default() += entry.paired.len().max(1);
        }
        for entry in &diff.joins {
            *counts.joins.entry(entry.bucket.name()).or_default() += 1;
        }
        let mut changed: Vec<(String, BTreeSet<&'static str>)> = Vec::new();
        let mut provenance: BTreeSet<String> = BTreeSet::new();
        for entry in &diff.settlement {
            let rune = base_label(&entry.key.input).to_owned();
            if entry.bucket == Bucket::ProvenanceOnly {
                provenance.insert(rune);
            } else {
                match changed.iter_mut().find(|(known, _)| *known == rune) {
                    Some((_, buckets)) => {
                        buckets.insert(entry.bucket.name());
                    }
                    None => changed.push((rune, BTreeSet::from([entry.bucket.name()]))),
                }
            }
        }
        for entry in &diff.settlement {
            self.rows
                .entry(base_label(&entry.key.input).to_owned())
                .or_default()
                .entry(config.clone())
                .or_default()
                .push(Entry::Settlement(Arc::clone(entry)));
        }
        for (rune, buckets) in &changed {
            self.bucket_kinds
                .entry(rune.clone())
                .or_default()
                .insert(config.clone(), buckets.clone());
        }
        counts.letters = changed.len();
        let mut new_shortest: HashMap<String, Text> = HashMap::new();
        for (label, values) in &diff.new_certificates {
            let rune = base_label(label);
            let Some(text) = values.as_ref().filter(|values| !values.is_empty()) else {
                continue;
            };
            if provenance.contains(rune) {
                let best = new_shortest
                    .entry(rune.to_owned())
                    .or_insert_with(|| text.clone());
                if text_order(text, best).is_lt() {
                    *best = text.clone();
                }
            }
        }
        let wanted: HashSet<(String, String)> = diff
            .joins
            .iter()
            .filter(|entry| entry.new.is_some())
            .map(|entry| (entry.left.clone(), entry.right.clone()))
            .collect();
        let inventory = self.inventory_pairs(&config, &wanted);
        let runes: HashSet<&str> = changed.iter().map(|(rune, _)| rune.as_str()).collect();
        let mut certificates: HashMap<&str, BTreeSet<Text>> = HashMap::new();
        for (label, values) in diff.old_certificates.iter().chain(&diff.new_certificates) {
            let rune = base_label(label);
            if let Some(text) = values.as_ref().filter(|values| !values.is_empty())
                && let Some(rune) = runes.get(rune)
            {
                certificates.entry(rune).or_default().insert(text.clone());
            }
        }
        let mut letters = Vec::with_capacity(changed.len());
        for (rune, _) in &changed {
            let mut texts: Vec<&Text> = certificates
                .get(rune.as_str())
                .map(|set| set.iter().collect())
                .unwrap_or_default();
            texts.sort_by(|left, right| text_order(left, right));
            letters.push(Json::Map(vec![
                ("rune".into(), Json::str(rune)),
                (
                    "word".into(),
                    json_optional(self.spec.spelled(rune)?.as_ref())
                        .map_err(|text| surrogate(&config, &text))?,
                ),
                (
                    "certificates".into(),
                    Json::List(
                        texts
                            .into_iter()
                            .map(|text| json_text(text))
                            .collect::<Result<_, _>>()
                            .map_err(|text| surrogate(&config, &text))?,
                    ),
                ),
                ("witnesses".into(), Json::List(Vec::new())),
            ]));
        }
        let mut extras: Vec<&Text> = extra_texts
            .iter()
            .collect::<BTreeSet<&Text>>()
            .into_iter()
            .collect();
        extras.sort_by(|left, right| text_order(left, right));
        let mut joins = Vec::with_capacity(diff.joins.len());
        for entry in &diff.joins {
            joins.push(Json::Map(vec![
                ("left".into(), Json::str(&entry.left)),
                ("right".into(), Json::str(&entry.right)),
                ("old".into(), Json::Bool(entry.old.is_some())),
                ("new".into(), Json::Bool(entry.new.is_some())),
                (
                    "left_word".into(),
                    json_optional(self.spec.spelled(&entry.left)?.as_ref())
                        .map_err(|text| surrogate(&config, &text))?,
                ),
                (
                    "right_word".into(),
                    json_optional(self.spec.spelled(&entry.right)?.as_ref())
                        .map_err(|text| surrogate(&config, &text))?,
                ),
                (
                    "inventory".into(),
                    json_optional(inventory.get(&(entry.left.clone(), entry.right.clone())))
                        .map_err(|text| surrogate(&config, &text))?,
                ),
            ]));
        }
        let request = Json::Map(vec![
            ("config".into(), Json::str(&config)),
            ("features".into(), Json::strs(&features_for(&config))),
            ("letters".into(), Json::List(letters)),
            (
                "extra_texts".into(),
                Json::List(
                    extras
                        .into_iter()
                        .map(|text| json_text(text))
                        .collect::<Result<_, _>>()
                        .map_err(|text| surrogate(&config, &text))?,
                ),
            ),
            ("joins".into(), Json::List(joins)),
        ]);
        self.queued.push(Queued {
            config: config.clone(),
            request,
            joins: diff.joins.clone(),
            changed: changed.into_iter().map(|(rune, _)| rune).collect(),
            provenance,
            new_shortest,
        });
        self.counts.push((config, counts));
        Ok(())
    }

    fn inventory_pairs(
        &self,
        config: &str,
        wanted: &HashSet<(String, String)>,
    ) -> HashMap<(String, String), Text> {
        let mut best: HashMap<(String, String), Text> = HashMap::new();
        if wanted.is_empty() {
            return best;
        }
        for (text, names) in self
            .inventory
            .get(config)
            .map(Vec::as_slice)
            .unwrap_or_default()
        {
            let held: HashSet<(String, String)> = names
                .windows(2)
                .map(|pair| (pair[0].clone(), pair[1].clone()))
                .collect();
            for pair in held.intersection(wanted) {
                let current = best.entry(pair.clone()).or_insert_with(|| text.clone());
                if text_order(text, current).is_lt() {
                    *current = text.clone();
                }
            }
        }
        best
    }

    /// Scans every configuration added in this process at `workers` threads and takes in its answers (`UnitFinder.scan`).
    pub fn scan(&mut self, workers: usize) -> Result<(), String> {
        if self.queued.is_empty() {
            return Ok(());
        }
        let queued = std::mem::take(&mut self.queued);
        let request = Json::Map(vec![
            ("format".into(), Json::str(review_scan::REQUEST_FORMAT)),
            (
                "glyphs".into(),
                Json::List(vec![
                    Json::strs(self.fonts.order(0)),
                    Json::strs(self.fonts.order(1)),
                ]),
            ),
            ("unlike".into(), Json::strs(&self.fonts.unlike()?)),
            (
                "alphabet".into(),
                Json::List(
                    self.spec
                        .alphabet()?
                        .into_iter()
                        .map(|point| Json::Int(i64::from(point)))
                        .collect(),
                ),
            ),
            ("context".into(), Json::int(self.context)),
            (
                "configs".into(),
                Json::List(queued.iter().map(|item| item.request.clone()).collect()),
            ),
        ]);
        let request = review_scan::parse_request(&request.compact())
            .map_err(|error| format!("the candidate scan's request: {error}"))?;
        let scan = review_scan::Scan::new(&request)?;
        let paths = [self.fonts.path(0).to_owned(), self.fonts.path(1).to_owned()];
        let open = || review_scan::FontPair::open(&paths[0], &paths[1]);
        let answers = review_scan::run(&scan, workers.max(1), &open)?;
        for (item, answer) in queued.into_iter().zip(answers) {
            self.take(item, answer)?;
        }
        Ok(())
    }

    fn take(&mut self, item: Queued, answer: review_scan::ConfigAnswer) -> Result<(), String> {
        let config = item.config;
        if answer.config != config || answer.joins.len() != item.joins.len() {
            return Err(format!(
                "the candidate scan answered {} for {config}",
                answer.config
            ));
        }
        for cell in answer.substitutions {
            let change = CellChange {
                rune: cell.rune,
                old: cell.old,
                new: cell.new,
            };
            self.lefts
                .entry(change.clone())
                .or_default()
                .extend(cell.lefts);
            self.substitutions.entry(change).or_default().push((
                config.clone(),
                Shortest {
                    texts: cell.texts.into_iter().collect(),
                },
            ));
        }
        for record in answer.quiet {
            self.quiet.entry(record.rune).or_default().push((
                config.clone(),
                QuietRecord {
                    unattributed: record.unattributed,
                    quiet_certificate: record.quiet_certificate,
                    quiet: record.quiet,
                    certificate: record.certificate,
                },
            ));
        }
        for rune in item.provenance.difference(&item.changed) {
            let text = match item.new_shortest.get(rune) {
                Some(text) => Some(text.clone()),
                None => self.spec.spelled(rune)?,
            };
            self.provenance
                .entry(rune.clone())
                .or_default()
                .push((config.clone(), text));
        }
        for (entry, found) in item.joins.iter().zip(answer.joins) {
            let change = JoinChange {
                left: entry.left.clone(),
                right: entry.right.clone(),
                old: entry.old.clone(),
                new: entry.new.clone(),
            };
            self.join_rows
                .entry(change.clone())
                .or_default()
                .insert(config.clone(), Arc::clone(entry));
            let at = match self.join_index.get(&change) {
                Some(at) => *at,
                None => {
                    self.joins.push((change.clone(), Vec::new()));
                    self.join_index.insert(change, self.joins.len() - 1);
                    self.joins.len() - 1
                }
            };
            self.joins[at]
                .1
                .push((config.clone(), found.text, join_source(found.source)));
        }
        if let Some((_, counts)) = self.counts.iter_mut().find(|(known, _)| *known == config) {
            counts.texts += answer.texts;
        }
        Ok(())
    }

    fn substitutions_of(&self, text: &[u32], config: &str) -> Result<Vec<Substitution>, String> {
        let runs = self.fonts.runs(text, config, false)?;
        Ok(substitutions(self.fonts, text.len(), &runs[0], &runs[1])
            .into_iter()
            .map(|(_, substitution)| substitution)
            .collect())
    }

    fn pair_holds(&self, text: &[u32], config: &str, change: &JoinChange) -> Result<bool, String> {
        let runs = self.fonts.runs(text, config, false)?;
        let (Some(left), Some(right)) = (
            self.fonts.names.id(&change.left),
            self.fonts.names.id(&change.right),
        ) else {
            return Ok(false);
        };
        let pair = (left, right);
        Ok((change.old.is_none() || pairs(&runs[0]).contains(&pair))
            && (change.new.is_none() || pairs(&runs[1]).contains(&pair)))
    }

    fn ordered(&self, configs: &BTreeSet<String>) -> Vec<String> {
        let mut ordered: Vec<String> = self
            .universe
            .iter()
            .filter(|config| configs.contains(*config))
            .cloned()
            .collect();
        ordered.extend(
            configs
                .iter()
                .filter(|config| !self.universe.contains(config))
                .cloned(),
        );
        ordered
    }

    fn rows_of(&self, runes: &[&str], configs: &[String]) -> Vec<(String, Vec<Entry>)> {
        let mut distinct: Vec<&str> = Vec::new();
        for rune in runes {
            if !distinct.contains(rune) {
                distinct.push(rune);
            }
        }
        let mut rows = Vec::new();
        for config in configs {
            let entries: Vec<Entry> = distinct
                .iter()
                .flat_map(|rune| {
                    self.rows
                        .get(*rune)
                        .and_then(|by| by.get(config))
                        .into_iter()
                        .flatten()
                        .cloned()
                })
                .collect();
            if !entries.is_empty() {
                rows.push((config.clone(), entries));
            }
        }
        rows
    }

    fn kinds_of(&self, runes: &[&str], configs: &[String]) -> Vec<String> {
        let kinds: BTreeSet<&str> = runes
            .iter()
            .flat_map(|rune| {
                configs
                    .iter()
                    .filter_map(move |config| {
                        self.bucket_kinds.get(*rune).and_then(|by| by.get(config))
                    })
                    .flatten()
                    .copied()
            })
            .collect();
        if kinds.is_empty() {
            vec![CONTEXT_KIND.to_owned()]
        } else {
            kinds.into_iter().map(str::to_owned).collect()
        }
    }

    /// Folds every change found into units and merges them with `extra` (`UnitFinder.units`).
    pub fn units(&self, extra: Vec<Unit>) -> Result<Vec<Unit>, String> {
        if !self.queued.is_empty() {
            return Err(format!(
                "{} configurations are added but not scanned",
                self.queued.len()
            ));
        }
        let mut units = Vec::new();
        for (cell, per_config) in &self.substitutions {
            let per_config: Vec<(String, &BTreeSet<Text>)> = per_config
                .iter()
                .map(|(config, shortest)| (config.clone(), &shortest.texts))
                .collect();
            let runes = [base_label(&cell.old), base_label(&cell.new)];
            let shows = |text: &[u32], config: &str| -> Result<bool, String> {
                Ok(self
                    .substitutions_of(text, config)?
                    .iter()
                    .any(|substitution| cell.shown_by(substitution)))
            };
            for (text, covered) in cover(&per_config, shows)? {
                let configs = self.ordered(&covered);
                let left = self
                    .substitutions_of(&text, &configs[0])?
                    .into_iter()
                    .find(|substitution| cell.shown_by(substitution))
                    .map(|substitution| substitution.left_after)
                    .ok_or_else(|| {
                        format!(
                            "the text that shows {} -> {} under {} does not show it",
                            cell.old, cell.new, configs[0]
                        )
                    })?;
                let mut unit = Unit::new(
                    Kind::Settlement,
                    Subject::Cell(cell.clone()),
                    configs.clone(),
                    Some(text),
                    self.kinds_of(&runes, &configs),
                    "the shortest candidate text that shows it",
                );
                unit.rows = self.rows_of(&runes, &configs);
                unit.lefts = self
                    .lefts
                    .get(cell)
                    .map(|lefts| lefts.iter().cloned().collect())
                    .unwrap_or_default();
                unit.left = Some(left);
                units.push(unit);
            }
        }
        for (rune, records) in &self.quiet {
            let mut groups: BTreeMap<(bool, Option<Text>), BTreeSet<String>> = BTreeMap::new();
            let spelled = self.spec.spelled(rune)?;
            for (config, record) in records {
                let key = match &record.unattributed {
                    Some(text) => (true, Some(text.clone())),
                    None => (
                        false,
                        record
                            .quiet_certificate
                            .clone()
                            .or_else(|| record.quiet.clone())
                            .or_else(|| record.certificate.clone())
                            .or_else(|| spelled.clone()),
                    ),
                };
                groups.entry(key).or_default().insert(config.clone());
            }
            let mut groups: Vec<(QuietKey, BTreeSet<String>)> = groups.into_iter().collect();
            groups.sort_by(|((left_flag, left), _), ((right_flag, right), _)| {
                left_flag.cmp(right_flag).then_with(|| {
                    left.clone()
                        .unwrap_or_default()
                        .cmp(&right.clone().unwrap_or_default())
                })
            });
            for ((unattributed, text), configs) in groups {
                let ordered = self.ordered(&configs);
                let mut unit = Unit::new(
                    Kind::Quiet,
                    Subject::Letter(rune.clone()),
                    ordered.clone(),
                    text,
                    self.kinds_of(&[rune], &ordered),
                    if unattributed {
                        "the shortest text whose ink differs with every glyph name alike"
                    } else {
                        "the shortest candidate that draws alike in both fonts"
                    },
                );
                unit.rows = self.rows_of(&[rune], &ordered);
                unit.unattributed = unattributed;
                units.push(unit);
            }
        }
        for (rune, records) in &self.provenance {
            let mut groups: Vec<(Option<Text>, BTreeSet<String>)> = Vec::new();
            for (config, text) in records {
                match groups.iter_mut().find(|(known, _)| known == text) {
                    Some((_, configs)) => {
                        configs.insert(config.clone());
                    }
                    None => groups.push((text.clone(), BTreeSet::from([config.clone()]))),
                }
            }
            groups.sort_by(|(left, _), (right, _)| {
                left.clone()
                    .unwrap_or_default()
                    .cmp(&right.clone().unwrap_or_default())
            });
            for (text, configs) in groups {
                let ordered = self.ordered(&configs);
                let mut unit = Unit::new(
                    Kind::Provenance,
                    Subject::Letter(rune.clone()),
                    ordered.clone(),
                    text,
                    vec!["provenance-only".to_owned()],
                    "the shortest certificate of its new rules",
                );
                unit.rows = self.rows_of(&[rune], &ordered);
                units.push(unit);
            }
        }
        // A join row's place: its left and right cells and the `repr` of its old and new values.
        type Place = (String, String, String, String);
        let mut changes: Vec<(Place, &(JoinChange, JoinFinds))> =
            Vec::with_capacity(self.joins.len());
        for joined in &self.joins {
            let change = &joined.0;
            let key = (
                change.left.clone(),
                change.right.clone(),
                join_value_py(&change.old).repr()?,
                join_value_py(&change.new).repr()?,
            );
            changes.push((key, joined));
        }
        changes.sort_by(|left, right| left.0.cmp(&right.0));
        for (_, (change, found)) in changes {
            let with_text: Vec<(String, BTreeSet<Text>)> = found
                .iter()
                .filter_map(|(config, text, _)| {
                    text.as_ref()
                        .map(|text| (config.clone(), BTreeSet::from([text.clone()])))
                })
                .collect();
            let mut sources: HashMap<&Text, &'static str> = HashMap::new();
            for (_, text, source) in found {
                if let Some(text) = text {
                    sources.insert(text, source);
                }
            }
            let entries = &self.join_rows[change];
            let with_text: Vec<(String, &BTreeSet<Text>)> = with_text
                .iter()
                .map(|(config, texts)| (config.clone(), texts))
                .collect();
            let shows = |text: &[u32], config: &str| self.pair_holds(text, config, change);
            for (text, covered) in cover(&with_text, shows)? {
                let configs = self.ordered(&covered);
                let found_by = sources.get(&text).copied().unwrap_or("a candidate text");
                let mut unit = Unit::new(
                    Kind::Join,
                    Subject::Join(change.clone()),
                    configs.clone(),
                    Some(text),
                    vec![change.bucket().to_owned()],
                    found_by,
                );
                unit.rows = configs
                    .iter()
                    .map(|config| {
                        (
                            config.clone(),
                            vec![Entry::Join(Arc::clone(&entries[config]))],
                        )
                    })
                    .collect();
                units.push(unit);
            }
            let missing: BTreeSet<String> = found
                .iter()
                .filter(|(_, text, _)| text.is_none())
                .map(|(config, _, _)| config.clone())
                .collect();
            if !missing.is_empty() {
                let missing = self.ordered(&missing);
                let mut unit = Unit::new(
                    Kind::Join,
                    Subject::Join(change.clone()),
                    missing.clone(),
                    None,
                    vec![change.bucket().to_owned()],
                    "no text: neither a candidate nor the bounded search holds the pair",
                );
                unit.rows = missing
                    .iter()
                    .map(|config| {
                        (
                            config.clone(),
                            vec![Entry::Join(Arc::clone(&entries[config]))],
                        )
                    })
                    .collect();
                units.push(unit);
            }
        }
        units.extend(extra);
        Ok(merge(units))
    }
}

fn surrogate(config: &str, spelled: &str) -> String {
    format!(
        "{config}: the text {spelled} holds a lone surrogate, which no review-scan request can carry"
    )
}

/// Folds one change's texts across configurations (`UnitFinder._cover`): (text, the configurations it shows the change under) until every configuration is covered.
fn cover(
    per_config: &[(String, &BTreeSet<Text>)],
    shows: impl Fn(&[u32], &str) -> Result<bool, String>,
) -> Result<Vec<(Text, BTreeSet<String>)>, String> {
    let mut remaining: BTreeSet<&str> = per_config
        .iter()
        .map(|(config, _)| config.as_str())
        .collect();
    let texts_of: HashMap<&str, &BTreeSet<Text>> = per_config
        .iter()
        .map(|(config, texts)| (config.as_str(), *texts))
        .collect();
    let mut folded = Vec::new();
    while !remaining.is_empty() {
        let mut candidates: Vec<&Text> = remaining
            .iter()
            .flat_map(|config| texts_of[config].iter())
            .collect::<BTreeSet<&Text>>()
            .into_iter()
            .collect();
        candidates.sort_by(|left, right| text_order(left, right));
        candidates.truncate(FOLD_CANDIDATES);
        let mut best: Option<(&Text, BTreeSet<String>)> = None;
        for text in candidates {
            let mut covered = BTreeSet::new();
            for config in &remaining {
                if texts_of[config].contains(text) || shows(text, config)? {
                    covered.insert((*config).to_owned());
                }
            }
            if best
                .as_ref()
                .is_none_or(|(_, known)| covered.len() > known.len())
            {
                best = Some((text, covered));
            }
        }
        let (text, covered) = best.ok_or("a change with no text to fold")?;
        if covered.is_empty() {
            return Err(
                "a fold took a text that shows its change under no configuration".to_owned(),
            );
        }
        remaining.retain(|config| !covered.contains(*config));
        folded.push((text.clone(), covered));
    }
    Ok(folded)
}

// ---------------------------------------------------------------- glyph units

/// A certificate as the glyph bucket reads it (`diff_units.OutcomeText`): its rule's outcome, its text, its configuration and its side.
#[derive(Clone, Debug)]
pub struct OutcomeText {
    pub outcome: String,
    pub text: Text,
    pub config: String,
    pub side: &'static str,
}

/// The certificates of one side's tables (`diff_units.certificate_witnesses`), a rule with no text left out.
pub fn certificate_witnesses(
    outcomes: &[(String, Vec<Certificate>)],
    side: &'static str,
) -> Vec<OutcomeText> {
    let mut found = Vec::new();
    for (config, pairs) in outcomes {
        for (outcome, values) in pairs {
            if let Some(text) = values.as_ref().filter(|values| !values.is_empty()) {
                found.push(OutcomeText {
                    outcome: outcome.clone(),
                    text: text.clone(),
                    config: config.clone(),
                    side,
                });
            }
        }
    }
    found
}

/// A rune name's letters as text (`diff_units.spelling_text`), from the family code points, a ligature's from its components.
pub fn spelling_text(rune: &str) -> Text {
    rune.split('_')
        .filter_map(|part| {
            LETTERS
                .iter()
                .find(|(_, name)| *name == part)
                .map(|(point, _)| *point)
        })
        .collect()
}

fn glyph_configs(
    fonts: &Fonts,
    text: &[u32],
    name: &str,
    universe: &[String],
) -> Result<Vec<String>, String> {
    let Some(id) = fonts.names.id(name) else {
        return Ok(Vec::new());
    };
    let mut held = Vec::new();
    for config in universe {
        let runs = fonts.runs(text, config, false)?;
        if runs[0].names.contains(&id) || runs[1].names.contains(&id) {
            held.push(config.clone());
        }
    }
    Ok(held)
}

/// One unit for each changed glyph (`diff_units.glyph_units`).
pub fn glyph_units(
    changes: &[GlyphChange],
    fonts: &Fonts,
    universe: &[String],
    certificates: &[OutcomeText],
    inventory: &InventoryTexts,
) -> Result<Vec<Unit>, String> {
    let wanted: HashSet<&str> = changes.iter().map(|change| change.name.as_str()).collect();
    let mut by_outcome: HashMap<&str, Vec<&OutcomeText>> = HashMap::new();
    for certificate in certificates {
        if wanted.contains(certificate.outcome.as_str()) {
            by_outcome
                .entry(certificate.outcome.as_str())
                .or_default()
                .push(certificate);
        }
    }
    let order: HashMap<&str, usize> = universe
        .iter()
        .enumerate()
        .map(|(at, config)| (config.as_str(), at))
        .collect();
    let cmap = if changes.is_empty() {
        BTreeMap::new()
    } else {
        fonts.cmap_texts()?
    };
    let mut units = Vec::new();
    for change in changes {
        let name = change.name.as_str();
        let id = fonts.names.id(name);
        let mut found: Option<(Text, String)> = None;
        let mut candidates: Vec<&OutcomeText> = by_outcome.get(name).cloned().unwrap_or_default();
        candidates.sort_by_cached_key(|item| {
            (
                item.text.len(),
                item.text.clone(),
                order
                    .get(item.config.as_str())
                    .copied()
                    .unwrap_or(order.len()),
                item.side,
            )
        });
        for certificate in candidates.iter().take(GLYPH_TRIES) {
            let runs = fonts.runs(&certificate.text, &certificate.config, false)?;
            let run = if certificate.side == "before" {
                &runs[0]
            } else {
                &runs[1]
            };
            if id.is_some_and(|id| run.names.contains(&id)) {
                found = Some((
                    certificate.text.clone(),
                    format!(
                        "the shortest certificate of the {} {} table that settles to it",
                        if certificate.side == "before" {
                            "accepted"
                        } else {
                            "new"
                        },
                        certificate.config
                    ),
                ));
                break;
            }
        }
        if found.is_none() {
            for &point in cmap.get(name).map(Vec::as_slice).unwrap_or_default() {
                if !glyph_configs(fonts, &[point], name, universe)?.is_empty() {
                    found = Some((vec![point], "its code point alone".to_owned()));
                    break;
                }
            }
        }
        if found.is_none() {
            let mut listed: Vec<&Text> = inventory
                .values()
                .flatten()
                .filter(|(_, names)| names.iter().any(|known| known == name))
                .map(|(text, _)| text)
                .collect::<BTreeSet<&Text>>()
                .into_iter()
                .collect();
            listed.sort_by(|left, right| text_order(left, right));
            for text in listed.into_iter().take(GLYPH_TRIES) {
                if !glyph_configs(fonts, text, name, universe)?.is_empty() {
                    found = Some((
                        text.clone(),
                        "the shortest kerning-inventory text that holds it".to_owned(),
                    ));
                    break;
                }
            }
        }
        let differs: Vec<String> = change
            .differs
            .iter()
            .map(|kind| (*kind).to_owned())
            .collect();
        let Some((text, found_by)) = found else {
            let letters = spelling_text(base_label(name));
            if !letters.is_empty() {
                let runs = fonts.runs(&letters, OVERLAY, false)?;
                if id.is_some_and(|id| runs[0].names.contains(&id) || runs[1].names.contains(&id)) {
                    units.push(Unit::new(
                        Kind::Glyph,
                        Subject::Glyph(change.clone()),
                        vec![OVERLAY.to_owned()],
                        Some(letters),
                        differs,
                        "its letters alone under the overlay",
                    ));
                    continue;
                }
            }
            units.push(Unit::new(
                Kind::Glyph,
                Subject::Glyph(change.clone()),
                universe.to_vec(),
                None,
                differs,
                "no text: no certificate, code point, kerning-inventory text or overlay copy holds it",
            ));
            continue;
        };
        let mut configs = glyph_configs(fonts, &text, name, universe)?;
        if configs.is_empty() {
            configs = universe.to_vec();
        }
        units.push(Unit::new(
            Kind::Glyph,
            Subject::Glyph(change.clone()),
            configs,
            Some(text),
            differs,
            &found_by,
        ));
    }
    Ok(units)
}

// ---------------------------------------------------------------- kern units

/// One row of a `kern.tsv` (`diff_units.KernRow`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KernRow {
    pub leading: String,
    pub leading_side: String,
    pub following: String,
    pub following_side: String,
    pub by: i64,
    pub record: String,
    pub configs: Vec<String>,
}

/// An integer as Python's `str` writes one, or none.
pub fn python_int(field: &str) -> Option<i64> {
    let digits = field.strip_prefix('-').unwrap_or(field);
    if digits.is_empty()
        || !digits.bytes().all(|byte| byte.is_ascii_digit())
        || (digits.len() > 1 && digits.starts_with('0'))
        || field == "-0"
    {
        return None;
    }
    field.parse().ok()
}

/// The rows of a `kern.tsv`'s text, in table order (`diff_units.load_kern`), refusing what the module docstring says.
pub fn read_kern(text: &str, path: &str) -> Result<Vec<KernRow>, String> {
    const COLUMNS: &str =
        "leading\tleading_side\tfollowing\tfollowing_side\tby\trecord\tconfigs\tmixed";
    let mut rows = Vec::new();
    let mut seen: HashSet<(String, String)> = HashSet::new();
    for (number, line) in (1usize..).zip(text.split_terminator('\n')) {
        if line.starts_with('#') || line == COLUMNS {
            continue;
        }
        let fields: Vec<&str> = line.split('\t').collect();
        let [
            leading,
            leading_side,
            following,
            following_side,
            by,
            record,
            configs,
            _mixed,
        ] = fields[..]
        else {
            return Err(format!(
                "{path} line {number}: a kern row holds {} fields, not the eight `kern.TSV_COLUMNS` names",
                fields.len()
            ));
        };
        let by = python_int(by).ok_or_else(|| {
            format!("{path} line {number}: the kern value {by:?} is not an integer")
        })?;
        if !seen.insert((leading_side.to_owned(), following_side.to_owned())) {
            return Err(format!(
                "{path} line {number}: a second row for the pair {leading_side} | {following_side}"
            ));
        }
        rows.push(KernRow {
            leading: leading.to_owned(),
            leading_side: leading_side.to_owned(),
            following: following.to_owned(),
            following_side: following_side.to_owned(),
            by,
            record: record.to_owned(),
            configs: configs
                .split(',')
                .filter(|config| !config.is_empty())
                .map(str::to_owned)
                .collect(),
        });
    }
    Ok(rows)
}

/// Every facing pair whose value differs between two kern tables (`diff_units.kern_changes`), with the row it stands for and that row's index in the new table.
pub fn kern_changes(old: &[KernRow], new: &[KernRow]) -> Vec<(KernChange, KernRow, Option<usize>)> {
    let old_rows: HashMap<(&str, &str), &KernRow> = old
        .iter()
        .map(|row| {
            (
                (row.leading_side.as_str(), row.following_side.as_str()),
                row,
            )
        })
        .collect();
    let new_rows: HashMap<(&str, &str), (usize, &KernRow)> = new
        .iter()
        .enumerate()
        .map(|(index, row)| {
            (
                (row.leading_side.as_str(), row.following_side.as_str()),
                (index, row),
            )
        })
        .collect();
    let keys: BTreeSet<(&str, &str)> = old_rows.keys().chain(new_rows.keys()).copied().collect();
    let mut changes = Vec::new();
    for key in keys {
        let before = old_rows.get(&key);
        let after = new_rows.get(&key);
        let old_value = before.map(|row| row.by);
        let new_value = after.map(|(_, row)| row.by);
        if old_value.unwrap_or(0) == new_value.unwrap_or(0) {
            continue;
        }
        let row = after.map_or_else(
            || (*before.expect("a key of one table")).clone(),
            |(_, row)| (*row).clone(),
        );
        changes.push((
            KernChange {
                leading_side: key.0.to_owned(),
                following_side: key.1.to_owned(),
                leading: row.leading.clone(),
                following: row.following.clone(),
                old: old_value,
                new: new_value,
            },
            row,
            after.map(|(index, _)| *index),
        ));
    }
    changes
}

/// The kerning inventory as the corpus reads it: its sides' names, its pairs' sides and witnesses, its texts, configurations and glyph names.
#[derive(Debug, Default)]
pub struct Inventory {
    sides: Vec<String>,
    pairs: Vec<(usize, usize, Option<usize>)>,
    texts: Vec<(Text, usize, Vec<usize>)>,
    configs: Vec<String>,
    glyphs: Vec<String>,
}

fn index_of(value: Option<&Value>, length: usize, what: &str) -> Result<usize, String> {
    value
        .and_then(Value::as_u64)
        .and_then(|index| usize::try_from(index).ok())
        .filter(|index| *index < length)
        .ok_or_else(|| format!("{what} is not an index of its list"))
}

fn named(value: &Value, what: &str) -> Result<Vec<String>, String> {
    list(value, what)?
        .iter()
        .map(|item| {
            item.get("name")
                .and_then(Value::as_str)
                .map(str::to_owned)
                .ok_or_else(|| format!("{what} lists an entry with no name"))
        })
        .collect()
}

impl Inventory {
    /// The inventory at `path` (`diff_units.load_inventory`), or none where there is no file; one that does not read is an error.
    pub fn load(path: &Path) -> Result<Option<Self>, String> {
        if !path.exists() {
            return Ok(None);
        }
        let shown = path.display();
        let text = std::fs::read_to_string(path).map_err(|error| format!("{shown}: {error}"))?;
        let value: Value = serde_json::from_str(&text)
            .map_err(|error| format!("{shown}: not a kerning inventory: {error}"))?;
        Self::read(&value)
            .map(Some)
            .map_err(|error| format!("{shown}: {error}"))
    }

    fn read(value: &Value) -> Result<Self, String> {
        let field = |name: &str| {
            value
                .get(name)
                .ok_or_else(|| format!("the kerning inventory has no {name}"))
        };
        let sides = named(field("sides")?, "sides")?;
        let configs: Vec<String> = list(field("configs")?, "configs")?
            .iter()
            .map(|config| string(config, "a configuration"))
            .collect::<Result<_, _>>()?;
        let glyphs = named(field("glyphs")?, "glyphs")?;
        let mut texts = Vec::new();
        for entry in list(field("texts")?, "texts")? {
            let points = list(entry.get("cp").unwrap_or(&Value::Null), "a text's cp")?
                .iter()
                .map(|point| {
                    point
                        .as_u64()
                        .and_then(|point| u32::try_from(point).ok())
                        .filter(|point| char::from_u32(*point).is_some())
                        .ok_or("a text's cp holds no code point")
                })
                .collect::<Result<Text, &str>>()?;
            let config = index_of(entry.get("config"), configs.len(), "a text's config")?;
            let names = list(
                entry.get("glyphs").unwrap_or(&Value::Null),
                "a text's glyphs",
            )?
            .iter()
            .map(|glyph| index_of(Some(glyph), glyphs.len(), "a text's glyph"))
            .collect::<Result<Vec<usize>, String>>()?;
            texts.push((points, config, names));
        }
        let mut pairs = Vec::new();
        for pair in list(field("pairs")?, "pairs")? {
            let witness = match pair.get("witness") {
                None | Some(Value::Null) => None,
                found => Some(index_of(found, texts.len(), "a pair's witness")?),
            };
            pairs.push((
                index_of(pair.get("lead"), sides.len(), "a pair's lead")?,
                index_of(pair.get("follow"), sides.len(), "a pair's follow")?,
                witness,
            ));
        }
        Ok(Self {
            sides,
            pairs,
            texts,
            configs,
            glyphs,
        })
    }

    /// The inventory's texts by configuration (`diff_units.inventory_texts`).
    pub fn texts(&self) -> InventoryTexts {
        let mut found: InventoryTexts = BTreeMap::new();
        for (text, config, glyphs) in &self.texts {
            found
                .entry(self.configs[*config].clone())
                .or_default()
                .push((
                    text.clone(),
                    glyphs
                        .iter()
                        .map(|glyph| self.glyphs[*glyph].clone())
                        .collect(),
                ));
        }
        found
    }

    /// Whether the inventory's pairs are `rows`, side for side (`diff_units.inventory_matches`).
    fn matches(&self, rows: &[KernRow]) -> bool {
        self.pairs.len() == rows.len()
            && self.pairs.iter().zip(rows).all(|((lead, follow, _), row)| {
                self.sides[*lead] == row.leading_side && self.sides[*follow] == row.following_side
            })
    }
}

/// One unit for each changed facing pair (`diff_units.kern_units`).
pub fn kern_units(
    changes: &[(KernChange, KernRow, Option<usize>)],
    universe: &[String],
    inventory: Option<&Inventory>,
    new_rows: &[KernRow],
) -> Vec<Unit> {
    let witnesses = inventory.filter(|inventory| inventory.matches(new_rows));
    let mut units = Vec::new();
    for (change, row, index) in changes {
        let mut text: Option<Text> = None;
        let mut found_by = "the two letters alone";
        if let (Some(inventory), Some(index)) = (witnesses, index)
            && let Some(witness) = inventory.pairs[*index].2
        {
            text = Some(inventory.texts[witness].0.clone());
            found_by = "the kerning inventory's witness of the pair";
        }
        if text.is_none() {
            let mut letters = spelling_text(&change.leading);
            letters.extend(spelling_text(&change.following));
            text = (!letters.is_empty()).then_some(letters);
        }
        let mut configs: Vec<String> = universe
            .iter()
            .filter(|config| row.configs.contains(config))
            .cloned()
            .collect();
        if configs.is_empty() {
            configs.push("default".to_owned());
        }
        let found_by = if text.is_some() {
            found_by
        } else {
            "no text: neither rune spells out"
        };
        let mut unit = Unit::new(
            Kind::Kern,
            Subject::Kern(change.clone()),
            configs,
            text,
            vec![change.bucket().to_owned()],
            found_by,
        );
        if !row.record.is_empty() {
            unit.records = vec![row.record.clone()];
        }
        units.push(unit);
    }
    units
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(
        leading_side: &str,
        following_side: &str,
        by: i64,
        record: &str,
        configs: &str,
    ) -> String {
        format!("qsIt\t{leading_side}\tqsTea\t{following_side}\t{by}\t{record}\t{configs}\t\n")
    }

    /// `engine/test_review_diff_units.py`'s kern diff: a changed value, an added pair, a removed one, and a pair kerned by 0 the other table lacks, which is no change.
    #[test]
    fn kern_tables_diff_by_side_pair() {
        let header = "# kern table\nleading\tleading_side\tfollowing\tfollowing_side\tby\trecord\tconfigs\tmixed\n";
        let old = format!(
            "{header}{}{}{}",
            row("qsIt", "qsTea[half]", -1, "a", "default,ss03"),
            row("qsIt", "qsMay", 0, "", "default"),
            row("qsIt", "qsDay", -1, "b", "default")
        );
        let new = format!(
            "{header}{}{}{}",
            row("qsIt", "qsTea[half]", -2, "a", "default,ss03"),
            row("qsIt", "qsPea", 1, "b", "ss04"),
            row("qsIt", "qsLow", 0, "", "default")
        );
        let (old, new) = (
            read_kern(&old, "old").expect("reads"),
            read_kern(&new, "new").expect("reads"),
        );
        let changes = kern_changes(&old, &new);
        type Shown<'a> = (&'a str, Option<i64>, Option<i64>, &'a str, Option<usize>);
        let shown: Vec<Shown<'_>> = changes
            .iter()
            .map(|(change, _, index)| {
                (
                    change.following_side.as_str(),
                    change.old,
                    change.new,
                    change.bucket(),
                    *index,
                )
            })
            .collect();
        assert_eq!(
            shown,
            [
                ("qsDay", Some(-1), None, "removed", None),
                ("qsPea", None, Some(1), "added", Some(1)),
                ("qsTea[half]", Some(-1), Some(-2), "changed", Some(0)),
            ]
        );
        let universe: Vec<String> = SETTLED_CONFIGS
            .iter()
            .map(|config| (*config).to_owned())
            .collect();
        let units = kern_units(&changes, &universe, None, &new);
        assert_eq!(units[1].configs, ["ss04"]);
        assert_eq!(units[2].configs, ["default", "ss03"]);
        assert_eq!(units[2].records, ["a"]);
        assert_eq!(units[0].text, Some(vec![0xE670, 0xE652]));
        assert!(
            units
                .iter()
                .all(|unit| unit.found_by == "the two letters alone")
        );
    }

    /// A kern table refuses a value Python's `str` does not write, a row of other than eight fields, and a second row of one pair.
    #[test]
    fn a_kern_table_refuses_what_its_writer_does_not_write() {
        for bad in ["+1", "01", "-0", "1_0", " 2", ""] {
            assert!(
                read_kern(
                    &row("a", "b", 0, "", "").replace("\t0\t", &format!("\t{bad}\t")),
                    "t"
                )
                .is_err(),
                "{bad:?}"
            );
        }
        assert!(read_kern("a\tb\tc\n", "t").is_err());
        let twice = format!("{}{}", row("a", "b", 1, "", ""), row("a", "b", 2, "", ""));
        assert!(read_kern(&twice, "t").is_err());
        assert_eq!(python_int("-12"), Some(-12));
    }

    /// A settlement key's label writes its slots' members in order, `-` for an open slot, and the fourth and fifth slots only when they are set.
    #[test]
    fn a_settlement_key_labels_its_slots() {
        let key = SettlementKey {
            input: "qsTea".to_owned(),
            slots: [
                None,
                Some(vec!["a".to_owned(), "b".to_owned()]),
                None,
                None,
                Some(vec!["c".to_owned()]),
            ],
        };
        assert_eq!(key.label(), "qsTea / - / a b / - / c");
    }

    /// A rune's letters come from the family code points, a ligature's from its components, and a name outside them spells nothing.
    #[test]
    fn a_rune_spells_its_letters() {
        assert_eq!(spelling_text("qsDay_qsUtter"), vec![0xE653, 0xE67A]);
        assert_eq!(spelling_text("periodcentered"), Vec::<u32>::new());
    }
}
