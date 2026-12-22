//! The kern stage's breaks: every pair of cells the font sets side by side without joining them, with each configuration that reaches it, which the kern stage resolves its records over. `engine/pipeline/kern.py`'s module docstring says what each input contributes and why; this module collects the breaks from a kern request ([`crate::kern_input`]) and the join tables it names, and `resolve-kern` resolves the records over them ([`crate::kern_pairs`]) and answers both to `kern.resolve` through `kernel_exec.resolve_kern`.
//!
//! The breaks come from four places, each a method of [`Collection`]:
//!
//! - [`Collection::check_join_rows`]: every join row whose junction is `break`, in each configuration whose table holds it. It asserts over every row the invariant the stage rests on: a row is a break exactly when its left cell has no live exit and its right cell has no live entry.
//! - [`Collection::zwnj_breaks`]: per configuration, every cell its windows head lists before a ZWNJ against every cell it lists after one.
//! - [`Collection::ss10_breaks`]: under each overlay configuration ([`overlay_configs`]), every ordered pair of the letters' ss10 source cells.
//! - [`Collection::glyph_breaks`]: the breaks beside a kern glyph. In each configuration a mark follows every cell its head lists before the run edge and leads every cell listed after it, and follows every cell listed before a ZWNJ and leads every cell listed after one; the namer dot's two glyphs stand beside the cells listed beside the namer dot in place of the edge's, and the lowered dot leads only the cells of the runes in `shorts` and none after a ZWNJ. Under the overlay every letter's source cell meets every mark, the lowered dot leading the same runes' cells alone. Two marks meet as [`mark_pairs`] says, in every configuration and under the overlay.
//!
//! Each break keeps its configurations in the order they first reach it, and the breaks keep the order they are first found in ([`Breaks`]); a break's configurations show in that order in the stage's error messages and in each facing pair's configurations in `kern.tsv`. [`Collection::collect`] merges the breaks, the join rows' first, then the ZWNJ's, the overlay's and the kern glyphs', and the three maps the kern inventory reads a facing pair's reach from ([`Reach`], [`crate::kern_ladder`]): a break mid-word (the join rows' breaks and a kern glyph's beside a letter), a break across a ZWNJ, and a break under the overlay.
//!
//! An invariant that fails is an internal error of the kern stage: the method returns its message, `resolve-kern` answers it as `{"internal":…}`, and `kern.resolve` raises it as `kern.KernInternalError`. [`Collection::collect`] checks in this order: the join rows, the ss10 sources, the ZWNJ cells, then the cells beside the run edge and the namer dot.
//!
//! An answer opens with the collected breaks, `{"configs":[…],"sets":[…],"breaks":[…]`, and [`crate::kern_pairs::answer`] writes the resolution after them. `configs` lists the configurations, the tables' in request order and then each overlay configuration not among them; `sets` lists each distinct list of configurations a break carries, as indexes into `configs` in the break's own order, the empty list first; and `breaks` lists each break in the merged map's order as `[left, right, configs]`, the two cells as cell indexes ([`crate::kern_input`]) and then the index into `sets` of its configurations in the merged map.

use std::fmt::Write as _;

use crate::emit::{escape_into, json_string};
use crate::fold::JoinTable;
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::kern_input::{CellGlyph, KernRequest};

/// A join row's junction when it breaks.
pub const BREAK: &str = "break";
/// The registry's name for the ZWNJ boundary token.
pub const ZWNJ_TOKEN: &str = "zwnj";
/// The registry's name for the namer dot's boundary token.
const NAMER_DOT_TOKEN: &str = "namer-dot";
/// The predicate class whose runes the font lowers the namer dot before.
pub const SHORTS_CLASS: &str = "shorts";
/// The namer dot's glyph, which stands beside the cells settled beside the namer dot.
pub const NAMER_DOT_GLYPH: &str = "periodcentered";
/// The namer dot's lowered glyph, drawn only before a letter of a rune in [`SHORTS_CLASS`].
pub const NAMER_DOT_LOWERED_GLYPH: &str = "periodcentered.lowered";
/// The `overlay` of a feature under which every pair of letters is a break between their ss10 copies.
pub const ISOLATED_OVERLAY: &str = "isolated";

/// The positions in [`crate::kern_input::BESIDE_KEYS`] of each beside list.
const ZWNJ_BEFORE: usize = 0;
const ZWNJ_AFTER: usize = 1;
const EDGE_BEFORE: usize = 2;
const EDGE_AFTER: usize = 3;
const NAMER_DOT_BEFORE: usize = 4;
const NAMER_DOT_AFTER: usize = 5;
/// The order [`Collection::glyph_breaks`] reads a head's beside lists in, which is the order it reports a missing or broken one in.
const GLYPH_BESIDE_ORDER: [usize; 6] = [
    EDGE_BEFORE,
    EDGE_AFTER,
    NAMER_DOT_BEFORE,
    NAMER_DOT_AFTER,
    ZWNJ_BEFORE,
    ZWNJ_AFTER,
];

/// How a break is reached: the two cells side by side in a text, across a ZWNJ, or under the overlay. The kern inventory names a facing pair's reaches with the same three words, `word`, `zwnj` and `ss10` (`REACHES` in engine/build-rs/src/kern_inventory/inventory_shape.rs).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reach {
    Word,
    Zwnj,
    Overlay,
}

/// Every reach, for the merged breaks.
pub const REACHES: [Reach; 3] = [Reach::Word, Reach::Zwnj, Reach::Overlay];

/// A break: the leading cell and the following cell, as cell indexes.
pub type Pair = (usize, usize);

/// Breaks in the order they are first added, each with its configurations (indexes into [`Collection::configs`]) in the order they are first added to it, a configuration already listed added no second time.
#[derive(Clone, Debug, Default)]
pub struct Breaks {
    entries: Vec<(Pair, Vec<usize>)>,
    position: HashMap<Pair, usize>,
}

impl Breaks {
    /// Adds `config` to `pair`'s configurations, adding the pair first when it is new.
    pub fn add(&mut self, pair: Pair, config: usize) {
        let slot = match self.position.get(&pair) {
            Some(slot) => *slot,
            None => {
                self.position.insert(pair, self.entries.len());
                self.entries.push((pair, Vec::new()));
                self.entries.len() - 1
            }
        };
        let configs = &mut self.entries[slot].1;
        if !configs.contains(&config) {
            configs.push(config);
        }
    }

    /// Adds every break of `other`, in its order, with its configurations in theirs.
    pub fn merge(&mut self, other: &Breaks) {
        for (pair, configs) in &other.entries {
            for config in configs {
                self.add(*pair, *config);
            }
        }
    }

