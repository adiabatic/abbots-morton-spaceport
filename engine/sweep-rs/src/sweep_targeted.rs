//! The targeted mode of `make conform-deep` (`deep_sweep.py --targeted`): its rules, texts and units, which the sweep driver cuts and runs as it runs the exhaustive sweep's ([`crate::sweep_run`]), and its plan's counts, which `deep_sweep.plan_targeted` holds to the rules it counts in the same heads (`deep_sweep.targeted_key`, whose `settle:bk1-la4` class is `deep_sweep.targeted_rule`'s). The driver reads the settlement tables' heads here as `table.read_windows_head` reads them ([`crate::windows`]) and spells each certificate as `witness._token_text` spells its tokens ([`crate::spelling::Spelling`]).
//!
//! **The rules.** A rule is in the `settle:bk1-la4` class when it reads one glyph before its input and four after it: its backtrack and its fourth lookahead are not null. Each configuration's head ([`crate::windows::read_head`], its head file checked against the head's stamps and its line read as it streams) gives every rule's nine fields and every rule's certificate; its `config` must be the configuration, its `inputs` the head's `inputs` stamp, and its certificates one a rule.
//!
//! **The texts.** For each such rule of each settlement configuration, its certificate is spelled under its own configuration, or a guard certificate ([`GUARD_MARKER`] and a configuration) under the configuration it names, and its contexts are every text whose six positions take a family from its backtrack class, its input and its four lookahead classes, a family being the letters of the rune a label names before its first `.` or `@`, or a boundary label's character ([`crate::spelling::Spelling`]). A configuration's bases are its contexts and the certificates shaped under it, ordered by length and then by rank over the alphabet, the order the exhaustive sweep walks texts in. Each base gives a group: itself, unless an earlier group already holds it, and when it is a context, itself after each alphabet symbol. The groups keep no record of the texts placed: a base is already placed exactly when its text less its first symbol is a context, since that context's group, earlier in the order, holds the base as one of its variants, and no variant is ever placed twice, since a variant is one symbol longer than its base and every base of that length comes later. So a configuration is held as its bases alone, a few hundred thousand on the live tables, where its texts number in the millions.
//!
//! **The table for every combination.** Where a build ships the table `every-set` ([`EVERY_SET`]), the font's rules are that table's, so the plan reads its head alone and gives its rules' texts to every configuration of the request, the combinations of stylistic sets among them, which must hold every combination the spec has. A label of that table after the rule's backtrack names a letter with the sets it is under, `qsTea@ss05` for ·Tea with ss05 on and `qsTea` for ·Tea with none of its sets on ([`ams_kernel::every_set`]), and a rule gives a configuration the texts of the labels that the configuration's sets pick ([`Letter::under`]): none, where one of its slots has no label that they pick. A settled letter keeps no sets in its name, so a backtrack label is every configuration's. A set no letter of a text reads changes nothing in it, so a configuration shapes only the texts that each of its sets has a letter in; the same text under fewer sets is another configuration's. So a context without a letter of one of its configuration's sets is shaped only after the symbols that read every set it leaves out ([`Reads::before`]). A certificate is shaped under each configuration whose sets pick its letters and all have a letter in it. The table has no guard certificate, since no other configuration's windows are in it. A rule or a certificate that asks for one set both on and off is no text's under any combination, and the table has none ([`ams_kernel::fold::Prepared::held`] keeps such windows out of it), so the plan refuses a table with one ([`Reads::untextual`]) where every configuration would pass it by in silence. Each configuration counts all of the table's rules.
//!
//! **The units.** Each configuration's groups, in order, are cut into units of at least the request's unit size, its last unit holding the rest, so a context's variants share one walk; a unit is a run of bases ([`Slice`]), and its texts are spelled, in sweep order, only when the unit is about to start ([`texts_input`]), in the form a unit reads on its standard input ([`crate::sweep::TextList`]), the one `sweep_exec._texts_input` writes for `shape`.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

use ams_kernel::certificate::GUARD_MARKER;
use ams_kernel::every_set;
use ams_kernel::index::SpecIndex;

use crate::spelling::Spelling;
use crate::windows;

/// The table a build ships for every combination of the stylistic sets, as its files name it.
pub const EVERY_SET: &str = "every-set";

/// The stylistic sets of a configuration or a letter, a bit each in [`Reads::sets`]' order.
type Sets = u32;

/// The set a configuration names and no letter reads, so no text is shaped under it.
const UNREAD: Sets = 1 << 31;

