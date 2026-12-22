//! The kern inventory's witness search: for every facing pair and every joined group, a witness, a real text whose settlement puts one of its member cell pairs side by side, settled through the kernel, so no text is in the inventory that the kernel has not settled to the cells it shows. `kern-inventory` runs [`find_witnesses`] over the resolution `resolve-kern` makes ([`crate::kern_pairs`]) and writes the document [`crate::kern_document`] lays out; `engine/pipeline/kern_inventory.py` hands it the Manual's words, each kern glyph's code point and the stamp, and checks and writes the document.
//!
//! **Witnesses.** [`find_witnesses`] tries, in order:
//!
//! 1. The Manual's words, every run of Quikscript letters in the Manual pages whose letters the alphabet has (`words` in engine/build-rs/src/kern_inventory/manual_words.rs), settled under `default`. Every such word is in the inventory whether or not it witnesses anything, because the view lists the Manual's words that hold a pair.
//! 2. The two letters alone, in each configuration that reaches the pair. Under `default` every rune pair's two letters are settled, because a rune pair's representative facing pair is the one its two letters settle to under `default` when they break there (the `representative` of [`Witnesses`]), drawn as the two cells they settle to, and otherwise the one with the most member cell pairs. Two rune pairs can be typed with the same letters (·Out before ·Tea+Oy and ·Out+Tea before ·Oy), and each reads that one settlement for itself.
//! 3. One letter of context on each side, from the configuration's join rows: a letter whose cell comes before the leading cell, a letter whose cell follows the following one, or both, in widening rounds ([`CONTEXT_WIDTHS`]) over the first members of each pair still waiting ([`CONTEXT_MEMBERS`]).
//! 4. For a pair a ZWNJ reaches and the steps above did not witness, a word that ends in the leading cell before a ZWNJ and a word that starts with the following cell after one, found the same way, then settled again as one text. A ZWNJ hides each side from the other, so the composed text settles to both.
//!
//!    When the tables hold [`crate::every_set::TOKEN`]'s, which covers every combination of the stylistic sets and is no configuration, a pair or a joined group that table reaches and no configuration's does is looked for under the combinations with no table of their own ([`combinations`]), the fewest sets first: steps 2 and 3 after the configurations' own, and step 4 after theirs. The letters of context come from that table's rows, and what a combination's text settles to must be among its breaks and joins. Nothing settles under that table's name.
//! 5. For a pair the ss10 overlay reaches, the two letters under ss10, which settle nothing: each letter is its copy.
//! 6. Otherwise none: the view draws the pair's first member cells side by side and marks the pair as having no witness text. A pair that a break mid-word reaches takes a witness across a ZWNJ or under ss10 only when the earlier steps found it none.
//!
//! **Kern glyphs.** The registry's punctuation marks are runes of the inventory, listed after the letters and flagged `glyph`, each one glyph with one side on each face. A witness text may hold them: [`GlyphSettle`] cuts a text at each mark, since the font settles the letters on either side of one as at a run edge, settles the pieces through the settlement it wraps, and puts the mark's cell between them, and it turns the namer dot's boundary slot into the cell of the glyph the font draws there. The ladder's steps type a mark with its code point (`glyph_codepoints` in engine/build-rs/src/kern_inventory.rs) and are otherwise the letters' own, the lowered namer dot taking a letter after it that the font lowers it before, and the Manual's words keep the marks written against them (`words` in engine/build-rs/src/kern_inventory/manual_words.rs). Two marks meet as two letters do ([`crate::kern_breaks::mark_pairs`]), so the second step types a pair of them as its two characters.
//!
//! **Cells.** The ladder reads a cell by index, as the kern request counts them (the minted cells, the realized ones, then the kern glyphs), and a settled cell the request does not hold takes the next index past them ([`CellSpace`]). A slot of a settled text is a cell or a boundary's label ([`Slot`]).
//!
//! **Settling.** The ladder is generic over [`Settle`], which settles a batch of texts under one configuration, each to its slots or to a refusal. [`WalkSettle`] settles them through the kernel: it reads each text's code points as tokens ([`crate::texts::Tokenizer`]), forms its ligatures against the late-formation guard and settles it front to back through one settled-window walk per configuration ([`crate::walk`]), which it keeps for the run with its window memo, clearing the engine's memos after each batch. The caller names what texts settle under with [`settled_under`]. Every configuration is asked in every step up to the ZWNJ step, so a walk is kept to the end of the ladder. A text with a code point no text can hold or a window the engine refuses is refused, and a formation question the guard cannot answer fails the run. [`CannedSettle`] answers from a canned-answer document instead ([`crate::kern_input::SettleAnswers`]), which is how the tests' stand-in settlers reach the crate. [`GlyphSettle`] wraps either, as **Kern glyphs.** says.
//!
//! **Order.** Every batch is the sorted, distinct set of its texts, offered in that order, and the first text to witness a pair keeps it. The rune pairs the second step types are sorted by their runes' names, the letters of context come in the order each configuration's join rows first name them, and the ZWNJ step keeps the shortest word ending or starting at a member's cell, the first in sorted order among words of one length. `settled` counts the texts of every batch the ladder settles, a text cut at a mark once; a build's `[t] kern_inventory` line reports it.
//!
//! **Failures.** A text that breaks between two cells no facing pair holds or joins two no joined group holds, a boundary other than a ZWNJ in a witness text, and a rune with no code point to type it with are refusals: [`find_witnesses`] returns [`Failure::Refused`] with the message, which `kern-inventory` answers and the build crate (engine/build-rs/src/kern_inventory.rs) ends the build with as `kern_inventory.KernInventoryError`. A settlement that fails, a text the canned answers lack when they say a missing one is an error, and inputs that do not fit together, such as a settled cell no glyph record names, are [`Failure::Fault`], which fails the run.

use std::collections::BTreeMap;
use std::rc::Rc;
use std::time::{Duration, Instant};

use crate::engine::EngineModes;
use crate::every_set;
use crate::fold::JoinTable;
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::kern_breaks::{
    BREAK, Breaks, Collected, NAMER_DOT_GLYPH, NAMER_DOT_LOWERED_GLYPH, Reach, SHORTS_CLASS,
    overlay_configs,
};
use crate::kern_input::{
    AnswerSlot, GlyphRecord, InventoryInput, KernCell, KernRequest, SettleAnswers, Unlisted,
};
use crate::kern_pairs::{BreakList, Resolution, rune_order_key};
use crate::kern_sides::{KERN_GLYPH_STANCE, KernCells, cell_label_of};
use crate::model::Sym;
use crate::texts::Tokenizer;
use crate::types::{CellId, RightToken, TokenKind, adjustment_text, boundary_settled, cell_label};
use crate::walk::Walk;

/// The widths of the context rounds (step 3): how many runes before the leading cell and after the following cell each round tries.
pub const CONTEXT_WIDTHS: [usize; 3] = [2, 6, 20];
/// How many of a waiting pair's member cell pairs each context round tries.
pub const CONTEXT_MEMBERS: usize = 4;
/// How many runes a word that ends or starts at a ZWNJ may take as its one letter of context (step 4).
pub const ZWNJ_CONTEXT_WIDTH: usize = 20;
/// How many of a pair's members across a ZWNJ step 4 tries.
pub const ZWNJ_MEMBERS: usize = 8;
/// The ZWNJ's code point.
pub const ZWNJ: u32 = 0x200C;
/// A settled ZWNJ's label, `settle.cell_label`'s.
pub const ZWNJ_LABEL: &str = "uni200C";
/// A settled namer dot's label.
pub const NAMER_DOT_LABEL: &str = "periodcentered";

/// The step of the ladder that found a text, a [`WitnessText`]'s `source`.
pub const MANUAL: &str = "manual";
pub const LETTERS: &str = "letters";
pub const CONTEXT: &str = "context";
pub const ACROSS_ZWNJ: &str = "zwnj";
pub const SS10: &str = "ss10";
/// What [`Witnesses::sources`] counts a facing pair with no witness text under.
pub const BARE: &str = "bare";

/// The name the inventory gives a reach, `REACHES` in engine/build-rs/src/kern_inventory/inventory_shape.rs: `word`, `zwnj` or `ss10`.
pub fn reach_name(reach: Reach) -> &'static str {
    match reach {
        Reach::Word => "word",
        Reach::Zwnj => "zwnj",
        Reach::Overlay => "ss10",
    }
}

fn reach_slot(reach: Reach) -> usize {
    match reach {
        Reach::Word => 0,
        Reach::Zwnj => 1,
        Reach::Overlay => 2,
    }
}

/// One settled position of a text: a cell, by index ([`CellSpace`]), or a boundary's label (`space`, `uni200C`, `periodcentered`).
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Slot {
    Cell(usize),
    Boundary(Rc<str>),
}

/// Why the ladder or the document stops.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Failure {
    /// `kern_inventory.KernInventoryError`, with its message: `kern-inventory` answers it.
    Refused(String),
    /// A settlement that fails, a text the canned answers lack when they say a missing one is an error, or inputs that do not fit together: `kern-inventory` exits 1.
    Fault(String),
}

/// A text's name in a message: its code points as uppercase hexadecimal of at least four digits, joined by colons.
pub fn text_name(codepoints: &[u32]) -> String {
    let names: Vec<String> = codepoints
        .iter()
        .map(|point| format!("{point:04X}"))
        .collect();
    names.join(":")
}

/// A cell the request does not hold, which a settlement gave.
struct Extra {
    cell: KernCell,
    label: String,
}

/// Every cell the ladder meets, by index: the request's, as [`KernCells`] counts them, then each cell a settlement gave that the request does not hold, in the order first met. Runes, and kern glyphs by name, are interned as small integers in the order the spec lists its runes, then the payload its kern glyphs, then any other first met.
pub struct CellSpace<'r> {
    index: &'r SpecIndex,
    known: KernCells<'r>,
    extras: Vec<Extra>,
    by_cell: HashMap<KernCell, usize>,
    glyphs: HashMap<&'r str, usize>,
    rune_names: Vec<Rc<str>>,
    rune_ids: HashMap<Rc<str>, u32>,
    cell_runes: Vec<u32>,
}

impl<'r> CellSpace<'r> {
    /// The cells of `request`, labeled over `index`'s heights. Fails where [`KernCells::new`] does.
    pub fn new(index: &'r SpecIndex, request: &'r KernRequest) -> Result<Self, String> {
        let known = KernCells::new(index, request)?;
        let mut space = Self {
            index,
            known,
            extras: Vec::new(),
            by_cell: HashMap::default(),
            glyphs: HashMap::default(),
            rune_names: Vec::new(),
            rune_ids: HashMap::default(),
            cell_runes: Vec::new(),
        };
        for (name, _) in index.runes().iter() {
            space.rune_id(index.resolve(*name));
        }
        for (name, _) in &request.kern.kern_glyphs {
            space.rune_id(name);
        }
        for (position, entry) in request.cells.iter().chain(&request.realized).enumerate() {
            space.by_cell.insert(entry.cell.clone(), position);
        }
        let base = request.cells.len() + request.realized.len();
        for (offset, (name, _)) in request.kern.kern_glyphs.iter().enumerate() {
            space.by_cell.insert(glyph_cell(name), base + offset);
            space.glyphs.insert(name.as_str(), base + offset);
        }
        for cell in 0..space.known.len() {
            let rune = space.known.get(cell).rune;
            let id = space.rune_id(rune);
            space.cell_runes.push(id);
        }
        Ok(space)
    }

    fn rune_id(&mut self, name: &str) -> u32 {
        if let Some(id) = self.rune_ids.get(name) {
            return *id;
        }
        let id = u32::try_from(self.rune_names.len()).expect("far fewer runes than four billion");
        let shared: Rc<str> = Rc::from(name);
        self.rune_ids.insert(Rc::clone(&shared), id);
        self.rune_names.push(shared);
        id
    }

    /// The index of `cell`, giving it the next one past every cell held when it is new. Fails when the cell names a height the registry does not declare, which no label can spell.
    pub fn intern(&mut self, cell: KernCell) -> Result<usize, String> {
        if let Some(found) = self.by_cell.get(&cell) {
            return Ok(*found);
        }
        let label = cell_label_of(
            self.index,
            &cell.rune,
            &cell.stance,
            cell.entry.as_deref(),
            cell.exit.as_deref(),
            &cell.adjustments,
        )?;
        let rune = self.rune_id(&cell.rune);
        let at = self.known.len() + self.extras.len();
        self.cell_runes.push(rune);
        self.by_cell.insert(cell.clone(), at);
        self.extras.push(Extra { cell, label });
        Ok(at)
    }

    /// How many cells the request holds: the minted cells, the realized ones and the kern glyphs, each with a glyph record.
    pub fn known(&self) -> usize {
        self.known.len()
    }

    fn extra(&self, cell: usize) -> &Extra {
        &self.extras[cell - self.known.len()]
    }

    /// The cell's rune, or a kern glyph's name.
    pub fn rune(&self, cell: usize) -> &str {
        &self.rune_names[self.cell_runes[cell] as usize]
    }

    /// The cell's rune as its interned integer.
    pub fn rune_of(&self, cell: usize) -> u32 {
        self.cell_runes[cell]
    }

