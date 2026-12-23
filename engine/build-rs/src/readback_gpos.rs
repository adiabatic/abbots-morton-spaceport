//! Read-back of GPOS, of the lookups the plan does not own and of the variation sequences ([`crate::readback`], whose module docs say what each establishes): the GPOS feature list, the cursive registrations, the kern lookup, the anchorless copies, the cosmetic registrations, the foreign lookups and the variation sequences.
//!
//! Where the kern check walks the leading glyphs of one rule, it walks them in name order; only the order of two messages about one rule's uncovered leading glyphs can depend on that order.

use ams_kernel::hash::{HashMap, HashSet};

use crate::otf::{Layout, Lookup, Pair, Subtable, Sym};
use crate::pyjson::{Json, repr_list, repr_text};
use crate::readback::keep_last;
use crate::readback::{
    BOUNDARY_GLYPHS, Ctx, FOREIGN_GPOS_FEATURES, FOREIGN_GSUB_FEATURES, Font, Indices,
    KERN_FEATURE, NAMER_DOT_GLYPHS, Plan, Point, Registration, SetId, chain_rows, class_sets,
    int_list, intersect, lookup_at, plan_gsub_tags,
};

/// `repr` of an anchor, `(x, y)` or `None`.
fn anchor_repr(anchor: Option<Point>) -> String {
    anchor.map_or_else(|| "None".to_owned(), |(x, y)| format!("({x}, {y})"))
}

/// `repr` of a registration, `((x, y), None)`.
fn registration_repr(registration: &Registration) -> String {
    format!(
        "({}, {})",
        anchor_repr(registration.0),
        anchor_repr(registration.1)
    )
}

/// The GPOS feature list registers `curs`, and `kern` exactly when the plan has a kern rule, beside the foreign features.
fn check_gpos_feature_list(ctx: &mut Ctx, gpos: &Layout, kerned: bool) -> bool {
    let tags: Vec<&str> = gpos
        .features
        .iter()
        .map(|feature| feature.tag.as_str())
        .collect();
    let expected: &[&str] = if kerned {
        &["curs", KERN_FEATURE]
    } else {
        &["curs"]
    };
    let expected_held = expected.iter().all(|tag| tags.contains(tag));
    let allowed = tags
        .iter()
        .all(|tag| expected.contains(tag) || FOREIGN_GPOS_FEATURES.contains(tag));
    let mut sorted = tags.clone();
    sorted.sort_unstable();
    if !expected_held || !allowed || tags != sorted {
        ctx.diverge(format!(
            "feature list: GPOS registers {}, expected {}, beside any of {}, sorted",
            repr_list(&tags),
            expected.join(" and "),
            repr_list(&FOREIGN_GPOS_FEATURES)
        ));
        return false;
    }
    true
}

/// Each height's `curs` lookup registers exactly the plan's anchors, in height order: one lookup for every height the plan has a registration at, whichever height it is, since the emission keeps no height back ([`crate::emit_gpos`] refuses one it writes no lookup for).
pub fn check_cursive(ctx: &mut Ctx, gpos: &Layout, plan: &Plan) -> Result<Json, String> {
    let mut counts: Vec<(String, Json)> = Vec::new();
    if !check_gpos_feature_list(ctx, gpos, !plan.kern.is_empty()) {
        return Ok(Json::Object(counts));
    }
    let indices = Indices::of(gpos);
    let curs = indices.get("curs").to_vec();
    let registered = |y: i64| {
        plan.cursive
            .iter()
            .find(|(held, _)| *held == y)
            .map(|(_, registrations)| registrations)
            .filter(|registrations| !registrations.is_empty())
    };
    let mut heights: Vec<i64> = plan
        .cursive
        .iter()
        .map(|(y, _)| *y)
        .filter(|y| registered(*y).is_some())
        .collect();
    heights.sort_unstable();
    if curs.len() != heights.len() {
        ctx.diverge(format!(
            "curs registration: curs carries {} lookups {}, expected one per anchored height {}",
            curs.len(),
            int_list(&curs),
            int_list(&heights)
        ));
        return Ok(Json::Object(counts));
    }
    let mut sorted = curs.clone();
    sorted.sort_unstable();
    if curs != sorted {
        ctx.diverge(format!(
            "lookup order: curs lookups are {}, expected them in definition order",
            int_list(&curs)
        ));
    }
    for (y, index) in heights.iter().zip(&curs) {
        let stage = format!("cursive y{y}");
        let expected: HashMap<Sym, Registration> = registered(*y)
            .expect("an anchored height")
            .iter()
            .copied()
            .collect();
        let subtables: &[Subtable] = lookup_at(&gpos.lookups, i64::from(*index))
            .map_or(&[], |lookup| lookup.subtables.as_slice());
        let [Subtable::CursivePos { coverage, records }] = subtables else {
            let kinds: Vec<&str> = subtables.iter().map(Subtable::kind).collect();
            ctx.diverge(format!(
                "{stage}: lookup {index} holds {}, expected one CursivePos",
                repr_list(&kinds)
            ));
            continue;
        };
        if coverage.len() != records.len() {
            ctx.diverge(format!(
                "{stage}: {} covered glyphs against {} entry/exit records",
                coverage.len(),
                records.len()
            ));
            continue;
        }
        let mut got: HashMap<Sym, Registration> = HashMap::default();
        for (glyph, (entry, exit)) in coverage.iter().zip(records) {
            let point =
                |anchor: &Option<(i16, i16)>| anchor.map(|(x, y)| (i64::from(x), i64::from(y)));
            got.insert(*glyph, (point(entry), point(exit)));
        }
        counts.push((format!("y{y}"), Json::count(got.len())));
        if got == expected {
            continue;
        }
        let missing = ctx.sorted(
            expected
                .keys()
                .copied()
                .filter(|glyph| !got.contains_key(glyph)),
        );
        let extra = ctx.sorted(
            got.keys()
                .copied()
                .filter(|glyph| !expected.contains_key(glyph)),
        );
        if !missing.is_empty() || !extra.is_empty() {
            ctx.diverge(format!(
                "{stage}: {} registrations, expected {}; missing {}, unplanned {}",
                got.len(),
                expected.len(),
                ctx.names(&missing[..missing.len().min(5)]),
                ctx.names(&extra[..extra.len().min(5)])
            ));
        }
        let moved = ctx.sorted(got.keys().copied().filter(|glyph| {
            expected
                .get(glyph)
                .is_some_and(|wanted| *wanted != got[glyph])
        }));
        for glyph in moved.into_iter().take(5) {
            ctx.diverge(format!(
                "{stage}: {} is anchored {}, expected {}",
                ctx.name(glyph),
                registration_repr(&got[&glyph]),
                registration_repr(&expected[&glyph])
            ));
        }
    }
    Ok(Json::Object(counts))
}

