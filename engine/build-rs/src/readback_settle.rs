//! Read-back of settlement and of the GSUB size limits ([`crate::readback`]): the settlement stage, the decompiles of the settlement lookup the dispatch writes ([`crate::pack_gsub`]: [`per_glyph_sequences`], [`per_glyph_buckets`] and the largest group, each failing with a `PackError` message), and the offset budget.
//!
//! A settlement lookup that names a nested chained-context lookup is a dispatch: each input glyph's outer rules are decompiled into buckets, the rules each follower allows are derived from the plan alone, and each bucket's rules must reassemble into them ([`reassemble`]). A glyph's outer rules must name each nested lookup once, their follower sets must miss each other and together be the glyphs the plan rules' first slots name, the set that holds `uni200C` must come first (the design in [`crate::pack_gsub`]'s module docs says why), and the rule with no lookahead must be last and present exactly when the plan has a rule with none; every follower of a bucket must allow the same plan rules. A nested lookup must be named by the outer lookup alone, by no feature and no other lookup, and hold rules only for the glyphs whose outer rules name it. The packer refines every rule into disjoint pieces over the atoms of its group, so a plan rule is matched to a run of consecutive font rules with its outcome that lie inside it, miss each other, together cover it, and hold `uni200C` wherever it does short of the farthest slot on a side, since HarfBuzz skips a ZWNJ a context slot does not hold; pieces that overlap, leave part of the rule uncovered, sit out of order or drop such a `uni200C` are divergences. Neither the expectation nor the reassembly calls the packer's bucketing or refinement, which would then be checking themselves. A settlement lookup that names no nested lookup is compared as one lookup, rule by rule in the plan's order, and one of [`crate::pack_gsub::MIN_SUBTABLES`] subtables or more is a dispatch skipped. The report records the plan rules confirmed (`settle_rules`), the rules the nested lookups hold, each piece counted (`settle_font_rules`), the rules the buckets ought to hold (`settle_bucketed_rules`), the nested lookups (`settle_nested_lookups`), and the subtable formats of the outer and nested lookups together (`settle_subtable_formats`).
//!
//! A `PackError` is a divergence; a subtable that is no chained-context subtable at all is an error. Where a reader could take a format-2 subtable's input glyphs from a set, this takes them in glyph id order; only which of two failing glyphs a `PackError` names can depend on that order.

use std::rc::Rc;

use ams_kernel::hash::{HashMap, HashSet};

use crate::otf::{Chain, Layout, Lookup, Record, Subtable, Sym};
use crate::pyjson::Json;
use crate::readback::{
    Ctx, Plan, SetId, class_sets, int_list, intersect, lookup_at, records_repr, single_mapping,
    thousands,
};

/// The subtable count at which the build dispatches a settlement lookup ([`crate::pack_gsub::MIN_SUBTABLES`]).
const MIN_SUBTABLES: usize = 64;

/// The uint16 offset headroom of the raw GSUB table, with the largest packed group once settlement has been read.
pub struct Budget {
    gsub_bytes: usize,
    lookups: usize,
    subtables: usize,
    pub lookuplist_offset_headroom: i64,
    pub subtable_offset_headroom: i64,
    pub tightest_lookup_index: Option<usize>,
    /// The largest packed group's rule bytes, its subtable and its lookup.
    pub largest_group: Option<(i64, Option<usize>, Option<usize>)>,
}

fn optional(value: Option<usize>) -> Json {
    value.map_or(Json::Null, Json::count)
}

impl Budget {
    /// The report's `gsub_budget`.
    pub fn json(&self) -> Json {
        let mut members = vec![
            ("gsub_bytes".to_owned(), Json::count(self.gsub_bytes)),
            ("lookups".to_owned(), Json::count(self.lookups)),
            ("subtables".to_owned(), Json::count(self.subtables)),
            (
                "lookuplist_offset_headroom".to_owned(),
                Json::Int(self.lookuplist_offset_headroom),
            ),
            (
                "subtable_offset_headroom".to_owned(),
                Json::Int(self.subtable_offset_headroom),
            ),
            (
                "tightest_lookup_index".to_owned(),
                optional(self.tightest_lookup_index),
            ),
            (
                "floor".to_owned(),
                Json::Int(crate::readback::SUBTABLE_OFFSET_HEADROOM_FLOOR),
            ),
        ];
        if let Some((bytes, subtable, lookup)) = self.largest_group {
            members.extend([
                ("largest_group_rule_bytes".to_owned(), Json::Int(bytes)),
                ("largest_group_lookup_index".to_owned(), optional(lookup)),
                (
                    "largest_group_subtable_index".to_owned(),
                    optional(subtable),
                ),
                (
                    "group_rule_bytes_ceiling".to_owned(),
                    Json::Int(crate::readback::GROUP_RULE_BYTES_CEILING),
                ),
            ]);
        }
        Json::Object(members)
    }
}

/// The divergences of a budget whose headrooms fall under `floor`: the tightest lookup's subtable offsets, then the LookupList's offsets to its lookups.
pub fn under_the_floor(budget: &Budget, floor: i64) -> Vec<String> {
    let mut found = Vec::new();
    if budget.subtable_offset_headroom < floor {
        let tightest = budget
            .tightest_lookup_index
            .map_or_else(|| "None".to_owned(), |index| index.to_string());
        found.push(format!(
            "gsub budget: subtable offset headroom {} bytes in lookup {tightest}, under the {}-byte floor",
            thousands(budget.subtable_offset_headroom),
            thousands(floor)
        ));
    }
    if budget.lookuplist_offset_headroom < floor {
        found.push(format!(
            "gsub budget: lookup offset headroom {} bytes, under the {}-byte floor",
            thousands(budget.lookuplist_offset_headroom),
            thousands(floor)
        ));
    }
    found
}

