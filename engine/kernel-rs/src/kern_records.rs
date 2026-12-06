//! The kern stage's records: which records match each break, which one decides its value, and the two record errors, `E-KERN-UNMATCHED` and `E-KERN-INCOMPARABLE`. [`Records::resolve`] applies the rules below over the breaks in label order ([`crate::kern_pairs`]), and [`crate::kern_pairs`]' **Errors.** says when each error is reported.
//!
//! **Matching and precedence.** A record in rune R's block matches a break when the left cell is R's and fits the record's `stance`, `entry` and `bitmap` ([`own_fits`]), and the right cell fits `right`: its `family` and `class` (a predicate class, or a group of the record's own rune, by the loader's resolved membership), its settled `stance`, its `exit` state and its bound drawing, and none of its `except` entries. A right-facing family is literal, so a ligature follower is named explicitly. A `right.glyph` matches the kern glyphs it names and nothing else, and a `right` without one matches no kern glyph. A record's match set is every break it matches, the breaks it reaches through an inheriting ligature included. Among the records that match a break, the one whose match set lies inside every other's decides, and values never add. Two matching records with different values whose match sets are equal, or neither of which lies inside the other, are `E-KERN-INCOMPARABLE`; two with one value never conflict, and either may be reported as the decider. A narrowed spec's breaks are not the whole alphabet's. It lacks some, so two records whose breaks nest over the whole alphabet can match the same breaks over a small alphabet that lacks the runes or the cells only the broader one matches. It can also reach breaks the whole alphabet never does: an alphabet that keeps two letters and leaves out their ligature settles them side by side, so its breaks can stop nesting two records, or nest them the other way round. So on a narrowed spec a record also takes precedence over another when its keys put its match set inside the other's ([`Records::keys_inside`]). The keys compare a cell's values only with the values they name, so every cell any alphabet settles fits two records as one of the cells their keys tell apart does, and a record whose match set lies inside another's over those cells has its breaks inside or level with the other's over the whole alphabet: the narrowed spec picks the record the whole alphabet picks wherever that build kerns the break. Two records whose keys do not nest are ordered over the whole alphabet only by which cells it settles, which a narrowed spec cannot know. It orders them by its own breaks, as the whole alphabet does wherever its breaks are among the whole alphabet's, and when its breaks do not nest them either, the record listed first decides, with every other record left that gives its value. So a narrowed spec kerns a break unlike the whole alphabet only through two records whose keys do not nest, where its own breaks order them the other way round, which takes a break the whole alphabet never reaches, or do not order them and the whole alphabet's pick is not listed first.
//!
//! **Ligature inheritance.** A ligature stance in its `KernBlock.inherits` (the stances `outgoing.stance` maps, explicitly or by default) takes the kern records of the trailing component that name that component stance or no stance and set neither `entry` nor `bitmap`. They apply to the ligature stance's own leading cells and keep their `right`. Every record of the ligature's own block outranks every inherited one: inherited records are consulted at a break only when no own record matches it. A stance that opts out with `outgoing: {exception: …}` inherits nothing. The trailing component's own block is the one read, so a ligature does not pass on what it inherits.
//!
//! **Kern groups.** A kern glyph takes the records of every group that holds it (`model.KernGroup`), each matched against the breaks the glyph leads as its own records are. Its own records outrank every group's, and a narrower group's outrank a broader one's (the loader makes two groups that share a mark nest): a tier's records are consulted at a break only when no record of an earlier tier matches it, as a ligature's inherited records are. A group record's match set is every break it matches under any member, so it is `E-KERN-UNMATCHED` only when it matches none.
//!
//! **Tiers.** A break's candidates are the first nonempty tier of its leading cell: its own block's matching records; then, for a ligature stance, the records it inherits ([`inheritable`]), or, for a kern glyph, each group that holds it, the group with the fewest members first. A tier after the first matches its records on `right` alone.
//!
//! **Records.** [`Records`] lists every record in `kern._all_records`' order, which the answer's record positions count through: each rune's block in the spec's order, then each kern glyph's in the registry's order, then each kern group's in the glyph file's order. Two records equal in every field, `why` and provenance included, are one record: their breaks merge into one match set, they are reported unmatched once, at the first one's place, and they sort among a break's candidates at the last one's place. [`Records`] gives each such set one class and reads every record through its class. The loader never builds two such records, and records built by hand can. A candidate list keeps a record a block lists twice twice, so a decider list can name one record twice, as an `E-KERN-NARROWER` message then shows.
//!
//! **Order.** A break's candidates are sorted by record position, and every candidate no other outranks that gives the first one's value decides. `E-KERN-INCOMPARABLE` is reported once for each two records, in the order their first shared break comes, naming that break and whether the tier was inherited, and `E-KERN-UNMATCHED` after them, in record order.

use std::ops::Range;

use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::kern_input::{KernFollower, KernPayload, KernRecord};
use crate::kern_pairs::BreakList;
use crate::kern_sides::{CellView, Facing, KERN_GLYPH_STANCE, KernCells, NONE_STATE};

/// The value [`Records::keys_inside`] gives a cell for whatever the two records it compares leave unnamed. Every rune, stance, height, drawing and glyph name starts with a letter, so none is named so.
pub const UNNAMED: &str = "*unnamed";
/// What a decider's text adds when a ligature inherits its record, `kern.INHERITED_MARK`.
pub const INHERITED_MARK: &str = " (inherited)";
/// The code of a record that matches no break.
pub const UNMATCHED: &str = "E-KERN-UNMATCHED";
/// The code of two records that match one break with different values and do not nest.
pub const INCOMPARABLE: &str = "E-KERN-INCOMPARABLE";

/// What a record's `right` or `except` entry reads of a following cell: its rune or glyph name, whether it is a kern glyph's, its stance, its exit state and its bound drawing.
#[derive(Clone, Copy, Debug)]
pub struct Follower<'v> {
    pub rune: &'v str,
    pub glyph: bool,
    pub stance: &'v str,
    pub exit: &'v str,
    pub bound: Option<&'v str>,
}

impl<'v> Follower<'v> {
    /// The cell `view` as a following cell.
    pub fn of(view: &CellView<'v>) -> Self {
        Self {
            rune: view.rune,
            glyph: view.glyph(),
            stance: view.stance,
            exit: view.far_state(Facing::Following),
            bound: view.bound,
        }
    }
}

/// One `right` or `except` entry, its class resolved to the runes it holds.
struct Atom<'a> {
    glyph: &'a [String],
    family: &'a [String],
    /// The class's members, `None` when the entry names no class.
    members: Option<HashSet<&'a str>>,
    stance: Option<&'a str>,
    exit: Option<&'a str>,
    bitmap: Option<&'a str>,
}

impl Atom<'_> {
    /// Whether the entry fits `cell`: a `glyph` entry fits only the kern glyphs it names and no entry without one fits a kern glyph, and every other key that is set must hold the cell's value.
    fn fits(&self, cell: Follower<'_>) -> bool {
        if !self.glyph.is_empty() || cell.glyph {
            return cell.glyph && self.glyph.iter().any(|name| name == cell.rune);
        }
        if !self.family.is_empty() && !self.family.iter().any(|name| name == cell.rune) {
            return false;
        }
        if let Some(members) = &self.members
            && !members.contains(cell.rune)
        {
            return false;
        }
        if self.stance.is_some_and(|stance| stance != cell.stance) {
            return false;
        }
        if self.exit.is_some_and(|exit| exit != cell.exit) {
            return false;
        }
        self.bitmap.is_none_or(|bitmap| cell.bound == Some(bitmap))
    }
}