/// The `kern` lookups after every `curs` lookup and those before every one, the ones among them a divergence when `report`. In a font with no `curs` lookup they are the plan's when it plans a kern, and the Latin ones otherwise.
fn kern_partition(ctx: &mut Ctx, gpos: &Layout, plan: &Plan, report: bool) -> (Vec<u16>, Vec<u16>) {
    let indices = Indices::of(gpos);
    let curs = indices.get("curs");
    let kern = indices.get(KERN_FEATURE).to_vec();
    let (Some(first), Some(last)) = (curs.iter().min(), curs.iter().max()) else {
        return if plan.kern.is_empty() {
            (Vec::new(), kern)
        } else {
            (kern, Vec::new())
        };
    };
    let planned: Vec<u16> = kern.iter().copied().filter(|index| index > last).collect();
    let latin: Vec<u16> = kern.iter().copied().filter(|index| index < first).collect();
    let mut stray: Vec<u16> = kern
        .iter()
        .copied()
        .filter(|index| !planned.contains(index) && !latin.contains(index))
        .collect();
    stray.sort_unstable();
    stray.dedup();
    if report && !stray.is_empty() {
        ctx.diverge(format!(
            "lookup order: kern lookups {} sit among the curs lookups {}, neither before them with the Latin features nor after them with the plan's",
            int_list(&stray),
            int_list(curs)
        ));
    }
    (planned, latin)
}

/// The Latin lookups of `kern` ([`kern_partition`]).
pub fn latin_kern(ctx: &mut Ctx, gpos: &Layout, plan: &Plan) -> Vec<u16> {
    kern_partition(ctx, gpos, plan, false).1
}

/// The x-advance a single-adjustment lookup gives each glyph, the first subtable to cover a glyph giving it, or none unless every subtable is one that sets the x-advance alone.
fn single_values(lookup: &Lookup) -> Option<HashMap<Sym, i64>> {
    if lookup.subtables.is_empty() {
        return None;
    }
    let mut values: HashMap<Sym, i64> = HashMap::default();
    for subtable in &lookup.subtables {
        let Subtable::SinglePos {
            format,
            value_format: 0x0004,
            coverage,
            values: held,
        } = subtable
        else {
            return None;
        };
        let advance =
            |value: &Option<crate::otf::Value>| i64::from(value.map_or(0, |value| value.x_advance));
        if *format == 1 {
            for glyph in coverage {
                values.entry(*glyph).or_insert_with(|| advance(&held[0]));
            }
        } else {
            for (glyph, value) in coverage.iter().zip(held) {
                values.entry(*glyph).or_insert_with(|| advance(value));
            }
        }
    }
    Some(values)
}

/// The glyphs any cursive subtable gives an entry anchor, and those it gives an exit anchor.
fn anchored_glyphs(gpos: &Layout) -> (HashSet<Sym>, HashSet<Sym>) {
    let (mut entries, mut exits) = (HashSet::default(), HashSet::default());
    for lookup in &gpos.lookups {
        for subtable in &lookup.subtables {
            if let Subtable::CursivePos { coverage, records } = subtable {
                for (glyph, (entry, exit)) in coverage.iter().zip(records) {
                    if entry.is_some() {
                        entries.insert(*glyph);
                    }
                    if exit.is_some() {
                        exits.insert(*glyph);
                    }
                }
            }
        }
    }
    (entries, exits)
}

/// The first five pairs of a relation, each as `first|second=value`.
fn relation_text(ctx: &Ctx, pairs: &[((Sym, Sym), i64)]) -> String {
    let items: Vec<String> = pairs
        .iter()
        .take(5)
        .map(|((lead, follow), value)| format!("{}|{}={value}", ctx.name(*lead), ctx.name(*follow)))
        .collect();
    items.join(", ")
}

/// The name the emission gives the lookup that moves an advance by `value` ([`crate::emit_gpos`]).
fn value_lookup_name(value: i64) -> String {
    format!(
        "qs_kern_value_{}{}",
        if value < 0 { 'm' } else { 'p' },
        value.unsigned_abs()
    )
}

/// A kern relation: (first glyph, second glyph) to the value it kerns by.
type Relation = HashMap<(Sym, Sym), i64>;

