//! `ams-build readback`: read-back, the check that the font a build compiled holds exactly what its emission planned (`engine/pipeline/readback.py`, `readback.verify_font`, which every build runs after the compile and which this ports). It re-parses the compiled Regular as fontTools reads it ([`crate::otf`] reads the layout tables through read-fonts and the cmap and metrics by hand, [`crate::cff`] the CFF frame by hand and the outlines through read-fonts' charstring evaluator), compares every planned stage with the emission's plan (`ams-emit-plan/1`, which [`crate::emit`] specifies), checks the lookups the plan does not own, the variation sequences and Bold against Regular, and answers with the report `run_build` writes to `readback_summary.json`, byte for byte what `json.dumps(report, indent=2)` and a newline write for the Python report. It also holds the glyph-facts sidecar to the compiled font's glyph order (`glyph_facts.check_coverage`), which reads the same glyph order. No build runs it: a build runs `readback.verify_font` and `glyph_facts.publish`, and `engine/tools/readback_parity.py` holds the two equal.
//!
//! The checks, their order and their messages are `readback.py`'s, whose module docstring says what each one establishes; the functions here carry its functions' names. The stages run in its order: on GSUB the offset budget, the script list, the lookup flags, the boundary glyphs, the feature list and definition order, the ss10 input and the overlay's isolation, the marker and cosmetic lookups, then each `calt` stage in the plan's order (the guarded and plain formation, the ZWNJ lock, settlement through `pack_gsub`'s dispatch with the largest packed group, and the namer dot) ([`crate::readback_settle`] has settlement); on GPOS the script list, the lookup flags, the cursive registrations, the kern lookup, the anchorless copies and the cosmetic registrations; then the foreign lookups and the variation sequences ([`crate::readback_gpos`]); then Bold ([`crate::readback_bold`]). Where Python reads a value through fontTools, the reader reads it as fontTools does ([`crate::otf`]'s module docs list where); where Python formats a value, this writes Python's text for the shapes read-back produces: a glyph name list's and a tag list's `repr`, an integer list's, a record list's (`[(0, 5)]`), an anchor pair's, a mapping's (`{'a': 'b'}`, `{65024: {57344: 'g'}}`), and integers with thousands separators.
//!
//! # The request
//!
//! `ams-build readback <request>` reads one JSON object, [`REQUEST_FORMAT`], holding exactly these fields:
//!
//! - `font`: the path of the compiled Senior Regular, which the report's `font` names as given.
//! - `bold`: the path of the Bold beside it, or null for none (`verify_font`'s `bold_path`).
//! - `plan`: the path of the emission's plan, `ams-emit-plan/1`, as [`crate::emit`] writes it. It carries the cursive registrations and the kern plan; a kern plan with no rule is `verify_font`'s `kern=None`.
//! - `variation_sequences`: the glyph chain's variation sequences, `[[selector, [[code point, glyph], …]], …]` in the order the chain answers them (`verify_font`'s `variation_sequences`, whose order the report's message about them keeps).
//! - `coverage`: null, or `{"facts", "runes"}`: the glyph-facts sidecar's text as the glyph chain answers it, and the spec's runes, which `glyph_facts.check_coverage` holds the sidecar's `glyphs` (a mapping's keys or a list of names, as Python's `set` reads either) to the font's glyph order with. A sidecar that names a glyph past U+00FF, which no rune file spells and whose `repr` would need Python's Unicode database, is refused.
//!
//! # The answer
//!
//! One line of compact JSON on stdout, `{"format": "ams-readback/1", "summary", "coverage"}` ([`ANSWER_FORMAT`]): `summary` is the text of `readback_summary.json` (the report, indented by two spaces, with a trailing newline), and `coverage` is the message `glyph_facts.GlyphFactsError` carries when the sidecar does not cover the font, or null when it does or the request asks for no check. A divergence is part of the report, not an error: the report's `pass` is false and `divergence_count` counts the divergences, and a build raises `ReadbackError` once it has written the summary.
//!
//! # Errors
//!
//! A request or a plan that is not what these docs describe, a file that cannot be read, a font the reader refuses ([`crate::otf`] and [`crate::cff`] list what they refuse, none of which the font compile writes), a boundary glyph drawn with a curve, whose bounds `BoundsPen` takes from the curve's extrema and which no pixel outline draws, and a settlement rule matching more than 2^128 contexts exit 1 with `ams-build: ` and a one-line message on stderr and nothing on stdout. So does every font and plan Python's read-back fails on with an exception rather than a divergence, so the build stops red either way: a feature that registers a lookup past the lookup list where read-back indexes it, a cursive subtable with fewer records than covered glyphs where read-back reads its records by coverage, a lookup read-back reads as chained-context that holds a subtable fontTools cannot read as one (a format-2 single or pair adjustment, a mark attachment), a settlement lookup holding a subtable `pack_gsub` cannot read as chained-context, and a `qs_namer_dot_word_start` stage with no namer dot in the plan.

use std::rc::Rc;

use ams_kernel::hash::{HashMap, HashSet};
use serde_json::{Map, Value};

use crate::cff::Cff;
use crate::otf::{self, Glyphs, Layout, Lookup, Record, Subtable, Sym, Table, keep_last};
use crate::pyjson::{Json, indented, push_compact, push_string, repr_list, repr_pairs, repr_text};
use crate::readback_bold::{self, Bold};
use crate::readback_gpos;
use crate::readback_settle;

/// The request's `format`.
pub const REQUEST_FORMAT: &str = "ams-readback/1";
/// The answer's `format`.
pub const ANSWER_FORMAT: &str = "ams-readback/1";
/// The plan's `format`, the one [`crate::emit`] writes.
pub const PLAN_FORMAT: &str = "ams-emit-plan/1";
const REQUEST_FIELDS: [&str; 6] = [
    "format",
    "font",
    "bold",
    "plan",
    "variation_sequences",
    "coverage",
];
const PLAN_FIELDS: [&str; 5] = ["format", "classes", "gsub", "cursive", "kern"];
const GSUB_FIELDS: [&str; 13] = [
    "rule_count",
    "marker_glyphs",
    "locked_glyphs",
    "named_glyphs",
    "ss10_input",
    "formation_guarded_rows",
    "formation_plain",
    "marker_lines",
    "settle_rules",
    "namer_dot_stage",
    "namer_midword",
    "calt_stages",
    "cosmetic_lines",
];
/// How many divergences the report lists before the line that counts the rest.
pub const MAX_DIVERGENCES: usize = 50;
pub const BOUNDARY_GLYPHS: [&str; 2] = ["uni200C", "space"];
pub const NAMER_DOT_GLYPHS: [&str; 2] = ["periodcentered", "periodcentered.lowered"];
pub const ZWNJ_GLYPH: &str = "uni200C";
pub const SUBTABLE_OFFSET_HEADROOM_FLOOR: i64 = 16_384;
pub const GROUP_RULE_BYTES_CEILING: i64 = 65_535 - SUBTABLE_OFFSET_HEADROOM_FLOOR;
const NO_REQUIRED_FEATURE: u16 = 0xFFFF;
/// The features the rune pipeline does not plan, which the full font carries from glyph_data/.
pub const FOREIGN_GSUB_FEATURES: [&str; 1] = ["ccmp"];
pub const FOREIGN_GPOS_FEATURES: [&str; 2] = ["kern", "mark"];
pub const KERN_FEATURE: &str = "kern";
/// The heights, in pixels, of the `curs` lookups, in their order.
pub const CURS_HEIGHT_YS: [i64; 4] = [0, 5, 6, 8];
pub const PIXEL: i64 = 50;

/// A glyph set: an index into [`Sets`], equal for equal sets.
pub type SetId = u32;

/// The glyph sets read-back compares, interned, each a sorted run of distinct glyphs, so two sets are equal exactly when their ids are.
#[derive(Default)]
pub struct Sets {
    members: Vec<Rc<[Sym]>>,
    index: HashMap<Rc<[Sym]>, SetId>,
}

impl Sets {
    pub fn intern(&mut self, mut glyphs: Vec<Sym>) -> SetId {
        glyphs.sort_unstable();
        glyphs.dedup();
        if let Some(&id) = self.index.get(glyphs.as_slice()) {
            return id;
        }
        let id = SetId::try_from(self.members.len()).expect("fewer than 2^32 glyph sets");
        let members: Rc<[Sym]> = glyphs.into();
        self.index.insert(Rc::clone(&members), id);
        self.members.push(members);
        id
    }

    pub fn get(&self, id: SetId) -> &[Sym] {
        &self.members[id as usize]
    }

    pub fn len(&self, id: SetId) -> usize {
        self.get(id).len()
    }

    pub fn contains(&self, id: SetId, glyph: Sym) -> bool {
        self.get(id).binary_search(&glyph).is_ok()
    }

    /// Whether every glyph of `part` is in `whole`.
    pub fn subset(&self, part: SetId, whole: SetId) -> bool {
        if part == whole {
            return true;
        }
        let whole = self.get(whole);
        self.get(part)
            .iter()
            .all(|glyph| whole.binary_search(glyph).is_ok())
    }

    pub fn disjoint(&self, one: SetId, other: SetId) -> bool {
        intersect(self.get(one), self.get(other)).is_empty()
    }
}

/// The glyphs of two sorted runs both hold, sorted.
pub fn intersect(one: &[Sym], other: &[Sym]) -> Vec<Sym> {
    let (small, large) = if one.len() <= other.len() {
        (one, other)
    } else {
        (other, one)
    };
    small
        .iter()
        .copied()
        .filter(|glyph| large.binary_search(glyph).is_ok())
        .collect()
}

/// The glyphs of a sorted run that another lacks, sorted.
pub fn difference(one: &[Sym], other: &[Sym]) -> Vec<Sym> {
    one.iter()
        .copied()
        .filter(|glyph| other.binary_search(glyph).is_err())
        .collect()
}

/// What every check reads and writes: the glyph names and their message order, the glyph sets, the font's glyph order as a set, and the divergences found so far.
pub struct Ctx {
    pub glyphs: Glyphs,
    ranks: Vec<u32>,
    pub sets: Sets,
    /// Every glyph of the font's glyph order.
    pub all: SetId,
    /// `uni200C`, interned whether or not the font holds it.
    pub zwnj: Sym,
    pub divergences: Vec<String>,
}

impl Ctx {
    /// A context over `glyphs`, with `uni200C` interned before the glyphs' message order is fixed.
    pub fn new(mut glyphs: Glyphs, sets: Sets, all: SetId) -> Self {
        let zwnj = glyphs.intern(ZWNJ_GLYPH);
        let ranks = glyphs.ranks();
        Self {
            glyphs,
            ranks,
            sets,
            all,
            zwnj,
            divergences: Vec::new(),
        }
    }