    /// A break's configurations, or `None` when the map does not hold it.
    pub fn get(&self, pair: Pair) -> Option<&[usize]> {
        self.position
            .get(&pair)
            .map(|slot| self.entries[*slot].1.as_slice())
    }

    /// The breaks in order, each with its configurations.
    pub fn iter(&self) -> impl Iterator<Item = (Pair, &[usize])> {
        self.entries
            .iter()
            .map(|(pair, configs)| (*pair, configs.as_slice()))
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

/// What [`Collection::collect`] gathers: the merged breaks the records resolve over, and the by-reach maps the kern inventory reads.
#[derive(Clone, Debug)]
pub struct Collected {
    pub merged: Breaks,
    pub word: Breaks,
    pub zwnj: Breaks,
    pub overlay: Breaks,
}

/// The configuration token of each feature the registry marks `overlay: isolated`, sorted, `kern.overlay_configs`: the configurations under which every pair of letters is a break between their ss10 copies. A token of one feature is the feature's name.
pub fn overlay_configs(index: &SpecIndex) -> Vec<String> {
    let mut tokens: Vec<String> = index
        .registry()
        .features
        .iter()
        .filter(|(_, info)| {
            info.overlay
                .is_some_and(|overlay| index.resolve(overlay) == ISOLATED_OVERLAY)
        })
        .map(|(tag, _)| index.resolve(*tag).to_owned())
        .collect();
    tokens.sort();
    tokens
}

/// Whether the spec can settle a letter beside a ZWNJ: its registry has the ZWNJ boundary token and some rune has a code point. A text of one letter and a ZWNJ then settles a cell before the ZWNJ, and a ZWNJ and one letter a cell after it, so every configuration's head lists at least one of each.
pub fn zwnj_reachable(index: &SpecIndex) -> bool {
    types_a_letter(index) && has_token(index, ZWNJ_TOKEN)
}

/// Whether some rune has a code point, so a text can hold a letter.
fn types_a_letter(index: &SpecIndex) -> bool {
    index
        .runes()
        .iter()
        .any(|(_, rune)| rune.codepoint.is_some())
}

/// Whether the registry has the boundary token `token`.
fn has_token(index: &SpecIndex, token: &str) -> bool {
    index
        .registry()
        .boundary_tokens
        .iter()
        .any(|(name, _)| index.resolve(*name) == token)
}

/// The beside lists [`Collection::glyph_breaks`] needs a cell in: the run edge's two when the spec can type a letter, since a text of one letter settles a cell between two edges, and the namer dot's two when the registry has its token as well, since a letter typed after a namer dot and one typed before it settle one each.
fn glyph_lists_reached(index: &SpecIndex) -> Vec<usize> {
    let mut reached = Vec::new();
    if types_a_letter(index) {
        reached.extend([EDGE_BEFORE, EDGE_AFTER]);
        if has_token(index, NAMER_DOT_TOKEN) {
            reached.extend([NAMER_DOT_BEFORE, NAMER_DOT_AFTER]);
        }
    }
    reached
}

/// Every ordered pair of the kern glyphs `names` that the font can set side by side or across a ZWNJ, as positions in `names`, the registry's order. Settlement reads no punctuation mark but the namer dot, so two marks meet in every text that types them together, a mark beside itself included. The lowered namer dot is drawn only before a letter of a rune in [`SHORTS_CLASS`], so it leads no mark, and it follows every mark.
pub fn mark_pairs(names: &[&str]) -> Vec<(usize, usize)> {
    (0..names.len())
        .filter(|lead| names[*lead] != NAMER_DOT_LOWERED_GLYPH)
        .flat_map(|lead| (0..names.len()).map(move |follow| (lead, follow)))
        .collect()
}

/// One kern request read against its spec and its join tables, ready to collect its breaks.
pub struct Collection<'r> {
    request: &'r KernRequest,
    joins: &'r [JoinTable],
    /// The minted cells by label, a later cell taking a label an earlier one has, as the kern stage's mapping from glyph name to cell does.
    labels: HashMap<&'r str, usize>,
    configs: Vec<String>,
    /// The positions in `configs` of the overlay configurations, in [`overlay_configs`] order.
    overlay: Vec<usize>,
    shorts: HashSet<String>,
    reachable: bool,
    /// The run edge's and the namer dot's beside lists that no configuration can leave empty ([`glyph_lists_reached`]).
    reached: Vec<usize>,
}

impl<'r> Collection<'r> {
    /// The collection over `request` and `joins`, one join table for each of the request's tables, in its order. Fails when the request does not fit the spec or the tables: kern blocks for other runes than the spec models or in another order, a join table of another configuration than the request names, or an ss10 copy of a rune the spec does not model.
    pub fn new(
        index: &SpecIndex,
        request: &'r KernRequest,
        joins: &'r [JoinTable],
    ) -> Result<Self, String> {
        let modeled: Vec<&str> = index
            .runes()
            .iter()
            .map(|(name, _)| index.resolve(*name))
            .collect();
        let blocks: Vec<&str> = request
            .kern
            .runes
            .iter()
            .map(|(name, _)| name.as_str())
            .collect();
        if modeled != blocks {
            return Err(format!(
                "the request's kern blocks are the runes {blocks:?}, where the spec models {modeled:?}"
            ));
        }
        if joins.len() != request.tables.len() {
            return Err(format!(
                "the request names {} tables and {} join tables were read",
                request.tables.len(),
                joins.len()
            ));
        }
        for (table, read) in request.tables.iter().zip(joins) {
            if read.config != table.config {
                return Err(format!(
                    "{}: the join table is {}'s, where the request names it {}'s",
                    table.joins, read.config, table.config
                ));
            }
        }
        let mut labels: HashMap<&'r str, usize> = HashMap::default();
        for (position, entry) in request.cells.iter().enumerate() {
            labels.insert(entry.record.name.as_str(), position);
        }
        let mut configs: Vec<String> = request
            .tables
            .iter()
            .map(|table| table.config.clone())
            .collect();
        let mut overlay = Vec::new();
        for token in overlay_configs(index) {
            let position = match configs.iter().position(|config| *config == token) {
                Some(position) => position,
                None => {
                    configs.push(token);
                    configs.len() - 1
                }
            };
            overlay.push(position);
        }
        let shorts = index
            .registry()
            .predicate_classes
            .iter()
            .find(|(name, _)| index.resolve(*name) == SHORTS_CLASS)
            .map(|(_, members)| {
                members
                    .iter()
                    .map(|member| index.resolve(*member).to_owned())
                    .collect()
            })
            .unwrap_or_default();
        let collection = Self {
            request,
            joins,
            labels,
            configs,
            overlay,
            shorts,
            reachable: zwnj_reachable(index),
            reached: glyph_lists_reached(index),
        };
        for copy in &request.ss10 {
            let rune = collection.rune(copy.source);
            if !index
                .sym_of(rune)
                .is_some_and(|symbol| index.is_modeled(symbol))
            {
                return Err(format!(
                    "{} copies a cell of {rune}, which the spec does not model",
                    copy.copy
                ));
            }
        }
        Ok(collection)
    }