    /// The rune an interned integer names.
    pub fn rune_name(&self, rune: u32) -> &str {
        &self.rune_names[rune as usize]
    }

    /// The interned integer of a rune or a kern glyph by name, interning it when it is new.
    pub fn rune_named(&mut self, name: &str) -> u32 {
        self.rune_id(name)
    }

    pub fn stance(&self, cell: usize) -> &str {
        if cell < self.known.len() {
            self.known.get(cell).stance
        } else {
            &self.extra(cell).cell.stance
        }
    }

    /// The cell's live entry height, `CellId.entry`.
    pub fn entry(&self, cell: usize) -> Option<&str> {
        if cell < self.known.len() {
            self.known.get(cell).entry
        } else {
            self.extra(cell).cell.entry.as_deref()
        }
    }

    /// The cell's live exit height, `CellId.exit`.
    pub fn exit(&self, cell: usize) -> Option<&str> {
        if cell < self.known.len() {
            self.known.get(cell).exit
        } else {
            self.extra(cell).cell.exit.as_deref()
        }
    }

    /// The cell's label, `settle.cell_label`.
    pub fn label(&self, cell: usize) -> &str {
        if cell < self.known.len() {
            &self.known.get(cell).label
        } else {
            &self.extra(cell).label
        }
    }

    /// Whether the cell is a kern glyph's, `model.is_kern_glyph_cell`.
    pub fn glyph(&self, cell: usize) -> bool {
        self.stance(cell) == KERN_GLYPH_STANCE
    }

    /// The cell's glyph record, `None` for a cell the request does not hold.
    pub fn record(&self, cell: usize) -> Option<&'r GlyphRecord> {
        (cell < self.known.len()).then(|| self.known.get(cell).record)
    }

    /// The cell of the kern glyph `name`.
    pub fn kern_glyph(&self, name: &str) -> Option<usize> {
        self.glyphs.get(name).copied()
    }

    /// The spec the cells are labeled over.
    pub fn index(&self) -> &'r SpecIndex {
        self.index
    }
}

/// The cell a kern glyph stands for, `model.kern_glyph_cell`.
fn glyph_cell(name: &str) -> KernCell {
    KernCell {
        rune: name.to_owned(),
        stance: KERN_GLYPH_STANCE.to_owned(),
        entry: None,
        exit: None,
        adjustments: Vec::new(),
    }
}

/// An engine cell by name, as the request names cells.
fn kern_cell_of(index: &SpecIndex, cell: &CellId) -> KernCell {
    KernCell {
        rune: index.resolve(cell.rune).to_owned(),
        stance: index.resolve(cell.stance).to_owned(),
        entry: cell.entry.map(|height| index.resolve(height).to_owned()),
        exit: cell.exit.map(|height| index.resolve(height).to_owned()),
        adjustments: cell
            .adjustments
            .iter()
            .map(|token| adjustment_text(index, *token))
            .collect(),
    }
}

/// The combinations of the stylistic sets a request's tables answer for in the table [`every_set::TOKEN`] alone, each as its `--configs=` token with its sets: every combination of the sets that change a letter ([`every_set::combinations`]) but the ones a table is named for, the fewest sets first. None when the request holds no such table.
pub fn combinations(index: &SpecIndex, request: &KernRequest) -> Vec<(String, Vec<Sym>)> {
    let named = |token: &str| request.tables.iter().any(|table| table.config == token);
    if !named(every_set::TOKEN) {
        return Vec::new();
    }
    every_set::combinations(index)
        .into_iter()
        .filter(|(token, _)| !named(token))
        .collect()
}

/// What the ladder's texts settle under, for [`WalkSettle::new`]: each of the request's configurations with the features `features` reads its token as, and each of its [`combinations`].
pub fn settled_under(
    index: &SpecIndex,
    request: &KernRequest,
    features: impl Fn(&str) -> Result<Vec<Sym>, String>,
) -> Vec<(String, Result<Vec<Sym>, String>)> {
    let configs = request.tables.iter().map(|table| table.config.as_str());
    configs
        .filter(|config| *config != every_set::TOKEN)
        .map(|config| (config.to_owned(), features(config)))
        .chain(
            combinations(index, request)
                .into_iter()
                .map(|(token, sets)| (token, Ok(sets))),
        )
        .collect()
}

/// Settles a batch of texts (code points) under one configuration, each to its slots or to `None` for a refusal. An error fails the run.
pub trait Settle {
    fn settle(
        &mut self,
        cells: &mut CellSpace<'_>,
        texts: &[Vec<u32>],
        config: &str,
    ) -> Result<Vec<Option<Vec<Slot>>>, String>;
}

/// One configuration's walk, made when a batch first settles under it.
struct ConfigWalk<'i> {
    token: String,
    features: Result<Vec<Sym>, String>,
    walk: Option<Walk<'i>>,
    /// The cell index of each settled record the walk's pool holds, by the record's id, once a text has reached it.
    cells: Vec<Option<usize>>,
}

/// The kernel's settlement of a batch, each text read from its code points ([`Tokenizer`]) and formed, labeled and settled front to back through a settled-window walk ([`crate::walk`]), with one walk per configuration kept for the run, so a window two batches share is settled once. After each batch it clears the walk's engine memos ([`Walk::release_engine`]) and keeps its window memo, which holds every window the walk has settled: over the full alphabet that lowers the process's peak resident size by about a third and costs no time, since a later batch meets few windows a fresh settle has to reach beneath.
pub struct WalkSettle<'i> {
    index: &'i SpecIndex,
    modes: EngineModes,
    configs: Vec<ConfigWalk<'i>>,
    tokenizer: Option<Tokenizer>,
    boundaries: HashMap<TokenKind, Rc<str>>,
    raw: Vec<RightToken>,
    formed: Vec<RightToken>,
}

impl<'i> WalkSettle<'i> {
    /// The settlement over `index` in the mode set `modes`, under each configuration of `configs`: its token and the features it resolved to, or the message a batch under it fails with.
    pub fn new(
        index: &'i SpecIndex,
        modes: EngineModes,
        configs: Vec<(String, Result<Vec<Sym>, String>)>,
    ) -> Self {
        Self {
            index,
            modes,
            configs: configs
                .into_iter()
                .map(|(token, features)| ConfigWalk {
                    token,
                    features,
                    walk: None,
                    cells: Vec::new(),
                })
                .collect(),
            tokenizer: None,
            boundaries: HashMap::default(),
            raw: Vec::new(),
            formed: Vec::new(),
        }
    }

    /// Drops the walk of `config`, which no later batch settles under.
    pub fn release(&mut self, config: &str) {
        if let Some(state) = self.configs.iter_mut().find(|state| state.token == config) {
            state.walk = None;
            state.cells = Vec::new();
        }
    }

    /// The cache stats' `[c]` lines of every walk still held ([`Walk::cache_stats`]).
    pub fn cache_stats(&self) -> Vec<String> {
        self.configs
            .iter()
            .filter_map(|state| {
                state
                    .walk
                    .as_ref()
                    .map(|walk| walk.cache_stats(&state.token))
            })
            .flatten()
            .collect()
    }
}

impl<'i> Settle for WalkSettle<'i> {
    fn settle(
        &mut self,
        cells: &mut CellSpace<'_>,
        texts: &[Vec<u32>],
        config: &str,
    ) -> Result<Vec<Option<Vec<Slot>>>, String> {
        let Self {
            index,
            modes,
            configs,
            tokenizer,
            boundaries,
            raw,
            formed,
        } = self;
        let index: &'i SpecIndex = index;
        if tokenizer.is_none() {
            *tokenizer = Some(Tokenizer::new(index)?);
        }
        let tokenizer = tokenizer.as_ref().expect("the tokenizer is made above");
        let state = configs
            .iter_mut()
            .find(|state| state.token == config)
            .ok_or_else(|| format!("no table settles under {config}"))?;
        let ConfigWalk {
            features,
            walk,
            cells: settled_cells,
            ..
        } = state;
        let features = features.as_ref().map_err(Clone::clone)?;
        let walk = walk.get_or_insert_with(|| Walk::new(index, features.clone(), *modes));
        let mut answers = Vec::with_capacity(texts.len());
        for text in texts {
            if !tokenizer.read(text, raw) {
                answers.push(None);
                continue;
            }
            walk.form(raw, formed).map_err(|error| {
                format!("under {config}, the text {}: {error}", text_name(text))
            })?;
            if walk.settle_formed(raw, formed).is_err() {
                answers.push(None);
                continue;
            }
            let mut slots = Vec::with_capacity(formed.len());
            for (token, settled) in formed.iter().zip(walk.stream()) {
                slots.push(match settled {
                    Some(id) => {
                        let position = id.index();
                        if position >= settled_cells.len() {
                            settled_cells.resize(position + 1, None);
                        }
                        let cell = match settled_cells[position] {
                            Some(cell) => cell,
                            None => {
                                let cell =
                                    cells.intern(kern_cell_of(index, &walk.settled(*id).cell))?;
                                settled_cells[position] = Some(cell);
                                cell
                            }
                        };
                        Slot::Cell(cell)
                    }
                    None => Slot::Boundary(Rc::clone(
                        boundaries.entry(token.kind()).or_insert_with(|| {
                            Rc::from(cell_label(
                                index,
                                &boundary_settled(index.vocab(), token.kind()).cell,
                            ))
                        }),
                    )),
                });
            }
            answers.push(Some(slots));
        }
        walk.release_engine();
        Ok(answers)
    }
}

/// The answers of a canned-answer document, which a test hands `kern-inventory` in place of the kernel: each text's answer under a configuration it names, else its answer under every configuration, else a refusal or an error, as the document's `unlisted` says.
pub struct CannedSettle {
    unlisted: Unlisted,
    any: HashMap<Vec<u32>, Option<Vec<Slot>>>,
    under: HashMap<String, HashMap<Vec<u32>, Option<Vec<Slot>>>>,
}

impl CannedSettle {
    /// The answers of `answers`, their cells read into `cells`. Fails on a cell that names a height the registry does not declare.
    pub fn new(answers: SettleAnswers, cells: &mut CellSpace<'_>) -> Result<Self, String> {
        let mut canned = Self {
            unlisted: answers.unlisted,
            any: HashMap::default(),
            under: HashMap::default(),
        };
        for answer in answers.answers {
            let slots = match answer.slots {
                None => None,
                Some(slots) => {
                    let mut found = Vec::with_capacity(slots.len());
                    for slot in slots {
                        found.push(match slot {
                            AnswerSlot::Cell(cell) => Slot::Cell(cells.intern(cell)?),
                            AnswerSlot::Boundary(label) => Slot::Boundary(Rc::from(label)),
                        });
                    }
                    Some(found)
                }
            };
            match answer.config {
                Some(config) => {
                    canned
                        .under
                        .entry(config)
                        .or_default()
                        .insert(answer.text, slots);
                }
                None => {
                    canned.any.insert(answer.text, slots);
                }
            }
        }
        Ok(canned)
    }
}

impl Settle for CannedSettle {
    fn settle(
        &mut self,
        _cells: &mut CellSpace<'_>,
        texts: &[Vec<u32>],
        config: &str,
    ) -> Result<Vec<Option<Vec<Slot>>>, String> {
        texts
            .iter()
            .map(|text| {
                let found = self
                    .under
                    .get(config)
                    .and_then(|answers| answers.get(text.as_slice()))
                    .or_else(|| self.any.get(text.as_slice()));
                match (found, self.unlisted) {
                    (Some(answer), _) => Ok(answer.clone()),
                    (None, Unlisted::Refused) => Ok(None),
                    (None, Unlisted::Error) => Err(format!(
                        "the canned answers hold no answer for the text {} under {config}",
                        text_name(text)
                    )),
                }
            })
            .collect()
    }
}

/// The predicate class [`SHORTS_CLASS`]'s runes, the ones the font lowers the namer dot before.
fn shorts_of(index: &SpecIndex) -> HashSet<String> {
    index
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
        .unwrap_or_default()
}

/// One part of a text cut at its marks: a piece of letters and boundaries, or a mark's cell.
enum Part {
    Piece(Vec<u32>),
    Glyph(usize),
}

/// A settlement over texts that may hold kern glyphs, built on one that knows letters and boundaries alone, as **Kern glyphs.** in the module doc says. With no kern glyph it hands every batch to the settlement it wraps. Otherwise it cuts each text at each mark but the namer dot's two glyphs (a later mark taking a code point an earlier one has), settles the distinct pieces in sorted order, puts each mark's cell between its neighbors' slots, refuses a text with a refused piece, and turns each namer dot slot into the lowered dot's cell before a letter of a rune in [`SHORTS_CLASS`] that no ZWNJ or mark separates from it, and into the namer dot's cell otherwise.
pub struct GlyphSettle<S> {
    inner: S,
    marked: bool,
    cut_at: HashMap<u32, usize>,
    dot: Option<usize>,
    lowered: Option<usize>,
    shorts: HashSet<String>,
}