/// One record class's matcher: the class's record and its `right` and `except` entries.
struct Matching<'a> {
    record: &'a KernRecord,
    right: Atom<'a>,
    except: Vec<Atom<'a>>,
}

impl Matching<'_> {
    /// Whether the record's `right` fits `cell` and none of its `except` entries does.
    fn right_fits(&self, cell: Follower<'_>) -> bool {
        self.right.fits(cell) && !self.except.iter().any(|atom| atom.fits(cell))
    }
}

/// Whether the record's own-side keys fit the leading cell: its `stance`, its `entry` state and its bound drawing, each where the record sets it.
pub fn own_fits(record: &KernRecord, cell: &CellView<'_>) -> bool {
    record
        .stance
        .as_deref()
        .is_none_or(|stance| stance == cell.stance)
        && record
            .entry
            .as_deref()
            .is_none_or(|entry| entry == cell.far_state(Facing::Leading))
        && record
            .bitmap
            .as_deref()
            .is_none_or(|bitmap| cell.bound == Some(bitmap))
}

/// Whether every leading cell `narrow`'s own-side keys fit, `broad`'s fit: each of `broad`'s is unset or is `narrow`'s.
fn own_keys_inside(narrow: &KernRecord, broad: &KernRecord) -> bool {
    [
        (&broad.stance, &narrow.stance),
        (&broad.entry, &narrow.entry),
        (&broad.bitmap, &narrow.bitmap),
    ]
    .into_iter()
    .all(|(wide, tight)| wide.is_none() || wide == tight)
}

/// Whether a ligature stance mapped to the trailing component's `source` stance takes this record of the component's block: it names that stance or none, and sets neither `entry` nor `bitmap`.
pub fn inheritable(record: &KernRecord, source: &str) -> bool {
    record.entry.is_none()
        && record.bitmap.is_none()
        && record
            .stance
            .as_deref()
            .is_none_or(|stance| stance == source)
}

/// A record's provenance as `str(record.provenance)` writes it: `file:path`, or `None` for a record with none.
pub fn provenance_text(record: &KernRecord) -> String {
    match &record.provenance {
        Some(provenance) => format!("{}:{}", provenance.file, provenance.path),
        None => "None".to_owned(),
    }
}

/// One list key as `kern.describe` writes it: the one name bare, or several in brackets.
fn listed(names: &[String]) -> String {
    match names {
        [one] => one.clone(),
        _ => format!("[{}]", names.join(", ")),
    }
}

fn describe_follower(atom: &KernFollower) -> String {
    let mut keys: Vec<String> = Vec::new();
    if !atom.glyph.is_empty() {
        keys.push(format!("glyph: {}", listed(&atom.glyph)));
    }
    if !atom.family.is_empty() {
        keys.push(format!("family: {}", listed(&atom.family)));
    }
    for (key, value) in [
        ("class", &atom.klass),
        ("stance", &atom.stance),
        ("exit", &atom.exit),
        ("bitmap", &atom.bitmap),
    ] {
        if let Some(value) = value {
            keys.push(format!("{key}: {value}"));
        }
    }
    if !atom.except.is_empty() {
        let items: Vec<String> = atom.except.iter().map(describe_follower).collect();
        keys.push(format!("except: [{}]", items.join(", ")));
    }
    format!("{{{}}}", keys.join(", "))
}

/// The record as one flow mapping in its keys' order, `by` last and `why` left out, `kern.describe`: the form the stage's errors quote.
pub fn describe(record: &KernRecord) -> String {
    let mut keys: Vec<String> = [
        ("stance", &record.stance),
        ("entry", &record.entry),
        ("bitmap", &record.bitmap),
    ]
    .into_iter()
    .filter_map(|(key, value)| value.as_ref().map(|value| format!("{key}: {value}")))
    .collect();
    keys.push(format!("right: {}", describe_follower(&record.right)));
    keys.push(format!("by: {}", record.by));
    format!("{{{}}}", keys.join(", "))
}

/// A break's value: `by`, 0 when no record matches, and the classes of the records that decide it, which a ligature's leading cell takes from its trailing component when `inherited`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Value {
    pub by: i64,
    pub deciders: Vec<usize>,
    pub inherited: bool,
}

/// What [`Records::resolve`] finds: each break's value by its position in the merged order, and the record errors in the order they are reported.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Resolved {
    pub values: Vec<Value>,
    pub issues: Vec<(String, String)>,
}

/// Every kern record of a request, read against its spec, as the module docstring says.
pub struct Records<'a> {
    index: &'a SpecIndex,
    payload: &'a KernPayload,
    /// Every record in `kern._all_records` order.
    all: Vec<&'a KernRecord>,
    /// Each position's class.
    class_of: Vec<usize>,
    /// Each class's first position, where it is reported unmatched; the classes are numbered in that order.
    first: Vec<usize>,
    /// Each class's last position, which it sorts among a break's candidates by.
    last: Vec<usize>,
    /// Each class's matcher.
    matching: Vec<Matching<'a>>,
    /// The positions of each rune's block, by rune.
    runes: HashMap<&'a str, Range<usize>>,
    /// The positions of each kern glyph's own block, by glyph.
    glyphs: HashMap<&'a str, Range<usize>>,
    /// The positions of each group that holds a kern glyph, from the narrowest group out.
    tiers: HashMap<&'a str, Vec<Range<usize>>>,
    /// The runes the spec models.
    modeled: HashSet<&'a str>,
}