    /// The configurations the breaks name by index, as the answer lists them.
    pub fn configs(&self) -> &[String] {
        &self.configs
    }

    fn entry(&self, cell: usize) -> Option<&'r CellGlyph> {
        let minted = self.request.cells.len();
        if cell < minted {
            Some(&self.request.cells[cell])
        } else {
            self.request.realized.get(cell - minted)
        }
    }

    /// The cell index of the kern glyph at `position` in the registry's order.
    fn glyph_cell(&self, position: usize) -> usize {
        self.request.cells.len() + self.request.realized.len() + position
    }

    fn entry_live(&self, cell: usize) -> bool {
        self.entry(cell)
            .is_some_and(|entry| entry.cell.entry.is_some())
    }

    fn exit_live(&self, cell: usize) -> bool {
        self.entry(cell)
            .is_some_and(|entry| entry.cell.exit.is_some())
    }

    /// The cell's rune, or a kern glyph's name.
    fn rune(&self, cell: usize) -> &'r str {
        match self.entry(cell) {
            Some(entry) => &entry.cell.rune,
            None => &self.request.kern.kern_glyphs[cell - self.glyph_cell(0)].0,
        }
    }

    /// The cell's glyph name, its label, or a kern glyph's name.
    fn name(&self, cell: usize) -> &'r str {
        match self.entry(cell) {
            Some(entry) => &entry.record.name,
            None => &self.request.kern.kern_glyphs[cell - self.glyph_cell(0)].0,
        }
    }

    /// The breaks of every join row, each with the configurations it breaks in, in table order. Fails on a row naming a label no minted cell carries, and on a row that is a break while its left cell has a live exit or its right cell a live entry, or that joins while either is not.
    pub fn check_join_rows(&self) -> Result<Breaks, String> {
        let mut breaks = Breaks::default();
        for (config, (table, joins)) in self.request.tables.iter().zip(self.joins).enumerate() {
            for row in &joins.rows {
                let left = self.labels.get(&*row.left).copied();
                let right = self.labels.get(&*row.right).copied();
                let (Some(left), Some(right)) = (left, right) else {
                    let missing = if left.is_none() {
                        &row.left
                    } else {
                        &row.right
                    };
                    return Err(format!(
                        "{} join row {} | {}: no minted glyph is the cell {missing}",
                        table.config, row.left, row.right
                    ));
                };
                let is_break = row.junction == BREAK;
                if is_break == self.exit_live(left) || is_break == self.entry_live(right) {
                    return Err(format!(
                        "{} join row {}\t{}\t{}: a row is a break exactly when its left cell has no live exit and its right cell has no live entry",
                        table.config, row.left, row.right, row.junction
                    ));
                }
                if is_break {
                    breaks.add((left, right), config);
                }
            }
        }
        Ok(breaks)
    }

    /// The breaks a ZWNJ separates: per configuration, every cell its windows head lists before a ZWNJ against every cell it lists after one, in label order. A configuration handed a join table alone contributes none. Fails on a head that does not list the ZWNJ cells, or lists none on one side although the spec can settle a letter beside a ZWNJ ([`zwnj_reachable`]), a label no minted cell carries, a cell before a ZWNJ with a live exit, or a cell after one with a live entry.
    pub fn zwnj_breaks(&self) -> Result<Breaks, String> {
        let mut breaks = Breaks::default();
        for (config, table) in self.request.tables.iter().enumerate() {
            let Some(beside) = &table.beside else {
                continue;
            };
            let (Some(before), Some(after)) = (beside.get(ZWNJ_BEFORE), beside.get(ZWNJ_AFTER))
            else {
                return Err(format!(
                    "{}'s windows head lists no ZWNJ cells; the tables were written by a crate that predates them, so rebuild them (run_build --fresh-tables)",
                    table.config
                ));
            };
            if self.reachable && (before.is_empty() || after.is_empty()) {
                let empty: Vec<&str> = [("before", before), ("after", after)]
                    .into_iter()
                    .filter(|(_, labels)| labels.is_empty())
                    .map(|(side, _)| side)
                    .collect();
                return Err(format!(
                    "{}'s windows head lists no cell {} a ZWNJ, though the registry has the ZWNJ token and the alphabet has letters, so some letter settles beside one; the crate's ZWNJ cells (fold::boundary_cells) missed them, and every pair across a ZWNJ would go unkerned",
                    table.config,
                    empty.join(" and ")
                ));
            }
            let mut sides: Vec<Vec<usize>> = Vec::with_capacity(2);
            for (side, labels) in [("before", before), ("after", after)] {
                let mut cells = Vec::with_capacity(labels.len());
                for label in labels {
                    let Some(cell) = self.labels.get(label.as_str()).copied() else {
                        return Err(format!(
                            "{}: the cell {label} settles {side} a ZWNJ, but no minted glyph is that cell",
                            table.config
                        ));
                    };
                    let (live, facing) = if side == "before" {
                        (self.exit_live(cell), "exit")
                    } else {
                        (self.entry_live(cell), "entry")
                    };
                    if live {
                        return Err(format!(
                            "{}: {label} settles {side} a ZWNJ with a live {facing}; a ZWNJ is a boundary, so a cell beside one has no live side facing it",
                            table.config
                        ));
                    }
                    cells.push(cell);
                }
                sides.push(cells);
            }
            for left in &sides[0] {
                for right in &sides[1] {
                    breaks.add((*left, *right), config);
                }
            }
        }
        Ok(breaks)
    }

    /// The breaks the overlay reaches: every ordered pair of the letters' ss10 source cells, in request order, under each overlay configuration. Fails on a source cell with a live side, because its copy keeps the side's ink with nothing to join.
    pub fn ss10_breaks(&self) -> Result<Breaks, String> {
        let mut letters = Vec::with_capacity(self.request.ss10.len());
        for copy in &self.request.ss10 {
            if self.entry_live(copy.source) || self.exit_live(copy.source) {
                return Err(format!(
                    "{} copies {}, which has a live side; an ss10 copy kerns as its source cell only when that cell has neither",
                    copy.copy,
                    self.name(copy.source)
                ));
            }
            letters.push(copy.source);
        }
        let mut breaks = Breaks::default();
        for left in &letters {
            for right in &letters {
                for config in &self.overlay {
                    breaks.add((*left, *right), *config);
                }
            }
        }
        Ok(breaks)
    }

    /// The breaks beside a kern glyph reached in the ways `reaches` names, as the module docstring says; none for a request with no kern glyph, whatever its heads hold. A configuration handed a join table alone contributes none. Fails on a head that lacks a list of the run edge, the namer dot or the ZWNJ, a label no minted cell carries, a listed cell with a live side facing its boundary, or a run edge's or namer dot's list that is empty although the spec can settle a letter there ([`glyph_lists_reached`]); [`Collection::zwnj_breaks`] refuses an empty list of the ZWNJ's.
    pub fn glyph_breaks(&self, reaches: &[Reach]) -> Result<Breaks, String> {
        let mut breaks = Breaks::default();
        let glyphs = &self.request.kern.kern_glyphs;
        if glyphs.is_empty() {
            return Ok(breaks);
        }
        let names: Vec<&str> = glyphs.iter().map(|(name, _)| name.as_str()).collect();
        let marks = mark_pairs(&names);
        let word = reaches.contains(&Reach::Word);
        let zwnj = reaches.contains(&Reach::Zwnj);
        for (config, table) in self.request.tables.iter().enumerate() {
            let Some(beside) = &table.beside else {
                continue;
            };
            let mut lists: [Vec<usize>; 6] = Default::default();
            for key in GLYPH_BESIDE_ORDER {
                let name = crate::kern_input::BESIDE_KEYS[key];
                let Some(labels) = beside.get(key) else {
                    return Err(format!(
                        "{}'s windows head has no {name}; the tables were written by a crate that predates the cells beside the run edge and the namer dot, so rebuild them (run_build --fresh-tables)",
                        table.config
                    ));
                };
                let before = name.ends_with("before");
                for label in labels {
                    let Some(cell) = self.labels.get(label.as_str()).copied() else {
                        return Err(format!(
                            "{}: the cell {label} is in the windows head's {name}, but no minted glyph is that cell",
                            table.config
                        ));
                    };
                    let (live, facing) = if before {
                        (self.exit_live(cell), "exit")
                    } else {
                        (self.entry_live(cell), "entry")
                    };
                    if live {
                        return Err(format!(
                            "{}: {label} is in the windows head's {name} with a live {facing}; a cell beside a boundary has no live side facing it",
                            table.config
                        ));
                    }
                    lists[key].push(cell);
                }
            }
            let empty: Vec<&str> = self
                .reached
                .iter()
                .filter(|key| lists[**key].is_empty())
                .map(|key| crate::kern_input::BESIDE_KEYS[*key])
                .collect();
            if !empty.is_empty() {
                return Err(format!(
                    "{}'s windows head lists no cell in {}, though the alphabet has letters and a letter settles there; the crate's boundary cells (fold::boundary_cells) missed them, and every pair of a letter and a punctuation mark there would go unkerned",
                    table.config,
                    empty.join(" or ")
                ));
            }
            for (position, name) in names.iter().enumerate() {
                let glyph = self.glyph_cell(position);
                let lowered = *name == NAMER_DOT_LOWERED_GLYPH;
                let (before, after) = if *name == NAMER_DOT_GLYPH || lowered {
                    (NAMER_DOT_BEFORE, NAMER_DOT_AFTER)
                } else {
                    (EDGE_BEFORE, EDGE_AFTER)
                };
                let mut leaders: Vec<usize> = Vec::new();
                let mut followers: Vec<usize> = Vec::new();
                if word {
                    leaders.extend(&lists[before]);
                    followers.extend(
                        lists[after]
                            .iter()
                            .filter(|cell| !lowered || self.shorts.contains(self.rune(**cell))),
                    );
                }
                if zwnj {
                    leaders.extend(&lists[ZWNJ_BEFORE]);
                    if !lowered {
                        followers.extend(&lists[ZWNJ_AFTER]);
                    }
                }
                for cell in leaders {
                    breaks.add((cell, glyph), config);
                }
                for cell in followers {
                    breaks.add((glyph, cell), config);
                }
            }
            if word || zwnj {
                for (lead, follow) in &marks {
                    breaks.add((self.glyph_cell(*lead), self.glyph_cell(*follow)), config);
                }
            }
        }
        if reaches.contains(&Reach::Overlay) {
            for config in &self.overlay {
                for copy in &self.request.ss10 {
                    for (position, name) in names.iter().enumerate() {
                        let glyph = self.glyph_cell(position);
                        breaks.add((copy.source, glyph), *config);
                        if *name != NAMER_DOT_LOWERED_GLYPH
                            || self.shorts.contains(self.rune(copy.source))
                        {
                            breaks.add((glyph, copy.source), *config);
                        }
                    }
                }
                for (lead, follow) in &marks {
                    breaks.add((self.glyph_cell(*lead), self.glyph_cell(*follow)), *config);
                }
            }
        }
        Ok(breaks)
    }

    /// Every break, as the module docstring says: the merged map (the join rows' breaks, then the ZWNJ's, the overlay's and every kern glyph's), and the three by-reach maps (the join rows' breaks with the kern glyphs' beside a letter, the ZWNJ's with theirs across one, and the overlay's with theirs under it). Returns the first failed invariant's message, checked in the module docstring's order.
    pub fn collect(&self) -> Result<Collected, String> {
        let join = self.check_join_rows()?;
        let overlay = self.ss10_breaks()?;
        let zwnj = self.zwnj_breaks()?;
        let glyphs = self.glyph_breaks(&REACHES)?;
        let mut merged = join.clone();
        merged.merge(&zwnj);
        merged.merge(&overlay);
        merged.merge(&glyphs);
        let mut word = join;
        word.merge(&self.glyph_breaks(&[Reach::Word])?);
        let mut across = zwnj;
        across.merge(&self.glyph_breaks(&[Reach::Zwnj])?);
        let mut under = overlay;
        under.merge(&self.glyph_breaks(&[Reach::Overlay])?);
        Ok(Collected {
            merged,
            word,
            zwnj: across,
            overlay: under,
        })
    }
}