/// A rule's slots after its backtrack, as a message names them.
const SLOTS: [&str; 5] = [
    "input",
    "lookahead 1",
    "lookahead 2",
    "lookahead 3",
    "lookahead 4",
];

/// One base: its text as alphabet positions, the symbols it is shaped after when it is a context (an index into [`ConfigTexts::before`]), and whether its group holds it.
#[derive(Clone, Debug)]
struct Base {
    symbols: Box<[u8]>,
    before: Option<usize>,
    fresh: bool,
}

/// One configuration's targeted texts: its bases in sweep order, the lists of symbols its contexts are shaped after, the `settle:bk1-la4` rules of its table, those among them whose certificate is a guard's, and its texts in all.
#[derive(Clone, Debug)]
pub struct ConfigTexts {
    pub config: String,
    bases: Vec<Base>,
    before: Vec<Box<[u8]>>,
    pub rules: u64,
    pub guards: u64,
    pub texts: u64,
}

/// A unit's texts: a run of one configuration's bases, `start` to `end`, and the count of texts their groups hold.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Slice {
    pub config: usize,
    pub start: usize,
    pub end: usize,
    pub texts: u64,
}

/// The targeted mode's plan: each configuration's texts, in the request's order, the alphabet, and the units.
#[derive(Clone, Debug)]
pub struct Plan {
    pub configs: Vec<ConfigTexts>,
    pub alphabet: Vec<u32>,
    pub slices: Vec<Slice>,
}

/// A rule of the `settle:bk1-la4` class: its six slots' labels, backtrack, input and four lookaheads, an empty slot holding none.
#[derive(Debug, Default)]
struct TargetedRule {
    slots: [Vec<String>; 6],
}

/// What the plan reads of one configuration's head line: each rule, kept only when it is in the class, and each rule's certificate.
#[derive(Debug, Default)]
struct HeadRules {
    rules: Vec<Option<TargetedRule>>,
    certificates: Vec<Vec<String>>,
}

/// What a label or a certificate's token stands for in a text: its symbols, the sets that change its letter, and which of them are on in it. A letter no set changes, a boundary and a settled letter have none.
#[derive(Clone, Debug)]
struct Letter {
    symbols: Box<[u8]>,
    own: Sets,
    on: Sets,
}

impl Letter {
    /// Whether a text under the sets `config` can hold it.
    fn under(&self, config: Sets) -> bool {
        config & self.own == self.on
    }
}

/// A letter that a set changes, as one name of the table has it: its rune, its sets and the ones on.
type State = (String, Sets, Sets);

/// Which sets each letter of the alphabet reads: a letter with a copy for a set, or a component of a ligature with one, as a text names a ligature through its components.
struct Reads {
    sets: Vec<String>,
    symbols: Vec<Sets>,
    /// Each name the table gives a letter that a set changes, with that letter's rune, its sets and the ones on.
    copies: HashMap<String, State>,
}

impl Reads {
    /// What the letters of `index`'s spec read, spelled by `spelling` over the alphabet's `positions`.
    fn of(
        index: &SpecIndex,
        spelling: &Spelling,
        positions: &HashMap<u32, u8>,
    ) -> Result<Self, String> {
        let mut sets: Vec<String> = every_set::sets_of(index)
            .into_iter()
            .map(|set| index.resolve(set).to_owned())
            .collect();
        sets.sort_unstable();
        if sets.len() >= 31 {
            return Err(format!(
                "{} stylistic sets change a letter, more than a targeted plan holds",
                sets.len()
            ));
        }
        let mut symbols = vec![0; positions.len()];
        let mut copies = HashMap::new();
        for (rune, own) in every_set::marker_features(index) {
            let rune = index.resolve(rune).to_owned();
            let names: Vec<&str> = own.iter().map(|set| index.resolve(*set)).collect();
            let bits: Vec<Sets> = names
                .iter()
                .map(|name| {
                    sets.iter()
                        .position(|set| set == name)
                        .map_or(0, |at| 1 << at)
                })
                .collect();
            let all = bits.iter().fold(0, |all, bit| all | bit);
            for codepoint in spelling.spell(std::slice::from_ref(&rune))? {
                if let Some(at) = positions.get(&codepoint) {
                    symbols[usize::from(*at)] |= all;
                }
            }
            for chosen in 0u32..1 << names.len() {
                let on: Vec<usize> = (0..names.len())
                    .filter(|at| chosen & (1 << at) != 0)
                    .collect();
                let label: Vec<&str> = on.iter().map(|at| names[*at]).collect();
                copies.insert(
                    every_set::copy_label(&rune, &label),
                    (
                        rune.clone(),
                        all,
                        on.iter().fold(0, |state, at| state | bits[*at]),
                    ),
                );
            }
        }
        Ok(Self {
            sets,
            symbols,
            copies,
        })
    }