/// The LookupList's offsets to its lookups and each lookup's offsets to its subtables, read from the raw bytes.
pub fn gsub_offset_budget(data: &[u8]) -> Result<Budget, String> {
    let mut budget = Budget {
        gsub_bytes: data.len(),
        lookups: 0,
        subtables: 0,
        lookuplist_offset_headroom: 65_535,
        subtable_offset_headroom: 65_535,
        tightest_lookup_index: None,
        largest_group: None,
    };
    if data.len() < 10 {
        return Ok(budget);
    }
    let word = |at: usize| -> Result<usize, String> {
        data.get(at..at + 2)
            .map(|bytes| usize::from(u16::from_be_bytes([bytes[0], bytes[1]])))
            .ok_or_else(|| "the GSUB table's offsets reach past its end".to_owned())
    };
    let list = word(8)?;
    let count = word(list)?;
    let offsets: Vec<usize> = (0..count)
        .map(|index| word(list + 2 + 2 * index))
        .collect::<Result<_, _>>()?;
    let mut widest = 0;
    for (index, offset) in offsets.iter().enumerate() {
        let table = list + offset;
        let subtables = word(table + 4)?;
        budget.subtables += subtables;
        for position in 0..subtables {
            let offset = word(table + 6 + 2 * position)?;
            if offset > widest {
                widest = offset;
                budget.tightest_lookup_index = Some(index);
            }
        }
    }
    budget.lookups = count;
    let farthest = offsets.iter().max().copied().unwrap_or(0);
    budget.lookuplist_offset_headroom = 65_535 - i64::try_from(farthest).expect("a u16");
    budget.subtable_offset_headroom = 65_535 - i64::try_from(widest).expect("a u16");
    Ok(budget)
}

/// How a decompile of the dispatch fails: with a `PackError`, which read-back reports, or on a subtable it cannot read as chained-context at all, which read-back refuses.
enum Fault {
    Pack(String),
    Crash(String),
}

impl From<String> for Fault {
    fn from(error: String) -> Self {
        Fault::Crash(error)
    }
}

/// A rule of one input slot.
#[derive(Debug)]
struct LogicalRule {
    backtrack: Vec<SetId>,
    input: SetId,
    lookahead: Vec<SetId>,
    records: Vec<Record>,
}

/// Each input glyph's rules in order, the glyphs in the order they are first met.
type Sequences = Vec<(Sym, Vec<Rc<LogicalRule>>)>;

fn push_rule(
    out: &mut Sequences,
    place: &mut HashMap<Sym, usize>,
    glyph: Sym,
    rule: Rc<LogicalRule>,
) {
    match place.get(&glyph) {
        Some(&at) => out[at].1.push(rule),
        None => {
            place.insert(glyph, out.len());
            out.push((glyph, vec![rule]));
        }
    }
}

/// For each glyph that can occupy the input slot, the ordered rules that cover it.
fn per_glyph_sequences(ctx: &mut Ctx, lookup: &Lookup) -> Result<Sequences, Fault> {
    let mut out: Sequences = Vec::new();
    let mut place: HashMap<Sym, usize> = HashMap::default();
    for subtable in &lookup.subtables {
        let Some(chain) = subtable.chain() else {
            return Err(Fault::Pack(format!(
                "it holds a {} subtable, where settlement's rules are chained-context",
                subtable.kind()
            )));
        };
        match chain {
            Chain::Coverages {
                backtrack,
                input,
                lookahead,
                records,
            } => {
                if input.len() != 1 {
                    return Err(Fault::Pack(format!(
                        "format-3 rule has {} input slots, expected one",
                        input.len()
                    )));
                }
                let rule = Rc::new(LogicalRule {
                    backtrack: backtrack
                        .iter()
                        .map(|slot| ctx.sets.intern(slot.clone()))
                        .collect(),
                    input: ctx.sets.intern(input[0].clone()),
                    lookahead: lookahead
                        .iter()
                        .map(|slot| ctx.sets.intern(slot.clone()))
                        .collect(),
                    records: records.clone(),
                });
                for glyph in ctx.sorted(ctx.sets.get(rule.input).to_vec()) {
                    push_rule(&mut out, &mut place, glyph, Rc::clone(&rule));
                }
            }
            Chain::Classes {
                coverage,
                backtrack,
                input,
                lookahead,
                sets,
            } => {
                let backtrack_sets = class_sets(ctx, backtrack, None);
                let input_sets = class_sets(ctx, input, None);
                let lookahead_sets = class_sets(ctx, lookahead, None);
                let mut covered = coverage.clone();
                covered.sort_unstable();
                covered.dedup();
                for (input_class, set) in sets.iter().enumerate() {
                    let Some(rules) = set else { continue };
                    let class_glyphs = input_sets
                        .get(&u16::try_from(input_class).expect("a class count fits u16"))
                        .map_or_else(Vec::new, |set| ctx.sets.get(*set).to_vec());
                    let glyphs = intersect(&class_glyphs, &covered);
                    if glyphs.is_empty() {
                        return Err(Fault::Pack(format!(
                            "format-2 ChainSubClassSet {input_class} matches no covered glyph"
                        )));
                    }
                    let input_set = ctx.sets.intern(glyphs.clone());
                    for rule in rules {
                        if rule.backtrack.contains(&0) || rule.lookahead.contains(&0) {
                            return Err(Fault::Pack("packed rule references class 0".to_owned()));
                        }
                        if !rule.input.is_empty() {
                            return Err(Fault::Pack(format!(
                                "format-2 rule has {} input slots, expected one",
                                rule.input.len() + 1
                            )));
                        }
                        let classed = |sets: &HashMap<u16, SetId>, class: &u16, slot: &str| {
                            sets.get(class).copied().ok_or_else(|| {
                                Fault::Pack(format!(
                                    "packed rule references {slot} class {class}, which classes no glyph"
                                ))
                            })
                        };
                        let logical = Rc::new(LogicalRule {
                            backtrack: rule
                                .backtrack
                                .iter()
                                .map(|class| classed(&backtrack_sets, class, "backtrack"))
                                .collect::<Result<_, _>>()?,
                            input: input_set,
                            lookahead: rule
                                .lookahead
                                .iter()
                                .map(|class| classed(&lookahead_sets, class, "lookahead"))
                                .collect::<Result<_, _>>()?,
                            records: rule.records.clone(),
                        });
                        for glyph in &glyphs {
                            push_rule(&mut out, &mut place, *glyph, Rc::clone(&logical));
                        }
                    }
                }
            }
            Chain::Glyphs { .. } => {
                return Err(Fault::Pack(
                    "unexpected chained-context subtable format 1".to_owned(),
                ));
            }
        }
    }
    Ok(out)
}

