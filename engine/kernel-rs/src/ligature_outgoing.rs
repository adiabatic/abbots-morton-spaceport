//! The build-time check that each ligature stance keeps the outgoing joins of the trailing-component stance it maps to (its `outgoing:` declaration), which `ligature-outgoing` runs ([`Check`]) and a bare `run_build` run runs before its tables (`check` in engine/build-rs/src/outgoing.rs, whose module doc says which builds run it). The check settles both versions of each stance in the engine, so a local record that applies after a boundary and drops a join, moves it to another height, or joins where the source yields fails such a build before its tables are built. Both versions are settled after a boundary with no entry requirement, so incoming requirements and the unformed trailing component's internal left neighbor do not affect the result, and a formation guard that leaves the ligature unformed to keep an exit the ligature omits does not satisfy the check. A record that waits for a letter to the left, or for a join on that side, never applies here. Spec loading refuses such a `refuse`, `prefer` or `resolve` record of the ligature's own where it can move a join at an exit the stance inherits and the stance does not except (`refuse_unseen_conditions`, `engine/spec-rs/src/resolve.rs`), unless it is a declared replacement, which both versions hold. Three things go unseen by both: an exit that an unlock of the ligature's own grants only after a letter, one that its `pairings` or `require` tie to a joined entry, and a neighbor's own record, which loading does not judge here. Both versions meet the next letter's refusal of a join after this ligature, so they agree about it; the next letter's resolve against a `prefer` that only the authored version has moves a join in that version alone, but one that waits for a letter before the ligature applies in no window of the check. Under the isolated overlay the ss10 input substitution runs before formation, so `checked_configurations` in engine/build-rs/src/outgoing.rs leaves those configurations out of the request.
//!
//! **Projections.** For each mapped stance the check settles two single-stance versions of the ligature ([`Check::pair`]). The actual projection is the ligature as authored: its one stance, and the policy records that can apply to that stance ([`projected_policy`]). The expected projection is the same stance carrying the source stance's outgoing stroke instead of the ligature's own policy: each source exit row's scope (on the ligature's own row where it has one, on the source's row where it has none), each source exit unlock with no left, word-position or self-entry condition and no entry or pairing that the stance does not already carry, and each source policy record that projects onto the exit side ([`outgoing_policy_record`], the rule `outgoing_policy_record` in engine/spec-rs/src/resolve.rs applies when spec loading carries a trailing component's records into a ligature), restanced to the ligature stance. A declared exception drops the exit row (`surface.exits.<height>`), the unlocks of one feature and height (`surface.unlocks.<feature>.<height>`) or the record (`policy.<kind>.<id>`) it names, and a declared replacement puts the local record with the id it names (`policy.<kind>.<id>`), as authored, where the excepted record would be. A class the source's rune-local groups define is renamed `<source>.<group>` and its members carried in the expected projection's groups, updating a group of that name the ligature already holds in place and appending one it does not, in the order the exit scopes, the policy records and then the unlocks name them; an excepted unlock's classes are renamed and carried even though the unlock is dropped. Both projections drop the stance's entry requirement and have a policy order of that stance alone. Each projection is the spec with the ligature replaced, written as a dump ([`crate::emit`]) and parsed again ([`crate::parse`]), so its symbols are minted in the order a dump of it mints them and it settles as `settle-cases` settles that dump.
//!
//! **Windows.** The right-hand windows ([`right_windows`]) are every pair of tokens from the spec's runes, in rune order, and the four boundaries (the edge, the space, the ZWNJ and the namer dot), followed by the edge twice; then, for each rune's policy records (refuse, prefer, extend, contract, resolve, each in declaration order) with a right condition, every window that satisfies one of the condition's `then:` chains ([`condition_paths`], each slot drawn from the tokens its condition names, [`condition_tokens`]), both as it is when it fills at least three slots and shifted one slot right behind the rune itself when it fills at most three, padded with the edge and kept the first time it is met among these chain windows. A chain window that equals a pair window is settled and counted again. Each window is settled after each of the four boundaries as the left, the left innermost.
//!
//! **Verdict.** The check visits the mappings in request order and, within each, the configurations in request order; one mapping under one configuration is a unit. Within a unit it settles every window under the actual projection, then every window under the expected one, then compares them in window order. A refusal bucketed `E-UNREACHABLE` ([`crate::cases::raise_bucket`]) is tolerated: under the expected projection the window is skipped, and under the actual one it has no junction. Any other refusal ends the check as a refusal: the actual projection's first refusal in window order, or where it has none the expected projection's, whatever mismatch the unit holds and wherever in the window order it falls. A unit with no such refusal ends the check at its first window whose expected junction differs from the actual one, as a mismatch: a lost outgoing yield where the expected projection does not join, a lost junction where the actual one does not, a moved junction where both join at different heights. A mismatch and a refusal each name where they fell ([`Location`]): the mapping, the configuration, the left and the window. A refusal also names the projection that refused ([`Projection`]) and carries the engine's bucket and message ([`Refusal`]). The verdict is the first unit's in this order that ends the check, or a clean check counting every unit's windows under each projection.
//!
//! **Fan-out.** [`crate::fanout::claim_positions`] runs the units `workers` at once, each with an engine per projection, and reports the failure at the earliest position, before which every unit has run, so the verdict is the same at any width. A mapping's two projections are built by the first of its units to run and released when its last one ends, so at most a few mappings' projections are held at once.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, PoisonError};

use crate::cases::{RAISE_UNREACHABLE, raise_bucket};
use crate::emit::{emit_spec, json_string};
use crate::engine::{Engine, EngineModes, Slots};
use crate::fanout::claim_positions;
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::model::{
    Condition, Interner, Policy, PolicyRecord, ResolvedSpec, Rune, Spec, Stance, Surface,
    SurfaceRow, Sym, Table, Unlock, When,
};
use crate::outgoing_request::{CannedAnswers, CaseOutcome, OutgoingRequest, case_outcome};
use crate::parse::parse_spec;
use crate::types::{LeftContext, RightToken, TokenKind};

/// The four boundaries in the check's order: the token list's last four entries, and the lefts each window is settled after.
pub const BOUNDARIES: [TokenKind; 4] = [
    TokenKind::Edge,
    TokenKind::Space,
    TokenKind::Zwnj,
    TokenKind::NamerDot,
];

/// The policy record kinds in the order the check reads a rune's records.
const KINDS: [&str; 5] = ["refuse", "prefer", "extend", "contract", "resolve"];

/// One configuration to check: its token, which names it in a mismatch, and its feature names.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Config {
    pub token: String,
    pub features: Vec<String>,
}

/// Where the check's windows are settled: through an engine per projection and configuration, or from canned answers ([`CannedAnswers`]).
#[derive(Clone, Copy, Debug)]
pub enum Settle<'a> {
    Engine(EngineModes),
    Canned(&'a CannedAnswers),
}

/// The check's answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Verdict {
    /// Every window agrees: how many mappings were checked and how many windows were settled under each projection.
    Clean { mappings: usize, windows: u64 },
    /// The first window whose junctions differ.
    Mismatch(Box<Mismatch>),
    /// The first refusal outside `E-UNREACHABLE`.
    Refusal(Box<Refusal>),
}

/// Where a mismatch or a refusal fell: the ligature and its stance (each by its `name`), the trailing component and the source stance, the configuration, and the window's left boundary and its four right slots (a rune name or a boundary's kind).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Location {
    pub ligature: String,
    pub stance: String,
    pub source: String,
    pub source_stance: String,
    pub config: String,
    pub left: &'static str,
    pub right: [String; 4],
}

/// One mismatch, with what `mismatch_message` in engine/build-rs/src/outgoing.rs names: where it fell, and the expected and actual junctions.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Mismatch {
    pub location: Location,
    pub expected: Option<String>,
    pub actual: Option<String>,
}

/// One refusal outside `E-UNREACHABLE`, with what `refusal_message` in engine/build-rs/src/outgoing.rs names (where it fell, the projection that refused, and the engine's message) and the engine's bucket, which `settle.SettleError` carries beside the message.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Refusal {
    pub location: Location,
    pub projection: Projection,
    pub bucket: String,
    pub message: String,
}

/// One of a mapping's two projections: the ligature as authored, or the ligature carrying its source stance's outgoing stroke.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Projection {
    Actual = 0,
    Expected = 1,
}

impl Projection {
    /// The projection's name in an answer and in a fault: `actual` for the ligature as authored, `expected` for the ligature carrying its source stance's outgoing stroke.
    pub fn as_str(self) -> &'static str {
        match self {
            Projection::Actual => "actual",
            Projection::Expected => "expected",
        }
    }
}

/// One window's settlement under one projection: tolerated as unreachable, or the settled record's junction as a symbol of the check's own spec.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Outcome {
    Tolerated,
    Junction(Option<Sym>),
}

/// Why a unit stops the run: a verdict that ends the check, or a fault, which fails the run.
enum Stop {
    Verdict(Verdict),
    Fault(String),
}

/// The symbols the projections compare against, each `None` when the spec never mentions it, in which case no field can hold it.
struct Words {
    stance: Option<Sym>,
    entry: Option<Sym>,
    exit: Option<Sym>,
    none: Option<Sym>,
    refuse: Option<Sym>,
    prefer: Option<Sym>,
    extend: Option<Sym>,
    contract: Option<Sym>,
}

/// One request mapping resolved against the spec.
struct Mapping {
    /// The ligature's and the trailing component's positions among the spec's runes.
    ligature: usize,
    source_rune: usize,
    /// The stance's and the source stance's keys.
    stance: Sym,
    source_stance: Sym,
    exceptions: HashSet<String>,
    /// Each excepted source policy path with a replacement, and the position of the local record of the same kind that stands for it.
    replacements: HashMap<String, usize>,
    /// The names a mismatch reports: the ligature's and the stance's `name`, the trailing component as the sequence names it, and the source stance as the declaration names it or the default fills it in.
    names: [String; 4],
}

/// One projection, indexed: its spec, the ligature's letter token, every check token as this spec spells it, and each configuration's features.
struct Projected {
    index: SpecIndex,
    ligature: RightToken,
    tokens: Vec<RightToken>,
    features: Vec<Vec<Sym>>,
}

/// One mapping's two projections, the actual one first.
type Pair = [Projected; 2];

/// One mapping's projections while its units run: built by the first unit to need them and dropped when the last of its units ends.
struct Held {
    pair: Mutex<Option<Arc<Pair>>>,
    remaining: AtomicUsize,
}

/// The check over one spec and one request: the mappings resolved, the configurations and the windows.
pub struct Check<'i> {
    index: &'i SpecIndex,
    words: Words,
    configs: Vec<Config>,
    mappings: Vec<Mapping>,
    /// The token list: the spec's runes by key in rune order, then the four [`BOUNDARIES`].
    letters: Vec<Sym>,
    windows: Vec<[u16; 4]>,
}

impl<'i> Check<'i> {
    /// Resolves the request's mappings against the spec and generates the windows. A mapping that names no modeled ligature, a stance the ligature lacks, a trailing component the spec does not model or a stance it lacks, a source stance to default to on a component with none, or a replacement the check would read (one for an excepted source record) that is not `policy.<kind>[<index>]` with the excepted record's kind and the position of one of the ligature's own records of that kind, is an error, and so are mappings out of the spec's rune and stance order, and a window chain longer than the four right slots.
    pub fn new(
        index: &'i SpecIndex,
        request: &OutgoingRequest,
        configs: Vec<Config>,
    ) -> Result<Self, String> {
        let words = Words {
            stance: index.sym_of("stance"),
            entry: index.sym_of("entry"),
            exit: index.sym_of("exit"),
            none: index.sym_of("none"),
            refuse: index.sym_of("refuse"),
            prefer: index.sym_of("prefer"),
            extend: index.sym_of("extend"),
            contract: index.sym_of("contract"),
        };
        let runes: Vec<&(Sym, Rune)> = index.runes().iter().collect();
        let letters: Vec<Sym> = runes.iter().map(|(key, _)| *key).collect();
        let mut mappings = Vec::with_capacity(request.mappings.len());
        let mut previous: Option<(usize, usize)> = None;
        for (position, declaration) in request.mappings.iter().enumerate() {
            let at = |message: String| format!("mappings[{position}]: {message}");
            let ligature = index
                .sym_of(&declaration.ligature)
                .and_then(|name| letters.iter().position(|key| *key == name))
                .ok_or_else(|| {
                    at(format!(
                        "{} is not a rune this spec models",
                        declaration.ligature
                    ))
                })?;
            let rune = &runes[ligature].1;
            let Some(trailing) = rune.sequence.as_ref().and_then(|sequence| sequence.last()) else {
                return Err(at(format!(
                    "{} has no sequence, so no stance of it maps an outgoing stroke",
                    declaration.ligature
                )));
            };
            let (stance_position, stance) = index
                .sym_of(&declaration.stance)
                .and_then(|name| {
                    rune.stances
                        .iter()
                        .enumerate()
                        .find(|(_, (key, _))| *key == name)
                })
                .map(|(stance_position, (_, stance))| (stance_position, stance))
                .ok_or_else(|| {
                    at(format!(
                        "{} has no stance {}",
                        declaration.ligature, declaration.stance
                    ))
                })?;
            if previous.is_some_and(|earlier| earlier >= (ligature, stance_position)) {
                return Err(at(format!(
                    "{}.{} is listed out of the spec's rune and stance order",
                    declaration.ligature, declaration.stance
                )));
            }
            previous = Some((ligature, stance_position));
            let trailing_text = index.resolve(*trailing);
            let source_rune = letters
                .iter()
                .position(|key| key == trailing)
                .ok_or_else(|| {
                    at(format!(
                        "{}'s trailing component {trailing_text} is not a rune this spec models",
                        declaration.ligature
                    ))
                })?;
            let source = &runes[source_rune].1;
            let source_stance = match &declaration.source {
                Some(named) => index
                    .sym_of(named)
                    .filter(|name| source.stances.iter().any(|(key, _)| key == name))
                    .ok_or_else(|| at(format!("{trailing_text} has no stance {named}")))?,
                None => source
                    .stances
                    .iter()
                    .next()
                    .map(|(key, _)| *key)
                    .ok_or_else(|| at(format!("{trailing_text} has no stance to default to")))?,
            };
            let exceptions: HashSet<String> = declaration.exceptions.iter().cloned().collect();
            let mut replacements = HashMap::default();
            for (kind, name) in KINDS.iter().enumerate() {
                for record in records(&source.policy, kind) {
                    let Some(path) = policy_path(record, name, |id| index.resolve(id)) else {
                        continue;
                    };
                    if !exceptions.contains(&path) {
                        continue;
                    }
                    let Some((_, local)) = declaration
                        .replacements
                        .iter()
                        .find(|(replaced, _)| *replaced == path)
                    else {
                        continue;
                    };
                    let local_index = replacement_index(local, name, records(&rune.policy, kind), |id| index.resolve(id))
                        .ok_or_else(|| {
                            at(format!(
                                "{path}'s replacement {local} is not policy.{name}.<id> naming one of {}'s {} {name} records",
                                declaration.ligature,
                                records(&rune.policy, kind).len()
                            ))
                        })?;
                    replacements.insert(path, local_index);
                }
            }
            mappings.push(Mapping {
                ligature,
                source_rune,
                stance: index
                    .sym_of(&declaration.stance)
                    .expect("the stance was found by this name"),
                source_stance,
                exceptions,
                replacements,
                names: [
                    index.resolve(rune.name).to_owned(),
                    index.resolve(stance.name).to_owned(),
                    trailing_text.to_owned(),
                    index.resolve(source_stance).to_owned(),
                ],
            });
        }
        let windows = right_windows(index, &letters)?;
        Ok(Self {
            index,
            words,
            configs,
            mappings,
            letters,
            windows,
        })
    }