    /// The sets a configuration's name says are on, one no letter reads as [`UNREAD`].
    fn config(&self, name: &str) -> Sets {
        if name == ams_kernel::stream::DEFAULT_CONFIG {
            return 0;
        }
        name.split('+').fold(0, |on, set| {
            on | self
                .sets
                .iter()
                .position(|known| known == set)
                .map_or(UNREAD, |at| 1 << at)
        })
    }

    /// Whether some one of the configurations' sets `configs` picks a letter from each of `slots`, so that a text can hold them side by side.
    fn textual<'l>(configs: &[Sets], slots: impl Iterator<Item = &'l [Letter]> + Clone) -> bool {
        configs.iter().any(|on| {
            slots
                .clone()
                .all(|slot| slot.iter().any(|letter| letter.under(*on)))
        })
    }

    /// Why no text holds what `slots` ask for, each a slot's name, empty for a certificate's token, with its labels: in order, the slots that hold nothing but letters a set changes and name one with a set that these slots ask for both on and off, each label as its letter and its sets.
    fn untextual(&self, slots: &[(&str, &[String])]) -> String {
        let copies: Vec<(&str, Vec<&State>)> = slots
            .iter()
            .filter_map(|(slot, labels)| {
                let named = labels
                    .iter()
                    .map(|label| self.copies.get(label.split('.').next().unwrap_or(label)));
                Some((*slot, named.collect::<Option<_>>()?))
            })
            .collect();
        let (on, off) = copies
            .iter()
            .flat_map(|(_, letters)| letters)
            .fold((0, 0), |(on, off), (_, own, held)| {
                (on | held, off | (own & !held))
            });
        let named = |bits: Sets| -> BTreeSet<&str> {
            let sets = self.sets.iter().enumerate();
            sets.filter(|(at, _)| bits & (1 << at) != 0)
                .map(|(_, set)| set.as_str())
                .collect()
        };
        let asked: Vec<String> = copies
            .iter()
            .filter(|(_, letters)| letters.iter().any(|(_, own, _)| own & on & off != 0))
            .map(|(slot, letters)| {
                let letters: Vec<String> = letters
                    .iter()
                    .map(|(rune, own, held)| {
                        let sets = every_set::sets_text(&named(*held), &named(own & !held));
                        format!("{rune} {sets}")
                    })
                    .collect();
                format!("{slot} {}", letters.join(" or "))
                    .trim_start()
                    .to_owned()
            })
            .collect();
        format!(
            "no text holds, since it asks for one set both on and off: {}",
            asked.join(", ")
        )
    }

    /// The sets of `config` that no letter of `text` reads.
    fn missing(&self, config: Sets, text: &[u8]) -> Sets {
        text.iter()
            .fold(config, |left, at| left & !self.symbols[usize::from(*at)])
    }

    /// The symbols that read every one of `missing`, every symbol when none is.
    fn before(&self, missing: Sets) -> Box<[u8]> {
        (0u8..=u8::MAX)
            .zip(&self.symbols)
            .filter(|(_, reads)| *reads & missing == missing)
            .map(|(at, _)| at)
            .collect()
    }
}

