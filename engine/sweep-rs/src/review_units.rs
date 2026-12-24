//! The review corpus's units: the visible changes a table diff makes, folded across the configurations they hold under, and the glyph and kern changes beside them. This module is their specification: how a diff's units are found ([`Finder`]), folded ([`Finder::units`]) and merged ([`merge`]), and the glyph and kern units ([`glyph_units`], [`kern_changes`], [`kern_units`]).
//!
//! **Kinds** ([`Kind`]). A changed row is evidence and never a unit: a settlement row is a class-compressed rule over many windows, and one join change re-folds many rules. A unit is one visible change:
//!
//! - A settlement unit is one cell change ([`CellChange`]): a letter the accepted build settles to one cell and the new build to another, folded across the left neighbors it does so after. A cell's label already names its entry height and adjustments, so the left glyph adds nothing visible: the left glyphs each substitution was seen after ([`Substitution`]) are evidence the explain panel lists, not part of what the unit is.
//! - A join unit is one changed join row ([`JoinChange`]): its left and right cells, and the junction and extension each table gives the pair, none on a side whose table lacks the pair.
//! - A quiet unit stands for a letter whose settlement rows changed under a configuration where no candidate text shows it settled differently. It is machine-approved when every candidate draws alike in both fonts or differs only where another glyph's name differs, which is that glyph's own change; otherwise it is a human unit over the shortest text whose ink differs with every glyph name alike.
//! - A provenance unit stands for a letter whose rows differ only in the records they credit, and takes no verdict.
//! - A glyph unit is one glyph that draws differently, or that one font alone has and no cell change, join row or changed text of another unit shows ([`GlyphChange`]): its decomposed outline, its advance and left side bearing, or its cursive anchors. A bitmap, anchor or advance edit leaves the settlement and join tables as they were, so only this kind shows it. A stance rename shows as removed and added rows whose drawings match, which the ink check approves, and a renamed glyph that draws as before and is in no text is counted and not a unit ([`Finder::units`]'s caller, `find_units` in `review_corpus.rs`). A code point's, a set's or a Latin pair's change is a glyph unit too, of its own subject ([`Shown`]). The glyphs outside Quikscript count too, a Latin glyph's edit being as visible as a letter's.
//! - A kern unit is one facing pair whose kern value moved ([`KernChange`]). It is drawn with kerning on ([`Unit::kerning`]) and takes no verdict: the kerning view (`#view=kern`) is where kern values are authored and judged.
//!
//! **Input.** Each configuration whose rows changed comes from the table diff ([`crate::table_diff`]) as its settlement and join entries and both tables' certificates ([`ConfigDiff`], read by [`config_diff`]). [`Finder::add_config`] counts its rows, keeps its settlement entries by letter (an input's base label, the label up to its first dot) and each letter's buckets, and queues its part of the candidate scan: its changed letters in the order their first entry lists them, each with its spelling ([`SpecView::spelled`]) and its rules' certificate texts in either table, shortest first; the accept's sweep's texts under it; and its join rows, each with its cells' spellings and the kerning inventory's shortest text whose run in the new font holds the pair, where the new table holds it. [`Finder::scan`] writes one request (the document [`crate::review_scan`] specifies), reads it as the scan reads every request ([`review_scan::parse_request`]), and runs it in this process ([`review_scan::run`]), its fonts' glyphs drawing alike or not as [`Fonts::unlike`] reads them.
//!
//! **Combinations** ([`Finder::add_combined`]). The table for every combination of the stylistic sets at once ([`crate::sweep_targeted::EVERY_SET`]) comes after every configuration, and its diff queues one part of the scan for each combination with no table of its own ([`crate::combined`], which says which letters and texts), less a combination it changes nothing for, unless a larger one it changes something for has it beneath: its letters, the accept's sweep's texts under it, and the table's changed join rows, of which the ones in a settled configuration's diff are looked for among the candidates alone. A row of that table is where to look and never a unit. The scan gives only what is a combination's own: a change that some text shows under it and that no configuration beneath it shows at the same place in the same text. So a cell change or a join row that a settled configuration shows in one text is a second unit where another text shows it under a combination alone. No letter of a combination makes a quiet or a provenance unit: a glyph drawn differently is a glyph unit, whichever text shows it, and rows that change no cell and no join draw as they did. A join row that no combination has a text for makes nothing here: a window that mixes a letter with a set on and one with it off gives such rows, and where a text does make the pair, a cell of it changed, which the accept's sweep looks for over every window of the table ([`crate::accept_sweep`]). So the settled configurations' units are the same with the table and without it. A changed rule of the table whose letter's change no unit shows is said ([`Finder::unseen`]), so that a corpus whose texts are too short for it does not read as one with no change.
//!
//! **The fold** ([`Finder::units`]). The cell changes, in (rune, old, new) order, each folded over the configurations whose candidates showed it ([`cover`]: of the texts the remaining configurations found, the first sixteen by (length, code points), the one that shows the change under the most remaining configurations, the first on a tie; a configuration whose own shortest texts do not hold a text is asked whether the text's two runs show the change); then the quiet letters, by rune, grouped by their text (the unattributed text, or else the first of the quiet certificate, the quiet text, the least certificate and the spelling), the attributed first; then the letters whose rows changed only in the records they credit, by rune, grouped by their shortest new certificate or spelling; then the join rows, by (left, right, `repr` of the old value, `repr` of the new), each folded over the configurations its text holds the pair under, then a unit with no text for the settled configurations no text was found for. What the combinations found of a cell change or a join row is folded apart from what the settled configurations did and after it, over the combinations that found it, a text showing the change under a combination where it is that combination's own ([`Finder::fold_combined`]). Its unit is listed under every combination that shows the change at one of the places where it is some covered combination's own, so under the larger ones too. A unit's configurations are listed in the settled configurations' order, and then the combinations', the fewest sets first.
//!
//! **Merge** ([`merge`]). Join, settlement and glyph units with one text under one configuration set become one unit, and kern units with one text and configuration set become one among themselves; a quiet or provenance unit and a unit with no text stay as they are. A merged unit's members are ordered by kind (join, settlement, glyph, kern) and then by what each is ([`Subject::key`]); it takes the first member's kind, subject, configurations, text and how its text was found, the union of the members' kinds, sorted, each configuration's rows once each by (table, bucket, label) in the members' order, the first left glyph a member names, and every member's records once each, and no machine check approves it where none may approve a member ([`Unit::unattributed`]).
//!
//! **Glyph units** ([`glyph_units`]), over each glyph [`crate::review_ink::Fonts::glyph_changes`] lists: the first of its side's eight shortest certificates (by length, code points, configuration and side) whose run in its side's font holds the glyph; else a code point either font's character map maps to it, alone, the lowest first, whose run holds it under some configuration, written twice where the glyph's advance or bearing differs, so the text shows where the next one lands; else the first of the kerning inventory's eight shortest texts holding it whose run holds it; listed under every configuration whose run of the text holds it in either font. Else, under each set that settles nothing ([`crate::review_corpus::rest::Rest::sets`]), its rune's letters alone, then after a ZWNJ, then the eight shortest certificates of the glyph it is a copy of, its name less the set's suffix, the first whose run under the set holds it. Else the first of the eight shortest certificates of the table for every combination, in either build, that settle to it whose run under some combination holds it, listed under every combination whose run of the text does; else a unit with no text under every configuration.
//!
//! **Kern units** ([`kern_changes`], [`kern_units`]). Two `kern.tsv` tables are diffed by (leading side, following side): every pair whose value differs, a pair one table lacks counting as 0. A changed pair's text is the kerning inventory's witness of its pair where the inventory's pairs are the new table's rows side for side, else its two runes' letters; its configurations are the settled ones its row names, or `default`.
//!
//! **What this refuses.** A kern table holding a row whose fields are not the eight `kern.TSV_COLUMNS` with an integer value written as Python's `str` writes one, a blank line, or two rows of one facing pair; and a kerning inventory that is there but does not parse as one or holds an index past its lists.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::Arc;

use ams_kernel::every_set::COPY_SEPARATOR;
use serde_json::Value;

use crate::combined::{Combination, letters_under};
use crate::pyform::{Json, Py};
use crate::review_fragment::LETTERS;
use crate::review_ink::{Fonts, GlyphChange, Run, features_for};
use crate::review_scan;
use crate::sweep_targeted::EVERY_SET;

/// The configurations the build settles, in the order a unit lists its configurations (`snapshot.SETTLED_CONFIGS`).
pub const SETTLED_CONFIGS: [&str; 6] = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];

/// The left glyph at a run's start.
pub const EDGE: &str = "#EDGE";

/// How many of a change's shortest texts the fold tries.
const FOLD_CANDIDATES: usize = 16;

/// How many of a glyph's shortest certificates, or kerning-inventory texts, are shaped.
const GLYPH_TRIES: usize = 8;

/// The kind a substitution unit carries when its letter's own rows did not change, one of the kinds `build.KINDS` admits.
pub const CONTEXT_KIND: &str = "context";

/// A text: its code points.
pub type Text = Vec<u32>;

/// Python's `(len(text), text)` order.
pub fn text_order(left: &[u32], right: &[u32]) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

/// A glyph or label's rune part: the name up to its first dot, or up to the sets the table for every combination names a letter with ([`COPY_SEPARATOR`]).
pub fn base_label(name: &str) -> &str {
    name.split_once(['.', COPY_SEPARATOR])
        .map_or(name, |(head, _)| head)
}

// ---------------------------------------------------------------- the table diff's entries

/// A diff entry's bucket (`build.DIFF_BUCKETS`).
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

/// A settlement row's key: its input and its five slots, each none or its members in byte order.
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

/// A settlement row's value: its outcome, its joint flag and its provenance.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct SettlementValue {
    pub outcome: String,
    pub joint: bool,
    pub provenance: String,
}