/// The distinct configuration lists of an answer, the empty list first.
pub(crate) struct Sets<'a> {
    lists: Vec<&'a [usize]>,
    index: HashMap<&'a [usize], usize>,
}

impl<'a> Sets<'a> {
    pub(crate) fn new() -> Self {
        let mut index = HashMap::default();
        index.insert(&[][..], 0);
        Self {
            lists: vec![&[]],
            index,
        }
    }

    /// The index of `configs` among the lists, adding it when it is new.
    pub(crate) fn of(&mut self, configs: &'a [usize]) -> usize {
        if let Some(position) = self.index.get(configs) {
            return *position;
        }
        self.lists.push(configs);
        self.index.insert(configs, self.lists.len() - 1);
        self.lists.len() - 1
    }
}

/// The `breaks` rows of an answer, each break in the merged map's order, its configuration lists added to `sets`.
pub(crate) fn break_rows<'a>(collected: &'a Collected, sets: &mut Sets<'a>) -> String {
    let mut rows = String::with_capacity(collected.merged.len() * 16);
    for (position, (pair, configs)) in collected.merged.iter().enumerate() {
        let merged = sets.of(configs);
        if position > 0 {
            rows.push(',');
        }
        let _ = write!(rows, "[{},{},{merged}]", pair.0, pair.1);
    }
    rows
}