/// Plans the targeted mode, as the module docstring says, over the heads in `build` for the configurations `configs`, from the table [`EVERY_SET`] where `every` says a build ships it and otherwise from each settlement configuration's own, the alphabet `alphabet` and the spec dump at `spec`, cutting units of at least `unit_texts` texts. `stopped` is read between configurations, so a stop signal is not held up by the whole plan.
pub fn plan(
    build: &Path,
    configs: &[String],
    every: bool,
    alphabet: &[u32],
    spec: &str,
    unit_texts: u64,
    stopped: &AtomicBool,
) -> Result<Plan, String> {
    if alphabet.len() > usize::from(u8::MAX) + 1 {
        return Err(format!(
            "the alphabet holds {} symbols, more than a targeted text spells",
            alphabet.len()
        ));
    }
    let positions: HashMap<u32, u8> = alphabet
        .iter()
        .zip(0u8..=u8::MAX)
        .map(|(codepoint, position)| (*codepoint, position))
        .collect();
    let text = crate::read_input(spec)?;
    let parsed =
        ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{spec}: {error}"))?;
    drop(text);
    let spelling = Spelling::of(&parsed);
    if every {
        let index = SpecIndex::new(parsed);
        return plan_every_set(
            build, configs, alphabet, &positions, &spelling, &index, unit_texts, stopped,
        );
    }
    drop(parsed);
    let place = |codepoints: &[u32], what: &dyn Fn() -> String| -> Result<Box<[u8]>, String> {
        codepoints
            .iter()
            .map(|codepoint| {
                positions.get(codepoint).copied().ok_or_else(|| {
                    format!(
                        "{} holds U+{codepoint:04X}, which is not a symbol of the alphabet",
                        what()
                    )
                })
            })
            .collect()
    };
    let mut contexts: Vec<HashSet<Box<[u8]>>> = vec![HashSet::new(); configs.len()];
    let mut certificates: Vec<HashSet<Box<[u8]>>> = vec![HashSet::new(); configs.len()];
    let mut rules = vec![0u64; configs.len()];
    let mut guards = vec![0u64; configs.len()];
    let mut families: HashMap<String, Box<[u8]>> = HashMap::new();
    for (at, config) in configs.iter().enumerate() {
        if stopped.load(Ordering::SeqCst) {
            return Err("stopped while planning".to_owned());
        }
        let head = read_rules(build, config)?;
        for (rule, tokens) in head.rules.iter().zip(&head.certificates) {
            let Some(rule) = rule else {
                continue;
            };
            rules[at] += 1;
            let (source, tokens) = if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
                guards[at] += 1;
                let Some(named) = tokens.get(1) else {
                    return Err(format!(
                        "{config}: a guard certificate names no configuration"
                    ));
                };
                let Some(source) = configs.iter().position(|other| other == named) else {
                    return Err(format!(
                        "{config}: a guard certificate names {named}, which is no settlement configuration"
                    ));
                };
                (source, &tokens[2..])
            } else {
                (at, &tokens[..])
            };
            let spelled = spelling
                .spell(tokens)
                .map_err(|error| format!("{config}: a certificate does not spell: {error}"))?;
            certificates[source].insert(place(&spelled, &|| {
                format!("{config}'s certificate {}", hex(&spelled))
            })?);
            let mut spellings: Vec<Vec<Box<[u8]>>> = Vec::with_capacity(6);
            for slot in &rule.slots {
                let mut found: Vec<Box<[u8]>> = Vec::with_capacity(slot.len());
                for label in slot {
                    let family = label
                        .split('@')
                        .next()
                        .unwrap_or(label)
                        .split('.')
                        .next()
                        .unwrap_or(label);
                    let symbols = match families.get(family) {
                        Some(symbols) => symbols.clone(),
                        None => {
                            let spelled =
                                spelling.spell(&[family.to_owned()]).map_err(|error| {
                                    format!(
                                        "{config}: the class member {label} does not spell: {error}"
                                    )
                                })?;
                            let symbols =
                                place(&spelled, &|| format!("{config}'s class member {label}"))?;
                            families.insert(family.to_owned(), symbols.clone());
                            symbols
                        }
                    };
                    if !found.contains(&symbols) {
                        found.push(symbols);
                    }
                }
                spellings.push(found);
            }
            for_each_product(&spellings, &mut |text| {
                contexts[at].insert(text.into());
            });
        }
    }
    let reads = Reads {
        sets: Vec::new(),
        symbols: vec![0; alphabet.len()],
        copies: HashMap::new(),
    };
    let mut plan = Plan {
        configs: Vec::with_capacity(configs.len()),
        alphabet: alphabet.to_vec(),
        slices: Vec::new(),
    };
    for (at, config) in configs.iter().enumerate() {
        plan.add(
            config,
            (rules[at], guards[at]),
            (0, &reads),
            std::mem::take(&mut contexts[at]),
            &std::mem::take(&mut certificates[at]),
            unit_texts,
        );
    }
    Ok(plan)
}

