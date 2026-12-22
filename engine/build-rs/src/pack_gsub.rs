//! The settlement lookup's dispatch, written onto the compiled GSUB before it is serialized, on the feature compiler's owned tables ([`crate::layout`] calls it between the compile and the serializer). [The design](#the-design) says why the lookup is dispatched on the glyph after the input, why the rules of a bucket are grouped by family and refined over the atoms of their group, and what HarfBuzz does with a ZWNJ a slot does not hold; the sections before it give what this writes, in the order it works.
//!
//! # Which lookups
//!
//! Every chained-context lookup of the GSUB as compiled (type 6, or type 7 whose subtables all extend type 6) that qualifies ([`qualifies`]): at least [`MIN_SUBTABLES`] subtables, all of format 2 or 3, every rule with one input slot and substituting only at sequence index 0. At the shipped alphabet's scale that is the settlement lookup alone. The serializer cannot write that lookup as compiled, one subtable a rule, since its subtable offsets overflow, and no serializer can split one lookup into several without changing the single pass its backtrack reads.
//!
//! The dispatch has a precondition it does not check: no rule of the lookup may match through a ZWNJ after the input where the glyph also has a rule that names `uni200C` in its first lookahead slot, or HarfBuzz chooses otherwise than the lookup as compiled ([the design](#the-design) says why). The settlement emission refuses such a rule before it writes its text ([`crate::emit_gsub`]), and a feature file written another way is held to nothing here, so whoever hands the compile one with a chained lookup of [`MIN_SUBTABLES`] subtables answers for it.
//!
//! # The rules
//!
//! Each input glyph's rules in order ([`per_glyph_sequences`]), read from the lookup as compiled: a format-3 subtable is one rule for each glyph of its input coverage, and a format-2 subtable gives each covered glyph of an input class that class's rules. A rule ([`Rule`]) is its backtrack sets closest first, its one input glyph, its lookahead sets near to far, and its substitution records.
//!
//! # The buckets
//!
//! An input glyph's followers, the glyphs its rules' first lookahead slots name, that allow the same ordered list of its rules share a bucket ([`buckets`]): a follower allows the rules whose first slot holds it and the rules with no lookahead. The bucket whose followers hold `uni200C` comes first, the others in the order of the rule lists they hold, and the rules with no lookahead are a last bucket of their own, with no followers.
//!
//! # The lookups
//!
//! The outer lookup takes the compiled lookup's place: for each input glyph in glyph order and each of its buckets in order, one rule with no backtrack, the bucket's followers as its one lookahead slot (none for the last bucket), and one record at sequence index 0 naming the nested lookup of the bucket's depth. The nested lookups go at the lookup list's end, and the k-th holds the k-th bucket of every glyph that has one, glyph by glyph. Every lookup keeps the compiled lookup's type, flag and mark filtering set.
//!
//! # Groups
//!
//! A lookup's rules are grouped ([`group_rules`]): the rules of one input glyph are a stream, the streams are taken largest first (ties in first-seen order), each in its rules' order, and a rule joins the earliest group of its family (its input glyph's name up to the first dot) at or after its stream's last group that takes it, or else a new group, or the rule kept whole, goes right after that position (at the start for a stream's first rule). A group ([`RefiningGroup`]) cuts each side's glyphs into the atoms of the slot sets of the rules it holds ([`Partition`]) and takes a rule when the pieces that adds, the rule's own and those of the held rules its sets cut, are at most [`REFINE_SLACK`] more than the rule takes alone, and the group's rule bytes stay within [`GROUP_RULE_BYTES_CAP`]. A slot short of the farthest on its side that holds `uni200C` is never cut, nor is its atom afterward: a rule that would need it goes elsewhere, and a rule whose own sets need it is kept whole. A rule whose own pieces take more than the cap is kept whole too, so no more pieces are written out than the cap's bytes hold.
//!
//! # Subtables
//!
//! A group is one format-2 subtable: its coverage the input glyphs, each a class of the input ClassDef numbered from 1 in glyph order; each side's ClassDef numbering the atoms its pieces name from 1, by their first glyph; and each held rule written as its pieces, the product of its slots' atoms, backtrack outermost and each slot's atoms by first glyph. A rule kept whole is one format-3 subtable. A Coverage and a ClassDef take the format fontTools would write (the smaller, format 1 for a Coverage on a tie and format 2 for an empty ClassDef), but the outer lookup's backtrack and lookahead ClassDefs, which are arrays, format 1 from the first classed glyph to the last, whenever they class a glyph. So the lookups read through any parser as the design below has them.
//!
//! # Refusals
//!
//! A [`PackError`], each with its message: a format-2 subtable whose input class matches no covered glyph, whose rule names class 0 or a class that classes no glyph; a slot that holds no glyph; a rule with more than 64 slots on one side; and a lookup list past 65,535 lookups. [`check_group_sizes`] refuses a format-2 subtable that takes more than [`GROUP_RULE_BYTES_LIMIT`] bytes, its rule tables, rule sets, header, Coverage and ClassDefs counted.
//!
//! # The design
//!
//! A shaper tries an input glyph's rules in order until one matches, and nearly every rule it rejects fails at its first lookahead slot. The dispatch chooses a glyph's rules by that slot before a shaper tries them. For an input glyph and a glyph that may follow it, the rules that can match are those whose first lookahead slot holds the follower and those with no lookahead; followers that allow the same ordered list share a bucket, so a glyph's buckets have disjoint follower sets, each keeps its rules in the glyph's order, and first-match-wins picks in a bucket what it picks in the whole list. Grouping the rules by equal first lookahead sets would not do: those sets can overlap without being equal, and a rule left out of a bucket it can match in loses its place in the order. Only the outer lookup's records reach a nested lookup, and the outer lookup applies it at the position its own pass has reached, so the nested lookups share that single pass and backtrack still sees settled neighbors, as any split of the settlement lookup must. The dispatch works only in a shaper that gives a nested lookup the glyphs outside the outer rule's input, which the OpenType specification does not require; HarfBuzz, CoreText, DirectWrite and Uniscribe do, by the runs of `engine/tools/nested_lookup_kit.py` that issue #639 records, and no other shaper has been asked.
//!
//! Each bucket holds every rule its followers allow, so the dispatch chooses what the compiled lookup it replaces chooses in every buffer read as plain glyph positions. HarfBuzz reads an outer rule's slot through a ZWNJ its set lacks, as it reads any context slot. The bucket whose followers hold `uni200C` is a glyph's first, so a ZWNJ after the input is matched by that bucket's outer rule, by whichever of its pieces reads it since they name one nested lookup, before the outer rule of any other bucket is tried on the glyph beyond. That bucket holds the rules that name `uni200C` in their first slot and those with no lookahead. A rule whose first slot lacks `uni200C` is not in it, though in the compiled lookup HarfBuzz tries such a rule on the glyph beyond the ZWNJ. So in HarfBuzz the dispatch differs from the compiled lookup only where a glyph has a rule that names `uni200C` in its first slot and the compiled lookup's choice is a rule that matches through a ZWNJ after the input. No settlement rule matches through one (the emission refuses one, [`crate::emit_gsub`]). The bucket order closes, at the first lookahead slot, the leak the ZWNJ lock and the boundary rows' order close in a lookup that holds its own rules (`the_zwnj_lock_and_the_dispatch_each_close_the_leak_a_misordered_row_opens` in `engine/sweep-rs/tests/sweep_font.rs`); the lock and the row order stay for the later lookahead slots, the backtrack, and a lookup too small to dispatch. HarfBuzz also flags the input and its follower unsafe to break wherever an outer rule matches, whether or not a nested rule then does, so the dispatch gives the glyphs and positions the compiled lookup gives, and unsafe-to-break flags wherever that lookup gives them and in more places.
//!
//! Measured on the built Senior Regular against a build that packs its settlement lookup as one lookup, with harfbuzz 12.3.2 through uharfbuzz 0.53.3, in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro: HarfBuzz shapes random five-symbol texts over the build's alphabet, buffer setup included, in about a quarter of the time (25.0 µs to 6.3 µs a text), with the same glyphs, clusters and positions over random texts of one to seven symbols in every smoke configuration, and the OTF is 28% smaller, its GSUB 29% smaller, and the WOFF2 7% smaller.
//!
//! Feature text has no syntax that requests chain-context format 2, and a feature compiler writes one format-3 subtable per rule when a ruleset's class sets do not fit shared ClassDefs. In an Extension-wrapped lookup, as the settlement lookup and so its outer and nested lookups are, each subtable costs 10 bytes of the lookup's uint16 offset space; unpacked, the settlement lookup of the simulated-prospect table measured less subtable-offset headroom than the floor read-back enforces (`SUBTABLE_OFFSET_HEADROOM_FLOOR` in engine/build-rs/src/readback.rs). Format 2 spends those 10 bytes once per group of class-compatible rules. Rules grouped as they come share a group only when their sets happen to be equal or disjoint, so the group count grows faster than the alphabet; the refinement cuts the rules of a group into pieces that share its ClassDefs, so a family's rules share groups and the group count tracks their bytes and how far their sets disagree. The settlement lookup may be divided into subtables but not into per-family lookups, because subtables share the lookup's single left-to-right pass, so backtrack still sees settled neighbors. Grouping changes only the encoding: a group's rules keep their SubstLookupRecords, each input glyph meets its rules in their order, and no rule references class 0.
//!
//! A family's sets cut one another most in its farthest lookahead slots, where a broad class cut by the atoms of every set of the family falls apart into nearly one glyph a part; within a group a rule is cut only by the sets of the rules beside it. HarfBuzz reads a context class for every piece it rejects, so the pieces before a letter's matching rule are most of its time on the lookup, and each group of a letter it enters costs it about as much as twenty pieces. Measured on the settlement lookup packed as one lookup at 47 symbols with harfbuzz 12.3.2, in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro, against cutting every rule by its whole family's atoms: HarfBuzz shapes random four- and five-symbol texts in 0.77 of the time and texts that spell the contexts of the `settle:bk1-la4` rules in 0.68, with the same glyphs and positions, the font holds about a fifth fewer pieces in a little over twice the groups, and the OTF is about 5% smaller and the WOFF2 about 9%. A smaller slack gives fewer pieces in more groups, each with its own ClassDef arrays: at 12, 0.70 of the time and an OTF 27% larger. Read as plain glyph positions, a rule's pieces are disjoint and together match exactly the contexts the rule matched; HarfBuzz skips a ZWNJ that a backtrack or lookahead slot does not hold, so a piece that lacks `uni200C` in a slot short of the farthest where the rule holds it could match a buffer the rule does not, which is why such a slot is never cut. The refinement happens here, after the plan and never in the emission, because the kernel's fold and the witness stage fail the build on a rule that no window first-matches, and many pieces are reached by no string.
//!
//! No serializer splits a chained-context subtable, so the rule tables of one group stay under the 16-bit offsets inside it: [`GROUP_RULE_BYTES_CAP`] sits under read-back's ceiling (`GROUP_RULE_BYTES_CEILING` in engine/build-rs/src/readback.rs), and [`check_group_sizes`] refuses a lookup with a subtable past [`GROUP_RULE_BYTES_LIMIT`] by its lookup and subtable.
//!
//! The outer lookup's backtrack and lookahead ClassDefs are arrays, one class per glyph from the first classed glyph to the last, where the smaller format would be sorted ranges, which HarfBuzz searches each time it tries a rule; the array makes that read one index. Measured on the settlement lookup packed as one lookup at 47 symbols with harfbuzz 12.3.2, HarfBuzz shapes random five-symbol texts in 0.64 of the time (in Low Power Mode on the 18-core M5 Pro 48 GiB MacBook Pro), with the same glyphs and positions, for 0.22 MB more OTF. The nested lookups keep the smaller format: every input glyph scans the outer lookup, while a dispatched glyph rejects few rules in a nested lookup, and arrays in every nested subtable make the OTF well over half again as large for about a seventh less shaping time.

