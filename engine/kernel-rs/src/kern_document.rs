//! The kern inventory's document, `kern-inventory.json`: [`inventory_document`] writes its bytes over the witnesses [`crate::kern_ladder`] finds, and the build crate (engine/build-rs/src/kern_inventory.rs) writes them to the file as they are, once `check_document` in engine/build-rs/src/kern_inventory/inventory_shape.rs, the authority on the document's shape, and the sweep crate (engine/sweep-rs/src/check_inventory.rs), which shapes every text with HarfBuzz, have passed them.
//!
//! **Positions.** [`place`] gives each glyph's pen position from the glyph records alone: a join puts the next glyph at the left glyph's exit anchor less the right glyph's entry anchor, a break at the left glyph's compiled advance ([`crate::kern_sides::advance`]), and a ZWNJ advances nothing. These are the offsets `defects._check_contact` places a pair at.
//!
//! **The document.** Its keys, in this order:
//!
//! - `format`, `stamp` (`tables`, `manual`), `ink_x` (the blank pixels left of a glyph's drawing, `geometry.INK_X_OFFSET`), and `configs`, which other entries name by index: the collection's configurations without the table [`crate::every_set::TOKEN`], which is none, and then each combination of the stylistic sets a text settles under ([`crate::kern_ladder::combinations`]), as `+` joins their names.
//! - `runes`: every rune in code-point order with each ligature after its lead ([`crate::kern_pairs::rune_order_key`]), the grid's order, each with its `name`, its `label` in letter-name notation ([`rune_label`]) and its `letters`, then the kern glyphs in the registry's order, each with `glyph` true, its glyph `name`, the character it is typed with as its `label` ([`glyph_label`]), and that character's code point as its `letters`.
//! - `glyphs`: every minted cell's glyph and the overlay's source cells: `name`, `rune` (an index), `rows` (the bitmap, top row first), `y` (the bottom row's glyph-space y) and `adv` (the compiled advance in pixels).
//! - `sides`: every side of every rune ([`crate::kern_sides::Side`]): its `facing`, `name`, `rune`, the own-side keys `stance`, `state` and `bitmap` that name it, `mixed`, and its `cells` as glyph indexes.
//! - `pairs`: the facing pairs in `kern.tsv` order: `lead` and `follow` (side indexes), `configs` (the configurations that reach the pair, and the combination of sets its witness text settles under when it settles under one; empty for a pair only combinations reach that has no witness text), `reach` (some of `word`, `zwnj` and `ss10`: a break mid-word, a break across a ZWNJ, the overlay), `members` (the count of member cell pairs), `member` (the member the witness shows, or the first one), `witness` and `at`, the text and the gap in it, both null for a pair with no witness text, and, for a pair with a `mixed` side, `drawings`: one member for each distinct pair of facing edges among its members ([`distinct_drawings`]), so the view can draw each and measure the closest ink over all of them.
//! - `joined`: the joined groups, the join rows of one stance of the leading rune and one of the following rune at one height ([`crate::kern_ladder::JoinedGroup`]), with the same `configs`, `members`, `member`, `witness` and `at`.
//! - `texts`: `cp` (the code points), `config`, `glyphs` (glyph indexes, the letters and the kern glyphs), `x` (each glyph's pen position in pixels), `gaps` (for each gap between two glyphs, the facing pair at a break and -1 at a join), `joins` (for each gap, the joined group at a join and null at a break), `zwnj` (the gaps that hold a ZWNJ), `manual`, and `notation` (letter-name notation with `data-expect`'s connectors, [`text_notation`]).
//! - `rune_pairs`: every rune pair with a facing pair or a joined group: `lead` and `follow` (rune indexes), `pairs`, `rep` (the representative facing pair, null with none), `rep_member` (the two glyphs the two letters settle to alone where they break, or else the representative's `member`; null with no representative), `joined`, and `manual` (the Manual texts in which the two runes meet).
//!
//! **Bytes.** The document is one line of compact JSON, the form `json.dumps(document, ensure_ascii=False, separators=(",", ":"))` writes, with the file's trailing newline: the top-level keys come in the order above and each entry's keys in the one order [`inventory_document`] writes them in, which its byte test pins, strings are written by [`crate::emit::escape_raw_into`], which leaves non-ASCII as itself, and every number is an integer.
//!
//! **Order.** The runes are the spec's sorted by [`crate::kern_pairs::rune_order_key`] and then name, followed by the kern glyphs in the registry's order. The glyphs are every cell the request holds (the minted cells, the realized ones and the kern glyphs, in that order) sorted by glyph name, ties keeping that order. The sides are listed in the order the resolution's leading and then following mappings first name them and sorted by face (leading first), the rune's order key and the side's name. The facing pairs keep `kern.tsv`'s order, and the rune pairs are sorted by their two rune indexes.
//!
//! **Failures.** [`place`]'s two refusals, [`crate::kern_ladder::letter_gaps`]'s and [`crate::kern_ladder::rune_letters`]' are [`Failure::Refused`], which `kern-inventory` answers and the build crate (engine/build-rs/src/kern_inventory.rs) ends the build with as `kern_inventory.KernInventoryError`; an input that does not fit, such as a cell the request holds no glyph for, is [`Failure::Fault`]. [`inventory_document`] works out the facing pairs, the joined groups, the texts and the rune pairs before the runes, the glyphs and the sides, and returns the first failure in that order.

use std::collections::BTreeMap;
use std::fmt::Write as _;

use crate::emit::escape_raw_into;
use crate::every_set;
use crate::hash::HashMap;
use crate::index::SpecIndex;
use crate::kern_breaks::REACHES;
use crate::kern_ladder::{
    CellSpace, Failure, Ladder, Slot, Witnesses, ZWNJ_LABEL, letter_gaps, reach_name, rune_letters,
};
use crate::kern_pairs::rune_order_key;
use crate::kern_sides::{Edge, Facing, INK_X_OFFSET, advance, following_edge, leading_edge};

/// The value of the document's `format` key, `kern_inventory.INVENTORY_FORMAT`, which `check_document` in engine/build-rs/src/kern_inventory/inventory_shape.rs requires.
pub const INVENTORY_FORMAT: &str = "ams-kern-inventory/1";
/// The runes whose letter name is not `·` and the name without `qs`.
pub const SPECIAL_LETTER_LABELS: [(&str, &str); 2] = [("qsIng", "·-ing"), ("qsJai", "·J’ai")];
/// The stance traits letter-name notation writes after a glyph, as `data-expect` does.
pub const NOTATION_TRAITS: [&str; 2] = ["alt", "half"];
/// The `data-expect` connector of a join at each height; a join at another height is written with its height between tildes.
pub const JOIN_CONNECTORS: [(&str, &str); 4] = [
    ("baseline", "~b~"),
    ("x-height", "~x~"),
    ("y6", "~6~"),
    ("top", "~t~"),
];