/// The kern lookup gives exactly the plan's (first glyph, second glyph) to value relation, adjacent and across one ZWNJ, and cannot move a join.
pub fn check_kern(ctx: &mut Ctx, gpos: &Layout, plan: &Plan) -> Result<Json, String> {
    let stage = "kern";
    let (kern_indices, _latin) = kern_partition(ctx, gpos, plan, false);
    if plan.kern.is_empty() {
        if !kern_indices.is_empty() {
            ctx.diverge(format!(
                "{stage}: the kern feature carries lookups {} after the curs lookups, but the plan has no kern rule",
                int_list(&kern_indices)
            ));
        }
        return Ok(Json::Object(Vec::new()));
    }
    let indices = Indices::of(gpos);
    let [index] = kern_indices[..] else {
        ctx.diverge(format!(
            "{stage}: the kern feature carries lookups {} after the curs lookups, expected exactly one",
            int_list(&kern_indices)
        ));
        return Ok(Json::Object(Vec::new()));
    };
    let curs = indices.get("curs");
    if curs.iter().max().is_some_and(|last| index <= *last) {
        ctx.diverge(format!(
            "lookup order: the kern lookup is {index}, but curs lookups {} are defined after it",
            int_list(curs)
        ));
    }
    let lookups = &gpos.lookups;
    let Some(lookup) = lookup_at(lookups, i64::from(index)) else {
        ctx.diverge(format!(
            "{stage}: registered as lookup {index}, which the lookup list does not hold"
        ));
        return Ok(Json::Object(Vec::new()));
    };
    let (rows, problems) = chain_rows(ctx, lookup)?;
    for problem in &problems {
        ctx.diverge(format!("{stage}: {problem}"));
    }
    if !problems.is_empty() {
        return Ok(Json::Object(Vec::new()));
    }
    let registered: HashSet<u16> = indices
        .iter()
        .flat_map(|(_, found)| found.iter().copied())
        .collect();
    let zwnj_slot = ctx.singleton(ctx.zwnj);
    let mut value_maps: HashMap<u16, Option<HashMap<Sym, i64>>> = HashMap::default();
    let mut value_order: Vec<u16> = Vec::new();
    let mut adjacent: Relation = HashMap::default();
    let mut across: Relation = HashMap::default();
    let mut adjusted: HashSet<Sym> = HashSet::default();
    let mut followers: HashSet<Sym> = HashSet::default();
    let (mut adjacent_rules, mut one_zwnj_rules) = (0, 0);
    for (row_index, row) in rows.iter().enumerate() {
        let (one_zwnj, follow) = match row.lookahead[..] {
            [follow] => (false, follow),
            [zwnj, follow] if zwnj == zwnj_slot => (true, follow),
            _ => {
                ctx.diverge(format!(
                    "{stage}: rule {row_index} reads {} after its input, which is neither a following glyph nor uni200C and one",
                    ctx.slots_text(&row.lookahead)
                ));
                continue;
            }
        };
        if !row.backtrack.is_empty()
            || row.input.len() != 1
            || row.records.len() != 1
            || row.records[0].0 != 0
        {
            ctx.diverge(format!(
                "{stage}: rule {row_index} is not one input glyph adjusted by one value lookup with no backtrack"
            ));
            continue;
        }
        let value_index = row.records[0].1;
        if registered.contains(&value_index) {
            ctx.diverge(format!(
                "{stage}: rule {row_index} invokes lookup {value_index}, which a feature registers"
            ));
        }
        if let std::collections::hash_map::Entry::Vacant(entry) = value_maps.entry(value_index) {
            value_order.push(value_index);
            entry.insert(lookup_at(lookups, i64::from(value_index)).and_then(single_values));
        }
        let Some(values) = value_maps[&value_index].as_ref() else {
            ctx.diverge(format!(
                "{stage}: rule {row_index} invokes lookup {value_index}, which is not a single adjustment of the x-advance"
            ));
            continue;
        };
        if one_zwnj {
            one_zwnj_rules += 1;
        } else {
            adjacent_rules += 1;
        }
        let follow_glyphs = ctx.sets.get(follow).to_vec();
        followers.extend(follow_glyphs.iter().copied());
        let relation = if one_zwnj { &mut across } else { &mut adjacent };
        for lead in ctx.sorted(ctx.sets.get(row.input[0]).to_vec()) {
            adjusted.insert(lead);
            let Some(value) = values.get(&lead) else {
                ctx.diverge(format!(
                    "{stage}: rule {row_index} adjusts {}, which its value lookup {value_index} does not cover",
                    ctx.name(lead)
                ));
                continue;
            };
            for glyph in &follow_glyphs {
                relation.entry((lead, *glyph)).or_insert(*value);
            }
        }
    }
    let expected = plan.kern_relation();
    let order = |ctx: &Ctx, pairs: &mut Vec<((Sym, Sym), i64)>| {
        pairs.sort_by(
            |((one_lead, one_follow), one_value), ((other_lead, other_follow), other_value)| {
                ctx.name(*one_lead)
                    .cmp(ctx.name(*other_lead))
                    .then_with(|| ctx.name(*one_follow).cmp(ctx.name(*other_follow)))
                    .then(one_value.cmp(other_value))
            },
        );
    };
    for (shape, relation) in [("adjacent", &adjacent), ("one-zwnj", &across)] {
        if *relation == expected {
            continue;
        }
        let mut missing: Vec<((Sym, Sym), i64)> = expected
            .iter()
            .filter(|(pair, _)| !relation.contains_key(pair))
            .map(|(pair, value)| (*pair, *value))
            .collect();
        let mut extra: Vec<((Sym, Sym), i64)> = relation
            .iter()
            .filter(|(pair, _)| !expected.contains_key(pair))
            .map(|(pair, value)| (*pair, *value))
            .collect();
        let mut moved: Vec<((Sym, Sym), i64)> = relation
            .iter()
            .filter(|(pair, value)| expected.get(pair).is_some_and(|wanted| wanted != *value))
            .map(|(pair, value)| (*pair, *value))
            .collect();
        order(ctx, &mut missing);
        order(ctx, &mut extra);
        order(ctx, &mut moved);
        ctx.diverge(format!(
            "{stage} ({shape}): {} kerned pairs, expected {}; missing {}; unplanned {}; other values {}",
            relation.len(),
            expected.len(),
            relation_text(ctx, &missing),
            relation_text(ctx, &extra),
            relation_text(ctx, &moved)
        ));
    }
    let (entries, exits) = anchored_glyphs(gpos);
    let exiting: Vec<Sym> = adjusted
        .iter()
        .copied()
        .filter(|glyph| exits.contains(glyph))
        .collect();
    if !exiting.is_empty() {
        ctx.diverge(format!(
            "{stage}: the lookup adjusts glyphs with an exit anchor, which could move a join: {}",
            ctx.sorted_names(exiting, 5)
        ));
    }
    let entering: Vec<Sym> = followers
        .iter()
        .copied()
        .filter(|glyph| *glyph != ctx.zwnj && entries.contains(glyph))
        .collect();
    if !entering.is_empty() {
        ctx.diverge(format!(
            "{stage}: the lookup reads glyphs with an entry anchor after an adjusted glyph, which could move a join: {}",
            ctx.sorted_names(entering, 5)
        ));
    }
    let values: Vec<Json> = plan
        .kern_values()
        .into_iter()
        .map(|value| Json::Str(value_lookup_name(value)))
        .collect();
    Ok(Json::Object(vec![
        ("rules".to_owned(), Json::count(rows.len())),
        ("adjacent_rules".to_owned(), Json::count(adjacent_rules)),
        ("one_zwnj_rules".to_owned(), Json::count(one_zwnj_rules)),
        ("value_lookups".to_owned(), Json::count(value_order.len())),
        ("pairs".to_owned(), Json::count(adjacent.len())),
        ("values".to_owned(), Json::List(values)),
    ]))
}