use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

use write_fonts::tables::gsub::{
    ExtensionSubstFormat1, ExtensionSubtable, Gsub, SubstitutionChainContext, SubstitutionLookup,
};
use write_fonts::tables::layout::{
    ChainedClassSequenceRule, ChainedClassSequenceRuleSet, ChainedSequenceContext, ClassDef,
    ClassDefFormat1, ClassDefFormat2, ClassRangeRecord, CoverageFormat1, CoverageFormat2,
    CoverageTable, Lookup, LookupFlag, RangeRecord, SequenceLookupRecord,
};
use write_fonts::types::GlyphId16;

/// The fewest subtables a chained-context lookup has to be dispatched; read-back holds a settlement lookup that keeps its own rules under it.
pub const MIN_SUBTABLES: usize = 64;
/// The most bytes of rule tables a group takes, under read-back's ceiling.
pub const GROUP_RULE_BYTES_CAP: usize = 48_000;
/// The most pieces a rule may add to a group beyond the pieces it takes in a group of its own.
pub const REFINE_SLACK: usize = 24;
/// The most bytes of rule tables and context ClassDef arrays one format-2 chained-context subtable may hold: its 16-bit offsets reach 65,535 bytes, and no serializer splits one.
pub const GROUP_RULE_BYTES_LIMIT: usize = 64_000;
/// The ZWNJ's glyph name, the one default-ignorable glyph the font maps.
pub const ZWNJ: &str = "uni200C";
/// The most slots a rule may have on one side: a cut marks each glyph with the slots that hold it in one 64-bit mask.
const MAX_SLOTS: usize = 64;

/// A refusal to pack, with its one-line message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PackError(pub String);

impl std::fmt::Display for PackError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str(&self.0)
    }
}

fn refuse<T>(message: impl Into<String>) -> Result<T, PackError> {
    Err(PackError(message.into()))
}

/// A glyph id.
pub type Glyph = u16;
/// A set of glyphs: ascending glyph ids, none twice.
pub type GlyphSet = Rc<[Glyph]>;

/// One chained-context rule on one input glyph: its backtrack sets closest first, as stored, its lookahead sets near to far, and its substitution records as (sequence index, lookup index) pairs.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rule {
    pub backtrack: Vec<GlyphSet>,
    pub input: Glyph,
    pub lookahead: Vec<GlyphSet>,
    pub records: Rc<[(u16, u16)]>,
}

impl Rule {
    /// The bytes the rule takes in a format-2 group: four uint16 counts, a uint16 class for each context slot, and four bytes for each record.
    fn bytes(&self) -> usize {
        8 + 2 * (self.backtrack.len() + self.lookahead.len()) + 4 * self.records.len()
    }
}

/// What a font's glyph names give the packer: each glyph's family, and the ZWNJ's glyph id when the font has one.
pub struct Glyphs {
    families: Vec<u32>,
    zwnj: Option<Glyph>,
}

impl Glyphs {
    /// Reads the glyph order's names.
    pub fn new<S: AsRef<str>>(names: &[S]) -> Glyphs {
        let mut ids: HashMap<&str, u32> = HashMap::new();
        let families = names
            .iter()
            .map(|name| {
                let family = name.as_ref().split('.').next().unwrap_or("");
                let next = ids.len() as u32;
                *ids.entry(family).or_insert(next)
            })
            .collect();
        let zwnj = names
            .iter()
            .position(|name| name.as_ref() == ZWNJ)
            .and_then(|at| Glyph::try_from(at).ok());
        Glyphs { families, zwnj }
    }

    fn family(&self, glyph: Glyph) -> u32 {
        self.families
            .get(usize::from(glyph))
            .copied()
            .unwrap_or(u32::MAX - u32::from(glyph))
    }

    fn holds_zwnj(&self, set: &[Glyph]) -> bool {
        self.zwnj
            .is_some_and(|zwnj| set.binary_search(&zwnj).is_ok())
    }
}

fn coverage_set(coverage: &CoverageTable) -> Result<GlyphSet, PackError> {
    let mut glyphs: Vec<Glyph> = coverage
        .iter()
        .map(|glyph| glyph.to_u32() as Glyph)
        .collect();
    glyphs.sort_unstable();
    glyphs.dedup();
    if glyphs.is_empty() {
        return refuse("a chained-context rule has a slot that holds no glyph");
    }
    Ok(glyphs.into())
}

fn records_of(records: &[SequenceLookupRecord]) -> Rc<[(u16, u16)]> {
    records
        .iter()
        .map(|record| (record.sequence_index, record.lookup_list_index))
        .collect()
}

/// Each class of a ClassDef but class 0, as the set of glyphs it classes.
fn class_sets(class_def: &ClassDef) -> BTreeMap<u16, GlyphSet> {
    let mut by_class: BTreeMap<u16, Vec<Glyph>> = BTreeMap::new();
    for (glyph, class) in class_def.iter() {
        if class != 0 {
            by_class
                .entry(class as u16)
                .or_default()
                .push(glyph.to_u32() as Glyph);
        }
    }
    by_class
        .into_iter()
        .map(|(class, mut glyphs)| {
            glyphs.sort_unstable();
            glyphs.dedup();
            (class, glyphs.into())
        })
        .collect()
}

fn classed(sets: &BTreeMap<u16, GlyphSet>, class: u16, slot: &str) -> Result<GlyphSet, PackError> {
    match sets.get(&class) {
        Some(set) => Ok(set.clone()),
        None => refuse(format!(
            "packed rule references {slot} class {class}, which classes no glyph"
        )),
    }
}

/// The chained-context subtables of a lookup, or `None` for a lookup of another kind.
fn chain_subtables(lookup: &SubstitutionLookup) -> Option<Vec<&ChainedSequenceContext>> {
    match lookup {
        SubstitutionLookup::ChainContextual(lookup) => Some(
            lookup
                .subtables
                .iter()
                .map(|subtable| subtable.as_inner())
                .collect(),
        ),
        SubstitutionLookup::Extension(lookup) => lookup
            .subtables
            .iter()
            .map(|subtable| match &**subtable {
                ExtensionSubtable::ChainContextual(extension) => {
                    Some(extension.extension.as_inner())
                }
                _ => None,
            })
            .collect(),
        _ => None,
    }
}

/// Whether a chained-context lookup's subtables are ones the dispatch writes (the module docs' first section), with `min_subtables` the fewest it dispatches.
pub fn qualifies(subtables: &[&ChainedSequenceContext], min_subtables: usize) -> bool {
    let index_zero =
        |records: &[SequenceLookupRecord]| records.iter().all(|record| record.sequence_index == 0);
    subtables.len() >= min_subtables
        && subtables.iter().all(|subtable| match subtable {
            ChainedSequenceContext::Format2(table) => table
                .chained_class_seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .flat_map(|set| set.chained_class_seq_rules.iter())
                .all(|rule| rule.input_sequence.is_empty() && index_zero(&rule.seq_lookup_records)),
            ChainedSequenceContext::Format3(table) => {
                table.input_coverages.len() == 1 && index_zero(&table.seq_lookup_records)
            }
            _ => false,
        })
}

/// Each input glyph's rules in order (the module docs' second section).
pub fn per_glyph_sequences(
    subtables: &[&ChainedSequenceContext],
) -> Result<BTreeMap<Glyph, Vec<Rule>>, PackError> {
    let mut out: BTreeMap<Glyph, Vec<Rule>> = BTreeMap::new();
    for subtable in subtables {
        match subtable {
            ChainedSequenceContext::Format3(table) => {
                if table.input_coverages.len() != 1 {
                    return refuse(format!(
                        "format-3 rule has {} input slots, expected one",
                        table.input_coverages.len()
                    ));
                }
                let backtrack = table
                    .backtrack_coverages
                    .iter()
                    .map(|coverage| coverage_set(coverage))
                    .collect::<Result<Vec<_>, _>>()?;
                let lookahead = table
                    .lookahead_coverages
                    .iter()
                    .map(|coverage| coverage_set(coverage))
                    .collect::<Result<Vec<_>, _>>()?;
                let records = records_of(&table.seq_lookup_records);
                for &input in coverage_set(&table.input_coverages[0])?.iter() {
                    out.entry(input).or_default().push(Rule {
                        backtrack: backtrack.clone(),
                        input,
                        lookahead: lookahead.clone(),
                        records: records.clone(),
                    });
                }
            }
            ChainedSequenceContext::Format2(table) => {
                let backtrack_sets = class_sets(&table.backtrack_class_def);
                let input_sets = class_sets(&table.input_class_def);
                let lookahead_sets = class_sets(&table.lookahead_class_def);
                let covered: Vec<Glyph> = {
                    let mut glyphs: Vec<Glyph> = table
                        .coverage
                        .iter()
                        .map(|glyph| glyph.to_u32() as Glyph)
                        .collect();
                    glyphs.sort_unstable();
                    glyphs
                };
                for (class, set) in table.chained_class_seq_rule_sets.iter().enumerate() {
                    let Some(set) = set.as_ref() else {
                        continue;
                    };
                    let inputs: Vec<Glyph> = input_sets
                        .get(&(class as u16))
                        .map(|glyphs| {
                            glyphs
                                .iter()
                                .copied()
                                .filter(|glyph| covered.binary_search(glyph).is_ok())
                                .collect()
                        })
                        .unwrap_or_default();
                    if inputs.is_empty() {
                        return refuse(format!(
                            "format-2 ChainSubClassSet {class} matches no covered glyph"
                        ));
                    }
                    for rule in &set.chained_class_seq_rules {
                        if rule.backtrack_sequence.contains(&0)
                            || rule.lookahead_sequence.contains(&0)
                        {
                            return refuse("packed rule references class 0");
                        }
                        if !rule.input_sequence.is_empty() {
                            return refuse(format!(
                                "format-2 rule has {} input slots, expected one",
                                rule.input_sequence.len() + 1
                            ));
                        }
                        let backtrack = rule
                            .backtrack_sequence
                            .iter()
                            .map(|class| classed(&backtrack_sets, *class, "backtrack"))
                            .collect::<Result<Vec<_>, _>>()?;
                        let lookahead = rule
                            .lookahead_sequence
                            .iter()
                            .map(|class| classed(&lookahead_sets, *class, "lookahead"))
                            .collect::<Result<Vec<_>, _>>()?;
                        let records = records_of(&rule.seq_lookup_records);
                        for &input in &inputs {
                            out.entry(input).or_default().push(Rule {
                                backtrack: backtrack.clone(),
                                input,
                                lookahead: lookahead.clone(),
                                records: records.clone(),
                            });
                        }
                    }
                }
            }
            _ => {
                return refuse("unexpected chained-context subtable format");
            }
        }
    }
    Ok(out)
}