/// A rune's name in letter-name notation: ·No, ·-ing, ·J’ai, and ·Day+Utter for a ligature.
pub fn rune_label(rune: &str) -> String {
    let letter = |name: &str| -> String {
        SPECIAL_LETTER_LABELS
            .iter()
            .find(|(special, _)| *special == name)
            .map_or_else(
                || format!("·{}", name.strip_prefix("qs").unwrap_or(name)),
                |(_, label)| (*label).to_owned(),
            )
    };
    let mut parts = rune.split('_');
    let mut label = letter(parts.next().unwrap_or(""));
    for part in parts {
        let named = letter(part);
        label.push('+');
        label.push_str(named.strip_prefix('·').unwrap_or(&named));
    }
    label
}

/// A kern glyph's label: the character it is typed with, or its glyph name for a character of the Private Use Area and for a glyph that is one form of its character (`periodcentered.lowered`).
pub fn glyph_label(name: &str, codepoint: u32) -> Result<String, Failure> {
    if name.contains('.') || (0xE000..=0xF8FF).contains(&codepoint) {
        return Ok(name.to_owned());
    }
    char::from_u32(codepoint).map(String::from).ok_or_else(|| {
        Failure::Fault(format!(
            "{codepoint:#X} is no character, so {name} has no label"
        ))
    })
}

/// A cell's glyph record, which every cell the request holds has.
fn record_of<'r>(
    cells: &CellSpace<'r>,
    cell: usize,
) -> Result<&'r crate::kern_input::GlyphRecord, Failure> {
    cells
        .record(cell)
        .ok_or_else(|| Failure::Fault(format!("no glyph record is the cell {}", cells.label(cell))))
}

/// Each slot's pen position in pixels, as **Positions.** in the module doc says: a join advances by the left glyph's exit anchor less the right glyph's entry anchor, a break by the left glyph's compiled advance (a kern glyph's own among them), and a ZWNJ by nothing. A pair that joins while its right cell has no live entry or breaks while it has one, a join with no anchor, and a boundary other than a ZWNJ before the last slot are refused.
pub fn place(cells: &CellSpace<'_>, slots: &[Slot]) -> Result<Vec<i64>, Failure> {
    let mut positions = Vec::with_capacity(slots.len());
    let mut pen = 0i64;
    for (position, slot) in slots.iter().enumerate() {
        positions.push(pen);
        let Some(following) = slots.get(position + 1) else {
            break;
        };
        let cell = match slot {
            Slot::Boundary(label) => {
                if &**label != ZWNJ_LABEL {
                    return Err(Failure::Refused(format!(
                        "the inventory places letters and ZWNJs, not {label}"
                    )));
                }
                continue;
            }
            Slot::Cell(cell) => *cell,
        };
        let record = record_of(cells, cell)?;
        let next = match following {
            Slot::Boundary(_) => {
                pen += advance(record);
                continue;
            }
            Slot::Cell(next) => *next,
        };
        let joined = cells.exit(cell).is_some();
        if joined != cells.entry(next).is_some() {
            return Err(Failure::Refused(format!(
                "{} | {}: a pair joins exactly when its left cell has a live exit and its right cell a live entry",
                record.name,
                record_of(cells, next)?.name
            )));
        }
        if !joined {
            pen += advance(record);
            continue;
        }
        let next_record = record_of(cells, next)?;
        let (Some(exit), Some(entry)) = (record.exit, next_record.entry) else {
            return Err(Failure::Refused(format!(
                "{} | {}: a join with no anchor to place it by",
                record.name, next_record.name
            )));
        };
        pen += exit.0 - entry.0;
    }
    Ok(positions)
}

/// A text in letter-name notation with `data-expect`'s connectors: each glyph's rune ([`rune_label`]) with its stance's `alt` or `half` trait after it, `~b~`, `~x~`, `~6~` or `~t~` at a join, `|` at a break, and `| ◊ZWNJ |` across a ZWNJ. A kern glyph is written as its glyph name.
pub fn text_notation(
    index: &SpecIndex,
    cells: &CellSpace<'_>,
    slots: &[Slot],
) -> Result<String, Failure> {
    let token = |cell: usize| -> Result<String, Failure> {
        if cells.glyph(cell) {
            return Ok(cells.rune(cell).to_owned());
        }
        let (rune, stance) = (cells.rune(cell), cells.stance(cell));
        let traits = index
            .sym_of(rune)
            .and_then(|symbol| index.rune(symbol))
            .and_then(|found| {
                found
                    .stances
                    .iter()
                    .find(|(name, _)| index.resolve(*name) == stance)
            })
            .map(|(_, found)| &found.traits)
            .ok_or_else(|| Failure::Fault(format!("{rune} has no stance {stance}")))?;
        let mut label = rune_label(rune);
        for named in NOTATION_TRAITS {
            if traits.iter().any(|one| index.resolve(*one) == named) {
                label.push('.');
                label.push_str(named);
            }
        }
        Ok(label)
    };
    let Some(first) = slots.iter().find_map(|slot| match slot {
        Slot::Cell(cell) => Some(*cell),
        Slot::Boundary(_) => None,
    }) else {
        return Ok(String::new());
    };
    let mut notation = token(first)?;
    for (left, right, across) in letter_gaps(slots)? {
        if across {
            notation.push_str(" | ◊ZWNJ | ");
        } else {
            match cells.exit(left) {
                None => notation.push_str(" | "),
                Some(height) => {
                    notation.push(' ');
                    match JOIN_CONNECTORS.iter().find(|(named, _)| *named == height) {
                        Some((_, connector)) => notation.push_str(connector),
                        None => {
                            notation.push('~');
                            notation.push_str(height);
                            notation.push('~');
                        }
                    }
                    notation.push(' ');
                }
            }
        }
        notation.push_str(&token(right)?);
    }
    Ok(notation)
}