    /// The right-hand windows, each slot an index into the token list ([`Check::token_name`]).
    #[cfg(test)]
    fn windows(&self) -> &[[u16; 4]] {
        &self.windows
    }

    /// A token's name as a mismatch reports it: a rune's key, or a boundary's kind.
    pub fn token_name(&self, token: u16) -> &str {
        let token = usize::from(token);
        match self.letters.get(token) {
            Some(rune) => self.index.resolve(*rune),
            None => BOUNDARIES[token - self.letters.len()].as_str(),
        }
    }

    /// One mapping's two projections, the actual one and then the expected one, each as the canonical dump the check settles it from.
    #[cfg(test)]
    fn projections(&self, mapping: usize) -> [String; 2] {
        self.project(&self.mappings[mapping])
            .map(|spec| emit_spec(&spec))
    }

    /// Runs the check over every mapping and configuration, `workers` units at once, settling as `settle` says, and returns the verdict ([`Verdict`]). A fault, such as a canned answer that is missing or does not read, or a projection whose features or tokens its spec does not name, is the error.
    pub fn run(&self, settle: Settle<'_>, workers: usize) -> Result<Verdict, String> {
        let configs = self.configs.len();
        let held: Vec<Held> = self
            .mappings
            .iter()
            .map(|_| Held {
                pair: Mutex::new(None),
                remaining: AtomicUsize::new(configs),
            })
            .collect();
        let work: Vec<(usize, (usize, usize))> = (0..self.mappings.len())
            .flat_map(|mapping| (0..configs).map(move |config| (mapping, config)))
            .enumerate()
            .collect();
        let workers = workers.min(work.len()).max(1);
        let answered = claim_positions(&work, workers, |&(mapping, config)| {
            let result = self.unit(mapping, config, settle, &held[mapping]);
            if held[mapping].remaining.fetch_sub(1, Ordering::AcqRel) == 1 {
                held[mapping]
                    .pair
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner)
                    .take();
            }
            result
        });
        match answered {
            Ok(units) => Ok(Verdict::Clean {
                mappings: self.mappings.len(),
                windows: units.iter().map(|(_, windows)| windows).sum(),
            }),
            Err(Stop::Verdict(verdict)) => Ok(verdict),
            Err(Stop::Fault(message)) => Err(message),
        }
    }

    /// One mapping under one configuration: both projections' outcomes, then the comparison. Answers how many windows it settled under each projection.
    fn unit(
        &self,
        mapping: usize,
        config: usize,
        settle: Settle<'_>,
        held: &Held,
    ) -> Result<u64, Stop> {
        let outcomes = match settle {
            Settle::Engine(modes) => {
                let pair = {
                    let mut built = held.pair.lock().unwrap_or_else(PoisonError::into_inner);
                    match &*built {
                        Some(pair) => Arc::clone(pair),
                        None => {
                            let pair =
                                Arc::new(self.pair(&self.mappings[mapping]).map_err(Stop::Fault)?);
                            *built = Some(Arc::clone(&pair));
                            pair
                        }
                    }
                };
                let actual =
                    self.settle_engine(&pair, mapping, config, Projection::Actual, modes)?;
                let expected =
                    self.settle_engine(&pair, mapping, config, Projection::Expected, modes)?;
                [actual, expected]
            }
            Settle::Canned(answers) => {
                let actual = self.settle_canned(answers, mapping, config, Projection::Actual)?;
                let expected =
                    self.settle_canned(answers, mapping, config, Projection::Expected)?;
                [actual, expected]
            }
        };
        let [actual, expected] = outcomes;
        for (position, (got, wanted)) in actual.iter().zip(&expected).enumerate() {
            let Outcome::Junction(wanted) = *wanted else {
                continue;
            };
            let got = match *got {
                Outcome::Tolerated => None,
                Outcome::Junction(junction) => junction,
            };
            if got != wanted {
                return Err(Stop::Verdict(Verdict::Mismatch(Box::new(
                    self.mismatch(mapping, config, position, wanted, got),
                ))));
            }
        }
        Ok(expected.len() as u64)
    }

    /// Where the case at `position` of one mapping under one configuration falls: that mapping and configuration, and the window `position / 4` of the window list after the left `position % 4` of the [`BOUNDARIES`], as a projection's outcomes list the cases.
    fn location(&self, mapping: usize, config: usize, position: usize) -> Location {
        let [ligature, stance, source, source_stance] = self.mappings[mapping].names.clone();
        let window = self.windows[position / BOUNDARIES.len()];
        Location {
            ligature,
            stance,
            source,
            source_stance,
            config: self.configs[config].token.clone(),
            left: BOUNDARIES[position % BOUNDARIES.len()].as_str(),
            right: window.map(|token| self.token_name(token).to_owned()),
        }
    }

    fn mismatch(
        &self,
        mapping: usize,
        config: usize,
        position: usize,
        expected: Option<Sym>,
        actual: Option<Sym>,
    ) -> Mismatch {
        let height =
            |junction: Option<Sym>| junction.map(|height| self.index.resolve(height).to_owned());
        Mismatch {
            location: self.location(mapping, config, position),
            expected: height(expected),
            actual: height(actual),
        }
    }

    /// Every window's outcome under one of a mapping's projections and one configuration, settled through a fresh engine with its trace memo on, as `settle-cases` settles a batch, or the first refusal outside `E-UNREACHABLE` as a verdict that names where it fell and the projection.
    fn settle_engine(
        &self,
        pair: &Pair,
        mapping: usize,
        config: usize,
        projection: Projection,
        modes: EngineModes,
    ) -> Result<Vec<Outcome>, Stop> {
        let projected = &pair[projection as usize];
        let mut engine = Engine::with_modes(
            &projected.index,
            projected.features[config].clone(),
            EngineModes {
                trace_memo: true,
                explain_ranking: false,
                ..modes
            },
        );
        let lefts = BOUNDARIES.map(LeftContext::boundary);
        let mut heights: Vec<(Sym, Sym)> = Vec::new();
        let mut outcomes = Vec::with_capacity(self.windows.len() * BOUNDARIES.len());
        for (at, window) in self.windows.iter().enumerate() {
            let [first, second, third, fourth] =
                window.map(|token| projected.tokens[usize::from(token)]);
            let slots = Slots::new(first, second, third, fourth);
            for (side, left) in lefts.iter().enumerate() {
                match engine
                    .with_settled(left, projected.ligature, slots, |settled| settled.junction)
                {
                    Ok(None) => outcomes.push(Outcome::Junction(None)),
                    Ok(Some(junction)) => {
                        let height = match heights.iter().find(|(held, _)| *held == junction) {
                            Some((_, height)) => *height,
                            None => {
                                let text = projected.index.resolve(junction);
                                let height = self.index.sym_of(text).ok_or_else(|| {
                                    Stop::Fault(format!("a projection settles to the junction {text}, which the spec never mentions"))
                                })?;
                                heights.push((junction, height));
                                height
                            }
                        };
                        outcomes.push(Outcome::Junction(Some(height)));
                    }
                    Err(error) if raise_bucket(&error) == RAISE_UNREACHABLE => {
                        outcomes.push(Outcome::Tolerated);
                    }
                    Err(error) => {
                        return Err(Stop::Verdict(Verdict::Refusal(Box::new(Refusal {
                            location: self.location(mapping, config, at * BOUNDARIES.len() + side),
                            projection,
                            bucket: raise_bucket(&error).to_owned(),
                            message: error.message().to_owned(),
                        }))));
                    }
                }
            }
        }
        Ok(outcomes)
    }

    /// Every window's outcome under one of a mapping's projections and one configuration from the canned answers, read in window order, or the first refusal outside `E-UNREACHABLE` as a verdict that names where it fell and the projection. A projection the answers do not hold, or whose answers end or do not read before the check is done with them, is a fault.
    fn settle_canned(
        &self,
        answers: &CannedAnswers,
        mapping: usize,
        config: usize,
        projection: Projection,
    ) -> Result<Vec<Outcome>, Stop> {
        let names = &self.mappings[mapping].names;
        let what = || {
            format!(
                "the {} projection of {}.{} under {}",
                projection.as_str(),
                names[0],
                names[1],
                self.configs[config].token
            )
        };
        let results = answers
            .answers
            .get(mapping)
            .and_then(|configs| configs.get(config))
            .and_then(|pair| pair[projection as usize].as_ref())
            .ok_or_else(|| Stop::Fault(format!("the canned answers hold none for {}", what())))?;
        let count = self.windows.len() * BOUNDARIES.len();
        let mut outcomes = Vec::with_capacity(count);
        for position in 0..count {
            let result = results.get(position).ok_or_else(|| {
                Stop::Fault(format!(
                    "the canned answers for {} end at window {position} of {count}",
                    what()
                ))
            })?;
            match case_outcome(result).map_err(Stop::Fault)? {
                CaseOutcome::Settled { junction: None } => outcomes.push(Outcome::Junction(None)),
                CaseOutcome::Settled {
                    junction: Some(text),
                } => {
                    let height = self.index.sym_of(text).ok_or_else(|| {
                        Stop::Fault(format!(
                            "a canned answer for {} settles to the junction {text}, which the spec never mentions",
                            what()
                        ))
                    })?;
                    outcomes.push(Outcome::Junction(Some(height)));
                }
                CaseOutcome::Refused { bucket, .. } if bucket == RAISE_UNREACHABLE => {
                    outcomes.push(Outcome::Tolerated);
                }
                CaseOutcome::Refused { bucket, message } => {
                    return Err(Stop::Verdict(Verdict::Refusal(Box::new(Refusal {
                        location: self.location(mapping, config, position),
                        projection,
                        bucket,
                        message,
                    }))));
                }
            }
        }
        Ok(outcomes)
    }

    /// One mapping's projections indexed, each from its dump parsed again ([`Check::project`]), with the tokens and features the check settles under.
    fn pair(&self, mapping: &Mapping) -> Result<Pair, String> {
        let [actual, expected] = self.project(mapping);
        Ok([
            self.indexed(&actual, mapping)?,
            self.indexed(&expected, mapping)?,
        ])
    }

    fn indexed(&self, spec: &Spec, mapping: &Mapping) -> Result<Projected, String> {
        let text = emit_spec(spec);
        let index = SpecIndex::new(parse_spec(&text).map_err(|error| {
            format!(
                "a projection of {} does not parse back: {error}",
                mapping.names[0]
            )
        })?);
        let letter = |name: Sym| -> Result<RightToken, String> {
            let text = self.index.resolve(name);
            index
                .sym_of(text)
                .and_then(|sym| index.letter(sym))
                .ok_or_else(|| {
                    format!(
                        "a projection of {} registers no family {text}",
                        mapping.names[0]
                    )
                })
        };
        let mut tokens = Vec::with_capacity(self.letters.len() + BOUNDARIES.len());
        for rune in &self.letters {
            tokens.push(letter(*rune)?);
        }
        tokens.extend(
            BOUNDARIES.map(|kind| RightToken::of_kind(kind).expect("a boundary has a token")),
        );
        let ligature = letter(
            self.index
                .runes()
                .iter()
                .nth(mapping.ligature)
                .map(|(_, rune)| rune.name)
                .expect("a resolved position"),
        )?;
        let mut features = Vec::with_capacity(self.configs.len());
        for config in &self.configs {
            features.push(
                config
                    .features
                    .iter()
                    .map(|name| {
                        index.sym_of(name).ok_or_else(|| {
                            format!(
                                "{} names {name}, a feature this spec never mentions",
                                config.token
                            )
                        })
                    })
                    .collect::<Result<Vec<Sym>, String>>()?,
            );
        }
        Ok(Projected {
            index,
            ligature,
            tokens,
            features,
        })
    }

    /// One mapping's actual and expected projections as specs, as the module docstring says. Both share one pool: the spec's own, with the expected projection's renamed groups interned into it.
    fn project(&self, mapping: &Mapping) -> [Spec; 2] {
        let spec = self.index.spec();
        let words = &self.words;
        let runes: Vec<&(Sym, Rune)> = spec.root.runes.iter().collect();
        let rune = &runes[mapping.ligature].1;
        let stance = stance_of(rune, mapping.stance);
        let source_rune = &runes[mapping.source_rune].1;
        let source = stance_of(source_rune, mapping.source_stance);
        let mut symbols = spec.symbols.clone();
        let mut renamer = Renamer {
            source_groups: &source_rune.policy.groups,
            source_name: spec.symbols.resolve(source_rune.name).to_owned(),
            groups: rune.policy.groups.iter().cloned().collect(),
            symbols: &mut symbols,
        };
        let mut exits: Vec<(Sym, SurfaceRow)> = stance.surface.exits.iter().cloned().collect();
        for (height, row) in source.surface.exits.iter() {
            let path = format!("surface.exits.{}", spec.symbols.resolve(*height));
            if mapping.exceptions.contains(&path) {
                continue;
            }
            let scope: Vec<Condition> = row
                .scope
                .iter()
                .map(|item| renamer.condition(item))
                .collect();
            match exits.iter_mut().find(|(held, _)| held == height) {
                Some((_, local)) => local.scope = scope,
                None => exits.push((
                    *height,
                    SurfaceRow {
                        scope,
                        ..row.clone()
                    },
                )),
            }
        }
        let mut inherited: [Vec<PolicyRecord>; 5] = Default::default();
        for (kind, name) in KINDS.iter().enumerate() {
            for record in records(&source_rune.policy, kind) {
                let path = policy_path(record, name, |id| spec.symbols.resolve(id));
                if let Some(path) = path.filter(|path| mapping.exceptions.contains(path)) {
                    if let Some(local) = mapping.replacements.get(&path) {
                        inherited[kind].push(records(&rune.policy, kind)[*local].clone());
                    }
                    continue;
                }
                if let Some(projected) = outgoing_policy_record(record, source, stance.name, words)
                {
                    let when = renamer.when(&projected.when);
                    inherited[kind].push(PolicyRecord { when, ..projected });
                }
            }
        }
        let mut unlocks = stance.surface.unlocks.clone();
        for unlock in &source.surface.unlocks {
            let Some(height) = unlock.exit else {
                continue;
            };
            if unlock.entry.is_some() || unlock.pairing.is_some() {
                continue;
            }
            if unlock.when.as_ref().is_some_and(|when| {
                when.left.is_some() || when.self_entry.is_some() || when.word.is_some()
            }) {
                continue;
            }
            let inherited_unlock = Unlock {
                when: unlock.when.as_ref().map(|when| renamer.when(when)),
                ..unlock.clone()
            };
            let path = format!(
                "surface.unlocks.{}.{}",
                spec.symbols.resolve(unlock.feature),
                spec.symbols.resolve(height)
            );
            if !mapping.exceptions.contains(&path) && !unlocks.contains(&inherited_unlock) {
                unlocks.push(inherited_unlock);
            }
        }
        let groups = table(renamer.groups);
        let [refuse, prefer, extend, contract, resolve] = inherited;
        let expected_policy = Policy {
            order: Vec::new(),
            refuse,
            prefer,
            extend,
            contract,
            resolve,
            groups,
        };
        let expected_stance = Stance {
            surface: Surface {
                exits: table(exits),
                unlocks,
                ..stance.surface.clone()
            },
            ..stance.clone()
        };
        let actual = single_stance(
            rune,
            stance.clone(),
            projected_policy(&rune.policy, stance.name, words),
            words.entry,
        );
        let expected = single_stance(rune, expected_stance, expected_policy, words.entry);
        let with = |replaced: Rune| Spec {
            symbols: symbols.clone(),
            root: ResolvedSpec {
                runes: {
                    let mut runes = Table::new();
                    for (position, (key, held)) in spec.root.runes.iter().enumerate() {
                        runes.push(
                            *key,
                            if position == mapping.ligature {
                                replaced.clone()
                            } else {
                                held.clone()
                            },
                        );
                    }
                    runes
                },
                registry: spec.root.registry.clone(),
            },
        };
        [with(actual), with(expected)]
    }
}

