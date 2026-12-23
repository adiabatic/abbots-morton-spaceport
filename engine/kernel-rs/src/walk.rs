//! The settled-window walk: one text's raw tokens formed into ligatures, labeled, and settled left to right a window at a time through a memo, with each settled left fed forward. Four walks hold it: the string replay ([`crate::replay::Replay`]), which checks each freshly settled window against the folded rules, the witness check ([`crate::witness`]), which first-matches the rules at each letter of a certificate, the kern inventory's witness search ([`crate::kern_ladder::WalkSettle`]), which settles its candidate texts to their slots, and the font-versus-settlement sweep (`engine/sweep-rs`), which compares each text's settled stream with what HarfBuzz shapes for it. Settlement happens here and in the engine and nowhere else, so the four read one settlement of every text.
//!
//! Ligatures form first, greedy and longest-first over the modeled sequences, and a match is skipped when the late-formation guard blocks it over the two raw tokens after it. This restates `settle.form_ligatures` over [`GuardState`], so the walk settles the token stream the emitted formation lookup produces.
//!
//! A window is keyed as the conformance sweep reads one. The right slots are the raw labels of the formed token stream, out to the fourth slot. The first slot past the end is `#EDGE`, and every slot after a boundary, the edge, or `#NA` is `#NA`, because no record reads past a boundary: the engine receives the raw tokens, padded with the edge, and puts the edge in every slot past a boundary ([`Slots`]). The left slot is the settled cell's label ([`cell_label`]), or the boundary's own label where the reach stops. The fixpoint's partition premise is that each such label names one left state, and `fixpoint`'s `partition_error` fails the build when it does not. The walk holds the records it settles itself to the same premise ([`Walk::intern`]), so a window keyed this way settles the same however it was reached, and the memo is a pure cache. The labels are raw: the marker renaming a configuration applies is a bijection on the runes it renames, so keying on raw labels merges exactly the windows the renamed labels merge.
//!
//! Each window the memos miss costs one engine call in this process, with the engine's own trace memo on, so the windows settled beneath it (a follower's prospect, its candidates) are cached across windows too. A caller sees each such settle through a hook ([`Walk::walk_text_with`]), which is where the replay checks the rules. After a text, [`Walk::stream`] holds the settled record of each formed token, and nothing for a boundary.
//!
//! Two memos keep the windows. The walk memo holds every window a walk taken by unit can meet only in the current unit, and the side memo the windows a later unit can meet again ([`Walk::crosses`]), so the replay releases the walk memo after each unit and keeps the side memo; a walk not taken by unit keeps everything in the walk memo. A walk can also name a horizon ([`Walk::with_horizon`]), the length in raw tokens of its longest text. A window then pinned to its text, one whose key spells out the whole text ([`Walk::pins`]), is settled without entering either memo or the engine's trace memo, because no other text can ask for it; at the sweep's maximum length such windows are nearly two a text, so a walk that kept them would grow with its text count. The replay names no horizon.
//!
//! [`Walk::release`] clears both memos and the engine's, which the replay and the sweep use to bound their memory: the replay under its text set's ceiling, the sweep under its unit's. A window met again afterward is settled again with the same result, because every memo here is a pure cache and a left label names one left state. [`Walk::release_engine`] clears the engine's memos alone, which the sweep does between ceiling releases, because what the engine keeps of the windows beneath the pinned windows would otherwise grow with the text count as the pinned windows would.

use std::rc::Rc;

use crate::engine::{CacheSize, Engine, EngineModes, Slots};
use crate::every_set::LetterCombinations;
use crate::fixpoint::{EDGE_LABEL, locked_glyph_name, resident_kb, right_token_label};
use crate::fold::NA_LABEL;
use crate::guard::GuardState;
use crate::hash::HashMap;
use crate::index::SpecIndex;
use crate::model::Sym;
use crate::types::{
    EDGE, LeftContext, RightToken, Settled, SettledId, SettledPool, TokenKind, ZWNJ, cell_label,
};

/// The modeled ligature sequences in `settle.form_ligatures`' order, longest first with ties in declaration order, grouped by first rune so a position reads only the sequences its own rune can start.
struct Formation<'i> {
    by_lead: HashMap<Sym, Vec<(Vec<Sym>, Sym)>>,
    guard: GuardState<'i>,
}

impl<'i> Formation<'i> {
    fn new(index: &'i SpecIndex) -> Self {
        let mut sequences: Vec<(Vec<Sym>, Sym)> = index
            .runes()
            .iter()
            .filter_map(|(name, rune)| {
                rune.sequence
                    .as_ref()
                    .map(|sequence| (sequence.clone(), *name))
            })
            .collect();
        sequences.sort_by_key(|(sequence, _)| std::cmp::Reverse(sequence.len()));
        let mut by_lead: HashMap<Sym, Vec<(Vec<Sym>, Sym)>> = HashMap::default();
        for (sequence, name) in sequences {
            by_lead
                .entry(sequence[0])
                .or_default()
                .push((sequence, name));
        }
        Self {
            by_lead,
            guard: GuardState::new(index),
        }
    }