/// One member of a facing pair for each distinct pair of facing edges among `members`, the first in their order: the drawings a side the crate flags `mixed` puts at one junction.
pub fn distinct_drawings(
    cells: &CellSpace<'_>,
    members: &[(usize, usize)],
) -> Result<Vec<(usize, usize)>, Failure> {
    let mut seen: HashMap<(Edge, Edge), ()> = HashMap::default();
    let mut found = Vec::new();
    for (left, right) in members {
        let edges = (
            leading_edge(record_of(cells, *left)?),
            following_edge(record_of(cells, *right)?),
        );
        if seen.insert(edges, ()).is_none() {
            found.push((*left, *right));
        }
    }
    Ok(found)
}

fn ints(out: &mut String, values: impl IntoIterator<Item = impl std::fmt::Display>) {
    out.push('[');
    for (position, value) in values.into_iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        let _ = write!(out, "{value}");
    }
    out.push(']');
}

fn optional_int(out: &mut String, value: Option<usize>) {
    match value {
        Some(value) => {
            let _ = write!(out, "{value}");
        }
        None => out.push_str("null"),
    }
}

fn optional_text(out: &mut String, value: Option<&str>) {
    match value {
        Some(value) => escape_raw_into(out, value),
        None => out.push_str("null"),
    }
}

/// Writes `"key":` after a comma unless it is the object's first key.
fn key(out: &mut String, name: &str, first: bool) {
    if !first {
        out.push(',');
    }
    out.push('"');
    out.push_str(name);
    out.push_str("\":");
}

/// A facing pair's or joined group's `member`, `witness` and `at`: the two glyphs its witness shows, or its first member's, and the witness text and its gap, `None` for none.
type WitnessFields = ([usize; 2], Option<usize>, Option<usize>);

/// One rune pair's entry, `rune_pairs`' item.
struct Entry {
    pairs: Vec<usize>,
    rep: Option<usize>,
    rep_member: Option<[usize; 2]>,
    joined: Vec<usize>,
    manual: Vec<usize>,
}

/// The document's `configs`, and where each configuration and combination of the ladder's stands among them.
struct ConfigNames<'a> {
    names: Vec<&'a str>,
    /// By the ladder's index: `None` for the table [`every_set::TOKEN`], and for a combination no text settles under.
    places: Vec<Option<usize>>,
    /// The witness texts' indexes, as the ladder counts them.
    texts: Vec<usize>,
    configs: usize,
}

impl<'a> ConfigNames<'a> {
    fn new(ladder: &'a Ladder<'_>, witnesses: &'a Witnesses) -> Self {
        let configs = ladder.configs.len();
        let texts: Vec<usize> = witnesses.texts.iter().map(|text| text.config).collect();
        let mut names: Vec<&str> = Vec::new();
        let mut places = Vec::new();
        for (at, name) in ladder
            .configs
            .iter()
            .chain(&witnesses.combinations)
            .enumerate()
        {
            let listed = if at < configs {
                name != every_set::TOKEN
            } else {
                texts.contains(&at)
            };
            places.push(listed.then_some(names.len()));
            if listed {
                names.push(name);
            }
        }
        Self {
            names,
            places,
            texts,
            configs,
        }
    }

    fn of(&self, config: usize) -> usize {
        self.places[config].expect("no text settles under the table for every combination of sets")
    }

    /// What a pair or a joined group the ladder's `configs` reach lists: those that are configurations, and the combination `witness` settles under when it settles under one.
    fn reached(&self, configs: &[usize], witness: Option<usize>) -> Vec<usize> {
        let combination = witness
            .map(|text| self.texts[text])
            .filter(|config| *config >= self.configs);
        configs
            .iter()
            .copied()
            .chain(combination)
            .filter_map(|config| self.places[config])
            .collect()
    }
}