    pub fn diverge(&mut self, message: String) {
        self.divergences.push(message);
    }

    pub fn name(&self, glyph: Sym) -> &str {
        self.glyphs.name(glyph)
    }

    /// The glyph a name names, if read-back met it.
    pub fn find(&self, name: &str) -> Option<Sym> {
        self.glyphs.find(name)
    }

    /// Glyphs in the order Python's `sorted` gives their names.
    pub fn sorted(&self, glyphs: impl IntoIterator<Item = Sym>) -> Vec<Sym> {
        let mut found: Vec<Sym> = glyphs.into_iter().collect();
        found.sort_unstable_by_key(|glyph| self.ranks[*glyph as usize]);
        found.dedup();
        found
    }

    /// The `repr` of the names of `glyphs`, a list in the order given.
    pub fn names(&self, glyphs: &[Sym]) -> String {
        let names: Vec<&str> = glyphs.iter().map(|glyph| self.name(*glyph)).collect();
        repr_list(&names)
    }

    /// `repr(sorted(glyphs)[:limit])`.
    pub fn sorted_names(&self, glyphs: impl IntoIterator<Item = Sym>, limit: usize) -> String {
        let sorted = self.sorted(glyphs);
        self.names(&sorted[..sorted.len().min(limit)])
    }

    /// `readback._slots_text`: each slot's names sorted and joined by spaces in braces, the slots in brackets.
    pub fn slots_text(&self, slots: &[SetId]) -> String {
        let parts: Vec<String> = slots
            .iter()
            .map(|slot| {
                let names: Vec<&str> = self
                    .sorted(self.sets.get(*slot).iter().copied())
                    .into_iter()
                    .map(|glyph| self.name(glyph))
                    .collect();
                format!("{{{}}}", names.join(" "))
            })
            .collect();
        format!("[{}]", parts.join(", "))
    }

    pub fn singleton(&mut self, glyph: Sym) -> SetId {
        self.sets.intern(vec![glyph])
    }
}

/// An integer with thousands separators, as Python's `{:,}` writes it.
pub fn thousands(value: impl std::fmt::Display) -> String {
    let digits = value.to_string();
    let (sign, digits) = digits
        .strip_prefix('-')
        .map_or(("", digits.as_str()), |rest| ("-", rest));
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at) % 3 == 0 {
            out.push(',');
        }
        out.push(digit);
    }
    format!("{sign}{out}")
}

/// `repr` of a list of integers.
pub fn int_list<T: std::fmt::Display>(values: &[T]) -> String {
    let items: Vec<String> = values.iter().map(ToString::to_string).collect();
    format!("[{}]", items.join(", "))
}

/// `repr(list(row.records))`.
pub fn records_repr(records: &[Record]) -> String {
    let pairs: Vec<(i64, i64)> = records
        .iter()
        .map(|(sequence, lookup)| (i64::from(*sequence), i64::from(*lookup)))
        .collect();
    repr_pairs(&pairs)
}

/// A chained-context rule decompiled to slot glyph sets, `readback._ChainRow`: the backtrack nearest first, the input slots, the lookahead, and the records.
#[derive(Clone, Debug)]
pub struct ChainRow {
    pub backtrack: Vec<SetId>,
    pub input: Vec<SetId>,
    pub lookahead: Vec<SetId>,
    pub records: Vec<Record>,
}

/// A planned settlement rule.
#[derive(Debug)]
pub struct SettleRule {
    pub input: Sym,
    pub backtrack: Option<SetId>,
    pub lookahead: Vec<SetId>,
    pub outcome: Sym,
}

/// A guarded formation row: its sequence, its lookahead slots and its ligature, or none for a guard.
#[derive(Debug)]
pub struct GuardedRow {
    pub sequence: Vec<Sym>,
    pub lookahead: Vec<SetId>,
    pub ligature: Option<Sym>,
}

/// An anchor in font units.
pub type Point = (i64, i64);
/// A glyph's cursive registration at one height: its entry and exit anchors.
pub type Registration = (Option<Point>, Option<Point>);

/// A rule pair of the kern plan.
#[derive(Debug)]
pub struct KernRule {
    pub lead: Vec<Sym>,
    pub follow: Vec<Sym>,
    pub value: i64,
}

/// The emission's plan, decoded from `ams-emit-plan/1` into what read-back reads of it: `emit_exec.decode_plan`'s objects.
#[derive(Debug, Default)]
pub struct Plan {
    pub rule_count: i64,
    pub locked_glyphs: Vec<(Sym, Sym)>,
    pub named_glyphs: HashSet<Sym>,
    pub ss10_input: Vec<(Sym, Sym)>,
    pub formation_guarded_rows: Vec<GuardedRow>,
    pub formation_plain: Vec<(Vec<Sym>, Sym)>,
    /// Each marker set's substitutions, the sets in name order.
    pub marker_lines: FeatureMaps,
    pub settle_rules: Vec<SettleRule>,
    pub namer_dot_stage: Option<(Sym, Sym, SetId)>,
    pub namer_midword: Option<SetId>,
    pub calt_stages: Vec<String>,
    /// Each cosmetic set's substitutions, the sets in name order.
    pub cosmetic_lines: FeatureMaps,
    /// Each height's registrations, `{y: {glyph: (entry, exit)}}`.
    pub cursive: Vec<(i64, Vec<(Sym, Registration)>)>,
    pub kern: Vec<KernRule>,
}

impl Plan {
    /// Whether the plan has a namer dot's mid-word glyphs (`plan.namer_midword` is not empty).
    pub fn has_midword(&self, ctx: &Ctx) -> bool {
        self.namer_midword.is_some_and(|set| ctx.sets.len(set) > 0)
    }

    /// `KernPlan.relation()`: each (first glyph, second glyph) with the value its first rule gives it.
    pub fn kern_relation(&self) -> HashMap<(Sym, Sym), i64> {
        let mut pairs: HashMap<(Sym, Sym), i64> = HashMap::default();
        for rule in &self.kern {
            for lead in &rule.lead {
                for follow in &rule.follow {
                    pairs.entry((*lead, *follow)).or_insert(rule.value);
                }
            }
        }
        pairs
    }

    /// `KernPlan.values`: the distinct values, ascending.
    pub fn kern_values(&self) -> Vec<i64> {
        let mut values: Vec<i64> = self.kern.iter().map(|rule| rule.value).collect();
        values.sort_unstable();
        values.dedup();
        values
    }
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

fn fields<'v>(
    value: &'v Value,
    what: &str,
    wanted: &[&str],
) -> Result<&'v Map<String, Value>, String> {
    let Value::Object(map) = value else {
        return Err(format!("{what} is {}, not an object", shape(value)));
    };
    let mut held: Vec<&str> = map.keys().map(String::as_str).collect();
    held.sort_unstable();
    let mut sorted = wanted.to_vec();
    sorted.sort_unstable();
    if held != sorted {
        return Err(format!(
            "{what} holds the fields {held:?}, where it holds exactly {sorted:?}"
        ));
    }
    Ok(map)
}

fn list<'v>(value: &'v Value, what: &str) -> Result<&'v [Value], String> {
    match value {
        Value::Array(items) => Ok(items),
        other => Err(format!("{what} is {}, not a list", shape(other))),
    }
}

fn mapping<'v>(value: &'v Value, what: &str) -> Result<&'v Map<String, Value>, String> {
    match value {
        Value::Object(map) => Ok(map),
        other => Err(format!("{what} is {}, not an object", shape(other))),
    }
}

fn text<'v>(value: &'v Value, what: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{what} is {}, not a string", shape(value)))
}

fn integer(value: &Value, what: &str) -> Result<i64, String> {
    value
        .as_i64()
        .ok_or_else(|| format!("{what} is {}, not an integer within 64 bits", shape(value)))
}