/// Whether a lookup is chained-context, bare or Extension-wrapped.
fn is_chained_context(lookup: &Lookup) -> bool {
    if lookup.kind == 7 {
        return lookup
            .subtables
            .iter()
            .all(|subtable| matches!(subtable, Subtable::ChainSubst(_)));
    }
    lookup.kind == 6
}

/// Whether any rule of the lookup names a chained-context lookup.
pub fn is_dispatch(lookups: &[Lookup], index: usize) -> bool {
    lookups[index].invoked().into_iter().any(|named| {
        lookup_at(lookups, i64::from(named)).is_some_and(|target| {
            target
                .subtables
                .iter()
                .any(|subtable| matches!(subtable, Subtable::ChainSubst(_)))
        })
    })
}

/// One outer rule of a glyph's dispatch, pieces of one refined rule joined: its followers (none for the rule with no lookahead), its nested lookup, and the rules that lookup holds for the glyph.
struct Bucket {
    followers: Option<SetId>,
    nested: usize,
    rules: Vec<Rc<LogicalRule>>,
}

/// The dispatched lookup's outer rules for each input glyph, as buckets, each with the rules of the nested lookup it names.
fn per_glyph_buckets(
    ctx: &mut Ctx,
    lookups: &[Lookup],
    index: usize,
) -> Result<Vec<(Sym, Vec<Bucket>)>, Fault> {
    if !is_chained_context(&lookups[index]) {
        return Err(Fault::Pack(format!(
            "lookup {index} is no chained-context lookup"
        )));
    }
    let mut nested_sequences: HashMap<usize, HashMap<Sym, Vec<Rc<LogicalRule>>>> =
        HashMap::default();
    let mut out = Vec::new();
    for (glyph, rules) in per_glyph_sequences(ctx, &lookups[index])? {
        let mut buckets: Vec<Bucket> = Vec::new();
        for rule in rules {
            if !rule.backtrack.is_empty()
                || rule.lookahead.len() > 1
                || rule.records.len() != 1
                || rule.records[0].0 != 0
            {
                return Err(Fault::Pack(format!(
                    "{}: an outer rule is not a dispatch on the glyph after the input",
                    ctx.name(glyph)
                )));
            }
            let nested = usize::from(rule.records[0].1);
            let followers = rule.lookahead.first().copied();
            if let (Some(last), Some(followers)) = (buckets.last_mut(), followers)
                && last.nested == nested
                && let Some(held) = last.followers
            {
                let mut joined = ctx.sets.get(held).to_vec();
                joined.extend_from_slice(ctx.sets.get(followers));
                last.followers = Some(ctx.sets.intern(joined));
                continue;
            }
            if nested == index || nested >= lookups.len() || !is_chained_context(&lookups[nested]) {
                return Err(Fault::Pack(format!(
                    "{}: an outer rule names lookup {nested}, which is no nested lookup",
                    ctx.name(glyph)
                )));
            }
            if let std::collections::hash_map::Entry::Vacant(entry) = nested_sequences.entry(nested)
            {
                entry.insert(
                    per_glyph_sequences(ctx, &lookups[nested])?
                        .into_iter()
                        .collect(),
                );
            }
            buckets.push(Bucket {
                followers,
                nested,
                rules: nested_sequences[&nested]
                    .get(&glyph)
                    .cloned()
                    .unwrap_or_default(),
            });
        }
        out.push((glyph, buckets));
    }
    Ok(out)
}

/// A rule as settlement compares them: backtrack, lookahead, and outcome, none where a font rule resolves to none.
type Triple = (Vec<SetId>, Vec<SetId>, Option<Sym>);

fn settle_text(ctx: &Ctx, rule: &Triple) -> String {
    format!(
        "{} {} -> {}",
        ctx.slots_text(&rule.0),
        ctx.slots_text(&rule.1),
        rule.2.map_or("None", |glyph| ctx.name(glyph))
    )
}

/// How many glyph tuples the slots match, refused past 2^128.
fn contexts(ctx: &Ctx, rule: &Triple) -> Result<u128, String> {
    rule.0
        .iter()
        .chain(&rule.1)
        .try_fold(1u128, |count, slot| {
            count.checked_mul(ctx.sets.len(*slot) as u128)
        })
        .ok_or_else(|| "a settlement rule matches more than 2^128 contexts".to_owned())
}