/// The copies without a cursive anchor.
pub fn check_anchorless_copies(ctx: &mut Ctx, gpos: &Layout, copies: &[Sym]) -> usize {
    let mut copies = copies.to_vec();
    copies.sort_unstable();
    copies.dedup();
    let mut anchored: HashSet<Sym> = HashSet::default();
    for (index, lookup) in gpos.lookups.iter().enumerate() {
        for subtable in &lookup.subtables {
            let Subtable::CursivePos { coverage, .. } = subtable else {
                continue;
            };
            let hit: Vec<Sym> = coverage
                .iter()
                .copied()
                .filter(|glyph| copies.binary_search(glyph).is_ok())
                .collect();
            if !hit.is_empty() {
                anchored.extend(hit.iter().copied());
                ctx.diverge(format!(
                    "isolation: GPOS lookup {index} registers cursive anchors on copies {}",
                    ctx.sorted_names(hit, 5)
                ));
            }
        }
    }
    copies
        .iter()
        .filter(|glyph| !anchored.contains(glyph))
        .count()
}

/// Each glyph's cursive subtables, as (lookup index, has an entry anchor, has an exit anchor).
type Coverage = HashMap<Sym, Vec<(usize, bool, bool)>>;

/// For each glyph of `names`, every cursive subtable covering it, as (lookup index, has an entry anchor, has an exit anchor).
fn cursive_coverage(gpos: &Layout, names: &[Sym]) -> Result<Coverage, String> {
    let mut found: Coverage = names.iter().map(|name| (*name, Vec::new())).collect();
    for (index, lookup) in gpos.lookups.iter().enumerate() {
        for subtable in &lookup.subtables {
            let Subtable::CursivePos { coverage, records } = subtable else {
                continue;
            };
            for (position, glyph) in coverage.iter().enumerate() {
                if let Some(held) = found.get_mut(glyph) {
                    let (entry, exit) = records.get(position).ok_or_else(|| {
                        format!("GPOS lookup {index} covers more glyphs than it holds entry and exit records for")
                    })?;
                    held.push((index, entry.is_some(), exit.is_some()));
                }
            }
        }
    }
    Ok(found)
}