/// A glyph name of the plan or the request, interned; refused past U+00FF, which no rune file spells and whose `repr` would need Python's Unicode database.
fn glyph(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Sym, String> {
    let name = text(value, what)?;
    if name.chars().any(|character| character > '\u{ff}') {
        return Err(format!(
            "{what} {name:?} holds a character past U+00FF, which no rune file spells"
        ));
    }
    Ok(glyphs.intern(name))
}

fn glyph_list(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Vec<Sym>, String> {
    list(value, what)?
        .iter()
        .enumerate()
        .map(|(at, item)| glyph(item, &format!("{what}[{at}]"), glyphs))
        .collect()
}

fn glyph_set(
    value: &Value,
    what: &str,
    glyphs: &mut Glyphs,
    sets: &mut Sets,
) -> Result<SetId, String> {
    Ok(sets.intern(glyph_list(value, what, glyphs)?))
}

fn glyph_map(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<Vec<(Sym, Sym)>, String> {
    mapping(value, what)?
        .iter()
        .map(|(key, item)| {
            let from = glyph(&Value::String(key.clone()), what, glyphs)?;
            Ok((from, glyph(item, &format!("{what}[{key:?}]"), glyphs)?))
        })
        .collect()
}

/// Each stylistic set's substitutions, the sets in name order.
type FeatureMaps = Vec<(String, Vec<(Sym, Sym)>)>;

fn feature_maps(value: &Value, what: &str, glyphs: &mut Glyphs) -> Result<FeatureMaps, String> {
    let mut found: FeatureMaps = mapping(value, what)?
        .iter()
        .map(|(feature, pairs)| {
            Ok((
                feature.clone(),
                glyph_map(pairs, &format!("{what}[{feature:?}]"), glyphs)?,
            ))
        })
        .collect::<Result<_, String>>()?;
    found.sort_by(|one, other| one.0.cmp(&other.0));
    Ok(found)
}

fn anchor(value: &Value, what: &str) -> Result<Option<Point>, String> {
    if value.is_null() {
        return Ok(None);
    }
    match list(value, what)? {
        [x, y] => Ok(Some((integer(x, what)?, integer(y, what)?))),
        _ => Err(format!("{what} is not an anchor [x, y]")),
    }
}

/// Reads the plan text [`crate::emit`] specifies, as `emit_exec.decode_plan` reads it.
pub fn decode_plan(text_in: &str, glyphs: &mut Glyphs, sets: &mut Sets) -> Result<Plan, String> {
    let document: Value =
        serde_json::from_str(text_in).map_err(|error| format!("not an emission plan: {error}"))?;
    let top = fields(&document, "the plan", &PLAN_FIELDS)?;
    if top["format"].as_str() != Some(PLAN_FORMAT) {
        return Err(format!("a plan of format {}", top["format"]));
    }
    let classes: Vec<SetId> = list(&top["classes"], "the plan's classes")?
        .iter()
        .enumerate()
        .map(|(at, members)| glyph_set(members, &format!("classes[{at}]"), glyphs, sets))
        .collect::<Result<_, _>>()?;
    let class = |value: &Value, what: &str| -> Result<SetId, String> {
        let at = integer(value, what)?;
        usize::try_from(at)
            .ok()
            .and_then(|at| classes.get(at).copied())
            .ok_or_else(|| format!("{what} names class {at}, which the plan does not list"))
    };
    let gsub = fields(&top["gsub"], "the plan's gsub", &GSUB_FIELDS)?;
    let mut plan = Plan {
        rule_count: integer(&gsub["rule_count"], "rule_count")?,
        locked_glyphs: glyph_map(&gsub["locked_glyphs"], "locked_glyphs", glyphs)?,
        named_glyphs: glyph_list(&gsub["named_glyphs"], "named_glyphs", glyphs)?
            .into_iter()
            .collect(),
        ss10_input: glyph_map(&gsub["ss10_input"], "ss10_input", glyphs)?,
        marker_lines: feature_maps(&gsub["marker_lines"], "marker_lines", glyphs)?,
        cosmetic_lines: feature_maps(&gsub["cosmetic_lines"], "cosmetic_lines", glyphs)?,
        ..Plan::default()
    };
    glyph_map(&gsub["marker_glyphs"], "marker_glyphs", glyphs)?;
    for (at, row) in list(&gsub["formation_guarded_rows"], "formation_guarded_rows")?
        .iter()
        .enumerate()
    {
        let what = format!("formation_guarded_rows[{at}]");
        let [sequence, lookahead, ligature] = list(row, &what)? else {
            return Err(format!("{what} is not [sequence, lookahead, ligature]"));
        };
        let sequence = glyph_list(sequence, &what, glyphs)?;
        if sequence.is_empty() {
            return Err(format!("{what} forms an empty sequence"));
        }
        let lookahead = list(lookahead, &what)?
            .iter()
            .map(|slot| glyph_set(slot, &what, glyphs, sets))
            .collect::<Result<_, _>>()?;
        let ligature = if ligature.is_null() {
            None
        } else {
            Some(glyph(ligature, &what, glyphs)?)
        };
        plan.formation_guarded_rows.push(GuardedRow {
            sequence,
            lookahead,
            ligature,
        });
    }
    for (at, row) in list(&gsub["formation_plain"], "formation_plain")?
        .iter()
        .enumerate()
    {
        let what = format!("formation_plain[{at}]");
        let [components, ligature] = list(row, &what)? else {
            return Err(format!("{what} is not [components, ligature]"));
        };
        plan.formation_plain.push((
            glyph_list(components, &what, glyphs)?,
            glyph(ligature, &what, glyphs)?,
        ));
    }
    for (at, row) in list(&gsub["settle_rules"], "settle_rules")?
        .iter()
        .enumerate()
    {
        let what = format!("settle_rules[{at}]");
        let [input, backtrack, lookahead, outcome, sources] = list(row, &what)? else {
            return Err(format!(
                "{what} is not [input, backtrack, lookahead, outcome, sources]"
            ));
        };
        list(sources, &what)?;
        plan.settle_rules.push(SettleRule {
            input: glyph(input, &what, glyphs)?,
            backtrack: if backtrack.is_null() {
                None
            } else {
                Some(class(backtrack, &what)?)
            },
            lookahead: list(lookahead, &what)?
                .iter()
                .map(|slot| class(slot, &what))
                .collect::<Result<_, _>>()?,
            outcome: glyph(outcome, &what, glyphs)?,
        });
    }
    let stage = &gsub["namer_dot_stage"];
    if !stage.is_null() {
        let [dot, lowered, followers] = list(stage, "namer_dot_stage")? else {
            return Err("namer_dot_stage is not [dot, lowered, followers]".to_owned());
        };
        plan.namer_dot_stage = Some((
            glyph(dot, "namer_dot_stage", glyphs)?,
            glyph(lowered, "namer_dot_stage", glyphs)?,
            glyph_set(followers, "namer_dot_stage", glyphs, sets)?,
        ));
    }
    plan.namer_midword = Some(glyph_set(
        &gsub["namer_midword"],
        "namer_midword",
        glyphs,
        sets,
    )?);
    plan.calt_stages = list(&gsub["calt_stages"], "calt_stages")?
        .iter()
        .map(|item| text(item, "calt_stages").map(str::to_owned))
        .collect::<Result<_, _>>()?;
    for (at, height) in list(&top["cursive"], "the plan's cursive")?
        .iter()
        .enumerate()
    {
        let what = format!("cursive[{at}]");
        let [y, registrations] = list(height, &what)? else {
            return Err(format!("{what} is not [y, registrations]"));
        };
        let y = integer(y, &what)?;
        let mut found: Vec<(Sym, Registration)> = Vec::new();
        for registration in list(registrations, &what)? {
            let [name, entry, exit] = list(registration, &what)? else {
                return Err(format!(
                    "{what} holds a registration other than [glyph, entry, exit]"
                ));
            };
            let name = glyph(name, &what, glyphs)?;
            found.push((name, (anchor(entry, &what)?, anchor(exit, &what)?)));
        }
        plan.cursive.push((y, keep_last(found)));
    }
    plan.cursive = keep_last(std::mem::take(&mut plan.cursive));
    for (at, rule) in list(&top["kern"], "the plan's kern")?.iter().enumerate() {
        let what = format!("kern[{at}]");
        let [lead_class, lead, follow_class, follow, value] = list(rule, &what)? else {
            return Err(format!(
                "{what} is not [lead class, lead, follow class, follow, value]"
            ));
        };
        text(lead_class, &what)?;
        text(follow_class, &what)?;
        plan.kern.push(KernRule {
            lead: glyph_list(lead, &what, glyphs)?,
            follow: glyph_list(follow, &what, glyphs)?,
            value: integer(value, &what)?,
        });
    }
    Ok(plan)
}

/// A parsed request.
#[derive(Debug)]
pub struct Request {
    pub font: String,
    pub bold: Option<String>,
    pub plan: String,
    pub variation_sequences: Vec<(i64, Vec<(i64, String)>)>,
    pub coverage: Option<(Vec<String>, Vec<String>)>,
}

/// Reads the request, as the module docs say.
pub fn parse_request(input: &str) -> Result<Request, String> {
    let value: Value = serde_json::from_str(input)
        .map_err(|error| format!("not an {REQUEST_FORMAT} request: {error}"))?;
    let top = fields(&value, "the request", &REQUEST_FIELDS)?;
    if top["format"].as_str() != Some(REQUEST_FORMAT) {
        return Err(format!(
            "not an {REQUEST_FORMAT} request: its format is {}",
            top["format"]
        ));
    }
    let bold = &top["bold"];
    let mut variation_sequences = Vec::new();
    for (at, selector) in list(&top["variation_sequences"], "variation_sequences")?
        .iter()
        .enumerate()
    {
        let what = format!("variation_sequences[{at}]");
        let [code, sequences] = list(selector, &what)? else {
            return Err(format!("{what} is not [selector, sequences]"));
        };
        let mut found = Vec::new();
        for sequence in list(sequences, &what)? {
            let [base, name] = list(sequence, &what)? else {
                return Err(format!(
                    "{what} holds a sequence other than [code point, glyph]"
                ));
            };
            found.push((integer(base, &what)?, text(name, &what)?.to_owned()));
        }
        variation_sequences.push((integer(code, &what)?, found));
    }
    let coverage = &top["coverage"];
    let coverage = if coverage.is_null() {
        None
    } else {
        let held = fields(coverage, "coverage", &["facts", "runes"])?;
        let facts: Value = serde_json::from_str(text(&held["facts"], "coverage.facts")?)
            .map_err(|error| format!("the glyph-facts sidecar is not JSON: {error}"))?;
        let named: Vec<String> = match facts.get("glyphs") {
            Some(Value::Object(map)) => map.keys().cloned().collect(),
            Some(Value::Array(items)) => items
                .iter()
                .map(|item| text(item, "a glyph-facts sidecar's glyph").map(str::to_owned))
                .collect::<Result<_, _>>()?,
            _ => {
                return Err(
                    "the glyph-facts sidecar's glyphs are neither a mapping nor a list of names"
                        .to_owned(),
                );
            }
        };
        if let Some(name) = named
            .iter()
            .find(|name| name.chars().any(|character| character > '\u{ff}'))
        {
            return Err(format!(
                "the glyph-facts sidecar names {name:?}, which holds a character past U+00FF, which no rune file spells and whose repr read-back does not write"
            ));
        }
        let runes = list(&held["runes"], "coverage.runes")?
            .iter()
            .map(|rune| text(rune, "coverage.runes").map(str::to_owned))
            .collect::<Result<_, _>>()?;
        Some((named, runes))
    };
    Ok(Request {
        font: text(&top["font"], "font")?.to_owned(),
        bold: if bold.is_null() {
            None
        } else {
            Some(text(bold, "bold")?.to_owned())
        },
        plan: text(&top["plan"], "plan")?.to_owned(),
        variation_sequences,
        coverage,
    })
}

/// A compiled font as read-back reads it.
pub struct Font<'a> {
    pub gsub: Option<Layout>,
    pub gsub_bytes: Option<&'a [u8]>,
    pub gpos: Option<Layout>,
    pub cmap: otf::CmapRead,
    pub advances: Vec<u16>,
    pub cff: Cff<'a>,
}

/// Reads the font at `data` into `glyphs`, whose order it sets.
fn read_font<'a>(data: &'a [u8], glyphs: &mut Glyphs) -> Result<Font<'a>, String> {
    let sfnt = otf::Sfnt::parse(data)?;
    let table = |tag: &[u8; 4]| sfnt.required(tag);
    let cff = Cff::parse(table(b"CFF ")?)?;
    *glyphs = Glyphs::new(cff.glyph_order().to_vec())?;
    let advances = otf::advances(table(b"hhea")?, table(b"maxp")?, table(b"hmtx")?)?;
    if advances.len() != glyphs.order_len() {
        return Err(format!(
            "its maxp counts {} glyphs where its CFF table holds {}",
            advances.len(),
            glyphs.order_len()
        ));
    }
    let gsub_bytes = sfnt.table(b"GSUB")?;
    let gsub = gsub_bytes
        .map(|bytes| otf::layout(Table::Gsub, bytes, glyphs))
        .transpose()?;
    let gpos = sfnt
        .table(b"GPOS")?
        .map(|bytes| otf::layout(Table::Gpos, bytes, glyphs))
        .transpose()?;
    let cmap = otf::cmap(table(b"cmap")?, glyphs)?;
    Ok(Font {
        gsub,
        gsub_bytes,
        gpos,
        cmap,
        advances,
        cff,
    })
}

fn read_file(path: &str) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|error| format!("{path}: {error}"))
}