/// The plan over the table [`EVERY_SET`]'s rules alone, each configuration's texts those its sets pick, as the module docstring says.
#[expect(
    clippy::too_many_arguments,
    reason = "what `plan` read of the spec and the request, handed on once"
)]
fn plan_every_set(
    build: &Path,
    configs: &[String],
    alphabet: &[u32],
    positions: &HashMap<u32, u8>,
    spelling: &Spelling,
    index: &SpecIndex,
    unit_texts: u64,
    stopped: &AtomicBool,
) -> Result<Plan, String> {
    if let Some((missing, _)) = every_set::combinations(index)
        .into_iter()
        .find(|(token, _)| !configs.contains(token))
    {
        return Err(format!(
            "the table {EVERY_SET} is for every combination of the stylistic sets, and the sweep covers no {missing}"
        ));
    }
    let reads = Reads::of(index, spelling, positions)?;
    let mut letters: HashMap<String, Letter> = HashMap::new();
    let mut letter = |label: &str, settled: bool| -> Result<Letter, String> {
        let name = label.split('.').next().unwrap_or(label);
        let key = if settled {
            name.split(every_set::COPY_SEPARATOR).next().unwrap_or(name)
        } else {
            name
        };
        let mut found = match letters.get(key) {
            Some(found) => found.clone(),
            None => {
                let (rune, own, on) = reads
                    .copies
                    .get(key)
                    .cloned()
                    .unwrap_or_else(|| (key.to_owned(), 0, 0));
                let symbols = spelling
                    .spell(&[rune])
                    .map_err(|error| format!("{EVERY_SET}: {label} does not spell: {error}"))?
                    .iter()
                    .map(|codepoint| {
                        positions.get(codepoint).copied().ok_or_else(|| {
                            format!(
                                "{EVERY_SET}'s {label} holds U+{codepoint:04X}, which is not a symbol of the alphabet"
                            )
                        })
                    })
                    .collect::<Result<_, _>>()?;
                let found = Letter { symbols, own, on };
                letters.insert(key.to_owned(), found.clone());
                found
            }
        };
        if settled {
            (found.own, found.on) = (0, 0);
        }
        Ok(found)
    };
    let head = read_rules(build, EVERY_SET)?;
    let mut rules: Vec<[Vec<Letter>; 6]> = Vec::new();
    let mut certificates: Vec<Vec<Letter>> = Vec::new();
    let ons: Vec<Sets> = configs.iter().map(|config| reads.config(config)).collect();
    for (at, (rule, tokens)) in head.rules.iter().zip(&head.certificates).enumerate() {
        let Some(rule) = rule else {
            continue;
        };
        if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
            return Err(format!(
                "{EVERY_SET}: a rule carries a guard certificate, which only a configuration's table has"
            ));
        }
        let certificate: Vec<Letter> = tokens
            .iter()
            .map(|token| letter(token, false))
            .collect::<Result<_, _>>()?;
        if !Reads::textual(&ons, certificate.chunks(1)) {
            let named: Vec<(&str, &[String])> = tokens.chunks(1).map(|token| ("", token)).collect();
            return Err(format!(
                "{EVERY_SET}: rule {} has a certificate {}",
                at + 1,
                reads.untextual(&named)
            ));
        }
        certificates.push(certificate);
        let mut slots: [Vec<Letter>; 6] = Default::default();
        for (place, slot) in rule.slots.iter().enumerate() {
            slots[place] = slot
                .iter()
                .map(|label| letter(label, place == 0))
                .collect::<Result<_, _>>()?;
        }
        if !Reads::textual(&ons, slots.iter().map(Vec::as_slice)) {
            let named: Vec<(&str, &[String])> = SLOTS
                .into_iter()
                .zip(rule.slots[1..].iter().map(Vec::as_slice))
                .collect();
            return Err(format!(
                "{EVERY_SET}: rule {} is one {}",
                at + 1,
                reads.untextual(&named)
            ));
        }
        rules.push(slots);
    }
    drop(head);
    let count = u64::try_from(rules.len()).unwrap_or(u64::MAX);
    let mut plan = Plan {
        configs: Vec::with_capacity(configs.len()),
        alphabet: alphabet.to_vec(),
        slices: Vec::new(),
    };
    for config in configs {
        if stopped.load(Ordering::SeqCst) {
            return Err("stopped while planning".to_owned());
        }
        let on = reads.config(config);
        let mut reached: HashMap<Sets, bool> = HashMap::new();
        let mut contexts: HashSet<Box<[u8]>> = HashSet::new();
        for slots in &rules {
            let spellings: Vec<Vec<Box<[u8]>>> = slots
                .iter()
                .map(|slot| {
                    let mut found: Vec<Box<[u8]>> = Vec::new();
                    for letter in slot.iter().filter(|letter| letter.under(on)) {
                        if !found.contains(&letter.symbols) {
                            found.push(letter.symbols.clone());
                        }
                    }
                    found
                })
                .collect();
            for_each_product(&spellings, &mut |text| {
                let missing = reads.missing(on, &text);
                if *reached
                    .entry(missing)
                    .or_insert_with(|| !reads.before(missing).is_empty())
                {
                    contexts.insert(text.into());
                }
            });
        }
        let certified: HashSet<Box<[u8]>> = certificates
            .iter()
            .filter(|tokens| tokens.iter().all(|token| token.under(on)))
            .map(|tokens| {
                tokens
                    .iter()
                    .flat_map(|token| token.symbols.iter().copied())
                    .collect::<Box<[u8]>>()
            })
            .collect();
        plan.add(
            config,
            (count, 0),
            (on, &reads),
            contexts,
            &certified,
            unit_texts,
        );
    }
    Ok(plan)
}