/// The document's bytes with the file's trailing newline, laid out as the module doc says, over the ladder's inputs and the witnesses it found.
pub fn inventory_document(
    ladder: &Ladder<'_>,
    cells: &CellSpace<'_>,
    witnesses: &Witnesses,
) -> Result<String, Failure> {
    let index = ladder.index;
    let request = ladder.request;
    let payload = &request.kern;
    let marks: HashMap<&str, u32> = ladder
        .inventory
        .marks
        .iter()
        .map(|(name, point)| (name.as_str(), *point))
        .collect();
    let order_key = |rune: &str| rune_order_key(index, payload, rune);

    let mut runes: Vec<&str> = index
        .runes()
        .iter()
        .map(|(name, _)| index.resolve(*name))
        .collect();
    let keys: HashMap<&str, Vec<i64>> = runes.iter().map(|rune| (*rune, order_key(rune))).collect();
    runes.sort_by(|a, b| keys[a].cmp(&keys[b]).then_with(|| a.cmp(b)));
    let glyph_names: Vec<&str> = payload
        .kern_glyphs
        .iter()
        .map(|(name, _)| name.as_str())
        .filter(|name| marks.contains_key(name))
        .collect();
    runes.extend(glyph_names.iter().copied());
    let rune_index: HashMap<&str, usize> = runes
        .iter()
        .enumerate()
        .map(|(position, rune)| (*rune, position))
        .collect();
    let rune_at = |rune: &str| -> Result<usize, Failure> {
        rune_index
            .get(rune)
            .copied()
            .ok_or_else(|| Failure::Fault(format!("{rune} is no rune of the inventory")))
    };

    let known = cells.known();
    let mut ordered: Vec<usize> = (0..known).collect();
    let records: Vec<&crate::kern_input::GlyphRecord> = (0..known)
        .map(|cell| record_of(cells, cell))
        .collect::<Result<_, _>>()?;
    ordered.sort_by(|a, b| records[*a].name.cmp(&records[*b].name));
    let mut glyph_index = vec![0usize; known];
    for (position, cell) in ordered.iter().enumerate() {
        glyph_index[*cell] = position;
    }
    let glyph_at = |cell: usize| -> Result<usize, Failure> {
        if cell < known {
            Ok(glyph_index[cell])
        } else {
            Err(Failure::Fault(format!(
                "the cell {} has no glyph in the inventory",
                cells.label(cell)
            )))
        }
    };

    let sides = &ladder.resolution.sides;
    let mut side_cells: Vec<(usize, Vec<usize>)> = Vec::new();
    let mut side_slot: HashMap<usize, usize> = HashMap::default();
    for (cell, side) in sides.leading.iter().chain(&sides.following) {
        let at = *side_slot.entry(*side).or_insert_with(|| {
            side_cells.push((*side, Vec::new()));
            side_cells.len() - 1
        });
        side_cells[at].1.push(glyph_at(*cell)?);
    }
    let side_keys: Vec<(bool, Vec<i64>, String)> = side_cells
        .iter()
        .map(|(side, _)| {
            let side = &sides.sides[*side];
            (
                side.facing != Facing::Leading,
                order_key(&side.rune),
                side.name(),
            )
        })
        .collect();
    let mut side_order: Vec<usize> = (0..side_cells.len()).collect();
    side_order.sort_by(|a, b| side_keys[*a].cmp(&side_keys[*b]));
    let mut side_index: HashMap<usize, usize> = HashMap::default();
    for (position, at) in side_order.iter().enumerate() {
        side_index.insert(side_cells[*at].0, position);
    }

    let texts = &witnesses.texts;
    let witness_fields = |found: Option<(usize, usize)>,
                          members: &[(usize, usize)]|
     -> Result<WitnessFields, Failure> {
        match found {
            None => {
                let (left, right) = members[0];
                Ok(([glyph_at(left)?, glyph_at(right)?], None, None))
            }
            Some((text, gap)) => {
                let (left, right, _) = letter_gaps(&texts[text].slots)?[gap];
                Ok(([glyph_at(left)?, glyph_at(right)?], Some(text), Some(gap)))
            }
        }
    };
    let write_witness =
        |out: &mut String, member: [usize; 2], witness: Option<usize>, at: Option<usize>| {
            key(out, "member", false);
            ints(out, member);
            key(out, "witness", false);
            optional_int(out, witness);
            key(out, "at", false);
            optional_int(out, at);
        };

    let names = ConfigNames::new(ladder, witnesses);
    let mut pairs_json = String::with_capacity(ladder.resolution.pairs.len() * 96);
    let mut pair_members: Vec<[usize; 2]> = Vec::with_capacity(ladder.resolution.pairs.len());
    for (position, pair) in ladder.resolution.pairs.iter().enumerate() {
        let members = &witnesses.members[position];
        let (member, witness, at) = witness_fields(witnesses.pairs[position], members)?;
        pair_members.push(member);
        if position > 0 {
            pairs_json.push(',');
        }
        pairs_json.push('{');
        key(&mut pairs_json, "lead", true);
        let _ = write!(pairs_json, "{}", side_index[&pair.leading]);
        key(&mut pairs_json, "follow", false);
        let _ = write!(pairs_json, "{}", side_index[&pair.following]);
        key(&mut pairs_json, "configs", false);
        ints(&mut pairs_json, names.reached(&pair.configs, witness));
        key(&mut pairs_json, "reach", false);
        pairs_json.push('[');
        let mut first = true;
        for reach in REACHES {
            if witnesses.reaches(position, reach) {
                if !first {
                    pairs_json.push(',');
                }
                first = false;
                escape_raw_into(&mut pairs_json, reach_name(reach));
            }
        }
        pairs_json.push(']');
        key(&mut pairs_json, "members", false);
        let _ = write!(pairs_json, "{}", members.len());
        write_witness(&mut pairs_json, member, witness, at);
        if sides.sides[pair.leading].mixed || sides.sides[pair.following].mixed {
            key(&mut pairs_json, "drawings", false);
            pairs_json.push('[');
            for (number, (left, right)) in
                distinct_drawings(cells, members)?.into_iter().enumerate()
            {
                if number > 0 {
                    pairs_json.push(',');
                }
                ints(&mut pairs_json, [glyph_at(left)?, glyph_at(right)?]);
            }
            pairs_json.push(']');
        }
        pairs_json.push('}');
    }

    let mut joined_json = String::new();
    for (position, group) in witnesses.joined.iter().enumerate() {
        let (member, witness, at) = witness_fields(witnesses.groups[position], &group.members)?;
        if position > 0 {
            joined_json.push(',');
        }
        joined_json.push('{');
        key(&mut joined_json, "lead", true);
        let _ = write!(joined_json, "{}", rune_at(cells.rune_name(group.lead))?);
        key(&mut joined_json, "lead_stance", false);
        escape_raw_into(&mut joined_json, &group.lead_stance);
        key(&mut joined_json, "follow", false);
        let _ = write!(joined_json, "{}", rune_at(cells.rune_name(group.follow))?);
        key(&mut joined_json, "follow_stance", false);
        escape_raw_into(&mut joined_json, &group.follow_stance);
        key(&mut joined_json, "height", false);
        escape_raw_into(&mut joined_json, &group.height);
        key(&mut joined_json, "configs", false);
        ints(&mut joined_json, names.reached(&group.configs, witness));
        key(&mut joined_json, "members", false);
        let _ = write!(joined_json, "{}", group.members.len());
        write_witness(&mut joined_json, member, witness, at);
        joined_json.push('}');
    }

    let mut pair_of: HashMap<(usize, usize), usize> = HashMap::default();
    for (position, members) in witnesses.members.iter().enumerate() {
        for member in members {
            pair_of.insert(*member, position);
        }
    }
    let mut group_of: HashMap<(usize, usize), usize> = HashMap::default();
    for (position, group) in witnesses.joined.iter().enumerate() {
        for member in &group.members {
            group_of.insert(*member, position);
        }
    }
    let mut texts_json = String::with_capacity(texts.len() * 160);
    for (position, text) in texts.iter().enumerate() {
        let positions = place(cells, &text.slots)?;
        let xs: Vec<i64> = text
            .slots
            .iter()
            .zip(&positions)
            .filter(|(slot, _)| matches!(slot, Slot::Cell(_)))
            .map(|(_, x)| *x)
            .collect();
        let mut gaps: Vec<i64> = Vec::new();
        let mut joins: Vec<Option<usize>> = Vec::new();
        let mut across_gaps: Vec<usize> = Vec::new();
        for (gap, (left, right, across)) in letter_gaps(&text.slots)?.into_iter().enumerate() {
            let missing = || {
                Failure::Fault(format!(
                    "{} | {} is in no facing pair or joined group",
                    cells.label(left),
                    cells.label(right)
                ))
            };
            if cells.exit(left).is_some() {
                gaps.push(-1);
                joins.push(Some(*group_of.get(&(left, right)).ok_or_else(missing)?));
            } else {
                let pair = *pair_of.get(&(left, right)).ok_or_else(missing)?;
                gaps.push(i64::try_from(pair).expect("far fewer facing pairs than 2^63"));
                joins.push(None);
            }
            if across {
                across_gaps.push(gap);
            }
        }
        let glyphs: Vec<usize> = text
            .slots
            .iter()
            .filter_map(|slot| match slot {
                Slot::Cell(cell) => Some(glyph_at(*cell)),
                Slot::Boundary(_) => None,
            })
            .collect::<Result<_, _>>()?;
        let notation = text_notation(index, cells, &text.slots)?;
        if position > 0 {
            texts_json.push(',');
        }
        texts_json.push('{');
        key(&mut texts_json, "cp", true);
        ints(&mut texts_json, &text.codepoints);
        key(&mut texts_json, "config", false);
        let _ = write!(texts_json, "{}", names.of(text.config));
        key(&mut texts_json, "glyphs", false);
        ints(&mut texts_json, &glyphs);
        key(&mut texts_json, "x", false);
        ints(&mut texts_json, &xs);
        key(&mut texts_json, "gaps", false);
        ints(&mut texts_json, &gaps);
        key(&mut texts_json, "joins", false);
        texts_json.push('[');
        for (number, group) in joins.iter().enumerate() {
            if number > 0 {
                texts_json.push(',');
            }
            optional_int(&mut texts_json, *group);
        }
        texts_json.push(']');
        key(&mut texts_json, "zwnj", false);
        ints(&mut texts_json, &across_gaps);
        key(&mut texts_json, "manual", false);
        texts_json.push_str(if text.manual { "true" } else { "false" });
        key(&mut texts_json, "notation", false);
        escape_raw_into(&mut texts_json, &notation);
        texts_json.push('}');
    }

    let mut entries: BTreeMap<(usize, usize), Entry> = BTreeMap::new();
    fn entry(entries: &mut BTreeMap<(usize, usize), Entry>, at: (usize, usize)) -> &mut Entry {
        entries.entry(at).or_insert_with(|| Entry {
            pairs: Vec::new(),
            rep: None,
            rep_member: None,
            joined: Vec::new(),
            manual: Vec::new(),
        })
    }
    for (position, pair) in ladder.resolution.pairs.iter().enumerate() {
        let at = (
            rune_at(&sides.sides[pair.leading].rune)?,
            rune_at(&sides.sides[pair.following].rune)?,
        );
        entry(&mut entries, at).pairs.push(position);
    }
    for (position, group) in witnesses.joined.iter().enumerate() {
        let at = (
            rune_at(cells.rune_name(group.lead))?,
            rune_at(cells.rune_name(group.follow))?,
        );
        entry(&mut entries, at).joined.push(position);
    }
    for ((lead, follow), pair, (left, right)) in &witnesses.representative {
        let at = (
            rune_at(cells.rune_name(*lead))?,
            rune_at(cells.rune_name(*follow))?,
        );
        let member = [glyph_at(*left)?, glyph_at(*right)?];
        let found = entry(&mut entries, at);
        found.rep = Some(*pair);
        found.rep_member = Some(member);
    }
    for found in entries.values_mut() {
        if found.rep.is_none() && !found.pairs.is_empty() {
            let mut best = found.pairs[0];
            for pair in &found.pairs[1..] {
                if witnesses.members[*pair].len() > witnesses.members[best].len() {
                    best = *pair;
                }
            }
            found.rep = Some(best);
            found.rep_member = Some(pair_members[best]);
        }
    }
    for (position, text) in texts.iter().enumerate() {
        if !text.manual {
            continue;
        }
        for (left, right, _) in letter_gaps(&text.slots)? {
            let at = (rune_at(cells.rune(left))?, rune_at(cells.rune(right))?);
            if let Some(found) = entries.get_mut(&at)
                && !found.manual.contains(&position)
            {
                found.manual.push(position);
            }
        }
    }
    let mut rune_pairs_json = String::with_capacity(entries.len() * 80);
    for (number, ((lead, follow), found)) in entries.iter().enumerate() {
        if number > 0 {
            rune_pairs_json.push(',');
        }
        rune_pairs_json.push('{');
        key(&mut rune_pairs_json, "lead", true);
        let _ = write!(rune_pairs_json, "{lead}");
        key(&mut rune_pairs_json, "follow", false);
        let _ = write!(rune_pairs_json, "{follow}");
        key(&mut rune_pairs_json, "pairs", false);
        ints(&mut rune_pairs_json, &found.pairs);
        key(&mut rune_pairs_json, "rep", false);
        optional_int(&mut rune_pairs_json, found.rep);
        key(&mut rune_pairs_json, "rep_member", false);
        match found.rep_member {
            Some(member) => ints(&mut rune_pairs_json, member),
            None => rune_pairs_json.push_str("null"),
        }
        key(&mut rune_pairs_json, "joined", false);
        ints(&mut rune_pairs_json, &found.joined);
        key(&mut rune_pairs_json, "manual", false);
        ints(&mut rune_pairs_json, &found.manual);
        rune_pairs_json.push('}');
    }

    let mut runes_json = String::with_capacity(runes.len() * 64);
    for (position, rune) in runes.iter().enumerate() {
        if position > 0 {
            runes_json.push(',');
        }
        runes_json.push('{');
        key(&mut runes_json, "name", true);
        escape_raw_into(&mut runes_json, rune);
        key(&mut runes_json, "label", false);
        match marks.get(rune).filter(|_| glyph_names.contains(rune)) {
            Some(point) => {
                escape_raw_into(&mut runes_json, &glyph_label(rune, *point)?);
                key(&mut runes_json, "letters", false);
                ints(&mut runes_json, [*point]);
                key(&mut runes_json, "glyph", false);
                runes_json.push_str("true");
            }
            None => {
                escape_raw_into(&mut runes_json, &rune_label(rune));
                key(&mut runes_json, "letters", false);
                ints(&mut runes_json, rune_letters(index, request, rune, None)?);
            }
        }
        runes_json.push('}');
    }

    let mut glyphs_json = String::with_capacity(known * 96);
    for (position, cell) in ordered.iter().enumerate() {
        let record = records[*cell];
        if position > 0 {
            glyphs_json.push(',');
        }
        glyphs_json.push('{');
        key(&mut glyphs_json, "name", true);
        escape_raw_into(&mut glyphs_json, &record.name);
        key(&mut glyphs_json, "rune", false);
        let _ = write!(glyphs_json, "{}", rune_at(cells.rune(*cell))?);
        key(&mut glyphs_json, "rows", false);
        glyphs_json.push('[');
        for (number, row) in record.bitmap.iter().enumerate() {
            if number > 0 {
                glyphs_json.push(',');
            }
            escape_raw_into(&mut glyphs_json, row);
        }
        glyphs_json.push(']');
        key(&mut glyphs_json, "y", false);
        let _ = write!(glyphs_json, "{}", record.y_offset);
        key(&mut glyphs_json, "adv", false);
        let _ = write!(glyphs_json, "{}", advance(record));
        glyphs_json.push('}');
    }

    let mut sides_json = String::with_capacity(side_order.len() * 96);
    for (position, at) in side_order.iter().enumerate() {
        let (side, glyphs) = &side_cells[*at];
        let side = &sides.sides[*side];
        if position > 0 {
            sides_json.push(',');
        }
        sides_json.push('{');
        key(&mut sides_json, "facing", true);
        escape_raw_into(&mut sides_json, side.facing.word());
        key(&mut sides_json, "name", false);
        escape_raw_into(&mut sides_json, &side.name());
        key(&mut sides_json, "rune", false);
        let _ = write!(sides_json, "{}", rune_at(&side.rune)?);
        key(&mut sides_json, "stance", false);
        optional_text(&mut sides_json, side.stance.as_deref());
        key(&mut sides_json, "state", false);
        optional_text(&mut sides_json, side.state.as_deref());
        key(&mut sides_json, "bitmap", false);
        optional_text(&mut sides_json, side.bitmap.as_deref());
        key(&mut sides_json, "mixed", false);
        sides_json.push_str(if side.mixed { "true" } else { "false" });
        key(&mut sides_json, "cells", false);
        let mut sorted = glyphs.clone();
        sorted.sort_unstable();
        ints(&mut sides_json, &sorted);
        sides_json.push('}');
    }

    let stamp = &ladder.inventory.stamp;
    let mut out = String::with_capacity(
        pairs_json.len()
            + joined_json.len()
            + texts_json.len()
            + rune_pairs_json.len()
            + runes_json.len()
            + glyphs_json.len()
            + sides_json.len()
            + 512,
    );
    out.push('{');
    key(&mut out, "format", true);
    escape_raw_into(&mut out, INVENTORY_FORMAT);
    key(&mut out, "stamp", false);
    out.push('{');
    key(&mut out, "tables", true);
    escape_raw_into(&mut out, &stamp.tables);
    key(&mut out, "manual", false);
    escape_raw_into(&mut out, &stamp.manual);
    out.push('}');
    key(&mut out, "ink_x", false);
    let _ = write!(out, "{INK_X_OFFSET}");
    key(&mut out, "configs", false);
    out.push('[');
    for (position, config) in names.names.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        escape_raw_into(&mut out, config);
    }
    out.push(']');
    for (name, section) in [
        ("runes", &runes_json),
        ("glyphs", &glyphs_json),
        ("sides", &sides_json),
        ("pairs", &pairs_json),
        ("joined", &joined_json),
        ("texts", &texts_json),
        ("rune_pairs", &rune_pairs_json),
    ] {
        key(&mut out, name, false);
        out.push('[');
        out.push_str(section);
        out.push(']');
    }
    out.push_str("}\n");
    Ok(out)
}