/// Runs read-back over the request at `request_path` and returns the answer line.
pub fn run(request_path: &str) -> Result<String, String> {
    let request = parse_request(
        &std::fs::read_to_string(request_path)
            .map_err(|error| format!("{request_path}: {error}"))?,
    )?;
    let data = read_file(&request.font)?;
    let mut glyphs = Glyphs::default();
    let font =
        read_font(&data, &mut glyphs).map_err(|error| format!("{}: {error}", request.font))?;
    let mut sets = Sets::default();
    let plan_text = std::fs::read_to_string(&request.plan)
        .map_err(|error| format!("{}: {error}", request.plan))?;
    let plan = decode_plan(&plan_text, &mut glyphs, &mut sets)
        .map_err(|error| format!("{}: {error}", request.plan))?;
    let mut variation: Vec<(i64, Vec<(i64, Sym)>)> = Vec::new();
    for (selector, sequences) in &request.variation_sequences {
        let mut found = Vec::new();
        for (base, name) in sequences {
            found.push((
                *base,
                glyph(
                    &Value::String(name.clone()),
                    "a variation glyph",
                    &mut glyphs,
                )?,
            ));
        }
        variation.push((*selector, found));
    }
    let bold_data = request.bold.as_deref().map(read_file).transpose()?;
    let bold = match (&request.bold, &bold_data) {
        (Some(path), Some(data)) => {
            Some(Bold::read(data).map_err(|error| format!("{path}: {error}"))?)
        }
        _ => None,
    };
    let all = sets
        .intern((0..Sym::try_from(glyphs.order_len()).expect("fewer than 2^32 glyphs")).collect());
    let mut ctx = Ctx::new(glyphs, sets, all);
    let report = verify_font(
        &mut ctx,
        &request,
        &data,
        &font,
        &plan,
        &variation,
        bold.as_ref(),
    )
    .map_err(|error| format!("{}: {error}", request.font))?;
    let coverage = request.coverage.as_ref().and_then(|(named, runes)| {
        readback_bold::check_coverage(font.cff.glyph_order(), named, runes)
    });
    let mut out = String::new();
    out.push_str("{\"format\":");
    push_string(&mut out, ANSWER_FORMAT);
    out.push_str(",\"summary\":");
    push_string(&mut out, &format!("{}\n", indented(&report, 2)));
    out.push_str(",\"coverage\":");
    push_compact(&mut out, &coverage.map_or(Json::Null, Json::Str));
    out.push_str("}\n");
    Ok(out)
}

/// `readback.verify_font`: every check in Python's order, and the report.
fn verify_font(
    ctx: &mut Ctx,
    request: &Request,
    data: &[u8],
    font: &Font<'_>,
    plan: &Plan,
    variation: &[(i64, Vec<(i64, Sym)>)],
    bold: Option<&Bold>,
) -> Result<Json, String> {
    let mut checked: Vec<(String, Json)> = Vec::new();
    match (&font.gsub, font.gsub_bytes) {
        (Some(gsub), Some(bytes)) => verify_gsub(ctx, font, gsub, bytes, plan, &mut checked)?,
        _ => ctx.diverge("feature list: the font carries no GSUB table".to_owned()),
    }
    match &font.gpos {
        None => ctx.diverge("feature list: the font carries no GPOS table".to_owned()),
        Some(gpos) => {
            check_script_list(ctx, gpos, "GPOS");
            checked.push(("gpos_features".into(), Json::count(gpos.features.len())));
            checked.push((
                "gpos_lookups_flag_checked".into(),
                Json::count(check_lookup_flags(ctx, gpos, "GPOS")),
            ));
            let cursive = readback_gpos::check_cursive(ctx, gpos, plan)?;
            checked.push(("cursive_anchors".into(), cursive));
            let kern = readback_gpos::check_kern(ctx, gpos, plan)?;
            checked.push(("kern".into(), kern));
            if !plan.ss10_input.is_empty() {
                let copies: Vec<Sym> = plan.ss10_input.iter().map(|(_, copy)| *copy).collect();
                let anchorless = readback_gpos::check_anchorless_copies(ctx, gpos, &copies);
                checked.push(("anchorless_copies".into(), Json::count(anchorless)));
            }
            if !plan.cosmetic_lines.is_empty() {
                let count = readback_gpos::check_cosmetic_registrations(ctx, gpos, plan)?;
                checked.push(("cosmetic_registrations".into(), Json::count(count)));
            }
        }
    }
    let foreign = readback_gpos::check_foreign(ctx, font, plan)?;
    checked.push(("foreign_lookups".into(), foreign));
    let sequences = readback_gpos::check_variation_glyphs(ctx, font, plan, variation)?;
    checked.push(("variation_sequences".into(), sequences));
    if let Some(bold) = bold {
        let regular = Bold::read(data)?;
        checked.push((
            "bold".into(),
            readback_bold::verify_bold(ctx, &regular, bold)?,
        ));
    }
    let count = ctx.divergences.len();
    let mut reported: Vec<Json> = ctx
        .divergences
        .iter()
        .take(MAX_DIVERGENCES)
        .map(|line| Json::str(line))
        .collect();
    if count > MAX_DIVERGENCES {
        reported.push(Json::Str(format!(
            "\u{2026} and {} more",
            count - MAX_DIVERGENCES
        )));
    }
    Ok(Json::Object(vec![
        ("pass".into(), Json::Bool(count == 0)),
        ("font".into(), Json::str(&request.font)),
        ("checked".into(), Json::Object(checked)),
        ("divergences".into(), Json::List(reported)),
        ("divergence_count".into(), Json::count(count)),
    ]))
}

/// The GSUB half of `verify_font`.
fn verify_gsub(
    ctx: &mut Ctx,
    font: &Font<'_>,
    gsub: &Layout,
    bytes: &[u8],
    plan: &Plan,
    checked: &mut Vec<(String, Json)>,
) -> Result<(), String> {
    let mut budget = readback_settle::gsub_offset_budget(bytes)?;
    let subtable_headroom = budget.subtable_offset_headroom;
    let lookup_headroom = budget.lookuplist_offset_headroom;
    if subtable_headroom < SUBTABLE_OFFSET_HEADROOM_FLOOR {
        let tightest = budget
            .tightest_lookup_index
            .map_or_else(|| "None".to_owned(), |index| index.to_string());
        ctx.diverge(format!(
            "gsub budget: subtable offset headroom {} bytes in lookup {tightest}, under the {}-byte floor",
            thousands(subtable_headroom),
            thousands(SUBTABLE_OFFSET_HEADROOM_FLOOR)
        ));
    }
    if lookup_headroom < SUBTABLE_OFFSET_HEADROOM_FLOOR {
        ctx.diverge(format!(
            "gsub budget: lookup offset headroom {} bytes, under the {}-byte floor",
            thousands(lookup_headroom),
            thousands(SUBTABLE_OFFSET_HEADROOM_FLOOR)
        ));
    }
    checked.push(("gsub_budget".into(), Json::Null));
    let lookups = &gsub.lookups;
    check_script_list(ctx, gsub, "GSUB");
    checked.push(("gsub_features".into(), Json::count(gsub.features.len())));
    checked.push((
        "gsub_lookups_flag_checked".into(),
        Json::count(check_lookup_flags(ctx, gsub, "GSUB")),
    ));
    let boundary = check_boundary_glyphs(ctx, font, gsub)?;
    checked.push(("boundary_glyphs".into(), boundary));
    if let Some(indices) = check_feature_list(ctx, plan, gsub) {
        let stages = check_definition_order(ctx, plan, &indices);
        if !plan.ss10_input.is_empty() {
            let index = indices.get("ss10")[0];
            if stage_lookup(ctx, lookups, index, "ss10 input substitution").is_some() {
                let count = check_single_stage(
                    ctx,
                    "ss10 input substitution",
                    &lookups[usize::from(index)],
                    &plan.ss10_input,
                );
                checked.push(("ss10_substitutions".into(), Json::count(count)));
                let exempt: Vec<u16> = stages
                    .iter()
                    .filter(|(name, _)| name == "qs_namer_dot_word_start")
                    .map(|(_, index)| *index)
                    .collect();
                let isolation =
                    check_isolation(ctx, font, plan, gsub, usize::from(index), &exempt)?;
                checked.push(("isolation".into(), isolation));
            }
        }
        let mut marker_substitutions = 0;
        for (feature, lines) in &plan.marker_lines {
            let index = indices.get(feature)[0];
            let stage = format!("marker {feature}");
            if stage_lookup(ctx, lookups, index, &stage).is_some() {
                marker_substitutions +=
                    check_single_stage(ctx, &stage, &lookups[usize::from(index)], lines);
            }
        }
        checked.push((
            "marker_substitutions".into(),
            Json::count(marker_substitutions),
        ));
        if !plan.cosmetic_lines.is_empty() {
            let count = check_cosmetic(ctx, font, plan, gsub, &indices);
            checked.push(("cosmetic_substitutions".into(), Json::count(count)));
        }
        for (stage_name, stage_index) in &stages {
            if stage_lookup(ctx, lookups, *stage_index, stage_name).is_none() {
                continue;
            }
            let index = usize::from(*stage_index);
            let lookup = &lookups[index];
            match stage_name.as_str() {
                "qs_formation_guarded" => {
                    let rows = check_guarded_formation(ctx, plan, lookup, lookups)?;
                    checked.push(("guarded_rows".into(), Json::count(rows)));
                }
                "qs_formation" => {
                    let count = check_plain_formation(ctx, plan, lookup);
                    checked.push(("plain_ligatures".into(), Json::count(count)));
                }
                "qs_zwnj" => {
                    let count = check_zwnj_lock(ctx, plan, lookup, lookups)?;
                    checked.push(("zwnj_lock_members".into(), Json::count(count)));
                }
                "qs_settle" => {
                    let settled = readback_settle::check_settle(ctx, plan, index, gsub)?;
                    checked.extend(settled.checked(lookups, index));
                    let (bytes, subtable, lookup) = settled.largest_group(lookups, index);
                    budget.largest_group = Some((bytes, subtable, lookup));
                    if bytes > GROUP_RULE_BYTES_CEILING {
                        ctx.diverge(format!(
                            "gsub budget: subtable {} of settlement lookup {} holds {} bytes of format-2 rules, over the {}-byte ceiling",
                            subtable.map_or_else(|| "None".to_owned(), |at| at.to_string()),
                            lookup.map_or_else(|| "None".to_owned(), |at| at.to_string()),
                            thousands(bytes),
                            thousands(GROUP_RULE_BYTES_CEILING)
                        ));
                    }
                }
                "qs_namer_dot_word_start" => {
                    let rows = check_namer_dot(ctx, plan, lookup, lookups)?;
                    checked.push(("namer_rows".into(), Json::count(rows)));
                }
                _ => {}
            }
        }
    }
    let slot = checked
        .iter_mut()
        .find(|(key, _)| key == "gsub_budget")
        .expect("the budget's place");
    slot.1 = budget.json();
    Ok(())
}