/// One settlement entry of the table diff's answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SettlementEntry {
    pub bucket: Bucket,
    pub key: SettlementKey,
    pub old: Option<SettlementValue>,
    pub new: Option<SettlementValue>,
    pub paired: Vec<SettlementEntry>,
}

/// A join value: the junction and the extension.
pub type JoinValue = (String, i64);

/// One join entry of the table diff's answer.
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

    /// The entry's table, bucket and label, which a merged unit keeps each row once by.
    fn key(&self) -> (&'static str, Bucket, String) {
        (self.table(), self.bucket(), self.label())
    }
}

/// A certificate's (label, text) pair: a rule's input or outcome, and the text it spells, or none.
pub type Certificate = (String, Option<Text>);

/// One changed configuration's diff, read from its line of the table diff's answer ([`config_diff`]).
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

    /// The code points a settlement input or cell label spells, as the accept's sweep reads them too ([`crate::accept_sweep`]): its rune's, a ligature's components', or none for a label naming no rune with code points.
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

    /// The text a label spells ([`Self::spelling`]); a code point that is not a character is an error.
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

/// One visible substitution: the rune, the glyph left of it in each run, and its old and new glyphs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Substitution {
    pub rune: String,
    pub left_before: String,
    pub left_after: String,
    pub old: String,
    pub new: String,
}

/// A rune and the cell each font settles it to, ordered by (rune, old, new).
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

/// Each code point position a cluster of `run` starts at, with its first glyph and how many code points it covers, in position order.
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

/// Every position where both runs start a cluster and the two glyphs differ, with its substitution, in position order.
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

/// The code point positions where a run has a pair of glyphs side by side, each its left glyph's cluster.
fn pair_places(run: &Run, pair: (u32, u32)) -> BTreeSet<u32> {
    run.names
        .windows(2)
        .zip(&run.clusters)
        .filter(|(adjacent, _)| (adjacent[0], adjacent[1]) == pair)
        .map(|(_, cluster)| *cluster)
        .collect()
}

// ---------------------------------------------------------------- units

/// A unit's kind, as the module doc's **Kinds** paragraph says.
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

    /// The class a unit of this kind stands in, one of `build.CLASS_IDS`.
    pub fn class_id(self) -> &'static str {
        match self {
            Self::Settlement | Self::Quiet => "settlement",
            Self::Join => "joins",
            Self::Provenance => "provenance-only",
            Self::Glyph => "glyphs",
            Self::Kern => "kerning",
        }
    }

    /// Whether a unit of this kind takes no verdict.
    pub fn no_verdict(self) -> bool {
        matches!(self, Self::Provenance | Self::Kern)
    }

    /// Where a merged unit's members of this kind come (join, settlement, glyph, kern), or none for a kind that does not merge.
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

/// One changed join row: its cells, and the junction and extension each table gives the pair, none where a table lacks it.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct JoinChange {
    pub left: String,
    pub right: String,
    pub old: Option<JoinValue>,
    pub new: Option<JoinValue>,
}

impl JoinChange {
    /// The change a diff's join entry makes.
    pub fn of(entry: &JoinEntry) -> Self {
        Self {
            left: entry.left.clone(),
            right: entry.right.clone(),
            old: entry.old.clone(),
            new: entry.new.clone(),
        }
    }

    pub fn bucket(&self) -> &'static str {
        match (&self.old, &self.new) {
            (None, _) => "added",
            (_, None) => "removed",
            _ => "changed",
        }
    }
}

/// One facing pair whose kern value moved: its leading and following sides, its row's `leading` and `following`, and each table's value, none where a table lacks the pair.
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

/// A change of the font that is no glyph's, no table row's and no kern row's, always over a text ([`crate::review_corpus::rest`]): what its row key calls it, each font's side of it, its sentence, the code point its group is of, for a unit that shows a few of many short texts, every text it stands for, and whether it is shaped with kerning on, as a unit of pairs outside Quikscript is.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Shown {
    pub what: String,
    pub old: String,
    pub new: String,
    pub sentence: String,
    pub lead: u32,
    pub texts: Option<String>,
    pub kerned: bool,
}

/// What a unit shows: a cell change, a join row, a glyph, another change of the font, a facing pair, or a letter.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Subject {
    Cell(CellChange),
    Join(JoinChange),
    Glyph(GlyphChange),
    Shown(Shown),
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
    /// What a unit is as its id and the merge order read it.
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
            Self::Shown(shown) => strs(&["shown", &shown.what, &shown.old, &shown.new]),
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

/// One review unit before it is written ([`crate::review_fragment::fragment`]).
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
    pub fn new(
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
        self.kind == Kind::Kern || matches!(&self.subject, Subject::Shown(shown) if shown.kerned)
    }
}

/// Merges the units that show the same thing, as the module doc's **Merge** paragraph says.
pub fn merge(units: Vec<Unit>) -> Vec<Unit> {
    let mut groups: Vec<Vec<Unit>> = Vec::new();
    let mut group_of: HashMap<(Text, Vec<String>, bool, bool), usize> = HashMap::new();
    for unit in units {
        let key = match (&unit.text, unit.kind.precedence()) {
            (Some(text), Some(_)) => Some((
                text.clone(),
                unit.configs.clone(),
                unit.kerning(),
                unit.kind == Kind::Kern,
            )),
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
        unit.unattributed = group.iter().any(|member| member.unattributed);
        unit.members = group;
        merged.push(unit);
    }
    merged
}

// ---------------------------------------------------------------- the finder

/// What one configuration's diff held: changed rows by bucket, the changed letters and the texts the scan shaped.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ConfigCounts {
    pub settlement: BTreeMap<&'static str, usize>,
    pub joins: BTreeMap<&'static str, usize>,
    pub letters: usize,
    pub texts: usize,
}

impl ConfigCounts {
    /// The counts as the manifest's `table_rows` records them for the configuration.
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

/// One letter's quiet record under one configuration: its unattributed text, quiet certificate, quiet text and least certificate, each a text or none.
#[derive(Clone, Debug, Default)]
struct QuietRecord {
    unattributed: Option<Text>,
    quiet_certificate: Option<Text>,
    quiet: Option<Text>,
    certificate: Option<Text>,
}

/// The shortest texts one change was seen in under one configuration.
#[derive(Clone, Debug)]
struct Shortest {
    texts: BTreeSet<Text>,
}

/// One letter of a scan's request.
fn letter_json(
    config: &str,
    rune: &str,
    word: Option<&Text>,
    certificates: &[&Text],
) -> Result<Json, String> {
    let refused = |text: String| surrogate(config, &text);
    Ok(Json::Map(vec![
        ("rune".into(), Json::str(rune)),
        ("word".into(), json_optional(word).map_err(refused)?),
        (
            "certificates".into(),
            texts_json(config, certificates.iter().copied())?,
        ),
        ("witnesses".into(), Json::List(Vec::new())),
    ]))
}

fn texts_json<'t>(config: &str, texts: impl IntoIterator<Item = &'t Text>) -> Result<Json, String> {
    texts
        .into_iter()
        .map(|text| json_text(text))
        .collect::<Result<_, _>>()
        .map(Json::List)
        .map_err(|text| surrogate(config, &text))
}

/// The accept's sweep's texts for a scan's request, each once, shortest first.
fn extras_json(config: &str, texts: &[Text]) -> Result<Json, String> {
    let mut extras: Vec<&Text> = texts
        .iter()
        .collect::<BTreeSet<&Text>>()
        .into_iter()
        .collect();
    extras.sort_by(|left, right| text_order(left, right));
    texts_json(config, extras)
}

/// What [`Finder::add_config`] and [`Finder::add_combined`] keep of a configuration until the scan answers.
struct Queued {
    config: String,
    request: Json,
    joins: Vec<Arc<JoinEntry>>,
    changed: BTreeSet<String>,
    provenance: BTreeSet<String>,
    new_shortest: HashMap<String, Text>,
}

/// The kerning inventory's texts by configuration, each as its text and the glyph names its run holds ([`Inventory::texts`]).
pub type InventoryTexts = BTreeMap<String, Vec<(Text, Vec<String>)>>;

/// Where a join row's text came from, as the corpus names it.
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