/// The policy list of one kind, by its position in [`KINDS`].
fn records(policy: &Policy, kind: usize) -> &[PolicyRecord] {
    match kind {
        0 => &policy.refuse,
        1 => &policy.prefer,
        2 => &policy.extend,
        3 => &policy.contract,
        _ => &policy.resolve,
    }
}

/// The path an exception names a source record by, `policy.<kind>.<id>`, or `None` for a record without an id, which none can name.
fn policy_path<'a>(
    record: &PolicyRecord,
    kind: &str,
    text: impl Fn(Sym) -> &'a str,
) -> Option<String> {
    record.id.map(|id| format!("policy.{kind}.{}", text(id)))
}

/// The position among `local`, the ligature's records of the excepted record's kind, of the one a replacement names, the first with the id of `policy.<kind>.<id>`. A ligature's own records precede those it inherits. `None` for any other text and where no record answers to it.
fn replacement_index<'a>(
    replacement: &str,
    kind: &str,
    local: &[PolicyRecord],
    text: impl Fn(Sym) -> &'a str,
) -> Option<usize> {
    let id = replacement
        .strip_prefix("policy.")?
        .strip_prefix(kind)?
        .strip_prefix('.')?;
    local
        .iter()
        .position(|record| record.id.is_some_and(|held| text(held) == id))
}

fn stance_of(rune: &Rune, key: Sym) -> &Stance {
    rune.stances
        .iter()
        .find(|(held, _)| *held == key)
        .map(|(_, stance)| stance)
        .expect("a resolved stance")
}

fn table<T>(entries: Vec<(Sym, T)>) -> Table<T> {
    let mut table = Table::new();
    for (key, value) in entries {
        table.push(key, value);
    }
    table
}

/// The value a pattern (a record's `cell`, `over` or `pick`) gives `key`, or `None` when it gives none.
fn pattern_value(pattern: &Table<Sym>, key: Option<Sym>) -> Option<Sym> {
    let key = key?;
    pattern
        .iter()
        .find(|(held, _)| *held == key)
        .map(|(_, value)| *value)
}

/// A ligature reduced to one stance: the stance without its entry requirement, and `policy` with an order of that stance alone.
fn single_stance(rune: &Rune, mut stance: Stance, policy: Policy, entry: Option<Sym>) -> Rune {
    stance.surface.require.retain(|side| Some(*side) != entry);
    let name = stance.name;
    let mut stances = Table::new();
    stances.push(name, stance);
    Rune {
        name: rune.name,
        codepoint: rune.codepoint,
        sequence: rune.sequence.clone(),
        ductus: rune.ductus.clone(),
        notes: rune.notes.clone(),
        mono: rune.mono.clone(),
        stances,
        policy: Policy {
            order: vec![name],
            ..policy
        },
    }
}

/// The ligature's policy records that can apply to `stance`: those that name no stance or that stance, whose `cell`, `over` and `pick` patterns name no other stance.
fn projected_policy(policy: &Policy, stance: Sym, words: &Words) -> Policy {
    let applies = |record: &&PolicyRecord| {
        if record.stance.is_some_and(|named| named != stance) {
            return false;
        }
        [&record.cell, &record.over, &record.pick]
            .into_iter()
            .flatten()
            .all(|pattern| pattern_value(pattern, words.stance).is_none_or(|named| named == stance))
    };
    let kept = |list: &[PolicyRecord]| list.iter().filter(applies).cloned().collect();
    Policy {
        order: policy.order.clone(),
        refuse: kept(&policy.refuse),
        prefer: kept(&policy.prefer),
        extend: kept(&policy.extend),
        contract: kept(&policy.contract),
        resolve: kept(&policy.resolve),
        groups: policy.groups.clone(),
    }
}

/// A trailing component's exit-side policy record projected onto the ligature stance `target`, or `None` when it does not apply, by the rule `outgoing_policy_record` in engine/spec-rs/src/resolve.rs states for spec loading. It applies when it names no stance or the source stance and no entry, reads no left neighbor, word position or self entry, and is an extend or a contract naming one of the source's exit heights (its exit rows' and its exit unlocks'), a prefer whose `cell`, and `over` where it has one, name the exit side alone at one of those heights or `none`, or a refuse naming one of those heights or no exit.
fn outgoing_policy_record(
    record: &PolicyRecord,
    source: &Stance,
    target: Sym,
    words: &Words,
) -> Option<PolicyRecord> {
    if record.stance.is_some_and(|named| named != source.name) || record.entry.is_some() {
        return None;
    }
    let when = &record.when;
    if when.left.is_some() || when.word.is_some() || when.self_entry.is_some() {
        return None;
    }
    let heights: Vec<Sym> = source
        .surface
        .exits
        .iter()
        .map(|(height, _)| *height)
        .chain(
            source
                .surface
                .unlocks
                .iter()
                .filter_map(|unlock| unlock.exit),
        )
        .collect();
    let exit_only = |pattern: &Table<Sym>| {
        !pattern.is_empty() && pattern.iter().all(|(key, _)| Some(*key) == words.exit)
    };
    let kind = Some(record.kind);
    if kind == words.prefer {
        let cell = record.cell.as_ref().filter(|cell| !cell.is_empty())?;
        if !exit_only(cell) || record.over.as_ref().is_some_and(|over| !exit_only(over)) {
            return None;
        }
        let named_heights = [Some(cell), record.over.as_ref()]
            .into_iter()
            .flatten()
            .filter(|pattern| !pattern.is_empty())
            .all(|pattern| {
                pattern_value(pattern, words.exit)
                    .is_some_and(|exit| heights.contains(&exit) || Some(exit) == words.none)
            });
        if !named_heights {
            return None;
        }
    } else if kind == words.refuse {
        if record.exit.is_some_and(|exit| !heights.contains(&exit)) {
            return None;
        }
    } else if !(kind == words.extend || kind == words.contract)
        || !record.exit.is_some_and(|exit| heights.contains(&exit))
    {
        return None;
    }
    Some(PolicyRecord {
        stance: Some(target),
        ..record.clone()
    })
}

/// Renames the classes a source's rune-local groups define as the expected projection carries them, `<source>.<group>`, and records each renamed group's members in the projection's groups, keeping a group the ligature already holds at its place.
struct Renamer<'a> {
    source_groups: &'a Table<Vec<Sym>>,
    source_name: String,
    groups: Vec<(Sym, Vec<Sym>)>,
    symbols: &'a mut Interner,
}

impl Renamer<'_> {
    fn condition(&mut self, value: &Condition) -> Condition {
        let mut klass = Vec::with_capacity(value.klass.len());
        for group in &value.klass {
            match self.source_groups.iter().find(|(name, _)| name == group) {
                Some((_, members)) => {
                    let renamed = format!("{}.{}", self.source_name, self.symbols.resolve(*group));
                    let key = self.symbols.intern(&renamed);
                    match self.groups.iter_mut().find(|(name, _)| *name == key) {
                        Some((_, held)) => held.clone_from(members),
                        None => self.groups.push((key, members.clone())),
                    }
                    klass.push(key);
                }
                None => klass.push(*group),
            }
        }
        let except_ = value
            .except_
            .iter()
            .map(|item| self.condition(item))
            .collect();
        let then = value
            .then
            .as_ref()
            .map(|then| Box::new(self.condition(then)));
        Condition {
            family: value.family.clone(),
            klass,
            stance: value.stance.clone(),
            joined_at: value.joined_at,
            stroke: value.stroke,
            is_token: value.is_token,
            except_,
            then,
        }
    }

    fn when(&mut self, value: &When) -> When {
        When {
            right: value.right.as_ref().map(|right| self.condition(right)),
            ..value.clone()
        }
    }
}

/// The right-hand windows over the token list `letters` and the four [`BOUNDARIES`], in the order the module docstring gives. A chain that fills more than the four right slots is an error.
pub fn right_windows(index: &SpecIndex, letters: &[Sym]) -> Result<Vec<[u16; 4]>, String> {
    let count = u16::try_from(letters.len() + BOUNDARIES.len())
        .map_err(|_| "the check's tokens outnumber a window slot's index".to_owned())?;
    let edge = count - 4;
    let mut windows: Vec<[u16; 4]> = Vec::new();
    for first in 0..count {
        for second in 0..count {
            windows.push([first, second, edge, edge]);
        }
    }
    let mut deep: HashSet<[u16; 4]> = HashSet::default();
    for (_, rune) in index.runes().iter() {
        let lead = letters
            .iter()
            .position(|key| *key == rune.name)
            .ok_or_else(|| format!("{} is no rune key of this spec", index.resolve(rune.name)))?;
        let lead = u16::try_from(lead).expect("a position below the token count");
        for kind in 0..KINDS.len() {
            for record in records(&rune.policy, kind) {
                let Some(right) = &record.when.right else {
                    continue;
                };
                let mut paths = Vec::new();
                condition_paths(right, &mut paths);
                for path in paths {
                    let slots: Vec<Vec<u16>> = path
                        .iter()
                        .map(|condition| condition_tokens(index, rune, condition, letters))
                        .collect();
                    product(&slots, |window| {
                        let mut candidates: Vec<Vec<u16>> = Vec::with_capacity(2);
                        if window.len() >= 3 {
                            candidates.push(window.to_vec());
                        }
                        if window.len() <= 3 {
                            candidates.push(
                                std::iter::once(lead)
                                    .chain(window.iter().copied())
                                    .collect(),
                            );
                        }
                        for candidate in candidates {
                            if candidate.len() > 4 {
                                return Err(format!(
                                    "a right condition of {} fills {} slots, past the four a window holds",
                                    index.resolve(rune.name),
                                    candidate.len()
                                ));
                            }
                            let mut padded = [edge; 4];
                            padded[..candidate.len()].copy_from_slice(&candidate);
                            if deep.insert(padded) {
                                windows.push(padded);
                            }
                        }
                        Ok(())
                    })?;
                }
            }
        }
    }
    Ok(windows)
}