/// An answer's `configs`, `sets` and `breaks`, with the object left open, so `resolve-kern` can add its resolution after them ([`crate::kern_pairs::answer`]).
pub(crate) fn open_answer(configs: &[String], sets: &Sets<'_>, rows: &str) -> String {
    let mut out = String::with_capacity(rows.len() + 1024);
    out.push_str("{\"configs\":[");
    for (position, config) in configs.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        escape_into(&mut out, config);
    }
    out.push_str("],\"sets\":[");
    for (position, list) in sets.lists.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        out.push('[');
        for (item, config) in list.iter().enumerate() {
            if item > 0 {
                out.push(',');
            }
            let _ = write!(out, "{config}");
        }
        out.push(']');
    }
    out.push_str("],\"breaks\":[");
    out.push_str(rows);
    out.push(']');
    out
}

/// The answer line for an invariant that fails: `{"internal":…}` with the message `kern.KernInternalError` carries.
pub fn internal_answer(message: &str) -> String {
    format!("{{\"internal\":{}}}", json_string(message))
}

#[cfg(test)]
mod tests {
    use std::rc::Rc;

    use super::*;
    use crate::fold::JoinRow;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_input::fixtures::{beside, cell, payload, request, table};
    use crate::kern_input::parse_request;

    const RUNES: [&str; 3] = ["qsIt", "qsNo", "qsTea"];
    const IT: usize = 0;
    const IT_EN: usize = 1;
    const NO: usize = 3;
    const TEA: usize = 4;

    /// The minted cells every test's request lists, in this order: ·It with no live side (`IT`), entered at the baseline (`IT_EN`) and exiting at it (labeled `qsIt.ex`), ·No (`NO`), and ·Tea with no live side (`TEA`) and entered at the baseline (labeled `qsTea.en`).
    fn minted() -> Vec<String> {
        vec![
            cell("qsIt", "sole", None, None, "qsIt"),
            cell("qsIt", "sole", Some("baseline"), None, "qsIt.en"),
            cell("qsIt", "sole", None, Some("baseline"), "qsIt.ex"),
            cell("qsNo", "loop", None, None, "qsNo"),
            cell("qsTea", "full", None, None, "qsTea"),
            cell("qsTea", "full", Some("baseline"), None, "qsTea.en"),
        ]
    }

    fn joins(config: &str, rows: &[(&str, &str, &str)]) -> JoinTable {
        JoinTable {
            config: config.to_owned(),
            rows: rows
                .iter()
                .map(|(left, right, junction)| JoinRow {
                    left: Rc::from(*left),
                    right: Rc::from(*right),
                    junction: (*junction).to_owned(),
                    extension: 0,
                })
                .collect(),
        }
    }

    /// Beside lists for every key, all empty but the ones given as `(position, labels)`.
    fn lists(given: &[(usize, &[&str])]) -> String {
        let mut all: [Option<&[&str]>; 6] = [Some(&[]); 6];
        for (position, labels) in given {
            all[*position] = Some(*labels);
        }
        beside(all)
    }

    /// A spec, a request over [`minted`] and the given kern glyphs, tables (each a join table and its beside JSON), realized cells and ss10 copies, and the join tables.
    struct World {
        index: SpecIndex,
        request: KernRequest,
        joins: Vec<JoinTable>,
    }

    impl World {
        fn new(
            dump: &str,
            glyphs: &[&str],
            tables: Vec<(JoinTable, String)>,
            realized: &[String],
            ss10: &[(&str, usize)],
        ) -> Self {
            let index = spec_fixtures::index_of(dump);
            let runes: Vec<&str> = index
                .runes()
                .iter()
                .map(|(name, _)| index.resolve(*name))
                .collect();
            let entries: Vec<String> = tables
                .iter()
                .map(|(joins, lists)| {
                    table(&joins.config, &format!("joins-{}.tsv", joins.config), lists)
                })
                .collect();
            let text = request(
                &payload(&runes, glyphs),
                &minted(),
                realized,
                &entries,
                ss10,
            );
            let request = parse_request(&text).expect("the test's request parses");
            Self {
                index,
                request,
                joins: tables.into_iter().map(|(joins, _)| joins).collect(),
            }
        }

        fn kern(tables: Vec<(JoinTable, String)>) -> Self {
            Self::new(&spec_fixtures::kern_dump(true), &[], tables, &[], &[])
        }