    /// Ligature formation (GSUB lookup type 4) over one raw token run, greedy left to right and longest sequence first. A match is skipped when the guard blocks it over the two raw tokens after it. A ligature takes any copies of its letters ([`SpecIndex::bare`]), since a set renames a letter after formation.
    pub(crate) fn form(
        &mut self,
        tokens: &[RightToken],
        formed: &mut Vec<RightToken>,
    ) -> Result<(), String> {
        let index = self.guard.index();
        formed.clear();
        let mut at = 0;
        while at < tokens.len() {
            let mut matched: Option<(Sym, usize)> = None;
            if let Some(lead) = tokens[at].rune()
                && let Some(candidates) = self.by_lead.get(&index.bare(lead))
            {
                for (sequence, name) in candidates {
                    let end = at + sequence.len();
                    if end > tokens.len()
                        || !sequence.iter().zip(&tokens[at..end]).all(|(part, token)| {
                            token.rune().map(|rune| index.bare(rune)) == Some(*part)
                        })
                    {
                        continue;
                    }
                    let right1 = tokens.get(end).copied().unwrap_or(EDGE);
                    let right2 = tokens.get(end + 1).copied().unwrap_or(EDGE);
                    if self
                        .guard
                        .formation_blocked(*name, right1, right2)
                        .map_err(|error| error.to_string())?
                    {
                        continue;
                    }
                    matched = Some((*name, sequence.len()));
                    break;
                }
            }
            match matched {
                Some((name, width)) => {
                    formed.push(index.letter(name).expect("a ligature is a modeled rune"));
                    at += width;
                }
                None => {
                    formed.push(tokens[at]);
                    at += 1;
                }
            }
        }
        Ok(())
    }
}

/// The label pool a walk keys its windows and rules through: each label text once, its id, and whether it is one of the five labels that end a window's reach. The shipped-order walk (`shipped_order.rs`) uses the same pool.
pub(crate) struct Labels {
    ids: HashMap<Rc<str>, u32>,
    pub(crate) texts: Vec<Rc<str>>,
    boundaryish: Vec<bool>,
    pub(crate) edge: u32,
    pub(crate) na: u32,
}

impl Labels {
    pub(crate) fn new() -> Self {
        let mut labels = Self {
            ids: HashMap::default(),
            texts: Vec::new(),
            boundaryish: Vec::new(),
            edge: 0,
            na: 0,
        };
        labels.edge = labels.intern(EDGE_LABEL);
        labels.na = labels.intern(NA_LABEL);
        for boundary in ["space", "uni200C", "periodcentered"] {
            labels.intern(boundary);
        }
        for id in 0..labels.texts.len() {
            labels.boundaryish[id] = true;
        }
        labels
    }

    pub(crate) fn intern(&mut self, text: &str) -> u32 {
        if let Some(&id) = self.ids.get(text) {
            return id;
        }
        let id = u32::try_from(self.texts.len())
            .expect("a walk spells far fewer than four billion labels");
        let shared: Rc<str> = Rc::from(text);
        self.ids.insert(Rc::clone(&shared), id);
        self.texts.push(shared);
        self.boundaryish.push(false);
        id
    }

    pub(crate) fn text(&self, id: u32) -> &str {
        &self.texts[id as usize]
    }

    pub(crate) fn len(&self) -> usize {
        self.texts.len()
    }

    pub(crate) fn capacity(&self) -> usize {
        self.ids.capacity()
    }

    /// Whether a slot holding this label ends the window's reach, so that every later slot is `#NA` ([`Walk::window_rights`]). True for a boundary, the edge, and `#NA`.
    pub(crate) fn stops_reach(&self, id: u32) -> bool {
        self.boundaryish[id as usize]
    }
}

/// One memoized window: the input rune, the settled left's label, and the four right labels, `#NA` after a boundary or the edge.
pub(crate) type WindowKey = (Sym, u32, [u32; 4]);

/// A memoized window's result: the id of the settled record and the label the next window's left slot reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Outcome {
    pub(crate) id: SettledId,
    pub(crate) label: u32,
}

/// One window the walk has just settled, as [`Walk::walk_text_with`] hands it to its hook: where the input sits in the formed stream, the window's key and its parts, the label the input slot of a rule reads (the rune's raw label, or after a ZWNJ the ZWNJ lock's locked name), and the outcome.
pub(crate) struct Fresh {
    pub(crate) at: usize,
    pub(crate) rune: Sym,
    pub(crate) left: u32,
    pub(crate) rights: [u32; 4],
    pub(crate) input: u32,
    pub(crate) key: WindowKey,
    pub(crate) outcome: Outcome,
}