impl<S: Settle> GlyphSettle<S> {
    /// The settlement over `inner` for the kern glyphs of `request`, each typed with its code point in `marks`.
    pub fn new(
        inner: S,
        request: &KernRequest,
        cells: &CellSpace<'_>,
        marks: &[(String, u32)],
    ) -> Self {
        let mut cut_at: HashMap<u32, usize> = HashMap::default();
        for (name, point) in marks {
            if name != NAMER_DOT_GLYPH
                && name != NAMER_DOT_LOWERED_GLYPH
                && let Some(cell) = cells.kern_glyph(name)
            {
                cut_at.insert(*point, cell);
            }
        }
        Self {
            inner,
            marked: !request.kern.kern_glyphs.is_empty(),
            cut_at,
            dot: cells.kern_glyph(NAMER_DOT_GLYPH),
            lowered: cells.kern_glyph(NAMER_DOT_LOWERED_GLYPH),
            shorts: shorts_of(cells.index()),
        }
    }

    /// The settlement it wraps.
    pub fn into_inner(self) -> S {
        self.inner
    }

    fn dots(&self, cells: &CellSpace<'_>, slots: Vec<Slot>) -> Vec<Slot> {
        let Some(dot) = self.dot else {
            return slots;
        };
        let mut found = Vec::with_capacity(slots.len());
        for (position, slot) in slots.iter().enumerate() {
            match slot {
                Slot::Boundary(label) if &**label == NAMER_DOT_LABEL => {
                    let lowers = match (self.lowered, slots.get(position + 1)) {
                        (Some(lowered), Some(Slot::Cell(after)))
                            if !cells.glyph(*after) && self.shorts.contains(cells.rune(*after)) =>
                        {
                            Some(lowered)
                        }
                        _ => None,
                    };
                    found.push(Slot::Cell(lowers.unwrap_or(dot)));
                }
                _ => found.push(slot.clone()),
            }
        }
        found
    }
}

impl<S: Settle> Settle for GlyphSettle<S> {
    fn settle(
        &mut self,
        cells: &mut CellSpace<'_>,
        texts: &[Vec<u32>],
        config: &str,
    ) -> Result<Vec<Option<Vec<Slot>>>, String> {
        if !self.marked {
            return self.inner.settle(cells, texts, config);
        }
        let mut plans: Vec<Vec<Part>> = Vec::with_capacity(texts.len());
        for text in texts {
            let mut parts = Vec::new();
            let mut piece = Vec::new();
            for point in text {
                match self.cut_at.get(point) {
                    Some(cell) => {
                        if !piece.is_empty() {
                            parts.push(Part::Piece(std::mem::take(&mut piece)));
                        }
                        parts.push(Part::Glyph(*cell));
                    }
                    None => piece.push(*point),
                }
            }
            if !piece.is_empty() {
                parts.push(Part::Piece(piece));
            }
            plans.push(parts);
        }
        let mut pieces: Vec<Vec<u32>> = plans
            .iter()
            .flatten()
            .filter_map(|part| match part {
                Part::Piece(piece) => Some(piece.clone()),
                Part::Glyph(_) => None,
            })
            .collect();
        pieces.sort_unstable();
        pieces.dedup();
        let settled: Vec<Option<Vec<Slot>>> = if pieces.is_empty() {
            Vec::new()
        } else {
            self.inner.settle(cells, &pieces, config)?
        };
        if settled.len() != pieces.len() {
            return Err(format!(
                "a settlement answered {} of {} pieces",
                settled.len(),
                pieces.len()
            ));
        }
        let mut results = Vec::with_capacity(plans.len());
        for parts in plans {
            let mut slots: Vec<Slot> = Vec::new();
            let mut refused = false;
            for part in parts {
                match part {
                    Part::Glyph(cell) => slots.push(Slot::Cell(cell)),
                    Part::Piece(piece) => {
                        let at = pieces
                            .binary_search(&piece)
                            .expect("every piece is among the pieces settled");
                        match &settled[at] {
                            Some(found) => slots.extend(found.iter().cloned()),
                            None => {
                                refused = true;
                                break;
                            }
                        }
                    }
                }
            }
            results.push((!refused).then(|| self.dots(cells, slots)));
        }
        Ok(results)
    }
}

/// What the ladder reads: the spec, the kern request and its inventory section, each table's join rows in request order, the collection's configurations (the tables', then each overlay's), the breaks and the resolution over them.
pub struct Ladder<'a> {
    pub index: &'a SpecIndex,
    pub request: &'a KernRequest,
    pub inventory: &'a InventoryInput,
    pub joins: &'a [JoinTable],
    pub configs: &'a [String],
    pub collected: &'a Collected,
    pub resolution: &'a Resolution,
}

/// A text the inventory holds: its code points, the configuration it settles under (an index into the collection's configurations, or past them into [`Witnesses::combinations`]), its slots, whether it is one of the Manual's words, and the step that found it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WitnessText {
    pub codepoints: Vec<u32>,
    pub config: usize,
    pub slots: Vec<Slot>,
    pub manual: bool,
    pub source: &'static str,
}

/// The join rows of one stance of the leading rune and one stance of the following rune at one height: the configurations they occur in and their member cell pairs, sorted by label.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JoinedGroup {
    pub lead: u32,
    pub lead_stance: String,
    pub follow: u32,
    pub follow_stance: String,
    pub height: String,
    pub configs: Vec<usize>,
    pub members: Vec<(usize, usize)>,
}

/// A rune pair's representative facing pair, an item of a [`Witnesses`]'s `representative`: the leading and following runes, the facing pair, and the member cell pair its two letters settle to.
pub type Representative = ((u32, u32), usize, (usize, usize));

/// What [`find_witnesses`] finds: the texts; each facing pair's and joined group's witness as (text, gap), `None` for none; each rune pair's representative facing pair with the member its two letters settle to, in the order the ladder found them; each facing pair's reaches (word, ZWNJ, overlay) and its members; the joined groups; the combinations of sets it searched ([`combinations`]); and how many texts it settled and how long the settlement took.
#[derive(Clone, Debug, Default)]
pub struct Witnesses {
    pub texts: Vec<WitnessText>,
    pub pairs: Vec<Option<(usize, usize)>>,
    pub groups: Vec<Option<(usize, usize)>>,
    pub representative: Vec<Representative>,
    pub reach: Vec<[bool; 3]>,
    pub members: Vec<Vec<(usize, usize)>>,
    pub joined: Vec<JoinedGroup>,
    pub combinations: Vec<String>,
    pub settled: usize,
    pub settling: Duration,
}

impl Witnesses {
    /// Whether a facing pair is reached as `reach` says.
    pub fn reaches(&self, pair: usize, reach: Reach) -> bool {
        self.reach[pair][reach_slot(reach)]
    }

    /// How many facing pairs each step of the ladder witnessed, [`BARE`] for those with no witness text.
    pub fn sources(&self) -> BTreeMap<&'static str, usize> {
        let mut counts = BTreeMap::new();
        for found in &self.pairs {
            let source = found.map_or(BARE, |(text, _)| self.texts[text].source);
            *counts.entry(source).or_insert(0) += 1;
        }
        counts
    }
}

/// Each gap between two letters of a text, the two cells and whether a ZWNJ sits between them. A boundary other than a ZWNJ is refused.
pub fn letter_gaps(slots: &[Slot]) -> Result<Vec<(usize, usize, bool)>, Failure> {
    let mut gaps = Vec::with_capacity(slots.len());
    let mut previous: Option<usize> = None;
    let mut across = false;
    for slot in slots {
        match slot {
            Slot::Boundary(label) => {
                if &**label != ZWNJ_LABEL {
                    return Err(Failure::Refused(format!(
                        "a witness text holds the boundary {label}; only a ZWNJ may"
                    )));
                }
                across = true;
            }
            Slot::Cell(cell) => {
                if let Some(left) = previous {
                    gaps.push((left, *cell, across));
                }
                previous = Some(*cell);
                across = false;
            }
        }
    }
    Ok(gaps)
}

/// The code points a rune is typed with: its own, or its components' for a ligature; for a kern glyph, its code point in `marks`. A rune or component with no code point is refused.
pub fn rune_letters(
    index: &SpecIndex,
    request: &KernRequest,
    rune: &str,
    marks: Option<&HashMap<&str, u32>>,
) -> Result<Vec<u32>, Failure> {
    if request
        .kern
        .kern_glyphs
        .iter()
        .any(|(name, _)| name == rune)
    {
        return match marks.and_then(|marks| marks.get(rune)) {
            Some(point) => Ok(vec![*point]),
            None => Err(Failure::Refused(format!(
                "the kern glyph {rune} has no code point here, so no text can be typed with it"
            ))),
        };
    }
    let modeled = |name: &str| index.sym_of(name).and_then(|symbol| index.rune(symbol));
    let Some(found) = modeled(rune) else {
        return Err(Failure::Fault(format!("{rune} is no rune of the spec")));
    };
    let codepoint = |name: &str| -> Result<u32, Failure> {
        let Some(part) = modeled(name) else {
            return Err(Failure::Fault(format!("{name} is no rune of the spec")));
        };
        let Some(point) = part.codepoint else {
            return Err(Failure::Refused(format!(
                "{name} has no code point, so no text can be typed with it"
            )));
        };
        u32::try_from(point)
            .map_err(|_| Failure::Fault(format!("{name}'s code point {point} is no code point")))
    };
    match found
        .sequence
        .as_ref()
        .filter(|sequence| !sequence.is_empty())
    {
        Some(sequence) => sequence
            .iter()
            .map(|part| codepoint(index.resolve(*part)))
            .collect(),
        None => codepoint(rune).map(|point| vec![point]),
    }
}

/// The ladder's state: which member cell pair is in which facing pair or joined group, the configurations each break and join occurs in, the letters of context each configuration's join rows give a cell, and what has been witnessed.
struct Search<'a> {
    ladder: &'a Ladder<'a>,
    word: &'a Breaks,
    zwnj: &'a Breaks,
    overlay: &'a Breaks,
    /// The place of the table [`every_set::TOKEN`] among the request's.
    every: Option<usize>,
    short_cell: Option<usize>,
    /// Each facing pair's leading and following rune.
    runes: Vec<(u32, u32)>,
    pair_of: HashMap<(usize, usize), usize>,
    group_of: HashMap<(usize, usize), usize>,
    joins: HashMap<(usize, usize), Vec<usize>>,
    preds: HashMap<(usize, usize), Vec<u32>>,
    succs: HashMap<(usize, usize), Vec<u32>>,
    marks: HashMap<&'a str, u32>,
    letters: HashMap<u32, Result<Rc<[u32]>, Failure>>,
    result: Witnesses,
}

/// A joined group's key: the leading rune and its stance, the following rune and its stance, and the height.
type GroupKey<'k> = (u32, &'k str, u32, &'k str, &'k str);

/// One joined group's rows as [`joined_groups`] gathers them: its key, its configurations and its members, each in the order first met.
struct Gathered<'k> {
    key: GroupKey<'k>,
    configs: Vec<usize>,
    members: Vec<(usize, usize)>,
    seen: HashSet<(usize, usize)>,
}

/// The joined groups of every configuration's join rows that join, as [`JoinedGroup`] says, sorted by `kern.rune_order_key` of the leading rune, its stance, the key of the following rune, its stance and the height, the groups whose keys tie in the order first met.
fn joined_groups(
    ladder: &Ladder<'_>,
    cells: &mut CellSpace<'_>,
    labels: &HashMap<&str, usize>,
) -> Result<Vec<JoinedGroup>, Failure> {
    let mut found: Vec<Gathered<'_>> = Vec::new();
    let mut slot: HashMap<GroupKey<'_>, usize> = HashMap::default();
    for (config, joins) in ladder.joins.iter().enumerate() {
        for row in &joins.rows {
            if row.junction == BREAK {
                continue;
            }
            let (left, right) = row_cells(labels, &joins.config, row)?;
            let key: GroupKey<'_> = (
                cells.rune_of(left),
                ladder.request.cells[left].cell.stance.as_str(),
                cells.rune_of(right),
                ladder.request.cells[right].cell.stance.as_str(),
                row.junction.as_str(),
            );
            let at = *slot.entry(key).or_insert_with(|| {
                found.push(Gathered {
                    key,
                    configs: Vec::new(),
                    members: Vec::new(),
                    seen: HashSet::default(),
                });
                found.len() - 1
            });
            let gathered = &mut found[at];
            if !gathered.configs.contains(&config) {
                gathered.configs.push(config);
            }
            if gathered.seen.insert((left, right)) {
                gathered.members.push((left, right));
            }
        }
    }
    let order_key = |rune: u32, cells: &CellSpace<'_>| {
        rune_order_key(ladder.index, &ladder.request.kern, cells.rune_name(rune))
    };
    let keys: Vec<(Vec<i64>, Vec<i64>)> = found
        .iter()
        .map(|gathered| {
            let (lead, _, follow, _, _) = gathered.key;
            (order_key(lead, cells), order_key(follow, cells))
        })
        .collect();
    let mut order: Vec<usize> = (0..found.len()).collect();
    order.sort_by(|a, b| {
        let (_, lead_a, _, follow_a, height_a) = found[*a].key;
        let (_, lead_b, _, follow_b, height_b) = found[*b].key;
        keys[*a]
            .0
            .cmp(&keys[*b].0)
            .then_with(|| lead_a.cmp(lead_b))
            .then_with(|| keys[*a].1.cmp(&keys[*b].1))
            .then_with(|| follow_a.cmp(follow_b))
            .then_with(|| height_a.cmp(height_b))
    });
    Ok(order
        .into_iter()
        .map(|at| {
            let Gathered {
                key: (lead, lead_stance, follow, follow_stance, height),
                configs,
                members,
                ..
            } = &found[at];
            let mut members = members.clone();
            members.sort_by(|a, b| {
                cells
                    .label(a.0)
                    .cmp(cells.label(b.0))
                    .then_with(|| cells.label(a.1).cmp(cells.label(b.1)))
            });
            JoinedGroup {
                lead: *lead,
                lead_stance: (*lead_stance).to_owned(),
                follow: *follow,
                follow_stance: (*follow_stance).to_owned(),
                height: (*height).to_owned(),
                configs: configs.clone(),
                members,
            }
        })
        .collect())
}