        fn collection(&self) -> Collection<'_> {
            Collection::new(&self.index, &self.request, &self.joins).expect("the request fits")
        }
    }

    fn pairs(breaks: &Breaks) -> Vec<(Pair, Vec<usize>)> {
        breaks
            .iter()
            .map(|(pair, configs)| (pair, configs.to_vec()))
            .collect()
    }

    /// A break row is a break in each configuration whose table holds it, in table order, and a join row is none.
    #[test]
    fn a_break_row_breaks_in_every_configuration_that_holds_it_and_a_join_row_in_none() {
        let rows = [
            ("qsIt", "qsTea", "break"),
            ("qsIt.ex", "qsTea.en", "baseline"),
        ];
        let world = World::kern(vec![
            (joins("default", &rows), "null".to_owned()),
            (joins("ss03", &rows[..1]), "null".to_owned()),
        ]);
        let breaks = world.collection().check_join_rows().expect("the rows hold");
        assert_eq!(pairs(&breaks), [((IT, TEA), vec![0, 1])]);
    }

    /// A break whose left cell has a live exit, a join whose left cell has none, and a row naming a label no minted cell carries each fail with the message `kern.KernInternalError` carries.
    #[test]
    fn a_row_that_breaks_the_invariant_or_names_no_minted_cell_is_named() {
        let failed = |row: (&str, &str, &str)| {
            World::kern(vec![(joins("default", &[row]), "null".to_owned())])
                .collection()
                .check_join_rows()
                .expect_err("the row fails")
        };
        assert_eq!(
            failed(("qsIt.ex", "qsTea", "break")),
            "default join row qsIt.ex\tqsTea\tbreak: a row is a break exactly when its left cell has no live exit and its right cell has no live entry"
        );
        assert!(failed(("qsIt", "qsTea.en", "baseline")).contains("exactly when"));
        assert!(failed(("qsIt.ex", "qsTea", "baseline")).contains("exactly when"));
        assert_eq!(
            failed(("qsIt", "qsTea.nope", "break")),
            "default join row qsIt | qsTea.nope: no minted glyph is the cell qsTea.nope"
        );
    }

    /// Every cell a head lists before a ZWNJ meets every cell it lists after one, in label order, and a configuration handed a join table alone adds none.
    #[test]
    fn every_cell_before_a_zwnj_meets_every_cell_after_one() {
        let world = World::kern(vec![
            (
                joins("default", &[]),
                lists(&[(ZWNJ_BEFORE, &["qsIt", "qsNo"]), (ZWNJ_AFTER, &["qsTea"])]),
            ),
            (joins("ss03", &[]), "null".to_owned()),
        ]);
        let breaks = world.collection().zwnj_breaks().expect("the head holds");
        assert_eq!(pairs(&breaks), [((IT, TEA), vec![0]), ((NO, TEA), vec![0])]);
    }

    /// A head with no ZWNJ lists, one listing none on a side while a letter can settle there, a label no minted cell carries, and a cell with a live side facing the ZWNJ each fail; an empty side stands when no letter can settle beside a ZWNJ.
    #[test]
    fn a_head_whose_zwnj_cells_cannot_be_right_is_named() {
        let failed = |dump: &str, beside: String| {
            World::new(dump, &[], vec![(joins("default", &[]), beside)], &[], &[])
                .collection()
                .zwnj_breaks()
        };
        let reachable = spec_fixtures::kern_dump(true);
        let unreachable = spec_fixtures::kern_dump(false);
        let mut none: [Option<&[&str]>; 6] = [Some(&[]); 6];
        none[ZWNJ_AFTER] = None;
        assert_eq!(
            failed(&reachable, beside(none)).expect_err("no list"),
            "default's windows head lists no ZWNJ cells; the tables were written by a crate that predates them, so rebuild them (run_build --fresh-tables)"
        );
        let both = failed(&reachable, lists(&[])).expect_err("both empty");
        assert!(
            both.starts_with(
                "default's windows head lists no cell before and after a ZWNJ, though"
            ),
            "{both}"
        );
        let after =
            failed(&reachable, lists(&[(ZWNJ_BEFORE, &["qsIt"])])).expect_err("after empty");
        assert!(
            after.starts_with("default's windows head lists no cell after a ZWNJ"),
            "{after}"
        );
        assert!(
            failed(&unreachable, lists(&[]))
                .expect("no letter can settle there")
                .is_empty()
        );
        assert_eq!(
            failed(
                &reachable,
                lists(&[(ZWNJ_BEFORE, &["qsIt.nope"]), (ZWNJ_AFTER, &["qsTea"])])
            )
            .expect_err("unknown label"),
            "default: the cell qsIt.nope settles before a ZWNJ, but no minted glyph is that cell"
        );
        assert_eq!(
            failed(
                &reachable,
                lists(&[(ZWNJ_BEFORE, &["qsIt.ex"]), (ZWNJ_AFTER, &["qsTea"])])
            )
            .expect_err("live exit"),
            "default: qsIt.ex settles before a ZWNJ with a live exit; a ZWNJ is a boundary, so a cell beside one has no live side facing it"
        );
        assert!(
            failed(
                &reachable,
                lists(&[(ZWNJ_BEFORE, &["qsIt"]), (ZWNJ_AFTER, &["qsTea.en"])])
            )
            .expect_err("live entry")
            .contains("settles after a ZWNJ with a live entry")
        );
    }

    /// Under each overlay configuration, in sorted order, every ordered pair of the letters' source cells breaks, a realized source among them; with no overlay configuration there are none.
    #[test]
    fn under_the_overlay_every_ordered_pair_of_letters_breaks() {
        let realized = [cell("qsNo", "flipped", None, None, "qsNo.flipped")];
        let world = World::new(
            &spec_fixtures::kern_dump(true),
            &[],
            vec![(joins("default", &[]), "null".to_owned())],
            &realized,
            &[("qsIt.ss10", IT), ("qsNo.ss10", 6)],
        );
        let collection = world.collection();
        assert_eq!(collection.configs(), ["default", "ss10", "ss12"]);
        let breaks = collection.ss10_breaks().expect("no source has a live side");
        assert_eq!(
            pairs(&breaks),
            [
                ((IT, IT), vec![1, 2]),
                ((IT, 6), vec![1, 2]),
                ((6, IT), vec![1, 2]),
                ((6, 6), vec![1, 2]),
            ]
        );
        let plain = World::new(&spec_fixtures::mini_dump(), &[], Vec::new(), &[], &[]);
        assert!(overlay_configs(&plain.index).is_empty());
    }

    /// An ss10 copy whose source cell has a live side fails, naming the copy and the cell's label.
    #[test]
    fn a_copy_of_a_cell_with_a_live_side_is_named() {
        let world = World::new(
            &spec_fixtures::kern_dump(true),
            &[],
            Vec::new(),
            &[],
            &[("qsIt.ss10", IT_EN)],
        );
        assert_eq!(
            world.collection().ss10_breaks().expect_err("a live entry"),
            "qsIt.ss10 copies qsIt.en, which has a live side; an ss10 copy kerns as its source cell only when that cell has neither"
        );
    }

    const MARKS: [&str; 3] = ["period", "periodcentered", "periodcentered.lowered"];

    /// The kern glyphs sit after the six minted cells: the period at 6, the namer dot at 7, the lowered dot at 8.
    const PERIOD: usize = 6;
    const DOT: usize = 7;
    const LOWERED: usize = 8;

    fn marked(beside: String, ss10: &[(&str, usize)]) -> World {
        World::new(
            &spec_fixtures::kern_dump(true),
            &MARKS,
            vec![(joins("default", &[]), beside)],
            &[],
            ss10,
        )
    }

    /// A mark follows each cell before the run edge and leads each after it, the namer dot's glyphs stand beside the namer dot's cells instead, the lowered dot leading only the `shorts` runes' cells, every mark meets every mark but the lowered dot leads none, and across a ZWNJ each mark stands beside the ZWNJ's cells, the lowered dot leading none of them.
    #[test]
    fn a_mark_stands_beside_the_cells_its_boundary_lists() {
        let world = marked(
            lists(&[
                (EDGE_BEFORE, &["qsNo"]),
                (EDGE_AFTER, &["qsTea"]),
                (NAMER_DOT_BEFORE, &["qsTea"]),
                (NAMER_DOT_AFTER, &["qsIt", "qsNo"]),
                (ZWNJ_BEFORE, &["qsIt"]),
                (ZWNJ_AFTER, &["qsIt"]),
            ]),
            &[],
        );
        let collection = world.collection();
        let word = collection
            .glyph_breaks(&[Reach::Word])
            .expect("the head holds");
        let found: Vec<Pair> = word.iter().map(|(pair, _)| pair).collect();
        assert_eq!(
            found,
            [
                (NO, PERIOD),
                (PERIOD, TEA),
                (TEA, DOT),
                (DOT, IT),
                (DOT, NO),
                (TEA, LOWERED),
                (LOWERED, IT),
                (PERIOD, PERIOD),
                (PERIOD, DOT),
                (PERIOD, LOWERED),
                (DOT, PERIOD),
                (DOT, DOT),
                (DOT, LOWERED),
            ]
        );
        let across: Vec<Pair> = collection
            .glyph_breaks(&[Reach::Zwnj])
            .expect("the head holds")
            .iter()
            .map(|(pair, _)| pair)
            .collect();
        assert_eq!(
            &across[..5],
            [
                (IT, PERIOD),
                (PERIOD, IT),
                (IT, DOT),
                (DOT, IT),
                (IT, LOWERED)
            ]
        );
        assert!(!across.contains(&(LOWERED, IT)));
        assert_eq!(across.len(), 5 + 6, "and the six mark pairs");
    }

    /// Under the overlay every source cell meets every mark, the lowered dot leading the `shorts` runes' cells alone, and the marks meet as they do in a text, under each overlay configuration.
    #[test]
    fn under_the_overlay_every_letter_meets_every_mark() {
        let world = marked(
            lists(&[
                (EDGE_BEFORE, &["qsIt"]),
                (EDGE_AFTER, &["qsTea"]),
                (NAMER_DOT_BEFORE, &["qsIt"]),
                (NAMER_DOT_AFTER, &["qsTea"]),
                (ZWNJ_BEFORE, &["qsIt"]),
                (ZWNJ_AFTER, &["qsTea"]),
            ]),
            &[("qsIt.ss10", IT), ("qsNo.ss10", NO)],
        );
        let collection = world.collection();
        let breaks = collection
            .glyph_breaks(&[Reach::Overlay])
            .expect("the head holds");
        let found: Vec<(Pair, Vec<usize>)> = pairs(&breaks);
        assert!(found.iter().all(|(_, configs)| *configs == [1, 2]));
        let pairs: Vec<Pair> = found.iter().map(|(pair, _)| *pair).collect();
        assert_eq!(
            &pairs[..11],
            [
                (IT, PERIOD),
                (PERIOD, IT),
                (IT, DOT),
                (DOT, IT),
                (IT, LOWERED),
                (LOWERED, IT),
                (NO, PERIOD),
                (PERIOD, NO),
                (NO, DOT),
                (DOT, NO),
                (NO, LOWERED),
            ]
        );
        assert!(!pairs.contains(&(LOWERED, NO)));
        assert_eq!(pairs.len(), 11 + 6);
    }

    /// A request with no kern glyph has no glyph breaks, whatever its heads list; with one, a head that lacks the run edge's list, a label no minted cell carries, a cell listed beside a boundary with a live side facing it, and a list with no cell where a letter can settle each fail.
    #[test]
    fn a_head_whose_edge_cells_cannot_be_right_is_named() {
        let mut no_edge: [Option<&[&str]>; 6] = [Some(&[]); 6];
        no_edge[EDGE_BEFORE] = None;
        let bare = World::kern(vec![(joins("default", &[]), beside(no_edge))]);
        assert!(
            bare.collection()
                .glyph_breaks(&REACHES)
                .expect("no marks")
                .is_empty()
        );
        assert_eq!(
            marked(beside(no_edge), &[])
                .collection()
                .glyph_breaks(&REACHES)
                .expect_err("no edge list"),
            "default's windows head has no edge_before; the tables were written by a crate that predates the cells beside the run edge and the namer dot, so rebuild them (run_build --fresh-tables)"
        );
        assert_eq!(
            marked(lists(&[(EDGE_AFTER, &["qsTea.nope"])]), &[])
                .collection()
                .glyph_breaks(&REACHES)
                .expect_err("unknown label"),
            "default: the cell qsTea.nope is in the windows head's edge_after, but no minted glyph is that cell"
        );
        assert_eq!(
            marked(lists(&[(NAMER_DOT_BEFORE, &["qsIt.ex"])]), &[])
                .collection()
                .glyph_breaks(&REACHES)
                .expect_err("live exit"),
            "default: qsIt.ex is in the windows head's namer_dot_before with a live exit; a cell beside a boundary has no live side facing it"
        );
        assert_eq!(
            marked(
                lists(&[(EDGE_BEFORE, &["qsIt"]), (NAMER_DOT_AFTER, &["qsTea"])]),
                &[]
            )
            .collection()
            .glyph_breaks(&REACHES)
            .expect_err("two empty lists"),
            "default's windows head lists no cell in edge_after or namer_dot_before, though the alphabet has letters and a letter settles there; the crate's boundary cells (fold::boundary_cells) missed them, and every pair of a letter and a punctuation mark there would go unkerned"
        );
        assert!(
            World::new(
                &spec_fixtures::kern_dump(false),
                &MARKS,
                vec![(joins("default", &[]), lists(&[]))],
                &[],
                &[],
            )
            .collection()
            .glyph_breaks(&[Reach::Zwnj])
            .is_ok(),
            "no letter can settle beside a boundary in a spec whose runes have no code point"
        );
    }

    #[test]
    fn the_lowered_dot_leads_no_mark_and_follows_every_one() {
        let names = ["period", NAMER_DOT_LOWERED_GLYPH, "quotedblleft"];
        let found = mark_pairs(&names);
        assert_eq!(found.len(), 6);
        assert!(found.iter().all(|(lead, _)| *lead != 1));
        assert!((0..3).all(|lead| lead == 1 || found.contains(&(lead, 1))));
    }

    #[test]
    fn a_letter_can_settle_beside_a_zwnj_only_with_the_token_and_a_letter() {
        assert!(zwnj_reachable(&spec_fixtures::index_of(
            &spec_fixtures::kern_dump(true)
        )));
        assert!(!zwnj_reachable(&spec_fixtures::index_of(
            &spec_fixtures::kern_dump(false)
        )));
        assert!(
            !zwnj_reachable(&spec_fixtures::mini()),
            "the mini fixture's runes have no code point"
        );
    }

    /// The merged map holds the join rows' breaks first, then the ZWNJ's, the overlay's and the kern glyphs', and a break keeps its configurations in the order they reached it, so one that breaks in `ss03`'s rows and across a ZWNJ in `default` lists `ss03` first. Each by-reach map holds only its reach's breaks.
    #[test]
    fn the_merged_breaks_keep_the_order_they_are_found_in() {
        let across = |before| {
            lists(&[
                (ZWNJ_BEFORE, before),
                (ZWNJ_AFTER, &["qsTea"]),
                (EDGE_BEFORE, &["qsTea"]),
                (EDGE_AFTER, &["qsTea"]),
                (NAMER_DOT_BEFORE, &["qsTea"]),
                (NAMER_DOT_AFTER, &["qsTea"]),
            ])
        };
        let world = World::new(
            &spec_fixtures::kern_dump(true),
            &["period"],
            vec![
                (joins("default", &[]), across(&["qsIt"])),
                (
                    joins("ss03", &[("qsIt", "qsTea", "break")]),
                    across(&["qsNo"]),
                ),
            ],
            &[],
            &[("qsTea.ss10", TEA)],
        );
        let collection = world.collection();
        assert_eq!(collection.configs(), ["default", "ss03", "ss10", "ss12"]);
        let collected = collection.collect().expect("every invariant holds");
        let merged = pairs(&collected.merged);
        assert_eq!(merged[0], ((IT, TEA), vec![1, 0]), "ss03 first");
        assert_eq!(merged[1], ((NO, TEA), vec![1]));
        assert_eq!(merged[2], ((TEA, TEA), vec![2, 3]));
        let glyph = 6;
        assert_eq!(
            merged[3],
            ((TEA, glyph), vec![0, 1, 2, 3]),
            "the run edge's cells beside the period, which the overlay's meets too"
        );
        assert_eq!(
            merged[4],
            ((IT, glyph), vec![0]),
            "then the ZWNJ's cells beside the period"
        );
        assert_eq!(collected.word.get((IT, TEA)), Some(&[1][..]));
        assert_eq!(collected.zwnj.get((IT, TEA)), Some(&[0][..]));
        assert_eq!(collected.overlay.get((IT, TEA)), None);
        assert_eq!(collected.overlay.get((TEA, glyph)), Some(&[2, 3][..]));
        assert_eq!(collected.word.get((glyph, glyph)), Some(&[0, 1][..]));
        assert_eq!(
            collected.merged.len(),
            collected
                .merged
                .iter()
                .filter(|(pair, _)| collected.word.get(*pair).is_some()
                    || collected.zwnj.get(*pair).is_some()
                    || collected.overlay.get(*pair).is_some())
                .count(),
            "every break is reached somehow"
        );
    }

    /// With a join row, an ss10 source and a ZWNJ cell all broken, the join row is the one reported, and with the row fixed the ss10 source is, before the ZWNJ cell: the module docstring's order.
    #[test]
    fn the_first_failed_invariant_is_reported_in_resolve_s_order() {
        let collected = |rows: &[(&str, &str, &str)], ss10: &[(&str, usize)]| {
            World::new(
                &spec_fixtures::kern_dump(true),
                &[],
                vec![(
                    joins("default", rows),
                    lists(&[(ZWNJ_BEFORE, &["qsIt.ex"]), (ZWNJ_AFTER, &["qsTea"])]),
                )],
                &[],
                ss10,
            )
            .collection()
            .collect()
            .expect_err("an invariant fails")
        };
        assert!(
            collected(&[("qsIt.ex", "qsTea", "break")], &[("qsIt.ss10", IT_EN)])
                .contains("join row")
        );
        assert!(collected(&[], &[("qsIt.ss10", IT_EN)]).contains("copies qsIt.en"));
        assert!(collected(&[], &[]).contains("settles before a ZWNJ"));
    }

    /// An answer opens with the configurations, each distinct configuration list once with the empty list first, and each break as its two cells and the index of its configuration list; an internal error is its message.
    #[test]
    fn the_answer_names_each_configuration_list_once() {
        let world = World::new(
            &spec_fixtures::kern_dump(true),
            &[],
            vec![(
                joins("default", &[("qsIt", "qsTea", "break")]),
                lists(&[(ZWNJ_BEFORE, &["qsIt"]), (ZWNJ_AFTER, &["qsTea"])]),
            )],
            &[],
            &[("qsNo.ss10", NO)],
        );
        let collection = world.collection();
        let collected = collection.collect().expect("every invariant holds");
        let mut sets = Sets::new();
        let rows = break_rows(&collected, &mut sets);
        assert_eq!(
            open_answer(collection.configs(), &sets, &rows),
            r#"{"configs":["default","ss10","ss12"],"sets":[[],[0],[1,2]],"breaks":[[0,4,1],[3,3,2]]"#
        );
        assert_eq!(
            internal_answer("default join row a\tb\tbreak: x"),
            r#"{"internal":"default join row a\tb\tbreak: x"}"#
        );
    }

    /// A request whose kern blocks name other runes than the spec models, a join table of another configuration than its entry names, or an ss10 copy of a rune the spec does not model does not fit.
    #[test]
    fn a_request_that_does_not_fit_its_spec_or_tables_is_refused() {
        let index = spec_fixtures::index_of(&spec_fixtures::kern_dump(true));
        let fits =
            |runes: &[&str], joins: Vec<JoinTable>, realized: &[String], ss10: &[(&str, usize)]| {
                let tables: Vec<String> = joins
                    .iter()
                    .map(|_| table("default", "joins.tsv", "null"))
                    .collect();
                let request = parse_request(&request(
                    &payload(runes, &[]),
                    &minted(),
                    realized,
                    &tables,
                    ss10,
                ))
                .expect("it parses");
                Collection::new(&index, &request, &joins).map(|_| ())
            };
        assert!(fits(&RUNES, vec![joins("default", &[])], &[], &[]).is_ok());
        assert!(
            fits(&["qsNo", "qsIt", "qsTea"], Vec::new(), &[], &[])
                .unwrap_err()
                .contains("kern blocks are the runes")
        );
        assert_eq!(
            fits(&RUNES, vec![joins("ss03", &[])], &[], &[]).unwrap_err(),
            "joins.tsv: the join table is ss03's, where the request names it default's"
        );
        let stray = [cell("qsPea", "half", None, None, "qsPea")];
        assert!(
            fits(&RUNES, Vec::new(), &stray, &[("qsPea.ss10", 6)])
                .unwrap_err()
                .contains("which the spec does not model")
        );
    }
}