/// One bucket of an input glyph: the followers that allow its rule list, or `None` for the rules with no lookahead, and the rules in the glyph's order.
pub type Bucket = (Option<GlyphSet>, Vec<Rule>);

/// One input glyph's ordered rules as its buckets (the module docs' third section).
pub fn buckets(rules: &[Rule], glyphs: &Glyphs) -> Vec<Bucket> {
    let mut allowed: BTreeMap<Glyph, Vec<usize>> = BTreeMap::new();
    for rule in rules {
        if let Some(first) = rule.lookahead.first() {
            for follower in first.iter() {
                allowed.entry(*follower).or_default();
            }
        }
    }
    let mut bare: Vec<usize> = Vec::new();
    for (position, rule) in rules.iter().enumerate() {
        match rule.lookahead.first() {
            Some(first) => {
                for follower in first.iter() {
                    allowed
                        .get_mut(follower)
                        .expect("a follower")
                        .push(position);
                }
            }
            None => {
                bare.push(position);
                for positions in allowed.values_mut() {
                    positions.push(position);
                }
            }
        }
    }
    let mut followers: BTreeMap<Vec<usize>, Vec<Glyph>> = BTreeMap::new();
    for (follower, positions) in allowed {
        followers.entry(positions).or_default().push(follower);
    }
    let pick = |positions: &[usize]| -> Vec<Rule> {
        positions
            .iter()
            .map(|position| rules[*position].clone())
            .collect()
    };
    let (mut first, mut rest): (Vec<Bucket>, Vec<Bucket>) = (Vec::new(), Vec::new());
    for (positions, members) in &followers {
        let bucket = (Some(GlyphSet::from(members.as_slice())), pick(positions));
        if glyphs.holds_zwnj(members) {
            first.push(bucket);
        } else {
            rest.push(bucket);
        }
    }
    first.append(&mut rest);
    if !bare.is_empty() {
        first.push((None, pick(&bare)));
    }
    first
}

/// How one side of a group would be cut to take a rule: for each atom the rule's slot sets touch (`None` for the glyphs no atom holds yet), its glyphs keyed by the mask of the rule's slots that hold them, 0 for the atom's glyphs outside them; and how many parts land in each slot.
struct Cut {
    touched: BTreeMap<Option<usize>, BTreeMap<u64, Vec<Glyph>>>,
    counts: Vec<usize>,
}

/// One side of a [`RefiningGroup`]: the atoms of the slot sets of the group's rules on that side, which slots of which rules hold each atom, and the atoms that must stay whole, those a slot short of the farthest on this side holds with the ZWNJ.
#[derive(Default)]
struct Partition {
    atom_of: HashMap<Glyph, usize>,
    /// Each atom's glyphs, `None` once a cut has replaced it by its parts.
    atoms: Vec<Option<GlyphSet>>,
    /// Each atom's (held rule, slot) pairs.
    holders: Vec<Vec<(usize, usize)>>,
    whole: Vec<bool>,
}

impl Partition {
    /// How the atoms would be cut so that each of `sets` is a union of them, or `None` when the cut would split an atom that must stay whole or put more than one part in a slot short of the farthest that holds the ZWNJ.
    fn cut(&self, sets: &[GlyphSet], glyphs: &Glyphs) -> Option<Cut> {
        let mut masks: BTreeMap<Glyph, u64> = BTreeMap::new();
        for (slot, set) in sets.iter().enumerate() {
            for glyph in set.iter() {
                *masks.entry(*glyph).or_default() |= 1 << slot;
            }
        }
        let mut touched: BTreeMap<Option<usize>, BTreeMap<u64, Vec<Glyph>>> = BTreeMap::new();
        for (glyph, mask) in &masks {
            touched
                .entry(self.atom_of.get(glyph).copied())
                .or_default()
                .entry(*mask)
                .or_default()
                .push(*glyph);
        }
        for (atom, parts) in &mut touched {
            let Some(atom) = *atom else {
                continue;
            };
            let outside: Vec<Glyph> = self.atoms[atom]
                .as_ref()
                .expect("a live atom")
                .iter()
                .copied()
                .filter(|glyph| !masks.contains_key(glyph))
                .collect();
            if !outside.is_empty() {
                parts.insert(0, outside);
            }
            if parts.len() > 1 && self.whole[atom] {
                return None;
            }
        }
        let counts: Vec<usize> = (0..sets.len())
            .map(|slot| {
                touched
                    .values()
                    .flat_map(|parts| parts.keys())
                    .filter(|mask| *mask >> slot & 1 == 1)
                    .count()
            })
            .collect();
        let short = sets.len().saturating_sub(1);
        if sets[..short]
            .iter()
            .zip(&counts)
            .any(|(set, count)| glyphs.holds_zwnj(set) && *count > 1)
        {
            return None;
        }
        Some(Cut { touched, counts })
    }

    fn new_atom(&mut self, members: Vec<Glyph>) -> usize {
        let atom = self.atoms.len();
        for glyph in &members {
            self.atom_of.insert(*glyph, atom);
        }
        self.atoms.push(Some(members.into()));
        self.holders.push(Vec::new());
        self.whole.push(false);
        atom
    }

    /// Makes the cut, gives the new rule at `position` its slots as atom lists, and returns them with the positions of the rules already held whose slots on this side (`held[position].sides[side]`) the cut changed.
    fn apply(
        &mut self,
        cut: Cut,
        sets: &[GlyphSet],
        position: usize,
        held: &mut [Held],
        side: usize,
        glyphs: &Glyphs,
    ) -> (Vec<Vec<usize>>, Vec<usize>) {
        let mut recut: Vec<usize> = Vec::new();
        let mut slots: Vec<Vec<usize>> = vec![Vec::new(); sets.len()];
        for (atom, parts) in cut.touched {
            let pieces: Vec<(u64, usize)> = match atom {
                Some(atom) if parts.len() == 1 => {
                    parts.into_keys().map(|mask| (mask, atom)).collect()
                }
                _ => {
                    let pieces: Vec<(u64, usize)> = parts
                        .into_iter()
                        .map(|(mask, members)| (mask, self.new_atom(members)))
                        .collect();
                    if let Some(atom) = atom {
                        let holders = std::mem::take(&mut self.holders[atom]);
                        self.atoms[atom] = None;
                        for (_, piece) in &pieces {
                            self.holders[*piece] = holders.clone();
                        }
                        for (rule, slot) in holders {
                            let atoms = &mut held[rule].sides[side][slot];
                            atoms.retain(|other| *other != atom);
                            atoms.extend(pieces.iter().map(|(_, piece)| *piece));
                            recut.push(rule);
                        }
                    }
                    pieces
                }
            };
            for (mask, piece) in pieces {
                for (slot, atoms) in slots.iter_mut().enumerate() {
                    if mask >> slot & 1 == 1 {
                        atoms.push(piece);
                        self.holders[piece].push((position, slot));
                    }
                }
            }
        }
        let short = sets.len().saturating_sub(1);
        for (set, atoms) in sets[..short].iter().zip(&slots) {
            if glyphs.holds_zwnj(set) {
                for atom in atoms {
                    self.whole[*atom] = true;
                }
            }
        }
        recut.sort_unstable();
        recut.dedup();
        (slots, recut)
    }
}

/// One rule a group holds whole: the rule, its slots on each side as lists of the group's atoms, and the count of its pieces.
struct Held {
    rule: Rule,
    sides: [Vec<Vec<usize>>; 2],
    pieces: usize,
}

/// What taking a rule would add to a group: pieces and bytes, the rule's own and those of the rules its sets cut, and the cut on each side.
struct Cost {
    pieces: usize,
    bytes: usize,
    cuts: [Cut; 2],
}

/// A group of one family's rules, each held whole with its slots as lists of the group's atoms and written as the product of those atoms ([`RefiningGroup::written`]).
struct RefiningGroup {
    family: u32,
    sides: [Partition; 2],
    held: Vec<Held>,
    rule_bytes: usize,
}

impl RefiningGroup {
    fn new(family: u32) -> RefiningGroup {
        RefiningGroup {
            family,
            sides: [Partition::default(), Partition::default()],
            held: Vec::new(),
            rule_bytes: 0,
        }
    }

    /// What taking the rule would cost, or `None` when no cut can take it.
    fn cost(&self, rule: &Rule, glyphs: &Glyphs) -> Option<Cost> {
        let backtrack = self.sides[0].cut(&rule.backtrack, glyphs)?;
        let lookahead = self.sides[1].cut(&rule.lookahead, glyphs)?;
        let cuts = [backtrack, lookahead];
        let own = cuts
            .iter()
            .flat_map(|cut| cut.counts.iter())
            .fold(1usize, |pieces, count| pieces.saturating_mul(*count));
        let mut pieces = own;
        let mut bytes = own.saturating_mul(rule.bytes());
        let mut grown: BTreeMap<usize, BTreeMap<(usize, usize), usize>> = BTreeMap::new();
        for (index, (side, cut)) in self.sides.iter().zip(&cuts).enumerate() {
            for (atom, parts) in &cut.touched {
                let Some(atom) = *atom else {
                    continue;
                };
                if parts.len() > 1 {
                    for (rule, slot) in &side.holders[atom] {
                        *grown
                            .entry(*rule)
                            .or_default()
                            .entry((index, *slot))
                            .or_default() += parts.len() - 1;
                    }
                }
            }
        }
        for (rule, slots) in grown {
            let held = &self.held[rule];
            let mut new = held.pieces;
            for ((index, slot), extra) in slots {
                let count = held.sides[index][slot].len();
                new = (new / count).saturating_mul(count + extra);
            }
            let added = new.saturating_sub(held.pieces);
            pieces = pieces.saturating_add(added);
            bytes = bytes.saturating_add(added.saturating_mul(held.rule.bytes()));
        }
        Some(Cost {
            pieces,
            bytes,
            cuts,
        })
    }

    fn take(&mut self, rule: &Rule, cost: Cost, glyphs: &Glyphs) {
        let position = self.held.len();
        self.held.push(Held {
            rule: rule.clone(),
            sides: [Vec::new(), Vec::new()],
            pieces: 0,
        });
        let mut recut: Vec<usize> = vec![position];
        for (index, (cut, sets)) in cost
            .cuts
            .into_iter()
            .zip([&rule.backtrack, &rule.lookahead])
            .enumerate()
        {
            let (slots, changed) =
                self.sides[index].apply(cut, sets, position, &mut self.held, index, glyphs);
            self.held[position].sides[index] = slots;
            recut.extend(changed);
        }
        recut.sort_unstable();
        recut.dedup();
        for position in recut {
            let held = &mut self.held[position];
            let new: usize = held
                .sides
                .iter()
                .flat_map(|slots| slots.iter())
                .map(Vec::len)
                .product();
            let bytes = held.rule.bytes();
            if new >= held.pieces {
                self.rule_bytes += (new - held.pieces) * bytes;
            } else {
                self.rule_bytes -= (held.pieces - new) * bytes;
            }
            held.pieces = new;
        }
    }