impl<'a> Records<'a> {
    /// The records of `payload`, their classes resolved over `index`.
    pub fn new(index: &'a SpecIndex, payload: &'a KernPayload) -> Self {
        let mut all: Vec<&'a KernRecord> = Vec::new();
        let range = |all: &mut Vec<&'a KernRecord>, records: &'a [KernRecord]| {
            let start = all.len();
            all.extend(records);
            start..all.len()
        };
        let mut runes = HashMap::default();
        for (name, block) in &payload.runes {
            runes.insert(name.as_str(), range(&mut all, &block.records));
        }
        let mut glyphs = HashMap::default();
        for (name, glyph) in &payload.kern_glyphs {
            glyphs.insert(name.as_str(), range(&mut all, &glyph.kern.records));
        }
        let mut groups: Vec<(usize, &'a [String], Range<usize>)> = Vec::new();
        for (_, group) in &payload.kern_groups {
            groups.push((
                group.glyphs.len(),
                &group.glyphs,
                range(&mut all, &group.kern.records),
            ));
        }
        groups.sort_by_key(|(members, _, _)| *members);
        let mut tiers: HashMap<&'a str, Vec<Range<usize>>> = HashMap::default();
        for (_, members, positions) in groups {
            for glyph in members {
                tiers
                    .entry(glyph.as_str())
                    .or_default()
                    .push(positions.clone());
            }
        }
        let mut class_by_value: HashMap<&'a KernRecord, usize> = HashMap::default();
        let mut class_of = Vec::with_capacity(all.len());
        let mut first = Vec::new();
        let mut last = Vec::new();
        for (position, record) in all.iter().enumerate() {
            let class = *class_by_value.entry(record).or_insert_with(|| {
                first.push(position);
                last.push(position);
                first.len() - 1
            });
            last[class] = position;
            class_of.push(class);
        }
        let modeled = index
            .runes()
            .iter()
            .map(|(name, _)| index.resolve(*name))
            .collect();
        let mut records = Self {
            index,
            payload,
            all,
            class_of,
            first,
            last,
            matching: Vec::new(),
            runes,
            glyphs,
            tiers,
            modeled,
        };
        records.matching = records
            .first
            .iter()
            .map(|position| {
                let record = records.all[*position];
                Matching {
                    record,
                    right: records.atom(record, &record.right),
                    except: record
                        .right
                        .except
                        .iter()
                        .map(|atom| records.atom(record, atom))
                        .collect(),
                }
            })
            .collect();
        records
    }

    fn atom(&self, record: &KernRecord, follower: &'a KernFollower) -> Atom<'a> {
        Atom {
            glyph: &follower.glyph,
            family: &follower.family,
            members: follower
                .klass
                .as_deref()
                .map(|klass| self.members(record, klass)),
            stance: follower.stance.as_deref(),
            exit: follower.exit.as_deref(),
            bitmap: follower.bitmap.as_deref(),
        }
    }

    /// The runes a class holds for `record`: the registry's predicate class of that name, or, when the registry has none, the group of that name the record's rune declares, or none.
    fn members(&self, record: &KernRecord, klass: &str) -> HashSet<&'a str> {
        let index = self.index;
        let Some(class) = index.sym_of(klass) else {
            return HashSet::default();
        };
        let members = match index.predicate_class(class) {
            Some(members) => Some(members),
            None => index
                .sym_of(&record.rune)
                .and_then(|owner| index.rune_group(owner, class)),
        };
        members
            .map(|members| {
                members
                    .iter()
                    .map(|member| index.resolve(*member))
                    .collect()
            })
            .unwrap_or_default()
    }

    /// How many records the request holds, which the answer's record positions count through.
    pub fn len(&self) -> usize {
        self.all.len()
    }

    pub fn is_empty(&self) -> bool {
        self.all.is_empty()
    }

    /// How many classes of value-equal records there are.
    pub fn classes(&self) -> usize {
        self.first.len()
    }

    /// The record of a class.
    pub fn record(&self, class: usize) -> &'a KernRecord {
        self.matching[class].record
    }

    /// The position the answer names a class by: its first, which holds a record equal to every other of the class.
    pub fn position(&self, class: usize) -> usize {
        self.first[class]
    }

    /// A decider's text, `str(kern.Decider)`: its record's provenance, then [`INHERITED_MARK`] when a ligature inherits it.
    pub fn decider_text(&self, class: usize, inherited: bool) -> String {
        let mut text = provenance_text(self.record(class));
        if inherited {
            text.push_str(INHERITED_MARK);
        }
        text
    }

    /// The positions of the own records of the breaks `cell` leads: its rune's block, or a kern glyph's own; `None` for a cell of a rune the spec does not model.
    fn block_of(&self, cell: &CellView<'_>) -> Option<Range<usize>> {
        if cell.glyph() {
            self.glyphs.get(cell.rune).cloned()
        } else {
            self.runes.get(cell.rune).cloned()
        }
    }

    /// The positions of the records a cell of `rune` in `stance` takes from its trailing component: none when the rune is not a ligature or the stance is not in its block's `inherits`.
    fn inherited(&self, rune: &str, stance: &str) -> Vec<usize> {
        let Some((_, block)) = self.payload.runes.iter().find(|(name, _)| name == rune) else {
            return Vec::new();
        };
        let Some((_, source)) = block.inherits.iter().find(|(name, _)| name == stance) else {
            return Vec::new();
        };
        let component = self
            .index
            .sym_of(rune)
            .and_then(|name| self.index.rune(name))
            .and_then(|rune| rune.sequence.as_ref())
            .and_then(|sequence| sequence.last())
            .map(|last| self.index.resolve(*last));
        let Some(positions) = component.and_then(|component| self.runes.get(component)) else {
            return Vec::new();
        };
        positions
            .clone()
            .filter(|position| inheritable(self.all[*position], source))
            .collect()
    }

    /// Every ligature stance that inherits `record`, as `rune.stance`: the runes in spec order whose trailing component's block holds it, each stance in its block's `inherits` order.
    fn inheritors(&self, record: &KernRecord) -> Vec<String> {
        let mut found = Vec::new();
        for (name, block) in &self.payload.runes {
            let trails = self
                .index
                .sym_of(name)
                .and_then(|name| self.index.rune(name))
                .and_then(|rune| rune.sequence.as_ref())
                .and_then(|sequence| sequence.last())
                .is_some_and(|last| self.index.resolve(*last) == record.rune);
            if !trails {
                continue;
            }
            for (stance, source) in &block.inherits {
                if inheritable(record, source) {
                    found.push(format!("{name}.{stance}"));
                }
            }
        }
        found
    }

    /// Whether some rune or kern glyph the spec has is one the class's `right` can name: the glyphs a `glyph` entry names, or its families or every rune, held to its class's members.
    fn names_something(&self, class: usize) -> bool {
        let matching = &self.matching[class];
        let right = &matching.record.right;
        if !right.glyph.is_empty() {
            return right.glyph.iter().any(|name| {
                self.modeled.contains(name.as_str()) || self.glyphs.contains_key(name.as_str())
            });
        }
        let held = |name: &str| {
            matching
                .right
                .members
                .as_ref()
                .is_none_or(|members| members.contains(name))
        };
        if right.family.is_empty() {
            self.modeled.iter().any(|name| held(name))
        } else {
            right.family.iter().any(|name| {
                held(name)
                    && (self.modeled.contains(name.as_str())
                        || self.glyphs.contains_key(name.as_str()))
            })
        }
    }