/// The summary line `kern-inventory` answers before the document: the counts a build's `[t] kern_inventory` line prints (`Summary` in engine/build-rs/src/kern_inventory.rs), `{"texts":…,"pairs":…,"settled":…,"sources":{…}}`, the sources by step name in sorted order.
pub fn summary_line(witnesses: &Witnesses) -> String {
    let mut out = String::new();
    let _ = write!(
        out,
        "{{\"texts\":{},\"pairs\":{},\"settled\":{},\"sources\":{{",
        witnesses.texts.len(),
        witnesses.pairs.len(),
        witnesses.settled
    );
    for (position, (source, count)) in witnesses.sources().into_iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        escape_raw_into(&mut out, source);
        let _ = write!(out, ":{count}");
    }
    out.push_str("}}");
    out
}

#[cfg(test)]
mod tests {
    use std::rc::Rc;

    use super::*;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_ladder::find_witnesses;
    use crate::kern_ladder::world::*;

    fn zwnj_slot() -> Slot {
        zwnj()
    }

    /// A rune's letter name drops `qs` after the dot, ·-ing and ·J’ai are spelled as the letters are, and a ligature joins its components with `+`.
    #[test]
    fn a_rune_is_labeled_by_its_letter_names() {
        assert_eq!(rune_label("qsNo"), "·No");
        assert_eq!(rune_label("qsIng"), "·-ing");
        assert_eq!(rune_label("qsJai"), "·J’ai");
        assert_eq!(rune_label("qsDay_qsUtter"), "·Day+Utter");
        assert_eq!(rune_label("qsDay_qsJai"), "·Day+J’ai");
        assert_eq!(rune_label("qsIng_qsTea"), "·-ing+Tea");
        assert_eq!(rune_label("period"), "·period");
    }