/// Whether every slot of `piece` lies inside the same slot of `rule`.
fn within(ctx: &Ctx, piece: &Triple, rule: &Triple) -> bool {
    piece.2 == rule.2
        && piece.0.len() == rule.0.len()
        && piece.1.len() == rule.1.len()
        && piece
            .0
            .iter()
            .chain(&piece.1)
            .zip(rule.0.iter().chain(&rule.1))
            .all(|(part, whole)| ctx.sets.len(*part) > 0 && ctx.sets.subset(*part, *whole))
}

/// Whether two rules' slots miss each other in some slot.
fn disjoint(ctx: &Ctx, one: &Triple, other: &Triple) -> bool {
    one.0
        .iter()
        .chain(&one.1)
        .zip(other.0.iter().chain(&other.1))
        .any(|(first, second)| ctx.sets.disjoint(*first, *second))
}

/// The slot a piece drops `uni200C` from, short of the farthest on its side, where its rule holds it: a piece HarfBuzz could match through a ZWNJ the rule would not.
fn dropped_zwnj(ctx: &Ctx, piece: &Triple, rule: &Triple) -> Option<String> {
    for (side, parts, wholes) in [
        ("backtrack", &piece.0, &rule.0),
        ("lookahead", &piece.1, &rule.1),
    ] {
        let nearer = |slots: &[SetId]| slots.len().saturating_sub(1);
        for (slot, (part, whole)) in parts[..nearer(parts)]
            .iter()
            .zip(&wholes[..nearer(wholes)])
            .enumerate()
        {
            if ctx.sets.contains(*whole, ctx.zwnj) && !ctx.sets.contains(*part, ctx.zwnj) {
                return Some(format!("{side} slot {} of {}", slot + 1, wholes.len()));
            }
        }
    }
    None
}

/// The first failure, or none when every plan rule has its run and no font rule is left over.
fn reassemble(
    ctx: &Ctx,
    glyph: &str,
    want: &[Triple],
    have: &[Triple],
) -> Result<Option<String>, String> {
    let mut position = 0;
    for (index, rule) in want.iter().enumerate() {
        let start = position;
        let total = contexts(ctx, rule)?;
        let mut covered: u128 = 0;
        while position == start || covered < total {
            let piece = have.get(position);
            let fits = piece.is_some_and(|piece| within(ctx, piece, rule));
            if !fits {
                let problem = if position == start {
                    let found = piece.map_or_else(
                        || "has no more font rules".to_owned(),
                        |piece| format!("font rule {position} is {}", settle_text(ctx, piece)),
                    );
                    format!(
                        "{glyph} {found}, expected a piece of plan rule {index}, {}",
                        settle_text(ctx, rule)
                    )
                } else {
                    let run = if position - start == 1 {
                        format!("font rule {start} covers")
                    } else {
                        format!("font rules {start}\u{2013}{} cover", position - 1)
                    };
                    let after = piece.map_or_else(String::new, |piece| {
                        format!(", and font rule {position} is {}", settle_text(ctx, piece))
                    });
                    format!(
                        "{glyph} {run} {} of the {} contexts of plan rule {index}, {}{after}",
                        thousands(covered),
                        thousands(total),
                        settle_text(ctx, rule)
                    )
                };
                return Ok(Some(problem));
            }
            let piece = piece.expect("a piece that fits");
            if let Some(overlapped) =
                (start..position).find(|other| !disjoint(ctx, &have[*other], piece))
            {
                return Ok(Some(format!(
                    "{glyph} font rule {position} overlaps font rule {overlapped}, both pieces of plan rule {index}, {}",
                    settle_text(ctx, rule)
                )));
            }
            if let Some(dropped) = dropped_zwnj(ctx, piece, rule) {
                return Ok(Some(format!(
                    "{glyph} font rule {position}, a piece of plan rule {index}, {}, lacks uni200C in its {dropped}, where HarfBuzz would skip a ZWNJ that the plan rule matches",
                    settle_text(ctx, rule)
                )));
            }
            covered += contexts(ctx, piece)?;
            position += 1;
        }
    }
    if position < have.len() {
        return Ok(Some(format!(
            "{glyph} carries {} font rules past the pieces of its {} plan rules",
            have.len() - position,
            want.len()
        )));
    }
    Ok(None)
}

/// The single-substitution mappings of the lookups settlement rules resolve through, read once a lookup.
#[derive(Default)]
struct Outcomes(HashMap<u16, Option<HashMap<Sym, Sym>>>);

impl Outcomes {
    fn of(&mut self, lookups: &[Lookup], index: u16) -> Option<&HashMap<Sym, Sym>> {
        self.0
            .entry(index)
            .or_insert_with(|| {
                lookup_at(lookups, i64::from(index))
                    .and_then(single_mapping)
                    .map(|pairs| pairs.into_iter().collect())
            })
            .as_ref()
    }
}

/// The plan's settlement rules for one glyph as (backtrack, lookahead, outcome) triples, in the plan's order.
fn settle_triples(
    ctx: &mut Ctx,
    outcomes: &mut Outcomes,
    glyph: Sym,
    place: &str,
    rules: &[Rc<LogicalRule>],
    lookups: &[Lookup],
) -> Vec<Triple> {
    let stage = "settle";
    let alone = ctx.singleton(glyph);
    let mut triples = Vec::with_capacity(rules.len());
    for (index, rule) in rules.iter().enumerate() {
        if rule.input != alone {
            let held = ctx.sorted_names(ctx.sets.get(rule.input).to_vec(), usize::MAX);
            ctx.diverge(format!(
                "{stage}: {} {place} rule {index} matches the input class {held}, expected the single glyph",
                ctx.name(glyph)
            ));
        }
        let mut outcome = None;
        if rule.records.len() != 1 || rule.records[0].0 != 0 {
            ctx.diverge(format!(
                "{stage}: {} {place} rule {index} carries substitutions {}, expected one at sequence index 0",
                ctx.name(glyph),
                records_repr(&rule.records)
            ));
        } else {
            let target = rule.records[0].1;
            match outcomes.of(lookups, target).and_then(|mapping| mapping.get(&glyph)) {
                Some(found) => outcome = Some(*found),
                None => ctx.diverge(format!(
                    "{stage}: {} {place} rule {index} resolves through lookup {target}, which substitutes nothing for {}",
                    ctx.name(glyph),
                    ctx.name(glyph)
                )),
            }
        }
        triples.push((rule.backtrack.clone(), rule.lookahead.clone(), outcome));
    }
    triples
}