/// The condition chains a right condition's windows follow, in this order: the condition and its `then:`, then the condition before each chain its `then:` starts, then each chain its exclusions start. A condition with no `then:` starts no chain of its own.
pub(crate) fn condition_paths<'c>(condition: &'c Condition, out: &mut Vec<Vec<&'c Condition>>) {
    if let Some(then) = &condition.then {
        out.push(vec![condition, then]);
        let mut tails = Vec::new();
        condition_paths(then, &mut tails);
        for tail in tails {
            let mut path = Vec::with_capacity(tail.len() + 1);
            path.push(condition);
            path.extend(tail);
            out.push(path);
        }
    }
    for exclusion in &condition.except_ {
        condition_paths(exclusion, out);
    }
}

/// The tokens one condition of a chain draws its slot from: the letters whose rune is a named family or a member of a named class (the rune's own group by that name, or else the registry's predicate class), or where it names none, the boundaries its `is:` names, or where it names neither, every token. The letters are in token order.
pub(crate) fn condition_tokens(
    index: &SpecIndex,
    rune: &Rune,
    condition: &Condition,
    letters: &[Sym],
) -> Vec<u16> {
    let mut families: HashSet<Sym> = condition.family.iter().copied().collect();
    for klass in &condition.klass {
        let members = rune
            .policy
            .groups
            .iter()
            .find(|(name, _)| name == klass)
            .or_else(|| {
                index
                    .registry()
                    .predicate_classes
                    .iter()
                    .find(|(name, _)| name == klass)
            });
        if let Some((_, members)) = members {
            families.extend(members.iter().copied());
        }
    }
    let position = |at: usize| u16::try_from(at).expect("a position below the token count");
    if !families.is_empty() {
        return (0..letters.len())
            .filter(|at| families.contains(&letters[*at]))
            .map(position)
            .collect();
    }
    if let Some(is_token) = condition.is_token {
        let named = index.resolve(is_token);
        return BOUNDARIES
            .iter()
            .enumerate()
            .filter(|(_, kind)| named == "boundary" || kind.as_str() == named)
            .map(|(at, _)| position(letters.len() + at))
            .collect();
    }
    (0..letters.len() + BOUNDARIES.len())
        .map(position)
        .collect()
}

/// Calls `emit` with every window the slots' token lists make, in `itertools.product` order, the last slot varying fastest. A slot with no tokens makes none.
fn product(
    slots: &[Vec<u16>],
    mut emit: impl FnMut(&[u16]) -> Result<(), String>,
) -> Result<(), String> {
    if slots.iter().any(Vec::is_empty) {
        return Ok(());
    }
    let mut at = vec![0usize; slots.len()];
    let mut window: Vec<u16> = slots.iter().map(|tokens| tokens[0]).collect();
    loop {
        emit(&window)?;
        let mut slot = slots.len();
        loop {
            if slot == 0 {
                return Ok(());
            }
            slot -= 1;
            at[slot] += 1;
            if at[slot] < slots[slot].len() {
                window[slot] = slots[slot][at[slot]];
                break;
            }
            at[slot] = 0;
            window[slot] = slots[slot][0];
        }
    }
}

/// The answer line for a verdict: `{"mappings":…,"windows":…}` for a clean check; `{"mismatch":{…}}` with where it fell (`ligature`, `stance`, `source`, `source_stance`, `config`, `left` and the four slots of `right`) and its `expected` and `actual` junctions, which `mismatch_message` in engine/build-rs/src/outgoing.rs reads; or `{"refusal":{…}}` with the same seven fields for where it fell, the `projection` that refused (`actual` or `expected`) and the engine's `bucket` and `message`, which `refusal_message` in the same file and `settle.SettleError` read.
pub fn answer_line(verdict: &Verdict) -> String {
    let height =
        |junction: &Option<String>| junction.as_deref().map_or("null".to_owned(), json_string);
    match verdict {
        Verdict::Clean { mappings, windows } => {
            format!("{{\"mappings\":{mappings},\"windows\":{windows}}}")
        }
        Verdict::Mismatch(mismatch) => format!(
            "{{\"mismatch\":{{{},\"expected\":{},\"actual\":{}}}}}",
            location_fields(&mismatch.location),
            height(&mismatch.expected),
            height(&mismatch.actual),
        ),
        Verdict::Refusal(refusal) => format!(
            "{{\"refusal\":{{{},\"projection\":{},\"bucket\":{},\"message\":{}}}}}",
            location_fields(&refusal.location),
            json_string(refusal.projection.as_str()),
            json_string(&refusal.bucket),
            json_string(&refusal.message)
        ),
    }
}