/// The copies checked.
pub fn check_cosmetic_registrations(
    ctx: &mut Ctx,
    gpos: &Layout,
    plan: &Plan,
) -> Result<usize, String> {
    let stage = "cosmetic";
    let pairs: Vec<(Sym, Sym)> = keep_last(
        plan.cosmetic_lines
            .iter()
            .flat_map(|(_, lines)| lines.iter().copied()),
    );
    let names: Vec<Sym> = pairs
        .iter()
        .flat_map(|(source, copy)| [*source, *copy])
        .collect();
    let coverage = cursive_coverage(gpos, &names)?;
    let mut sorted = pairs.clone();
    sorted.sort_by(|one, other| ctx.name(one.0).cmp(ctx.name(other.0)));
    for (source, copy) in sorted {
        for name in [source, copy] {
            let anchored: Vec<usize> = coverage[&name]
                .iter()
                .filter(|(_, entry, exit)| *entry || *exit)
                .map(|(index, _, _)| *index)
                .collect();
            if !anchored.is_empty() {
                ctx.diverge(format!(
                    "{stage}: GPOS lookups {} give {} a cursive anchor, so it is not an unjoined glyph",
                    int_list(&anchored),
                    ctx.name(name)
                ));
            }
        }
        let lookups_of = |glyph: Sym| -> Vec<usize> {
            coverage[&glyph]
                .iter()
                .map(|(index, _, _)| *index)
                .collect()
        };
        let (copy_lookups, source_lookups) = (lookups_of(copy), lookups_of(source));
        if copy_lookups != source_lookups {
            ctx.diverge(format!(
                "{stage}: {} is covered by cursive lookups {} but {} by {}",
                ctx.name(copy),
                int_list(&copy_lookups),
                ctx.name(source),
                int_list(&source_lookups)
            ));
        }
    }
    Ok(pairs.len())
}

/// Every `qs` glyph of the font, and its boundary glyphs and namer dot pair.
fn rune_owned(ctx: &Ctx, plan: &Plan) -> Vec<Sym> {
    let dots: Vec<String> = match plan.namer_dot_stage {
        Some((dot, lowered, _)) => vec![ctx.name(dot).to_owned(), ctx.name(lowered).to_owned()],
        None => NAMER_DOT_GLYPHS
            .iter()
            .map(|name| (*name).to_owned())
            .collect(),
    };
    let order = u32::try_from(ctx.glyphs.order_len()).expect("fewer than 2^32 glyphs");
    (0..order)
        .filter(|glyph| {
            let name = ctx.name(*glyph);
            name.starts_with("qs")
                || BOUNDARY_GLYPHS.contains(&name)
                || dots.iter().any(|dot| dot == name)
        })
        .collect()
}

/// The lookups the roots reach, directly or through the rules of a contextual lookup.
fn reach(lookups: &[Lookup], roots: &[u16]) -> Vec<usize> {
    let mut seen: HashSet<usize> = HashSet::default();
    let mut queue: Vec<usize> = roots.iter().map(|root| usize::from(*root)).collect();
    while let Some(index) = queue.pop() {
        if index >= lookups.len() || !seen.insert(index) {
            continue;
        }
        queue.extend(lookups[index].invoked().into_iter().map(usize::from));
    }
    let mut found: Vec<usize> = seen.into_iter().collect();
    found.sort_unstable();
    found
}

/// The foreign lookups, those the foreign roots reach and the planned ones do not.
fn partition(
    ctx: &mut Ctx,
    table: &Layout,
    plan_roots: &[u16],
    foreign_roots: &[u16],
    label: &str,
) -> Vec<usize> {
    let planned = reach(&table.lookups, plan_roots);
    let foreign = reach(&table.lookups, foreign_roots);
    let shared: Vec<usize> = planned
        .iter()
        .copied()
        .filter(|index| foreign.binary_search(index).is_ok())
        .collect();
    if !shared.is_empty() {
        ctx.diverge(format!(
            "foreign lookups: {label} lookups {} are reached by both a planned and a foreign feature",
            int_list(&shared[..shared.len().min(5)])
        ));
    }
    let orphans: Vec<usize> = (0..table.lookups.len())
        .filter(|index| {
            planned.binary_search(index).is_err() && foreign.binary_search(index).is_err()
        })
        .collect();
    if !orphans.is_empty() {
        ctx.diverge(format!(
            "foreign lookups: {label} lookups {} are reached by no feature",
            int_list(&orphans[..orphans.len().min(5)])
        ));
    }
    if let (Some(first_planned), Some(last_foreign)) = (planned.first(), foreign.last())
        && last_foreign > first_planned
    {
        ctx.diverge(format!(
            "lookup order: {label} foreign lookup {last_foreign} is defined after the plan's lookup {first_planned}, so the Latin features no longer come first"
        ));
    }
    foreign
        .into_iter()
        .filter(|index| planned.binary_search(index).is_err())
        .collect()
}

/// Every glyph a non-contextual GSUB subtable reads or writes, or none for a contextual one.
fn substituted(subtable: &Subtable) -> Option<Vec<Sym>> {
    match subtable {
        Subtable::SingleSubst(pairs) => {
            Some(pairs.iter().flat_map(|(from, to)| [*from, *to]).collect())
        }
        Subtable::MultipleSubst(sequences) => Some(
            sequences
                .iter()
                .flat_map(|(from, to)| std::iter::once(*from).chain(to.iter().copied()))
                .collect(),
        ),
        Subtable::AlternateSubst(sets) => Some(
            sets.iter()
                .flat_map(|(glyph, alternates)| {
                    std::iter::once(*glyph).chain(alternates.iter().copied())
                })
                .collect(),
        ),
        Subtable::LigatureSubst(sets) => Some(
            sets.iter()
                .flat_map(|(first, ligatures)| {
                    ligatures.iter().flat_map(move |ligature| {
                        std::iter::once(*first)
                            .chain(ligature.components.iter().copied())
                            .chain(std::iter::once(ligature.glyph))
                    })
                })
                .collect(),
        ),
        _ => None,
    }
}