/// The first problem, the rule count the buckets ought to hold, and the rule count they hold.
fn check_glyph_buckets(
    ctx: &mut Ctx,
    outcomes: &mut Outcomes,
    glyph: Sym,
    want: &[Triple],
    buckets: &[Bucket],
    lookups: &[Lookup],
) -> Result<(Option<String>, usize, usize), String> {
    let name = ctx.name(glyph).to_owned();
    let mut allowed: HashMap<Sym, Vec<usize>> = HashMap::default();
    for rule in want {
        if let Some(first) = rule.1.first() {
            for follower in ctx.sets.get(*first) {
                allowed.entry(*follower).or_default();
            }
        }
    }
    let mut bare: Vec<usize> = Vec::new();
    for (position, rule) in want.iter().enumerate() {
        if let Some(first) = rule.1.first() {
            for follower in ctx.sets.get(*first) {
                allowed
                    .get_mut(follower)
                    .expect("each follower listed")
                    .push(position);
            }
        } else {
            bare.push(position);
            for positions in allowed.values_mut() {
                positions.push(position);
            }
        }
    }
    let mut problem: Option<String> = None;
    let note = |problem: &mut Option<String>, text: String| {
        if problem.is_none() {
            *problem = Some(text);
        }
    };
    let mut seen: HashSet<Sym> = HashSet::default();
    let mut named: HashSet<usize> = HashSet::default();
    let (mut bucketed, mut held) = (0, 0);
    for (position, bucket) in buckets.iter().enumerate() {
        let place = format!("bucket {position} (lookup {})", bucket.nested);
        if !named.insert(bucket.nested) {
            note(
                &mut problem,
                format!(
                    "{name} {place} is a nested lookup an earlier outer rule of the glyph names"
                ),
            );
        }
        held += bucket.rules.len();
        let expected: Vec<usize> = match bucket.followers {
            None => {
                if position != buckets.len() - 1 {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} has no lookahead and is not the glyph's last outer rule"
                        ),
                    );
                }
                if bare.is_empty() {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} has no lookahead, and the plan has no rule for {name} with none"
                        ),
                    );
                }
                bare.clone()
            }
            Some(followers) => {
                let members = ctx.sets.get(followers).to_vec();
                let repeated: Vec<Sym> = members
                    .iter()
                    .copied()
                    .filter(|glyph| seen.contains(glyph))
                    .collect();
                if !repeated.is_empty() {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} dispatches on {}, which an earlier bucket holds",
                            ctx.sorted_names(repeated, usize::MAX)
                        ),
                    );
                }
                seen.extend(members.iter().copied());
                if position != 0 && members.contains(&ctx.zwnj) {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} holds uni200C and is not the glyph's first outer rule"
                        ),
                    );
                }
                let unnamed: Vec<Sym> = members
                    .iter()
                    .copied()
                    .filter(|glyph| !allowed.contains_key(glyph))
                    .collect();
                let lists: Vec<&Vec<usize>> = members
                    .iter()
                    .map(|follower| allowed.get(follower).unwrap_or(&bare))
                    .collect();
                let differ = lists.windows(2).any(|pair| pair[0] != pair[1]);
                if !unnamed.is_empty() {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} dispatches on {}, which no plan rule's first lookahead slot names",
                            ctx.sorted_names(unnamed, usize::MAX)
                        ),
                    );
                } else if differ {
                    note(
                        &mut problem,
                        format!(
                            "{name} {place} dispatches on {}, which do not allow the same plan rules",
                            ctx.sorted_names(members.iter().copied(), usize::MAX)
                        ),
                    );
                }
                lists.into_iter().min().cloned().unwrap_or_default()
            }
        };
        bucketed += expected.len();
        let wanted: Vec<Triple> = expected.iter().map(|index| want[*index].clone()).collect();
        let triples = settle_triples(ctx, outcomes, glyph, &place, &bucket.rules, lookups);
        if let Some(failure) = reassemble(ctx, &format!("{name} {place}"), &wanted, &triples)? {
            note(&mut problem, failure);
        }
    }
    let missing: Vec<Sym> = allowed
        .keys()
        .copied()
        .filter(|glyph| !seen.contains(glyph))
        .collect();
    if !missing.is_empty() {
        note(
            &mut problem,
            format!(
                "{name} has no bucket for {}, which its plan rules' first lookahead slots name",
                ctx.sorted_names(missing, usize::MAX)
            ),
        );
    }
    if !bare.is_empty()
        && buckets
            .last()
            .is_none_or(|bucket| bucket.followers.is_some())
    {
        note(
            &mut problem,
            format!(
                "{name} has no outer rule without lookahead for its {} plan rules with none",
                bare.len()
            ),
        );
    }
    Ok((problem, bucketed, held))
}