/// The exhaustive sweep's order: by length, then by rank over the alphabet, which for texts of one length is their positions' order.
fn sweep_order(left: &[u8], right: &[u8]) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

/// Calls `each` with every concatenation that takes one item from each of `slots` in turn, as `itertools.product` gives them; none when a slot is empty.
fn for_each_product(slots: &[Vec<Box<[u8]>>], each: &mut dyn FnMut(Vec<u8>)) {
    fn walk(slots: &[Vec<Box<[u8]>>], prefix: &mut Vec<u8>, each: &mut dyn FnMut(Vec<u8>)) {
        let Some((first, rest)) = slots.split_first() else {
            each(prefix.clone());
            return;
        };
        for item in first {
            let mark = prefix.len();
            prefix.extend_from_slice(item);
            walk(rest, prefix, each);
            prefix.truncate(mark);
        }
    }
    if slots.iter().any(Vec::is_empty) {
        return;
    }
    walk(slots, &mut Vec::new(), each);
}

fn hex(codepoints: &[u32]) -> String {
    codepoints
        .iter()
        .map(|codepoint| format!("{codepoint:04X}"))
        .collect::<Vec<_>>()
        .join(":")
}

impl Plan {
    /// Adds a configuration's texts and units: its contexts and the certificates shaped under it, for the `counts` of its table's rules and guards, under the sets `on` as `reads` reads them.
    fn add(
        &mut self,
        config: &str,
        (rules, guards): (u64, u64),
        (on, reads): (Sets, &Reads),
        contexts: HashSet<Box<[u8]>>,
        certificates: &HashSet<Box<[u8]>>,
        unit_texts: u64,
    ) {
        let at = self.configs.len();
        let mut texts: Vec<Box<[u8]>> = contexts
            .iter()
            .chain(certificates.difference(&contexts))
            .cloned()
            .collect();
        texts.sort_unstable_by(|left, right| sweep_order(left, right));
        let mut lists: HashMap<Sets, usize> = HashMap::new();
        let mut before: Vec<Box<[u8]>> = Vec::new();
        let bases: Vec<Base> = texts
            .into_iter()
            .map(|symbols| {
                let missing = reads.missing(on, &symbols);
                let list = contexts.contains(&symbols).then(|| {
                    *lists.entry(missing).or_insert_with(|| {
                        before.push(reads.before(missing));
                        before.len() - 1
                    })
                });
                let fresh =
                    missing == 0 && (symbols.is_empty() || !contexts.contains(&symbols[1..]));
                Base {
                    symbols,
                    before: list,
                    fresh,
                }
            })
            .collect();
        drop(contexts);
        let mut total = 0u64;
        let mut pending = 0u64;
        let mut start = 0usize;
        for (index, base) in bases.iter().enumerate() {
            let variants = base.before.map_or(0, |list| before[list].len());
            let group = u64::from(base.fresh) + u64::try_from(variants).unwrap_or(u64::MAX);
            if group == 0 {
                continue;
            }
            total += group;
            pending += group;
            if pending >= unit_texts {
                self.slices.push(Slice {
                    config: at,
                    start,
                    end: index + 1,
                    texts: pending,
                });
                start = index + 1;
                pending = 0;
            }
        }
        if pending > 0 {
            self.slices.push(Slice {
                config: at,
                start,
                end: bases.len(),
                texts: pending,
            });
        }
        self.configs.push(ConfigTexts {
            config: config.to_owned(),
            bases,
            before,
            rules,
            guards,
            texts: total,
        });
    }

    /// The texts of `slice` in sweep order, as alphabet positions.
    pub fn texts(&self, slice: &Slice) -> Vec<Box<[u8]>> {
        let config = &self.configs[slice.config];
        let mut texts: Vec<Box<[u8]>> =
            Vec::with_capacity(usize::try_from(slice.texts).unwrap_or(0));
        for base in &config.bases[slice.start..slice.end] {
            if base.fresh {
                texts.push(base.symbols.clone());
            }
            if let Some(list) = base.before {
                for symbol in &config.before[list] {
                    let mut variant = Vec::with_capacity(base.symbols.len() + 1);
                    variant.push(*symbol);
                    variant.extend_from_slice(&base.symbols);
                    texts.push(variant.into());
                }
            }
        }
        texts.sort_unstable_by(|left, right| sweep_order(left, right));
        texts
    }