/// A location's seven fields as the mismatch and refusal answers open with them, without the braces.
fn location_fields(location: &Location) -> String {
    let right: Vec<String> = location
        .right
        .iter()
        .map(|token| json_string(token))
        .collect();
    format!(
        "\"ligature\":{},\"stance\":{},\"source\":{},\"source_stance\":{},\"config\":{},\"left\":{},\"right\":[{}]",
        json_string(&location.ligature),
        json_string(&location.stance),
        json_string(&location.source),
        json_string(&location.source_stance),
        json_string(&location.config),
        json_string(location.left),
        right.join(","),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::index::fixtures::{
        condition, index_of, map, names, outgoing_dump, outgoing_dump_over, outgoing_tea_stance,
        policy, quote, record, row, seq, stance, surface, when,
    };
    use crate::outgoing_request::fixtures::{Mapped, request};
    use crate::outgoing_request::parse_request;

    /// The fixture's token list: its five runes in order, then the four boundaries.
    const TOKENS: [&str; 9] = [
        "qsPea",
        "qsTea",
        "qsMay",
        "qsIt",
        "qsPea_qsTea",
        "edge",
        "space",
        "zwnj",
        "namer-dot",
    ];

    fn token(name: &str) -> u16 {
        u16::try_from(
            TOKENS
                .iter()
                .position(|held| *held == name)
                .expect("a fixture token"),
        )
        .expect("a small index")
    }

    fn window(names: [&str; 4]) -> [u16; 4] {
        names.map(token)
    }

    /// Exit rows at `heights`, each at x 0.
    fn exits(heights: &[&str]) -> String {
        let rows: Vec<(String, String)> = heights
            .iter()
            .map(|height| ((*height).to_owned(), row(height, &[])))
            .collect();
        let entries: Vec<(&str, &str)> = rows
            .iter()
            .map(|(height, text)| (height.as_str(), text.as_str()))
            .collect();
        map(&entries)
    }

    /// The ligature's stances, each named and exiting as given, with the surface fields `extra` gives each.
    fn stances(named: &[(&str, &str)], extra: &[(&str, &str)]) -> String {
        let built: Vec<(String, String)> = named
            .iter()
            .map(|(name, rows)| {
                let mut fields = vec![("exits", *rows)];
                fields.extend_from_slice(extra);
                (
                    (*name).to_owned(),
                    stance(name, &[("surface", &surface(&fields))]),
                )
            })
            .collect();
        let entries: Vec<(&str, &str)> = built
            .iter()
            .map(|(name, text)| (name.as_str(), text.as_str()))
            .collect();
        map(&entries)
    }

    /// A `when:` whose right condition names `family`, with the other `when:` fields `extra` gives.
    fn before(family: &str, extra: &[(&str, &str)]) -> String {
        let right = condition(&[("family", &names(&[family]))]);
        let mut fields = vec![("right", right.as_str())];
        fields.extend_from_slice(extra);
        when(&fields)
    }

    fn refusal(exit: &str, when: &str, extra: &[(&str, &str)]) -> String {
        let named = quote(exit);
        let mut fields = vec![
            ("kind", "\"refuse\""),
            ("exit", named.as_str()),
            ("when", when),
        ];
        fields.extend_from_slice(extra);
        record(&fields)
    }

    /// An absolute prefer of no exit over the baseline exit.
    fn yielding(when: &str, extra: &[(&str, &str)]) -> String {
        let mut fields = vec![
            ("kind", "\"prefer\""),
            ("cell", r#"{"exit":"none"}"#),
            ("over", r#"{"exit":"baseline"}"#),
            ("mode", "\"absolute\""),
            ("when", when),
        ];
        fields.extend_from_slice(extra);
        record(&fields)
    }

    fn check_over<'i>(
        index: &'i SpecIndex,
        configs: &[&str],
        mappings: &[Mapped<'_>],
    ) -> Result<Check<'i>, String> {
        let request =
            parse_request(&request(configs, mappings)).expect("the fixture request parses");
        let configs = configs
            .iter()
            .map(|token| Config {
                token: (*token).to_owned(),
                features: if *token == "default" {
                    Vec::new()
                } else {
                    token.split('+').map(str::to_owned).collect()
                },
            })
            .collect();
        Check::new(index, &request, configs)
    }

    /// The verdict over one dump with the ligature's `joined` stance mapped to `qsTea.hook`, under `configs`, at each of several widths, which must agree.
    fn verdict_of(dump: &str, configs: &[&str], stances: &[&str]) -> Verdict {
        let mappings: Vec<Mapped<'_>> = stances
            .iter()
            .map(|name| {
                (
                    "qsPea_qsTea",
                    *name,
                    Some("hook"),
                    &[] as &[&str],
                    &[] as &[(&str, &str)],
                )
            })
            .collect();
        verdict_over(dump, configs, &mappings)
    }

    /// The verdict over one dump with `mappings` under `configs`, at each of several widths, which must agree.
    fn verdict_over(dump: &str, configs: &[&str], mappings: &[Mapped<'_>]) -> Verdict {
        let index = index_of(dump);
        let check = check_over(&index, configs, mappings).expect("the request resolves");
        let verdicts = [1, 2, 8].map(|workers| {
            check
                .run(Settle::Engine(EngineModes::default()), workers)
                .expect("the check runs")
        });
        for (workers, verdict) in [1, 2, 8].iter().zip(&verdicts) {
            assert_eq!(*verdict, verdicts[0], "at {workers} workers");
        }
        verdicts[0].clone()
    }

    fn mismatch(verdict: Verdict) -> Mismatch {
        match verdict {
            Verdict::Mismatch(mismatch) => *mismatch,
            other => panic!("a mismatch, not {other:?}"),
        }
    }

    fn refusal_of(verdict: Verdict) -> Refusal {
        match verdict {
            Verdict::Refusal(refusal) => *refusal,
            other => panic!("a refusal, not {other:?}"),
        }
    }

    /// Where the fixture's ligature stance `stance`, mapped to `qsTea.hook`, fails under `config` after `left` at the window `right`.
    fn located(stance: &str, config: &str, left: &'static str, right: [&str; 4]) -> Location {
        Location {
            ligature: "qsPea_qsTea".to_owned(),
            stance: stance.to_owned(),
            source: "qsTea".to_owned(),
            source_stance: "hook".to_owned(),
            config: config.to_owned(),
            left,
            right: right.map(str::to_owned),
        }
    }

    /// An absolute prefer of the exit `cell` over the exit `over` under `when`, with the record fields `extra` gives.
    fn preferring(cell: &str, over: &str, when: &str, extra: &[(&str, &str)]) -> String {
        let cell = format!(r#"{{"exit":"{cell}"}}"#);
        let over = format!(r#"{{"exit":"{over}"}}"#);
        let mut fields = vec![
            ("kind", "\"prefer\""),
            ("cell", cell.as_str()),
            ("over", over.as_str()),
            ("mode", "\"absolute\""),
            ("when", when),
        ];
        fields.extend_from_slice(extra);
        record(&fields)
    }

    /// A record's `provenance`, the rune file and the path in it.
    fn pointer(file: &str, path: &str) -> String {
        names(&[file, path])
    }

    /// The windows begin with every pair of tokens in token order, the edge after them, and then each record's right chains in the order the module docstring gives: a chain of two only shifted behind the record's rune, one of three both as it is and shifted, one of four as it is, every chain an exclusion or a `then:` starts, each kept the first time it is met, even where it equals a pair window.
    #[test]
    fn the_windows_are_every_pair_of_tokens_then_each_records_right_chains() {
        let chain = condition(&[
            ("family", &names(&["qsMay"])),
            (
                "then",
                &condition(&[
                    ("family", &names(&["qsPea"])),
                    (
                        "then",
                        &condition(&[("family", &names(&["qsMay", "qsIt"]))]),
                    ),
                ]),
            ),
            (
                "except_",
                &seq(&[&condition(&[
                    ("family", &names(&["qsIt"])),
                    ("then", &condition(&[("is_token", "\"space\"")])),
                ])]),
            ),
        ]);
        let tea = policy(&[(
            "prefer",
            &seq(&[&yielding(&when(&[("right", &chain)]), &[])]),
        )]);
        let boundary = condition(&[
            ("family", &names(&["qsMay"])),
            ("then", &condition(&[("is_token", "\"boundary\"")])),
        ]);
        let ligature = policy(&[(
            "refuse",
            &seq(&[
                &refusal("baseline", &when(&[("right", &boundary)]), &[]),
                &refusal("baseline", &when(&[("right", &chain)]), &[]),
            ]),
        )]);
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &tea,
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &ligature,
        ));
        let check = check_over(&index, &["default"], &[]).expect("an empty request resolves");
        let windows = check.windows();
        assert_eq!(windows.len(), 81 + 14);
        assert_eq!(windows[0], window(["qsPea", "qsPea", "edge", "edge"]));
        assert_eq!(windows[1], window(["qsPea", "qsTea", "edge", "edge"]));
        assert_eq!(windows[9], window(["qsTea", "qsPea", "edge", "edge"]));
        assert_eq!(
            windows[80],
            window(["namer-dot", "namer-dot", "edge", "edge"])
        );
        let deep: Vec<[&str; 4]> = windows[81..]
            .iter()
            .map(|slots| slots.map(|slot| TOKENS[usize::from(slot)]))
            .collect();
        assert_eq!(
            deep,
            [
                ["qsTea", "qsMay", "qsPea", "edge"],
                ["qsMay", "qsPea", "qsMay", "edge"],
                ["qsTea", "qsMay", "qsPea", "qsMay"],
                ["qsMay", "qsPea", "qsIt", "edge"],
                ["qsTea", "qsMay", "qsPea", "qsIt"],
                ["qsTea", "qsIt", "space", "edge"],
                ["qsPea_qsTea", "qsMay", "edge", "edge"],
                ["qsPea_qsTea", "qsMay", "space", "edge"],
                ["qsPea_qsTea", "qsMay", "zwnj", "edge"],
                ["qsPea_qsTea", "qsMay", "namer-dot", "edge"],
                ["qsPea_qsTea", "qsMay", "qsPea", "edge"],
                ["qsPea_qsTea", "qsMay", "qsPea", "qsMay"],
                ["qsPea_qsTea", "qsMay", "qsPea", "qsIt"],
                ["qsPea_qsTea", "qsIt", "space", "edge"],
            ],
            "the ligature's second chain repeats qsTea's unshifted windows and adds only its shifted ones, and qsIt's exclusion follows the chain it excludes from"
        );
        assert!(
            windows[..81].contains(&window(["qsPea_qsTea", "qsMay", "edge", "edge"])),
            "a chain window can equal a pair window and is listed again"
        );
    }

    /// A chain's slot draws from the letters its families and classes name, a rune's own group shadowing a registry class of the same name; with neither, from the boundaries its `is:` names; with none of these, from every token. A family the spec does not model names no token.
    #[test]
    fn a_condition_draws_its_slot_from_its_families_its_classes_or_its_boundaries() {
        let conditions = [
            condition(&[("family", &names(&["qsIt", "qsPea"]))]),
            condition(&[("klass", &names(&["mine"]))]),
            condition(&[("klass", &names(&["halves-that-exit-at-x-height"]))]),
            condition(&[("is_token", "\"boundary\"")]),
            condition(&[("is_token", "\"zwnj\"")]),
            condition(&[("stance", &names(&["bare"]))]),
            condition(&[("family", &names(&["qsDay"]))]),
        ];
        let refusals: Vec<String> = conditions
            .iter()
            .map(|right| record(&[("kind", "\"refuse\""), ("when", &when(&[("right", right)]))]))
            .collect();
        let groups = map(&[
            ("halves-that-exit-at-x-height", &names(&["qsIt"])),
            ("mine", &names(&["qsMay", "qsPea"])),
        ]);
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[
                (
                    "refuse",
                    &seq(&refusals.iter().map(String::as_str).collect::<Vec<_>>()),
                ),
                ("groups", &groups),
            ]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
        ));
        let letters: Vec<Sym> = index.runes().iter().map(|(key, _)| *key).collect();
        let tea = index.rune(fixtures_sym(&index, "qsTea")).expect("qsTea");
        let it = index.rune(fixtures_sym(&index, "qsIt")).expect("qsIt");
        let tokens = |rune: &Rune, at: usize| -> Vec<&str> {
            let right = tea.policy.refuse[at]
                .when
                .right
                .as_ref()
                .expect("a right condition");
            condition_tokens(&index, rune, right, &letters)
                .into_iter()
                .map(|slot| TOKENS[usize::from(slot)])
                .collect()
        };
        assert_eq!(tokens(tea, 0), ["qsPea", "qsIt"]);
        assert_eq!(tokens(tea, 1), ["qsPea", "qsMay"]);
        assert_eq!(
            tokens(tea, 2),
            ["qsIt"],
            "qsTea's own group shadows the registry's class"
        );
        assert_eq!(
            tokens(it, 2),
            ["qsPea", "qsTea"],
            "qsIt has no such group, so the registry's class answers"
        );
        assert_eq!(tokens(tea, 3), ["edge", "space", "zwnj", "namer-dot"]);
        assert_eq!(tokens(tea, 4), ["zwnj"]);
        assert_eq!(tokens(tea, 5), TOKENS);
        assert!(tokens(tea, 6).is_empty());
    }

    fn fixtures_sym(index: &SpecIndex, text: &str) -> Sym {
        crate::index::fixtures::sym(index, text)
    }

    /// The fixture's `qsTea.hook` surface fields for these exit rows.
    fn tea_exits(rows: &str) -> [(&'static str, &str); 1] {
        [("exits", rows)]
    }

    /// The projections of the fixture's one mapping, `qsPea_qsTea.joined` from `qsTea.hook` (its first stance, which the request leaves to the default), with `exceptions` and `replacements` declared, each parsed back from its dump.
    fn projected(
        tea_surface: &[(&str, &str)],
        tea_policy: &str,
        ligature_stances: &str,
        ligature_policy: &str,
        exceptions: &[&str],
        replacements: &[(&str, &str)],
    ) -> [SpecIndex; 2] {
        let index = index_of(&outgoing_dump(
            tea_surface,
            tea_policy,
            ligature_stances,
            ligature_policy,
        ));
        let check = check_over(
            &index,
            &["default"],
            &[("qsPea_qsTea", "joined", None, exceptions, replacements)],
        )
        .expect("the request resolves");
        check.projections(0).map(|dump| index_of(&dump))
    }

    fn ligature_of(index: &SpecIndex) -> &Rune {
        index
            .rune(fixtures_sym(index, "qsPea_qsTea"))
            .expect("the ligature")
    }

    fn only_stance(rune: &Rune) -> &Stance {
        let mut stances = rune.stances.iter();
        let (_, stance) = stances.next().expect("a stance");
        assert!(stances.next().is_none(), "one stance");
        stance
    }

    fn texts(index: &SpecIndex, symbols: &[Sym]) -> Vec<String> {
        symbols
            .iter()
            .map(|symbol| index.resolve(*symbol).to_owned())
            .collect()
    }

    fn ids(index: &SpecIndex, records: &[PolicyRecord]) -> Vec<String> {
        records
            .iter()
            .map(|record| index.resolve(record.id.expect("an id")).to_owned())
            .collect()
    }

    /// One unlock row under `ss03` granting the baseline exit, with `entry` and `when` as given.
    fn unlock(entry: &str, when: &str) -> String {
        format!(
            r#"{{"feature":"ss03","entry":{entry},"exit":"baseline","pairing":null,"when":{when},"why":null,"provenance":null}}"#
        )
    }

    /// The actual projection is the one stance, with no entry requirement and an order of itself alone, and the records that name no other stance: by `stance:`, or in a `cell`, `over` or `pick` pattern. Every other rune is the spec's own.
    #[test]
    fn the_actual_projection_is_the_stance_alone_with_the_records_that_can_apply_to_it() {
        let refusals = [
            refusal("baseline", &before("qsMay", &[]), &[("id", "\"plain\"")]),
            refusal(
                "baseline",
                &before("qsMay", &[]),
                &[("id", "\"mine\""), ("stance", "\"joined\"")],
            ),
            refusal(
                "baseline",
                &before("qsMay", &[]),
                &[("id", "\"other\""), ("stance", "\"wide\"")],
            ),
        ];
        let prefers = [
            record(&[
                ("kind", "\"prefer\""),
                ("id", "\"cell-other\""),
                ("cell", r#"{"stance":"wide"}"#),
            ]),
            record(&[
                ("kind", "\"prefer\""),
                ("id", "\"over-mine\""),
                ("cell", r#"{"exit":"none"}"#),
                ("over", r#"{"stance":"joined","exit":"baseline"}"#),
            ]),
            record(&[
                ("kind", "\"prefer\""),
                ("id", "\"pick-other\""),
                ("cell", r#"{"exit":"none"}"#),
                ("pick", r#"{"stance":"wide"}"#),
            ]),
        ];
        let ligature = policy(&[
            ("order", &names(&["wide", "joined"])),
            (
                "refuse",
                &seq(&refusals.iter().map(String::as_str).collect::<Vec<_>>()),
            ),
            (
                "prefer",
                &seq(&prefers.iter().map(String::as_str).collect::<Vec<_>>()),
            ),
            ("groups", &map(&[("followers", &names(&["qsMay"]))])),
        ]);
        let [actual, _] = projected(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(
                &[
                    ("joined", &exits(&["baseline"])),
                    ("wide", &exits(&["baseline"])),
                ],
                &[("require", &names(&["entry", "exit"]))],
            ),
            &ligature,
            &[],
            &[],
        );
        let rune = ligature_of(&actual);
        let stance = only_stance(rune);
        assert_eq!(actual.resolve(stance.name), "joined");
        assert_eq!(texts(&actual, &stance.surface.require), ["exit"]);
        assert_eq!(texts(&actual, &rune.policy.order), ["joined"]);
        assert_eq!(ids(&actual, &rune.policy.refuse), ["plain", "mine"]);
        assert_eq!(ids(&actual, &rune.policy.prefer), ["over-mine"]);
        assert_eq!(
            rune.policy.groups.len(),
            1,
            "the groups are the ligature's own"
        );
        let tea = actual.rune(fixtures_sym(&actual, "qsTea")).expect("qsTea");
        assert_eq!(tea.stances.len(), 1, "every other rune is the spec's own");
    }

    /// The expected projection keeps the ligature's rows but takes the source exit row's scope, the source's exit-only unlocks with no left, word or self-entry condition that it does not already carry, and the source records that project onto the exit side, restanced, and none of its own; a class the source's groups define is renamed `qsTea.<group>` and its members carried, beside the ligature's own group of that name.
    #[test]
    fn the_expected_projection_carries_the_sources_outgoing_stroke() {
        let followers = condition(&[("klass", &names(&["followers"]))]);
        let right_followers = when(&[("right", &followers)]);
        let left_may = when(&[("left", &condition(&[("family", &names(&["qsMay"]))]))]);
        let scoped = map(&[(
            "baseline",
            &row("baseline", &[("scope", &seq(&[&followers]))]),
        )]);
        let tea_unlocks = seq(&[
            &unlock("null", &right_followers),
            &unlock("\"x-height\"", "null"),
            &unlock("null", &left_may),
            &unlock("null", "null"),
        ]);
        let tea = policy(&[
            (
                "refuse",
                &seq(&[
                    &refusal("baseline", &right_followers, &[("id", "\"vetoed\"")]),
                    &record(&[
                        ("kind", "\"refuse\""),
                        ("id", "\"incoming\""),
                        ("entry", "\"x-height\""),
                    ]),
                    &refusal("top", &right_followers, &[("id", "\"elsewhere\"")]),
                ]),
            ),
            (
                "prefer",
                &seq(&[
                    &yielding(&before("qsMay", &[]), &[("id", "\"yields\"")]),
                    &yielding(
                        &before("qsMay", &[("word", "\"medial\"")]),
                        &[("id", "\"worded\"")],
                    ),
                ]),
            ),
            (
                "extend",
                &seq(&[&record(&[
                    ("kind", "\"extend\""),
                    ("id", "\"longer\""),
                    ("exit", "\"baseline\""),
                    ("by", "1"),
                ])]),
            ),
            ("groups", &map(&[("followers", &names(&["qsMay"]))])),
        ]);
        let ligature = policy(&[
            (
                "refuse",
                &seq(&[&refusal(
                    "baseline",
                    &before("qsIt", &[]),
                    &[("id", "\"local\"")],
                )]),
            ),
            ("groups", &map(&[("followers", &names(&["qsIt"]))])),
        ]);
        let own_exit = map(&[("baseline", &row("baseline", &[("x", "3")]))]);
        let own_unlocks = seq(&[&unlock("null", "null")]);
        let ligature_stances = map(&[(
            "joined",
            &stance(
                "joined",
                &[(
                    "surface",
                    &surface(&[("exits", &own_exit), ("unlocks", &own_unlocks)]),
                )],
            ),
        )]);
        let [_, expected] = projected(
            &[("exits", &scoped), ("unlocks", &tea_unlocks)],
            &tea,
            &ligature_stances,
            &ligature,
            &[],
            &[],
        );
        let rune = ligature_of(&expected);
        let joined = only_stance(rune);
        let (height, baseline) = joined.surface.exits.iter().next().expect("one exit");
        assert_eq!(expected.resolve(*height), "baseline");
        assert_eq!(baseline.x, 3, "the ligature's own row");
        assert_eq!(
            texts(&expected, &baseline.scope[0].klass),
            ["qsTea.followers"]
        );
        let groups: Vec<(String, Vec<String>)> = rune
            .policy
            .groups
            .iter()
            .map(|(name, members)| {
                (
                    expected.resolve(*name).to_owned(),
                    texts(&expected, members),
                )
            })
            .collect();
        assert_eq!(
            groups,
            [
                ("followers".to_owned(), vec!["qsIt".to_owned()]),
                ("qsTea.followers".to_owned(), vec!["qsMay".to_owned()]),
            ]
        );
        assert_eq!(
            joined.surface.unlocks.len(),
            2,
            "the ligature's own unlock, which the plain source unlock repeats, then the scoped source unlock"
        );
        let scoped_unlock = &joined.surface.unlocks[1];
        let right = scoped_unlock
            .when
            .as_ref()
            .and_then(|when| when.right.as_ref())
            .expect("a right condition");
        assert_eq!(texts(&expected, &right.klass), ["qsTea.followers"]);
        assert_eq!(
            ids(&expected, &rune.policy.refuse),
            ["vetoed"],
            "not the local refusal, the incoming one, or one at a height the source lacks"
        );
        assert_eq!(ids(&expected, &rune.policy.prefer), ["yields"]);
        assert_eq!(ids(&expected, &rune.policy.extend), ["longer"]);
        for record in rune
            .policy
            .refuse
            .iter()
            .chain(&rune.policy.prefer)
            .chain(&rune.policy.extend)
        {
            assert_eq!(
                record.stance.map(|stance| expected.resolve(stance)),
                Some("joined")
            );
        }
        let vetoed = rune.policy.refuse[0]
            .when
            .right
            .as_ref()
            .expect("a right condition");
        assert_eq!(texts(&expected, &vetoed.klass), ["qsTea.followers"]);
        assert_eq!(texts(&expected, &rune.policy.order), ["joined"]);
    }

    /// An exception drops the exit row, unlock or record it names, and a replacement puts the local record it names, as authored, where the excepted record would be. A source exit the ligature lacks comes over on the source's own row.
    #[test]
    fn an_exception_drops_what_it_names_and_a_replacement_stands_in_for_its_record() {
        let tea = policy(&[(
            "refuse",
            &seq(&[
                &refusal("baseline", &before("qsMay", &[]), &[("id", "\"first\"")]),
                &refusal("baseline", &before("qsIt", &[]), &[("id", "\"second\"")]),
            ]),
        )]);
        let ligature = policy(&[(
            "refuse",
            &seq(&[
                &refusal("baseline", &before("qsPea", &[]), &[("id", "\"own\"")]),
                &refusal("baseline", &before("qsTea", &[]), &[("id", "\"stand-in\"")]),
            ]),
        )]);
        let source_exits = map(&[
            ("baseline", &row("baseline", &[])),
            ("x-height", &row("x-height", &[("x", "7")])),
        ]);
        let tea_unlocks = seq(&[&unlock("null", "null")]);
        let tea_surface = [
            ("exits", source_exits.as_str()),
            ("unlocks", tea_unlocks.as_str()),
        ];
        let ligature_stances = stances(&[("joined", &exits(&["baseline"]))], &[]);
        let [_, kept] = projected(&tea_surface, &tea, &ligature_stances, &ligature, &[], &[]);
        let joined = only_stance(ligature_of(&kept));
        let heights: Vec<(&str, i64)> = joined
            .surface
            .exits
            .iter()
            .map(|(height, row)| (kept.resolve(*height), row.x))
            .collect();
        assert_eq!(heights, [("baseline", 0), ("x-height", 7)]);
        assert_eq!(joined.surface.unlocks.len(), 1);
        assert_eq!(
            ids(&kept, &ligature_of(&kept).policy.refuse),
            ["first", "second"]
        );
        let [_, excepted] = projected(
            &tea_surface,
            &tea,
            &ligature_stances,
            &ligature,
            &[
                "surface.exits.x-height",
                "surface.unlocks.ss03.baseline",
                "policy.refuse.first",
                "policy.refuse.second",
            ],
            &[("policy.refuse.second", "policy.refuse.stand-in")],
        );
        let rune = ligature_of(&excepted);
        let joined = only_stance(rune);
        assert_eq!(joined.surface.exits.len(), 1);
        assert!(joined.surface.unlocks.is_empty());
        assert_eq!(ids(&excepted, &rune.policy.refuse), ["stand-in"]);
        assert_eq!(
            rune.policy.refuse[0].stance, None,
            "a replacement stands in as authored"
        );
    }

    /// The request must name a modeled ligature's stance, in rune and stance order, whose trailing component and source stance the spec models, and a replacement the check reads must name one of the ligature's records of that kind. A mapping that names no source stance takes the trailing component's first.
    #[test]
    fn a_request_the_spec_does_not_resolve_is_refused() {
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[(
                "refuse",
                &seq(&[&refusal(
                    "baseline",
                    &before("qsMay", &[]),
                    &[("id", "\"theirs\"")],
                )]),
            )]),
            &stances(
                &[
                    ("joined", &exits(&["baseline"])),
                    ("wide", &exits(&["baseline"])),
                ],
                &[],
            ),
            &policy(&[(
                "refuse",
                &seq(&[&refusal(
                    "baseline",
                    &before("qsIt", &[]),
                    &[("id", "\"ours\"")],
                )]),
            )]),
        ));
        let refused = |mappings: &[Mapped<'_>]| {
            check_over(&index, &["default"], mappings)
                .err()
                .expect("refused")
        };
        assert_eq!(
            refused(&[("qsDay", "joined", None, &[], &[])]),
            "mappings[0]: qsDay is not a rune this spec models"
        );
        assert_eq!(
            refused(&[("qsTea", "hook", None, &[], &[])]),
            "mappings[0]: qsTea has no sequence, so no stance of it maps an outgoing stroke"
        );
        assert_eq!(
            refused(&[("qsPea_qsTea", "half", None, &[], &[])]),
            "mappings[0]: qsPea_qsTea has no stance half"
        );
        assert_eq!(
            refused(&[("qsPea_qsTea", "joined", Some("full"), &[], &[])]),
            "mappings[0]: qsTea has no stance full"
        );
        assert_eq!(
            refused(&[
                ("qsPea_qsTea", "wide", None, &[], &[]),
                ("qsPea_qsTea", "joined", None, &[], &[])
            ]),
            "mappings[1]: qsPea_qsTea.joined is listed out of the spec's rune and stance order"
        );
        for replacement in [
            "policy.refuse.theirs",
            "policy.prefer.ours",
            "policy.refuse[0]",
            "policy.refuse.",
            "policy.refuse.ours ",
            "refuse",
        ] {
            assert_eq!(
                refused(&[(
                    "qsPea_qsTea",
                    "joined",
                    None,
                    &["policy.refuse.theirs"],
                    &[("policy.refuse.theirs", replacement)]
                )]),
                format!(
                    "mappings[0]: policy.refuse.theirs's replacement {replacement} is not policy.refuse.<id> naming one of qsPea_qsTea's 1 refuse records"
                )
            );
        }
        let replaced = check_over(
            &index,
            &["default"],
            &[(
                "qsPea_qsTea",
                "joined",
                None,
                &["policy.refuse.theirs"],
                &[("policy.refuse.theirs", "policy.refuse.ours")],
            )],
        )
        .expect("a replacement of the excepted record's kind resolves");
        assert_eq!(
            replaced.mappings[0]
                .replacements
                .get("policy.refuse.theirs"),
            Some(&0)
        );
        let check = check_over(
            &index,
            &["default"],
            &[(
                "qsPea_qsTea",
                "joined",
                None,
                &[],
                &[("policy.refuse.theirs", "unread")],
            )],
        )
        .expect("a replacement of a record no exception names is never read");
        assert_eq!(
            check.mappings[0].names,
            ["qsPea_qsTea", "joined", "qsTea", "hook"].map(str::to_owned)
        );
    }

    /// A ligature that keeps its source's joins checks clean, counting every window under every configuration of every mapping.
    #[test]
    fn a_ligature_that_keeps_its_sources_joins_checks_clean() {
        let dump = outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(
                &[
                    ("joined", &exits(&["baseline"])),
                    ("wide", &exits(&["baseline"])),
                ],
                &[],
            ),
            &policy(&[]),
        );
        assert_eq!(
            verdict_of(&dump, &["default", "ss03"], &["joined", "wide"]),
            Verdict::Clean {
                mappings: 2,
                windows: 2 * 2 * 81 * 4
            }
        );
    }

    /// A local refusal loses the join its source makes, a source yield the ligature lacks is a lost yield, and a junction the ligature moves to another height is reported as moved; each at its first window, with the left innermost.
    #[test]
    fn a_lost_junction_a_lost_yield_and_a_moved_junction_are_each_reported_at_their_first_window() {
        let lost = mismatch(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline"])),
                &policy(&[]),
                &stances(&[("joined", &exits(&["baseline"]))], &[]),
                &policy(&[(
                    "refuse",
                    &seq(&[&refusal("baseline", &before("qsMay", &[]), &[])]),
                )]),
            ),
            &["default"],
            &["joined"],
        ));
        assert_eq!(
            lost,
            Mismatch {
                location: located(
                    "joined",
                    "default",
                    "edge",
                    ["qsMay", "qsPea", "edge", "edge"]
                ),
                expected: Some("baseline".to_owned()),
                actual: None,
            }
        );
        let yielded = mismatch(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline"])),
                &policy(&[("prefer", &seq(&[&yielding(&before("qsMay", &[]), &[])]))]),
                &stances(&[("joined", &exits(&["baseline"]))], &[]),
                &policy(&[]),
            ),
            &["default"],
            &["joined"],
        ));
        assert_eq!(
            (yielded.expected, yielded.actual),
            (None, Some("baseline".to_owned()))
        );
        assert_eq!(
            yielded.location.right,
            ["qsMay", "qsPea", "edge", "edge"].map(str::to_owned)
        );
        let higher = record(&[
            ("kind", "\"prefer\""),
            ("cell", r#"{"exit":"x-height"}"#),
            ("over", r#"{"exit":"baseline"}"#),
            ("mode", "\"absolute\""),
            ("when", &before("qsIt", &[])),
        ]);
        let moved = mismatch(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline", "x-height"])),
                &policy(&[("prefer", &seq(&[&higher]))]),
                &stances(&[("joined", &exits(&["baseline", "x-height"]))], &[]),
                &policy(&[
                    ("prefer", &seq(&[&higher])),
                    (
                        "refuse",
                        &seq(&[&refusal("x-height", &before("qsIt", &[]), &[])]),
                    ),
                ]),
            ),
            &["default"],
            &["joined"],
        ));
        assert_eq!(
            (moved.expected.as_deref(), moved.actual.as_deref()),
            (Some("x-height"), Some("baseline"))
        );
        assert_eq!(moved.location.right[0], "qsIt");
    }

    /// The verdict is the first failure in the check's order, mapping by mapping and then configuration by configuration, at any width: the first stance fails under `ss03` alone and the second under `default` too, so the first stance's `ss03` failure is reported though a unit listed after it fails as well.
    #[test]
    fn the_first_failure_in_the_checks_order_is_reported_at_any_width() {
        let gated = refusal(
            "baseline",
            &before("qsMay", &[("feature", "\"ss03\"")]),
            &[("stance", "\"joined\"")],
        );
        let plain = refusal("baseline", &before("qsMay", &[]), &[("stance", "\"wide\"")]);
        let failed = mismatch(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline"])),
                &policy(&[]),
                &stances(
                    &[
                        ("joined", &exits(&["baseline"])),
                        ("wide", &exits(&["baseline"])),
                    ],
                    &[],
                ),
                &policy(&[("refuse", &seq(&[&gated, &plain]))]),
            ),
            &["default", "ss03"],
            &["joined", "wide"],
        ));
        assert_eq!(
            (
                failed.location.stance.as_str(),
                failed.location.config.as_str()
            ),
            ("joined", "ss03")
        );
    }

    /// A refusal outside `E-UNREACHABLE` ends the check with where it fell, the projection that refused, and the engine's bucket and message: two prefers of the ligature as authored that demand different outcomes before `qsMay` are refused at the first window that starts with `qsMay`, after the edge, and the message names the two records. A window the expected projection cannot settle is skipped, and one only the actual projection cannot settle has no junction there.
    #[test]
    fn a_refusal_outside_unreachable_ends_the_check_and_an_unreachable_window_is_tolerated() {
        let may = before("qsMay", &[]);
        let first = pointer("qsPea_qsTea.yaml", "policy.prefer[0]");
        let second = pointer("qsPea_qsTea.yaml", "policy.prefer[1]");
        let refused = refusal_of(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline"])),
                &policy(&[]),
                &stances(&[("joined", &exits(&["baseline"]))], &[]),
                &policy(&[(
                    "prefer",
                    &seq(&[
                        &preferring("none", "baseline", &may, &[("provenance", &first)]),
                        &preferring("baseline", "none", &may, &[("provenance", &second)]),
                    ]),
                )]),
            ),
            &["default"],
            &["joined"],
        ));
        assert_eq!(
            refused,
            Refusal {
                location: located("joined", "default", "edge", ["qsMay", "qsPea", "edge", "edge"]),
                projection: Projection::Actual,
                bucket: "E-AMBIGUOUS".to_owned(),
                message: "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsPea_qsTea.yaml:policy.prefer[0] vs qsPea_qsTea.yaml:policy.prefer[1]; example window: qsPea_qsTea qsMay qsPea; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one".to_owned(),
            }
        );
        let requiring = stances(
            &[("joined", &exits(&["baseline"]))],
            &[("require", &names(&["exit"]))],
        );
        let vetoed = policy(&[(
            "refuse",
            &seq(&[&refusal("baseline", &before("qsMay", &[]), &[])]),
        )]);
        assert_eq!(
            verdict_of(
                &outgoing_dump(
                    &tea_exits(&exits(&["baseline"])),
                    &vetoed,
                    &requiring,
                    &policy(&[])
                ),
                &["default"],
                &["joined"]
            ),
            Verdict::Clean {
                mappings: 1,
                windows: 81 * 4
            },
            "where the source cannot exit, the expected projection cannot settle, and the window is skipped"
        );
        let local = mismatch(verdict_of(
            &outgoing_dump(
                &tea_exits(&exits(&["baseline"])),
                &policy(&[]),
                &requiring,
                &vetoed,
            ),
            &["default"],
            &["joined"],
        ));
        assert_eq!(
            (
                local.expected.as_deref(),
                local.actual,
                local.location.right[0].as_str()
            ),
            (Some("baseline"), None, "qsMay"),
            "where the ligature alone cannot settle, it has no junction"
        );
    }

    /// Canned answers stand in for the engine: a refusal in the actual projection's answers ends the check at its first window and left, `E-UNREACHABLE` everywhere is a clean check, and answers that are missing or end early fail the run.
    #[test]
    fn canned_answers_stand_in_for_the_engine() {
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
        ));
        let check = check_over(
            &index,
            &["default"],
            &[("qsPea_qsTea", "joined", None, &[], &[])],
        )
        .expect("the request resolves");
        let count = check.windows().len() * BOUNDARIES.len();
        let every = |result: &str| Some(vec![result.to_owned(); count]);
        let canned = |actual: Option<Vec<String>>, expected: Option<Vec<String>>| CannedAnswers {
            answers: vec![vec![[actual, expected]]],
        };
        let ambiguous = r#"{"raise":"E-AMBIGUOUS","message":"Synthetic ranking fault"}"#;
        let unreachable = r#"{"raise":"E-UNREACHABLE","message":"nothing"}"#;
        let answers = canned(every(ambiguous), None);
        assert_eq!(
            check.run(Settle::Canned(&answers), 2),
            Ok(Verdict::Refusal(Box::new(Refusal {
                location: located(
                    "joined",
                    "default",
                    "edge",
                    ["qsPea", "qsPea", "edge", "edge"]
                ),
                projection: Projection::Actual,
                bucket: "E-AMBIGUOUS".to_owned(),
                message: "Synthetic ranking fault".to_owned()
            })))
        );
        let answers = canned(every(unreachable), every(unreachable));
        assert_eq!(
            check.run(Settle::Canned(&answers), 2),
            Ok(Verdict::Clean {
                mappings: 1,
                windows: count as u64
            })
        );
        let joined = "qsPea_qsTea\tjoined\t\tbaseline\t\tbaseline\t0";
        let answers = canned(every(unreachable), every(joined));
        assert_eq!(
            mismatch(check.run(Settle::Canned(&answers), 1).expect("answered")).actual,
            None
        );
        let answers = canned(every(unreachable), None);
        assert_eq!(
            check.run(Settle::Canned(&answers), 1),
            Err("the canned answers hold none for the expected projection of qsPea_qsTea.joined under default".to_owned())
        );
        let answers = canned(Some(vec![unreachable.to_owned()]), every(unreachable));
        assert_eq!(
            check.run(Settle::Canned(&answers), 1),
            Err(format!(
                "the canned answers for the actual projection of qsPea_qsTea.joined under default end at window 1 of {count}"
            ))
        );
    }

    /// A replacement names its record as `policy.<kind>.<id>` of the excepted record's kind, with nothing around it, and nothing else names one.
    #[test]
    fn a_replacement_names_a_record_of_the_excepted_records_kind() {
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[(
                "refuse",
                &seq(&[
                    &refusal("baseline", &before("qsMay", &[]), &[]),
                    &refusal("baseline", &before("qsIt", &[]), &[("id", "\"named\"")]),
                ]),
            )]),
        ));
        let local = &ligature_of(&index).policy.refuse;
        let named = |text: &str| replacement_index(text, "refuse", local, |id| index.resolve(id));
        assert_eq!(named("policy.refuse.named"), Some(1));
        for other in [
            "policy.extend.named",
            "policy.refuse.other",
            "policy.refuse",
            "policy.refuse.",
            "policy.refuse[1]",
            "policy.refusenamed",
            " policy.refuse.named",
            "refuse.named",
        ] {
            assert_eq!(named(other), None, "{other}");
        }
    }

    /// A mismatch at a later left names that left and its window: a local refusal before `qsMay` gated on a ZWNJ, or on a namer dot, to the left loses the join only after that boundary, so the first mismatch is at the third or the fourth left of the first window that ends in `qsMay`'s baseline entry.
    #[test]
    fn a_mismatch_after_a_later_left_names_that_left_and_its_window() {
        for (kind, left) in [("\"zwnj\"", "zwnj"), ("\"namer-dot\"", "namer-dot")] {
            let gated = when(&[
                ("left", &condition(&[("is_token", kind)])),
                ("right", &condition(&[("family", &names(&["qsMay"]))])),
            ]);
            let lost = mismatch(verdict_of(
                &outgoing_dump(
                    &tea_exits(&exits(&["baseline"])),
                    &policy(&[]),
                    &stances(&[("joined", &exits(&["baseline"]))], &[]),
                    &policy(&[("refuse", &seq(&[&refusal("baseline", &gated, &[])]))]),
                ),
                &["default"],
                &["joined"],
            ));
            assert_eq!(lost.location.left, left);
            assert_eq!(
                lost.location.right,
                ["qsMay", "qsPea", "edge", "edge"].map(str::to_owned)
            );
            assert_eq!(
                (lost.expected.as_deref(), lost.actual.as_deref()),
                (Some("baseline"), None)
            );
        }
    }

    /// Renaming a source class: a `<source>.<group>` the ligature already holds is updated in place, a class is renamed inside `then:` and `except:` too, a class no source group defines keeps its name, the renamed groups the ligature lacks are appended in the order the exit scopes, the policy records and then the unlocks name them, and an excepted unlock's classes are carried though the unlock is dropped.
    #[test]
    fn a_source_class_is_renamed_wherever_the_expected_projection_carries_it() {
        let class = |name: &str| condition(&[("klass", &names(&[name]))]);
        let scoped = map(&[(
            "baseline",
            &row("baseline", &[("scope", &seq(&[&class("scoped")]))]),
        )]);
        let chained = condition(&[
            ("family", &names(&["qsMay"])),
            ("klass", &names(&["halves-that-exit-at-x-height"])),
            ("then", &class("chained")),
            ("except_", &seq(&[&class("excluded")])),
        ]);
        let tea_unlocks = seq(&[&unlock("null", &when(&[("right", &class("unlocked"))]))]);
        let tea = policy(&[
            (
                "refuse",
                &seq(&[&refusal(
                    "baseline",
                    &when(&[("right", &chained)]),
                    &[("id", "\"chained\"")],
                )]),
            ),
            (
                "groups",
                &map(&[
                    ("chained", &names(&["qsPea"])),
                    ("excluded", &names(&["qsIt"])),
                    ("scoped", &names(&["qsMay"])),
                    ("unlocked", &names(&["qsTea"])),
                ]),
            ),
        ]);
        let ligature = policy(&[(
            "groups",
            &map(&[
                ("qsTea.chained", &names(&["qsMay"])),
                ("own", &names(&["qsIt"])),
            ]),
        )]);
        let [_, expected] = projected(
            &[("exits", &scoped), ("unlocks", &tea_unlocks)],
            &tea,
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &ligature,
            &["surface.unlocks.ss03.baseline"],
            &[],
        );
        let rune = ligature_of(&expected);
        let groups: Vec<(String, Vec<String>)> = rune
            .policy
            .groups
            .iter()
            .map(|(name, members)| {
                (
                    expected.resolve(*name).to_owned(),
                    texts(&expected, members),
                )
            })
            .collect();
        let owned = |name: &str, members: &[&str]| {
            (
                name.to_owned(),
                members
                    .iter()
                    .map(|member| (*member).to_owned())
                    .collect::<Vec<String>>(),
            )
        };
        assert_eq!(
            groups,
            [
                owned("qsTea.chained", &["qsPea"]),
                owned("own", &["qsIt"]),
                owned("qsTea.scoped", &["qsMay"]),
                owned("qsTea.excluded", &["qsIt"]),
                owned("qsTea.unlocked", &["qsTea"]),
            ]
        );
        let right = rune.policy.refuse[0]
            .when
            .right
            .as_ref()
            .expect("a right condition");
        assert_eq!(
            texts(&expected, &right.klass),
            ["halves-that-exit-at-x-height"]
        );
        assert_eq!(
            texts(&expected, &right.then.as_ref().expect("a then").klass),
            ["qsTea.chained"]
        );
        assert_eq!(
            texts(&expected, &right.except_[0].klass),
            ["qsTea.excluded"]
        );
        assert!(only_stance(rune).surface.unlocks.is_empty());
    }

    /// Which source records project onto the exit side: a refusal naming no exit does, and so do a prefer and an extend at a height only an unlock grants and a contract at an exit row's height; a record of another source stance, one that reads the left or the self entry, a prefer whose cell or `over` names a stance, a prefer, extend or contract at a height the source cannot exit at or at none, and a resolve do not.
    #[test]
    fn the_source_records_that_project_onto_the_exit_side() {
        let higher = r#"{"feature":"ss03","entry":null,"exit":"x-height","pairing":null,"when":null,"why":null,"provenance":null}"#;
        let tea_unlocks = seq(&[higher]);
        let named = |kind: &str, id: &str, fields: &[(&str, &str)]| {
            let kind = quote(kind);
            let id = quote(id);
            let mut all = vec![("kind", kind.as_str()), ("id", id.as_str())];
            all.extend_from_slice(fields);
            record(&all)
        };
        let after_pea = when(&[
            ("left", &condition(&[("family", &names(&["qsPea"]))])),
            ("right", &condition(&[("family", &names(&["qsMay"]))])),
        ]);
        let unentered = when(&[
            ("self_entry", "\"none\""),
            ("right", &condition(&[("family", &names(&["qsMay"]))])),
        ]);
        let may = before("qsMay", &[]);
        let tea = policy(&[
            (
                "refuse",
                &seq(&[
                    &named("refuse", "veto", &[("when", &may)]),
                    &named(
                        "refuse",
                        "other-stance",
                        &[
                            ("stance", "\"flat\""),
                            ("exit", "\"baseline\""),
                            ("when", &may),
                        ],
                    ),
                    &named(
                        "refuse",
                        "after-pea",
                        &[("exit", "\"baseline\""), ("when", &after_pea)],
                    ),
                    &named(
                        "refuse",
                        "unentered",
                        &[("exit", "\"baseline\""), ("when", &unentered)],
                    ),
                ]),
            ),
            (
                "prefer",
                &seq(&[
                    &named(
                        "prefer",
                        "cell-stance",
                        &[
                            ("cell", r#"{"stance":"hook","exit":"none"}"#),
                            ("when", &may),
                        ],
                    ),
                    &named(
                        "prefer",
                        "over-stance",
                        &[
                            ("cell", r#"{"exit":"none"}"#),
                            ("over", r#"{"stance":"hook"}"#),
                            ("when", &may),
                        ],
                    ),
                    &named(
                        "prefer",
                        "top",
                        &[("cell", r#"{"exit":"top"}"#), ("when", &may)],
                    ),
                    &named(
                        "prefer",
                        "unlocked",
                        &[
                            ("cell", r#"{"exit":"x-height"}"#),
                            ("over", r#"{"exit":"baseline"}"#),
                            ("when", &may),
                        ],
                    ),
                ]),
            ),
            (
                "extend",
                &seq(&[
                    &named(
                        "extend",
                        "unlocked-longer",
                        &[("exit", "\"x-height\""), ("by", "1"), ("when", &may)],
                    ),
                    &named("extend", "exitless", &[("by", "1"), ("when", &may)]),
                ]),
            ),
            (
                "contract",
                &seq(&[
                    &named(
                        "contract",
                        "shorter",
                        &[("exit", "\"baseline\""), ("by", "1"), ("when", &may)],
                    ),
                    &named(
                        "contract",
                        "top-shorter",
                        &[("exit", "\"top\""), ("by", "1"), ("when", &may)],
                    ),
                ]),
            ),
            (
                "resolve",
                &seq(&[&named(
                    "resolve",
                    "resolved",
                    &[
                        ("against", r#"["qsMay",null]"#),
                        ("pick", r#"{"stance":"hook"}"#),
                    ],
                )]),
            ),
        ]);
        let [_, expected] = projected(
            &[("exits", &exits(&["baseline"])), ("unlocks", &tea_unlocks)],
            &tea,
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
            &[],
            &[],
        );
        let rune = ligature_of(&expected);
        assert_eq!(ids(&expected, &rune.policy.refuse), ["veto"]);
        assert_eq!(ids(&expected, &rune.policy.prefer), ["unlocked"]);
        assert_eq!(ids(&expected, &rune.policy.extend), ["unlocked-longer"]);
        assert_eq!(ids(&expected, &rune.policy.contract), ["shorter"]);
        assert!(rune.policy.resolve.is_empty());
        for record in rune
            .policy
            .refuse
            .iter()
            .chain(&rune.policy.prefer)
            .chain(&rune.policy.extend)
            .chain(&rune.policy.contract)
        {
            assert_eq!(
                record.stance.map(|stance| expected.resolve(stance)),
                Some("joined")
            );
        }
    }

    /// Of the source's unlocks, an exit unlock with a pairing, a `word:` or a self entry in its `when:` is not carried; one with a right condition alone is.
    #[test]
    fn a_source_unlock_with_a_pairing_a_word_or_a_self_entry_is_not_carried() {
        let paired = r#"{"feature":"ss03","entry":null,"exit":"baseline","pairing":{"entry":"none","exit":"baseline"},"when":null,"why":null,"provenance":null}"#;
        let tea_unlocks = seq(&[
            paired,
            &unlock("null", &when(&[("word", "\"medial\"")])),
            &unlock("null", &when(&[("self_entry", "\"none\"")])),
            &unlock("null", &before("qsMay", &[])),
        ]);
        let [_, expected] = projected(
            &[("exits", &exits(&["baseline"])), ("unlocks", &tea_unlocks)],
            &policy(&[]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
            &[],
            &[],
        );
        let unlocks = &only_stance(ligature_of(&expected)).surface.unlocks;
        assert_eq!(unlocks.len(), 1);
        let right = unlocks[0]
            .when
            .as_ref()
            .and_then(|when| when.right.as_ref())
            .expect("a right condition");
        assert_eq!(texts(&expected, &right.family), ["qsMay"]);
    }

    /// A refusal under the expected projection alone ends the check, naming that projection: the source's two prefers that demand different outcomes before `qsMay` project onto the ligature stance, where they are E-AMBIGUOUS at the first window that starts with `qsMay`, and the message names them in the source's file, while the ligature as authored, which has neither, settles every window.
    #[test]
    fn a_refusal_under_the_expected_projection_alone_ends_the_check() {
        let may = before("qsMay", &[]);
        let first = pointer("qsTea.yaml", "policy.prefer[0]");
        let second = pointer("qsTea.yaml", "policy.prefer[1]");
        let dump = outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[(
                "prefer",
                &seq(&[
                    &preferring("none", "baseline", &may, &[("provenance", &first)]),
                    &preferring("baseline", "none", &may, &[("provenance", &second)]),
                ]),
            )]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
        );
        let index = index_of(&dump);
        let check = check_over(
            &index,
            &["default"],
            &[("qsPea_qsTea", "joined", None, &[], &[])],
        )
        .expect("the request resolves");
        let pair = check
            .pair(&check.mappings[0])
            .expect("the projections index");
        assert!(
            check
                .settle_engine(&pair, 0, 0, Projection::Actual, EngineModes::default())
                .is_ok(),
            "the ligature as authored settles every window"
        );
        assert_eq!(
            refusal_of(verdict_of(&dump, &["default"], &["joined"])),
            Refusal {
                location: located("joined", "default", "edge", ["qsMay", "qsPea", "edge", "edge"]),
                projection: Projection::Expected,
                bucket: "E-AMBIGUOUS".to_owned(),
                message: "E-AMBIGUOUS: prefer records demand different outcomes at non-nested specificity: qsTea.yaml:policy.prefer[0] vs qsTea.yaml:policy.prefer[1]; example window: qsPea_qsTea qsMay qsPea; narrow one record's when: so that the conditions nest or no longer overlap, make the records favor a common cell, or remove one".to_owned(),
            }
        );
    }

    /// A unit's refusal ends the check wherever it falls against the unit's mismatches, and the actual projection's comes before the expected one's: canned answers put a mismatch at the first window and a refusal at the last, after the namer dot, under either projection, and refusals under both with the expected projection's earlier; each refusal names the last window, the namer dot and its projection. With no refusal, the mismatch at the sixth position is the second window's after a space, and a refusal under the expected projection alone at the seventh is the second window's after a ZWNJ.
    #[test]
    fn a_units_refusal_comes_before_its_mismatches_and_the_actual_projections_first() {
        let index = index_of(&outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
        ));
        let check = check_over(
            &index,
            &["default"],
            &[("qsPea_qsTea", "joined", None, &[], &[])],
        )
        .expect("the request resolves");
        let count = check.windows().len() * BOUNDARIES.len();
        let joined = "qsPea_qsTea\tjoined\t\tbaseline\t\tbaseline\t0";
        let unjoined = "qsPea_qsTea\tjoined\t\t\t\t\t0";
        let refused = |message: &str| format!(r#"{{"raise":"E-AMBIGUOUS","message":"{message}"}}"#);
        let answers = |at: &[(usize, String)]| -> Vec<String> {
            let mut all = vec![joined.to_owned(); count];
            for (position, answer) in at {
                all[*position].clone_from(answer);
            }
            all
        };
        let verdict = |actual: Vec<String>, expected: Vec<String>| {
            let canned = CannedAnswers {
                answers: vec![vec![[Some(actual), Some(expected)]]],
            };
            check
                .run(Settle::Canned(&canned), 2)
                .expect("the answers read")
        };
        let last = located(
            "joined",
            "default",
            "namer-dot",
            ["namer-dot", "namer-dot", "edge", "edge"],
        );
        let refusal = |location: &Location, projection: Projection, message: &str| {
            Verdict::Refusal(Box::new(Refusal {
                location: location.clone(),
                projection,
                bucket: "E-AMBIGUOUS".to_owned(),
                message: message.to_owned(),
            }))
        };
        assert_eq!(
            verdict(
                answers(&[
                    (0, unjoined.to_owned()),
                    (count - 1, refused("late actual"))
                ]),
                answers(&[])
            ),
            refusal(&last, Projection::Actual, "late actual")
        );
        assert_eq!(
            verdict(
                answers(&[(0, unjoined.to_owned())]),
                answers(&[(count - 1, refused("late expected"))])
            ),
            refusal(&last, Projection::Expected, "late expected")
        );
        assert_eq!(
            verdict(
                answers(&[(count - 1, refused("actual"))]),
                answers(&[(0, refused("expected"))])
            ),
            refusal(&last, Projection::Actual, "actual")
        );
        let moved = mismatch(verdict(answers(&[(5, unjoined.to_owned())]), answers(&[])));
        assert_eq!(moved.location.left, "space");
        assert_eq!(
            moved.location.right,
            ["qsPea", "qsTea", "edge", "edge"].map(str::to_owned)
        );
        assert_eq!(
            verdict(answers(&[]), answers(&[(6, refused("seventh"))])),
            refusal(
                &located(
                    "joined",
                    "default",
                    "zwnj",
                    ["qsPea", "qsTea", "edge", "edge"]
                ),
                Projection::Expected,
                "seventh"
            )
        );
    }

    /// A refusal names the mapping and the configuration it fell in when neither is the first, at any width, from the engine and from canned answers. Two prefers of the second stance, `wide`, that demand different outcomes before `qsIt` under `ss03` alone are refused in its `ss03` unit, after both units of `joined` and `wide`'s `default` unit check clean; canned answers that refuse only `wide`'s `ss03` expected projection, at the third window after a space, are refused there.
    #[test]
    fn a_refusal_names_a_later_mapping_and_configuration() {
        let gated = before("qsIt", &[("feature", "\"ss03\"")]);
        let wide = [("stance", "\"wide\"")];
        let dump = outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[]),
            &stances(
                &[
                    ("joined", &exits(&["baseline"])),
                    ("wide", &exits(&["baseline"])),
                ],
                &[],
            ),
            &policy(&[(
                "prefer",
                &seq(&[
                    &preferring("none", "baseline", &gated, &wide),
                    &preferring("baseline", "none", &gated, &wide),
                ]),
            )]),
        );
        let refused = refusal_of(verdict_of(&dump, &["default", "ss03"], &["joined", "wide"]));
        assert_eq!(
            (
                &refused.location,
                refused.projection,
                refused.bucket.as_str()
            ),
            (
                &located("wide", "ss03", "edge", ["qsIt", "qsPea", "edge", "edge"]),
                Projection::Actual,
                "E-AMBIGUOUS"
            )
        );
        let index = index_of(&dump);
        let check = check_over(
            &index,
            &["default", "ss03"],
            &[
                ("qsPea_qsTea", "joined", None, &[], &[]),
                ("qsPea_qsTea", "wide", None, &[], &[]),
            ],
        )
        .expect("the request resolves");
        let count = check.windows().len() * BOUNDARIES.len();
        let joined = vec!["qsPea_qsTea\tjoined\t\tbaseline\t\tbaseline\t0".to_owned(); count];
        let mut late = joined.clone();
        late[9] = r#"{"raise":"E-INCOMPARABLE","message":"canned"}"#.to_owned();
        let clean = [Some(joined.clone()), Some(joined.clone())];
        let answers = CannedAnswers {
            answers: vec![
                vec![clean.clone(), clean.clone()],
                vec![clean, [Some(joined), Some(late)]],
            ],
        };
        for workers in [1, 2, 8] {
            assert_eq!(
                check.run(Settle::Canned(&answers), workers),
                Ok(Verdict::Refusal(Box::new(Refusal {
                    location: located("wide", "ss03", "space", ["qsPea", "qsMay", "edge", "edge"]),
                    projection: Projection::Expected,
                    bucket: "E-INCOMPARABLE".to_owned(),
                    message: "canned".to_owned(),
                }))),
                "at {workers} workers"
            );
        }
    }

    /// A refusal after a later left names that left: two prefers of the ligature that demand different outcomes before `qsMay` only after a ZWNJ, or a namer dot, are refused at the third or the fourth left of the first window that starts with `qsMay`.
    #[test]
    fn a_refusal_after_a_later_left_names_that_left() {
        for (kind, left) in [("\"zwnj\"", "zwnj"), ("\"namer-dot\"", "namer-dot")] {
            let gated = when(&[
                ("left", &condition(&[("is_token", kind)])),
                ("right", &condition(&[("family", &names(&["qsMay"]))])),
            ]);
            let refused = refusal_of(verdict_of(
                &outgoing_dump(
                    &tea_exits(&exits(&["baseline"])),
                    &policy(&[]),
                    &stances(&[("joined", &exits(&["baseline"]))], &[]),
                    &policy(&[(
                        "prefer",
                        &seq(&[
                            &preferring("none", "baseline", &gated, &[]),
                            &preferring("baseline", "none", &gated, &[]),
                        ]),
                    )]),
                ),
                &["default"],
                &["joined"],
            ));
            assert_eq!(
                (
                    &refused.location,
                    refused.projection,
                    refused.bucket.as_str()
                ),
                (
                    &located(
                        "joined",
                        "default",
                        left,
                        ["qsMay", "qsPea", "edge", "edge"]
                    ),
                    Projection::Actual,
                    "E-AMBIGUOUS"
                )
            );
        }
    }

    /// Records on both sides that agree check clean: a yield before `qsMay` the ligature declares as its source does, and a local yield a declared replacement puts where the excepted source yield before `qsIt` would be. Without the declaration, the ligature's yield loses the baseline junction the source makes before `qsMay`.
    #[test]
    fn records_on_both_sides_that_agree_check_clean() {
        let joined = stances(&[("joined", &exits(&["baseline"]))], &[]);
        let matching = outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[("prefer", &seq(&[&yielding(&before("qsMay", &[]), &[])]))]),
            &joined,
            &policy(&[(
                "prefer",
                &seq(&[&yielding(
                    &before("qsMay", &[]),
                    &[("stance", "\"joined\"")],
                )]),
            )]),
        );
        assert_eq!(
            verdict_of(&matching, &["default"], &["joined"]),
            Verdict::Clean {
                mappings: 1,
                windows: 81 * 4
            }
        );
        let replaced = outgoing_dump(
            &tea_exits(&exits(&["baseline"])),
            &policy(&[(
                "prefer",
                &seq(&[&yielding(&before("qsIt", &[]), &[("id", "\"theirs\"")])]),
            )]),
            &joined,
            &policy(&[(
                "prefer",
                &seq(&[&yielding(
                    &before("qsMay", &[]),
                    &[("id", "\"ours\""), ("stance", "\"joined\"")],
                )]),
            )]),
        );
        assert_eq!(
            verdict_over(
                &replaced,
                &["default"],
                &[(
                    "qsPea_qsTea",
                    "joined",
                    None,
                    &["policy.prefer.theirs"],
                    &[("policy.prefer.theirs", "policy.prefer.ours")]
                )]
            ),
            Verdict::Clean {
                mappings: 1,
                windows: 81 * 4
            }
        );
        let lost = mismatch(verdict_of(&replaced, &["default"], &["joined"]));
        assert_eq!(
            (
                lost.expected.as_deref(),
                lost.actual.as_deref(),
                lost.location.right[0].as_str()
            ),
            (Some("baseline"), None, "qsMay")
        );
    }

    /// A trailing component with two stances: a mapping that names no source stance takes the first, `hook`, whose yield before `qsMay` the ligature lacks, as one that names `hook` does, and one that names `flat` checks clean, since the yield is `hook`'s alone.
    #[test]
    fn a_mapping_without_a_source_stance_takes_the_trailing_components_first() {
        let tea_stances = map(&[
            (
                "hook",
                &outgoing_tea_stance("hook", &[("exits", &exits(&["baseline"]))]),
            ),
            (
                "flat",
                &outgoing_tea_stance("flat", &[("exits", &exits(&["baseline"]))]),
            ),
        ]);
        let dump = outgoing_dump_over(
            &tea_stances,
            &policy(&[(
                "prefer",
                &seq(&[&yielding(&before("qsMay", &[]), &[("stance", "\"hook\"")])]),
            )]),
            &stances(&[("joined", &exits(&["baseline"]))], &[]),
            &policy(&[]),
        );
        for source in [None, Some("hook")] {
            let lost = mismatch(verdict_over(
                &dump,
                &["default"],
                &[("qsPea_qsTea", "joined", source, &[], &[])],
            ));
            assert_eq!(
                (
                    lost.location.source_stance.as_str(),
                    lost.expected.as_deref(),
                    lost.actual.as_deref()
                ),
                ("hook", None, Some("baseline")),
                "{source:?}"
            );
        }
        assert_eq!(
            verdict_over(
                &dump,
                &["default"],
                &[("qsPea_qsTea", "joined", Some("flat"), &[], &[])]
            ),
            Verdict::Clean {
                mappings: 1,
                windows: 81 * 4
            }
        );
    }

    /// The answer lines spell each verdict in the shape the build crate (engine/build-rs/src/outgoing.rs) reads: a mismatch and a refusal open with the same seven location fields, and a refusal follows them with its projection, its bucket and its message.
    #[test]
    fn each_verdict_has_its_answer_line() {
        assert_eq!(
            answer_line(&Verdict::Clean {
                mappings: 13,
                windows: 1_206_816
            }),
            r#"{"mappings":13,"windows":1206816}"#
        );
        let location = located(
            "joined",
            "ss03+ss05",
            "namer-dot",
            ["qsMay", "space", "edge", "edge"],
        );
        assert_eq!(
            answer_line(&Verdict::Mismatch(Box::new(Mismatch {
                location: location.clone(),
                expected: None,
                actual: Some("baseline".to_owned()),
            }))),
            r#"{"mismatch":{"ligature":"qsPea_qsTea","stance":"joined","source":"qsTea","source_stance":"hook","config":"ss03+ss05","left":"namer-dot","right":["qsMay","space","edge","edge"],"expected":null,"actual":"baseline"}}"#
        );
        assert_eq!(
            answer_line(&Verdict::Refusal(Box::new(Refusal {
                location: location.clone(),
                projection: Projection::Expected,
                bucket: "E-INCOMPARABLE".to_owned(),
                message: "\u{b7}Pea \"no\"".to_owned()
            }))),
            concat!(
                r#"{"refusal":{"ligature":"qsPea_qsTea","stance":"joined","source":"qsTea","source_stance":"hook","config":"ss03+ss05","left":"namer-dot","right":["qsMay","space","edge","edge"],"projection":"expected","bucket":"E-INCOMPARABLE","message":""#,
                "\\u00b7",
                r#"Pea \"no\""}}"#
            )
        );
        assert_eq!(
            answer_line(&Verdict::Refusal(Box::new(Refusal {
                location,
                projection: Projection::Actual,
                bucket: "E-AMBIGUOUS".to_owned(),
                message: "two".to_owned()
            }))),
            r#"{"refusal":{"ligature":"qsPea_qsTea","stance":"joined","source":"qsTea","source_stance":"hook","config":"ss03+ss05","left":"namer-dot","right":["qsMay","space","edge","edge"],"projection":"actual","bucket":"E-AMBIGUOUS","message":"two"}}"#
        );
    }
}