/// `readback._check_script_list`.
fn check_script_list(ctx: &mut Ctx, table: &Layout, label: &str) {
    let tags: Vec<&str> = table
        .scripts
        .iter()
        .map(|script| script.tag.as_str())
        .collect();
    if tags != ["DFLT"] {
        ctx.diverge(format!(
            "script list ({label}): scripts are {}, expected exactly DFLT",
            repr_list(&tags)
        ));
        return;
    }
    let script = &table.scripts[0];
    let Some(default) = &script.default else {
        ctx.diverge(format!(
            "script list ({label}): DFLT carries no DefaultLangSys"
        ));
        return;
    };
    if script.lang_sys_count != 0 {
        ctx.diverge(format!(
            "script list ({label}): DFLT carries {} language systems, expected none",
            script.lang_sys_count
        ));
    }
    if default.required != NO_REQUIRED_FEATURE {
        ctx.diverge(format!(
            "script list ({label}): ReqFeatureIndex is {}, expected 0xFFFF",
            default.required
        ));
    }
    let mut registered = default.features.clone();
    registered.sort_unstable();
    registered.dedup();
    let listed: Vec<u16> = (0..table.features.len())
        .map(|index| u16::try_from(index).expect("a feature count fits u16"))
        .collect();
    if registered != listed {
        ctx.diverge(format!(
            "script list ({label}): DefaultLangSys registers features {}, but the feature list holds {}",
            int_list(&registered),
            int_list(&listed)
        ));
    }
}

/// `readback._check_lookup_flags`.
fn check_lookup_flags(ctx: &mut Ctx, table: &Layout, label: &str) -> usize {
    for (index, lookup) in table.lookups.iter().enumerate() {
        if lookup.flag != 0 {
            ctx.diverge(format!(
                "lookupFlag: {label} lookup {index} carries LookupFlag {}, expected 0",
                lookup.flag
            ));
        }
        if let Some(set) = lookup.mark_filtering_set
            && set != 0
        {
            ctx.diverge(format!(
                "lookupFlag: {label} lookup {index} carries MarkFilteringSet {set}, expected none"
            ));
        }
    }
    table.lookups.len()
}

/// The lookup at `index`, if the list holds it.
pub fn lookup_at(lookups: &[Lookup], index: i64) -> Option<&Lookup> {
    usize::try_from(index).ok().and_then(|at| lookups.get(at))
}

/// `readback._stage_lookup`.
fn stage_lookup<'l>(
    ctx: &mut Ctx,
    lookups: &'l [Lookup],
    index: u16,
    stage: &str,
) -> Option<&'l Lookup> {
    let found = lookups.get(usize::from(index));
    if found.is_none() {
        ctx.diverge(format!(
            "{stage}: registered as lookup {index}, which the lookup list does not hold"
        ));
    }
    found
}

/// `readback._single_mapping`: the lookup's single substitutions, later subtables overriding earlier ones, or none unless every subtable is one.
pub fn single_mapping(lookup: &Lookup) -> Option<Vec<(Sym, Sym)>> {
    if lookup.subtables.is_empty() {
        return None;
    }
    let mut mapping: Vec<(Sym, Sym)> = Vec::new();
    for subtable in &lookup.subtables {
        let Subtable::SingleSubst(pairs) = subtable else {
            return None;
        };
        mapping.extend(pairs);
    }
    Some(keep_last(mapping))
}

/// `readback._ligature_map`: the lookup's ligatures keyed by their whole sequence, later ones overriding earlier ones, or none unless every subtable is a ligature substitution.
fn ligature_map(lookup: &Lookup) -> Option<HashMap<Vec<Sym>, Sym>> {
    if lookup.subtables.is_empty() {
        return None;
    }
    let mut formed: HashMap<Vec<Sym>, Sym> = HashMap::default();
    for subtable in &lookup.subtables {
        let Subtable::LigatureSubst(sets) = subtable else {
            return None;
        };
        for (first, ligatures) in sets {
            for ligature in ligatures {
                let mut sequence = vec![*first];
                sequence.extend(&ligature.components);
                formed.insert(sequence, ligature.glyph);
            }
        }
    }
    Some(formed)
}

/// The ClassDef's classes as glyph sets, with class 0 the glyphs of `all` it does not class when `complete` (`readback._class_sets`) and left out otherwise (`pack_gsub._class_sets`).
pub fn class_sets(ctx: &mut Ctx, def: &otf::ClassDef, all: Option<SetId>) -> HashMap<u16, SetId> {
    let mut by_class: HashMap<u16, Vec<Sym>> = HashMap::default();
    for (glyph, class) in &def.0 {
        by_class.entry(*class).or_default().push(*glyph);
    }
    let mut found: HashMap<u16, SetId> = by_class
        .into_iter()
        .map(|(class, glyphs)| (class, ctx.sets.intern(glyphs)))
        .collect();
    if let Some(all) = all {
        let mut classed: Vec<Sym> = def.0.iter().map(|(glyph, _)| *glyph).collect();
        classed.sort_unstable();
        let rest = difference(ctx.sets.get(all), &classed);
        let zero = found
            .get(&0)
            .map(|set| ctx.sets.get(*set).to_vec())
            .unwrap_or_default();
        let mut merged = rest;
        merged.extend(zero);
        let zero = ctx.sets.intern(merged);
        found.insert(0, zero);
    }
    found
}

/// `readback._chain_rows`: every chained-context rule of the lookup, from any of the three formats, a format-2 class 0 resolved to the glyphs its ClassDef does not class, and the problems of the subtables that are none. A subtable fontTools would fail to read as one is an error.
pub fn chain_rows(ctx: &mut Ctx, lookup: &Lookup) -> Result<(Vec<ChainRow>, Vec<String>), String> {
    let mut rows: Vec<ChainRow> = Vec::new();
    let mut problems: Vec<String> = Vec::new();
    for (index, subtable) in lookup.subtables.iter().enumerate() {
        let Some(chain) = subtable.chain() else {
            match subtable.format() {
                None => problems.push(format!(
                    "subtable {index} is {} format None, which no stage emits",
                    subtable.kind()
                )),
                Some(1) if !matches!(subtable, Subtable::MarkPos { .. }) => {}
                Some(format) => {
                    return Err(format!(
                        "read-back reads subtable {index}, a {} of format {format}, as a chained-context subtable, which fontTools cannot",
                        subtable.kind()
                    ));
                }
            }
            continue;
        };
        match chain {
            otf::Chain::Coverages {
                backtrack,
                input,
                lookahead,
                records,
            } => {
                let mut intern = |slots: &[Vec<Sym>]| -> Vec<SetId> {
                    slots
                        .iter()
                        .map(|slot| ctx.sets.intern(slot.clone()))
                        .collect()
                };
                rows.push(ChainRow {
                    backtrack: intern(backtrack),
                    input: intern(input),
                    lookahead: intern(lookahead),
                    records: records.clone(),
                });
            }
            otf::Chain::Glyphs { coverage, sets } => {
                for (position, set) in sets.iter().enumerate() {
                    let Some(rules) = set else { continue };
                    let lead = ctx.singleton(coverage[position]);
                    for rule in rules {
                        let mut singles = |glyphs: &[Sym]| -> Vec<SetId> {
                            glyphs.iter().map(|glyph| ctx.singleton(*glyph)).collect()
                        };
                        let backtrack = singles(&rule.backtrack);
                        let mut input = vec![lead];
                        input.extend(singles(&rule.input));
                        let lookahead = singles(&rule.lookahead);
                        rows.push(ChainRow {
                            backtrack,
                            input,
                            lookahead,
                            records: rule.records.clone(),
                        });
                    }
                }
            }
            otf::Chain::Classes {
                coverage,
                backtrack,
                input,
                lookahead,
                sets,
            } => {
                let all = Some(ctx.all);
                let covered = ctx.sets.intern(coverage.clone());
                let backtrack_sets = class_sets(ctx, backtrack, all);
                let input_sets = class_sets(ctx, input, all);
                let lookahead_sets = class_sets(ctx, lookahead, all);
                let empty = ctx.sets.intern(Vec::new());
                let class =
                    |sets: &HashMap<u16, SetId>, class: &u16| *sets.get(class).unwrap_or(&empty);
                for (input_class, set) in sets.iter().enumerate() {
                    let Some(rules) = set else { continue };
                    let class_glyphs = input_sets
                        .get(&u16::try_from(input_class).expect("a class count fits u16"))
                        .map_or_else(Vec::new, |set| ctx.sets.get(*set).to_vec());
                    let lead = ctx
                        .sets
                        .intern(intersect(&class_glyphs, ctx.sets.get(covered)));
                    for rule in rules {
                        let mut slots = vec![lead];
                        slots.extend(rule.input.iter().map(|klass| class(&input_sets, klass)));
                        rows.push(ChainRow {
                            backtrack: rule
                                .backtrack
                                .iter()
                                .map(|klass| class(&backtrack_sets, klass))
                                .collect(),
                            input: slots,
                            lookahead: rule
                                .lookahead
                                .iter()
                                .map(|klass| class(&lookahead_sets, klass))
                                .collect(),
                            records: rule.records.clone(),
                        });
                    }
                }
            }
        }
    }
    Ok((rows, problems))
}