    /// Whether `narrow`'s match set lies strictly inside `broad`'s by the two records' keys alone, as the module docstring's **Matching and precedence.** says: their own-side keys nest, and over a following cell for each combination of the values their `right` and `except` entries name (each family their entries list or their classes hold, each stance, exit state and bound drawing, with [`UNNAMED`], no exit and no bound drawing for what they leave unnamed, and each kern glyph they name beside an unnamed one), every cell `narrow`'s `right` fits, `broad`'s does, and the two differ in some cell or in their own-side keys.
    pub fn keys_inside(&self, narrow: usize, broad: usize) -> bool {
        let (inner, outer) = (&self.matching[narrow], &self.matching[broad]);
        if !own_keys_inside(inner.record, outer.record) {
            return false;
        }
        let mut families: HashSet<&str> = HashSet::from_iter([UNNAMED]);
        let mut stances: HashSet<&str> = HashSet::from_iter([UNNAMED]);
        let mut exits: HashSet<&str> = HashSet::from_iter([NONE_STATE, UNNAMED]);
        let mut bitmaps: HashSet<Option<&str>> = HashSet::from_iter([None, Some(UNNAMED)]);
        let mut glyphs: HashSet<&str> = HashSet::from_iter([UNNAMED]);
        for matching in [inner, outer] {
            for atom in std::iter::once(&matching.right).chain(&matching.except) {
                families.extend(atom.family.iter().map(String::as_str));
                if let Some(members) = &atom.members {
                    families.extend(members.iter().copied());
                }
                stances.extend(atom.stance);
                exits.extend(atom.exit);
                if let Some(bitmap) = atom.bitmap {
                    bitmaps.insert(Some(bitmap));
                }
                glyphs.extend(atom.glyph.iter().map(String::as_str));
            }
        }
        let mut differ = false;
        let mut check = |cell: Follower<'_>| {
            let (fits_inner, fits_outer) = (inner.right_fits(cell), outer.right_fits(cell));
            differ |= fits_outer && !fits_inner;
            !fits_inner || fits_outer
        };
        for glyph in &glyphs {
            let cell = Follower {
                rune: glyph,
                glyph: true,
                stance: KERN_GLYPH_STANCE,
                exit: NONE_STATE,
                bound: None,
            };
            if !check(cell) {
                return false;
            }
        }
        for family in &families {
            for stance in &stances {
                for exit in &exits {
                    for bitmap in &bitmaps {
                        let cell = Follower {
                            rune: family,
                            glyph: *stance == KERN_GLYPH_STANCE,
                            stance,
                            exit,
                            bound: *bitmap,
                        };
                        if !check(cell) {
                            return false;
                        }
                    }
                }
            }
        }
        differ || !own_keys_inside(outer.record, inner.record)
    }

    /// Matches every record against every break and resolves each break's value by the precedence the module docstring gives. `ordered` holds the breaks' positions in `breaks` in label order, which the matching walks and the errors are found in. Fails when every candidate of a break outranks another, which a precedence that never orders two records both ways round and has no cycle cannot do.
    pub fn resolve(
        &self,
        cells: &KernCells<'_>,
        breaks: &BreakList<'_>,
        ordered: &[usize],
    ) -> Result<Resolved, String> {
        let narrowed = self.payload.narrowed;
        let mut matches: Vec<Vec<usize>> = vec![Vec::new(); self.classes()];
        let mut first_tier: Vec<Option<(Vec<usize>, bool)>> = vec![None; ordered.len()];
        let mut taken: HashMap<(&str, &str), Vec<usize>> = HashMap::default();
        for (rank, position) in ordered.iter().enumerate() {
            let (left, right) = breaks.pairs[*position];
            let leader = cells.get(left);
            let Some(block) = self.block_of(leader) else {
                continue;
            };
            let follower = Follower::of(cells.get(right));
            let fitting = |positions: &mut dyn Iterator<Item = usize>| -> Vec<usize> {
                positions
                    .map(|position| self.class_of[position])
                    .filter(|class| self.matching[*class].right_fits(follower))
                    .collect()
            };
            let own: Vec<usize> = block
                .filter(|position| own_fits(self.all[*position], leader))
                .map(|position| self.class_of[position])
                .filter(|class| self.matching[*class].right_fits(follower))
                .collect();
            let mut found: Vec<(Vec<usize>, bool)> = vec![(own, false)];
            if leader.glyph() {
                for tier in self.tiers.get(leader.rune).into_iter().flatten() {
                    found.push((fitting(&mut tier.clone()), false));
                }
            } else {
                let inherited = taken
                    .entry((leader.rune, leader.stance))
                    .or_insert_with(|| self.inherited(leader.rune, leader.stance));
                found.push((fitting(&mut inherited.iter().copied()), true));
            }
            for (classes, _) in &found {
                for class in classes {
                    if matches[*class].last() != Some(&rank) {
                        matches[*class].push(rank);
                    }
                }
            }
            first_tier[rank] = found.into_iter().find(|(classes, _)| !classes.is_empty());
        }

        let mut precedence = Precedence {
            records: self,
            matches: &matches,
            inside: HashMap::default(),
            keyed: HashMap::default(),
        };
        let mut values = vec![Value::default(); breaks.pairs.len()];
        let mut checked: HashSet<(usize, usize)> = HashSet::default();
        let mut issues: Vec<(String, String)> = Vec::new();
        let mut minimal_of: HashMap<Vec<usize>, Vec<usize>> = HashMap::default();
        for (rank, position) in ordered.iter().enumerate() {
            let Some((candidates, from_component)) = &first_tier[rank] else {
                continue;
            };
            let mut key = candidates.clone();
            key.sort_by_key(|class| self.last[*class]);
            if !narrowed {
                for (at, first) in key.iter().enumerate() {
                    for second in &key[at + 1..] {
                        let (first, second) = (*first, *second);
                        if !checked.insert((first, second)) {
                            continue;
                        }
                        if self.record(first).by == self.record(second).by
                            || precedence.lies_inside(first, second)
                            || precedence.lies_inside(second, first)
                        {
                            continue;
                        }
                        let how = if matches[first] == matches[second] {
                            "they match exactly the same breaks"
                        } else {
                            "neither one's breaks lie inside the other's"
                        };
                        let (one, other) = (self.record(first), self.record(second));
                        issues.push((
                            INCOMPARABLE.to_owned(),
                            format!(
                                "{} {} and {} {} both match {}{} with different values, and {how}; narrow one so its breaks lie inside the other's, give both the same value, or remove one",
                                provenance_text(one),
                                describe(one),
                                provenance_text(other),
                                describe(other),
                                breaks.text(cells, *position),
                                if *from_component {
                                    " through ligature inheritance"
                                } else {
                                    ""
                                }
                            ),
                        ));
                    }
                }
            }
            let minimal = match minimal_of.get(&key) {
                Some(minimal) => minimal.clone(),
                None => {
                    let mut unranked = Vec::with_capacity(key.len());
                    for record in &key {
                        let mut outranked = false;
                        for other in &key {
                            if precedence.outranks(*other, *record) {
                                outranked = true;
                                break;
                            }
                        }
                        if !outranked {
                            unranked.push(*record);
                        }
                    }
                    let Some(head) = unranked.first() else {
                        return Err(format!(
                            "every record matching {} outranks another, so none decides it",
                            breaks.text(cells, *position)
                        ));
                    };
                    let by = self.record(*head).by;
                    let minimal: Vec<usize> = unranked
                        .into_iter()
                        .filter(|class| self.record(*class).by == by)
                        .collect();
                    minimal_of.insert(key, minimal.clone());
                    minimal
                }
            };
            values[*position] = Value {
                by: self.record(minimal[0]).by,
                deciders: minimal,
                inherited: *from_component,
            };
        }

        for (class, found) in matches.iter().enumerate() {
            if narrowed || !found.is_empty() || !self.names_something(class) {
                continue;
            }
            let record = self.record(class);
            let through = self.inheritors(record);
            let reach = if through.is_empty() {
                String::new()
            } else {
                format!(
                    ", nor through the ligature stances that inherit it ({})",
                    through.join(", ")
                )
            };
            issues.push((
                UNMATCHED.to_owned(),
                format!(
                    "{} {} matches no break in any configuration{reach}: every pair it names joins, or the two never meet; remove it or correct what it names",
                    provenance_text(record),
                    describe(record)
                ),
            ));
        }
        Ok(Resolved { values, issues })
    }
}