/// One configuration's settled-window walk: the engine, the formation, the label pool, the memos and the settled records it has interned.
pub struct Walk<'i> {
    pub(crate) index: &'i SpecIndex,
    pub(crate) engine: Engine<'i>,
    formation: Formation<'i>,
    pub(crate) labels: Labels,
    pub(crate) memo: HashMap<WindowKey, Outcome>,
    /// The windows a later unit can meet again ([`Walk::crosses`]), kept through the unit releases.
    pub(crate) side: HashMap<WindowKey, Outcome>,
    /// The maximum length of a walk taken by unit, which [`Walk::crosses`] reads, or `None` while every window stays in `memo`.
    pub(crate) partition: Option<usize>,
    /// The length in raw tokens of the walk's longest text, under which a window that spells out its text is kept in no memo ([`Walk::pins`]), or `None` for a walk that keeps every window.
    horizon: Option<usize>,
    pub(crate) pool: SettledPool,
    pub(crate) id_labels: Vec<u32>,
    pub(crate) input_labels: HashMap<Sym, u32>,
    pub(crate) locked_labels: HashMap<Sym, u32>,
    /// The settled record of each formed token of the last text walked, `None` at a boundary.
    stream: Vec<Option<SettledId>>,
    /// Over the spec of the table `every-set`, the combinations of the sets each letter stands under: a text whose letters disagree on a set is refused. The formed letters are the ones held to it, since a ligature is one letter under every set, whichever copies its parts are written as.
    combinations: Option<LetterCombinations>,
    /// How many windows the walk has settled, kept or not, and how many of them it kept in no memo because they spell out their text.
    settles: u64,
    pinned: u64,
}

impl<'i> Walk<'i> {
    /// A walk under the mode set `modes` names, for the features one configuration resolved to. The engine keeps its trace memo, because the walk reaches the same windows and the same windows beneath them many times, and a memo hit replays the window's fired delta, so a warm engine returns what a cold one would. It keeps no ranking, because the walk reads only the settled record.
    pub fn new(index: &'i SpecIndex, features: Vec<Sym>, modes: EngineModes) -> Self {
        Self {
            index,
            engine: Engine::with_modes(
                index,
                features,
                EngineModes {
                    trace_memo: true,
                    explain_ranking: false,
                    ..modes
                },
            ),
            formation: Formation::new(index),
            labels: Labels::new(),
            memo: HashMap::default(),
            side: HashMap::default(),
            partition: None,
            horizon: None,
            pool: SettledPool::default(),
            id_labels: Vec::new(),
            input_labels: HashMap::default(),
            locked_labels: HashMap::default(),
            stream: Vec::new(),
            combinations: index.is_every_set().then(|| LetterCombinations::new(index)),
            settles: 0,
            pinned: 0,
        }
    }

    /// Names the walk's horizon, the length in raw tokens of the longest text it will walk, so that a window that spells out its whole text is settled and kept in no memo ([`Walk::pins`]). A text longer than the horizon is an error when it is walked.
    pub fn with_horizon(&mut self, horizon: usize) {
        self.horizon = Some(horizon);
    }