/// Collects one diff's visible changes and folds them into units.
pub struct Finder<'a> {
    spec: &'a SpecView,
    fonts: &'a Fonts,
    universe: Vec<String>,
    inventory: &'a InventoryTexts,
    context: usize,
    combinations: Vec<Combination>,
    pub counts: Vec<(String, ConfigCounts)>,
    queued: Vec<Queued>,
    substitutions: BTreeMap<CellChange, Vec<(String, Shortest)>>,
    lefts: HashMap<CellChange, BTreeSet<(String, String)>>,
    combined_substitutions: BTreeMap<CellChange, Vec<(String, Shortest)>>,
    combined_lefts: HashMap<CellChange, BTreeSet<(String, String)>>,
    /// Each letter with a changed rule of the table for every combination that some combination reads, records alone aside, with its old and new cells where both sides hold the row.
    combined_changes: BTreeSet<(String, Option<(String, String)>)>,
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
            combinations: Vec::new(),
            counts: Vec::new(),
            queued: Vec::new(),
            substitutions: BTreeMap::new(),
            lefts: HashMap::new(),
            combined_substitutions: BTreeMap::new(),
            combined_lefts: HashMap::new(),
            combined_changes: BTreeSet::new(),
            quiet: BTreeMap::new(),
            provenance: BTreeMap::new(),
            joins: Vec::new(),
            join_index: HashMap::new(),
            join_rows: HashMap::new(),
            rows: HashMap::new(),
            bucket_kinds: HashMap::new(),
        }
    }

    /// A diff's rows counted by bucket, refusing one the finder has added.
    fn counted(&self, diff: &ConfigDiff) -> Result<ConfigCounts, String> {
        if self.counts.iter().any(|(known, _)| *known == diff.config) {
            return Err(format!(
                "{} is added already: a finder takes each configuration's diff once",
                diff.config
            ));
        }
        let mut counts = ConfigCounts::default();
        for entry in &diff.settlement {
            *counts.settlement.entry(entry.bucket.name()).or_default() += entry.paired.len().max(1);
        }
        for entry in &diff.joins {
            *counts.joins.entry(entry.bucket.name()).or_default() += 1;
        }
        Ok(counts)
    }

    /// Takes the diff of the table for every combination, after every settled configuration's, with `extra` the accept's sweep's texts by combination, and queues each combination's part of the candidate scan, as the module doc's **Combinations** paragraph says.
    pub fn add_combined<'t>(
        &mut self,
        diff: &ConfigDiff,
        combinations: Vec<Combination>,
        extra: impl Fn(&str) -> &'t [Text],
    ) -> Result<(), String> {
        let mut counts = self.counted(diff)?;
        let settled: HashSet<JoinChange> = self
            .queued
            .iter()
            .flat_map(|item| item.joins.iter().map(|entry| JoinChange::of(entry)))
            .collect();
        let unsettled = diff
            .joins
            .iter()
            .any(|entry| !settled.contains(&JoinChange::of(entry)));
        let mut changed: BTreeSet<String> = BTreeSet::new();
        let mut asked_under = HashMap::new();
        for combination in &combinations {
            let rules = combination.changed_rules(diff)?;
            for entry in &rules {
                let cell = match (&entry.old, &entry.new) {
                    (Some(old), Some(new)) => Some((old.outcome.clone(), new.outcome.clone())),
                    _ => None,
                };
                self.combined_changes
                    .insert((base_label(&entry.key.input).to_owned(), cell));
            }
            asked_under.insert(
                combination.config.as_str(),
                letters_under(self.spec, diff, combination, &rules)?,
            );
        }
        for combination in Combination::with_smaller(&combinations, |known| {
            let config = known.config.as_str();
            unsettled || !asked_under[config].is_empty() || !extra(config).is_empty()
        }) {
            let config = &combination.config;
            let letters = &asked_under[config.as_str()];
            let extra = extra(config);
            for entry in &diff.settlement {
                if !combination.holds_row(entry) {
                    continue;
                }
                let rune = base_label(&entry.key.input);
                self.rows
                    .entry(rune.to_owned())
                    .or_default()
                    .entry(config.clone())
                    .or_default()
                    .push(Entry::Settlement(Arc::clone(entry)));
                if entry.bucket != Bucket::ProvenanceOnly {
                    self.bucket_kinds
                        .entry(rune.to_owned())
                        .or_default()
                        .entry(config.clone())
                        .or_default()
                        .insert(entry.bucket.name());
                }
            }
            let mut asked = Vec::with_capacity(letters.len());
            for letter in letters {
                let texts: Vec<&Text> = letter.certificates.iter().collect();
                asked.push(letter_json(
                    config,
                    &letter.rune,
                    letter.word.as_ref(),
                    &texts,
                )?);
                changed.insert(letter.rune.clone());
            }
            let groups = combination
                .groups
                .iter()
                .map(|group| {
                    Json::List(
                        group
                            .iter()
                            .map(|point| Json::Int(i64::from(*point)))
                            .collect(),
                    )
                })
                .collect();
            let request = Json::Map(vec![
                ("config".into(), Json::str(config)),
                ("features".into(), Json::strs(&features_for(config))),
                ("groups".into(), Json::List(groups)),
                (
                    "beneath".into(),
                    Json::List(
                        combination
                            .beneath
                            .iter()
                            .map(|config| Json::strs(&features_for(config)))
                            .collect(),
                    ),
                ),
                ("letters".into(), Json::List(asked)),
                ("extra_texts".into(), extras_json(config, extra)?),
                (
                    "joins".into(),
                    self.joins_json(config, &diff.joins, &HashMap::new(), |entry| {
                        !settled.contains(&JoinChange::of(entry))
                    })?,
                ),
            ]);
            self.queued.push(Queued {
                config: config.clone(),
                request,
                joins: diff.joins.clone(),
                changed: BTreeSet::new(),
                provenance: BTreeSet::new(),
                new_shortest: HashMap::new(),
            });
        }
        counts.letters = changed.len();
        self.counts.push((diff.config.clone(), counts));
        self.universe
            .extend(combinations.iter().map(|known| known.config.clone()));
        self.combinations = combinations;
        Ok(())
    }

    /// The combination a configuration's name names, or none for a settled configuration.
    fn combination(&self, config: &str) -> Option<&Combination> {
        self.combinations
            .iter()
            .find(|combination| combination.config == config)
    }

    /// Where a text shows a change under a combination and no configuration beneath it does, given where it shows it under one: nowhere in a text without a letter of one of the combination's groups, which shapes as it does under the combination without that group's sets.
    fn own_places(
        &self,
        text: &[u32],
        config: &str,
        places: &impl Fn(&[u32], &str) -> Result<BTreeSet<u32>, String>,
    ) -> Result<BTreeSet<u32>, String> {
        let combination = self
            .combination(config)
            .ok_or_else(|| format!("{config} is no combination"))?;
        let mut own = places(text, config)?;
        for beneath in &combination.beneath {
            if own.is_empty() {
                break;
            }
            let shown = places(text, beneath)?;
            own.retain(|place| !shown.contains(place));
        }
        Ok(own)
    }

    /// A change's texts under the combinations, folded: each text with the configurations its unit is of, every one that shows the change where the text's combinations show it and nothing beneath them does, and the first of those places.
    fn fold_combined(
        &self,
        per_config: &[(String, BTreeSet<Text>)],
        places: impl Fn(&[u32], &str) -> Result<BTreeSet<u32>, String>,
    ) -> Result<Vec<(Text, Vec<String>, u32)>, String> {
        let mut folded = Vec::new();
        for (text, covered) in cover(per_config, |text, config| {
            Ok(!self.own_places(text, config, &places)?.is_empty())
        })? {
            let mut own = BTreeSet::new();
            for config in &covered {
                own.extend(self.own_places(&text, config, &places)?);
            }
            let first = *own
                .first()
                .ok_or("a combination's text does not show its change")?;
            let mut configs = Vec::new();
            for combination in &self.combinations {
                let config = &combination.config;
                if places(&text, config)?
                    .iter()
                    .any(|place| own.contains(place))
                {
                    configs.push(config.clone());
                }
            }
            folded.push((text, configs, first));
        }
        Ok(folded)
    }

    fn joins_json(
        &self,
        config: &str,
        entries: &[Arc<JoinEntry>],
        inventory: &HashMap<(String, String), Text>,
        searched: impl Fn(&JoinEntry) -> bool,
    ) -> Result<Json, String> {
        let refused = |text: String| surrogate(config, &text);
        let word = |entry: &JoinEntry, cell: &str| -> Result<Json, String> {
            if !searched(entry) {
                return Ok(Json::Null);
            }
            json_optional(self.spec.spelled(cell)?.as_ref()).map_err(refused)
        };
        let mut joins = Vec::with_capacity(entries.len());
        for entry in entries {
            joins.push(Json::Map(vec![
                ("left".into(), Json::str(&entry.left)),
                ("right".into(), Json::str(&entry.right)),
                ("old".into(), Json::Bool(entry.old.is_some())),
                ("new".into(), Json::Bool(entry.new.is_some())),
                ("left_word".into(), word(entry, &entry.left)?),
                ("right_word".into(), word(entry, &entry.right)?),
                (
                    "inventory".into(),
                    json_optional(inventory.get(&(entry.left.clone(), entry.right.clone())))
                        .map_err(refused)?,
                ),
            ]));
        }
        Ok(Json::List(joins))
    }

    /// Takes one configuration's diff and queues its part of the candidate scan, as the module doc's **Input** paragraph says.
    pub fn add_config(&mut self, diff: &ConfigDiff, extra_texts: &[Text]) -> Result<(), String> {
        let config = diff.config.clone();
        let mut counts = self.counted(diff)?;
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
            letters.push(letter_json(
                &config,
                rune,
                self.spec.spelled(rune)?.as_ref(),
                &texts,
            )?);
        }
        let request = Json::Map(vec![
            ("config".into(), Json::str(&config)),
            ("features".into(), Json::strs(&features_for(&config))),
            ("groups".into(), Json::List(Vec::new())),
            ("beneath".into(), Json::List(Vec::new())),
            ("letters".into(), Json::List(letters)),
            ("extra_texts".into(), extras_json(&config, extra_texts)?),
            (
                "joins".into(),
                self.joins_json(&config, &diff.joins, &inventory, |_| true)?,
            ),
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

    /// Scans every configuration added in this process at `workers` threads and takes in its answers.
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
        let combined = self.combination(&config).is_some();
        for cell in answer.substitutions {
            let change = CellChange {
                rune: cell.rune,
                old: cell.old,
                new: cell.new,
            };
            let (lefts, substitutions) = if combined {
                (&mut self.combined_lefts, &mut self.combined_substitutions)
            } else {
                (&mut self.lefts, &mut self.substitutions)
            };
            lefts.entry(change.clone()).or_default().extend(cell.lefts);
            substitutions.entry(change).or_default().push((
                config.clone(),
                Shortest {
                    texts: cell.texts.into_iter().collect(),
                },
            ));
        }
        for record in answer.quiet {
            if combined {
                break;
            }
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
            let change = JoinChange::of(entry);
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
        let counted = if combined { EVERY_SET } else { &config };
        if let Some((_, counts)) = self.counts.iter_mut().find(|(known, _)| known == counted) {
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

    /// The cell changes a text's two runs show under a configuration, each with the code point position it is at.
    fn placed_substitutions(
        &self,
        text: &[u32],
        config: &str,
    ) -> Result<Vec<(u32, Substitution)>, String> {
        let runs = self.fonts.runs(text, config, false)?;
        Ok(substitutions(self.fonts, text.len(), &runs[0], &runs[1]))
    }

    /// The code point positions where a text's runs show a join row under a configuration: where the before run has its pair for a row only the old table holds, the after run for one only the new table holds, and both for one both hold.
    fn join_places(
        &self,
        text: &[u32],
        config: &str,
        change: &JoinChange,
    ) -> Result<BTreeSet<u32>, String> {
        let runs = self.fonts.runs(text, config, false)?;
        let (Some(left), Some(right)) = (
            self.fonts.names.id(&change.left),
            self.fonts.names.id(&change.right),
        ) else {
            return Ok(BTreeSet::new());
        };
        let [before, after] = [0, 1].map(|side| pair_places(&runs[side], (left, right)));
        Ok(match (&change.old, &change.new) {
            (Some(_), Some(_)) => before.intersection(&after).copied().collect(),
            (Some(_), None) => before,
            _ => after,
        })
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

    /// Whether the table for every combination has a changed rule that some combination reads and that is more than a change in the records it credits or in how the table names its letters.
    pub fn combined_rows(&self) -> bool {
        !self.combined_changes.is_empty()
    }

    /// The line that names the letters whose changed rules in the table for every combination no unit shows, or none where the units show them all. A rule both sides hold with two outcomes is shown by a unit of that cell change, and a rule one side alone holds by any unit that names the letter.
    pub fn unseen(&self, units: &[Unit]) -> Option<String> {
        let mut letters: BTreeSet<&str> = BTreeSet::new();
        let mut cells: HashSet<(&str, &str)> = HashSet::new();
        for unit in units.iter().flat_map(Unit::parts) {
            match &unit.subject {
                Subject::Cell(cell) => {
                    cells.insert((&cell.old, &cell.new));
                    letters.extend([base_label(&cell.old), base_label(&cell.new)]);
                }
                Subject::Join(join) => {
                    letters.extend([base_label(&join.left), base_label(&join.right)]);
                }
                Subject::Letter(rune) => {
                    letters.insert(rune);
                }
                _ => {}
            }
        }
        let unseen: BTreeSet<&str> = self
            .combined_changes
            .iter()
            .filter(|(rune, cell)| match cell {
                Some((old, new)) => !cells.contains(&(old.as_str(), new.as_str())),
                None => !letters.contains(rune.as_str()),
            })
            .map(|(rune, _)| rune.as_str())
            .collect();
        if unseen.is_empty() {
            return None;
        }
        Some(format!(
            "the rules for two or more stylistic sets on together changed for {}, and no text of this corpus shows it; `make review-accept` looks for a longer text that does",
            unseen.into_iter().collect::<Vec<_>>().join(", ")
        ))
    }

    /// Every glyph a unit of a cell change or a join row names, on either side. A join row of the table for every combination that no text shows makes no unit, so its glyphs are not among them.
    pub fn named(&self) -> HashSet<String> {
        let cells = self
            .substitutions
            .keys()
            .chain(self.combined_substitutions.keys())
            .flat_map(|cell| [cell.old.clone(), cell.new.clone()]);
        let joins = self
            .joins
            .iter()
            .filter(|(_, found)| {
                found
                    .iter()
                    .any(|(config, text, _)| text.is_some() || self.combination(config).is_none())
            })
            .flat_map(|(join, _)| [join.left.clone(), join.right.clone()]);
        cells.chain(joins).collect()
    }

    /// Folds every change found into units and merges them with `extra`, as the module doc's **The fold** and **Merge** paragraphs say.
    pub fn units(&self, extra: Vec<Unit>) -> Result<Vec<Unit>, String> {
        if !self.queued.is_empty() {
            return Err(format!(
                "{} configurations are added but not scanned",
                self.queued.len()
            ));
        }
        let mut units = Vec::new();
        for (cell, per_config) in &self.substitutions {
            let per_config: Vec<(String, BTreeSet<Text>)> = per_config
                .iter()
                .map(|(config, shortest)| (config.clone(), shortest.texts.clone()))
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
        for (cell, per_config) in &self.combined_substitutions {
            let per_config: Vec<(String, BTreeSet<Text>)> = per_config
                .iter()
                .map(|(config, shortest)| (config.clone(), shortest.texts.clone()))
                .collect();
            let runes = [base_label(&cell.old), base_label(&cell.new)];
            let shown = |text: &[u32], config: &str| self.placed_substitutions(text, config);
            let places = |text: &[u32], config: &str| -> Result<BTreeSet<u32>, String> {
                Ok(shown(text, config)?
                    .into_iter()
                    .filter(|(_, substitution)| cell.shown_by(substitution))
                    .map(|(place, _)| place)
                    .collect())
            };
            for (text, configs, place) in self.fold_combined(&per_config, places)? {
                let mut left = None;
                for config in &configs {
                    if left.is_none() {
                        left = shown(&text, config)?
                            .into_iter()
                            .find(|(at, substitution)| *at == place && cell.shown_by(substitution))
                            .map(|(_, substitution)| substitution.left_after);
                    }
                }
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
                    .combined_lefts
                    .get(cell)
                    .map(|lefts| lefts.iter().cloned().collect())
                    .unwrap_or_default();
                unit.left = left;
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
            let (combined, with_text): (Vec<_>, Vec<_>) = found
                .iter()
                .filter_map(|(config, text, _)| {
                    text.as_ref()
                        .map(|text| (config.clone(), BTreeSet::from([text.clone()])))
                })
                .partition(|(config, _)| self.combination(config).is_some());
            let mut sources: HashMap<&Text, &'static str> = HashMap::new();
            for (_, text, source) in found {
                if let Some(text) = text {
                    sources.insert(text, source);
                }
            }
            let entries = &self.join_rows[change];
            let shows = |text: &[u32], config: &str| self.pair_holds(text, config, change);
            let mut folded: Vec<(Text, Vec<String>)> = cover(&with_text, shows)?
                .into_iter()
                .map(|(text, covered)| (text, self.ordered(&covered)))
                .collect();
            folded.extend(
                self.fold_combined(&combined, |text, config| {
                    self.join_places(text, config, change)
                })?
                .into_iter()
                .map(|(text, configs, _)| (text, configs)),
            );
            for (text, configs) in folded {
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
                    .filter_map(|config| {
                        let entry = entries.get(config)?;
                        Some((config.clone(), vec![Entry::Join(Arc::clone(entry))]))
                    })
                    .collect();
                units.push(unit);
            }
            let missing: BTreeSet<String> = found
                .iter()
                .filter(|(config, text, _)| text.is_none() && self.combination(config).is_none())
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

/// Folds one change's texts across configurations: (text, the configurations it shows the change under) until every configuration is covered.
fn cover(
    per_config: &[(String, BTreeSet<Text>)],
    shows: impl Fn(&[u32], &str) -> Result<bool, String>,
) -> Result<Vec<(Text, BTreeSet<String>)>, String> {
    let mut remaining: BTreeSet<&str> = per_config
        .iter()
        .map(|(config, _)| config.as_str())
        .collect();
    let texts_of: HashMap<&str, &BTreeSet<Text>> = per_config
        .iter()
        .map(|(config, texts)| (config.as_str(), texts))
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

/// A certificate as the glyph units read it: its rule's outcome, its text, its configuration and its side.
#[derive(Clone, Debug)]
pub struct OutcomeText {
    pub outcome: String,
    pub text: Text,
    pub config: String,
    pub side: &'static str,
}

/// The certificates of one side's tables, a rule with no text left out.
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

/// A rune name's letters as text, from the family code points, a ligature's from its components.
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

/// The sets `name` is a copy under, each with the glyph it is a copy of: its name less the set's suffix.
fn copied_from<'n>(
    name: &'n str,
    sets: &'n [String],
) -> impl Iterator<Item = (&'n String, &'n str)> {
    sets.iter().filter_map(move |set| {
        let source = name.strip_suffix(set.as_str())?.strip_suffix('.')?;
        Some((set, source))
    })
}

/// The first text whose run under a set that settles nothing holds the glyph, with the set and how it was found, as the module doc's **Glyph units** paragraph says.
fn set_text(
    fonts: &Fonts,
    name: &str,
    sets: &[String],
    by_outcome: &HashMap<&str, Vec<&OutcomeText>>,
) -> Result<Option<(String, Text, &'static str)>, String> {
    let letters = spelling_text(base_label(name));
    for set in sets {
        let mut texts: Vec<(Text, &'static str)> = Vec::new();
        if !letters.is_empty() {
            texts.push((letters.clone(), "its letters alone under the set"));
            let mut locked = vec![0x200C];
            locked.extend(&letters);
            texts.push((locked, "its letters after a ZWNJ under the set"));
        }
        for (_, source) in copied_from(name, std::slice::from_ref(set)) {
            let mut listed: Vec<&Text> = by_outcome
                .get(source)
                .into_iter()
                .flatten()
                .map(|certificate| &certificate.text)
                .collect();
            listed.sort_by(|left, right| text_order(left, right));
            listed.dedup();
            texts.extend(listed.into_iter().take(GLYPH_TRIES).map(|text| {
                (
                    text.clone(),
                    "the shortest certificate of the glyph it is a copy of, under the set",
                )
            }));
        }
        for (text, found_by) in texts {
            if !glyph_configs(fonts, &text, name, std::slice::from_ref(set))?.is_empty() {
                return Ok(Some((set.clone(), text, found_by)));
            }
        }
    }
    Ok(None)
}

/// What the glyph units read of the table for every combination: the combinations' names, and both builds' certificates of its rules by outcome, each as its rule's outcome and its text. Empty where a side has no such table.
#[derive(Default)]
pub struct CombinedTexts {
    pub configs: Vec<String>,
    pub certificates: Vec<Certificate>,
}

impl CombinedTexts {
    /// The first of the shortest certificates that settle to a glyph whose run under a combination holds it, with every combination whose run does.
    fn text(&self, fonts: &Fonts, name: &str) -> Result<Option<(Vec<String>, Text)>, String> {
        let mut texts: Vec<&Text> = self
            .certificates
            .iter()
            .filter(|(outcome, _)| outcome == name)
            .filter_map(|(_, text)| text.as_ref())
            .collect();
        texts.sort_by(|left, right| text_order(left, right));
        texts.dedup();
        for text in texts.into_iter().take(GLYPH_TRIES) {
            let configs = glyph_configs(fonts, text, name, &self.configs)?;
            if !configs.is_empty() {
                return Ok(Some((configs, text.clone())));
            }
        }
        Ok(None)
    }
}

/// One unit for each changed glyph, as the module doc's **Glyph units** paragraph says.
pub fn glyph_units(
    changes: &[GlyphChange],
    fonts: &Fonts,
    universe: &[String],
    sets: &[String],
    certificates: &[OutcomeText],
    combined: &CombinedTexts,
    inventory: &InventoryTexts,
) -> Result<Vec<Unit>, String> {
    let wanted: HashSet<&str> = changes
        .iter()
        .flat_map(|change| {
            let name = change.name.as_str();
            std::iter::once(name).chain(copied_from(name, sets).map(|(_, source)| source))
        })
        .collect();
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
                    let twice = [point, point];
                    found = Some(
                        if change.differs.contains(&"metrics")
                            && !glyph_configs(fonts, &twice, name, universe)?.is_empty()
                        {
                            (
                                twice.to_vec(),
                                "its code point twice, since its advance or bearing changed"
                                    .to_owned(),
                            )
                        } else {
                            (vec![point], "its code point alone".to_owned())
                        },
                    );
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
            if let Some((set, text, found_by)) = set_text(fonts, name, sets, &by_outcome)? {
                units.push(Unit::new(
                    Kind::Glyph,
                    Subject::Glyph(change.clone()),
                    vec![set],
                    Some(text),
                    differs,
                    found_by,
                ));
                continue;
            }
            if let Some((configs, text)) = combined.text(fonts, name)? {
                units.push(Unit::new(
                    Kind::Glyph,
                    Subject::Glyph(change.clone()),
                    configs,
                    Some(text),
                    differs,
                    "the shortest certificate of the table for every combination that settles to it",
                ));
                continue;
            }
            units.push(Unit::new(
                Kind::Glyph,
                Subject::Glyph(change.clone()),
                universe.to_vec(),
                None,
                differs,
                "no text: no certificate, code point, kerning-inventory text or set holds it",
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

/// One row of a `kern.tsv`, less its `mixed` field.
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

/// The rows of a `kern.tsv`'s text, in table order, refusing what the module doc says.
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

/// Every facing pair whose value differs between two kern tables, a pair one table lacks counting as 0, with the row it stands for and that row's index in the new table.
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
    /// The inventory at `path`, or none where there is no file; one that does not read is an error.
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

    /// The inventory's texts by configuration, each with the glyph names its run holds.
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

    /// Whether the inventory's pairs are `rows`, side for side.
    fn matches(&self, rows: &[KernRow]) -> bool {
        self.pairs.len() == rows.len()
            && self.pairs.iter().zip(rows).all(|((lead, follow, _), row)| {
                self.sides[*lead] == row.leading_side && self.sides[*follow] == row.following_side
            })
    }
}

/// One unit for each changed facing pair, as the module doc's **Kern units** paragraph says.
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

    /// JSON carries no lone surrogate, so the finder refuses a spelling or certificate holding one before it writes the scan's request, naming the configuration and the text; any other text is a JSON string.
    #[test]
    fn a_text_holding_a_lone_surrogate_is_refused() {
        let refused = json_text(&[0xD800, 0xE650]).expect_err("a lone surrogate");
        assert_eq!(
            surrogate("ss05", &refused),
            format!(
                "ss05: the text {refused} holds a lone surrogate, which no review-scan request can carry"
            )
        );
        assert!(refused.contains("D800"), "{refused}");
        assert!(json_optional(Some(&vec![0xDFFF])).is_err());
        assert!(matches!(json_text(&[0xE650]), Ok(Json::Str(text)) if text == "\u{E650}"));
        assert!(matches!(json_optional(None), Ok(Json::Null)));
    }

    fn row(
        leading_side: &str,
        following_side: &str,
        by: i64,
        record: &str,
        configs: &str,
    ) -> String {
        format!("qsIt\t{leading_side}\tqsTea\t{following_side}\t{by}\t{record}\t{configs}\t\n")
    }

    /// A kern diff: a changed value, an added pair, a removed one, and a pair kerned by 0 the other table lacks, which is no change.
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

    /// A label spells its rune's code point whatever stance suffixes follow its base label, a ligature spells its components' in order, and a name no rune has spells nothing; the runes are the pipeline's mini fixture spec's.
    #[test]
    fn a_label_spells_its_runes_code_points() {
        let rune = |codepoint: Option<i64>, sequence: &[&str]| (codepoint, strings(sequence));
        let spec = SpecView {
            runes: HashMap::from([
                ("qsTea".to_owned(), rune(Some(0xE652), &[])),
                ("qsDay".to_owned(), rune(Some(0xE653), &[])),
                ("qsUtter".to_owned(), rune(Some(0xE67A), &[])),
                (
                    "qsDay_qsUtter".to_owned(),
                    rune(None, &["qsDay", "qsUtter"]),
                ),
            ]),
            boundary: Vec::new(),
        };
        assert_eq!(spec.spelling("qsTea.noentry"), Some(vec![0xE652]));
        assert_eq!(spec.spelling("qsDay_qsUtter"), Some(vec![0xE653, 0xE67A]));
        assert_eq!(spec.spelling("qsNowhere"), None);
    }

    fn strings(items: &[&str]) -> Vec<String> {
        items.iter().map(|item| (*item).to_owned()).collect()
    }

    fn text(spelled: &str) -> Text {
        spelled.chars().map(u32::from).collect()
    }

    /// A unit found by a test, under `configs`, over `spelled` or no text, with `kinds`.
    fn unit(
        kind: Kind,
        subject: Subject,
        configs: &[&str],
        spelled: Option<&str>,
        kinds: &[&str],
    ) -> Unit {
        Unit::new(
            kind,
            subject,
            strings(configs),
            spelled.map(text),
            strings(kinds),
            "a test",
        )
    }

    fn join(
        left: &str,
        right: &str,
        old: Option<(&str, i64)>,
        new: Option<(&str, i64)>,
    ) -> Subject {
        let value = |value: Option<(&str, i64)>| {
            value.map(|(junction, extension)| (junction.to_owned(), extension))
        };
        Subject::Join(JoinChange {
            left: left.to_owned(),
            right: right.to_owned(),
            old: value(old),
            new: value(new),
        })
    }

    /// A cell change and the join rows removed and added over its text, under one configuration set, merge into one join unit whose members are the join rows and then the cell change, whose subject is the first join row's and whose kinds are theirs together; a unit under other configurations, a unit with no text and a quiet unit stay as they are.
    #[test]
    fn merge_joins_units_that_show_one_text_under_one_configuration_set_and_no_others() {
        let cell = unit(
            Kind::Settlement,
            Subject::Cell(CellChange {
                rune: "qsTea".to_owned(),
                old: "qsTea.x".to_owned(),
                new: "qsTea.y".to_owned(),
            }),
            &["default"],
            Some("ab"),
            &["regrouped"],
        );
        let removed = unit(
            Kind::Join,
            join("qsIt.a", "qsTea.x", Some(("x-height", 1)), None),
            &["default"],
            Some("ab"),
            &["removed"],
        );
        let added = unit(
            Kind::Join,
            join("qsIt.a", "qsTea.y", None, Some(("x-height", 0))),
            &["default"],
            Some("ab"),
            &["added"],
        );
        let elsewhere = unit(
            Kind::Join,
            join("qsIt.a", "qsTea.y", None, Some(("x-height", 0))),
            &["ss04"],
            Some("ab"),
            &["changed"],
        );
        let textless = unit(
            Kind::Join,
            join("qsIt.b", "qsTea.y", None, Some(("x-height", 0))),
            &["default"],
            None,
            &["changed"],
        );
        let quiet = unit(
            Kind::Quiet,
            Subject::Letter("qsTea".to_owned()),
            &["default"],
            Some("ab"),
            &["changed"],
        );
        let merged = merge(vec![
            cell,
            removed.clone(),
            added,
            elsewhere.clone(),
            textless.clone(),
            quiet.clone(),
        ]);
        let sizes: Vec<usize> = merged.iter().map(|item| item.parts().len()).collect();
        assert_eq!(sizes, [3, 1, 1, 1]);
        let first = &merged[0];
        assert_eq!((first.kind, &first.subject), (Kind::Join, &removed.subject));
        let kinds: Vec<Kind> = first.parts().iter().map(|part| part.kind).collect();
        assert_eq!(kinds, [Kind::Join, Kind::Join, Kind::Settlement]);
        assert_eq!(first.kinds, ["added", "regrouped", "removed"]);
        assert_eq!(merged[1..], [elsewhere, textless, quiet]);
    }

    /// A unit is the owner's whatever it draws once any of its members is.
    #[test]
    fn a_merged_unit_is_unattributed_when_any_member_is() {
        let of = |new: &str, unattributed: bool| {
            let subject = join("qsIt.a", new, None, Some(("x-height", 0)));
            let mut one = unit(Kind::Join, subject, &["default"], Some("ab"), &["added"]);
            one.unattributed = unattributed;
            one
        };
        for (first, second) in [(true, false), (false, true), (false, false)] {
            let merged = merge(vec![of("qsTea.x", first), of("qsTea.y", second)]);
            let [one] = &merged[..] else {
                panic!("{} units", merged.len())
            };
            assert_eq!(one.unattributed, first || second);
        }
    }

    /// Two redrawn glyphs merge with a join row over the same text into one unit in the `joins` class, the join row first, whose summary counts its one picture's members, while the kern units over that text merge only with each other and are drawn with kerning on; the two redrawn glyphs alone are one unit in `glyphs` whose row key names each.
    #[test]
    fn a_glyph_unit_merges_with_a_join_unit_over_the_same_text_and_a_kern_unit_merges_with_neither()
    {
        let redrawn = |name: &str, new: &str, differs: &'static str| {
            Subject::Glyph(GlyphChange {
                name: name.to_owned(),
                old: "a".to_owned(),
                new: new.to_owned(),
                differs: vec![differs],
            })
        };
        let kerned = |following_side: &str, old: Option<i64>, new: Option<i64>| {
            Subject::Kern(KernChange {
                leading_side: "qsIt".to_owned(),
                following_side: following_side.to_owned(),
                leading: "qsIt".to_owned(),
                following: "qsTea".to_owned(),
                old,
                new,
            })
        };
        let joined = unit(
            Kind::Join,
            join("qsIt.a", "qsTea.x", Some(("x-height", 1)), None),
            &["default"],
            Some("ab"),
            &["removed"],
        );
        let glyph = unit(
            Kind::Glyph,
            redrawn("qsTea.x", "b", "outline"),
            &["default"],
            Some("ab"),
            &["outline"],
        );
        let other = unit(
            Kind::Glyph,
            redrawn("qsTea.y", "c", "anchors"),
            &["default"],
            Some("ab"),
            &["anchors"],
        );
        let kern = unit(
            Kind::Kern,
            kerned("qsTea[half]", Some(-1), Some(0)),
            &["default"],
            Some("ab"),
            &["changed"],
        );
        let kern_too = unit(
            Kind::Kern,
            kerned("qsTea[full]", None, Some(-1)),
            &["default"],
            Some("ab"),
            &["changed"],
        );
        let merged = merge(vec![glyph.clone(), kern, joined, other.clone(), kern_too]);
        let kinds: Vec<Vec<Kind>> = merged
            .iter()
            .map(|item| item.parts().iter().map(|part| part.kind).collect())
            .collect();
        assert_eq!(
            kinds,
            [
                vec![Kind::Join, Kind::Glyph, Kind::Glyph],
                vec![Kind::Kern, Kind::Kern]
            ]
        );
        assert_eq!(merged[0].kinds, ["anchors", "outline", "removed"]);
        assert_eq!(merged[0].kind.class_id(), "joins");
        assert!(merged[1].kerning() && !merged[0].kerning());
        let summary = crate::review_fragment::summary(&merged[0]);
        assert!(
            summary.contains("1 join row and 2 glyph changes"),
            "{summary}"
        );
        let glyphs = merge(vec![glyph, other]);
        assert_eq!(glyphs.len(), 1);
        assert_eq!(glyphs[0].kind.class_id(), "glyphs");
        assert_eq!(
            crate::review_fragment::label(&glyphs[0]),
            "glyph qsTea.x: outline; glyph qsTea.y: anchors"
        );
    }

    /// The fold takes, of the texts the remaining configurations found, the one that shows the change under the most of them, asking a configuration whose own texts do not hold a text whether its runs show the change, until every configuration is covered: `cd` covers ss03 and ss04, which found it, and `default`, where it shows the change, so it is taken before `ab`, which covers `default` and ss05; `abc` then covers ss05.
    #[test]
    fn the_fold_takes_the_text_that_shows_the_change_under_the_most_configurations() {
        let per_config: Vec<(String, BTreeSet<Text>)> = [
            ("default", "ab"),
            ("ss03", "cd"),
            ("ss04", "cd"),
            ("ss05", "abc"),
        ]
        .iter()
        .map(|(config, spelled)| ((*config).to_owned(), BTreeSet::from([text(spelled)])))
        .collect();
        let shows = |shown: &[u32], config: &str| -> Result<bool, String> {
            Ok([("ab", "ss05"), ("cd", "default")]
                .iter()
                .any(|(spelled, at)| text(spelled) == shown && *at == config))
        };
        let configs = |names: &[&str]| -> BTreeSet<String> {
            names.iter().map(|name| (*name).to_owned()).collect()
        };
        assert_eq!(
            cover(&per_config, shows).expect("a fold"),
            [
                (text("cd"), configs(&["default", "ss03", "ss04"])),
                (text("abc"), configs(&["ss05"])),
            ]
        );
    }

    // ------------------------------------------------------------ the finder over the mini bundle's font

    const PEA: u32 = 0xE650;
    const TEA: u32 = 0xE652;
    const DAY: u32 = 0xE653;
    const MAY: u32 = 0xE665;
    const OY: u32 = 0xE679;
    const UTTER: u32 = 0xE67A;

    /// How many letters of context the corpus build's candidate scan puts around a changed letter (`sweep_record.SWEEP_CONTEXT`).
    const CONTEXT: usize = 2;

    /// The frozen mini bundle's font.
    fn mini_font() -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../review/fixtures/mini/Senior-Regular.otf")
    }

    /// A file `engine/sweep-rs/tests/fixtures/make_review_units.py` writes, whose docstring says what each holds.
    fn units_fixture(name: &str) -> std::path::PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/review-units")
            .join(name)
    }

    fn read_fixture(name: &str) -> String {
        std::fs::read_to_string(units_fixture(name))
            .unwrap_or_else(|error| panic!("{name} reads: {error}"))
    }

    /// The pipeline's mini fixture spec, read from its dump.
    fn mini_spec() -> SpecView {
        let spec = ams_kernel::parse::parse_spec(&read_fixture("spec.json"))
            .unwrap_or_else(|error| panic!("the mini spec's dump parses: {error}"));
        SpecView::of(&spec)
    }

    fn open(before: &Path, after: &Path) -> Fonts {
        Fonts::open(before, after).unwrap_or_else(|error| panic!("{error}"))
    }

    /// The mini bundle's font, then its copy with `qsTea.full` 50 units wider, so a text holding it draws differently with every glyph name alike, written under the scratch directory of the test `name`. The copy's `hmtx` advance is patched in place, which leaves the table's checksum and the font's stale, and neither HarfBuzz nor read-fonts checks them.
    fn edited_pair(name: &str) -> Fonts {
        use read_fonts::TableProvider as _;
        let mut data = std::fs::read(mini_font()).expect("the mini font reads");
        let at = {
            let font = read_fonts::FontRef::new(&data).expect("the mini font parses");
            let gid = crate::layout::glyph_order(&font)
                .expect("the mini font's glyph order")
                .iter()
                .position(|glyph| glyph == "qsTea.full")
                .expect("the mini font has qsTea.full");
            let metrics = font.hhea().expect("an hhea table").number_of_h_metrics();
            assert!(
                gid < usize::from(metrics),
                "qsTea.full has an advance of its own"
            );
            let hmtx = font
                .table_directory
                .table_records()
                .iter()
                .find(|record| record.tag() == read_fonts::types::Tag::new(b"hmtx"))
                .expect("an hmtx table");
            usize::try_from(hmtx.offset()).expect("an offset in memory") + 4 * gid
        };
        let advance = u16::from_be_bytes([data[at], data[at + 1]]) + 50;
        data[at..at + 2].copy_from_slice(&advance.to_be_bytes());
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/review-units")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
        let edited = directory.join("edited.otf");
        std::fs::write(&edited, data).expect("the edited copy writes");
        open(&mini_font(), &edited)
    }

    /// A string of code points, as a request writes a text.
    fn spelled(points: &[u32]) -> String {
        points
            .iter()
            .map(|&point| char::from_u32(point).expect("a character"))
            .collect()
    }

    /// A settlement entry for `label` with no slot set: its old value's outcome `a`, its new value's `b`, or `a` again in a provenance-only entry, and no value on a side its bucket lacks.
    fn settlement_entry(label: &str, bucket: Bucket) -> Arc<SettlementEntry> {
        let value = |outcome: &str, provenance: &str| {
            Some(SettlementValue {
                outcome: outcome.to_owned(),
                joint: false,
                provenance: provenance.to_owned(),
            })
        };
        Arc::new(SettlementEntry {
            bucket,
            key: SettlementKey {
                input: label.to_owned(),
                slots: Default::default(),
            },
            old: if bucket == Bucket::Added {
                None
            } else {
                value("a", "old")
            },
            new: match bucket {
                Bucket::Removed => None,
                Bucket::ProvenanceOnly => value("a", "new"),
                _ => value("b", "new"),
            },
            paired: Vec::new(),
        })
    }

    /// A join entry of the two cells, its old value `x-height` 0 where the old table holds it and its new one `baseline` 1 where the new table does.
    fn join_entry(left: &str, right: &str, old: bool, new: bool) -> Arc<JoinEntry> {
        Arc::new(JoinEntry {
            bucket: match (old, new) {
                (true, true) => Bucket::Changed,
                (true, false) => Bucket::Removed,
                _ => Bucket::Added,
            },
            left: left.to_owned(),
            right: right.to_owned(),
            old: old.then(|| ("x-height".to_owned(), 0)),
            new: new.then(|| ("baseline".to_owned(), 1)),
        })
    }

    fn certificates(items: &[(&str, &[u32])]) -> Vec<Certificate> {
        items
            .iter()
            .map(|(label, points)| ((*label).to_owned(), Some(points.to_vec())))
            .collect()
    }

    /// Three configurations' diffs over the mini spec, each with its extra texts. `default` changes ·May's rules, a label no rune spells and ·Oy's provenance alone, with two extra texts and four join rows: one its candidates hold, one an extended text holds (the left cell's prefix is a certificate), one only the before font's table holds, and one no text holds. `ss04` changes nothing but ·Oy's provenance, so its rows are found by the kerning inventory or the bounded search. `ss05` changes ·Tea, whose quiet record the edited font fills.
    fn synthetic() -> Vec<(ConfigDiff, Vec<Text>)> {
        let diff = |config: &str,
                    settlement: Vec<Arc<SettlementEntry>>,
                    joins: Vec<Arc<JoinEntry>>,
                    old: Vec<Certificate>,
                    new: Vec<Certificate>| ConfigDiff {
            config: config.to_owned(),
            settlement,
            joins,
            old_certificates: old,
            new_certificates: new,
            new_outcomes: Vec::new(),
        };
        vec![
            (
                diff(
                    "default",
                    vec![
                        settlement_entry("qsMay.loop", Bucket::Changed),
                        settlement_entry("qsNothing", Bucket::Added),
                        settlement_entry("qsOy", Bucket::ProvenanceOnly),
                    ],
                    vec![
                        join_entry("qsMay.loop.ex-y5", "qsOy.sole.en-y5", true, true),
                        join_entry("qsDay_qsUtter.full", "qsTea.full", false, true),
                        join_entry("qsTea.full", "qsOy.sole.en-y5", true, false),
                        join_entry("qsPea.full", "qsPea.missing", true, true),
                    ],
                    certificates(&[("qsMay.loop", &[PEA, MAY]), ("qsMay.half", &[])]),
                    certificates(&[
                        ("qsMay.loop.ex-y5", &[DAY, UTTER]),
                        ("qsOy.sole", &[OY, PEA]),
                        ("qsOy.sole", &[OY]),
                    ]),
                ),
                vec![vec![TEA; 5], vec![MAY, TEA]],
            ),
            (
                diff(
                    "ss04",
                    vec![settlement_entry("qsOy", Bucket::ProvenanceOnly)],
                    vec![
                        join_entry("qsPea.half.ex-y6", "qsPea.full.en-y6", false, true),
                        join_entry("qsPea.full", "qsTea.full", true, true),
                    ],
                    Vec::new(),
                    Vec::new(),
                ),
                Vec::new(),
            ),
            (
                diff(
                    "ss05",
                    vec![
                        settlement_entry("qsTea.full", Bucket::Changed),
                        settlement_entry("qsTea.half", Bucket::Removed),
                    ],
                    Vec::new(),
                    certificates(&[("qsTea.full", &[TEA, PEA])]),
                    certificates(&[("qsTea.full", &[PEA, TEA])]),
                ),
                Vec::new(),
            ),
        ]
    }

    /// The kerning inventory's texts: under ss04, ·Pea·Pea, whose run in the new font holds the half ·Pea before the full one.
    fn synthetic_inventory() -> InventoryTexts {
        BTreeMap::from([(
            "ss04".to_owned(),
            vec![(
                vec![PEA, PEA],
                strings(&["qsPea.half.ex-y6", "qsPea.full.en-y6"]),
            )],
        )])
    }

    /// A finder over the two fonts with the synthetic diffs added.
    fn synthetic_finder<'a>(
        spec: &'a SpecView,
        fonts: &'a Fonts,
        inventory: &'a InventoryTexts,
    ) -> Finder<'a> {
        let mut finder = Finder::new(spec, fonts, &SETTLED_CONFIGS, inventory, CONTEXT);
        for (diff, extra) in synthetic() {
            finder
                .add_config(&diff, &extra)
                .unwrap_or_else(|error| panic!("{error}"));
        }
        finder
    }

    /// The corpus's words for each source of a join row's text.
    const JOIN_SOURCES: [&str; 4] = [
        "a candidate text",
        "the kerning inventory",
        "a text that settles the left cell, then the right letter",
        "the bounded pair search",
    ];

    /// A changed glyph at position 1 is one substitution, with the glyph left of it in each run; identical runs give none; and a ligature formed at position 0, which covers more than the glyph it replaces, is the ligature's rune's, its left glyphs the run's edge on both sides. The runs are named by the mini bundle's font, whose full ·Tea at the baseline losing its entry extension stands for a half ·Tea at the x-height losing its own.
    #[test]
    fn substitutions_name_every_position_whose_glyph_differs() {
        let fonts = open(&mini_font(), &mini_font());
        let run = |names: &[&str], clusters: &[u32]| Run {
            names: names
                .iter()
                .map(|name| fonts.names.id(name).expect("a glyph of the mini font"))
                .collect(),
            clusters: clusters.to_vec(),
            ..Run::default()
        };
        let substitution = |rune: &str, left: &str, old: &str, new: &str| Substitution {
            rune: rune.to_owned(),
            left_before: left.to_owned(),
            left_after: left.to_owned(),
            old: old.to_owned(),
            new: new.to_owned(),
        };
        let before = run(
            &["qsDay.full", "qsTea.full.en-y0.en-ext-1", "qsMay.loop"],
            &[0, 1, 2],
        );
        let after = run(
            &["qsDay.full", "qsTea.full.en-y0", "qsMay.loop"],
            &[0, 1, 2],
        );
        assert_eq!(
            substitutions(&fonts, 3, &before, &after),
            [(
                1,
                substitution(
                    "qsTea",
                    "qsDay.full",
                    "qsTea.full.en-y0.en-ext-1",
                    "qsTea.full.en-y0"
                )
            )]
        );
        assert!(substitutions(&fonts, 3, &before, &before).is_empty());
        let formed = run(&["qsDay_qsUtter.full", "qsTea.half.en-y5"], &[0, 2]);
        let apart = run(
            &["qsDay.full", "qsUtter.mono", "qsTea.half.en-y5"],
            &[0, 1, 2],
        );
        assert_eq!(
            substitutions(&fonts, 3, &apart, &formed),
            [(
                0,
                substitution("qsDay_qsUtter", EDGE, "qsDay.full", "qsDay_qsUtter.full")
            )]
        );
    }

    /// Each configuration's part of the request: its changed letters in the order its settlement entries first name them, with their spellings and both tables' certificates of their rules, shortest first, the extra texts shortest first, and each join row with its cells' spellings and the kerning inventory's text for a row the new table holds; the letters whose rows changed only in their provenance are no letters of the request, and no letter carries a witness. The rows and counts are kept at once, and nothing is scanned until [`Finder::scan`]: the finder folds no units before it, and takes a configuration once.
    #[test]
    fn add_config_queues_the_request_the_scan_reads() {
        let (spec, fonts, inventory) = (
            mini_spec(),
            edited_pair("add-config"),
            synthetic_inventory(),
        );
        let mut finder = synthetic_finder(&spec, &fonts, &inventory);
        let requests: Vec<Value> = finder
            .queued
            .iter()
            .map(|item| serde_json::from_str(&item.request.compact()).expect("a request is JSON"))
            .collect();
        let word = |points: &[u32]| Value::String(spelled(points));
        let row = |left: &str, right: &str, old: bool, new: bool, words: [&[u32]; 2]| {
            serde_json::json!({
                "left": left, "right": right, "old": old, "new": new,
                "left_word": word(words[0]), "right_word": word(words[1]), "inventory": null,
            })
        };
        let letter = |rune: &str, spelling: Option<&[u32]>, texts: &[&[u32]]| {
            serde_json::json!({
                "rune": rune,
                "word": spelling.map_or(Value::Null, word),
                "certificates": texts.iter().map(|text| word(text)).collect::<Vec<_>>(),
                "witnesses": [],
            })
        };
        let mut inventoried = row(
            "qsPea.half.ex-y6",
            "qsPea.full.en-y6",
            false,
            true,
            [&[PEA], &[PEA]],
        );
        inventoried["inventory"] = word(&[PEA, PEA]);
        assert_eq!(
            requests,
            [
                serde_json::json!({
                    "config": "default",
                    "features": [],
                    "groups": [],
                    "beneath": [],
                    "letters": [
                        letter("qsMay", Some(&[MAY]), &[&[PEA, MAY], &[DAY, UTTER]]),
                        letter("qsNothing", None, &[]),
                    ],
                    "extra_texts": [word(&[MAY, TEA]), word(&[TEA; 5])],
                    "joins": [
                        row("qsMay.loop.ex-y5", "qsOy.sole.en-y5", true, true, [&[MAY], &[OY]]),
                        row("qsDay_qsUtter.full", "qsTea.full", false, true, [&[DAY, UTTER], &[TEA]]),
                        row("qsTea.full", "qsOy.sole.en-y5", true, false, [&[TEA], &[OY]]),
                        row("qsPea.full", "qsPea.missing", true, true, [&[PEA], &[PEA]]),
                    ],
                }),
                serde_json::json!({
                    "config": "ss04",
                    "features": ["ss04"],
                    "groups": [],
                    "beneath": [],
                    "letters": [],
                    "extra_texts": [],
                    "joins": [
                        inventoried,
                        row("qsPea.full", "qsTea.full", true, true, [&[PEA], &[TEA]]),
                    ],
                }),
                serde_json::json!({
                    "config": "ss05",
                    "features": ["ss05"],
                    "groups": [],
                    "beneath": [],
                    "letters": [letter("qsTea", Some(&[TEA]), &[&[PEA, TEA], &[TEA, PEA]])],
                    "extra_texts": [],
                    "joins": [],
                }),
            ]
        );
        let (_, default) = &finder.counts[0];
        assert_eq!((default.letters, default.texts), (2, 0));
        let runes: BTreeSet<&str> = finder.rows.keys().map(String::as_str).collect();
        assert_eq!(
            runes,
            BTreeSet::from(["qsMay", "qsNothing", "qsOy", "qsTea"])
        );
        let refused = finder
            .units(Vec::new())
            .expect_err("no units before the scan");
        assert!(refused.contains("added but not scanned"), "{refused}");
        let (again, _) = synthetic().swap_remove(2);
        let refused = finder
            .add_config(&again, &[])
            .expect_err("ss05 is added once");
        assert!(refused.contains("ss05 is added already"), "{refused}");
    }

    /// The scan's answer over the synthetic diffs, taken into the finder's tables, reaches every source a join row's text comes from, each in the corpus's words, a row no text holds, and every field of a quiet record, so the finder's taking of it is exercised on each path; each configuration counts the texts it shaped.
    #[test]
    fn the_answer_over_the_synthetic_diffs_reaches_every_source_and_every_quiet_reading() {
        let (spec, fonts, inventory) = (mini_spec(), edited_pair("answer"), synthetic_inventory());
        let mut finder = synthetic_finder(&spec, &fonts, &inventory);
        finder.scan(2).unwrap_or_else(|error| panic!("{error}"));
        let finds: Vec<&(String, Option<Text>, &str)> =
            finder.joins.iter().flat_map(|(_, found)| found).collect();
        assert_eq!(finds.len(), 6);
        let sources: BTreeSet<&str> = finds.iter().map(|(_, _, source)| *source).collect();
        assert_eq!(sources, BTreeSet::from(JOIN_SOURCES));
        assert!(finds.iter().any(|(_, text, _)| text.is_none()));
        let quiet: Vec<&QuietRecord> = finder
            .quiet
            .values()
            .flatten()
            .map(|(_, record)| record)
            .collect();
        assert!(quiet.iter().any(|record| record.unattributed.is_some()));
        assert!(
            quiet
                .iter()
                .any(|record| record.quiet_certificate.is_some())
        );
        assert!(quiet.iter().any(|record| record.quiet.is_some()));
        assert!(quiet.iter().any(|record| record.certificate.is_some()));
        let configs: Vec<&str> = finder
            .counts
            .iter()
            .map(|(config, _)| config.as_str())
            .collect();
        assert_eq!(configs, ["default", "ss04", "ss05"]);
        assert!(finder.counts.iter().all(|(_, counts)| counts.texts > 0));
    }

    /// The units the finder folds from the scan's answer: a join unit for every join row of every configuration, each found by a source the answer names, in the corpus's words, or a unit with no text; ·Tea's quiet unit under ss05; and ·Oy's provenance unit, one for both configurations, its text the shortest new certificate under `default` and its letter alone under ss04, which are one text.
    #[test]
    fn the_finder_folds_the_scans_answer_into_units() {
        let (spec, fonts, inventory) = (mini_spec(), edited_pair("fold"), synthetic_inventory());
        let mut finder = synthetic_finder(&spec, &fonts, &inventory);
        finder.scan(2).unwrap_or_else(|error| panic!("{error}"));
        let units = finder
            .units(Vec::new())
            .unwrap_or_else(|error| panic!("{error}"));
        let joins: Vec<&Unit> = units
            .iter()
            .flat_map(Unit::parts)
            .filter(|part| part.kind == Kind::Join)
            .collect();
        let pairs: BTreeSet<(&str, &str)> = joins
            .iter()
            .map(|part| match &part.subject {
                Subject::Join(change) => (change.left.as_str(), change.right.as_str()),
                other => panic!("a join unit shows {other:?}"),
            })
            .collect();
        let rows: Vec<(ConfigDiff, Vec<Text>)> = synthetic();
        let synthetic_pairs: BTreeSet<(&str, &str)> = rows
            .iter()
            .flat_map(|(diff, _)| &diff.joins)
            .map(|entry| (entry.left.as_str(), entry.right.as_str()))
            .collect();
        assert_eq!(pairs, synthetic_pairs);
        assert!(
            joins
                .iter()
                .filter(|part| part.text.is_some())
                .all(|part| JOIN_SOURCES.contains(&part.found_by.as_str()))
        );
        assert!(joins.iter().any(|part| part.text.is_none()));
        let tea: Vec<&Unit> = units
            .iter()
            .filter(|unit| {
                unit.kind == Kind::Quiet && unit.subject == Subject::Letter("qsTea".to_owned())
            })
            .collect();
        assert_eq!(tea.len(), 1);
        assert_eq!(tea[0].configs, ["ss05"]);
        let provenance: Vec<(&[String], Option<&Text>)> = units
            .iter()
            .filter(|unit| unit.kind == Kind::Provenance)
            .map(|unit| (unit.configs.as_slice(), unit.text.as_ref()))
            .collect();
        assert_eq!(
            provenance,
            [(&strings(&["default", "ss04"])[..], Some(&vec![OY]))]
        );
    }

    /// The private `take` reads an answer as the corpus keeps it: a cell change's shortest candidates and left glyphs, a quiet record by letter, a provenance record from the configuration's own diff, each join row's text with its source in the corpus's words, and the count of texts shaped.
    #[test]
    fn a_literal_answer_fills_the_finders_tables() {
        let (spec, fonts) = (mini_spec(), open(&mini_font(), &mini_font()));
        let inventory = InventoryTexts::new();
        let mut finder = Finder::new(&spec, &fonts, &SETTLED_CONFIGS, &inventory, CONTEXT);
        let (diff, extra) = synthetic().swap_remove(0);
        finder
            .add_config(&diff, &extra)
            .unwrap_or_else(|error| panic!("{error}"));
        let found = |text: Option<&[u32]>, source| review_scan::JoinAnswer {
            text: text.map(<[u32]>::to_vec),
            source,
        };
        let answer = review_scan::ConfigAnswer {
            config: "default".to_owned(),
            texts: 41,
            substitutions: vec![review_scan::CellAnswer {
                rune: "qsMay".to_owned(),
                old: "qsMay.loop".to_owned(),
                new: "qsMay.half".to_owned(),
                length: 2,
                texts: vec![vec![PEA, MAY]],
                lefts: vec![(EDGE.to_owned(), EDGE.to_owned())],
            }],
            quiet: vec![review_scan::QuietAnswer {
                rune: "qsNothing".to_owned(),
                unattributed: None,
                quiet_certificate: None,
                quiet: None,
                certificate: None,
            }],
            joins: vec![
                found(Some(&[PEA, MAY]), review_scan::Source::Candidate),
                found(Some(&[DAY, UTTER, TEA]), review_scan::Source::Extended),
                found(None, review_scan::Source::Candidate),
                found(Some(&[PEA, PEA]), review_scan::Source::Search),
            ],
            witness_cells: Vec::new(),
            witness_quiet: Vec::new(),
        };
        let mut queued = std::mem::take(&mut finder.queued);
        assert_eq!(queued.len(), 1);
        let item = queued.pop().expect("one configuration queued");
        finder
            .take(item, answer)
            .unwrap_or_else(|error| panic!("{error}"));
        let cell = CellChange {
            rune: "qsMay".to_owned(),
            old: "qsMay.loop".to_owned(),
            new: "qsMay.half".to_owned(),
        };
        let shortest: Vec<(&str, &BTreeSet<Text>)> = finder.substitutions[&cell]
            .iter()
            .map(|(config, shortest)| (config.as_str(), &shortest.texts))
            .collect();
        assert_eq!(shortest, [("default", &BTreeSet::from([vec![PEA, MAY]]))]);
        assert_eq!(
            finder.lefts[&cell],
            BTreeSet::from([(EDGE.to_owned(), EDGE.to_owned())])
        );
        let quiet: Vec<(&str, &str, [bool; 4])> = finder
            .quiet
            .iter()
            .flat_map(|(rune, records)| {
                records.iter().map(move |(config, record)| {
                    (
                        rune.as_str(),
                        config.as_str(),
                        [
                            record.unattributed.is_some(),
                            record.quiet_certificate.is_some(),
                            record.quiet.is_some(),
                            record.certificate.is_some(),
                        ],
                    )
                })
            })
            .collect();
        assert_eq!(quiet, [("qsNothing", "default", [false; 4])]);
        assert_eq!(
            finder.provenance,
            BTreeMap::from([(
                "qsOy".to_owned(),
                vec![("default".to_owned(), Some(vec![OY]))]
            )])
        );
        let joins: Vec<(Option<&Text>, &str)> = finder
            .joins
            .iter()
            .flat_map(|(_, found)| found)
            .map(|(_, text, source)| (text.as_ref(), *source))
            .collect();
        assert_eq!(
            joins,
            [
                (Some(&vec![PEA, MAY]), JOIN_SOURCES[0]),
                (Some(&vec![DAY, UTTER, TEA]), JOIN_SOURCES[2]),
                (None, JOIN_SOURCES[0]),
                (Some(&vec![PEA, PEA]), JOIN_SOURCES[3]),
            ]
        );
        assert_eq!(finder.counts[0].1.texts, 41);
    }

    /// The letters the corpus build's finder queues for a changed configuration are the ones the accept's sweep scans for it, which `sweep_record.METHOD` rests on: over the table diff's answer line and the mini spec's dump that `engine/sweep-rs/tests/fixtures/make_review_units.py` writes, [`Finder::add_config`] queues the letters of `letters.json` beside them, each its rune, its spelling's code points or null and its certificates' code points, shortest first, in order; [`crate::accept_sweep`]'s test holds the sweep's own reading of the same line to the same file.
    #[test]
    fn the_finder_scans_the_letters_the_accepts_sweep_scans() {
        let record: Value = serde_json::from_str(&read_fixture("changed-config.json"))
            .expect("the answer line is JSON");
        let diff = config_diff(&record).unwrap_or_else(|error| panic!("{error}"));
        let (spec, fonts) = (mini_spec(), open(&mini_font(), &mini_font()));
        let inventory = InventoryTexts::new();
        let mut finder = Finder::new(&spec, &fonts, &SETTLED_CONFIGS, &inventory, CONTEXT);
        finder
            .add_config(&diff, &[])
            .unwrap_or_else(|error| panic!("{error}"));
        let request: Value =
            serde_json::from_str(&finder.queued[0].request.compact()).expect("a request is JSON");
        let points = |text: &Value| {
            text.as_str()
                .map_or(Value::Null, |text| text.chars().map(u32::from).collect())
        };
        let queued: Vec<Value> = request["letters"]
            .as_array()
            .expect("a list of letters")
            .iter()
            .map(|letter| {
                serde_json::json!({
                    "rune": letter["rune"],
                    "spelling": points(&letter["word"]),
                    "certificates": letter["certificates"]
                        .as_array()
                        .expect("a list of certificates")
                        .iter()
                        .map(points)
                        .collect::<Vec<_>>(),
                })
            })
            .collect();
        let expected: Value =
            serde_json::from_str(&read_fixture("letters.json")).expect("the letters are JSON");
        assert_eq!(Value::Array(queued), expected);
    }
}