    /// The texts of `slice` as a unit reads them on its standard input, the form `sweep_exec._texts_input` writes for `shape`: one text a line, its code points in hexadecimal separated by spaces.
    pub fn texts_input(&self, slice: &Slice) -> Vec<u8> {
        let mut out = Vec::new();
        for text in self.texts(slice) {
            for (at, position) in text.iter().enumerate() {
                if at > 0 {
                    out.push(b' ');
                }
                out.extend_from_slice(
                    format!("{:X}", self.alphabet[usize::from(*position)]).as_bytes(),
                );
            }
            out.push(b'\n');
        }
        out
    }
}

/// One configuration's head and head file in `build`, read and checked as the module docstring says.
fn read_rules(build: &Path, config: &str) -> Result<HeadRules, String> {
    let head_path = build.join(windows::head_name(config));
    let head_path = head_path.to_string_lossy();
    let head = windows::read_head(&head_path)?;
    let name = windows::head_file_name(config);
    let raw = windows::head_file(build, config, &head)?;
    let line = windows::head_line(&name, &raw)?;
    drop(raw);
    let payload = std::str::from_utf8(&line[windows::WINDOWS_MARKER.len()..line.len() - 1])
        .map_err(|error| format!("{name}: {error}"))?;
    let at = |error: String| format!("{name}: the head line {error}");
    let mut reader = serde_json::Deserializer::from_str(payload);
    let read = serde::Deserializer::deserialize_map(&mut reader, head_line::LineVisitor)
        .and_then(|read| reader.end().map(|()| read))
        .map_err(|error| at(format!("does not read: {error}")))?;
    if let Some(missing) = crate::windows::HEAD_LINE_KEYS
        .iter()
        .find(|key| !read.keys.iter().any(|seen| seen == *key))
    {
        return Err(at(format!("has no {missing:?}")));
    }
    let (Some(found), Some(stamped), Some(rules), Some(certificates)) =
        (read.config, read.inputs, read.rules, read.certificates)
    else {
        unreachable!("every key the head line must hold was read")
    };
    if found != config {
        return Err(at(format!("is {found}'s, not {config}'s")));
    }
    if stamped != head.inputs {
        return Err(at(format!(
            "is stamped {stamped:?} where its head records {:?}",
            head.inputs
        )));
    }
    if certificates.len() != rules.len() {
        return Err(format!(
            "{config}: the table carries {} certificate(s) for {} rule(s)",
            certificates.len(),
            rules.len()
        ));
    }
    Ok(HeadRules {
        rules,
        certificates,
    })
}

/// The head line read as it streams, keeping only what the plan reads: a configuration's line is megabytes of JSON, mostly rules whose slots list every member.
mod head_line {
    use std::fmt;

    use serde::de::{self, Deserialize, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor};

    use super::TargetedRule;

    /// The keys the line held, in order, and the values of the four the plan reads.
    #[derive(Default)]
    pub struct Line {
        pub keys: Vec<String>,
        pub config: Option<String>,
        pub inputs: Option<String>,
        pub rules: Option<Vec<Option<TargetedRule>>>,
        pub certificates: Option<Vec<Vec<String>>>,
    }

    /// Reads the line's object, refusing a key it holds twice and skipping the values of the keys the plan does not read.
    pub struct LineVisitor;

    impl<'de> Visitor<'de> for LineVisitor {
        type Value = Line;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Line, A::Error> {
            let mut line = Line::default();
            while let Some(key) = map.next_key::<String>()? {
                if line.keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                match key.as_str() {
                    "config" => line.config = Some(map.next_value()?),
                    "inputs" => line.inputs = Some(map.next_value()?),
                    "rules" => line.rules = Some(map.next_value::<Rules>()?.0),
                    "certificates" => line.certificates = Some(map.next_value()?),
                    _ => {
                        map.next_value::<IgnoredAny>()?;
                    }
                }
                line.keys.push(key);
            }
            Ok(line)
        }
    }

    /// Each rule, checked to be the nine fields `artifacts::write_windows` writes, `[input, five slots, outcome, provenance, joint]`, and kept when its backtrack and its fourth lookahead are not null.
    struct Rules(Vec<Option<TargetedRule>>);