    /// A mark is labeled by its character, and by its glyph name when it is one form of its character or a character of the Private Use Area.
    #[test]
    fn the_marks_are_labeled_by_their_character() {
        assert_eq!(glyph_label("period", 0x2E), Ok(".".to_owned()));
        assert_eq!(glyph_label("quotedblleft", 0x201C), Ok("“".to_owned()));
        assert_eq!(
            glyph_label("periodcentered.lowered", 0xB7),
            Ok("periodcentered.lowered".to_owned())
        );
        assert_eq!(
            glyph_label("qsAngleParenLeft", 0xE66E),
            Ok("qsAngleParenLeft".to_owned())
        );
    }

    /// A break advances by the left glyph's compiled advance, a ZWNJ by nothing, and a join by the left glyph's exit anchor less the right glyph's entry anchor; a mark advances by its own. A pair that joins without the right cell's live entry and a boundary other than a ZWNJ are refused.
    #[test]
    fn a_pen_position_follows_each_glyph_s_advance_or_anchor() {
        World::plain(&[]).with(|_, cells| {
            assert_eq!(place(cells, &[Slot::Cell(TEA), Slot::Cell(IT)]), Ok(vec![0, 4]));
            assert_eq!(
                place(cells, &[Slot::Cell(TEA), zwnj_slot(), Slot::Cell(IT)]),
                Ok(vec![0, 4, 4])
            );
            assert_eq!(place(cells, &[Slot::Cell(NO)]), Ok(vec![0]));
            assert_eq!(
                place(cells, &[Slot::Cell(IT_OUT), Slot::Cell(NO_IN)]),
                Ok(vec![0, 1])
            );
            assert_eq!(
                place(cells, &[Slot::Cell(IT_OUT), Slot::Cell(IT)]),
                Err(Failure::Refused(
                    "qsIt.sole.ex-y0 | qsIt.sole: a pair joins exactly when its left cell has a live exit and its right cell a live entry".to_owned()
                ))
            );
            assert_eq!(
                place(
                    cells,
                    &[
                        Slot::Cell(TEA),
                        Slot::Boundary(Rc::from("space")),
                        Slot::Cell(IT)
                    ]
                ),
                Err(Failure::Refused(
                    "the inventory places letters and ZWNJs, not space".to_owned()
                ))
            );
        });
        let marked = World::over(
            &spec_fixtures::kern_dump(true),
            &["quotedblleft", "period"],
            &[("quotedblleft", 0x201C), ("period", 0x2E)],
            &[],
        );
        marked.with(|_, cells| {
            let (quote, period) = (
                cells.kern_glyph("quotedblleft").expect("a mark"),
                cells.kern_glyph("period").expect("a mark"),
            );
            assert_eq!(
                place(
                    cells,
                    &[Slot::Cell(quote), Slot::Cell(IT), Slot::Cell(period)]
                ),
                Ok(vec![0, 2, 4])
            );
        });
    }