/// What `check_settle` returns: the plan rules confirmed, the input glyphs, the font's rules, the rules the buckets ought to hold, and the nested lookups.
pub struct Settled {
    total: usize,
    inputs: usize,
    held: usize,
    bucketed: usize,
    nested: Vec<usize>,
}

impl Settled {
    /// The report's settlement entries, in `verify_font`'s order.
    pub fn checked(&self, lookups: &[Lookup], index: usize) -> Vec<(String, Json)> {
        let (mut format2, mut format3) = (0, 0);
        for part in std::iter::once(index).chain(self.nested.iter().copied()) {
            for subtable in &lookups[part].subtables {
                match subtable.format() {
                    Some(2) => format2 += 1,
                    Some(3) => format3 += 1,
                    _ => {}
                }
            }
        }
        vec![
            ("settle_rules".to_owned(), Json::count(self.total)),
            ("settle_input_glyphs".to_owned(), Json::count(self.inputs)),
            ("settle_font_rules".to_owned(), Json::count(self.held)),
            (
                "settle_bucketed_rules".to_owned(),
                Json::count(self.bucketed),
            ),
            (
                "settle_nested_lookups".to_owned(),
                Json::count(self.nested.len()),
            ),
            (
                "settle_dispatched".to_owned(),
                Json::Bool(is_dispatch(lookups, index)),
            ),
            (
                "settle_subtable_formats".to_owned(),
                Json::Object(vec![
                    ("format2".to_owned(), Json::count(format2)),
                    ("format3".to_owned(), Json::count(format3)),
                ]),
            ),
        ]
    }

    /// The largest packed group of the settlement lookup and its nested lookups: its rule bytes, its subtable and its lookup.
    pub fn largest_group(
        &self,
        lookups: &[Lookup],
        index: usize,
    ) -> (i64, Option<usize>, Option<usize>) {
        let (mut bytes, mut subtable_at, mut lookup_at) = (0i64, None, None);
        for part in std::iter::once(index).chain(self.nested.iter().copied()) {
            let (mut largest, mut largest_index) = (0i64, None);
            for (position, subtable) in lookups[part].subtables.iter().enumerate() {
                let Subtable::ChainSubst(Chain::Classes { sets, .. }) = subtable else {
                    continue;
                };
                let size: usize = sets
                    .iter()
                    .flatten()
                    .flatten()
                    .map(|rule| {
                        8 + 2 * (rule.backtrack.len() + rule.input.len() + rule.lookahead.len())
                            + 4 * rule.records.len()
                    })
                    .sum();
                let size = i64::try_from(size).expect("a byte count fits i64");
                if largest_index.is_none() || size > largest {
                    largest = size;
                    largest_index = Some(position);
                }
            }
            if largest_index.is_some() && (subtable_at.is_none() || largest > bytes) {
                bytes = largest;
                subtable_at = largest_index;
                lookup_at = Some(part);
            }
        }
        (bytes, subtable_at, lookup_at)
    }
}

/// The plan rules confirmed, the input glyphs and the font's rule count.
fn check_settle_whole(
    ctx: &mut Ctx,
    expected: &[(Sym, Vec<Triple>)],
    lookup: &Lookup,
    lookups: &[Lookup],
) -> Result<(usize, usize, usize), String> {
    let stage = "settle";
    let sequences = match per_glyph_sequences(ctx, lookup) {
        Ok(sequences) => sequences,
        Err(Fault::Pack(error)) => {
            ctx.diverge(format!(
                "{stage}: the lookup does not decompile \u{2014} {error}"
            ));
            return Ok((0, 0, 0));
        }
        Err(Fault::Crash(error)) => return Err(error),
    };
    let mut outcomes = Outcomes::default();
    let held: usize = sequences.iter().map(|(_, rules)| rules.len()).sum();
    let order = ctx.sorted(sequences.iter().map(|(glyph, _)| *glyph));
    let rules: HashMap<Sym, &Vec<Rc<LogicalRule>>> = sequences
        .iter()
        .map(|(glyph, rules)| (*glyph, rules))
        .collect();
    let mut got: HashMap<Sym, Vec<Triple>> = HashMap::default();
    for glyph in order {
        let triples = settle_triples(ctx, &mut outcomes, glyph, "font", rules[&glyph], lookups);
        got.insert(glyph, triples);
    }
    let wanted: HashMap<Sym, &Vec<Triple>> = expected
        .iter()
        .map(|(glyph, rules)| (*glyph, rules))
        .collect();
    let (mut reported, mut total) = (0, 0);
    let empty: Vec<Triple> = Vec::new();
    for glyph in ctx.sorted(wanted.keys().chain(got.keys()).copied()) {
        let want = wanted.get(&glyph).copied().unwrap_or(&empty);
        let have = got.get(&glyph).unwrap_or(&empty);
        match reassemble(ctx, ctx.name(glyph), want, have)? {
            None => total += want.len(),
            Some(problem) => {
                reported += 1;
                if reported <= 10 {
                    ctx.diverge(format!("{stage}: {problem}"));
                }
            }
        }
    }
    Ok((total, got.len(), held))
}