/// The two precedence tests over the match sets, each remembered once asked.
struct Precedence<'r, 'a> {
    records: &'r Records<'a>,
    /// Each class's match set, the ranks of its breaks in label order, ascending.
    matches: &'r [Vec<usize>],
    inside: HashMap<(usize, usize), bool>,
    keyed: HashMap<(usize, usize), bool>,
}

impl Precedence<'_, '_> {
    /// Whether `narrow`'s match set lies strictly inside `broad`'s.
    fn lies_inside(&mut self, narrow: usize, broad: usize) -> bool {
        let matches = self.matches;
        *self.inside.entry((narrow, broad)).or_insert_with(|| {
            let (inner, outer) = (&matches[narrow], &matches[broad]);
            inner.len() < outer.len() && inner.iter().all(|rank| outer.binary_search(rank).is_ok())
        })
    }

    /// Whether `narrow` takes precedence over `broad`: its breaks lie inside `broad`'s, or, on a narrowed spec, its keys put its match set inside `broad`'s.
    fn outranks(&mut self, narrow: usize, broad: usize) -> bool {
        if !self.records.payload.narrowed {
            return self.lies_inside(narrow, broad);
        }
        if let Some(known) = self.keyed.get(&(narrow, broad)) {
            return *known;
        }
        let outranks = self.lies_inside(narrow, broad) || self.records.keys_inside(narrow, broad);
        self.keyed.insert((narrow, broad), outranks);
        outranks
    }
}

/// Kern records and payloads written as `kernel_io` writes them, for this module's tests, [`crate::kern_pairs`]' and the CLI tests.
#[cfg(any(test, feature = "fixtures"))]
#[doc(hidden)]
pub mod fixtures {
    /// A record of `rune`'s block with `right` given as JSON overrides of an empty follower and the own-side keys and provenance given, `null` where absent.
    pub fn record(rune: &str, right: &str, by: i64, own: &str, provenance: Option<&str>) -> String {
        let provenance = provenance.map_or_else(
            || "null".to_owned(),
            |path| format!(r#"["glyph_data/runes/{rune}.yaml","{path}"]"#),
        );
        format!(
            r#"{{"rune":"{rune}","right":{},"by":{by},{own},"why":null,"provenance":{provenance}}}"#,
            follower(right)
        )
    }

    /// An empty follower with the given fields set, each written as JSON (`"family":["qsTea"]`).
    pub fn follower(set: &str) -> String {
        let mut fields = [
            ("family", "[]".to_owned()),
            ("klass", "null".to_owned()),
            ("stance", "null".to_owned()),
            ("exit", "null".to_owned()),
            ("bitmap", "null".to_owned()),
            ("except_", "[]".to_owned()),
            ("glyph", "[]".to_owned()),
        ];
        let value: serde_json::Value =
            serde_json::from_str(&format!("{{{set}}}")).expect("the follower's fields are JSON");
        for (key, given) in value.as_object().expect("an object") {
            let slot = fields
                .iter_mut()
                .find(|(name, _)| name == key)
                .expect("a follower field");
            slot.1 = given.to_string();
        }
        let written: Vec<String> = fields
            .iter()
            .map(|(name, value)| format!("\"{name}\":{value}"))
            .collect();
        format!("{{{}}}", written.join(","))
    }

    /// No own-side key.
    pub const BARE: &str = r#""stance":null,"entry":null,"bitmap":null"#;

    /// The kern spec's three runes with the given blocks (the records of each, JSON), the kern glyphs given with their own records, and the groups given as `(name, members, records)`.
    pub fn payload(
        narrowed: bool,
        blocks: &[(&str, &[String], &str)],
        glyphs: &[(&str, &[String])],
        groups: &[(&str, &[&str], &[String])],
    ) -> String {
        let runes: Vec<String> = blocks
            .iter()
            .map(|(rune, records, inherits)| {
                format!(
                    r#""{rune}":{{"records":[{}],"inherits":{inherits}}}"#,
                    records.join(",")
                )
            })
            .collect();
        let marks: Vec<String> = glyphs
            .iter()
            .map(|(name, records)| {
                format!(
                    r#""{name}":{{"name":"{name}","record":{},"kern":{{"records":[{}],"inherits":{{}}}}}}"#,
                    crate::kern_input::fixtures::record(name),
                    records.join(",")
                )
            })
            .collect();
        let sets: Vec<String> = groups
            .iter()
            .map(|(name, members, records)| {
                let quoted: Vec<String> = members.iter().map(|member| format!("\"{member}\"")).collect();
                format!(
                    r#""{name}":{{"name":"{name}","glyphs":[{}],"kern":{{"records":[{}],"inherits":{{}}}}}}"#,
                    quoted.join(","),
                    records.join(",")
                )
            })
            .collect();
        format!(
            r#"{{"narrowed":{narrowed},"runes":{{{}}},"kern_glyphs":{{{}}},"kern_groups":{{{}}}}}"#,
            runes.join(","),
            marks.join(","),
            sets.join(",")
        )
    }
}

#[cfg(test)]
mod tests {
    use super::fixtures::{BARE, payload, record};
    use super::*;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_input::fixtures::{cell, request};
    use crate::kern_input::{KernRequest, parse_request};
    use crate::kern_pairs::BreakList;

    /// The minted cells of every test: ·It (0), ·It entered at the baseline (1), ·No looped (2) and flipped (3), and ·Tea full (4), half (5) and half bound to the `padded-left-1` copy exiting at the x-height (6).
    pub(crate) fn minted() -> Vec<String> {
        vec![
            cell("qsIt", "sole", None, None, "qsIt.sole"),
            cell("qsIt", "sole", Some("baseline"), None, "qsIt.sole.en-y0"),
            cell("qsNo", "loop", None, None, "qsNo.loop"),
            cell("qsNo", "flipped", None, None, "qsNo.flipped"),
            cell("qsTea", "full", None, None, "qsTea.full"),
            cell("qsTea", "half", None, None, "qsTea.half"),
            r##"{"cell":["qsTea","half",null,"x-height",["ex-bind-padded-left-1"]],"record":{"name":"qsTea.half.ex-y5.ex-bind-padded-left-1","bitmap":["#"],"y_offset":0,"entry":null,"exit":null,"entry_curs_only":null,"advance_width":null,"exit_ink_y":null,"convention_exempt":[],"safety_checks":[],"provenance":""}}"##.to_owned(),
        ]
    }

    pub(crate) const IT: usize = 0;
    pub(crate) const IT_EN: usize = 1;
    pub(crate) const NO_LOOP: usize = 2;
    pub(crate) const NO_FLIPPED: usize = 3;
    pub(crate) const TEA_FULL: usize = 4;
    pub(crate) const TEA_HALF: usize = 5;
    pub(crate) const TEA_PADDED: usize = 6;

    pub(crate) struct World {
        pub(crate) index: SpecIndex,
        pub(crate) request: KernRequest,
    }

    impl World {
        pub(crate) fn new(dump: &str, payload: &str) -> Self {
            let index = spec_fixtures::index_of(dump);
            let text = request(payload, &minted(), &[], &[], &[]);
            Self {
                index,
                request: parse_request(&text).expect("the test's request parses"),
            }
        }