/// The (first glyphs, second glyphs) of every pair a pair adjustment moves.
fn moved_pairs(ctx: &mut Ctx, pair: &Pair) -> Vec<(Vec<Sym>, Vec<Sym>)> {
    let mut pairs = Vec::new();
    match pair {
        Pair::Glyphs { coverage, sets } => {
            for (first, set) in coverage.iter().zip(sets) {
                let seconds: Vec<Sym> = set
                    .iter()
                    .filter(|(_, one, two)| {
                        one.is_some_and(|value| value.moves())
                            || two.is_some_and(|value| value.moves())
                    })
                    .map(|(second, _, _)| *second)
                    .collect();
                if !seconds.is_empty() {
                    pairs.push((vec![*first], seconds));
                }
            }
        }
        Pair::Classes {
            coverage,
            first,
            second,
            moving,
        } => {
            let covered = ctx.sets.intern(coverage.clone());
            let firsts = class_sets(ctx, first, Some(covered));
            let all = ctx.all;
            let seconds = class_sets(ctx, second, Some(all));
            for (class1, class2, ..) in moving {
                let lead = firsts.get(class1).map_or_else(Vec::new, |set| {
                    intersect(ctx.sets.get(*set), ctx.sets.get(covered))
                });
                let follow = seconds
                    .get(class2)
                    .map_or_else(Vec::new, |set| ctx.sets.get(*set).to_vec());
                pairs.push((lead, follow));
            }
        }
    }
    pairs
}

/// The glyphs a single-adjustment lookup moves, or none unless every subtable is a single adjustment.
fn single_movers(lookup: &Lookup) -> Option<Vec<Sym>> {
    let mut moved = Vec::new();
    for subtable in &lookup.subtables {
        let Subtable::SinglePos {
            format,
            coverage,
            values,
            ..
        } = subtable
        else {
            return None;
        };
        if *format == 1 {
            if values[0].is_some_and(|value| value.moves()) {
                moved.extend(coverage.iter().copied());
            }
        } else {
            moved.extend(
                coverage
                    .iter()
                    .zip(values)
                    .filter(|(_, value)| value.is_some_and(|value| value.moves()))
                    .map(|(glyph, _)| *glyph),
            );
        }
    }
    moved.sort_unstable();
    moved.dedup();
    Some(moved)
}

/// No foreign GPOS lookup moves a pair of two rune-owned glyphs, `space` and the ZWNJ among them, which stand between runes as well as between Latin letters: a Latin rule that kerns a rune before `space`, or `space` before itself, would respace Quikscript text.
fn check_foreign_gpos(
    ctx: &mut Ctx,
    gpos: &Layout,
    roots: &[u16],
    owned: &[Sym],
) -> Result<(), String> {
    let stage = "foreign lookups";
    let lookups = &gpos.lookups;
    let mut roots: Vec<u16> = roots.to_vec();
    roots.sort_unstable();
    roots.dedup();
    let owns = |glyph: &Sym| owned.binary_search(glyph).is_ok();
    for index in roots {
        let lookup = lookups.get(usize::from(index)).ok_or_else(|| {
            format!("a GPOS feature registers lookup {index}, which the lookup list does not hold")
        })?;
        for subtable in &lookup.subtables {
            match subtable {
                Subtable::SinglePos { .. } => {
                    let hit: Vec<Sym> = single_movers(lookup)
                        .unwrap_or_default()
                        .into_iter()
                        .filter(owns)
                        .collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: GPOS lookup {index} moves rune-owned glyphs {} before any glyph",
                            ctx.sorted_names(hit, 5)
                        ));
                    }
                    break;
                }
                Subtable::PairPos(pair) => {
                    for (firsts, seconds) in moved_pairs(ctx, pair) {
                        let lead = ctx.sorted(firsts.into_iter().filter(owns));
                        let follow = ctx.sorted(seconds.into_iter().filter(owns));
                        if let (Some(lead), Some(follow)) = (lead.first(), follow.first()) {
                            ctx.diverge(format!(
                                "{stage}: GPOS lookup {index} kerns rune-owned pairs such as {}|{}, which only the plan's kern lookup may: Quikscript text holds both glyphs, so a Latin kern rule of glyph_data/ that takes in the two respaces it; leave one of them out of the rule (`except_left` and `except_right` do)",
                                ctx.name(*lead),
                                ctx.name(*follow)
                            ));
                            break;
                        }
                    }
                }
                Subtable::MarkPos { marks, bases, .. } => {
                    let mark_hit: Vec<Sym> = marks.iter().copied().filter(owns).collect();
                    let base_hit: Vec<Sym> = bases.iter().copied().filter(owns).collect();
                    if !mark_hit.is_empty() && !base_hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: GPOS lookup {index} attaches rune-owned marks {} to rune-owned glyphs {}",
                            ctx.sorted_names(mark_hit, 5),
                            ctx.sorted_names(base_hit, 5)
                        ));
                    }
                }
                Subtable::CursivePos { coverage, .. } => {
                    let hit: Vec<Sym> = coverage.iter().copied().filter(owns).collect();
                    if !hit.is_empty() {
                        ctx.diverge(format!(
                            "{stage}: GPOS lookup {index} gives rune-owned glyphs {} cursive anchors",
                            ctx.sorted_names(hit, 5)
                        ));
                    }
                }
                Subtable::ContextPos(_) | Subtable::ChainPos(_) => {
                    let (rows, problems) = chain_rows(ctx, lookup)?;
                    for problem in problems {
                        ctx.diverge(format!("{stage}: GPOS lookup {index} {problem}"));
                    }
                    for (row_index, row) in rows.iter().enumerate() {
                        for (sequence, target) in &row.records {
                            let Some(movers) =
                                lookup_at(lookups, i64::from(*target)).and_then(single_movers)
                            else {
                                ctx.diverge(format!(
                                    "{stage}: GPOS lookup {index} rule {row_index} invokes lookup {target}, which is not a single adjustment"
                                ));
                                continue;
                            };
                            let sequence = usize::from(*sequence);
                            let moved: Vec<Sym> =
                                row.input.get(sequence).map_or_else(Vec::new, |slot| {
                                    intersect(ctx.sets.get(*slot), &movers)
                                        .into_iter()
                                        .filter(owns)
                                        .collect()
                                });
                            let after: &[Sym] = match row.input.get(sequence + 1) {
                                Some(slot) => ctx.sets.get(*slot),
                                None => ctx
                                    .sets
                                    .get(row.lookahead.first().copied().unwrap_or(ctx.all)),
                            };
                            let after: Vec<Sym> = after.iter().copied().filter(owns).collect();
                            if !moved.is_empty() && !after.is_empty() {
                                ctx.diverge(format!(
                                    "{stage}: GPOS lookup {index} rule {row_index} moves rune-owned glyphs {} before rune-owned glyphs {}",
                                    ctx.sorted_names(moved, 5),
                                    ctx.sorted_names(after, 5)
                                ));
                            }
                        }
                    }
                    break;
                }
                other => ctx.diverge(format!(
                    "{stage}: GPOS lookup {index} subtable is {}, which read-back does not check",
                    other.kind()
                )),
            }
        }
    }
    Ok(())
}