/// Settlement: the settlement lookup, through its dispatch or as one lookup, holds the plan's rules for every input glyph, in the plan's order, whole or in pieces that reassemble into them.
pub fn check_settle(
    ctx: &mut Ctx,
    plan: &Plan,
    index: usize,
    table: &Layout,
) -> Result<Settled, String> {
    let stage = "settle";
    let lookups = &table.lookups;
    let mut expected: Vec<(Sym, Vec<Triple>)> = Vec::new();
    let mut place: HashMap<Sym, usize> = HashMap::default();
    for rule in &plan.settle_rules {
        let backtrack = match rule.backtrack {
            Some(set) if ctx.sets.len(set) > 0 => vec![set],
            _ => Vec::new(),
        };
        let triple = (backtrack, rule.lookahead.clone(), Some(rule.outcome));
        match place.get(&rule.input) {
            Some(&at) => expected[at].1.push(triple),
            None => {
                place.insert(rule.input, expected.len());
                expected.push((rule.input, vec![triple]));
            }
        }
    }
    let rule_count = |total: usize| i64::try_from(total).expect("a count fits i64");
    if !is_dispatch(lookups, index) {
        let subtables = lookups[index].subtables.len();
        if subtables >= MIN_SUBTABLES {
            ctx.diverge(format!(
                "{stage}: the lookup holds its {subtables} subtables itself, where one of {MIN_SUBTABLES} or more is dispatched"
            ));
        }
        let (total, inputs, held) = check_settle_whole(ctx, &expected, &lookups[index], lookups)?;
        if rule_count(total) != plan.rule_count {
            ctx.diverge(format!(
                "{stage}: {total} plan rules confirmed in the font, expected the plan's {}",
                plan.rule_count
            ));
        }
        return Ok(Settled {
            total,
            inputs,
            held,
            bucketed: total,
            nested: Vec::new(),
        });
    }
    let buckets = match per_glyph_buckets(ctx, lookups, index) {
        Ok(buckets) => buckets,
        Err(Fault::Pack(error)) => {
            ctx.diverge(format!(
                "{stage}: the lookup does not decompile as a dispatch \u{2014} {error}"
            ));
            return Ok(Settled {
                total: 0,
                inputs: 0,
                held: 0,
                bucketed: 0,
                nested: Vec::new(),
            });
        }
        Err(Fault::Crash(error)) => return Err(error),
    };
    let mut nested: Vec<usize> = buckets
        .iter()
        .flat_map(|(_, glyph_buckets)| glyph_buckets.iter().map(|bucket| bucket.nested))
        .collect();
    nested.sort_unstable();
    nested.dedup();
    let by_glyph: HashMap<Sym, &Vec<Bucket>> =
        buckets.iter().map(|(glyph, held)| (*glyph, held)).collect();
    let wanted: HashMap<Sym, &Vec<Triple>> = expected
        .iter()
        .map(|(glyph, rules)| (*glyph, rules))
        .collect();
    let mut outcomes = Outcomes::default();
    let (mut reported, mut total, mut bucketed, mut held) = (0, 0, 0, 0);
    let (no_rules, no_buckets): (Vec<Triple>, Vec<Bucket>) = (Vec::new(), Vec::new());
    for glyph in ctx.sorted(wanted.keys().chain(by_glyph.keys()).copied()) {
        let want = wanted.get(&glyph).copied().unwrap_or(&no_rules);
        let glyph_buckets = by_glyph.get(&glyph).copied().unwrap_or(&no_buckets);
        let (problem, glyph_bucketed, glyph_held) =
            check_glyph_buckets(ctx, &mut outcomes, glyph, want, glyph_buckets, lookups)?;
        bucketed += glyph_bucketed;
        held += glyph_held;
        match problem {
            None => total += want.len(),
            Some(problem) => {
                reported += 1;
                if reported <= 10 {
                    ctx.diverge(format!("{stage}: {problem}"));
                }
            }
        }
    }
    if rule_count(total) != plan.rule_count {
        ctx.diverge(format!(
            "{stage}: {total} plan rules confirmed in the font, expected the plan's {}",
            plan.rule_count
        ));
    }
    let mut routed: HashMap<usize, HashSet<Sym>> = HashMap::default();
    for (glyph, glyph_buckets) in &buckets {
        for bucket in glyph_buckets {
            routed.entry(bucket.nested).or_default().insert(*glyph);
        }
    }
    for named in &nested {
        let sequences = match per_glyph_sequences(ctx, &lookups[*named]) {
            Ok(sequences) => sequences,
            Err(Fault::Pack(error)) => {
                ctx.diverge(format!(
                    "{stage}: nested lookup {named} does not decompile \u{2014} {error}"
                ));
                continue;
            }
            Err(Fault::Crash(error)) => return Err(error),
        };
        let stray: Vec<Sym> = sequences
            .iter()
            .map(|(glyph, _)| *glyph)
            .filter(|glyph| !routed[named].contains(glyph))
            .collect();
        if !stray.is_empty() {
            ctx.diverge(format!(
                "{stage}: nested lookup {named} holds rules for {}, which no outer rule of theirs names",
                ctx.sorted_names(stray, 5)
            ));
        }
    }
    for (other, lookup) in lookups.iter().enumerate() {
        if other == index {
            continue;
        }
        let mut shared: Vec<usize> = lookup
            .invoked()
            .into_iter()
            .map(usize::from)
            .filter(|named| nested.binary_search(named).is_ok())
            .collect();
        shared.sort_unstable();
        shared.dedup();
        if !shared.is_empty() {
            ctx.diverge(format!(
                "{stage}: lookup {other} names the nested lookups {}, which belong to the outer lookup alone",
                int_list(&shared[..shared.len().min(5)])
            ));
        }
    }
    for feature in &table.features {
        let mut shared: Vec<usize> = feature
            .lookups
            .iter()
            .map(|named| usize::from(*named))
            .filter(|named| nested.binary_search(named).is_ok())
            .collect();
        shared.sort_unstable();
        shared.dedup();
        if !shared.is_empty() {
            ctx.diverge(format!(
                "{stage}: feature {} registers the nested lookups {}, which only the outer lookup may reach",
                feature.tag,
                int_list(&shared[..shared.len().min(5)])
            ));
        }
    }
    Ok(Settled {
        total,
        inputs: buckets.len(),
        held,
        bucketed,
        nested,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::otf::Glyphs;
    use crate::readback::Sets;

    fn context(names: &[&str]) -> Ctx {
        let glyphs = Glyphs::new(names.iter().map(|name| (*name).to_owned()).collect()).unwrap();
        let mut sets = Sets::default();
        let all = sets.intern((0..names.len() as Sym).collect());
        Ctx::new(glyphs, sets, all)
    }

    /// `test_a_piece_that_drops_zwnj_from_a_nearer_slot_does_not_reassemble`: pieces that partition a plan rule's tuples reassemble, unless one drops `uni200C` from a slot short of the farthest on its side.
    #[test]
    fn a_piece_that_drops_zwnj_from_a_nearer_slot_does_not_reassemble() {
        let mut ctx = context(&["A", "A.alt1", "B", "C", "D", "uni200C"]);
        assert_eq!(ctx.zwnj, 5);
        let (zwnj_or_b, wide) = (ctx.sets.intern(vec![2, 5]), ctx.sets.intern(vec![2, 3, 5]));
        let (rest, after) = (ctx.sets.intern(vec![3]), ctx.sets.intern(vec![4]));
        let outcome = Some(1);
        let problem = reassemble(
            &ctx,
            "A",
            &[(vec![], vec![zwnj_or_b, wide, after], outcome)],
            &[
                (vec![], vec![zwnj_or_b, rest, after], outcome),
                (vec![], vec![zwnj_or_b, zwnj_or_b, after], outcome),
            ],
        )
        .unwrap()
        .unwrap();
        assert!(
            problem.starts_with("A font rule 0, a piece of plan rule 0, "),
            "{problem}"
        );
        assert!(
            problem.contains("lacks uni200C in its lookahead slot 2 of 3"),
            "{problem}"
        );
        assert_eq!(
            reassemble(
                &ctx,
                "A",
                &[(vec![], vec![zwnj_or_b, wide], outcome)],
                &[
                    (vec![], vec![zwnj_or_b, rest], outcome),
                    (vec![], vec![zwnj_or_b, zwnj_or_b], outcome)
                ],
            )
            .unwrap(),
            None
        );
        let short = reassemble(
            &ctx,
            "A",
            &[(vec![], vec![wide], outcome)],
            &[(vec![], vec![rest], outcome)],
        )
        .unwrap()
        .unwrap();
        assert_eq!(
            short,
            "A font rule 0 covers 1 of the 3 contexts of plan rule 0, [] [{B C uni200C}] -> A.alt1"
        );
    }

    /// Each headroom under the floor is one named divergence, the subtable offsets' first, and a raised floor finds both in a budget the shipped floor passes.
    #[test]
    fn a_headroom_under_the_floor_is_a_divergence() {
        let words: [u16; 10] = [1, 0, 0, 0, 10, 1, 4, 6, 0, 2];
        let mut data: Vec<u8> = words.iter().flat_map(|word| word.to_be_bytes()).collect();
        data.extend([0, 100, 1, 44]);
        let budget = gsub_offset_budget(&data).unwrap();
        assert!(
            under_the_floor(&budget, crate::readback::SUBTABLE_OFFSET_HEADROOM_FLOOR).is_empty()
        );
        assert_eq!(
            under_the_floor(&budget, 65_536),
            [
                "gsub budget: subtable offset headroom 65,235 bytes in lookup 0, under the 65,536-byte floor",
                "gsub budget: lookup offset headroom 65,531 bytes, under the 65,536-byte floor",
            ]
        );
    }

    /// A glyph whose plan rules all lack a lookahead names no follower, so with no outer rule at all it lacks only the outer rule with no lookahead, and that is the one problem the glyph's buckets report.
    #[test]
    fn a_glyph_whose_plan_rules_all_lack_a_lookahead_with_no_outer_rule() {
        let mut ctx = context(&["A", "A.alt1", "A.alt2", "B"]);
        let before = ctx.sets.intern(vec![3]);
        let want: Vec<Triple> = vec![(vec![before], vec![], Some(1)), (vec![], vec![], Some(2))];
        let mut outcomes = Outcomes(HashMap::default());
        let found = check_glyph_buckets(&mut ctx, &mut outcomes, 0, &want, &[], &[]).unwrap();
        assert_eq!(
            found,
            (
                Some(
                    "A has no outer rule without lookahead for its 2 plan rules with none"
                        .to_owned()
                ),
                0,
                0
            )
        );
        assert!(ctx.divergences.is_empty());
    }

    /// The raw budget reads the LookupList's offsets and each lookup's subtable offsets; a table too short for a header reports full headroom.
    #[test]
    fn the_budget_reads_the_raw_offsets() {
        let budget = gsub_offset_budget(&[0; 4]).unwrap();
        assert_eq!(
            (budget.lookups, budget.subtable_offset_headroom),
            (0, 65_535)
        );
        // A header whose LookupList at 10 holds one lookup at offset 4, with two subtables at offsets 100 and 300.
        let words: [u16; 10] = [1, 0, 0, 0, 10, 1, 4, 6, 0, 2];
        let mut data: Vec<u8> = words.iter().flat_map(|word| word.to_be_bytes()).collect();
        data.extend([0, 100, 1, 44]);
        let budget = gsub_offset_budget(&data).unwrap();
        assert_eq!(budget.lookups, 1);
        assert_eq!(budget.subtables, 2);
        assert_eq!(budget.lookuplist_offset_headroom, 65_531);
        assert_eq!(budget.subtable_offset_headroom, 65_235);
        assert_eq!(budget.tightest_lookup_index, Some(0));
    }
}