        /// The kern spec with ·It, ·No and ·Tea's blocks as given, no inheritance.
        pub(crate) fn of(narrowed: bool, it: &[String], no: &[String]) -> Self {
            Self::new(
                &spec_fixtures::kern_dump(true),
                &payload(
                    narrowed,
                    &[("qsIt", it, "{}"), ("qsNo", no, "{}"), ("qsTea", &[], "{}")],
                    &[],
                    &[],
                ),
            )
        }

        pub(crate) fn cells(&self) -> KernCells<'_> {
            KernCells::new(&self.index, &self.request).expect("the cells read")
        }

        pub(crate) fn records(&self) -> Records<'_> {
            Records::new(&self.index, &self.request.kern)
        }

        /// Resolves the breaks `pairs`, each in `default`, in the order given.
        pub(crate) fn resolve(&self, pairs: &[Pair]) -> Resolved {
            let cells = self.cells();
            let configs = ["default".to_owned()];
            let reach: Vec<&[usize]> = pairs.iter().map(|_| &[0usize][..]).collect();
            let breaks = BreakList::of(pairs.to_vec(), reach, &configs);
            let ordered: Vec<usize> = (0..pairs.len()).collect();
            self.records()
                .resolve(&cells, &breaks, &ordered)
                .expect("a record decides every break")
        }
    }

    use crate::kern_breaks::Pair;

    fn bys(resolved: &Resolved) -> Vec<i64> {
        resolved.values.iter().map(|value| value.by).collect()
    }

    /// `describe` writes the own-side keys, then `right` with its keys in order, single-item lists bare, `except` entries nested, and `by` last; `why` is left out, and a missing provenance prints `None`.
    #[test]
    fn a_record_is_described_in_its_keys_order() {
        let text = record(
            "qsNo",
            r#""family":["qsTea"],"stance":"half","except_":[{"family":["qsIt","qsTea"],"klass":"shorts","stance":null,"exit":"none","bitmap":null,"except_":[],"glyph":[]}]"#,
            -2,
            r#""stance":"flipped","entry":"baseline","bitmap":"low""#,
            None,
        );
        let world = World::of(false, &[], &[text]);
        let parsed = world.request.kern.runes[1].1.records[0].clone();
        assert_eq!(
            describe(&parsed),
            "{stance: flipped, entry: baseline, bitmap: low, right: {family: qsTea, stance: half, except: [{family: [qsIt, qsTea], class: shorts, exit: none}]}, by: -2}"
        );
        assert_eq!(provenance_text(&parsed), "None");
        let glyph = KernRecord {
            right: KernFollower {
                glyph: vec!["period".to_owned(), "comma".to_owned()],
                ..parsed.right.clone()
            },
            ..parsed
        };
        assert!(describe(&glyph).contains("right: {glyph: [period, comma], family: qsTea"));
    }

    /// A record matches on every key the grammar has: the follower's family, class, stance, exit state and bound drawing, an `except` entry carving followers out, and the leader's stance, entry state and bound drawing; a `glyph` entry fits kern glyphs alone and no other entry fits one.
    #[test]
    fn a_record_matches_on_every_key_it_sets() {
        let world = World::of(false, &[], &[]);
        let cells = world.cells();
        let records = world.records();
        let follower = |set: &str| {
            let text = record("qsIt", set, -1, BARE, None);
            let world = World::of(false, &[text], &[]);
            let records = world.records();
            let matching = &records.matching[0];
            [IT, NO_LOOP, NO_FLIPPED, TEA_FULL, TEA_HALF, TEA_PADDED]
                .into_iter()
                .filter(|cell| matching.right_fits(Follower::of(cells.get(*cell))))
                .collect::<Vec<usize>>()
        };
        assert!(records.is_empty());
        assert_eq!(
            follower(r#""family":["qsTea"]"#),
            [TEA_FULL, TEA_HALF, TEA_PADDED]
        );
        assert_eq!(
            follower(r#""klass":"shorts""#),
            [IT],
            "the registry's class"
        );
        assert_eq!(follower(r#""klass":"nowhere""#), Vec::<usize>::new());
        assert_eq!(follower(r#""stance":"half""#), [TEA_HALF, TEA_PADDED]);
        assert_eq!(follower(r#""exit":"x-height""#), [TEA_PADDED]);
        assert_eq!(
            follower(r#""exit":"none""#),
            [IT, NO_LOOP, NO_FLIPPED, TEA_FULL, TEA_HALF]
        );
        assert_eq!(follower(r#""bitmap":"padded-left-1""#), [TEA_PADDED]);
        assert_eq!(
            follower(
                r#""family":["qsTea"],"except_":[{"family":[],"klass":null,"stance":"half","exit":null,"bitmap":null,"except_":[],"glyph":[]}]"#
            ),
            [TEA_FULL]
        );
        assert_eq!(follower(r#""glyph":["period"]"#), Vec::<usize>::new());
        let glyph = Follower {
            rune: "period",
            glyph: true,
            stance: KERN_GLYPH_STANCE,
            exit: NONE_STATE,
            bound: None,
        };
        let text = record("qsIt", r#""glyph":["period"]"#, -1, BARE, None);
        let marked = World::of(false, &[text, record("qsIt", "", -1, BARE, None)], &[]);
        let marked = marked.records();
        assert!(marked.matching[0].right_fits(glyph) && !marked.matching[1].right_fits(glyph));
        let leaders = |own: &str| {
            let text = record("qsIt", "", -1, own, None);
            let world = World::of(false, &[text], &[]);
            let records = world.records();
            [IT, IT_EN, NO_FLIPPED, TEA_PADDED]
                .into_iter()
                .filter(|cell| own_fits(records.record(0), cells.get(*cell)))
                .collect::<Vec<usize>>()
        };
        assert_eq!(
            leaders(r#""stance":"flipped","entry":null,"bitmap":null"#),
            [NO_FLIPPED]
        );
        assert_eq!(
            leaders(r#""stance":null,"entry":"baseline","bitmap":null"#),
            [IT_EN]
        );
        assert_eq!(
            leaders(r#""stance":null,"entry":"none","bitmap":null"#),
            [IT, NO_FLIPPED, TEA_PADDED]
        );
        assert_eq!(
            leaders(r#""stance":null,"entry":null,"bitmap":"padded-left-1""#),
            [TEA_PADDED]
        );
    }

    /// The narrower record decides and values never add, a zero cancels the broader record, and a break no record matches is 0 with no decider.
    #[test]
    fn the_narrower_record_decides() {
        let world = World::of(
            false,
            &[],
            &[
                record("qsNo", r#""family":["qsTea"]"#, -2, BARE, Some("kern[0]")),
                record(
                    "qsNo",
                    r#""family":["qsTea"]"#,
                    0,
                    r#""stance":"flipped","entry":null,"bitmap":null"#,
                    Some("kern[1]"),
                ),
                record(
                    "qsNo",
                    r#""family":["qsTea"],"stance":"half""#,
                    -1,
                    r#""stance":"flipped","entry":null,"bitmap":null"#,
                    Some("kern[2]"),
                ),
            ],
        );
        let resolved = world.resolve(&[
            (NO_LOOP, TEA_FULL),
            (NO_FLIPPED, TEA_FULL),
            (NO_FLIPPED, TEA_HALF),
            (IT, TEA_FULL),
        ]);
        assert!(resolved.issues.is_empty(), "{:?}", resolved.issues);
        assert_eq!(bys(&resolved), [-2, 0, -1, 0]);
        assert_eq!(resolved.values[1].deciders, [1]);
        assert_eq!(resolved.values[3], Value::default());
    }

    /// Two records that match one break with different values and do not nest are `E-KERN-INCOMPARABLE`, named with their provenance, their description and the break with its configurations; with equal match sets the message says so; two that agree never conflict and both decide.
    #[test]
    fn records_that_disagree_and_do_not_nest_are_incomparable() {
        let world = World::of(
            false,
            &[],
            &[
                record(
                    "qsNo",
                    r#""family":["qsTea","qsIt"]"#,
                    -1,
                    r#""stance":"flipped","entry":null,"bitmap":null"#,
                    Some("kern[0]"),
                ),
                record("qsNo", r#""family":["qsTea"]"#, -2, BARE, Some("kern[1]")),
            ],
        );
        let resolved = world.resolve(&[
            (NO_LOOP, TEA_FULL),
            (NO_FLIPPED, TEA_FULL),
            (NO_FLIPPED, IT),
        ]);
        assert_eq!(
            resolved.issues,
            [(
                INCOMPARABLE.to_owned(),
                "glyph_data/runes/qsNo.yaml:kern[0] {stance: flipped, right: {family: [qsTea, qsIt]}, by: -1} and glyph_data/runes/qsNo.yaml:kern[1] {right: {family: qsTea}, by: -2} both match qsNo.flipped | qsTea.full (default) with different values, and neither one's breaks lie inside the other's; narrow one so its breaks lie inside the other's, give both the same value, or remove one".to_owned()
            )]
        );
        let same = World::of(
            false,
            &[
                record("qsIt", r#""family":["qsTea"]"#, -1, BARE, None),
                record("qsIt", r#""family":["qsTea","qsNo"]"#, -2, BARE, None),
            ],
            &[],
        );
        let issues = same.resolve(&[(IT, TEA_FULL)]).issues;
        assert_eq!(issues.len(), 1, "{issues:?}");
        assert!(
            issues[0].1.starts_with("None {right: {family: qsTea}, by: -1} and None {right: {family: [qsTea, qsNo]}, by: -2} both match qsIt.sole | qsTea.full (default)")
                && issues[0].1.contains("they match exactly the same breaks"),
            "{issues:?}"
        );
        let agreeing = World::of(
            false,
            &[],
            &[
                record(
                    "qsNo",
                    r#""family":["qsTea","qsIt"]"#,
                    -1,
                    r#""stance":"flipped","entry":null,"bitmap":null"#,
                    Some("kern[0]"),
                ),
                record("qsNo", r#""family":["qsTea"]"#, -1, BARE, Some("kern[1]")),
            ],
        );
        let resolved = agreeing.resolve(&[
            (NO_LOOP, TEA_FULL),
            (NO_FLIPPED, TEA_FULL),
            (NO_FLIPPED, IT),
        ]);
        assert!(resolved.issues.is_empty());
        assert_eq!(resolved.values[1].deciders, [0, 1]);
    }

    /// A record that matches no break is `E-KERN-UNMATCHED` in record order after every incomparable pair, unless nothing the spec has is a rune or glyph it can name; a narrowed spec reports neither error.
    #[test]
    fn a_record_that_matches_no_break_is_unmatched() {
        let records = [
            record("qsIt", r#""family":["qsTea"]"#, -1, BARE, Some("kern[0]")),
            record("qsIt", r#""family":["qsDay"]"#, -1, BARE, Some("kern[1]")),
            record("qsIt", r#""family":["qsNo"]"#, -1, BARE, Some("kern[2]")),
            record("qsIt", r#""glyph":["comma"]"#, -1, BARE, Some("kern[3]")),
        ];
        let world = World::of(false, &records, &[]);
        let issues = world.resolve(&[(IT, NO_LOOP)]).issues;
        assert_eq!(
            issues,
            [(
                UNMATCHED.to_owned(),
                "glyph_data/runes/qsIt.yaml:kern[0] {right: {family: qsTea}, by: -1} matches no break in any configuration: every pair it names joins, or the two never meet; remove it or correct what it names".to_owned()
            )]
        );
        let narrowed = World::of(true, &records, &[]);
        assert!(narrowed.resolve(&[(IT, NO_LOOP)]).issues.is_empty());
    }

    /// A ligature stance in its block's `inherits` takes the trailing component's records that name its mapped stance or none and set neither `entry` nor `bitmap`, matched on `right` alone and only where no own record matches; an unmatched component record names the stances that inherit it.
    #[test]
    fn a_ligature_inherits_its_trailing_components_records_below_its_own() {
        let dump = spec_fixtures::dump(
            &spec_fixtures::map(&[
                (
                    "qsIt",
                    &spec_fixtures::rune(
                        "qsIt",
                        &[
                            ("codepoint", "58992"),
                            (
                                "stances",
                                &spec_fixtures::map(&[(
                                    "sole",
                                    &spec_fixtures::stance("sole", &[]),
                                )]),
                            ),
                        ],
                    ),
                ),
                (
                    "qsNo",
                    &spec_fixtures::rune(
                        "qsNo",
                        &[
                            ("codepoint", "58982"),
                            (
                                "stances",
                                &spec_fixtures::map(&[
                                    ("loop", &spec_fixtures::stance("loop", &[])),
                                    ("flipped", &spec_fixtures::stance("flipped", &[])),
                                ]),
                            ),
                        ],
                    ),
                ),
                (
                    "qsTea",
                    &spec_fixtures::rune(
                        "qsTea",
                        &[
                            ("codepoint", "58962"),
                            (
                                "stances",
                                &spec_fixtures::map(&[(
                                    "full",
                                    &spec_fixtures::stance("full", &[]),
                                )]),
                            ),
                        ],
                    ),
                ),
                (
                    "qsIt_qsNo",
                    &spec_fixtures::rune(
                        "qsIt_qsNo",
                        &[
                            ("sequence", &spec_fixtures::names(&["qsIt", "qsNo"])),
                            (
                                "stances",
                                &spec_fixtures::map(&[(
                                    "joined",
                                    &spec_fixtures::stance("joined", &[]),
                                )]),
                            ),
                        ],
                    ),
                ),
            ]),
            &spec_fixtures::registry(&[(
                "heights",
                &spec_fixtures::map(&[("baseline", "0"), ("x-height", "5")]),
            )]),
        );
        let no = [
            record(
                "qsNo",
                r#""family":["qsTea"]"#,
                -1,
                r#""stance":"loop","entry":null,"bitmap":null"#,
                Some("kern[0]"),
            ),
            record("qsNo", r#""family":["qsNo"]"#, -3, BARE, Some("kern[1]")),
            record("qsNo", r#""family":["qsIt"]"#, -2, BARE, Some("kern[2]")),
            record(
                "qsNo",
                r#""family":["qsNo"]"#,
                -2,
                r#""stance":null,"entry":"baseline","bitmap":null"#,
                Some("kern[3]"),
            ),
        ];
        let own = [record(
            "qsIt_qsNo",
            r#""family":["qsIt"]"#,
            -5,
            BARE,
            Some("kern[0]"),
        )];
        let text = payload(
            false,
            &[
                ("qsIt", &[], "{}"),
                ("qsNo", &no, "{}"),
                ("qsTea", &[], "{}"),
                ("qsIt_qsNo", &own, r#"{"joined":"loop"}"#),
            ],
            &[],
            &[],
        );
        let index = spec_fixtures::index_of(&dump);
        let mut cells = minted();
        cells.push(cell("qsIt_qsNo", "joined", None, None, "qsIt_qsNo.joined"));
        let request = parse_request(&request(&text, &cells, &[], &[], &[])).expect("it parses");
        let kern_cells = KernCells::new(&index, &request).expect("the cells read");
        let records = Records::new(&index, &request.kern);
        let ligature = 7;
        let pairs = vec![(ligature, TEA_FULL), (ligature, IT)];
        let configs = ["default".to_owned()];
        let reach: Vec<&[usize]> = pairs.iter().map(|_| &[0usize][..]).collect();
        let breaks = BreakList::of(pairs, reach, &configs);
        let resolved = records
            .resolve(&kern_cells, &breaks, &[0, 1])
            .expect("decided");
        assert_eq!(
            resolved.values[0],
            Value {
                by: -1,
                deciders: vec![0],
                inherited: true
            }
        );
        assert_eq!(
            resolved.values[1],
            Value {
                by: -5,
                deciders: vec![4],
                inherited: false
            },
            "the own record outranks the inherited one"
        );
        assert_eq!(
            records.decider_text(0, true),
            "glyph_data/runes/qsNo.yaml:kern[0] (inherited)"
        );
        let unmatched: Vec<&str> = resolved
            .issues
            .iter()
            .map(|(_, message)| message.as_str())
            .collect();
        assert_eq!(unmatched.len(), 2, "{unmatched:?}");
        assert!(
            unmatched[0].starts_with("glyph_data/runes/qsNo.yaml:kern[1] ")
                && unmatched[0].contains(
                    ", nor through the ligature stances that inherit it (qsIt_qsNo.joined): "
                ),
            "{unmatched:?}"
        );
        assert!(
            unmatched[1].starts_with("glyph_data/runes/qsNo.yaml:kern[3] ")
                && unmatched[1].contains("configuration: every"),
            "an entry key is never inherited: {unmatched:?}"
        );
    }

    /// A kern glyph takes its own records first, then each group that holds it from the narrowest out, each tier consulted only where no earlier one matches; a group record matching under any member is matched.
    #[test]
    fn a_kern_glyph_takes_its_groups_below_its_own_records_narrowest_first() {
        let period = [record(
            "period",
            r#""family":["qsIt"]"#,
            -1,
            BARE,
            Some("period[0]"),
        )];
        let comma: [String; 0] = [];
        let narrow = [record(
            "dots",
            r#""family":["qsTea"]"#,
            -2,
            BARE,
            Some("dots[0]"),
        )];
        let broad = [
            record("marks", r#""family":["qsTea"]"#, -3, BARE, Some("marks[0]")),
            record("marks", r#""family":["qsNo"]"#, -4, BARE, Some("marks[1]")),
        ];
        let text = payload(
            false,
            &[
                ("qsIt", &[], "{}"),
                ("qsNo", &[], "{}"),
                ("qsTea", &[], "{}"),
            ],
            &[("period", &period), ("comma", &comma)],
            &[
                ("marks", &["period", "comma"], &broad),
                ("dots", &["period"], &narrow),
            ],
        );
        let world = World::new(&spec_fixtures::kern_dump(true), &text);
        let (period, comma) = (7, 8);
        let resolved = world.resolve(&[
            (period, IT),
            (period, TEA_FULL),
            (comma, TEA_FULL),
            (period, NO_LOOP),
            (comma, IT),
        ]);
        assert_eq!(bys(&resolved), [-1, -2, -3, -4, 0]);
        assert!(
            resolved.issues.is_empty(),
            "marks[0] matches under the comma: {:?}",
            resolved.issues
        );
    }

    /// On a narrowed spec a record outranks another whose keys hold its match set, even where its own breaks do not lie inside the other's, and two records whose keys do not nest leave the earlier one deciding with every other that gives its value.
    #[test]
    fn a_narrowed_spec_orders_records_by_their_keys() {
        let records = [
            record("qsNo", r#""family":["qsTea"]"#, -2, BARE, Some("kern[0]")),
            record(
                "qsNo",
                r#""family":["qsTea"]"#,
                -1,
                r#""stance":"flipped","entry":null,"bitmap":null"#,
                Some("kern[1]"),
            ),
            record(
                "qsNo",
                r#""family":["qsTea"],"stance":"full""#,
                -3,
                BARE,
                Some("kern[2]"),
            ),
        ];
        let world = World::of(true, &[], &records);
        let keyed = world.records();
        assert!(keyed.keys_inside(1, 0) && !keyed.keys_inside(0, 1));
        assert!(keyed.keys_inside(2, 0) && !keyed.keys_inside(1, 2) && !keyed.keys_inside(2, 1));
        let resolved = world.resolve(&[(NO_FLIPPED, TEA_FULL)]);
        assert!(resolved.issues.is_empty());
        assert_eq!(
            resolved.values[0],
            Value {
                by: -1,
                deciders: vec![1],
                inherited: false
            },
            "all three match the one break; kern[0] is outranked by both keys, and kern[1] and kern[2] do not nest, so kern[1], listed first, decides"
        );
        let whole = World::of(false, &[], &records);
        let codes: Vec<String> = whole
            .resolve(&[(NO_FLIPPED, TEA_FULL)])
            .issues
            .into_iter()
            .map(|(code, _)| code)
            .collect();
        assert_eq!(
            codes,
            [INCOMPARABLE, INCOMPARABLE, INCOMPARABLE],
            "the whole alphabet reports what the narrowed one cannot order"
        );
    }

    /// Two records equal in every field are one record, as the module docstring's **Records.** says: they share a match set, are reported unmatched once, sort at the later one's place, and both stay among a break's candidates.
    #[test]
    fn value_equal_records_are_one_record() {
        let twice = record("qsIt", r#""family":["qsTea"]"#, -1, BARE, None);
        let world = World::of(
            false,
            &[
                twice.clone(),
                record("qsIt", r#""family":["qsNo"]"#, -2, BARE, None),
                twice.clone(),
            ],
            &[],
        );
        let records = world.records();
        assert_eq!((records.len(), records.classes()), (3, 2));
        assert_eq!(records.class_of, [0, 1, 0]);
        assert_eq!((records.position(0), records.last[0]), (0, 2));
        let resolved = world.resolve(&[(IT, TEA_FULL)]);
        assert_eq!(
            resolved.values[0].deciders,
            [0, 0],
            "the block lists it twice"
        );
        let issues: Vec<&str> = resolved
            .issues
            .iter()
            .map(|(code, _)| code.as_str())
            .collect();
        assert_eq!(issues, [UNMATCHED], "the qsNo record alone");
        let unmatched = World::of(false, &[twice.clone(), twice], &[]);
        assert_eq!(unmatched.resolve(&[(IT, NO_LOOP)]).issues.len(), 1);
    }
}