/// `readback._check_boundary_glyphs`.
fn check_boundary_glyphs(ctx: &mut Ctx, font: &Font<'_>, gsub: &Layout) -> Result<Json, String> {
    let stage = "boundary glyphs";
    let boundary: Vec<Sym> = ctx.sorted(BOUNDARY_GLYPHS.iter().filter_map(|name| ctx.find(name)));
    let mut positions: usize = 0;
    for (index, lookup) in gsub.lookups.iter().enumerate() {
        if matches!(lookup.subtables.first(), Some(Subtable::ChainSubst(_))) {
            let (rows, problems) = chain_rows(ctx, lookup)?;
            for problem in problems {
                ctx.diverge(format!("{stage}: lookup {index} {problem}"));
            }
            for (row_index, row) in rows.iter().enumerate() {
                for (sequence, _) in &row.records {
                    positions += 1;
                    let sequence = usize::from(*sequence);
                    if sequence >= row.input.len() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} row {row_index} substitutes sequence index {sequence} past its {} input slots",
                            row.input.len()
                        ));
                        continue;
                    }
                    let slot = row.input[sequence];
                    let hit: Vec<Sym> = boundary
                        .iter()
                        .copied()
                        .filter(|glyph| ctx.sets.contains(slot, *glyph))
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} row {row_index} substitutes input slot {sequence}, whose class admits {}",
                            ctx.sorted_names(hit, usize::MAX)
                        ));
                    }
                }
            }
            continue;
        }
        for (position, subtable) in lookup.subtables.iter().enumerate() {
            match subtable {
                Subtable::SingleSubst(mapping) => {
                    positions += mapping.len();
                    let hit = mapping
                        .iter()
                        .map(|(from, _)| *from)
                        .filter(|glyph| boundary.contains(glyph));
                    let hit = ctx.sorted(hit);
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes {} itself",
                            ctx.names(&hit)
                        ));
                    }
                }
                Subtable::LigatureSubst(sets) => {
                    for (first, ligatures) in sets {
                        for ligature in ligatures {
                            positions += 1;
                            let mut sequence = vec![*first];
                            sequence.extend(&ligature.components);
                            let hit = ctx.sorted(
                                sequence
                                    .iter()
                                    .copied()
                                    .filter(|glyph| boundary.contains(glyph)),
                            );
                            if !hit.is_empty() {
                                let joined: Vec<&str> =
                                    sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} forms {}, whose input admits {}",
                                    joined.join(" "),
                                    ctx.names(&hit)
                                ));
                            }
                        }
                    }
                }
                other => ctx.diverge(format!(
                    "{stage}: lookup {index} subtable {position} is {}, which no stage emits",
                    other.kind()
                )),
            }
        }
    }
    let mut members = vec![("substituted_positions".to_owned(), Json::count(positions))];
    for name in BOUNDARY_GLYPHS {
        let glyph = ctx
            .find(name)
            .filter(|glyph| (*glyph as usize) < ctx.glyphs.order_len());
        let Some(glyph) = glyph else {
            ctx.diverge(format!("{stage}: the font carries no {name}"));
            members.push((name.to_owned(), Json::Null));
            continue;
        };
        let advance = i64::from(font.advances[glyph as usize]);
        let bounds = readback_bold::bounds(&font.cff, glyph as usize)?;
        members.push((
            name.to_owned(),
            Json::Object(vec![
                ("advance".into(), Json::Int(advance)),
                ("inked".into(), Json::Bool(bounds.is_some())),
            ]),
        ));
        if name == ZWNJ_GLYPH && advance != 0 {
            ctx.diverge(format!(
                "{stage}: {name} carries an advance of {advance}, expected 0"
            ));
        }
        if let Some((x_min, y_min, x_max, y_max)) = bounds {
            ctx.diverge(format!(
                "{stage}: {name} draws ink over ({x_min}, {y_min}, {x_max}, {y_max}), expected an empty outline"
            ));
        }
    }
    Ok(Json::Object(members))
}

/// `readback._check_isolation`, the GSUB half of the overlay's isolation.
fn check_isolation(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    gsub: &Layout,
    ss10_input: usize,
    exempt: &[u16],
) -> Result<Json, String> {
    let stage = "isolation";
    let mut boundary: Vec<Sym> = BOUNDARY_GLYPHS
        .iter()
        .filter_map(|name| ctx.find(name))
        .collect();
    if let Some((dot, _, _)) = plan.namer_dot_stage {
        boundary.push(dot);
    }
    let cmap: Vec<Sym> = font.cmap.best.clone().unwrap_or_default();
    let mut letters: Vec<Sym> = cmap
        .iter()
        .copied()
        .filter(|glyph| plan.named_glyphs.contains(glyph) && !boundary.contains(glyph))
        .collect();
    letters.sort_unstable();
    letters.dedup();
    let Some(mapping) = single_mapping(&gsub.lookups[ss10_input]) else {
        ctx.diverge(format!(
            "{stage}: the ss10 input substitution holds no single substitutions"
        ));
        return Ok(Json::Object(vec![
            ("cmap_letters".into(), Json::count(letters.len())),
            ("copies".into(), Json::count(0)),
            ("positions_checked".into(), Json::count(0)),
        ]));
    };
    let mut sources: Vec<Sym> = mapping.iter().map(|(from, _)| *from).collect();
    sources.sort_unstable();
    sources.dedup();
    let uncovered = ctx.sorted(difference(&letters, &sources));
    if !uncovered.is_empty() {
        ctx.diverge(format!(
            "{stage}: {} letter cmap glyphs stay in the join pipeline under ss10: {}",
            uncovered.len(),
            ctx.names(&uncovered[..uncovered.len().min(5)])
        ));
    }
    let stray = difference(&sources, &letters);
    if !stray.is_empty() {
        ctx.diverge(format!(
            "{stage}: the ss10 input substitution replaces {}, which no codepoint reaches",
            ctx.sorted_names(stray, 5)
        ));
    }
    let copies = ctx.sets.intern(mapping.iter().map(|(_, to)| *to).collect());
    let mut mapped = cmap.clone();
    mapped.sort_unstable();
    mapped.dedup();
    let encoded = intersect(ctx.sets.get(copies), &mapped);
    if !encoded.is_empty() {
        ctx.diverge(format!(
            "{stage}: copies {} carry cmap entries of their own",
            ctx.sorted_names(encoded, 5)
        ));
    }
    let mut positions = 0usize;
    for (index, lookup) in gsub.lookups.iter().enumerate() {
        if index == ss10_input || exempt.iter().any(|exempt| usize::from(*exempt) == index) {
            continue;
        }
        for subtable in &lookup.subtables {
            match subtable {
                Subtable::SingleSubst(pairs) => {
                    positions += pairs.len();
                    let touched: Vec<Sym> =
                        pairs.iter().flat_map(|(from, to)| [*from, *to]).collect();
                    let hit: Vec<Sym> = touched
                        .into_iter()
                        .filter(|glyph| ctx.sets.contains(copies, *glyph))
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: lookup {index} substitutes a copy ({})",
                            ctx.sorted_names(hit, 5)
                        ));
                    }
                }
                Subtable::LigatureSubst(sets) => {
                    for (first, ligatures) in sets {
                        for ligature in ligatures {
                            positions += 1;
                            let mut touched = vec![*first];
                            touched.extend(&ligature.components);
                            let sequence: Vec<&str> =
                                touched.iter().map(|glyph| ctx.name(*glyph)).collect();
                            let sequence = sequence.join(" ");
                            touched.push(ligature.glyph);
                            let hit: Vec<Sym> = touched
                                .into_iter()
                                .filter(|glyph| ctx.sets.contains(copies, *glyph))
                                .collect();
                            if !hit.is_empty() {
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} forms {sequence} -> {}, which names a copy ({})",
                                    ctx.name(ligature.glyph),
                                    ctx.sorted_names(hit, 5)
                                ));
                            }
                        }
                    }
                }
                Subtable::ChainSubst(_) => {
                    let (rows, problems) = chain_rows(ctx, lookup)?;
                    for problem in problems {
                        ctx.diverge(format!("{stage}: lookup {index} {problem}"));
                    }
                    for (row_index, row) in rows.iter().enumerate() {
                        for (slot_index, slot) in row.input.iter().enumerate() {
                            positions += 1;
                            let hit = intersect(ctx.sets.get(*slot), ctx.sets.get(copies));
                            if !hit.is_empty() {
                                ctx.diverge(format!(
                                    "{stage}: lookup {index} row {row_index} input slot {slot_index} admits a copy ({})",
                                    ctx.sorted_names(hit, 5)
                                ));
                            }
                        }
                    }
                    break;
                }
                _ => {}
            }
        }
    }
    Ok(Json::Object(vec![
        ("cmap_letters".into(), Json::count(letters.len())),
        ("copies".into(), Json::count(ctx.sets.len(copies))),
        ("positions_checked".into(), Json::count(positions)),
    ]))
}

/// Each feature tag's lookup indices, records of one tag joined in record order (`readback._feature_indices`).
pub struct Indices(Vec<(String, Vec<u16>)>);

impl Indices {
    pub fn of(table: &Layout) -> Self {
        let mut found: Vec<(String, Vec<u16>)> = Vec::new();
        for feature in &table.features {
            match found.iter_mut().find(|(tag, _)| *tag == feature.tag) {
                Some((_, lookups)) => lookups.extend(&feature.lookups),
                None => found.push((feature.tag.clone(), feature.lookups.clone())),
            }
        }
        Self(found)
    }

    /// The lookups `tag` registers, empty when no record has the tag.
    pub fn get(&self, tag: &str) -> &[u16] {
        self.0
            .iter()
            .find(|(held, _)| held == tag)
            .map_or(&[], |(_, lookups)| lookups.as_slice())
    }

    pub fn has(&self, tag: &str) -> bool {
        self.0.iter().any(|(held, _)| held == tag)
    }

    pub fn iter(&self) -> impl Iterator<Item = &(String, Vec<u16>)> {
        self.0.iter()
    }
}

/// `readback._plan_gsub_tags`.
pub fn plan_gsub_tags(plan: &Plan) -> Vec<String> {
    let mut tags = vec!["calt".to_owned()];
    tags.extend(plan.marker_lines.iter().map(|(feature, _)| feature.clone()));
    tags.extend(
        plan.cosmetic_lines
            .iter()
            .map(|(feature, _)| feature.clone()),
    );
    if !plan.ss10_input.is_empty() {
        tags.push("ss10".to_owned());
    }
    tags.sort();
    tags
}

/// `readback._check_feature_list`.
fn check_feature_list(ctx: &mut Ctx, plan: &Plan, gsub: &Layout) -> Option<Indices> {
    let tags: Vec<&str> = gsub
        .features
        .iter()
        .map(|feature| feature.tag.as_str())
        .collect();
    let expected = plan_gsub_tags(plan);
    let mut planned: Vec<&str> = tags
        .iter()
        .copied()
        .filter(|tag| !FOREIGN_GSUB_FEATURES.contains(tag))
        .collect();
    planned.sort_unstable();
    let mut sorted_tags = tags.clone();
    sorted_tags.sort_unstable();
    if planned != expected {
        ctx.diverge(format!(
            "feature list: GSUB registers {}, expected {} and any of {}",
            repr_list(&sorted_tags),
            repr_list(&expected),
            repr_list(&FOREIGN_GSUB_FEATURES)
        ));
        return None;
    }
    if tags != sorted_tags {
        ctx.diverge(format!(
            "feature list: GSUB feature records are ordered {}, expected them sorted",
            repr_list(&tags)
        ));
    }
    let indices = Indices::of(gsub);
    let calt = indices.get("calt");
    if calt.len() != plan.calt_stages.len() {
        ctx.diverge(format!(
            "calt registration: calt carries {} lookups {}, expected {} for stages {}",
            calt.len(),
            int_list(calt),
            plan.calt_stages.len(),
            repr_list(&plan.calt_stages)
        ));
        return None;
    }
    for tag in &expected {
        if tag != "calt" && indices.get(tag).len() != 1 {
            ctx.diverge(format!(
                "feature list: {tag} carries lookups {}, expected exactly one",
                int_list(indices.get(tag))
            ));
            return None;
        }
    }
    Some(indices)
}