    /// The group's rules as a format-2 subtable holds them: each held rule replaced in place by its pieces, the product of its slots' atoms by first glyph, backtrack outermost.
    fn written(&self) -> Vec<Rule> {
        let mut rules: Vec<Rule> = Vec::new();
        for held in &self.held {
            let atoms: Vec<Vec<Vec<GlyphSet>>> = self
                .sides
                .iter()
                .zip(&held.sides)
                .map(|(side, slots)| {
                    slots
                        .iter()
                        .map(|slot| {
                            let mut sets: Vec<GlyphSet> = slot
                                .iter()
                                .map(|atom| side.atoms[*atom].clone().expect("a live atom"))
                                .collect();
                            sets.sort_by_key(|set| set[0]);
                            sets
                        })
                        .collect()
                })
                .collect();
            for backtrack in product(&atoms[0]) {
                for lookahead in product(&atoms[1]) {
                    rules.push(Rule {
                        backtrack: backtrack.clone(),
                        input: held.rule.input,
                        lookahead,
                        records: held.rule.records.clone(),
                    });
                }
            }
        }
        rules
    }
}

/// Every choice of one set from each slot, the last slot varying fastest.
fn product(slots: &[Vec<GlyphSet>]) -> Vec<Vec<GlyphSet>> {
    let mut out: Vec<Vec<GlyphSet>> = vec![Vec::new()];
    for slot in slots {
        out = out
            .iter()
            .flat_map(|chosen| {
                slot.iter().map(move |set| {
                    let mut chosen = chosen.clone();
                    chosen.push(set.clone());
                    chosen
                })
            })
            .collect();
    }
    out
}

/// A lookup's subtable before it is written: a group's rules, or a rule kept whole.
enum Entry {
    Group(Box<RefiningGroup>),
    Kept(Rule),
}

/// A lookup's subtable as written: a format-2 group's rules, each a piece, or the rule a format-3 subtable holds whole.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Packed {
    Group(Vec<Rule>),
    Kept(Rule),
}

/// Puts the rule into the earliest group of its family at or after `start` that takes it, and returns that group's index, or `None` when none does.
fn place(entries: &mut [Entry], rule: &Rule, start: usize, glyphs: &Glyphs) -> Option<usize> {
    let family = glyphs.family(rule.input);
    let alone = RefiningGroup::new(family).cost(rule, glyphs)?;
    for (index, entry) in entries.iter_mut().enumerate().skip(start) {
        let Entry::Group(group) = entry else {
            continue;
        };
        if group.family != family {
            continue;
        }
        if let Some(cost) = group.cost(rule, glyphs)
            && cost.pieces <= alone.pieces.saturating_add(REFINE_SLACK)
            && group.rule_bytes.saturating_add(cost.bytes) <= GROUP_RULE_BYTES_CAP
        {
            group.take(rule, cost, glyphs);
            return Some(index);
        }
    }
    None
}

/// Groups a lookup's rules (the module docs' fifth section), each on one input glyph.
pub fn group_rules(rules: &[Rule], glyphs: &Glyphs) -> Result<Vec<Packed>, PackError> {
    for rule in rules {
        let slots = rule.backtrack.len().max(rule.lookahead.len());
        if slots > MAX_SLOTS {
            return refuse(format!(
                "a chained-context rule has {slots} slots on one side, past the {MAX_SLOTS} the packer cuts"
            ));
        }
    }
    let mut order: Vec<Glyph> = Vec::new();
    let mut streams: BTreeMap<Glyph, Vec<&Rule>> = BTreeMap::new();
    for rule in rules {
        let stream = streams.entry(rule.input).or_default();
        if stream.is_empty() {
            order.push(rule.input);
        }
        stream.push(rule);
    }
    order.sort_by_key(|input| std::cmp::Reverse(streams[input].len()));
    let mut entries: Vec<Entry> = Vec::new();
    for input in order {
        let mut last: Option<usize> = None;
        for rule in &streams[&input] {
            if let Some(placed) = place(&mut entries, rule, last.unwrap_or(0), glyphs) {
                last = Some(placed);
                continue;
            }
            let at = last.map_or(0, |last| last + 1);
            let mut group = RefiningGroup::new(glyphs.family(rule.input));
            let entry = match group
                .cost(rule, glyphs)
                .filter(|cost| cost.bytes <= GROUP_RULE_BYTES_CAP)
            {
                Some(cost) => {
                    group.take(rule, cost, glyphs);
                    Entry::Group(Box::new(group))
                }
                None => Entry::Kept((*rule).clone()),
            };
            entries.insert(at, entry);
            last = Some(at);
        }
    }
    Ok(entries
        .into_iter()
        .map(|entry| match entry {
            Entry::Group(group) => Packed::Group(group.written()),
            Entry::Kept(rule) => Packed::Kept(rule),
        })
        .collect())
}

fn glyph_id(glyph: Glyph) -> GlyphId16 {
    GlyphId16::new(glyph)
}

/// The runs of consecutive glyph ids in an ascending list, each as its first and last glyph.
fn runs(glyphs: &[Glyph]) -> Vec<(Glyph, Glyph)> {
    let mut out: Vec<(Glyph, Glyph)> = Vec::new();
    for &glyph in glyphs {
        match out.last_mut() {
            Some((_, last)) if u32::from(*last) + 1 == u32::from(glyph) => *last = glyph,
            _ => out.push((glyph, glyph)),
        }
    }
    out
}

/// A Coverage of ascending glyphs in the format fontTools writes: ranges when they are fewer than a third of the glyphs, the glyph array otherwise.
pub fn coverage(glyphs: &[Glyph]) -> CoverageTable {
    let ranges = runs(glyphs);
    if ranges.len() * 3 < glyphs.len() {
        let mut index = 0u16;
        let records = ranges
            .into_iter()
            .map(|(first, last)| {
                let record = RangeRecord::new(glyph_id(first), glyph_id(last), index);
                index += last - first + 1;
                record
            })
            .collect();
        CoverageTable::Format2(CoverageFormat2::new(records))
    } else {
        CoverageTable::Format1(CoverageFormat1::new(
            glyphs.iter().copied().map(glyph_id).collect(),
        ))
    }
}

/// A ClassDef of glyph to class (none 0) in the format fontTools writes, ranges of consecutive glyphs of one class when three words a range are fewer than a word a glyph from the first classed glyph to the last and one more, and the array otherwise; with `array`, the array whenever a glyph is classed. A ClassDef that classes no glyph is format 2 with no range.
pub fn class_def(classes: &BTreeMap<Glyph, u16>, array: bool) -> ClassDef {
    let mut ranges: Vec<(Glyph, Glyph, u16)> = Vec::new();
    for (&glyph, &class) in classes {
        match ranges.last_mut() {
            Some((_, last, held)) if *held == class && u32::from(*last) + 1 == u32::from(glyph) => {
                *last = glyph;
            }
            _ => ranges.push((glyph, glyph, class)),
        }
    }
    let (Some(&(first, _, _)), Some(&(_, last, _))) = (ranges.first(), ranges.last()) else {
        return ClassDef::Format2(ClassDefFormat2::new(Vec::new()));
    };
    let span = usize::from(last - first) + 1;
    if !array && ranges.len() * 3 < span + 1 {
        return ClassDef::Format2(ClassDefFormat2::new(
            ranges
                .into_iter()
                .map(|(first, last, class)| {
                    ClassRangeRecord::new(glyph_id(first), glyph_id(last), class)
                })
                .collect(),
        ));
    }
    let mut values = vec![0u16; span];
    for (&glyph, &class) in classes {
        values[usize::from(glyph - first)] = class;
    }
    ClassDef::Format1(ClassDefFormat1::new(glyph_id(first), values))
}

fn lookup_records(records: &[(u16, u16)]) -> Vec<SequenceLookupRecord> {
    records
        .iter()
        .map(|(sequence, lookup)| SequenceLookupRecord::new(*sequence, *lookup))
        .collect()
}

/// The rule as a format-3 subtable that holds it alone.
fn format3_subtable(rule: &Rule) -> ChainedSequenceContext {
    let coverages = |sets: &[GlyphSet]| sets.iter().map(|set| coverage(set)).collect();
    ChainedSequenceContext::format_3(
        coverages(&rule.backtrack),
        vec![coverage(&[rule.input])],
        coverages(&rule.lookahead),
        lookup_records(&rule.records),
    )
}

/// Each distinct set of a group's slots on one side its class, numbered from 1 by first glyph. The sets are atoms of one partition, so two that share a first glyph are one set.
fn class_numbering<'r>(
    sets: impl Iterator<Item = &'r GlyphSet>,
) -> BTreeMap<Glyph, (u16, &'r GlyphSet)> {
    let mut by_first: BTreeMap<Glyph, (u16, &GlyphSet)> = BTreeMap::new();
    for set in sets {
        by_first.entry(set[0]).or_insert((0, set));
    }
    for (number, entry) in by_first.values_mut().enumerate() {
        entry.0 = number as u16 + 1;
    }
    by_first
}

fn classes_of(numbering: &BTreeMap<Glyph, (u16, &GlyphSet)>) -> BTreeMap<Glyph, u16> {
    numbering
        .values()
        .flat_map(|(class, set)| set.iter().map(|glyph| (*glyph, *class)))
        .collect()
}

/// A group's rules as one format-2 subtable (the module docs' sixth section), its context ClassDefs arrays with `arrays`.
fn format2_subtable(rules: &[Rule], arrays: bool) -> ChainedSequenceContext {
    let backtrack = class_numbering(rules.iter().flat_map(|rule| rule.backtrack.iter()));
    let lookahead = class_numbering(rules.iter().flat_map(|rule| rule.lookahead.iter()));
    let inputs: BTreeMap<Glyph, u16> = {
        let mut inputs: Vec<Glyph> = rules.iter().map(|rule| rule.input).collect();
        inputs.sort_unstable();
        inputs.dedup();
        inputs
            .into_iter()
            .enumerate()
            .map(|(number, glyph)| (glyph, number as u16 + 1))
            .collect()
    };
    let mut rule_sets: Vec<Vec<ChainedClassSequenceRule>> = vec![Vec::new(); inputs.len() + 1];
    for rule in rules {
        let numbers = |sets: &[GlyphSet], numbering: &BTreeMap<Glyph, (u16, &GlyphSet)>| {
            sets.iter().map(|set| numbering[&set[0]].0).collect()
        };
        rule_sets[usize::from(inputs[&rule.input])].push(ChainedClassSequenceRule::new(
            numbers(&rule.backtrack, &backtrack),
            Vec::new(),
            numbers(&rule.lookahead, &lookahead),
            lookup_records(&rule.records),
        ));
    }
    let covered: Vec<Glyph> = inputs.keys().copied().collect();
    ChainedSequenceContext::format_2(
        coverage(&covered),
        class_def(&classes_of(&backtrack), arrays),
        class_def(&inputs, false),
        class_def(&classes_of(&lookahead), arrays),
        rule_sets
            .into_iter()
            .map(|rules| (!rules.is_empty()).then(|| ChainedClassSequenceRuleSet::new(rules)))
            .collect(),
    )
}