/// A join row's two cells by their labels among the minted cells.
fn row_cells(
    labels: &HashMap<&str, usize>,
    config: &str,
    row: &crate::fold::JoinRow,
) -> Result<(usize, usize), Failure> {
    match (labels.get(&*row.left), labels.get(&*row.right)) {
        (Some(left), Some(right)) => Ok((*left, *right)),
        _ => Err(Failure::Fault(format!(
            "{config} join row {} | {}: no minted glyph is one of its cells",
            row.left, row.right
        ))),
    }
}

impl<'a> Search<'a> {
    fn new(ladder: &'a Ladder<'a>, cells: &mut CellSpace<'_>) -> Result<Self, Failure> {
        let index = ladder.index;
        let request = ladder.request;
        let collected = ladder.collected;
        let mut labels: HashMap<&str, usize> = HashMap::default();
        for (position, entry) in request.cells.iter().enumerate() {
            labels.insert(entry.record.name.as_str(), position);
        }
        let shorts = shorts_of(index);
        let mut sources: Vec<usize> = request.ss10.iter().map(|copy| copy.source).collect();
        sources.sort_by_cached_key(|cell| rune_order_key(index, &request.kern, cells.rune(*cell)));
        let short_cell = sources
            .into_iter()
            .find(|cell| shorts.contains(cells.rune(*cell)));
        let breaks = BreakList::new(collected, ladder.configs);
        let mut result = Witnesses::default();
        let mut runes = Vec::with_capacity(ladder.resolution.pairs.len());
        let mut pair_of: HashMap<(usize, usize), usize> = HashMap::default();
        for (position, pair) in ladder.resolution.pairs.iter().enumerate() {
            let sides = &ladder.resolution.sides.sides;
            runes.push((
                cells.rune_named(&sides[pair.leading].rune),
                cells.rune_named(&sides[pair.following].rune),
            ));
            let members: Vec<(usize, usize)> = pair
                .members
                .iter()
                .map(|member| breaks.pairs[*member])
                .collect();
            for member in &members {
                pair_of.insert(*member, position);
            }
            result.reach.push([
                members
                    .iter()
                    .any(|member| collected.word.get(*member).is_some()),
                members
                    .iter()
                    .any(|member| collected.zwnj.get(*member).is_some()),
                members
                    .iter()
                    .any(|member| collected.overlay.get(*member).is_some()),
            ]);
            result.members.push(members);
        }
        result.pairs = vec![None; ladder.resolution.pairs.len()];
        let groups = joined_groups(ladder, cells, &labels)?;
        let mut group_of: HashMap<(usize, usize), usize> = HashMap::default();
        for (position, group) in groups.iter().enumerate() {
            for member in &group.members {
                group_of.insert(*member, position);
            }
        }
        result.groups = vec![None; groups.len()];
        result.joined = groups;
        result.combinations = combinations(index, request)
            .into_iter()
            .map(|(token, _)| token)
            .collect();
        let mut joins: HashMap<(usize, usize), Vec<usize>> = HashMap::default();
        let mut preds: HashMap<(usize, usize), Vec<u32>> = HashMap::default();
        let mut succs: HashMap<(usize, usize), Vec<u32>> = HashMap::default();
        for (config, table) in ladder.joins.iter().enumerate() {
            for row in &table.rows {
                let (left, right) = row_cells(&labels, &table.config, row)?;
                if row.junction != BREAK {
                    let configs = joins.entry((left, right)).or_default();
                    if !configs.contains(&config) {
                        configs.push(config);
                    }
                }
                let before = preds.entry((config, right)).or_default();
                let lead = cells.rune_of(left);
                if !before.contains(&lead) {
                    before.push(lead);
                }
                let after = succs.entry((config, left)).or_default();
                let follow = cells.rune_of(right);
                if !after.contains(&follow) {
                    after.push(follow);
                }
            }
        }
        Ok(Self {
            ladder,
            word: &collected.word,
            zwnj: &collected.zwnj,
            overlay: &collected.overlay,
            every: request
                .tables
                .iter()
                .position(|table| table.config == every_set::TOKEN),
            short_cell,
            runes,
            pair_of,
            group_of,
            joins,
            preds,
            succs,
            marks: ladder
                .inventory
                .marks
                .iter()
                .map(|(name, point)| (name.as_str(), *point))
                .collect(),
            letters: HashMap::default(),
            result,
        })
    }

    /// The code points `rune` is typed with ([`rune_letters`]), each rune's read once.
    fn letters(&mut self, cells: &CellSpace<'_>, rune: u32) -> Result<Rc<[u32]>, Failure> {
        if let Some(found) = self.letters.get(&rune) {
            return found.clone();
        }
        let found = rune_letters(
            self.ladder.index,
            self.ladder.request,
            cells.rune_name(rune),
            Some(&self.marks),
        )
        .map(Rc::from);
        self.letters.insert(rune, found.clone());
        found
    }

    /// What a text must hold after `rune` for the font to draw it: a letter the font lowers the namer dot before, after the lowered dot, and nothing after anything else.
    fn tail(&mut self, cells: &CellSpace<'_>, rune: u32) -> Result<Rc<[u32]>, Failure> {
        match self.short_cell {
            Some(short) if cells.rune_name(rune) == NAMER_DOT_LOWERED_GLYPH => {
                self.letters(cells, cells.rune_of(short))
            }
            _ => Ok(Rc::from(Vec::new())),
        }
    }

    /// What texts settle under, each with the table that holds its breaks and joins: the configurations that have a table, then the combinations of sets.
    fn settlements(&self) -> (Vec<Under>, Vec<Under>) {
        let configs = (0..self.ladder.request.tables.len())
            .filter(|table| Some(*table) != self.every)
            .map(|table| Under {
                config: table,
                table,
            })
            .collect();
        let combinations = self.every.map_or_else(Vec::new, |table| {
            (0..self.result.combinations.len())
                .map(|at| Under {
                    config: self.ladder.configs.len() + at,
                    table,
                })
                .collect()
        });
        (configs, combinations)
    }

    /// The table that holds the breaks and joins of a text settled under `config`.
    fn table_of(&self, config: usize) -> usize {
        if config < self.ladder.configs.len() {
            config
        } else {
            self.every
                .expect("a combination is searched only beside its table")
        }
    }

    /// The name of what a text settles under.
    fn name_of(&self, config: usize) -> &str {
        named(self.ladder.configs, &self.result.combinations, config)
    }

    /// Whether what `table` holds is looked for under it: always for a configuration's, and for the table [`every_set::TOKEN`] only when `configs`, the tables that hold it, are no other.
    fn sought(&self, table: usize, configs: &[usize]) -> bool {
        configs.contains(&table)
            && (Some(table) != self.every || configs.iter().all(|config| *config == table))
    }

    /// Whether `pair` is looked for under `table` for its members in `breaks` ([`Self::sought`]).
    fn sought_in(&self, breaks: &Breaks, pair: usize, table: usize) -> bool {
        let configs: Vec<usize> = self.result.members[pair]
            .iter()
            .filter_map(|member| breaks.get(*member))
            .flatten()
            .copied()
            .collect();
        self.sought(table, &configs)
    }

    fn accepts(
        &self,
        pair: usize,
        member: (usize, usize),
        across: bool,
        config: usize,
        phase: Reach,
    ) -> bool {
        if !across {
            return held(self.word, member, config);
        }
        if !held(self.zwnj, member, config) {
            return false;
        }
        phase == Reach::Zwnj || !self.result.reaches(pair, Reach::Word)
    }

    /// Records what `text` witnesses that nothing has yet: each break between two cells whose facing pair accepts a gap of its kind in the text's configuration (a break mid-word for a pair a break mid-word reaches, and a break across a ZWNJ otherwise or in the ZWNJ step), and each join of a joined group in that configuration. The text joins the inventory when it witnesses anything, or always with `always`. A join no join row of the configuration holds, and a break no facing pair holds, are refused.
    fn offer(
        &mut self,
        cells: &CellSpace<'_>,
        text: WitnessText,
        phase: Reach,
        always: bool,
    ) -> Result<(), Failure> {
        let at = self.result.texts.len();
        let gaps = letter_gaps(&text.slots)?;
        let mut used = always;
        let table = self.table_of(text.config);
        for (gap, (left, right, across)) in gaps.into_iter().enumerate() {
            let member = (left, right);
            if cells.exit(left).is_some() {
                let group = self.group_of.get(&member).copied().filter(|_| {
                    !across
                        && self
                            .joins
                            .get(&member)
                            .is_some_and(|configs| configs.contains(&table))
                });
                let Some(group) = group else {
                    return Err(Failure::Refused(format!(
                        "{} joins {} to {}, which no join row of {} holds",
                        text_name(&text.codepoints),
                        cells.label(left),
                        cells.label(right),
                        self.name_of(text.config)
                    )));
                };
                if self.result.groups[group].is_none() {
                    used = true;
                    self.result.groups[group] = Some((at, gap));
                }
                continue;
            }
            let Some(pair) = self.pair_of.get(&member).copied() else {
                return Err(Failure::Refused(format!(
                    "{} breaks between {} and {} under {}, which no facing pair holds",
                    text_name(&text.codepoints),
                    cells.label(left),
                    cells.label(right),
                    self.name_of(text.config)
                )));
            };
            if self.result.pairs[pair].is_some()
                || !self.accepts(pair, member, across, table, phase)
            {
                continue;
            }
            used = true;
            self.result.pairs[pair] = Some((at, gap));
        }
        if used {
            self.result.texts.push(text);
        }
        Ok(())
    }

    /// The facing pairs no text has witnessed that a break mid-word reaches in `config`, a table ([`Self::sought_in`]).
    fn word_waiting(&self, config: usize) -> Vec<usize> {
        (0..self.result.pairs.len())
            .filter(|pair| {
                self.result.pairs[*pair].is_none()
                    && self.result.reaches(*pair, Reach::Word)
                    && self.sought_in(self.word, *pair, config)
            })
            .collect()
    }

    /// The joined groups no text has witnessed that occur in `config`, a table ([`Self::sought`]).
    fn groups_waiting(&self, config: usize) -> Vec<usize> {
        (0..self.result.groups.len())
            .filter(|group| {
                self.result.groups[*group].is_none()
                    && self.sought(config, &self.result.joined[*group].configs)
            })
            .collect()
    }

    fn word_members(
        &self,
        pair: usize,
        config: usize,
    ) -> impl Iterator<Item = (usize, usize)> + '_ {
        self.result.members[pair]
            .iter()
            .copied()
            .filter(move |member| held(self.word, *member, config))
    }

    fn group_members(
        &self,
        group: usize,
        config: usize,
    ) -> impl Iterator<Item = (usize, usize)> + '_ {
        self.result.joined[group]
            .members
            .iter()
            .copied()
            .filter(move |member| {
                self.joins
                    .get(member)
                    .is_some_and(|configs| configs.contains(&config))
            })
    }

    /// Notes the facing pair `runes`' two letters settle to as the rune pair's representative, when they settle to two cells of those runes that break.
    fn note_representative(&mut self, cells: &CellSpace<'_>, runes: (u32, u32), slots: &[Slot]) {
        let [Slot::Cell(left), Slot::Cell(right)] = slots else {
            return;
        };
        if (cells.rune_of(*left), cells.rune_of(*right)) != runes || cells.exit(*left).is_some() {
            return;
        }
        if let Some(pair) = self.pair_of.get(&(*left, *right)) {
            self.result
                .representative
                .push((runes, *pair, (*left, *right)));
        }
    }
}

/// Whether the by-reach map `breaks` holds `member` in `config`.
fn held(breaks: &Breaks, member: (usize, usize), config: usize) -> bool {
    breaks
        .get(member)
        .is_some_and(|configs| configs.contains(&config))
}

/// What a batch settles under: its place among the collection's configurations and then the combinations, and the table whose rows and lists hold what it settles to, which is the table [`every_set::TOKEN`] for every combination.
#[derive(Clone, Copy)]
struct Under {
    config: usize,
    table: usize,
}

/// The name of what `config` counts, through `configs` and then `combinations`.
fn named<'n>(configs: &'n [String], combinations: &'n [String], config: usize) -> &'n str {
    match configs.get(config) {
        Some(name) => name,
        None => &combinations[config - configs.len()],
    }
}