    /// The spec the walk settles.
    pub fn index(&self) -> &'i SpecIndex {
        self.index
    }

    /// The settled record of each formed token of the text [`Walk::walk_text`] walked last, `None` at a boundary token, in stream order.
    pub fn stream(&self) -> &[Option<SettledId>] {
        &self.stream
    }

    /// The settled record an id of [`Walk::stream`] names. Ids are stable for the walk's life: a release clears the memos and keeps the records.
    pub fn settled(&self, id: SettledId) -> &Settled {
        self.pool.get(id)
    }

    /// How many windows the walk's memos hold, the walk memo and the side memo together.
    pub fn memo_windows(&self) -> usize {
        self.memo.len() + self.side.len()
    }

    /// How many windows the walk has settled, kept or not, counting a window settled again after a release each time.
    pub fn settles(&self) -> u64 {
        self.settles
    }

    /// How many of [`Walk::settles`] were windows that spell out their text, which the walk kept in no memo.
    pub fn pinned_settles(&self) -> u64 {
        self.pinned
    }

    /// The cache stats' `[c]` lines for this walk, reporting under `config`: the walk memo, the side memo and the walk's other tables, every engine memo, the elimination text they hold, how many windows the walk has settled and how many of them it kept in no memo, and the process's resident size.
    pub fn cache_stats(&self, config: &str) -> Vec<String> {
        let tables = [
            CacheSize::of("walk_memo", self.memo.len(), self.memo.capacity()),
            CacheSize::of("side_memo", self.side.len(), self.side.capacity()),
            CacheSize::of("walk_pool", self.pool.len(), self.pool.capacity()),
            CacheSize::of("walk_labels", self.labels.len(), self.labels.capacity()),
        ];
        let engine = self.engine.cache_stats();
        let mut lines: Vec<String> = tables
            .iter()
            .chain(&engine)
            .map(|size| size.line(config))
            .collect();
        lines.push(format!(
            "[c] {config} elimination_text bytes={}",
            self.engine.elimination_text_bytes()
        ));
        lines.push(format!(
            "[c] {config} walk_settles count={} pinned={}",
            self.settles, self.pinned
        ));
        lines.push(format!("[c] {config} resident kb={}", resident_kb()));
        lines
    }

    /// Clears the walk memo, the side memo and the engine's memos. The pool and the labels stay, so every id the walk has handed out keeps its record. Clearing keeps the walk memo's allocated buckets, so the memo does not grow through every capacity doubling again after each release.
    pub fn release(&mut self) {
        self.clear_memos(true);
    }

    /// Clears the engine's memos and keeps the walk's: every window the walk memo or the side memo holds is still a lookup, and only the windows settled beneath a fresh settle (a follower's prospect, its candidates) are evaluated again. A walk that pins windows calls it to bound what its engine keeps of the windows beneath them, which no memo of the walk holds.
    pub fn release_engine(&mut self) {
        self.engine.release_memos();
    }

    /// Clears the walk memo and the engine's memos, and the side memo when `side` says so: a release under a ceiling clears all three, and the replay's release after a unit keeps the side memo, which holds every window a later unit can meet.
    pub(crate) fn clear_memos(&mut self, side: bool) {
        self.memo.clear();
        if side {
            self.side.clear();
        }
        self.engine.release_memos();
    }

    /// Forms one text's ligatures, then settles it left to right through the memos, leaving each formed token's settled record in [`Walk::stream`]. The formed stream goes in `formed`, a buffer the caller reuses from text to text. A window the engine refuses is an error naming the window and the text, as it is in the conformance sweep.
    pub fn walk_text(
        &mut self,
        raw: &[RightToken],
        formed: &mut Vec<RightToken>,
    ) -> Result<(), String> {
        self.walk_text_with(raw, formed, |_, _| {})
    }

    /// [`Walk::walk_text`], handing `on_fresh` each window the memos miss once the engine has settled it and before the walk files it: in the side memo when it crosses units ([`Walk::crosses`]), in no memo when it spells out its text under the walk's horizon ([`Walk::pins`]), and in the walk memo otherwise.
    pub(crate) fn walk_text_with(
        &mut self,
        raw: &[RightToken],
        formed: &mut Vec<RightToken>,
        on_fresh: impl FnMut(&Labels, &Fresh),
    ) -> Result<(), String> {
        self.form(raw, formed)?;
        self.settle_formed_with(raw, formed, on_fresh)
    }

    /// The first half of [`Walk::walk_text`]: forms one text's ligatures into `formed`, a buffer the caller reuses from text to text. A text longer than the walk's horizon is an error, and so is a formation question the late-formation guard cannot answer because one of its engines refuses the window it settles.
    pub fn form(&mut self, raw: &[RightToken], formed: &mut Vec<RightToken>) -> Result<(), String> {
        if let Some(horizon) = self.horizon
            && raw.len() > horizon
        {
            return Err(format!(
                "{} has {} raw tokens, past the walk's horizon of {horizon}",
                spell_text(self.index, raw),
                raw.len()
            ));
        }
        self.formation.form(raw, formed)
    }

    /// The second half of [`Walk::walk_text`]: settles `formed`, which [`Walk::form`] has just formed from `raw`, left to right through the memos, leaving each formed token's settled record in [`Walk::stream`]. A window the engine refuses is an error naming the window and the text, and so is a text over the spec of the table `every-set` whose letters disagree on a set.
    pub fn settle_formed(
        &mut self,
        raw: &[RightToken],
        formed: &[RightToken],
    ) -> Result<(), String> {
        self.settle_formed_with(raw, formed, |_, _| {})
    }

    pub(crate) fn settle_formed_with(
        &mut self,
        raw: &[RightToken],
        formed: &[RightToken],
        mut on_fresh: impl FnMut(&Labels, &Fresh),
    ) -> Result<(), String> {
        self.stream.clear();
        if let Some(combinations) = &self.combinations
            && combinations.of_all(formed.iter().copied()) == 0
        {
            return Err(format!(
                "no text holds {}: its letters disagree on a set",
                spell_text(self.index, raw)
            ));
        }
        let mut labels: Vec<u32> = Vec::with_capacity(formed.len());
        for token in formed.iter() {
            labels.push(self.token_label(*token));
        }
        let mut previous: Option<Outcome> = None;
        for (at, token) in formed.iter().enumerate() {
            let Some(rune) = token.rune() else {
                previous = None;
                self.stream.push(None);
                continue;
            };
            let left_label = match at {
                0 => self.labels.edge,
                _ => match previous {
                    Some(outcome) => outcome.label,
                    None => labels[at - 1],
                },
            };
            let rights = self.window_rights(&labels, at);
            let key = (rune, left_label, rights);
            let crosses = self.crosses(left_label, &rights);
            let held = if crosses {
                self.side.get(&key)
            } else {
                self.memo.get(&key)
            };
            let outcome = match held.copied() {
                Some(outcome) => outcome,
                None => {
                    let pinned = self.pins(raw.len(), &labels, at, &rights);
                    let left = match at {
                        0 => LeftContext::boundary(TokenKind::Edge),
                        _ => match previous {
                            Some(outcome) => {
                                LeftContext::letter(self.index, self.pool.get(outcome.id).clone())
                            }
                            None => LeftContext::boundary(formed[at - 1].kind()),
                        },
                    };
                    let slots = Slots::new(
                        formed.get(at + 1).copied().unwrap_or(EDGE),
                        formed.get(at + 2).copied().unwrap_or(EDGE),
                        formed.get(at + 3).copied().unwrap_or(EDGE),
                        formed.get(at + 4).copied().unwrap_or(EDGE),
                    );
                    let settled = if pinned {
                        self.engine
                            .with_settled_unrecorded(&left, *token, slots, Settled::clone)
                    } else {
                        self.engine
                            .with_settled(&left, *token, slots, Settled::clone)
                    }
                    .map_err(|error| {
                        format!(
                            "the engine refused the window {} reached at position {at} of {}: {error}",
                            spell_window(self.index, &self.labels, rune, left_label, rights),
                            spell_text(self.index, raw)
                        )
                    })?;
                    let outcome = self.intern(&settled)?;
                    self.settles += 1;
                    let input = if at > 0 && formed[at - 1] == ZWNJ {
                        self.locked_label(rune)
                    } else {
                        labels[at]
                    };
                    on_fresh(
                        &self.labels,
                        &Fresh {
                            at,
                            rune,
                            left: left_label,
                            rights,
                            input,
                            key,
                            outcome,
                        },
                    );
                    if pinned {
                        self.pinned += 1;
                    } else if crosses {
                        self.side.insert(key, outcome);
                    } else {
                        self.memo.insert(key, outcome);
                    }
                    outcome
                }
            };
            self.stream.push(Some(outcome.id));
            previous = Some(outcome);
        }
        Ok(())
    }

    /// Whether a window's key can recur in a text ending in another symbol, so that the window belongs in the side memo, decided from the key alone and the maximum length of a walk taken by unit. The window's text holds at least the left's raw token (none at the edge), the input's, and each right's up to and including the first that stops the reach, or all four when none does, counting each as one raw token. When a boundary or four letters end the rights and that count leaves room for another raw token, the text can go on past the window to any last symbol; a right that is the edge ends the text inside the window, so its last symbol is the key's. Counting a formed ligature as one raw token makes this a superset of the windows that cross, which costs only side-memo entries, while a window it missed would be settled again in a later unit. A walk not taken by unit keeps every window in its walk memo.
    pub(crate) fn crosses(&self, left: u32, rights: &[u32; 4]) -> bool {
        let Some(max_length) = self.partition else {
            return false;
        };
        let mut tokens = usize::from(left != self.labels.edge) + 1;
        for right in rights {
            tokens += 1;
            if self.labels.stops_reach(*right) {
                if *right == self.labels.edge {
                    return false;
                }
                break;
            }
        }
        tokens < max_length
    }

    /// Whether the window at formed position `at` of a text of `raw_length` raw tokens, whose formed labels are `labels`, spells out the whole text under the walk's horizon, so that no other text the walk can reach asks for it. Its right slots must reach the text's last token with no boundary before it, the slot after that token must be `#EDGE` or the text must be at the horizon, and the window must sit at position 0, or at position 1 of a text at the horizon. The key then names every token: the left is the edge at position 0, and at position 1 a boundary's label or a settled cell's label, which names the letter before. A text that met the same key with more tokens before or after the window would be longer than the horizon, and formation keeps one formed stream per raw text, so no other text the walk reaches meets it. A walk with no horizon pins nothing.
    pub(crate) fn pins(
        &self,
        raw_length: usize,
        labels: &[u32],
        at: usize,
        rights: &[u32; 4],
    ) -> bool {
        let Some(horizon) = self.horizon else {
            return false;
        };
        let last = labels.len() - 1;
        let at_horizon = raw_length == horizon;
        if at > 1 || (at == 1 && !at_horizon) || last > at + 4 {
            return false;
        }
        if at + 1 < last
            && labels[at + 1..last]
                .iter()
                .any(|label| self.labels.stops_reach(*label))
        {
            return false;
        }
        at_horizon || (last < at + 4 && rights[last - at] == self.labels.edge)
    }

    /// The six labels a rule reads at each letter of the text last walked ([`Walk::walk_text`]), whose formed stream is `formed`, in order: the input's label, or after a ZWNJ its locked copy's ([`Walk::locked_label`]), the left's, which is the edge's, a boundary's own or the settled cell's, and the four rights' ([`Walk::window_rights`]). These are the labels the walk keyed each window by, with the input as a rule's input slot reads it. A boundary has no window.
    pub(crate) fn rule_windows(&mut self, formed: &[RightToken]) -> Vec<[u32; 6]> {
        let labels: Vec<u32> = formed
            .iter()
            .map(|token| self.token_label(*token))
            .collect();
        let mut windows: Vec<[u32; 6]> = Vec::with_capacity(formed.len());
        for (at, token) in formed.iter().enumerate() {
            let Some(rune) = token.rune() else {
                continue;
            };
            let left = match at {
                0 => self.labels.edge,
                _ => match self.stream[at - 1] {
                    Some(id) => self.id_labels[id.index()],
                    None => labels[at - 1],
                },
            };
            let input = if at > 0 && formed[at - 1] == ZWNJ {
                self.locked_label(rune)
            } else {
                labels[at]
            };
            let [right1, right2, right3, right4] = self.window_rights(&labels, at);
            windows.push([input, left, right1, right2, right3, right4]);
        }
        windows
    }

    pub(crate) fn token_label(&mut self, token: RightToken) -> u32 {
        if let Some(rune) = token.rune()
            && let Some(&label) = self.input_labels.get(&rune)
        {
            return label;
        }
        let label = self.labels.intern(&right_token_label(self.index, token));
        if let Some(rune) = token.rune() {
            self.input_labels.insert(rune, label);
        }
        label
    }

    /// The label an input has immediately after a ZWNJ: its locked copy's label, which is the label the enumeration keys its rows under (`fixpoint`'s locked input). The ZWNJ lock replaces every rune, with or without an entry. The `.noentry` rename applies to the input slot only, because every right slot after a ZWNJ is `#NA`, so a letter after a ZWNJ never appears in one.
    fn locked_label(&mut self, rune: Sym) -> u32 {
        if let Some(&label) = self.locked_labels.get(&rune) {
            return label;
        }
        let label = self
            .labels
            .intern(&locked_glyph_name(self.index.resolve(rune)));
        self.locked_labels.insert(rune, label);
        label
    }

    /// The four raw slots past `at`: `#EDGE` past the end of the stream and `#NA` from the first slot after a boundary on.
    pub(crate) fn window_rights(&self, labels: &[u32], at: usize) -> [u32; 4] {
        let mut rights = [self.labels.na; 4];
        let mut reach = true;
        for (slot, right) in rights.iter_mut().enumerate() {
            if !reach {
                break;
            }
            let label = labels
                .get(at + 1 + slot)
                .copied()
                .unwrap_or(self.labels.edge);
            *right = label;
            reach = !self.labels.stops_reach(label);
        }
        rights
    }

    /// The id and label of one settled record, its cell on its bare rune ([`SpecIndex::collapsed`]). The label is interned with the record, the first time the record is seen, and a record whose label another record already has is an error: the memo keys a window on its left's label, so it would answer for both with what the first settled.
    fn intern(&mut self, settled: &Settled) -> Result<Outcome, String> {
        let settled = &*self.index.collapsed(settled);
        let id = self.pool.intern(settled);
        if id.index() == self.id_labels.len() {
            let label = self.labels.intern(&cell_label(self.index, &settled.cell));
            if let Some(other) = self.id_labels.iter().position(|held| *held == label) {
                let other = self.pool.get(SettledId::at(other));
                return Err(format!(
                    "two settled records share the label {}, which a window's memo key names its left by: {}, {} and {}, {}",
                    self.labels.text(label),
                    junction_text(self.index, other),
                    other.extension,
                    junction_text(self.index, settled),
                    settled.extension
                ));
            }
            self.id_labels.push(label);
        }
        Ok(Outcome {
            id,
            label: self.id_labels[id.index()],
        })
    }
}