/// The lookup's type, flag and mark filtering set, which the outer and nested lookups keep.
#[derive(Clone, Copy)]
struct Like {
    extension: bool,
    flag: LookupFlag,
    mark_filtering_set: Option<u16>,
}

impl Like {
    fn of(lookup: &SubstitutionLookup) -> Option<Like> {
        match lookup {
            SubstitutionLookup::ChainContextual(lookup) => Some(Like {
                extension: false,
                flag: lookup.lookup_flag,
                mark_filtering_set: lookup.mark_filtering_set,
            }),
            SubstitutionLookup::Extension(lookup) => Some(Like {
                extension: true,
                flag: lookup.lookup_flag,
                mark_filtering_set: lookup.mark_filtering_set,
            }),
            _ => None,
        }
    }

    fn lookup(self, subtables: Vec<ChainedSequenceContext>) -> SubstitutionLookup {
        let subtables = subtables.into_iter().map(SubstitutionChainContext::from);
        if self.extension {
            let mut lookup = Lookup::new(
                self.flag,
                subtables
                    .map(|subtable| {
                        ExtensionSubtable::ChainContextual(ExtensionSubstFormat1::new(6, subtable))
                    })
                    .collect(),
            );
            lookup.mark_filtering_set = self.mark_filtering_set;
            SubstitutionLookup::Extension(lookup)
        } else {
            let mut lookup = Lookup::new(self.flag, subtables.collect());
            lookup.mark_filtering_set = self.mark_filtering_set;
            SubstitutionLookup::ChainContextual(lookup)
        }
    }
}

/// A lookup that holds the rules, grouped and refined, with its piece count and its count of rules kept whole.
fn rules_lookup(
    rules: &[Rule],
    glyphs: &Glyphs,
    like: Like,
    arrays: bool,
) -> Result<(SubstitutionLookup, usize, usize, usize), PackError> {
    let mut subtables = Vec::new();
    let (mut pieces, mut kept) = (0, 0);
    for packed in group_rules(rules, glyphs)? {
        match packed {
            Packed::Group(rules) => {
                pieces += rules.len();
                subtables.push(format2_subtable(&rules, arrays));
            }
            Packed::Kept(rule) => {
                pieces += 1;
                kept += 1;
                subtables.push(format3_subtable(&rule));
            }
        }
    }
    let count = subtables.len();
    Ok((like.lookup(subtables), pieces, kept, count))
}

/// What dispatching one lookup wrote: the lookup's index, its rule count with a rule counted once for each input glyph it covers, that count once a rule counts once a bucket that holds it, the outer lookup's rule count and that count in pieces, the nested lookups' indices, their rule count in pieces, the format-2 subtable count of the outer and nested lookups together, and their count of rules kept whole in format 3.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Dispatched {
    pub lookup_index: usize,
    pub rules: usize,
    pub bucketed_rules: usize,
    pub outer_rules: usize,
    pub outer_packed_rules: usize,
    pub nested_lookups: Vec<usize>,
    pub nested_packed_rules: usize,
    pub format2_subtables: usize,
    pub kept_format3: usize,
}

/// A lookup's rules as the dispatch lays them out: the outer lookup's, each depth's nested lookup's, and the count of rules the buckets hold.
pub struct Dispatch {
    pub outer: Vec<Rule>,
    pub nested: Vec<Vec<Rule>>,
    pub bucketed: usize,
}

/// The outer rules and each depth's nested rules of a lookup's per-glyph sequences (the module docs' fourth section), the nested lookups going at `first_nested` and after.
pub fn dispatch_rules(
    sequences: &BTreeMap<Glyph, Vec<Rule>>,
    first_nested: usize,
    glyphs: &Glyphs,
) -> Result<Dispatch, PackError> {
    let mut outer: Vec<Rule> = Vec::new();
    let mut nested: Vec<Vec<Rule>> = Vec::new();
    let mut bucketed = 0;
    for (input, rules) in sequences {
        for (depth, (followers, rules)) in buckets(rules, glyphs).into_iter().enumerate() {
            let Ok(lookup) = u16::try_from(first_nested + depth) else {
                return refuse(format!(
                    "the dispatch's nested lookup {} is past the 65,535 lookups a lookup list holds",
                    first_nested + depth
                ));
            };
            outer.push(Rule {
                backtrack: Vec::new(),
                input: *input,
                lookahead: followers.into_iter().collect(),
                records: Rc::from([(0, lookup)]),
            });
            bucketed += rules.len();
            if nested.len() <= depth {
                nested.push(Vec::new());
            }
            nested[depth].extend(rules);
        }
    }
    Ok(Dispatch {
        outer,
        nested,
        bucketed,
    })
}

/// Dispatches every qualifying lookup of `gsub` in place (the module docs), over the font's glyph names in glyph order, and returns what each wrote, in lookup order.
pub fn pack<S: AsRef<str>>(
    gsub: &mut Gsub,
    glyph_names: &[S],
    min_subtables: usize,
) -> Result<Vec<Dispatched>, PackError> {
    let glyphs = Glyphs::new(glyph_names);
    let Some(list) = gsub.lookup_list.as_mut() else {
        return Ok(Vec::new());
    };
    let mut dispatched = Vec::new();
    for index in 0..list.lookups.len() {
        let (like, sequences) = {
            let lookup = &*list.lookups[index];
            let (Some(like), Some(subtables)) = (Like::of(lookup), chain_subtables(lookup)) else {
                continue;
            };
            if !qualifies(&subtables, min_subtables) {
                continue;
            }
            (like, per_glyph_sequences(&subtables)?)
        };
        let first_nested = list.lookups.len();
        let Dispatch {
            outer: outer_rules,
            nested: nested_rules,
            bucketed: bucketed_rules,
        } = dispatch_rules(&sequences, first_nested, &glyphs)?;
        let (mut pieces, mut kept, mut subtables) = (0, 0, 0);
        let mut nested = Vec::with_capacity(nested_rules.len());
        for rules in &nested_rules {
            let (lookup, lookup_pieces, lookup_kept, count) =
                rules_lookup(rules, &glyphs, like, false)?;
            nested.push(lookup);
            pieces += lookup_pieces;
            kept += lookup_kept;
            subtables += count;
        }
        let (outer, outer_pieces, outer_kept, outer_count) =
            rules_lookup(&outer_rules, &glyphs, like, true)?;
        kept += outer_kept;
        list.lookups[index] = outer.into();
        list.lookups.extend(nested.into_iter().map(Into::into));
        dispatched.push(Dispatched {
            lookup_index: index,
            rules: sequences.values().map(Vec::len).sum(),
            bucketed_rules,
            outer_rules: outer_rules.len(),
            outer_packed_rules: outer_pieces,
            nested_lookups: (first_nested..first_nested + nested_rules.len()).collect(),
            nested_packed_rules: pieces,
            format2_subtables: subtables + outer_count - kept,
            kept_format3: kept,
        });
    }
    Ok(dispatched)
}