/// The settlement as the ladder asks it: each batch sorted and distinct, counted, and timed.
struct Asker<'s, S> {
    settle: &'s mut S,
    configs: &'s [String],
    combinations: Vec<String>,
    settled: usize,
    settling: Duration,
}

/// The texts of a batch that settle, each with its slots.
type Settled = Vec<(Vec<u32>, Vec<Slot>)>;

impl<S: Settle> Asker<'_, S> {
    /// The texts of `texts` that settle under `config`, each with its slots, in sorted order.
    fn settled(
        &mut self,
        cells: &mut CellSpace<'_>,
        texts: impl IntoIterator<Item = Vec<u32>>,
        config: usize,
    ) -> Result<Settled, Failure> {
        let mut asked: Vec<Vec<u32>> = texts.into_iter().collect();
        asked.sort_unstable();
        asked.dedup();
        if asked.is_empty() {
            return Ok(Vec::new());
        }
        self.settled += asked.len();
        let name = named(self.configs, &self.combinations, config);
        let started = Instant::now();
        let answers = self
            .settle
            .settle(cells, &asked, name)
            .map_err(Failure::Fault)?;
        self.settling += started.elapsed();
        if answers.len() != asked.len() {
            return Err(Failure::Fault(format!(
                "a settlement under {name} answered {} of {} texts",
                answers.len(),
                asked.len()
            )));
        }
        Ok(asked
            .into_iter()
            .zip(answers)
            .filter_map(|(text, slots)| slots.map(|slots| (text, slots)))
            .collect())
    }
}

fn concat(parts: &[&[u32]]) -> Vec<u32> {
    let mut text = Vec::with_capacity(parts.iter().map(|part| part.len()).sum());
    for part in parts {
        text.extend_from_slice(part);
    }
    text
}

/// Every facing pair's and joined group's witness, by the ladder the module doc gives (**Witnesses.**), settling candidate texts through `settle`, one batch per configuration and step. The steps run in its order, each over the table configurations in request order and then the combinations of sets: the Manual's words under the first, the two letters of each rune pair and the context rounds, which the combinations take once the configurations have, the composition across a ZWNJ, and the overlay's two letters.
pub fn find_witnesses<S: Settle>(
    ladder: &Ladder<'_>,
    cells: &mut CellSpace<'_>,
    settle: &mut S,
) -> Result<Witnesses, Failure> {
    let mut search = Search::new(ladder, cells)?;
    let mut asker = Asker {
        settle,
        configs: ladder.configs,
        combinations: search.result.combinations.clone(),
        settled: 0,
        settling: Duration::ZERO,
    };
    let (configs, combinations) = search.settlements();
    let default = configs.first().map(|under| under.config);

    if let Some(default) = default
        && !ladder.inventory.words.is_empty()
    {
        for (codepoints, slots) in
            asker.settled(cells, ladder.inventory.words.iter().cloned(), default)?
        {
            search.offer(
                cells,
                WitnessText {
                    codepoints,
                    config: default,
                    slots,
                    manual: true,
                    source: MANUAL,
                },
                Reach::Word,
                true,
            )?;
        }
    }

    let mut rune_pairs: Vec<(u32, u32)> = search.runes.clone();
    rune_pairs.extend(
        search
            .result
            .joined
            .iter()
            .map(|group| (group.lead, group.follow)),
    );
    by_name(&mut rune_pairs, cells);
    for unders in [&configs, &combinations] {
        witness_letters(&mut search, &mut asker, cells, unders, default, &rune_pairs)?;
        witness_in_context(&mut search, &mut asker, cells, unders)?;
    }
    for under in configs.iter().chain(&combinations) {
        witness_across_zwnj(&mut search, &mut asker, cells, *under)?;
    }

    if let Some(first) = overlay_configs(ladder.index).first() {
        let config = ladder
            .configs
            .iter()
            .position(|token| token == first)
            .ok_or_else(|| Failure::Fault(format!("the configurations hold no {first}")))?;
        for pair in 0..search.result.pairs.len() {
            if search.result.pairs[pair].is_some() || !search.result.reaches(pair, Reach::Overlay) {
                continue;
            }
            let (left, right) = *search.result.members[pair]
                .iter()
                .find(|member| search.overlay.get(**member).is_some())
                .ok_or_else(|| {
                    Failure::Fault("an overlay pair with no member under the overlay".to_owned())
                })?;
            let tail = search.tail(cells, cells.rune_of(right))?;
            let lead = search.letters(cells, cells.rune_of(left))?;
            let follow = search.letters(cells, cells.rune_of(right))?;
            let slots = match search.short_cell {
                Some(short) if !tail.is_empty() => {
                    vec![Slot::Cell(left), Slot::Cell(right), Slot::Cell(short)]
                }
                _ => vec![Slot::Cell(left), Slot::Cell(right)],
            };
            search.result.texts.push(WitnessText {
                codepoints: concat(&[&lead, &follow, &tail]),
                config,
                slots,
                manual: false,
                source: SS10,
            });
            search.result.pairs[pair] = Some((search.result.texts.len() - 1, 0));
        }
    }
    let mut result = search.result;
    result.settled = asker.settled;
    result.settling = asker.settling;
    Ok(result)
}

/// Sorts rune pairs by their runes' names, each once.
fn by_name(runes: &mut Vec<(u32, u32)>, cells: &CellSpace<'_>) {
    runes.sort_by(|a, b| {
        cells
            .rune_name(a.0)
            .cmp(cells.rune_name(b.0))
            .then_with(|| cells.rune_name(a.1).cmp(cells.rune_name(b.1)))
    });
    runes.dedup();
}

/// Step 2 of the ladder over `unders`: every one of `rune_pairs` typed alone under `default`, whose settlements give the representatives, and under each other the rune pairs that hold something still waiting there.
fn witness_letters<S: Settle>(
    search: &mut Search<'_>,
    asker: &mut Asker<'_, S>,
    cells: &mut CellSpace<'_>,
    unders: &[Under],
    default: Option<usize>,
    rune_pairs: &[(u32, u32)],
) -> Result<(), Failure> {
    for Under { config, table } in unders.iter().copied() {
        let wanted = if Some(config) == default {
            rune_pairs.to_vec()
        } else {
            let mut wanted: Vec<(u32, u32)> = search
                .word_waiting(table)
                .into_iter()
                .map(|pair| search.runes[pair])
                .collect();
            wanted.extend(search.groups_waiting(table).into_iter().map(|group| {
                (
                    search.result.joined[group].lead,
                    search.result.joined[group].follow,
                )
            }));
            by_name(&mut wanted, cells);
            wanted
        };
        let mut typed: Vec<((u32, u32), Vec<u32>)> = Vec::with_capacity(wanted.len());
        for runes in wanted {
            let lead = search.letters(cells, runes.0)?;
            let follow = search.letters(cells, runes.1)?;
            let tail = search.tail(cells, runes.1)?;
            typed.push((runes, concat(&[&lead, &follow, &tail])));
        }
        let settled = asker.settled(cells, typed.iter().map(|(_, text)| text.clone()), config)?;
        for (codepoints, slots) in &settled {
            search.offer(
                cells,
                WitnessText {
                    codepoints: codepoints.clone(),
                    config,
                    slots: slots.clone(),
                    manual: false,
                    source: LETTERS,
                },
                Reach::Word,
                false,
            )?;
        }
        if Some(config) == default {
            let by_text: HashMap<&[u32], &[Slot]> = settled
                .iter()
                .map(|(text, slots)| (text.as_slice(), slots.as_slice()))
                .collect();
            for (runes, codepoints) in &typed {
                if let Some(slots) = by_text.get(codepoints.as_slice()) {
                    search.note_representative(cells, *runes, slots);
                }
            }
        }
    }
    Ok(())
}

/// Step 3 of the ladder over `unders`: the context rounds, each over every one of them before the next.
fn witness_in_context<S: Settle>(
    search: &mut Search<'_>,
    asker: &mut Asker<'_, S>,
    cells: &mut CellSpace<'_>,
    unders: &[Under],
) -> Result<(), Failure> {
    for width in CONTEXT_WIDTHS {
        for Under { config, table } in unders.iter().copied() {
            let mut members: Vec<(usize, usize)> = Vec::new();
            for pair in search.word_waiting(table) {
                members.extend(search.word_members(pair, table).take(CONTEXT_MEMBERS));
            }
            for group in search.groups_waiting(table) {
                members.extend(search.group_members(group, table).take(CONTEXT_MEMBERS));
            }
            let mut candidates: HashSet<Vec<u32>> = HashSet::default();
            for (left, right) in members {
                let lead = search.letters(cells, cells.rune_of(left))?;
                let follow = search.letters(cells, cells.rune_of(right))?;
                let tail = search.tail(cells, cells.rune_of(right))?;
                let core = concat(&[&lead, &follow, &tail]);
                let mut before: Vec<Rc<[u32]>> = vec![Rc::from(Vec::new())];
                for rune in search
                    .preds
                    .get(&(table, left))
                    .cloned()
                    .unwrap_or_default()
                    .into_iter()
                    .take(width)
                {
                    before.push(search.letters(cells, rune)?);
                }
                let mut after: Vec<Rc<[u32]>> = vec![Rc::from(Vec::new())];
                for rune in search
                    .succs
                    .get(&(table, right))
                    .cloned()
                    .unwrap_or_default()
                    .into_iter()
                    .take(width)
                {
                    after.push(search.letters(cells, rune)?);
                }
                for head in &before {
                    for end in &after {
                        candidates.insert(concat(&[head, &core, end]));
                    }
                }
            }
            for (codepoints, slots) in asker.settled(cells, candidates, config)? {
                search.offer(
                    cells,
                    WitnessText {
                        codepoints,
                        config,
                        slots,
                        manual: false,
                        source: CONTEXT,
                    },
                    Reach::Word,
                    false,
                )?;
            }
        }
    }
    Ok(())
}

/// Step 4 of the ladder under one configuration or combination: for each pair a ZWNJ reaches and nothing has witnessed, find a word that ends in a member's leading cell before a ZWNJ and one that starts with its following cell after one, the shortest of each and the first in sorted order among words of one length, then settle the two composed and offer the result.
fn witness_across_zwnj<S: Settle>(
    search: &mut Search<'_>,
    asker: &mut Asker<'_, S>,
    cells: &mut CellSpace<'_>,
    under: Under,
) -> Result<(), Failure> {
    let Under { config, table } = under;
    let waiting: Vec<usize> = (0..search.result.pairs.len())
        .filter(|pair| {
            search.result.pairs[*pair].is_none()
                && search.result.reaches(*pair, Reach::Zwnj)
                && search.sought_in(search.zwnj, *pair, table)
        })
        .collect();
    if waiting.is_empty() {
        return Ok(());
    }
    let chosen: Vec<Vec<(usize, usize)>> = waiting
        .iter()
        .map(|pair| {
            search.result.members[*pair]
                .iter()
                .copied()
                .filter(|member| held(search.zwnj, *member, table))
                .take(ZWNJ_MEMBERS)
                .collect()
        })
        .collect();
    let mut lefts: Vec<usize> = Vec::new();
    let mut rights: Vec<usize> = Vec::new();
    let mut left_set: HashSet<usize> = HashSet::default();
    let mut right_set: HashSet<usize> = HashSet::default();
    for (left, right) in chosen.iter().flatten() {
        if left_set.insert(*left) {
            lefts.push(*left);
        }
        if right_set.insert(*right) {
            rights.push(*right);
        }
    }
    let mut endings: HashMap<usize, Vec<u32>> = HashMap::default();
    let mut starts: HashMap<usize, Vec<u32>> = HashMap::default();
    let mut ending_candidates: HashSet<Vec<u32>> = HashSet::default();
    for cell in &lefts {
        let own = search.letters(cells, cells.rune_of(*cell))?;
        ending_candidates.insert(concat(&[&own, &[ZWNJ]]));
        for rune in search
            .preds
            .get(&(table, *cell))
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .take(ZWNJ_CONTEXT_WIDTH)
        {
            let before = search.letters(cells, rune)?;
            let own = search.letters(cells, cells.rune_of(*cell))?;
            ending_candidates.insert(concat(&[&before, &own, &[ZWNJ]]));
        }
    }
    for (codepoints, slots) in asker.settled(cells, ending_candidates, config)? {
        let last = slots.iter().rev().find_map(|slot| match slot {
            Slot::Cell(cell) => Some(*cell),
            Slot::Boundary(_) => None,
        });
        if let Some(last) = last
            && matches!(slots.last(), Some(Slot::Boundary(_)))
            && left_set.contains(&last)
        {
            let found = codepoints[..codepoints.len() - 1].to_vec();
            if endings
                .get(&last)
                .is_none_or(|held| found.len() < held.len())
            {
                endings.insert(last, found);
            }
        }
    }
    let mut start_candidates: HashSet<Vec<u32>> = HashSet::default();
    for cell in &rights {
        let own = search.letters(cells, cells.rune_of(*cell))?;
        let tail = search.tail(cells, cells.rune_of(*cell))?;
        start_candidates.insert(concat(&[&[ZWNJ], &own, &tail]));
        for rune in search
            .succs
            .get(&(table, *cell))
            .cloned()
            .unwrap_or_default()
            .into_iter()
            .take(ZWNJ_CONTEXT_WIDTH)
        {
            let own = search.letters(cells, cells.rune_of(*cell))?;
            let after = search.letters(cells, rune)?;
            start_candidates.insert(concat(&[&[ZWNJ], &own, &after]));
        }
    }
    for (codepoints, slots) in asker.settled(cells, start_candidates, config)? {
        let first = slots.iter().find_map(|slot| match slot {
            Slot::Cell(cell) => Some(*cell),
            Slot::Boundary(_) => None,
        });
        if let Some(first) = first
            && matches!(slots.first(), Some(Slot::Boundary(_)))
            && right_set.contains(&first)
        {
            let found = codepoints[1..].to_vec();
            if starts
                .get(&first)
                .is_none_or(|held| found.len() < held.len())
            {
                starts.insert(first, found);
            }
        }
    }
    let mut composed: HashSet<Vec<u32>> = HashSet::default();
    for members in &chosen {
        for (left, right) in members {
            if let (Some(ending), Some(start)) = (endings.get(left), starts.get(right)) {
                composed.insert(concat(&[ending, &[ZWNJ], start]));
                break;
            }
        }
    }
    for (codepoints, slots) in asker.settled(cells, composed, config)? {
        search.offer(
            cells,
            WitnessText {
                codepoints,
                config,
                slots,
                manual: false,
                source: ACROSS_ZWNJ,
            },
            Reach::Zwnj,
            false,
        )?;
    }
    Ok(())
}