    /// Letter-name notation writes each glyph's rune with its stance's `alt` and `half` traits, in that order, `~b~` at a baseline join, `|` at a break and `| ◊ZWNJ |` across a ZWNJ, and a mark as its glyph name.
    #[test]
    fn a_text_is_written_in_letter_name_notation() {
        let dump = spec_fixtures::kern_dump(true).replace(
            r#""name":"full","motion":"flat","traits":[]"#,
            r#""name":"full","motion":"flat","traits":["half","alt"]"#,
        );
        let world = World::over(&dump, &["period"], &[("period", 0x2E)], &[]);
        world.with(|ladder, cells| {
            let notation = |slots: &[Slot]| text_notation(ladder.index, cells, slots);
            assert_eq!(
                notation(&[Slot::Cell(IT_OUT), Slot::Cell(NO_IN), Slot::Cell(TEA)]),
                Ok("·It ~b~ ·No | ·Tea.alt.half".to_owned())
            );
            assert_eq!(
                notation(&[Slot::Cell(TEA), zwnj_slot(), Slot::Cell(IT)]),
                Ok("·Tea.alt.half | ◊ZWNJ | ·It".to_owned())
            );
            let period = cells.kern_glyph("period").expect("a mark");
            assert_eq!(
                notation(&[Slot::Cell(period), Slot::Cell(IT)]),
                Ok("period | ·It".to_owned())
            );
            assert_eq!(notation(&[zwnj_slot()]), Ok(String::new()));
        });
    }

    /// A facing pair carries one member for each distinct pair of facing edges among its members, the first in their order: ·No entered and plain, and ·It, reach their right edges alike, and ·It exiting, drawn a pixel short of its advance, does not.
    #[test]
    fn one_drawing_is_kept_for_each_pair_of_facing_edges() {
        World::plain(&[]).with(|_, cells| {
            assert_eq!(
                distinct_drawings(
                    cells,
                    &[
                        (NO_IN, TEA),
                        (NO, TEA),
                        (IT, TEA),
                        (IT_OUT, TEA),
                        (IT_OUT, IT)
                    ]
                ),
                Ok(vec![(NO_IN, TEA), (IT_OUT, TEA)])
            );
        });
    }

    /// The whole document over the ladder's witnesses in the world, byte for byte: the keys in the module doc's order, the runes by code point, the glyphs by name, the sides leading first and by rune, the pairs in `kern.tsv` order with their reaches, the texts with their positions, gaps, joins and notation, and the rune pairs by their runes, each with its representative (the one its two letters settle to, or else the one with the most members and the lowest index). Non-ASCII is written as itself; the summary line counts what `InventoryOutcome` reports.
    #[test]
    fn the_document_is_laid_out_as_the_module_doc_says() {
        let world = World::plain(&[]);
        let (document, summary) = world.with(|ladder, cells| {
            let witnesses = find_witnesses(ladder, cells, &mut full()).expect("witnesses");
            (
                inventory_document(ladder, cells, &witnesses).expect("a document"),
                summary_line(&witnesses),
            )
        });
        let side = |facing: &str, name: &str, rune: usize, cell: usize| {
            format!(
                r#"{{"facing":"{facing}","name":"{name}","rune":{rune},"stance":null,"state":null,"bitmap":null,"mixed":false,"cells":[{cell}]}}"#
            )
        };
        let expected = [
            r#"{"format":"ams-kern-inventory/1","stamp":{"tables":"tables-1","manual":"manual-1"},"ink_x":1,"configs":["default","ss10","ss12"],"#.to_owned(),
            r#""runes":[{"name":"qsTea","label":"·Tea","letters":[58962]},{"name":"qsNo","label":"·No","letters":[58982]},{"name":"qsIt","label":"·It","letters":[58992]}],"#.to_owned(),
            r####""glyphs":[{"name":"qsIt.sole","rune":2,"rows":["#"],"y":0,"adv":2},{"name":"qsIt.sole.ex-y0","rune":2,"rows":["# "],"y":0,"adv":3},{"name":"qsNo.loop","rune":1,"rows":["##"],"y":0,"adv":3},{"name":"qsNo.loop.en-y0","rune":1,"rows":["##"],"y":0,"adv":3},{"name":"qsTea.full","rune":0,"rows":["###"],"y":0,"adv":4}],"####.to_owned(),
            format!(
                r#""sides":[{},{},{},{},{},{}],"#,
                side("leading", "qsTea", 0, 4),
                side("leading", "qsNo", 1, 2),
                side("leading", "qsIt", 2, 0),
                side("following", "qsTea", 0, 4),
                side("following", "qsNo", 1, 2),
                side("following", "qsIt", 2, 0)
            ),
            r#""pairs":[{"lead":0,"follow":3,"configs":[1,2],"reach":["ss10"],"members":1,"member":[4,4],"witness":4,"at":0},{"lead":0,"follow":5,"configs":[0,1,2],"reach":["zwnj","ss10"],"members":1,"member":[4,0],"witness":3,"at":0},{"lead":1,"follow":3,"configs":[0],"reach":["word"],"members":1,"member":[2,4],"witness":0,"at":0},{"lead":2,"follow":3,"configs":[1,2],"reach":["ss10"],"members":1,"member":[0,4],"witness":5,"at":0},{"lead":2,"follow":4,"configs":[0],"reach":["word"],"members":1,"member":[0,2],"witness":2,"at":0},{"lead":2,"follow":5,"configs":[1,2],"reach":["ss10"],"members":1,"member":[0,0],"witness":6,"at":0}],"#.to_owned(),
            r#""joined":[{"lead":2,"lead_stance":"sole","follow":1,"follow_stance":"loop","height":"baseline","configs":[0],"members":1,"member":[1,3],"witness":1,"at":0}],"#.to_owned(),
            r#""texts":[{"cp":[58982,58962],"config":0,"glyphs":[2,4],"x":[0,3],"gaps":[2],"joins":[null],"zwnj":[],"manual":false,"notation":"·No | ·Tea"},{"cp":[58992,58982],"config":0,"glyphs":[1,3],"x":[0,1],"gaps":[-1],"joins":[0],"zwnj":[],"manual":false,"notation":"·It ~b~ ·No"},{"cp":[58992,58982,58962],"config":0,"glyphs":[0,2,4],"x":[0,2,5],"gaps":[4,2],"joins":[null,null],"zwnj":[],"manual":false,"notation":"·It | ·No | ·Tea"},{"cp":[58962,8204,58992],"config":0,"glyphs":[4,0],"x":[0,4],"gaps":[1],"joins":[null],"zwnj":[0],"manual":false,"notation":"·Tea | ◊ZWNJ | ·It"},{"cp":[58962,58962],"config":1,"glyphs":[4,4],"x":[0,4],"gaps":[0],"joins":[null],"zwnj":[],"manual":false,"notation":"·Tea | ·Tea"},{"cp":[58992,58962],"config":1,"glyphs":[0,4],"x":[0,2],"gaps":[3],"joins":[null],"zwnj":[],"manual":false,"notation":"·It | ·Tea"},{"cp":[58992,58992],"config":1,"glyphs":[0,0],"x":[0,2],"gaps":[5],"joins":[null],"zwnj":[],"manual":false,"notation":"·It | ·It"}],"#.to_owned(),
            r#""rune_pairs":[{"lead":0,"follow":0,"pairs":[0],"rep":0,"rep_member":[4,4],"joined":[],"manual":[]},{"lead":0,"follow":2,"pairs":[1],"rep":1,"rep_member":[4,0],"joined":[],"manual":[]},{"lead":1,"follow":0,"pairs":[2],"rep":2,"rep_member":[2,4],"joined":[],"manual":[]},{"lead":2,"follow":0,"pairs":[3],"rep":3,"rep_member":[0,4],"joined":[],"manual":[]},{"lead":2,"follow":1,"pairs":[4],"rep":4,"rep_member":[0,2],"joined":[0],"manual":[]},{"lead":2,"follow":2,"pairs":[5],"rep":5,"rep_member":[0,0],"joined":[],"manual":[]}]}"#.to_owned(),
        ]
        .concat()
            + "\n";
        assert_eq!(document, expected);
        assert_eq!(
            summary,
            r#"{"texts":7,"pairs":6,"settled":13,"sources":{"context":1,"letters":1,"ss10":3,"zwnj":1}}"#
        );
    }