/// An integer with a comma between its thousands, as Python's `{:,}` writes it.
fn thousands(value: usize) -> String {
    let digits = value.to_string();
    let mut out = String::new();
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// The bytes a Coverage takes: a glyph array's or its ranges'.
fn coverage_bytes(coverage: &CoverageTable) -> usize {
    match coverage {
        CoverageTable::Format1(table) => 4 + 2 * table.glyph_array.len(),
        CoverageTable::Format2(table) => 4 + 6 * table.range_records.len(),
        _ => 0,
    }
}

/// The bytes a ClassDef takes: a class array's or its ranges'.
fn class_def_bytes(class_def: &ClassDef) -> usize {
    match class_def {
        ClassDef::Format1(table) => 6 + 2 * table.class_value_array.len(),
        ClassDef::Format2(table) => 4 + 6 * table.class_range_records.len(),
        _ => 0,
    }
}

/// An integer with the noun after it, plural but for one.
fn counted(count: usize, noun: &str) -> String {
    format!(
        "{} {noun}{}",
        thousands(count),
        if count == 1 { "" } else { "s" }
    )
}

/// Refuses a GSUB in which a format-2 chained-context subtable takes more than [`GROUP_RULE_BYTES_LIMIT`] bytes, every one of which lies in the 16-bit offset space of the subtable or of one of its rule sets: its rule tables; its rule sets, each its rule count and an offset a rule; for a subtable of a lookup `outer` lists (a dispatch's outer lookup), its backtrack and lookahead ClassDefs, which are arrays; and its header (with an offset a class of its input), its Coverage and its other ClassDefs. Counting every byte of the subtable, not the rule tables and the arrays alone, refuses the groups a few hundred bytes short of the limit that would otherwise fail to serialize at a message that names no lookup.
pub fn check_group_sizes(gsub: &Gsub, outer: &[usize]) -> Result<(), PackError> {
    let Some(list) = gsub.lookup_list.as_ref() else {
        return Ok(());
    };
    for (index, lookup) in list.lookups.iter().enumerate() {
        let Some(subtables) = chain_subtables(lookup) else {
            continue;
        };
        for (at, subtable) in subtables.iter().enumerate() {
            let ChainedSequenceContext::Format2(table) = subtable else {
                continue;
            };
            let sets: Vec<_> = table
                .chained_class_seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .collect();
            let rule_count: usize = sets
                .iter()
                .map(|set| set.chained_class_seq_rules.len())
                .sum();
            let rules: usize = sets
                .iter()
                .flat_map(|set| set.chained_class_seq_rules.iter())
                .map(|rule| {
                    8 + 2
                        * (rule.backtrack_sequence.len()
                            + rule.input_sequence.len()
                            + rule.lookahead_sequence.len())
                        + 4 * rule.seq_lookup_records.len()
                })
                .sum();
            let set_bytes = 2 * sets.len() + 2 * rule_count;
            let context = class_def_bytes(&table.backtrack_class_def)
                + class_def_bytes(&table.lookahead_class_def);
            let arrays = if outer.contains(&index) {
                [&table.backtrack_class_def, &table.lookahead_class_def]
                    .into_iter()
                    .map(|class_def| match &**class_def {
                        ClassDef::Format1(_) => class_def_bytes(class_def),
                        _ => 0,
                    })
                    .sum()
            } else {
                0
            };
            let rest = 12
                + 2 * table.chained_class_seq_rule_sets.len()
                + coverage_bytes(&table.coverage)
                + class_def_bytes(&table.input_class_def)
                + context
                - arrays;
            let total = rules + set_bytes + arrays + rest;
            if total > GROUP_RULE_BYTES_LIMIT {
                return refuse(format!(
                    "GSUB lookup {index} subtable {at} holds {} bytes, over the {} bytes one chained-context subtable is held to, whose 16-bit offsets no serializer can split: {} bytes of format-2 rules, {} bytes of rule sets ({} in {}), {} bytes of context ClassDef arrays and {} bytes of its header, Coverage and other ClassDefs",
                    thousands(total),
                    thousands(GROUP_RULE_BYTES_LIMIT),
                    thousands(rules),
                    thousands(set_bytes),
                    counted(rule_count, "rule"),
                    counted(sets.len(), "set"),
                    thousands(arrays),
                    thousands(rest)
                ));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    //! The expectations were worked out by hand from the rules the design gives, over the glyph order [`NAMES`].

    use super::*;

    const NAMES: [&str; 15] = [
        "A", "B", "C", "D", "E", "F", "G", "H", "A.alt", "B.alt", "uni200C", "space", "X", "Y", "Z",
    ];

    fn id(name: &str) -> Glyph {
        NAMES
            .iter()
            .position(|held| *held == name)
            .unwrap_or_else(|| panic!("no glyph {name}")) as Glyph
    }

    /// The sets of `{B,C}{D}`.
    fn sets(text: &str) -> Vec<GlyphSet> {
        text.split('}')
            .filter(|part| !part.is_empty())
            .map(|part| {
                let mut glyphs: Vec<Glyph> =
                    part.trim_start_matches('{').split(',').map(id).collect();
                glyphs.sort_unstable();
                glyphs.into()
            })
            .collect()
    }

    /// The rule of `{backtrack}|input|{lookahead}{…}>sequence:lookup,…`.
    fn rule(text: &str) -> Rule {
        let (context, records) = text.split_once('>').expect("a rule");
        let parts: Vec<&str> = context.split('|').collect();
        Rule {
            backtrack: sets(parts[0]),
            input: id(parts[1]),
            lookahead: sets(parts[2]),
            records: records
                .split(',')
                .map(|record| {
                    let (sequence, lookup) = record.split_once(':').expect("a record");
                    (sequence.parse().unwrap(), lookup.parse().unwrap())
                })
                .collect(),
        }
    }

    fn rules(texts: &[&str]) -> Vec<Rule> {
        texts.iter().map(|text| rule(text)).collect()
    }

    fn show_set(set: &[Glyph]) -> String {
        let names: Vec<&str> = set.iter().map(|glyph| NAMES[usize::from(*glyph)]).collect();
        format!("{{{}}}", names.join(","))
    }

    fn show(rule: &Rule) -> String {
        let side = |sets: &[GlyphSet]| sets.iter().map(|set| show_set(set)).collect::<String>();
        let records: Vec<String> = rule
            .records
            .iter()
            .map(|(sequence, lookup)| format!("{sequence}:{lookup}"))
            .collect();
        format!(
            "{}|{}|{}>{}",
            side(&rule.backtrack),
            NAMES[usize::from(rule.input)],
            side(&rule.lookahead),
            records.join(",")
        )
    }

    fn shown(rules: &[Rule]) -> String {
        rules.iter().map(show).collect::<Vec<_>>().join(" ; ")
    }

    fn glyphs() -> Glyphs {
        Glyphs::new(&NAMES)
    }

    fn bucketed(texts: &[&str]) -> Vec<String> {
        buckets(&rules(texts), &glyphs())
            .iter()
            .map(|(followers, rules)| {
                format!(
                    "{} = {}",
                    followers
                        .as_ref()
                        .map_or("-".to_owned(), |set| show_set(set)),
                    shown(rules)
                )
            })
            .collect()
    }

    fn grouped(rules: &[Rule]) -> Vec<String> {
        group_rules(rules, &glyphs())
            .unwrap()
            .iter()
            .map(|packed| match packed {
                Packed::Group(rules) => format!("G {}", shown(rules)),
                Packed::Kept(rule) => format!("K {}", show(rule)),
            })
            .collect()
    }

    /// Each group's piece count, `K` for a rule kept whole.
    fn sizes(rules: &[Rule]) -> Vec<String> {
        group_rules(rules, &glyphs())
            .unwrap()
            .iter()
            .map(|packed| match packed {
                Packed::Group(rules) => format!("G{}", rules.len()),
                Packed::Kept(_) => "K".to_owned(),
            })
            .collect()
    }

    /// `count` rules of one context, each with its own record.
    fn many(count: usize, context: &str) -> Vec<Rule> {
        (1..=count)
            .map(|lookup| rule(&format!("{context}>0:{lookup}")))
            .collect()
    }

    /// A rule of `records` records, 8 + 2 a slot + 4 a record bytes in a group.
    fn big(records: usize, context: &str) -> Rule {
        let records: Vec<String> = (1..=records).map(|lookup| format!("0:{lookup}")).collect();
        rule(&format!("{context}>{}", records.join(",")))
    }

    #[test]
    fn followers_that_allow_the_same_rules_share_a_bucket() {
        assert_eq!(
            bucketed(&["|A|{B,C}>0:1", "|A|{B,C}{D}>0:2", "|A|{D}>0:3"]),
            ["{B,C} = |A|{B,C}>0:1 ; |A|{B,C}{D}>0:2", "{D} = |A|{D}>0:3"]
        );
    }

    /// First slots that overlap without being equal: grouping by equal sets would lose a rule's place, so each follower's bucket holds every rule it allows, in order.
    #[test]
    fn overlapping_first_slots_put_a_rule_in_every_bucket_it_can_match_in() {
        assert_eq!(
            bucketed(&["|A|{B,C}>0:1", "|A|{B,D}>0:2", "|A|{C,D}{B}>0:3"]),
            [
                "{B} = |A|{B,C}>0:1 ; |A|{B,D}>0:2",
                "{C} = |A|{B,C}>0:1 ; |A|{C,D}{B}>0:3",
                "{D} = |A|{B,D}>0:2 ; |A|{C,D}{B}>0:3",
            ]
        );
    }

    #[test]
    fn a_rule_with_no_lookahead_is_in_every_bucket_and_last_alone() {
        assert_eq!(
            bucketed(&["|A|{B}>0:1", "|A|>0:2", "|A|{B,C}>0:3"]),
            [
                "{B} = |A|{B}>0:1 ; |A|>0:2 ; |A|{B,C}>0:3",
                "{C} = |A|>0:2 ; |A|{B,C}>0:3",
                "- = |A|>0:2",
            ]
        );
        assert_eq!(
            bucketed(&["|A|>0:1", "{B}|A|>0:2"]),
            ["- = |A|>0:1 ; {B}|A|>0:2"]
        );
        assert_eq!(bucketed(&[]), [""; 0]);
    }

    /// The ZWNJ's bucket comes before the bucket of an earlier rule list.
    #[test]
    fn the_bucket_that_holds_the_zwnj_is_first() {
        assert_eq!(
            bucketed(&["|A|{B}>0:1", "|A|{C,uni200C}>0:2", "|A|{B,C}>0:3"]),
            [
                "{uni200C} = |A|{C,uni200C}>0:2",
                "{B} = |A|{B}>0:1 ; |A|{B,C}>0:3",
                "{C} = |A|{C,uni200C}>0:2 ; |A|{B,C}>0:3",
            ]
        );
    }

    /// One group's rules are written over the atoms of their own slot sets: {B,C} and {B,D} cut each other into {B}, {C}, {D}, and a rule's pieces take its place in product order.
    #[test]
    fn a_group_refines_its_rules_over_its_own_atoms() {
        assert_eq!(
            grouped(&rules(&[
                "|A|{B,C}>0:1",
                "|A|{B,D}>0:2",
                "{B}|A|{C}{B,C,D}>0:3"
            ])),
            [
                "G |A|{B}>0:1 ; |A|{C}>0:1 ; |A|{B}>0:2 ; |A|{D}>0:2 ; {B}|A|{C}{B}>0:3 ; {B}|A|{C}{C}>0:3 ; {B}|A|{C}{D}>0:3"
            ]
        );
    }

    /// A group holds one family, a letter's plain and suffixed inputs together; the streams go largest first, ties in first-seen order, and a later stream's first group goes at the start.
    #[test]
    fn a_group_holds_one_family_and_larger_streams_pack_first() {
        assert_eq!(
            grouped(&rules(&[
                "|A|{B,C}>0:1",
                "|B|{B,C}>0:2",
                "|A.alt|{C,D}>0:3",
                "|A|{D}>0:4",
                "|B|{C}>0:5"
            ])),
            [
                "G |B|{B}>0:2 ; |B|{C}>0:2 ; |B|{C}>0:5",
                "G |A|{B}>0:1 ; |A|{C}>0:1 ; |A|{D}>0:4 ; |A.alt|{C}>0:3 ; |A.alt|{D}>0:3",
            ]
        );
        assert_eq!(
            grouped(&rules(&[
                "|A.alt|{B}>0:1",
                "|A|{B}>0:2",
                "|A|{C}>0:3",
                "|A.alt|{C,D}>0:4",
                "|A|{B,C,D}>0:5"
            ])),
            [
                "G |A|{B}>0:2 ; |A|{C}>0:3 ; |A|{B}>0:5 ; |A|{C}>0:5 ; |A|{D}>0:5 ; |A.alt|{B}>0:1 ; |A.alt|{C}>0:4 ; |A.alt|{D}>0:4"
            ]
        );
    }

    /// A slot short of the farthest that holds the ZWNJ is never cut: a rule that would cut it goes to another group, a rule whose own sets cut it keeps a format-3 subtable, and the farthest slot on a side is cut freely.
    #[test]
    fn a_cut_never_splits_a_zwnj_slot_short_of_the_farthest() {
        assert_eq!(
            grouped(&rules(&[
                "|A|{B,uni200C}{C}>0:1",
                "|A|{B}{D}>0:2",
                "|A|{C}{C,D}>0:3"
            ])),
            [
                "G |A|{B,uni200C}{C}>0:1",
                "G |A|{B}{D}>0:2 ; |A|{C}{C}>0:3 ; |A|{C}{D}>0:3"
            ]
        );
        assert_eq!(
            grouped(&rules(&["|A|{B,uni200C}{B}>0:1", "|A|{C}>0:2"])),
            ["K |A|{B,uni200C}{B}>0:1", "G |A|{C}>0:2"]
        );
        assert_eq!(
            grouped(&rules(&[
                "|A|{B}{C,uni200C}>0:1",
                "|A|{B}{C}>0:2",
                "{B,uni200C}|A|>0:3",
                "{B}|A|>0:4"
            ])),
            [
                "G |A|{B}{C}>0:1 ; |A|{B}{uni200C}>0:1 ; |A|{B}{C}>0:2 ; {B}|A|>0:3 ; {uni200C}|A|>0:3 ; {B}|A|>0:4"
            ]
        );
    }

    /// A kept rule goes where a new group would: right after its stream's last group, at the start for a stream's first rule, so a later stream's kept rule lands before an earlier stream's.
    #[test]
    fn a_kept_rule_takes_a_new_groups_place() {
        assert_eq!(
            grouped(&rules(&[
                "|A|{B,uni200C}{B}>0:1",
                "|A|{C}>0:2",
                "|A|{D}>0:3",
                "|A.alt|{B,uni200C}{B}>0:4",
                "|A.alt|{D}>0:5"
            ])),
            [
                "K |A.alt|{B,uni200C}{B}>0:4",
                "K |A|{B,uni200C}{B}>0:1",
                "G |A|{C}>0:2 ; |A|{D}>0:3 ; |A.alt|{D}>0:5"
            ]
        );
    }

    /// A rule that cuts {B,C} in each held rule adds one piece to each and one of its own: with 24 held rules that is the slack, and it joins; with 25 it starts a group.
    #[test]
    fn a_rule_joins_a_group_within_the_slack_and_starts_a_new_one_past_it() {
        let cutter = rule("|A|{B}>0:99");
        let mut within = many(REFINE_SLACK, "|A|{B,C}");
        within.push(cutter.clone());
        assert_eq!(sizes(&within), ["G49"]);
        let mut past = many(REFINE_SLACK + 1, "|A|{B,C}");
        past.push(cutter);
        assert_eq!(sizes(&past), ["G25", "G1"]);
    }

    /// A rule of 100 records and one slot is 410 bytes: 117 of them are 47,970 bytes, and the next would pass the cap.
    #[test]
    fn a_group_stops_at_the_byte_cap() {
        let rules: Vec<Rule> = (0..118).map(|_| big(100, "|A|{B}")).collect();
        assert_eq!(rules[0].bytes(), 410);
        assert_eq!(sizes(&rules[..117]), ["G117"]);
        assert_eq!(sizes(&rules), ["G117", "G1"]);
    }

    /// Rules of 2,010 bytes that a later rule cuts in two: ten of them double to 40,200 bytes, under the cap, and the rule joins; twenty would double past it, though within the slack, so it starts a group.
    #[test]
    fn a_rule_that_cuts_held_rules_adds_their_bytes_against_the_cap() {
        let cutter = rule("|A|{B}>0:1");
        let mut ten: Vec<Rule> = (0..10).map(|_| big(500, "|A|{B,C}")).collect();
        assert_eq!(ten[0].bytes(), 2010);
        ten.push(cutter.clone());
        assert_eq!(sizes(&ten), ["G21"]);
        let mut twenty: Vec<Rule> = (0..20).map(|_| big(500, "|A|{B,C}")).collect();
        twenty.push(cutter);
        assert_eq!(sizes(&twenty), ["G20", "G1"]);
    }

    /// A rule whose slots overlap into more pieces than the cap holds is kept whole, counted and not written out: 4³ × 8³ of them, 8⁹ × 4³, and 7⁶⁴, past what a `usize` holds.
    #[test]
    fn a_rule_of_more_pieces_than_the_cap_is_kept_whole() {
        let wide = |full: usize| {
            rule(&format!(
                "|A|{}{{A,B,C,D}}{{A,B,E,F}}{{A,C,E,G}}>0:1",
                "{A,B,C,D,E,F,G,H}".repeat(full)
            ))
        };
        let mut endless = rule("|A|{B}>0:1");
        endless.lookahead = (0..64)
            .map(|slot| {
                let glyphs: Vec<Glyph> = (0..8).filter(|glyph| *glyph != slot % 8).collect();
                glyphs.into()
            })
            .collect();
        for wide in [wide(3), wide(9), endless] {
            let rules = [rule("|A|{B}>0:1"), wide.clone(), rule("|A|{C}>0:1")];
            let packed = group_rules(&rules, &glyphs()).unwrap();
            assert_eq!(packed.len(), 3);
            assert_eq!(packed[1], Packed::Kept(wide));
        }
    }

    #[test]
    fn a_rule_with_more_slots_than_a_cut_marks_is_refused() {
        let wide = Rule {
            backtrack: Vec::new(),
            input: id("A"),
            lookahead: vec![sets("{B}")[0].clone(); 65],
            records: Rc::from([(0, 1)]),
        };
        assert_eq!(
            group_rules(&[wide], &glyphs()).unwrap_err().0,
            "a chained-context rule has 65 slots on one side, past the 64 the packer cuts"
        );
    }

    /// The seven rules of a toy lookup, as format-3 subtables.
    const TOY: [&str; 7] = [
        "|A|{uni200C}>0:0",
        "{B}|A|{B,C}>0:1",
        "|A|{B,D}{B}>0:1",
        "|A|{B,C}>0:2",
        "|A|{B,D}>0:0",
        "|B|{C}>0:3",
        "|B|>0:3",
    ];

    fn toy_gsub(extension: bool, flag: LookupFlag, mark_filtering_set: Option<u16>) -> Gsub {
        let like = Like {
            extension,
            flag,
            mark_filtering_set,
        };
        let single = || SubstitutionLookup::Single(Lookup::new(LookupFlag::empty(), Vec::new()));
        let chain = like.lookup(rules(&TOY).iter().map(format3_subtable).collect());
        Gsub::new(
            Default::default(),
            Default::default(),
            write_fonts::tables::gsub::SubstitutionLookupList::new(vec![
                single(),
                single(),
                chain,
                single(),
            ]),
        )
    }

    /// A lookup's rules as [`per_glyph_sequences`] reads them back, in glyph order, with its subtables' formats.
    fn read_back(lookup: &SubstitutionLookup) -> (Vec<u8>, Vec<String>) {
        let subtables = chain_subtables(lookup).expect("a chained-context lookup");
        let formats = subtables
            .iter()
            .map(|subtable| match subtable {
                ChainedSequenceContext::Format2(_) => 2,
                ChainedSequenceContext::Format3(_) => 3,
                _ => 0,
            })
            .collect();
        let rules = per_glyph_sequences(&subtables)
            .unwrap()
            .values()
            .flatten()
            .map(show)
            .collect();
        (formats, rules)
    }

    /// The dispatch of the toy lookup: the outer lookup at the lookup's index naming a nested lookup for each bucket depth, the nested lookups after the list's last lookup, each a glyph's bucket of that depth, and every lookup of the compiled lookup's type, flag and mark filtering set.
    #[test]
    fn a_lookup_is_dispatched_on_the_glyph_after_the_input() {
        let flag = LookupFlag::IGNORE_MARKS | LookupFlag::USE_MARK_FILTERING_SET;
        for (extension, flag, set) in [(true, flag, Some(3)), (false, LookupFlag::empty(), None)] {
            let mut gsub = toy_gsub(extension, flag, set);
            let dispatched = pack(&mut gsub, &NAMES, 1).unwrap();
            assert_eq!(
                dispatched,
                [Dispatched {
                    lookup_index: 2,
                    rules: 7,
                    bucketed_rules: 12,
                    outer_rules: 6,
                    outer_packed_rules: 6,
                    nested_lookups: vec![4, 5, 6, 7],
                    nested_packed_rules: 18,
                    format2_subtables: 8,
                    kept_format3: 0,
                }]
            );
            let lookups = &gsub.lookup_list.as_ref().unwrap().lookups;
            assert_eq!(lookups.len(), 8);
            for index in [0, 1, 3] {
                assert!(matches!(&*lookups[index], SubstitutionLookup::Single(_)));
            }
            for index in [2, 4, 5, 6, 7] {
                let like = Like::of(&lookups[index]).unwrap();
                assert_eq!(
                    (like.extension, like.flag, like.mark_filtering_set),
                    (extension, flag, set),
                    "lookup {index}"
                );
            }
            assert_eq!(
                read_back(&lookups[2]),
                (
                    vec![2, 2],
                    rules(&[
                        "|A|{uni200C}>0:4",
                        "|A|{B}>0:5",
                        "|A|{C}>0:6",
                        "|A|{D}>0:7",
                        "|B|{C}>0:4",
                        "|B|>0:5"
                    ])
                    .iter()
                    .map(show)
                    .collect()
                )
            );
            let nested: [(Vec<u8>, &[&str]); 4] = [
                (vec![2, 2], &["|A|{uni200C}>0:0", "|B|{C}>0:3", "|B|>0:3"]),
                (
                    vec![2, 2],
                    &[
                        "{B}|A|{B}>0:1",
                        "{B}|A|{C}>0:1",
                        "|A|{B}{B}>0:1",
                        "|A|{D}{B}>0:1",
                        "|A|{B}>0:2",
                        "|A|{C}>0:2",
                        "|A|{B}>0:0",
                        "|A|{D}>0:0",
                        "|B|>0:3",
                    ],
                ),
                (vec![2], &["{B}|A|{B,C}>0:1", "|A|{B,C}>0:2"]),
                (
                    vec![2],
                    &["|A|{B}{B}>0:1", "|A|{D}{B}>0:1", "|A|{B}>0:0", "|A|{D}>0:0"],
                ),
            ];
            for (index, (formats, texts)) in (4..).zip(nested) {
                let expected: Vec<String> = texts.iter().map(|text| (*text).to_owned()).collect();
                assert_eq!(
                    read_back(&lookups[index]),
                    (formats, expected),
                    "lookup {index}"
                );
            }
        }
    }

    /// A lookup under the subtable minimum, one of another kind, and one with a rule of two input slots or a record past sequence index 0 are left as compiled.
    #[test]
    fn a_lookup_that_does_not_qualify_is_left_as_compiled() {
        let mut small = toy_gsub(true, LookupFlag::empty(), None);
        assert_eq!(pack(&mut small, &NAMES, MIN_SUBTABLES).unwrap(), []);
        assert_eq!(small.lookup_list.as_ref().unwrap().lookups.len(), 4);
        let two_inputs = ChainedSequenceContext::format_3(
            Vec::new(),
            vec![coverage(&[0]), coverage(&[1])],
            Vec::new(),
            lookup_records(&[(0, 1)]),
        );
        let late_record = format3_subtable(&rule("|A|{B}>1:1"));
        let glyph_rules = ChainedSequenceContext::format_1(coverage(&[0]), vec![None]);
        let fine = format3_subtable(&rule("|A|{B}>0:1"));
        assert!(qualifies(&[&fine, &fine], 2));
        assert!(!qualifies(&[&fine], 2));
        for odd in [&two_inputs, &late_record, &glyph_rules] {
            assert!(!qualifies(&[&fine, odd], 1));
        }
        assert_eq!(
            per_glyph_sequences(&[&two_inputs]).unwrap_err().0,
            "format-3 rule has 2 input slots, expected one"
        );
        assert_eq!(
            per_glyph_sequences(&[&glyph_rules]).unwrap_err().0,
            "unexpected chained-context subtable format"
        );
    }

    /// A format-2 subtable no compiler writes for these rules, which the reader refuses.
    #[test]
    fn a_format_2_subtable_that_cannot_be_read_as_rules_is_refused() {
        let classes = |pairs: &[(&str, u16)]| -> ClassDef {
            class_def(
                &pairs
                    .iter()
                    .map(|(name, class)| (id(name), *class))
                    .collect(),
                false,
            )
        };
        let subtable = |input: ClassDef, rule: ChainedClassSequenceRule| {
            ChainedSequenceContext::format_2(
                coverage(&[id("A")]),
                classes(&[("B", 1)]),
                input,
                classes(&[("C", 1)]),
                vec![None, Some(ChainedClassSequenceRuleSet::new(vec![rule]))],
            )
        };
        let refusal =
            |input: ClassDef, backtrack: Vec<u16>, more: Vec<u16>, lookahead: Vec<u16>| {
                let rule = ChainedClassSequenceRule::new(
                    backtrack,
                    more,
                    lookahead,
                    lookup_records(&[(0, 1)]),
                );
                per_glyph_sequences(&[&subtable(input, rule)])
                    .unwrap_err()
                    .0
            };
        let input = || classes(&[("A", 1)]);
        assert_eq!(
            refusal(classes(&[("B", 1)]), vec![1], vec![], vec![1]),
            "format-2 ChainSubClassSet 1 matches no covered glyph"
        );
        assert_eq!(
            refusal(input(), vec![1], vec![], vec![0]),
            "packed rule references class 0"
        );
        assert_eq!(
            refusal(input(), vec![1], vec![1], vec![1]),
            "format-2 rule has 2 input slots, expected one"
        );
        assert_eq!(
            refusal(input(), vec![2], vec![], vec![1]),
            "packed rule references backtrack class 2, which classes no glyph"
        );
        assert_eq!(
            refusal(input(), vec![1], vec![], vec![3]),
            "packed rule references lookahead class 3, which classes no glyph"
        );
        let empty_slot = ChainedSequenceContext::format_3(
            Vec::new(),
            vec![coverage(&[0])],
            vec![coverage(&[])],
            lookup_records(&[(0, 1)]),
        );
        assert_eq!(
            per_glyph_sequences(&[&empty_slot]).unwrap_err().0,
            "a chained-context rule has a slot that holds no glyph"
        );
    }

    /// The formats fontTools writes: a ClassDef as ranges when three words a range are fewer than a word a glyph of its span and one more, a Coverage as ranges when they are fewer than a third of its glyphs.
    #[test]
    fn a_coverage_and_a_class_def_take_the_format_fonttools_writes() {
        let class_format = |pairs: &[(Glyph, u16)], array: bool| -> u8 {
            match class_def(&pairs.iter().copied().collect(), array) {
                ClassDef::Format1(_) => 1,
                ClassDef::Format2(_) => 2,
                _ => 0,
            }
        };
        assert_eq!(class_format(&[(5, 1), (6, 1), (7, 1)], false), 2);
        assert_eq!(class_format(&[(5, 1), (7, 1)], false), 1);
        assert_eq!(class_format(&[(5, 1), (6, 2)], false), 1);
        assert_eq!(
            class_format(&[(5, 1), (6, 1), (7, 1), (9, 2), (10, 2), (11, 2)], false),
            2
        );
        assert_eq!(class_format(&[(5, 1), (6, 1), (9, 1), (10, 1)], false), 2);
        assert_eq!(class_format(&[(5, 1), (6, 1), (7, 1), (9, 2)], false), 1);
        assert_eq!(class_format(&[], false), 2);
        assert_eq!(class_format(&[(5, 1), (6, 1), (7, 1)], true), 1);
        assert_eq!(class_format(&[], true), 2);
        assert_eq!(
            class_def(&[(5, 1), (7, 2)].into_iter().collect(), true),
            ClassDef::format_1(GlyphId16::new(5), vec![1, 0, 2])
        );
        assert_eq!(
            class_def(
                &[(5, 1), (6, 1), (7, 1), (8, 1), (10, 2)]
                    .into_iter()
                    .collect(),
                false
            ),
            ClassDef::format_2(vec![
                ClassRangeRecord::new(GlyphId16::new(5), GlyphId16::new(8), 1),
                ClassRangeRecord::new(GlyphId16::new(10), GlyphId16::new(10), 2),
            ])
        );
        let coverage_format = |glyphs: &[Glyph]| -> u8 {
            match coverage(glyphs) {
                CoverageTable::Format1(_) => 1,
                CoverageTable::Format2(_) => 2,
                _ => 0,
            }
        };
        assert_eq!(coverage_format(&[1, 2, 3, 4]), 2);
        assert_eq!(coverage_format(&[1, 2, 3]), 1);
        assert_eq!(coverage_format(&[1, 3, 5]), 1);
        assert_eq!(coverage_format(&[1, 2, 3, 4, 6, 7, 8, 9]), 2);
        assert_eq!(coverage_format(&[1, 2, 3, 4, 6, 7, 8, 10]), 1);
        assert_eq!(coverage_format(&[]), 1);
        assert_eq!(
            coverage(&[1, 2, 3, 4, 6, 7, 8, 9]),
            CoverageTable::format_2(vec![
                RangeRecord::new(GlyphId16::new(1), GlyphId16::new(4), 0),
                RangeRecord::new(GlyphId16::new(6), GlyphId16::new(9), 4),
            ])
        );
    }

    /// A group as one format-2 subtable: its input glyphs each a class from 1, each side's atoms classes from 1 by first glyph, the rules in their input class's set with one input slot, and no set for class 0. With `arrays`, a context ClassDef that classes a glyph is format 1 from its first glyph to its last, and one that classes none stays the empty format 2.
    #[test]
    fn a_group_is_one_format_2_subtable_over_shared_class_defs() {
        let group = rules(&["|B|{C}>0:1", "|A|{D}{B}>0:2", "{H}|A|{B}>0:3", "|B|{D}>0:4"]);
        let ChainedSequenceContext::Format2(table) = format2_subtable(&group, false) else {
            panic!("format 2");
        };
        assert_eq!(*table.coverage, coverage(&[id("A"), id("B")]));
        assert_eq!(
            *table.input_class_def,
            class_def(&[(id("A"), 1), (id("B"), 2)].into_iter().collect(), false)
        );
        assert_eq!(
            *table.backtrack_class_def,
            class_def(&[(id("H"), 1)].into_iter().collect(), false)
        );
        assert_eq!(
            *table.lookahead_class_def,
            class_def(
                &[(id("B"), 1), (id("C"), 2), (id("D"), 3)]
                    .into_iter()
                    .collect(),
                false
            )
        );
        /// A written rule: its backtrack classes, its input classes past the first, its lookahead classes, and the lookup its record names.
        type Written = (Vec<u16>, Vec<u16>, Vec<u16>, u16);
        let sets: Vec<Option<Vec<Written>>> = table
            .chained_class_seq_rule_sets
            .iter()
            .map(|set| {
                set.as_ref().map(|set| {
                    set.chained_class_seq_rules
                        .iter()
                        .map(|rule| {
                            (
                                rule.backtrack_sequence.clone(),
                                rule.input_sequence.clone(),
                                rule.lookahead_sequence.clone(),
                                rule.seq_lookup_records[0].lookup_list_index,
                            )
                        })
                        .collect()
                })
            })
            .collect();
        assert_eq!(
            sets,
            [
                None,
                Some(vec![
                    (vec![], vec![], vec![3, 1], 2),
                    (vec![1], vec![], vec![1], 3)
                ]),
                Some(vec![
                    (vec![], vec![], vec![2], 1),
                    (vec![], vec![], vec![3], 4)
                ]),
            ]
        );
        let outer = rules(&["|A|{B,D}>0:4", "|A|>0:5"]);
        let ChainedSequenceContext::Format2(table) = format2_subtable(&outer, true) else {
            panic!("format 2");
        };
        assert_eq!(*table.backtrack_class_def, ClassDef::format_2(Vec::new()));
        assert_eq!(
            *table.lookahead_class_def,
            ClassDef::format_1(GlyphId16::new(id("B")), vec![1, 0, 1])
        );
    }

    /// A subtable of 2,906 distinct rules of 20 bytes in one rule set is 63,980 bytes: 58,120 of rules, 5,814 of the rule set (its count and an offset a rule), and 46 of its header (16, with two class offsets), its Coverage (6) and its three one-glyph ClassDefs (8 each); it is within the limit and serializes. One more rule passes the limit, with the backtrack and lookahead ClassDefs counted as an outer lookup's arrays or not. A subtable of 3,200 such rules, 64,000 bytes of rule tables alone, does not serialize, its rules past what its rule set's 16-bit offsets reach, and is refused.
    #[test]
    fn a_group_past_what_one_subtable_holds_is_refused() {
        let gsub = |count: usize, like: Like| {
            let rules: Vec<Rule> = (0..count)
                .map(|at| rule(&format!("{{B}}|A|{{C}}>0:{at},0:{}", at + 1)))
                .collect();
            assert_eq!(rules[0].bytes(), 20);
            Gsub::new(
                Default::default(),
                Default::default(),
                write_fonts::tables::gsub::SubstitutionLookupList::new(vec![
                    like.lookup(vec![format2_subtable(&rules, true)]),
                ]),
            )
        };
        let like = |extension: bool| Like {
            extension,
            flag: LookupFlag::empty(),
            mark_filtering_set: None,
        };
        assert_eq!(check_group_sizes(&gsub(2906, like(true)), &[]), Ok(()));
        assert_eq!(check_group_sizes(&gsub(2906, like(true)), &[0]), Ok(()));
        assert!(write_fonts::dump_table(&gsub(2906, like(true))).is_ok());
        assert_eq!(
            check_group_sizes(&gsub(2907, like(false)), &[])
                .unwrap_err()
                .0,
            "GSUB lookup 0 subtable 0 holds 64,002 bytes, over the 64,000 bytes one chained-context subtable is held to, whose 16-bit offsets no serializer can split: 58,140 bytes of format-2 rules, 5,816 bytes of rule sets (2,907 rules in 1 set), 0 bytes of context ClassDef arrays and 46 bytes of its header, Coverage and other ClassDefs"
        );
        assert_eq!(
            check_group_sizes(&gsub(2907, like(true)), &[0])
                .unwrap_err()
                .0,
            "GSUB lookup 0 subtable 0 holds 64,002 bytes, over the 64,000 bytes one chained-context subtable is held to, whose 16-bit offsets no serializer can split: 58,140 bytes of format-2 rules, 5,816 bytes of rule sets (2,907 rules in 1 set), 16 bytes of context ClassDef arrays and 30 bytes of its header, Coverage and other ClassDefs"
        );
        assert_eq!(
            check_group_sizes(&gsub(3200, like(true)), &[])
                .unwrap_err()
                .0,
            "GSUB lookup 0 subtable 0 holds 70,448 bytes, over the 64,000 bytes one chained-context subtable is held to, whose 16-bit offsets no serializer can split: 64,000 bytes of format-2 rules, 6,402 bytes of rule sets (3,200 rules in 1 set), 0 bytes of context ClassDef arrays and 46 bytes of its header, Coverage and other ClassDefs"
        );
        assert!(write_fonts::dump_table(&gsub(3200, like(true))).is_err());
    }

    #[test]
    fn an_integer_takes_a_comma_between_its_thousands() {
        assert_eq!(
            [0, 999, 1000, 64_020, 1_234_567].map(thousands),
            ["0", "999", "1,000", "64,020", "1,234,567"]
        );
    }

    /// A font without the ZWNJ has no slot to keep whole, and a glyph's family is its name up to the first dot.
    #[test]
    fn the_glyph_names_give_the_families_and_the_zwnj() {
        let glyphs = glyphs();
        assert_eq!(glyphs.family(id("A")), glyphs.family(id("A.alt")));
        assert_ne!(glyphs.family(id("A")), glyphs.family(id("B")));
        assert!(glyphs.holds_zwnj(&[id("B"), id("uni200C")]));
        assert!(!glyphs.holds_zwnj(&[id("B")]));
        let without = Glyphs::new(&["A", "B"]);
        assert!(!without.holds_zwnj(&[0, 1]));
    }
}