/// The world the ladder's and the document's tests run in: the kern break collection's spec ([`crate::index::fixtures::kern_dump`]: ·It `sole`, ·No `loop` and ·Tea `full`, typed U+E670, U+E666 and U+E652, `shorts` holding ·It, and the isolated overlays `ss10` and `ss12`), five minted cells, one `default` table and the ss10 copies of ·It and ·Tea.
#[cfg(test)]
pub(crate) mod world {
    use std::rc::Rc;

    use super::*;
    use crate::fold::JoinRow;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_breaks::Collection;
    use crate::kern_input::fixtures::{beside, inventory, payload, request_with, table};
    use crate::kern_input::parse_request;
    use crate::kern_pairs::{Outcome, resolve};

    pub const IT_CP: u32 = 0xE670;
    pub const NO_CP: u32 = 0xE666;
    pub const TEA_CP: u32 = 0xE652;

    /// ·It with no live side.
    pub const IT: usize = 0;
    /// ·It exiting at the baseline, its exit anchor at x 1, drawn with a blank column after its ink, so its leading edge is not the other cells'.
    pub const IT_OUT: usize = 1;
    /// ·No entered at the baseline, its entry anchor at x 0.
    pub const NO_IN: usize = 2;
    /// ·No with no live side.
    pub const NO: usize = 3;
    /// ·Tea with no live side.
    pub const TEA: usize = 4;

    /// An anchor, `(x, y)` in glyph-space pixels, or `None` for none.
    pub type Anchor = Option<(i64, i64)>;

    /// One minted cell, labeled `label`, drawn as `rows` with the entry and exit anchors given and no advance of its own.
    pub fn drawn(
        cell: (&str, &str, Option<&str>, Option<&str>),
        label: &str,
        rows: &[&str],
        entry_anchor: Anchor,
        exit_anchor: Anchor,
    ) -> String {
        let (rune, stance, entry, exit) = cell;
        let named = |side: Option<&str>| {
            side.map_or_else(|| "null".to_owned(), |name| format!("\"{name}\""))
        };
        let anchor =
            |point: Anchor| point.map_or_else(|| "null".to_owned(), |(x, y)| format!("[{x},{y}]"));
        let rows: Vec<String> = rows.iter().map(|row| format!("\"{row}\"")).collect();
        format!(
            r#"{{"cell":["{rune}","{stance}",{},{},[]],"record":{{"name":"{label}","bitmap":[{}],"y_offset":0,"entry":{},"exit":{},"entry_curs_only":null,"advance_width":null,"exit_ink_y":null,"convention_exempt":[],"safety_checks":[],"provenance":""}}}}"#,
            named(entry),
            named(exit),
            rows.join(","),
            anchor(entry_anchor),
            anchor(exit_anchor),
        )
    }

    pub struct World {
        pub index: SpecIndex,
        pub request: KernRequest,
        pub joins: Vec<JoinTable>,
    }

    impl World {
        /// The world over `dump`, with the kern glyphs `glyphs` typed with `marks` and the Manual's `words`. `default`'s join rows join ·It to ·No and break between ·No and ·Tea and between ·It and ·No, and its head lists ·Tea before a ZWNJ and ·It after one, and no cell beside the run edge or the namer dot.
        pub fn over(dump: &str, glyphs: &[&str], marks: &[(&str, u32)], words: &[&[u32]]) -> Self {
            let index = spec_fixtures::index_of(dump);
            let cells = [
                drawn(
                    ("qsIt", "sole", None, None),
                    "qsIt.sole",
                    &["#"],
                    None,
                    None,
                ),
                drawn(
                    ("qsIt", "sole", None, Some("baseline")),
                    "qsIt.sole.ex-y0",
                    &["# "],
                    None,
                    Some((1, 0)),
                ),
                drawn(
                    ("qsNo", "loop", Some("baseline"), None),
                    "qsNo.loop.en-y0",
                    &["##"],
                    Some((0, 0)),
                    None,
                ),
                drawn(
                    ("qsNo", "loop", None, None),
                    "qsNo.loop",
                    &["##"],
                    None,
                    None,
                ),
                drawn(
                    ("qsTea", "full", None, None),
                    "qsTea.full",
                    &["###"],
                    None,
                    None,
                ),
            ];
            let lists = beside([
                Some(&["qsTea.full"]),
                Some(&["qsIt.sole"]),
                Some(&["qsTea.full"]),
                Some(&["qsIt.sole"]),
                Some(&["qsTea.full"]),
                Some(&["qsIt.sole"]),
            ]);
            let text = request_with(
                &payload(&["qsIt", "qsNo", "qsTea"], glyphs),
                &cells,
                &[],
                &[table("default", "joins-default.tsv", &lists)],
                &[("qsIt.ss10", IT), ("qsTea.ss10", TEA)],
                &inventory(words, marks, ("tables-1", "manual-1")),
            );
            let row = |left: &str, right: &str, junction: &str| JoinRow {
                left: Rc::from(left),
                right: Rc::from(right),
                junction: junction.to_owned(),
                extension: 0,
            };
            Self {
                index,
                request: parse_request(&text).expect("the world's request parses"),
                joins: vec![JoinTable {
                    config: "default".to_owned(),
                    rows: vec![
                        row("qsIt.sole.ex-y0", "qsNo.loop.en-y0", "baseline"),
                        row("qsNo.loop", "qsTea.full", "break"),
                        row("qsIt.sole", "qsNo.loop", "break"),
                    ],
                }],
            }
        }

        /// The world with no kern glyph and the Manual's `words`.
        pub fn plain(words: &[&[u32]]) -> Self {
            Self::over(&spec_fixtures::kern_dump(true), &[], &[], words)
        }