/// Each table's foreign lookup count and each foreign feature's registered lookup count.
pub fn check_foreign(ctx: &mut Ctx, font: &Font<'_>, plan: &Plan) -> Result<Json, String> {
    let owned = rune_owned(ctx, plan);
    let owns = |glyph: &Sym| owned.binary_search(glyph).is_ok();
    let mut counts: Vec<(String, Json)> = Vec::new();
    if let Some(gsub) = &font.gsub {
        let indices = Indices::of(gsub);
        let plan_roots: Vec<u16> = plan_gsub_tags(plan)
            .iter()
            .flat_map(|tag| indices.get(tag).to_vec())
            .collect();
        let foreign_roots: Vec<u16> = FOREIGN_GSUB_FEATURES
            .iter()
            .flat_map(|tag| indices.get(tag).to_vec())
            .collect();
        let foreign = partition(ctx, gsub, &plan_roots, &foreign_roots, "GSUB");
        for index in &foreign {
            for subtable in &gsub.lookups[*index].subtables {
                let Some(touched) = substituted(subtable) else {
                    continue;
                };
                let hit: Vec<Sym> = touched.into_iter().filter(owns).collect();
                if !hit.is_empty() {
                    ctx.diverge(format!(
                        "foreign lookups: GSUB lookup {index} substitutes rune-owned glyphs {}, which only the plan's lookups may",
                        ctx.sorted_names(hit, 5)
                    ));
                }
            }
        }
        counts.push(("gsub_lookups".to_owned(), Json::count(foreign.len())));
        for tag in FOREIGN_GSUB_FEATURES {
            if indices.has(tag) {
                counts.push((tag.to_owned(), Json::count(indices.get(tag).len())));
            }
        }
    }
    if let Some(gpos) = &font.gpos {
        let indices = Indices::of(gpos);
        let (planned_kern, latin_kern) = kern_partition(ctx, gpos, plan, true);
        let mut plan_roots: Vec<u16> = indices.get("curs").to_vec();
        plan_roots.extend(&planned_kern);
        let mut foreign_roots = latin_kern.clone();
        for tag in FOREIGN_GPOS_FEATURES {
            if tag != KERN_FEATURE {
                foreign_roots.extend(indices.get(tag));
            }
        }
        let foreign = partition(ctx, gpos, &plan_roots, &foreign_roots, "GPOS");
        check_foreign_gpos(ctx, gpos, &foreign_roots, &owned)?;
        counts.push(("gpos_lookups".to_owned(), Json::count(foreign.len())));
        counts.push(("kern".to_owned(), Json::count(latin_kern.len())));
        for tag in FOREIGN_GPOS_FEATURES {
            if tag != KERN_FEATURE && indices.has(tag) {
                counts.push((tag.to_owned(), Json::count(indices.get(tag).len())));
            }
        }
    }
    Ok(Json::Object(counts))
}

/// `repr` of a `{selector: {base: glyph}}` mapping.
fn sequences_repr(ctx: &Ctx, sequences: &[(i64, Vec<(i64, Sym)>)]) -> String {
    let items: Vec<String> = sequences
        .iter()
        .map(|(selector, mapping)| {
            let inner: Vec<String> = mapping
                .iter()
                .map(|(base, glyph)| format!("{base}: {}", repr_text(ctx.name(*glyph))))
                .collect();
            format!("{selector}: {{{}}}", inner.join(", "))
        })
        .collect();
    format!("{{{}}}", items.join(", "))
}

fn same_dict(one: &[(i64, Vec<(i64, Sym)>)], other: &[(i64, Vec<(i64, Sym)>)]) -> bool {
    let normal = |sequences: &[(i64, Vec<(i64, Sym)>)]| -> HashMap<i64, HashMap<i64, Sym>> {
        sequences
            .iter()
            .map(|(selector, mapping)| (*selector, mapping.iter().copied().collect()))
            .collect()
    };
    normal(one) == normal(other)
}