/// `readback._check_definition_order`: each calt stage's lookup index, in the plan's order with a stage named twice kept at its first place with its last index, as `dict(zip(…))` keeps it.
fn check_definition_order(ctx: &mut Ctx, plan: &Plan, indices: &Indices) -> Vec<(String, u16)> {
    let stages: Vec<(String, u16)> = keep_last(
        plan.calt_stages
            .iter()
            .cloned()
            .zip(indices.get("calt").iter().copied()),
    );
    let stage_index = |name: &str| {
        stages
            .iter()
            .find(|(held, _)| held == name)
            .map(|(_, index)| *index)
    };
    let mut chain: Vec<(String, u16)> = Vec::new();
    if !plan.ss10_input.is_empty() {
        chain.push(("qs_ss10_isolated_input".into(), indices.get("ss10")[0]));
    }
    for name in &plan.calt_stages {
        if name == "qs_zwnj" {
            for (feature, _) in &plan.marker_lines {
                chain.push((format!("qs_{feature}_marker"), indices.get(feature)[0]));
            }
        }
        chain.push((
            name.clone(),
            stage_index(name).expect("every stage is kept"),
        ));
    }
    for (feature, _) in &plan.cosmetic_lines {
        chain.push((format!("qs_{feature}_cosmetic"), indices.get(feature)[0]));
    }
    for pair in chain.windows(2) {
        let ((earlier, earlier_index), (later, later_index)) = (&pair[0], &pair[1]);
        if earlier_index >= later_index {
            ctx.diverge(format!(
                "lookup order: {earlier} is lookup {earlier_index} but {later} is lookup {later_index}, so the stages do not run in definition order"
            ));
        }
    }
    stages
}

/// `readback._check_single_stage`.
fn check_single_stage(
    ctx: &mut Ctx,
    stage: &str,
    lookup: &Lookup,
    expected: &[(Sym, Sym)],
) -> usize {
    let Some(mapping) = single_mapping(lookup) else {
        ctx.diverge(format!("{stage}: the lookup holds no single substitutions"));
        return 0;
    };
    let have: HashMap<Sym, Sym> = mapping.iter().copied().collect();
    let want: HashMap<Sym, Sym> = expected.iter().copied().collect();
    if have != want {
        let missing = ctx.sorted(
            want.keys()
                .copied()
                .filter(|glyph| !have.contains_key(glyph)),
        );
        let extra = ctx.sorted(
            have.keys()
                .copied()
                .filter(|glyph| !want.contains_key(glyph)),
        );
        let mut wrong: Vec<String> = have
            .iter()
            .filter(|(glyph, target)| want.get(glyph).is_some_and(|wanted| wanted != *target))
            .map(|(glyph, target)| {
                format!(
                    "{} -> {} (expected {})",
                    ctx.name(*glyph),
                    ctx.name(*target),
                    ctx.name(want[glyph])
                )
            })
            .collect();
        wrong.sort();
        ctx.diverge(format!(
            "{stage}: {} substitutions, expected {}; missing {}, unplanned {}, retargeted {}",
            have.len(),
            want.len(),
            ctx.names(&missing[..missing.len().min(5)]),
            ctx.names(&extra[..extra.len().min(5)]),
            repr_list(&wrong[..wrong.len().min(5)])
        ));
    }
    have.len()
}

/// A formation row as `_compare_rows` compares them: the sequence, the lookahead slots and the ligature.
type Row = (Vec<Sym>, Vec<SetId>, Option<Sym>);

fn row_text(ctx: &Ctx, row: &Row) -> String {
    let sequence: Vec<&str> = row.0.iter().map(|glyph| ctx.name(*glyph)).collect();
    format!(
        "{} before {} -> {}",
        sequence.join(" "),
        ctx.slots_text(&row.1),
        row.2.map_or("None", |glyph| ctx.name(glyph))
    )
}

/// `readback._compare_rows`: the two row lists compared per lead glyph.
fn compare_rows(ctx: &mut Ctx, stage: &str, expected: &[Row], got: &[Row]) {
    let mut by_lead: HashMap<Sym, (Vec<&Row>, Vec<&Row>)> = HashMap::default();
    for row in expected {
        by_lead.entry(row.0[0]).or_default().0.push(row);
    }
    for row in got {
        by_lead.entry(row.0[0]).or_default().1.push(row);
    }
    for lead in ctx.sorted(by_lead.keys().copied()) {
        let (want, have) = &by_lead[&lead];
        if want.len() != have.len() {
            ctx.diverge(format!(
                "{stage}: {} carries {} rows, expected {}",
                ctx.name(lead),
                have.len(),
                want.len()
            ));
            continue;
        }
        for (index, (one, other)) in want.iter().zip(have).enumerate() {
            if one != other {
                ctx.diverge(format!(
                    "{stage}: {} row {index} is {}, expected {}",
                    ctx.name(lead),
                    row_text(ctx, other),
                    row_text(ctx, one)
                ));
            }
        }
    }
}

/// `readback._check_guarded_formation`.
fn check_guarded_formation(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "formation guarded";
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    let mut got: Vec<Row> = Vec::new();
    for (index, row) in rows.iter().enumerate() {
        if !row.backtrack.is_empty() {
            ctx.diverge(format!(
                "{stage}: row {index} carries a backtrack slot, which no formation row emits"
            ));
            continue;
        }
        let sequence: Vec<Sym> = row
            .input
            .iter()
            .filter(|slot| ctx.sets.len(**slot) == 1)
            .map(|slot| ctx.sets.get(*slot)[0])
            .collect();
        if sequence.is_empty() || sequence.len() != row.input.len() {
            ctx.diverge(format!(
                "{stage}: row {index} has a non-singleton input slot {}",
                ctx.slots_text(&row.input)
            ));
            continue;
        }
        let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
        let joined = names.join(" ");
        let mut ligature = None;
        if !row.records.is_empty() {
            if row.records.len() != 1 || row.records[0].0 != 0 {
                ctx.diverge(format!(
                    "{stage}: row {index} ({joined}) carries substitutions {}, expected one at sequence index 0",
                    records_repr(&row.records)
                ));
                continue;
            }
            let target = row.records[0].1;
            let formed = lookup_at(lookups, i64::from(target)).and_then(ligature_map);
            match formed.as_ref().and_then(|formed| formed.get(&sequence)) {
                Some(glyph) => ligature = Some(*glyph),
                None => {
                    ctx.diverge(format!(
                        "{stage}: row {index} ({joined}) resolves through lookup {target}, which forms no ligature for that sequence"
                    ));
                    continue;
                }
            }
        }
        got.push((sequence, row.lookahead.clone(), ligature));
    }
    let expected: Vec<Row> = plan
        .formation_guarded_rows
        .iter()
        .map(|row| (row.sequence.clone(), row.lookahead.clone(), row.ligature))
        .collect();
    compare_rows(ctx, stage, &expected, &got);
    Ok(got.len())
}

/// `readback._check_plain_formation`.
fn check_plain_formation(ctx: &mut Ctx, plan: &Plan, lookup: &Lookup) -> usize {
    let stage = "formation plain";
    let Some(formed) = ligature_map(lookup) else {
        ctx.diverge(format!(
            "{stage}: the lookup holds no ligature substitutions"
        ));
        return 0;
    };
    let mut expected: HashMap<Vec<Sym>, Sym> = HashMap::default();
    for (sequence, name) in &plan.formation_plain {
        if expected.contains_key(sequence) {
            let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
            ctx.diverge(format!("{stage}: the plan forms {} twice", names.join(" ")));
        }
        expected.insert(sequence.clone(), *name);
    }
    if formed != expected {
        let joined = |sequence: &Vec<Sym>| -> String {
            let names: Vec<&str> = sequence.iter().map(|glyph| ctx.name(*glyph)).collect();
            names.join(" ")
        };
        let mut missing: Vec<String> = expected
            .keys()
            .filter(|sequence| !formed.contains_key(*sequence))
            .map(joined)
            .collect();
        missing.sort();
        let mut extra: Vec<String> = formed
            .keys()
            .filter(|sequence| !expected.contains_key(*sequence))
            .map(joined)
            .collect();
        extra.sort();
        let mut wrong: Vec<String> = formed
            .iter()
            .filter(|(sequence, glyph)| {
                expected
                    .get(*sequence)
                    .is_some_and(|wanted| wanted != *glyph)
            })
            .map(|(sequence, glyph)| {
                format!(
                    "{} -> {} (expected {})",
                    joined(sequence),
                    ctx.name(*glyph),
                    ctx.name(expected[sequence])
                )
            })
            .collect();
        wrong.sort();
        ctx.diverge(format!(
            "{stage}: {} ligatures, expected {}; missing {}, unplanned {}, retargeted {}",
            formed.len(),
            expected.len(),
            repr_list(&missing[..missing.len().min(5)]),
            repr_list(&extra[..extra.len().min(5)]),
            repr_list(&wrong[..wrong.len().min(5)])
        ));
    }
    formed.len()
}

/// `readback._check_zwnj_lock`.
fn check_zwnj_lock(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "zwnj lock";
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    if rows.len() != 1 {
        ctx.diverge(format!(
            "{stage}: {} rows, expected exactly one",
            rows.len()
        ));
        return Ok(0);
    }
    let row = &rows[0];
    let expected_input = ctx
        .sets
        .intern(plan.locked_glyphs.iter().map(|(_, raw)| *raw).collect());
    let zwnj_slot = ctx.singleton(ctx.zwnj);
    if row.backtrack != [zwnj_slot] {
        ctx.diverge(format!(
            "{stage}: backtrack is {}, expected [{{uni200C}}]",
            ctx.slots_text(&row.backtrack)
        ));
    }
    if !row.lookahead.is_empty() {
        ctx.diverge(format!(
            "{stage}: lookahead is {}, expected none",
            ctx.slots_text(&row.lookahead)
        ));
    }
    if row.input.len() != 1 || row.input[0] != expected_input {
        let held = if row.input.len() == 1 {
            ctx.sorted_names(ctx.sets.get(row.input[0]).to_vec(), usize::MAX)
        } else {
            ctx.slots_text(&row.input)
        };
        ctx.diverge(format!(
            "{stage}: the input class holds {held}, expected the {} lock inputs",
            ctx.sets.len(expected_input)
        ));
        return Ok(0);
    }
    if row.records.len() != 1 || row.records[0].0 != 0 {
        ctx.diverge(format!(
            "{stage}: substitutions are {}, expected one at sequence index 0",
            records_repr(&row.records)
        ));
        return Ok(0);
    }
    let Some(inner) = lookup_at(lookups, i64::from(row.records[0].1)) else {
        ctx.diverge(format!(
            "{stage}: substitution names lookup {}, which does not exist",
            row.records[0].1
        ));
        return Ok(0);
    };
    let expected_mapping = keep_last(
        plan.locked_glyphs
            .iter()
            .map(|(locked, raw)| (*raw, *locked)),
    );
    Ok(check_single_stage(ctx, stage, inner, &expected_mapping))
}