    impl<'de> Deserialize<'de> for Rules {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RulesVisitor;
            impl<'de> Visitor<'de> for RulesVisitor {
                type Value = Rules;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a list of rules")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
                    let mut rules = Vec::new();
                    while let Some(rule) = seq.next_element::<Rule>()? {
                        rules.push(rule.0);
                    }
                    Ok(Rules(rules))
                }
            }
            deserializer.deserialize_seq(RulesVisitor)
        }
    }

    struct Rule(Option<TargetedRule>);

    impl<'de> Deserialize<'de> for Rule {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RuleVisitor;
            impl<'de> Visitor<'de> for RuleVisitor {
                type Value = Rule;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a rule's nine fields")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rule, A::Error> {
                    let short = |read: usize| de::Error::invalid_length(read, &RuleVisitor);
                    let input: String = seq.next_element()?.ok_or_else(|| short(0))?;
                    let mut slots: Vec<Option<Vec<String>>> = Vec::with_capacity(5);
                    for read in 1..6 {
                        slots.push(seq.next_element()?.ok_or_else(|| short(read))?);
                    }
                    seq.next_element::<String>()?.ok_or_else(|| short(6))?;
                    seq.next_element::<Vec<String>>()?.ok_or_else(|| short(7))?;
                    seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
                    if seq.next_element::<IgnoredAny>()?.is_some() {
                        return Err(de::Error::invalid_length(10, &RuleVisitor));
                    }
                    if slots[0].is_none() || slots[4].is_none() {
                        return Ok(Rule(None));
                    }
                    let mut slots = slots.into_iter().map(Option::unwrap_or_default);
                    let backtrack = slots.next().unwrap_or_default();
                    let mut kept = TargetedRule::default();
                    kept.slots[0] = backtrack;
                    kept.slots[1] = vec![input];
                    for (at, slot) in slots.enumerate() {
                        kept.slots[2 + at] = slot;
                    }
                    Ok(Rule(Some(kept)))
                }
            }
            deserializer.deserialize_seq(RuleVisitor)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base(symbols: &[u8], context: bool, fresh: bool) -> Base {
        Base {
            symbols: symbols.into(),
            before: context.then_some(0),
            fresh,
        }
    }

    /// A product takes one item from each slot in turn, the first slot slowest, and an empty slot gives none.
    #[test]
    fn a_product_concatenates_one_item_of_each_slot() {
        let slots: Vec<Vec<Box<[u8]>>> = vec![
            vec![[0u8].into(), [1u8, 2].into()],
            vec![[3u8].into()],
            vec![[4u8].into(), [5u8].into()],
        ];
        let mut found = Vec::new();
        for_each_product(&slots, &mut |text| found.push(text));
        assert_eq!(
            found,
            [
                vec![0, 3, 4],
                vec![0, 3, 5],
                vec![1, 2, 3, 4],
                vec![1, 2, 3, 5]
            ]
        );
        let mut none = 0;
        for_each_product(&[vec![[0u8].into()], Vec::new()], &mut |_| none += 1);
        assert_eq!(none, 0);
    }

    /// A unit's texts are its bases, each unless an earlier group holds it, and each context after every symbol, in sweep order; the group of a base that is a context's variant holds only its own variants.
    #[test]
    fn a_units_texts_are_its_groups_in_sweep_order() {
        let plan = Plan {
            configs: vec![ConfigTexts {
                config: "default".to_owned(),
                bases: vec![
                    base(&[1], true, true),
                    base(&[2, 0], false, true),
                    base(&[0, 1], true, false),
                ],
                before: vec![[0, 1, 2].into()],
                rules: 1,
                guards: 0,
                texts: 1 + 3 + 1 + 3,
            }],
            alphabet: vec![0xE650, 0x20, 0x200C],
            slices: Vec::new(),
        };
        let slice = Slice {
            config: 0,
            start: 0,
            end: 3,
            texts: 8,
        };
        let texts: Vec<Vec<u8>> = plan.texts(&slice).into_iter().map(Vec::from).collect();
        assert_eq!(
            texts,
            [
                vec![1],
                vec![0, 1],
                vec![1, 1],
                vec![2, 0],
                vec![2, 1],
                vec![0, 0, 1],
                vec![1, 0, 1],
                vec![2, 0, 1]
            ]
        );
        assert_eq!(
            String::from_utf8(plan.texts_input(&Slice {
                end: 1,
                texts: 4,
                ..slice
            }))
            .expect("text"),
            "20\nE650 20\n20 20\n200C 20\n"
        );
    }
}