/// The cmap's format-14 subtable maps exactly the expected variation sequences and holds no default sequence, which the build never writes, and no stage of the plan and no cursive lookup names a glyph one selects.
pub fn check_variation_glyphs(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    expected: &[(i64, Vec<(i64, Sym)>)],
) -> Result<Json, String> {
    let stage = "variation sequences";
    let got: Vec<(i64, Vec<(i64, Sym)>)> = font
        .cmap
        .sequences
        .iter()
        .map(|(selector, mapping)| {
            (
                i64::from(*selector),
                mapping
                    .iter()
                    .map(|(base, glyph)| (i64::from(*base), *glyph))
                    .collect(),
            )
        })
        .collect();
    let want: Vec<(i64, Vec<(i64, Sym)>)> = keep_last(
        expected
            .iter()
            .filter(|(_, mapping)| !mapping.is_empty())
            .map(|(selector, mapping)| (*selector, keep_last(mapping.iter().copied()))),
    );
    if !same_dict(&got, &want) {
        ctx.diverge(format!(
            "{stage}: cmap format 14 maps {}, expected {}",
            sequences_repr(ctx, &got),
            sequences_repr(ctx, &want)
        ));
    }
    for (selector, ranges) in &font.cmap.defaults {
        let spans: Vec<String> = ranges
            .iter()
            .map(|(first, last)| {
                if first == last {
                    format!("U+{first:04X}")
                } else {
                    format!("U+{first:04X} to U+{last:04X}")
                }
            })
            .collect();
        ctx.diverge(format!(
            "{stage}: cmap format 14 gives selector U+{selector:04X} default sequences for {}, where the build writes none",
            spans.join(", ")
        ));
    }
    let mut glyphs: Vec<Sym> = want
        .iter()
        .flat_map(|(_, mapping)| mapping.iter().map(|(_, glyph)| *glyph))
        .collect();
    glyphs.sort_unstable();
    glyphs.dedup();
    let order = ctx.glyphs.order_len();
    let missing: Vec<Sym> = glyphs
        .iter()
        .copied()
        .filter(|glyph| *glyph as usize >= order)
        .collect();
    if !missing.is_empty() {
        ctx.diverge(format!(
            "{stage}: the font carries no glyph {}",
            ctx.sorted_names(missing, 5)
        ));
    }
    let mut named: HashSet<Sym> = HashSet::default();
    let mut slots: HashSet<SetId> = HashSet::default();
    for rule in &plan.settle_rules {
        named.extend([rule.input, rule.outcome]);
        slots.extend(rule.backtrack);
        slots.extend(rule.lookahead.iter().copied());
    }
    for row in &plan.formation_guarded_rows {
        named.extend(row.sequence.iter().copied());
        slots.extend(row.lookahead.iter().copied());
        named.extend(row.ligature);
    }
    for (sequence, ligature) in &plan.formation_plain {
        named.extend(sequence.iter().copied());
        named.insert(*ligature);
    }
    let maps = plan
        .marker_lines
        .iter()
        .chain(&plan.cosmetic_lines)
        .map(|(_, pairs)| pairs)
        .chain([&plan.ss10_input, &plan.locked_glyphs]);
    for pairs in maps {
        named.extend(pairs.iter().flat_map(|(from, to)| [*from, *to]));
    }
    let settled: Vec<Sym> = glyphs
        .iter()
        .copied()
        .filter(|glyph| {
            named.contains(glyph) || slots.iter().any(|slot| ctx.sets.contains(*slot, *glyph))
        })
        .collect();
    if !settled.is_empty() {
        ctx.diverge(format!(
            "{stage}: the plan's settlement, formation or substitutions name {}",
            ctx.sorted_names(settled, 5)
        ));
    }
    if let Some(gpos) = &font.gpos {
        let anchored: Vec<Sym> = cursive_coverage(gpos, &glyphs)?
            .into_iter()
            .filter(|(_, found)| !found.is_empty())
            .map(|(glyph, _)| glyph)
            .collect();
        if !anchored.is_empty() {
            ctx.diverge(format!(
                "{stage}: cursive lookups cover {}",
                ctx.sorted_names(anchored, 5)
            ));
        }
    }
    let sequences: usize = want.iter().map(|(_, mapping)| mapping.len()).sum();
    Ok(Json::Object(vec![
        ("sequences".to_owned(), Json::count(sequences)),
        ("glyphs".to_owned(), Json::count(glyphs.len())),
    ]))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The value lookups are named as the emission names them.
    #[test]
    fn value_lookups_are_named_by_sign_and_size() {
        assert_eq!(value_lookup_name(-150), "qs_kern_value_m150");
        assert_eq!(value_lookup_name(50), "qs_kern_value_p50");
        assert_eq!(value_lookup_name(0), "qs_kern_value_p0");
    }

    /// Anchors and registrations take Python's tuple `repr`.
    #[test]
    fn registrations_take_the_tuple_repr() {
        assert_eq!(registration_repr(&(Some((50, 0)), None)), "((50, 0), None)");
        assert_eq!(
            registration_repr(&(None, Some((-1, 300)))),
            "(None, (-1, 300))"
        );
    }

    /// A mark attachment's kinds are fontTools' class names.
    #[test]
    fn mark_attachments_are_named_as_fonttools_names_them() {
        use crate::otf::MarkKind;

        let subtable = Subtable::MarkPos {
            kind: MarkKind::Mark,
            marks: Vec::new(),
            bases: Vec::new(),
            mark_anchors: Vec::new(),
            base_anchors: Vec::new(),
        };
        assert_eq!(subtable.kind(), "MarkMarkPos");
    }
}