        /// The plain world where `ss05` changes ·It and `ss03` changes ·Tea, with the table for every combination of them beside `default`'s. It holds what `default`'s does and, as no configuration does, the ·It·No join and the break between the two.
        pub fn with_every_set() -> Self {
            let mut dump = spec_fixtures::kern_dump(true);
            for (stance, set) in [("sole", "ss05"), ("full", "ss03")] {
                let at = dump
                    .find(&format!(r#""name":"{stance}""#))
                    .expect("the stance is in the dump");
                let empty = r#""unlocks":[]"#;
                let at = at + dump[at..].find(empty).expect("its unlocks follow it");
                let row = crate::every_set::fixture::unlock(set, None, None, None);
                dump.replace_range(at..at + empty.len(), &format!(r#""unlocks":[{row}]"#));
            }
            let mut world = Self::over(&dump, &[], &[], &[]);
            let mut table = world.request.tables[0].clone();
            table.config = every_set::TOKEN.to_owned();
            world.request.tables.push(table);
            let rows = world.joins[0].rows.iter().map(|row| JoinRow {
                left: Rc::clone(&row.left),
                right: Rc::clone(&row.right),
                junction: row.junction.clone(),
                extension: row.extension,
            });
            let every = JoinTable {
                config: every_set::TOKEN.to_owned(),
                rows: rows.collect(),
            };
            world.joins[0].rows.retain(|row| &*row.left == "qsNo.loop");
            world.joins.push(every);
            world
        }

        /// Runs `run` over the world's ladder inputs and a fresh cell space.
        pub fn with<T>(&self, run: impl FnOnce(&Ladder<'_>, &mut CellSpace<'_>) -> T) -> T {
            let collection =
                Collection::new(&self.index, &self.request, &self.joins).expect("the request fits");
            let collected = collection.collect().expect("every invariant holds");
            let configs = collection.configs().to_vec();
            let Outcome::Resolved(resolution) =
                resolve(&self.index, &self.request, &configs, &collected).expect("it resolves")
            else {
                panic!("the world's records resolve");
            };
            let mut cells = CellSpace::new(&self.index, &self.request).expect("the cells label");
            let ladder = Ladder {
                index: &self.index,
                request: &self.request,
                inventory: self
                    .request
                    .inventory
                    .as_ref()
                    .expect("an inventory section"),
                joins: &self.joins,
                configs: &configs,
                collected: &collected,
                resolution: &resolution,
            };
            run(&ladder, &mut cells)
        }
    }

    /// A stand-in for the kernel, as the canned answers `engine/test_kern_inventory.py` hands `kern-inventory` are: each text it knows settles to its slots under any configuration and every other is refused, and it keeps every batch it is asked with its configuration.
    #[derive(Default)]
    pub struct Stand {
        pub answers: HashMap<Vec<u32>, Vec<Slot>>,
        pub asked: Vec<(String, Vec<Vec<u32>>)>,
    }

    impl Stand {
        pub fn new(answers: &[(&[u32], Vec<Slot>)]) -> Self {
            Self {
                answers: answers
                    .iter()
                    .map(|(text, slots)| (text.to_vec(), slots.clone()))
                    .collect(),
                asked: Vec::new(),
            }
        }

        /// The stand-in under which every text of one to three code points that `slots` all name settles to their slots in order.
        pub fn each(slots: &[(u32, Slot)]) -> Self {
            let mut stand = Self::default();
            let mut texts: Vec<Vec<u32>> = vec![Vec::new()];
            for _ in 0..3 {
                let mut longer = Vec::new();
                for text in &texts {
                    for (point, _) in slots {
                        let mut next = text.clone();
                        next.push(*point);
                        longer.push(next);
                    }
                }
                for text in &longer {
                    let found = text
                        .iter()
                        .map(|point| {
                            slots
                                .iter()
                                .find(|(named, _)| named == point)
                                .expect("every code point is named")
                                .1
                                .clone()
                        })
                        .collect();
                    stand.answers.insert(text.clone(), found);
                }
                texts = longer;
            }
            stand
        }
    }

    impl Settle for Stand {
        fn settle(
            &mut self,
            _cells: &mut CellSpace<'_>,
            texts: &[Vec<u32>],
            config: &str,
        ) -> Result<Vec<Option<Vec<Slot>>>, String> {
            self.asked.push((config.to_owned(), texts.to_vec()));
            Ok(texts
                .iter()
                .map(|text| self.answers.get(text).cloned())
                .collect())
        }
    }

    pub fn zwnj() -> Slot {
        Slot::Boundary(Rc::from(ZWNJ_LABEL))
    }

    pub fn cells(found: &[usize]) -> Vec<Slot> {
        found.iter().map(|cell| Slot::Cell(*cell)).collect()
    }

    /// A stand-in whose answers differ by configuration: a text settles as the stand-in of its configuration says, and is refused under a configuration with none.
    #[derive(Default)]
    pub struct ByConfig(pub Vec<(&'static str, Stand)>);

    impl Settle for ByConfig {
        fn settle(
            &mut self,
            cells: &mut CellSpace<'_>,
            texts: &[Vec<u32>],
            config: &str,
        ) -> Result<Vec<Option<Vec<Slot>>>, String> {
            match self.0.iter_mut().find(|(named, _)| *named == config) {
                Some((_, stand)) => stand.settle(cells, texts, config),
                None => Ok(vec![None; texts.len()]),
            }
        }
    }

    /// The answers that show, in [`World::with_every_set`], what no configuration does: the ·It·No join with `ss05` on, and the break between the two, before ·Tea, with both sets on.
    pub fn by_combination() -> ByConfig {
        ByConfig(vec![
            (
                "default",
                Stand::new(&[(&[NO_CP, TEA_CP], cells(&[NO, TEA]))]),
            ),
            (
                "ss05",
                Stand::new(&[(&[IT_CP, NO_CP], cells(&[IT_OUT, NO_IN]))]),
            ),
            (
                "ss03+ss05",
                Stand::new(&[(&[IT_CP, NO_CP, TEA_CP], cells(&[IT, NO, TEA]))]),
            ),
        ])
    }

    /// The answers that witness every facing pair a text can in the world: ·No·Tea breaks, ·It·No joins, ·It·No·Tea breaks twice, and ·Tea, a ZWNJ and ·It meet across it.
    pub fn full() -> Stand {
        Stand::new(&[
            (&[NO_CP, TEA_CP], cells(&[NO, TEA])),
            (&[IT_CP, NO_CP], cells(&[IT_OUT, NO_IN])),
            (&[IT_CP, NO_CP, TEA_CP], cells(&[IT, NO, TEA])),
            (&[TEA_CP, ZWNJ], vec![Slot::Cell(TEA), zwnj()]),
            (&[ZWNJ, IT_CP], vec![zwnj(), Slot::Cell(IT)]),
            (
                &[TEA_CP, ZWNJ, IT_CP],
                vec![Slot::Cell(TEA), zwnj(), Slot::Cell(IT)],
            ),
        ])
    }
}

#[cfg(test)]
mod tests {
    use super::world::*;
    use super::*;
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_input::parse_settle_answers;

    // The world's facing pairs in `kern.tsv` order: ·Tea before ·Tea and before ·It, ·No before ·Tea, then ·It before ·Tea, ·No and ·It.
    const TEA_TEA: usize = 0;
    const TEA_IT: usize = 1;
    const NO_TEA: usize = 2;
    const IT_TEA: usize = 3;
    const IT_NO: usize = 4;
    const IT_IT: usize = 5;

    fn run(world: &World, settle: &mut Stand) -> Result<Witnesses, Failure> {
        world.with(|ladder, cells| find_witnesses(ladder, cells, settle))
    }

    /// What no configuration's table holds is witnessed under a combination of the sets with no table of its own, each asked under its own name, the fewest sets first, and nothing is asked under the table's; what a configuration's table holds is left to the configurations.
    #[test]
    fn what_only_a_combination_of_sets_reaches_is_witnessed_under_one() {
        let world = World::with_every_set();
        let mut stand = by_combination();
        for name in ["every-set", "ss03"] {
            stand.0.push((name, Stand::default()));
        }
        let found = world
            .with(|ladder, cells| find_witnesses(ladder, cells, &mut stand))
            .expect("the ladder finds its witnesses");
        assert_eq!(found.combinations, ["ss03", "ss05", "ss03+ss05"]);
        let under = |text: usize| {
            let text = &found.texts[text];
            let place = text.config.checked_sub(4).expect("past the configurations");
            (text.codepoints.clone(), found.combinations[place].as_str())
        };
        let (text, _) = found.pairs[IT_NO].expect("the break has a witness");
        assert_eq!(under(text), (vec![IT_CP, NO_CP, TEA_CP], "ss03+ss05"));
        let (text, _) = found.groups[0].expect("the join has a witness");
        assert_eq!(under(text), (vec![IT_CP, NO_CP], "ss05"));
        let asked = |name: &str| {
            let (_, stand) = stand.0.iter().find(|(named, _)| *named == name).unwrap();
            stand.asked.clone()
        };
        assert!(asked("every-set").is_empty());
        assert_eq!(asked("ss03")[0].1, [[IT_CP, NO_CP]]);
        assert!(
            !asked("ss03")
                .iter()
                .flat_map(|(_, texts)| texts)
                .any(|text| text.contains(&ZWNJ)),
            "`default` reaches ·Tea before ·It across a ZWNJ"
        );
    }

    /// Nothing is a combination's without the table that covers them, and with it a combination a table is named for is a configuration's.
    #[test]
    fn the_combinations_are_the_ones_with_no_table_of_their_own() {
        let mut world = World::with_every_set();
        let tokens = |world: &World| -> Vec<String> {
            let found = combinations(&world.index, &world.request).into_iter();
            found.map(|(token, _)| token).collect()
        };
        let under = settled_under(&world.index, &world.request, |_| Ok(Vec::new()));
        let names: Vec<&str> = under.iter().map(|(name, _)| name.as_str()).collect();
        assert_eq!(names, ["default", "ss03", "ss05", "ss03+ss05"]);
        world.request.tables[0].config = "ss05".to_owned();
        assert_eq!(tokens(&world), ["default", "ss03", "ss03+ss05"]);
        world.request.tables.pop();
        assert!(tokens(&world).is_empty());
    }

    /// A ZWNJ between two letters marks their gap as across one, a ZWNJ before the first letter makes no gap, and any other boundary is refused, naming it.
    #[test]
    fn a_gap_is_across_a_zwnj_and_no_other_boundary_is_allowed() {
        let slots = vec![zwnj(), Slot::Cell(1), zwnj(), Slot::Cell(2), Slot::Cell(3)];
        assert_eq!(
            letter_gaps(&slots).expect("ZWNJs alone"),
            [(1, 2, true), (2, 3, false)]
        );
        assert_eq!(
            letter_gaps(&[
                Slot::Cell(1),
                Slot::Boundary(Rc::from("space")),
                Slot::Cell(2)
            ]),
            Err(Failure::Refused(
                "a witness text holds the boundary space; only a ZWNJ may".to_owned()
            ))
        );
    }

    /// The ladder's steps in order over the world: the two letters witness ·No before ·Tea and the ·It·No join, and ·No·Tea is the rune pair's representative; one letter of context after ·No witnesses ·It before ·No; a word ending in ·Tea before a ZWNJ and one starting with ·It after one, composed, witness ·Tea before ·It; and the pairs only the overlay reaches take their two letters under `ss10`, the first overlay configuration. Each batch is asked sorted and distinct, and `settled` counts them all.
    #[test]
    fn each_step_of_the_ladder_witnesses_what_the_earlier_ones_left() {
        let world = World::plain(&[]);
        let mut stand = full();
        let found = run(&world, &mut stand).expect("the ladder finds its witnesses");
        let witness = |pair: usize| {
            let (text, gap) = found.pairs[pair].expect("a witness");
            (
                found.texts[text].codepoints.clone(),
                found.texts[text].source,
                gap,
            )
        };
        assert_eq!(witness(NO_TEA), (vec![NO_CP, TEA_CP], LETTERS, 0));
        assert_eq!(witness(IT_NO), (vec![IT_CP, NO_CP, TEA_CP], CONTEXT, 0));
        assert_eq!(witness(TEA_IT), (vec![TEA_CP, ZWNJ, IT_CP], ACROSS_ZWNJ, 0));
        for (pair, text) in [
            (TEA_TEA, [TEA_CP, TEA_CP]),
            (IT_TEA, [IT_CP, TEA_CP]),
            (IT_IT, [IT_CP, IT_CP]),
        ] {
            assert_eq!(witness(pair), (text.to_vec(), SS10, 0));
            let (at, _) = found.pairs[pair].expect("a witness");
            assert_eq!(found.texts[at].config, 1, "ss10");
        }
        assert_eq!(found.groups, [Some((1, 0))]);
        assert_eq!(found.texts[1].slots, cells(&[IT_OUT, NO_IN]));
        assert_eq!(found.representative.len(), 1);
        let ((lead, follow), pair, member) = found.representative[0];
        world.with(|_, cells| {
            assert_eq!(
                (cells.rune_name(lead), cells.rune_name(follow)),
                ("qsNo", "qsTea")
            );
        });
        assert_eq!((pair, member), (NO_TEA, (NO, TEA)));
        assert_eq!(
            found.sources().into_iter().collect::<Vec<_>>(),
            [(CONTEXT, 1), (LETTERS, 1), (SS10, 3), (ACROSS_ZWNJ, 1)]
        );
        let letters: Vec<Vec<u32>> = vec![
            vec![TEA_CP, TEA_CP],
            vec![TEA_CP, IT_CP],
            vec![NO_CP, TEA_CP],
            vec![IT_CP, TEA_CP],
            vec![IT_CP, NO_CP],
            vec![IT_CP, IT_CP],
        ];
        assert_eq!(stand.asked[0], ("default".to_owned(), letters));
        assert_eq!(
            stand.asked[1].1,
            [vec![IT_CP, NO_CP], vec![IT_CP, NO_CP, TEA_CP]],
            "the context round tries ·Tea after ·No"
        );
        assert_eq!(
            stand.asked[2].1,
            [vec![TEA_CP, ZWNJ], vec![NO_CP, TEA_CP, ZWNJ]],
            "the words ending in ·Tea before a ZWNJ"
        );
        assert_eq!(
            stand.asked[3].1,
            [vec![ZWNJ, IT_CP], vec![ZWNJ, IT_CP, NO_CP]],
            "the words starting with ·It after one"
        );
        assert_eq!(stand.asked[4].1, [vec![TEA_CP, ZWNJ, IT_CP]]);
        assert_eq!(stand.asked.len(), 5);
        assert_eq!(found.settled, 6 + 2 + 2 + 2 + 1);
        assert!(found.reaches(TEA_IT, Reach::Zwnj) && found.reaches(TEA_IT, Reach::Overlay));
        assert!(!found.reaches(TEA_IT, Reach::Word));
    }

    /// Every one of the Manual's words joins the inventory first, in sorted order, whether or not it witnesses anything, and the first text to witness a pair keeps it.
    #[test]
    fn the_manual_s_words_come_first_and_each_is_kept() {
        let world = World::plain(&[&[NO_CP, TEA_CP], &[IT_CP]]);
        let mut stand = full();
        stand.answers.insert(vec![IT_CP], cells(&[IT]));
        let found = run(&world, &mut stand).expect("the ladder finds its witnesses");
        let first: Vec<(Vec<u32>, bool, &str)> = found.texts[..2]
            .iter()
            .map(|text| (text.codepoints.clone(), text.manual, text.source))
            .collect();
        assert_eq!(
            first,
            [
                (vec![NO_CP, TEA_CP], true, MANUAL),
                (vec![IT_CP], true, MANUAL)
            ]
        );
        assert_eq!(found.pairs[NO_TEA], Some((0, 0)));
        assert_eq!(stand.asked[0].1, [vec![NO_CP, TEA_CP], vec![IT_CP]]);
    }

    /// With nothing settled, a pair the overlay reaches takes its two letters under `ss10`, ·Tea before ·It among them, which a ZWNJ also reaches; every other pair stays bare, and `sources` counts it so.
    #[test]
    fn a_pair_nothing_witnesses_is_bare() {
        let world = World::plain(&[]);
        let found = run(&world, &mut Stand::default()).expect("nothing settles");
        assert_eq!((found.pairs[NO_TEA], found.pairs[IT_NO]), (None, None));
        assert_eq!(found.sources().get(BARE), Some(&2));
        assert_eq!(found.sources().get(SS10), Some(&4));
        let (text, _) = found.pairs[TEA_IT].expect("the overlay witnesses it");
        assert_eq!(found.texts[text].source, SS10);
    }

    /// A text that breaks between two cells no facing pair holds, and one that joins two cells no join row of its configuration holds or joins them across a ZWNJ, are refused, naming the text, the two cells and the configuration.
    #[test]
    fn a_break_or_a_join_the_tables_do_not_hold_is_refused() {
        let world = World::plain(&[&[NO_CP, TEA_CP]]);
        let mut broken = Stand::new(&[(&[NO_CP, TEA_CP], cells(&[NO_IN, TEA]))]);
        assert_eq!(
            run(&world, &mut broken).expect_err("no facing pair holds it"),
            Failure::Refused(
                "E666:E652 breaks between qsNo.loop.en-y0 and qsTea.full under default, which no facing pair holds".to_owned()
            )
        );
        let mut joined = Stand::new(&[(&[NO_CP, TEA_CP], cells(&[IT_OUT, TEA]))]);
        assert_eq!(
            run(&world, &mut joined).expect_err("no join row holds it"),
            Failure::Refused(
                "E666:E652 joins qsIt.sole.ex-y0 to qsTea.full, which no join row of default holds"
                    .to_owned()
            )
        );
        let mut across = Stand::new(&[(
            &[NO_CP, TEA_CP],
            vec![Slot::Cell(IT_OUT), zwnj(), Slot::Cell(NO_IN)],
        )]);
        assert!(matches!(
            run(&world, &mut across),
            Err(Failure::Refused(message)) if message.contains("which no join row of default holds")
        ));
    }

    /// A pair a break mid-word reaches takes a witness across a ZWNJ only in the ZWNJ step: ·It before ·No, broken across a ZWNJ in the letters step, is not witnessed there.
    #[test]
    fn a_mid_word_pair_takes_no_zwnj_witness_before_the_zwnj_step() {
        let world = World::plain(&[]);
        let mut stand = Stand::new(&[(
            &[IT_CP, NO_CP],
            vec![Slot::Cell(IT), zwnj(), Slot::Cell(NO)],
        )]);
        let found = run(&world, &mut stand).expect("nothing is refused");
        assert_eq!(found.pairs[IT_NO], None);
    }

    /// A rune's letters are its own code point, or for a kern glyph its mark's; a rune with none is refused by name, and so is a kern glyph with no mark.
    #[test]
    fn a_rune_is_typed_with_its_code_point_or_its_mark_s() {
        let world = World::plain(&[]);
        assert_eq!(
            rune_letters(&world.index, &world.request, "qsNo", None),
            Ok(vec![NO_CP])
        );
        let bare = World::over(
            &spec_fixtures::kern_dump(false),
            &["period"],
            &[("period", 0x2E)],
            &[],
        );
        assert_eq!(
            rune_letters(&bare.index, &bare.request, "qsNo", None),
            Err(Failure::Refused(
                "qsNo has no code point, so no text can be typed with it".to_owned()
            ))
        );
        let marks: HashMap<&str, u32> = [("period", 0x2E)].into_iter().collect();
        assert_eq!(
            rune_letters(&bare.index, &bare.request, "period", Some(&marks)),
            Ok(vec![0x2E])
        );
        assert_eq!(
            rune_letters(&bare.index, &bare.request, "period", None),
            Err(Failure::Refused(
                "the kern glyph period has no code point here, so no text can be typed with it"
                    .to_owned()
            ))
        );
    }

    /// A text's name is its code points in uppercase hexadecimal of at least four digits, joined by colons.
    #[test]
    fn a_text_is_named_by_its_code_points() {
        assert_eq!(text_name(&[0x2E, 0xE670, 0x1_F600]), "002E:E670:1F600");
    }

    const MARKS: [(&str, u32); 4] = [
        ("period", 0x2E),
        ("periodcentered", 0xB7),
        ("periodcentered.lowered", 0xB7),
        ("quotedblleft", 0x201C),
    ];
    // The marks' cells in the marked world, after the five minted cells, in `MARKS`' order.
    const PERIOD: usize = 5;
    const DOT: usize = 6;
    const LOWERED: usize = 7;
    const QUOTE: usize = 8;

    /// Settles `texts` under `default` through a [`GlyphSettle`] over `stand` in the world with `MARKS` as its kern glyphs.
    fn glyph_settled(stand: Stand, texts: &[&[u32]]) -> (Vec<Option<Vec<Slot>>>, Stand) {
        let names: Vec<&str> = MARKS.iter().map(|(name, _)| *name).collect();
        let world = World::over(&spec_fixtures::kern_dump(true), &names, &MARKS, &[]);
        world.with(|ladder, cells| {
            let mut settle =
                GlyphSettle::new(stand, ladder.request, cells, &ladder.inventory.marks);
            let texts: Vec<Vec<u32>> = texts.iter().map(|text| text.to_vec()).collect();
            let found = settle.settle(cells, &texts, "default").expect("it settles");
            (found, settle.into_inner())
        })
    }

    fn dot() -> Slot {
        Slot::Boundary(Rc::from(NAMER_DOT_LABEL))
    }

    /// [`GlyphSettle`]'s first case: two marks settle to their two cells, and the namer dot, which settlement gives as its boundary's label, becomes the lowered dot's cell before ·It, a rune of `shorts`, and the plain dot's otherwise.
    #[test]
    fn a_text_of_two_marks_settles_to_their_two_cells() {
        let stand = Stand::each(&[(IT_CP, Slot::Cell(IT)), (0xB7, dot())]);
        let (found, _) = glyph_settled(
            stand,
            &[
                &[0x2E, 0x201C],
                &[0x201C, 0xB7],
                &[0x201C, 0xB7, IT_CP],
                &[0xB7, 0x2E],
            ],
        );
        assert_eq!(
            found,
            [
                Some(cells(&[PERIOD, QUOTE])),
                Some(cells(&[QUOTE, DOT])),
                Some(cells(&[QUOTE, LOWERED, IT])),
                Some(cells(&[DOT, PERIOD])),
            ]
        );
    }

    /// [`GlyphSettle`]'s second case: a text is cut at each mark, and the settlement it wraps is asked the pieces alone, each once and in sorted order.
    #[test]
    fn a_text_is_cut_at_each_mark_and_settled_piece_by_piece() {
        let stand = Stand::each(&[(IT_CP, Slot::Cell(IT)), (TEA_CP, Slot::Cell(TEA))]);
        let (found, stand) = glyph_settled(
            stand,
            &[
                &[0x201C, IT_CP, TEA_CP, 0x2E],
                &[TEA_CP, 0x2E, IT_CP, TEA_CP],
                &[0x2E],
            ],
        );
        assert_eq!(
            found,
            [
                Some(cells(&[QUOTE, IT, TEA, PERIOD])),
                Some(cells(&[TEA, PERIOD, IT, TEA])),
                Some(cells(&[PERIOD])),
            ]
        );
        assert_eq!(
            stand.asked,
            [(
                "default".to_owned(),
                vec![vec![TEA_CP], vec![IT_CP, TEA_CP]]
            )],
            "the marks never reach the settlement"
        );
    }

    /// [`GlyphSettle`]'s third case: the namer dot is lowered only before a letter of a rune in `shorts` with nothing between, not before ·No, not at the end of a text, and not across a ZWNJ.
    #[test]
    fn the_namer_dot_s_slot_becomes_the_glyph_the_font_draws_there() {
        let stand = Stand::each(&[
            (IT_CP, Slot::Cell(IT)),
            (NO_CP, Slot::Cell(NO)),
            (0xB7, dot()),
            (ZWNJ, zwnj()),
        ]);
        let (found, _) = glyph_settled(
            stand,
            &[
                &[0xB7, IT_CP],
                &[0xB7, NO_CP],
                &[IT_CP, 0xB7],
                &[0xB7, ZWNJ, IT_CP],
            ],
        );
        assert_eq!(
            found,
            [
                Some(cells(&[LOWERED, IT])),
                Some(cells(&[DOT, NO])),
                Some(cells(&[IT, DOT])),
                Some(vec![Slot::Cell(DOT), zwnj(), Slot::Cell(IT)]),
            ]
        );
    }

    /// [`GlyphSettle`]'s fourth case: a text with a piece the settlement refuses is refused whole.
    #[test]
    fn a_refused_piece_refuses_its_text() {
        let stand = Stand::new(&[(&[TEA_CP], cells(&[TEA]))]);
        let (found, _) = glyph_settled(stand, &[&[IT_CP, 0x2E, TEA_CP], &[TEA_CP, 0x2E]]);
        assert_eq!(found, [None, Some(cells(&[TEA, PERIOD]))]);
    }

    /// With no kern glyph, every batch reaches the settlement it wraps as it is.
    #[test]
    fn with_no_kern_glyph_a_batch_passes_through() {
        let world = World::plain(&[]);
        world.with(|ladder, cells| {
            let mut settle = GlyphSettle::new(Stand::default(), ladder.request, cells, &[]);
            let texts = vec![vec![TEA_CP, 0x2E], vec![]];
            settle.settle(cells, &texts, "ss03").expect("it settles");
            assert_eq!(settle.into_inner().asked, [("ss03".to_owned(), texts)]);
        });
    }

    /// A canned answer under a configuration wins over one under every configuration, a text answered under neither fails the run when `unlisted` says so, and a cell the request does not hold takes the next index past the request's, labeled as `settle.cell_label` labels it.
    #[test]
    fn canned_answers_answer_by_configuration_then_for_every_one() {
        let world = World::plain(&[]);
        let text = format!(
            r#"{{"format":"ams-settle-answers/1","unlisted":"error","answers":[[null,[{IT_CP}],[["qsIt","sole",null,null,[]]]],["ss03",[{IT_CP}],[["qsIt","sole","baseline",null,["locked"]],"uni200C"]],[null,[{NO_CP}],null]]}}"#
        );
        world.with(|_, cells| {
            let answers = parse_settle_answers(&text).expect("the answers parse");
            let mut canned = CannedSettle::new(answers, cells).expect("the cells label");
            let extra = cells.known();
            assert_eq!(cells.label(extra), "qsIt.sole.en-y0.locked");
            assert_eq!(cells.rune(extra), "qsIt");
            let texts = [vec![IT_CP], vec![NO_CP]];
            assert_eq!(
                canned.settle(cells, &texts, "default"),
                Ok(vec![Some(cells_of(&[IT])), None])
            );
            assert_eq!(
                canned.settle(cells, &texts, "ss03"),
                Ok(vec![Some(vec![Slot::Cell(extra), zwnj()]), None])
            );
            assert_eq!(
                canned.settle(cells, &[vec![TEA_CP]], "default"),
                Err("the canned answers hold no answer for the text E652 under default".to_owned())
            );
        });
    }

    fn cells_of(found: &[usize]) -> Vec<Slot> {
        cells(found)
    }

    /// The walks settle each text through the kernel: a letter settles to its minted cell and a ZWNJ to its label, a code point no text can hold is refused, a configuration whose features the spec lacks fails a batch under it, and a released walk reports no cache stats.
    #[test]
    fn the_walks_settle_each_text_to_its_cells_and_labels() {
        let world = World::plain(&[]);
        world.with(|ladder, cells| {
            let mut walks = WalkSettle::new(
                ladder.index,
                EngineModes::default(),
                vec![
                    ("default".to_owned(), Ok(Vec::new())),
                    (
                        "ss99".to_owned(),
                        Err("ss99 is a feature this spec never mentions".to_owned()),
                    ),
                ],
            );
            let found = walks
                .settle(cells, &[vec![TEA_CP, ZWNJ, IT_CP], vec![0x41]], "default")
                .expect("the default walk settles");
            let [Some(slots), None] = found.as_slice() else {
                panic!("one text settles and one is refused: {found:?}");
            };
            let [Slot::Cell(tea), Slot::Boundary(label), Slot::Cell(it)] = slots.as_slice() else {
                panic!("a letter, a ZWNJ and a letter: {slots:?}");
            };
            assert_eq!(
                (cells.rune(*tea), &**label, cells.rune(*it)),
                ("qsTea", ZWNJ_LABEL, "qsIt")
            );
            assert_eq!(*tea, TEA, "·Tea settles to its minted cell");
            assert_eq!(
                walks.settle(cells, &[vec![IT_CP]], "ss99"),
                Err("ss99 is a feature this spec never mentions".to_owned())
            );
            assert!(
                walks
                    .cache_stats()
                    .iter()
                    .any(|line| line.starts_with("[c] default "))
            );
            walks.release("default");
            assert!(walks.cache_stats().is_empty());
        });
    }

    /// Over the spec where `qsIt` before `qsMay` is ambiguous ([`spec_fixtures::ambiguous_dump`]), the walk refuses the text that holds that window and settles the texts before and after it in the batch, one of them sharing every other window with it. With the ligature of `qsMay` and `qsIt` modeled, whether it forms before `qsMay` is a question the late-formation guard cannot answer, since its trail's window is the ambiguous one: that fails the batch, naming the configuration and the text, where the ligature at the end of a text forms and settles.
    #[test]
    fn the_walks_refuse_a_refused_window_s_text_and_fail_on_a_guard_that_cannot_answer() {
        use crate::kern_input::fixtures::{payload, request};
        use crate::kern_input::parse_request;

        let (it, may) = (0xE670, 0xE665);
        let request = parse_request(&request(&payload(&[], &[]), &[], &[], &[], &[]))
            .expect("a request with no cell parses");
        let walks = |index| {
            WalkSettle::new(
                index,
                EngineModes::default(),
                vec![("default".to_owned(), Ok(Vec::new()))],
            )
        };
        let labeled =
            |cells: &CellSpace<'_>, found: &[Option<Vec<Slot>>]| -> Vec<Option<Vec<String>>> {
                found
                    .iter()
                    .map(|slots| {
                        slots.as_ref().map(|slots| {
                            slots
                                .iter()
                                .map(|slot| match slot {
                                    Slot::Cell(cell) => cells.label(*cell).to_owned(),
                                    Slot::Boundary(label) => label.to_string(),
                                })
                                .collect()
                        })
                    })
                    .collect()
            };

        let index = spec_fixtures::index_of(&spec_fixtures::ambiguous_dump(false));
        let mut cells = CellSpace::new(&index, &request).expect("no cell to label");
        let found = walks(&index)
            .settle(
                &mut cells,
                &[
                    vec![it],
                    vec![may, it, may],
                    vec![it, 0x20, may],
                    vec![may, it],
                ],
                "default",
            )
            .expect("a refused window refuses its text alone");
        let spelled =
            |labels: &[&str]| Some(labels.iter().map(|label| (*label).to_owned()).collect());
        assert_eq!(
            labeled(&cells, &found),
            [
                spelled(&["qsIt.solo"]),
                None,
                spelled(&["qsIt.solo", "space", "qsMay.bare"]),
                spelled(&["qsMay.bare", "qsIt.solo"]),
            ]
        );

        let index = spec_fixtures::index_of(&spec_fixtures::ambiguous_dump(true));
        let mut cells = CellSpace::new(&index, &request).expect("no cell to label");
        let error = walks(&index)
            .settle(&mut cells, &[vec![it], vec![may, it, may]], "default")
            .expect_err("the guard cannot answer");
        assert!(
            error.starts_with("under default, the text E665:E670:E665: ")
                && error.contains("E-AMBIGUOUS"),
            "{error}"
        );
        let found = walks(&index)
            .settle(&mut cells, &[vec![may, it]], "default")
            .expect("the ligature at the end of a text forms");
        assert_eq!(labeled(&cells, &found), [spelled(&["qsMay_qsIt.joined"])]);
    }
}