    /// A Manual text names each rune pair it holds a gap of, in text order; a rune pair whose two letters settle to no break takes its only pair as its representative, with the pair's witness member.
    #[test]
    fn a_rune_pair_names_its_manual_texts_and_takes_its_pair_as_representative() {
        let world = World::plain(&[&[IT_CP, NO_CP, TEA_CP], &[NO_CP, TEA_CP]]);
        let mut stand = Stand::new(&[
            (&[IT_CP, NO_CP, TEA_CP], cells(&[IT, NO, TEA])),
            (&[NO_CP, TEA_CP], cells(&[NO, TEA])),
        ]);
        let document = world.with(|ladder, cells| {
            let witnesses = find_witnesses(ladder, cells, &mut stand).expect("witnesses");
            inventory_document(ladder, cells, &witnesses).expect("a document")
        });
        let value: serde_json::Value = serde_json::from_str(&document).expect("JSON");
        let pairs = value["rune_pairs"].as_array().expect("rune pairs");
        let entry = |lead: u64, follow: u64| {
            pairs
                .iter()
                .find(|found| found["lead"] == lead && found["follow"] == follow)
                .expect("the rune pair")
        };
        assert_eq!(entry(1, 0)["manual"], serde_json::json!([0, 1]));
        assert_eq!(
            (&entry(1, 0)["rep"], &entry(1, 0)["rep_member"]),
            (&serde_json::json!(2), &serde_json::json!([2, 4]))
        );
        assert_eq!(entry(2, 1)["manual"], serde_json::json!([1]));
        assert_eq!(entry(2, 1)["rep"], 4);
        assert_eq!(entry(0, 0)["manual"], serde_json::json!([]));
        let texts = value["texts"].as_array().expect("texts");
        assert_eq!(texts[0]["cp"], serde_json::json!([NO_CP, TEA_CP]));
        assert_eq!(texts[0]["manual"], true);
    }

    /// The table for every combination of the stylistic sets is named nowhere in the document. A pair or a join only combinations reach lists the one its witness settles under, after the overlays that reach it, and none without a witness; the document's `configs` end with the combinations some text settles under.
    #[test]
    fn what_only_a_combination_reaches_names_the_one_its_witness_settles_under() {
        let world = World::with_every_set();
        let document = |stand: &mut ByConfig| -> serde_json::Value {
            let document = world.with(|ladder, cells| {
                let witnesses = find_witnesses(ladder, cells, stand).expect("witnesses");
                inventory_document(ladder, cells, &witnesses).expect("a document")
            });
            assert!(!document.contains("every-set"));
            serde_json::from_str(&document).expect("JSON")
        };
        let found = document(&mut by_combination());
        assert_eq!(
            found["configs"],
            serde_json::json!(["default", "ss10", "ss12", "ss05", "ss03+ss05"])
        );
        assert_eq!(found["pairs"][4]["configs"], serde_json::json!([4]));
        assert_eq!(found["joined"][0]["configs"], serde_json::json!([3]));
        let text = found["pairs"][4]["witness"].as_u64().expect("a witness") as usize;
        assert_eq!(found["texts"][text]["config"], 4);
        assert_eq!(found["pairs"][2]["configs"], serde_json::json!([0]));

        let bare = document(&mut ByConfig::default());
        assert_eq!(
            bare["configs"],
            serde_json::json!(["default", "ss10", "ss12"])
        );
        assert_eq!(bare["pairs"][4]["witness"], serde_json::Value::Null);
        assert_eq!(bare["pairs"][4]["configs"], serde_json::json!([]));
    }
}