/// The junction a settled record commits toward the next letter, as the label error writes it.
fn junction_text<'i>(index: &'i SpecIndex, settled: &Settled) -> &'i str {
    settled
        .junction
        .map_or("no junction", |junction| index.resolve(junction))
}

/// One window as error messages write it: the input rune, then the left's and the four rights' labels.
pub(crate) fn spell_window(
    index: &SpecIndex,
    labels: &Labels,
    rune: Sym,
    left: u32,
    rights: [u32; 4],
) -> String {
    format!(
        "({}, {}, {}, {}, {}, {})",
        index.resolve(rune),
        labels.text(left),
        labels.text(rights[0]),
        labels.text(rights[1]),
        labels.text(rights[2]),
        labels.text(rights[3])
    )
}

/// One raw text as error messages write it: its tokens joined by spaces, a letter by its rune name and a boundary by its kind.
pub(crate) fn spell_text(index: &SpecIndex, raw: &[RightToken]) -> String {
    let words: Vec<String> = raw
        .iter()
        .map(|token| match token.rune() {
            Some(rune) => index.resolve(rune).to_owned(),
            None => token.kind().as_str().to_owned(),
        })
        .collect();
    words.join(" ")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures;
    use crate::replay::alphabet;
    use crate::types::{NAMER_DOT, SPACE};

    fn walk(index: &SpecIndex) -> Walk<'_> {
        Walk::new(index, Vec::new(), EngineModes::default())
    }

    /// Every text of length 1 through `max_length` over `tokens`, by length and then position by position in alphabet order.
    fn texts(tokens: &[RightToken], max_length: usize) -> Vec<Vec<RightToken>> {
        let mut out = Vec::new();
        for length in 1..=max_length {
            let exponent = u32::try_from(length).expect("a short text");
            for number in 0..tokens.len().pow(exponent) {
                let mut text = vec![tokens[0]; length];
                let mut rest = number;
                for slot in (0..length).rev() {
                    text[slot] = tokens[rest % tokens.len()];
                    rest /= tokens.len();
                }
                out.push(text);
            }
        }
        out
    }

    /// The settled records of the last text a walk walked, in stream order.
    fn settled_stream(walk: &Walk<'_>) -> Vec<Settled> {
        walk.stream()
            .iter()
            .flatten()
            .map(|id| walk.settled(*id).clone())
            .collect()
    }

    /// A walk under a horizon gives every text the settled stream the walk without one gives, and settles exactly as many windows: a window it kept in no memo because it spells out its text is never asked for again, by that text or another, so no pinned key is settled twice. Its memo holds every other window the walk without a horizon holds, and those it pinned are what the two memos differ by. It pins windows at both positions a pin can sit at, and at no other. A text past the horizon is refused.
    #[test]
    fn a_walk_under_a_horizon_keeps_no_window_that_spells_out_its_text_and_settles_alike() {
        let index = fixtures::mini();
        let tokens = alphabet(&index).expect("the fixture has an alphabet");
        let max_length = 4;
        let mut whole = walk(&index);
        let mut pinning = walk(&index);
        pinning.with_horizon(max_length);
        let mut pinned_keys: HashMap<WindowKey, usize> = HashMap::default();
        let mut formed = Vec::new();
        for raw in texts(&tokens, max_length) {
            whole
                .walk_text(&raw, &mut formed)
                .expect("the fixture's texts settle");
            let expected = settled_stream(&whole);
            let mut keys: Vec<(WindowKey, usize)> = Vec::new();
            pinning
                .walk_text_with(&raw, &mut formed, |_, fresh| {
                    keys.push((fresh.key, fresh.at))
                })
                .expect("the fixture's texts settle");
            for (key, at) in keys {
                if !pinning.memo.contains_key(&key) {
                    assert!(
                        pinned_keys.insert(key, at).is_none(),
                        "a pinned window is asked for twice"
                    );
                }
            }
            assert_eq!(
                settled_stream(&pinning),
                expected,
                "{}",
                spell_text(&index, &raw)
            );
            assert_eq!(pinning.stream().len(), formed.len());
        }
        assert_eq!(pinning.settles(), whole.settles());
        assert_eq!(whole.pinned_settles(), 0);
        assert_eq!(pinned_keys.len() as u64, pinning.pinned_settles());
        assert_eq!(
            pinning.memo_windows() + pinned_keys.len(),
            whole.memo_windows()
        );
        for key in pinning.memo.keys().chain(pinned_keys.keys()) {
            assert!(whole.memo.contains_key(key));
        }
        assert!(pinned_keys.values().any(|at| *at == 0));
        assert!(pinned_keys.values().any(|at| *at == 1));
        assert!(pinned_keys.values().all(|at| *at <= 1));
        let long = vec![tokens[2]; max_length + 1];
        let error = pinning
            .walk_text(&long, &mut formed)
            .expect_err("a text past the horizon");
        assert!(error.contains("past the walk's horizon"), "{error}");
    }

    /// A walk whose memos are released before every text settles every text as one that never releases, though it settles windows again, and a release leaves its memos empty. A walk whose engine alone is released before every text settles every text alike too, and settles no window again, because its own memo keeps every window. The texts run to length 5, an input and four rights, so the walk that never releases serves a window from its memo where the released walk settles every raw window that shares its key, the tokens past a boundary included, and the two agree on each, also where a record's `then:` stands behind a condition a boundary meets (`liveness::tests::boundary_hop_spec`).
    #[test]
    fn a_released_walk_settles_every_text_alike() {
        for index in [
            fixtures::mini(),
            crate::liveness::tests::boundary_hop_spec(),
        ] {
            let tokens = alphabet(&index).expect("the fixture has an alphabet");
            let mut kept = walk(&index);
            let mut released = walk(&index);
            let mut engine_released = walk(&index);
            let mut formed = Vec::new();
            for raw in texts(&tokens, 5) {
                kept.walk_text(&raw, &mut formed)
                    .expect("the fixture's texts settle");
                released.release();
                assert_eq!(released.memo_windows(), 0);
                released
                    .walk_text(&raw, &mut formed)
                    .expect("the fixture's texts settle");
                assert_eq!(settled_stream(&released), settled_stream(&kept));
                engine_released.release_engine();
                engine_released
                    .walk_text(&raw, &mut formed)
                    .expect("the fixture's texts settle");
                assert_eq!(settled_stream(&engine_released), settled_stream(&kept));
                assert_eq!(engine_released.memo_windows(), kept.memo_windows());
            }
            assert!(released.settles() > kept.settles());
            assert_eq!(engine_released.settles(), kept.settles());
        }
    }

    /// Two settled records under one label, here of one cell with and without connector pixels, are an error, and a record met again is not.
    #[test]
    fn a_label_two_settled_records_share_is_refused() {
        let index = fixtures::mini();
        let mut walk = walk(&index);
        let pea = fixtures::letter(&index, "qsPea");
        let mut formed = Vec::new();
        walk.walk_text(&[pea, pea], &mut formed)
            .expect("the fixture's texts settle");
        let settled = settled_stream(&walk).remove(0);
        assert!(walk.intern(&settled).is_ok());
        let extended = Settled {
            extension: settled.extension + 1,
            ..settled
        };
        let error = walk.intern(&extended).expect_err("the label is taken");
        assert!(
            error.contains("two settled records share the label"),
            "{error}"
        );
    }

    /// [`Walk::window_rights`]: a boundary at the first slot makes every deeper one `#NA`, the edge does the same, and a letter run reads all four.
    #[test]
    fn the_right_slots_stop_reaching_past_a_boundary_or_the_edge() {
        let index = fixtures::mini();
        let mut walk = walk(&index);
        let pea = walk.token_label(fixtures::letter(&index, "qsPea"));
        let space = walk.token_label(SPACE);
        let na = walk.labels.na;
        let edge = walk.labels.edge;
        assert_eq!(
            walk.window_rights(&[pea, space, pea, pea, pea], 0),
            [space, na, na, na]
        );
        assert_eq!(walk.window_rights(&[pea, pea], 0), [pea, edge, na, na]);
        assert_eq!(
            walk.window_rights(&[pea, pea, pea, pea, pea, pea], 0),
            [pea, pea, pea, pea]
        );
        assert_eq!(walk.window_rights(&[pea], 0), [edge, na, na, na]);
    }

    /// The namer dot is a boundary that does not lock: the letter after it keeps its raw label as the input a rule reads, where after a ZWNJ the same letter reads as its locked name, for a rune with an entry and for one without. Either boundary is the letter's left, and nothing reaches past the edge after the letter. The input is the same in the window [`Walk::walk_text_with`] hands its hook and in [`Walk::rule_windows`].
    #[test]
    fn the_namer_dot_does_not_lock_the_letter_after_it() {
        let index = fixtures::mini();
        assert!(
            !index.is_entry_bearing(fixtures::sym(&index, "qsIt")),
            "the fixture stopped being the one this case needs"
        );
        let mut walk = walk(&index);
        let mut formed = Vec::new();
        for (boundary, left, inputs) in [
            (
                NAMER_DOT,
                "periodcentered",
                [("qsPea", "qsPea"), ("qsIt", "qsIt")],
            ),
            (
                ZWNJ,
                "uni200C",
                [("qsPea", "qsPea.noentry"), ("qsIt", "qsIt.noentry")],
            ),
        ] {
            for (name, input) in inputs {
                let raw = [boundary, fixtures::letter(&index, name)];
                let mut hooked: Vec<(String, String)> = Vec::new();
                walk.walk_text_with(&raw, &mut formed, |labels, fresh| {
                    hooked.push((
                        labels.text(fresh.input).to_owned(),
                        labels.text(fresh.left).to_owned(),
                    ));
                })
                .expect("the fixture's texts settle");
                let at = spell_text(&index, &raw);
                assert_eq!(hooked, [(input.to_owned(), left.to_owned())], "{at}");
                let windows = walk.rule_windows(&formed);
                let spelled: Vec<[&str; 6]> = windows
                    .iter()
                    .map(|window| window.map(|label| walk.labels.text(label)))
                    .collect();
                assert_eq!(
                    spelled,
                    [[input, left, "#EDGE", "#NA", "#NA", "#NA"]],
                    "{at}"
                );
            }
        }
    }
}