/// `model.cosmetic_copy_name`.
fn cosmetic_copy_name(glyph: &str, feature: &str) -> String {
    format!("{glyph}.{feature}")
}

/// `readback._check_cosmetic`.
fn check_cosmetic(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    gsub: &Layout,
    indices: &Indices,
) -> usize {
    let stage = "cosmetic";
    let others: Vec<u16> = indices
        .iter()
        .filter(|(tag, _)| {
            !plan
                .cosmetic_lines
                .iter()
                .any(|(feature, _)| feature == tag)
        })
        .flat_map(|(_, listed)| listed.iter().copied())
        .collect();
    let latest = others.iter().max().copied();
    let mut count = 0;
    for (feature, pairs) in &plan.cosmetic_lines {
        let index = indices.get(feature)[0];
        if let Some(latest) = latest
            && index <= latest
        {
            ctx.diverge(format!(
                "{stage}: {feature}'s lookup {index} runs before lookup {latest} of another feature, so a later lookup could read its copies"
            ));
        }
        let label = format!("cosmetic {feature}");
        if stage_lookup(ctx, &gsub.lookups, index, &label).is_none() {
            continue;
        }
        count += check_single_stage(ctx, &label, &gsub.lookups[usize::from(index)], pairs);
        let mut sorted: Vec<(Sym, Sym)> = pairs.clone();
        sorted.sort_by_key(|(source, _)| ctx.ranks[*source as usize]);
        for (source, copy) in sorted {
            let wanted = cosmetic_copy_name(ctx.name(source), feature);
            if ctx.name(copy) != wanted {
                ctx.diverge(format!(
                    "{stage}: {} is redrawn as {}, not {wanted}",
                    ctx.name(source),
                    ctx.name(copy)
                ));
            }
            let order = ctx.glyphs.order_len();
            if source as usize >= order || copy as usize >= order {
                ctx.diverge(format!(
                    "{stage}: {} or {} is missing from hmtx",
                    ctx.name(source),
                    ctx.name(copy)
                ));
            } else {
                let (source_advance, copy_advance) =
                    (font.advances[source as usize], font.advances[copy as usize]);
                if source_advance != copy_advance {
                    ctx.diverge(format!(
                        "{stage}: {} advances {copy_advance} but {} advances {source_advance}, so the set would move the letters after it",
                        ctx.name(copy),
                        ctx.name(source)
                    ));
                }
            }
        }
    }
    count
}

/// `readback._check_namer_dot`.
fn check_namer_dot(
    ctx: &mut Ctx,
    plan: &Plan,
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<usize, String> {
    let stage = "namer dot";
    let Some((dot, _lowered, followers)) = plan.namer_dot_stage else {
        return Err(
            "the plan's calt stages name qs_namer_dot_word_start, but it has no namer dot stage"
                .to_owned(),
        );
    };
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    let midword = plan.has_midword(ctx);
    let expected_rows = if midword { 4 } else { 2 };
    if rows.len() != expected_rows {
        ctx.diverge(format!(
            "{stage}: {} rows, expected the guard row, {}and the lowering row",
            rows.len(),
            if midword {
                "the lowering row after a ZWNJ, the mid-word row, "
            } else {
                ""
            }
        ));
        return Ok(rows.len());
    }
    let dot_slot = ctx.singleton(dot);
    let zwnj_slot = ctx.singleton(ctx.zwnj);
    let guard = &rows[0];
    if guard.input != [dot_slot] || guard.lookahead != [zwnj_slot] || !guard.records.is_empty() {
        ctx.diverge(format!(
            "{stage}: the guard row is {} before {} with substitutions {}, expected [{{{}}}] before [{{uni200C}}] with none",
            ctx.slots_text(&guard.input),
            ctx.slots_text(&guard.lookahead),
            records_repr(&guard.records),
            ctx.name(dot)
        ));
    }
    if midword {
        let (after_zwnj, row) = (&rows[1], &rows[2]);
        check_namer_lowering_row(
            ctx,
            stage,
            "the lowering row after a ZWNJ",
            after_zwnj,
            &[zwnj_slot],
            plan,
            lookups,
        );
        let midword = plan.namer_midword.expect("a mid-word class");
        if row.backtrack != [midword]
            || row.input != [dot_slot]
            || row.lookahead != [followers]
            || !row.records.is_empty()
        {
            ctx.diverge(format!(
                "{stage}: the mid-word row is {} backtrack glyphs and {} before a {}-glyph class with substitutions {}, expected the plan's {} mid-word glyphs and [{{{}}}] before the plan's {} followers with none",
                row.backtrack.first().map_or(0, |slot| ctx.sets.len(*slot)),
                ctx.slots_text(&row.input),
                row.lookahead.first().map_or(0, |slot| ctx.sets.len(*slot)),
                records_repr(&row.records),
                ctx.sets.len(midword),
                ctx.name(dot),
                ctx.sets.len(followers)
            ));
        }
    }
    let lower = &rows[rows.len() - 1];
    check_namer_lowering_row(ctx, stage, "the lowering row", lower, &[], plan, lookups);
    Ok(rows.len())
}

/// `readback._check_namer_lowering_row`.
fn check_namer_lowering_row(
    ctx: &mut Ctx,
    stage: &str,
    label: &str,
    row: &ChainRow,
    backtrack: &[SetId],
    plan: &Plan,
    lookups: &[Lookup],
) {
    let (dot, lowered, followers) = plan.namer_dot_stage.expect("a namer dot stage");
    let dot_slot = ctx.singleton(dot);
    if row.backtrack != backtrack || row.input != [dot_slot] || row.lookahead != [followers] {
        ctx.diverge(format!(
            "{stage}: {label} is {} then {} before a {}-glyph follower class, expected {} then [{{{}}}] before the plan's {} followers",
            ctx.slots_text(&row.backtrack),
            ctx.slots_text(&row.input),
            row.lookahead.first().map_or(0, |slot| ctx.sets.len(*slot)),
            ctx.slots_text(backtrack),
            ctx.name(dot),
            ctx.sets.len(followers)
        ));
    }
    if row.records.len() != 1 || row.records[0].0 != 0 {
        ctx.diverge(format!(
            "{stage}: {label} carries substitutions {}, expected one at sequence index 0",
            records_repr(&row.records)
        ));
        return;
    }
    let target = row.records[0].1;
    let mapping = lookup_at(lookups, i64::from(target)).and_then(single_mapping);
    if mapping.as_deref() != Some(&[(dot, lowered)][..]) {
        let shown = match &mapping {
            None => "None".to_owned(),
            Some(pairs) => {
                let items: Vec<String> = pairs
                    .iter()
                    .map(|(from, to)| {
                        format!(
                            "{}: {}",
                            repr_text(ctx.name(*from)),
                            repr_text(ctx.name(*to))
                        )
                    })
                    .collect();
                format!("{{{}}}", items.join(", "))
            }
        };
        ctx.diverge(format!(
            "{stage}: {label} resolves through lookup {target} with mapping {shown}, expected {{{}: {}}}",
            repr_text(ctx.name(dot)),
            repr_text(ctx.name(lowered))
        ));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Thousands separators go every three digits from the right, after any sign.
    #[test]
    fn integers_take_thousands_separators_as_python_writes_them() {
        assert_eq!(thousands(0), "0");
        assert_eq!(thousands(999), "999");
        assert_eq!(thousands(16_384), "16,384");
        assert_eq!(thousands(1_234_567_u128), "1,234,567");
        assert_eq!(thousands(-49_151), "-49,151");
    }

    /// A set interns once, sorted and without repeats, and the set operations read the sorted runs.
    #[test]
    fn sets_intern_once_and_compare_by_id() {
        let mut sets = Sets::default();
        let one = sets.intern(vec![3, 1, 3]);
        assert_eq!(sets.get(one), [1, 3]);
        assert_eq!(sets.intern(vec![1, 3]), one);
        let other = sets.intern(vec![1, 2, 3]);
        assert!(sets.subset(one, other) && !sets.subset(other, one));
        assert!(!sets.disjoint(one, other));
        assert_eq!(difference(&[1, 2, 3], &[2]), [1, 3]);
    }

    /// The plan is read strictly: an unknown field, a class index past the list and a name past U+00FF are refused.
    #[test]
    fn the_plan_reads_strictly() {
        let base = serde_json::json!({
            "format": PLAN_FORMAT,
            "classes": [["b"]],
            "gsub": {
                "rule_count": 1, "marker_glyphs": {}, "locked_glyphs": {"a.noentry": "a"},
                "named_glyphs": ["a"], "ss10_input": {}, "formation_guarded_rows": [],
                "formation_plain": [[["a", "b"], "a_b"]], "marker_lines": {"ss02": {"a": "a.ss02"}},
                "settle_rules": [["a", null, [0], "a.x", [["default", 3]]]],
                "namer_dot_stage": null, "namer_midword": [], "calt_stages": ["qs_settle"],
                "cosmetic_lines": {}
            },
            "cursive": [[0, [["a", [1, 2], null]]]],
            "kern": [["@l", ["a"], "@f", ["b"], -50]]
        });
        let mut glyphs = Glyphs::new(vec!["a".into(), "b".into()]).unwrap();
        let mut sets = Sets::default();
        let plan = decode_plan(&base.to_string(), &mut glyphs, &mut sets).unwrap();
        assert_eq!(plan.settle_rules[0].lookahead, [sets.intern(vec![1])]);
        assert_eq!(plan.cursive[0].1[0].1, (Some((1, 2)), None));
        assert_eq!(plan.kern_values(), [-50]);
        let mut broken = base.clone();
        broken["gsub"]["settle_rules"][0][2] = serde_json::json!([4]);
        assert!(
            decode_plan(&broken.to_string(), &mut glyphs, &mut sets)
                .unwrap_err()
                .contains("names class 4")
        );
        let mut broken = base.clone();
        broken["extra"] = serde_json::json!(1);
        assert!(decode_plan(&broken.to_string(), &mut glyphs, &mut sets).is_err());
        let mut broken = base;
        broken["gsub"]["named_glyphs"] = serde_json::json!(["\u{3b1}"]);
        assert!(
            decode_plan(&broken.to_string(), &mut glyphs, &mut sets)
                .unwrap_err()
                .contains("past U+00FF")
        );
    }
}
