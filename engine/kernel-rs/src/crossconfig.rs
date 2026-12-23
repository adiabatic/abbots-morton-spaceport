//! Cross-configuration liveness: the windows each configuration's table takes from the others before it is folded for the last time.
//!
//! The font's rules are the table `every-set`'s ([`crate::every_set`]), which takes no part in this exchange: the exchange makes the configurations' tables fold into one settlement lookup (`shipped_order` in engine/build-rs/src/emit_gsub.rs) that answers every configuration's windows, the lookup a font of those tables alone ships, as one built without `every-set` is. This module calls that fold the shipped lookup, and its order the shipped order. A settled left's label is the same under every configuration, so a rule one configuration folds can match a window that only another configuration reaches. A configuration's fold decides a block's rules from the rows it has, and a key it never reaches is a don't-care there: a block may answer it with whatever its other rows settle to. The shipped order sorts every rule with a backtrack ahead of every rule without one, so such a rule can fire on another configuration's window before that configuration's own rule does.
//!
//! For any window, the rule the shipped lookup fires is the first match of the earliest configuration (in fold order) whose table holds it, and that configuration's own first match: the emitter's sort never moves a later rule of one table ahead of an earlier rule of that table that matches some window both match, because within one table a later rule that overlaps an earlier one is never in an earlier [`bucket`] (a backtrack-free rule never precedes a backtrack rule it overlaps, and between rules of one status the later one constrains only lookahead slots the earlier one constrains, with the same classes; `fold.rs`'s `the_emitter_s_sort_never_moves_an_overlapping_rule_ahead` checks this), and the fold keeps each rule at its first occurrence. So the fired rule is whichever configuration's own first match ships earliest, and the shipped lookup answers every window every configuration keeps live exactly when, for every such window, no configuration's first match that gives another outcome ships ahead of every first match that gives the window's own. Where a rule ships is its [`bucket`] under the emitter's sort, then, inside a bucket, the [`Spellings::rank`] of the earliest configuration that holds it. This module enforces that statement on the tables before they are written. Both are this module's model of the emitter's order, so each table carries them to the emitter ([`Spellings::fold_order`], [`rule_buckets`], the windows head's `fold_order` and `buckets`), and the emission refuses a table where its own order disagrees (`fold` in engine/build-rs/src/emit_gsub.rs). Since the fold makes the rules two tables share one, it also refuses a key two tables give two outcomes. So a source also sends a configuration the rows its own rule answers when that configuration publishes the rule's key with another outcome, and the exchange ends only with one outcome per key ([`one_outcome_per_key`]).
//!
//! The exchange runs in rounds between the configurations of one build ([`crate::fanout::run_configs_tables`]). Each configuration publishes its current rules ([`SharedRules`]). Each configuration then reads every configuration's rules and, as a source, evaluates them over its own rows ([`exports`]), and sends each configuration exactly the rows whose wrong answer there would ship first, and the rows its own rule answers where that configuration publishes the rule's key with another outcome ([`ForeignRow`]). A receiver takes them in ([`Imports::absorb`]), refolds the inputs that gained rows, and publishes again. The next round evaluates only the inputs some configuration refolded, and the rounds stop when no configuration sends anything. If two configurations then still publish a key with two outcomes, one more round, over the inputs of such keys ([`contested`]), also sends a configuration the rows it answers wrongly with such a rule, which can show each of the two the slot its rule left out; the rounds go on from there, and the key is refused when that round moves nothing. An imported row is a row like the configuration's own to [`crate::rulefold`], so the refolded rules answer it, and the fold's replay checks that they do. The rules an imported row is the only reason for are guard rules, and each carries a certificate settled under the configuration the row is live in ([`crate::certificate::guard_certificate`]).
//!
//! Labels cross between configurations through [`Spellings`]. A rune has a marker copy for each set of its marker features: the stylistic sets its unlock rows name, plus each policy-only set (one no rune's unlock rows name) that one of its own policy records is gated on. Each configuration renames the rune's raw labels to its own copy before settlement (`model.raw_rename_map`). So a raw label means a different glyph under two configurations that set the rune's features differently. Between configurations the crate writes such a label as a tag, `<raw>@<features>`, naming the features the source configuration sets for the rune (`qsTea@` for the bare rune, `qsTea.noentry@ss03_ss05` for a locked copy under both sets), and a configuration writes its own copy as the raw label. A tag in a configuration's rules names a glyph its own stream never holds, so the crate's replays never match it, and the emitter spells it as the marker copy it names (`Renamer` in engine/build-rs/src/emit_gsub.rs). The crate never needs a marker copy's name. The late-formation guard (`guard.rs`) quantifies over the policy-only sets too, so its verdicts hold under every configuration. `engine/test_settle.py`'s per-configuration guard sweep checks that, not the conform sweep, whose two sides form ligatures from the same quantified verdicts.
//!
//! A row's `#NA` after a letter means that the window does not carry that slot, so the outcome is the same for every label there ([`crate::fold::open_slot`], which the shipped-order walk reads too). The evaluation reads it so: a source row is answered wrongly when any continuation through the slot reaches a rule with another outcome first. A receiver refuses an imported row that overlaps one of its own rows, or another imported row, with a different outcome, since one shipped lookup cannot give both, and names both configurations. The refusal counts as live every continuation of an open slot that the open row's own configuration can spell, even one it never reaches, as the shipped-order walk does. A marker rune's glyph under another configuration's sets is no continuation, since the open row's configuration renames that rune to a glyph of its own before it settles anything: under ss04 a window open after two letters says nothing about a window that carries `qsIt@`, the bare ·It, and the lookup tells the two texts apart by that glyph. An open slot is therefore read by the configurations its row is live in, which is why a receiver keeps them all ([`ImportedRow::live`]). Relaxing the refusal alone would move the error into the walk, after the table build and with a less pointed message, and relaxing both would need each continuation's reachability in the source, computed at the build's memory peak.

use std::borrow::Cow;
use std::collections::BTreeMap;
use std::rc::Rc;

use crate::certificate::{self, Chains};
use crate::every_set::marker_features;
use crate::fold::{KeyedRows, LabelRows, NA_LABEL, Rule, boundaryish, open_slot};
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::model::Sym;
use crate::stream::key_repr;
use crate::types::RightToken;

/// The separator between a raw label and the feature set a tag names.
pub const TAG_SEPARATOR: char = '@';

/// The suffix of a locked copy's label, `model.locked_glyph_name`.
const LOCKED_SUFFIX: &str = ".noentry";

/// The boundary labels a left slot can carry, in the order a boundary closure tries them.
const BOUNDARY_LEFTS: [&str; 4] = ["#EDGE", "space", "periodcentered", "uni200C"];

/// The boundary labels a right slot can carry.
const BOUNDARY_RIGHTS: [&str; 4] = ["#EDGE", "space", "uni200C", "periodcentered"];

/// How the configurations of one build spell the raw labels of the marker runes: each such rune's marker features (`model.relevant_marker_features`), and each configuration's subset of them.
pub struct Spellings {
    tokens: Vec<String>,
    states: Vec<HashMap<String, String>>,
    ranks: Vec<usize>,
}

impl Spellings {
    /// The spellings of the configurations `configs`, each a token and its features, in list order. [`marker_features`] says which runes are marker runes.
    pub fn new<'c>(
        index: &SpecIndex,
        configs: impl IntoIterator<Item = (&'c str, &'c [Sym])>,
    ) -> Self {
        let unlocks: Vec<(String, Vec<String>)> = marker_features(index)
            .into_iter()
            .map(|(rune, features)| {
                let text = |symbol: Sym| index.resolve(symbol).to_owned();
                (text(rune), features.into_iter().map(text).collect())
            })
            .collect();
        let mut tokens: Vec<String> = Vec::new();
        let mut states: Vec<HashMap<String, String>> = Vec::new();
        let mut sorted_features: Vec<Vec<&str>> = Vec::new();
        for (token, features) in configs {
            let active: HashSet<&str> = features
                .iter()
                .map(|feature| index.resolve(*feature))
                .collect();
            let mut named: Vec<&str> = active.iter().copied().collect();
            named.sort_unstable();
            sorted_features.push(named);
            states.push(
                unlocks
                    .iter()
                    .map(|(rune, unlocked)| {
                        let on: Vec<&str> = unlocked
                            .iter()
                            .map(String::as_str)
                            .filter(|feature| active.contains(feature))
                            .collect();
                        (rune.clone(), on.join("_"))
                    })
                    .collect(),
            );
            tokens.push(token.to_owned());
        }
        let ranks = fold_ranks(&sorted_features);
        Self {
            tokens,
            states,
            ranks,
        }
    }

    /// The spelling of a table that stands alone and names its marker copies itself, as the table `every-set` does ([`crate::every_set`]): every label is its own canonical form.
    pub fn alone(token: &str) -> Self {
        Self {
            tokens: vec![token.to_owned()],
            states: vec![HashMap::default()],
            ranks: vec![0],
        }
    }

    /// Where the emitter's fold appends a configuration's rules (`fold` in engine/build-rs/src/emit_gsub.rs, which visits the configurations sorted by their sorted feature lists): `default` first. Inside one [`bucket`], a rule of a configuration with a lower rank ships first.
    pub fn rank(&self, config: usize) -> usize {
        self.ranks[config]
    }

    /// The configurations' tokens, in list order.
    pub fn tokens(&self) -> &[String] {
        &self.tokens
    }

    /// The configurations' tokens in [`Spellings::rank`] order, the order the windows head carries for the emitter to check against its own.
    pub fn fold_order(&self) -> Vec<String> {
        let mut order: Vec<(usize, &String)> = self
            .tokens
            .iter()
            .enumerate()
            .map(|(config, token)| (self.ranks[config], token))
            .collect();
        order.sort_unstable();
        order.into_iter().map(|(_, token)| token.clone()).collect()
    }

    /// The marker rune a raw label names, or `None` for any other label, a tag included.
    fn marker_rune<'l>(&self, label: &'l str) -> Option<&'l str> {
        if label.contains(TAG_SEPARATOR) {
            return None;
        }
        let rune = label.strip_suffix(LOCKED_SUFFIX).unwrap_or(label);
        self.states
            .first()
            .is_some_and(|state| state.contains_key(rune))
            .then_some(rune)
    }

    /// A raw label of `config` in the form every configuration reads alike: a marker rune's label as a tag naming the features `config` sets for the rune, and any other label, a tag included, unchanged.
    pub fn canonical<'l>(&self, config: usize, label: &'l str) -> Cow<'l, str> {
        match self.marker_rune(label) {
            Some(rune) => Cow::Owned(format!(
                "{label}{TAG_SEPARATOR}{}",
                self.states[config][rune]
            )),
            None => Cow::Borrowed(label),
        }
    }

    /// A canonical label as `config` writes it: a tag naming the features `config` sets for its rune as the raw label, and anything else unchanged.
    pub fn local<'l>(&self, config: usize, label: &'l str) -> Cow<'l, str> {
        let Some((raw, state)) = label.split_once(TAG_SEPARATOR) else {
            return Cow::Borrowed(label);
        };
        let rune = raw.strip_suffix(LOCKED_SUFFIX).unwrap_or(raw);
        match self.states[config].get(rune) {
            Some(own) if own == state => Cow::Borrowed(raw),
            _ => Cow::Borrowed(label),
        }
    }

    /// A label of `from` as `to` writes it.
    pub fn translate(&self, from: usize, to: usize, label: &str) -> String {
        self.local(to, &self.canonical(from, label)).into_owned()
    }

    /// Whether `config`'s stream can carry a label that `writer` writes this way: any label but a glyph of a marker rune for a feature state other than the one `config` gives the rune.
    fn carries(&self, config: usize, writer: usize, label: &str) -> bool {
        !self
            .local(config, &self.canonical(writer, label))
            .contains(TAG_SEPARATOR)
    }

    /// A key of `config`'s rows in canonical form, every slot through [`Spellings::canonical`]: a left whose row settled to its own raw input is a marker rune's raw label, which the emitter renames per configuration in the backtrack as in the lookahead.
    fn canonical_key(&self, config: usize, key: [&str; 6]) -> [String; 6] {
        key.map(|label| self.canonical(config, label).into_owned())
    }

    /// An outcome of `config` in canonical form. Only an identity outcome, which is the raw input, can name a marker copy.
    fn canonical_outcome(&self, config: usize, input: &str, outcome: &str) -> String {
        if outcome == input {
            self.canonical(config, outcome).into_owned()
        } else {
            outcome.to_owned()
        }
    }
}

/// Each configuration's position when the configurations are sorted by their sorted feature lists, ties kept in list order.
fn fold_ranks(sorted_features: &[Vec<&str>]) -> Vec<usize> {
    let mut order: Vec<usize> = (0..sorted_features.len()).collect();
    order.sort_by(|left, right| sorted_features[*left].cmp(&sorted_features[*right]));
    let mut ranks = vec![0; order.len()];
    for (rank, config) in order.into_iter().enumerate() {
        ranks[config] = rank;
    }
    ranks
}

/// One published rule in canonical labels: its five slots (the backtrack and the four lookahead classes, `None` where unconstrained), its outcome, and its [`bucket`].
pub struct SharedRule {
    pub slots: [CanonicalClass; 5],
    pub outcome: Box<str>,
    pub bucket: u8,
    pub key: Box<str>,
}

/// Where the emitter's sort puts a rule (`sort_key` in engine/build-rs/src/emit_gsub.rs), from its slots in canonical labels: the rules with a backtrack ahead of those without, and inside each, the rules whose lookahead names a marker copy (a tag with features, or its locked copy) or `uni200C` ahead of the rest. A lower bucket ships earlier, and the sort is stable, so rules of one bucket ship in the order the fold appends them.
pub fn bucket<S: AsRef<str>>(slots: [Option<&[S]>; 5]) -> u8 {
    let named = |slot: Option<&[S]>, wanted: &dyn Fn(&str) -> bool| {
        slot.is_some_and(|members| members.iter().any(|member| wanted(member.as_ref())))
    };
    let marker = |label: &str| {
        label
            .split_once(TAG_SEPARATOR)
            .is_some_and(|(_, state)| !state.is_empty())
            || label == "uni200C"
    };
    let unconstrained_left = slots[0].is_none_or(|members| members.is_empty());
    let early = slots[1..].iter().any(|slot| named(*slot, &marker));
    (u8::from(unconstrained_left) << 1) | u8::from(!early)
}

/// One configuration's rules as it publishes them for the others to evaluate, grouped by canonical input in table order, with the configuration's list position, and each rule key it publishes mapped to the canonical outcome of its first rule with that key. They hold owned text, so they can cross threads.
#[derive(Default)]
pub struct SharedRules {
    pub config: usize,
    pub by_input: BTreeMap<Box<str>, Vec<SharedRule>>,
    pub keys: HashMap<Box<str>, Box<str>>,
}

/// The text two rules share exactly when the emitter folds them into one shipped rule (`fold` in engine/build-rs/src/emit_gsub.rs keys a rule by its input and its five slots, members in order, after renaming): the canonical input and slots, tab-separated.
fn rule_key<S: AsRef<str>>(input: &str, slots: [Option<&[S]>; 5]) -> Box<str> {
    let mut key = String::from(input);
    for slot in slots {
        key.push('\t');
        match slot {
            Some(members) => {
                for (at, member) in members.iter().enumerate() {
                    if at > 0 {
                        key.push(' ');
                    }
                    key.push_str(member.as_ref());
                }
            }
            None => key.push('-'),
        }
    }
    key.into_boxed_str()
}

/// A rule's five slots in `config`'s canonical labels.
fn canonical_slots(spellings: &Spellings, config: usize, rule: &Rule) -> [CanonicalClass; 5] {
    let class = |slot: &Option<Vec<Rc<str>>>| {
        slot.as_ref().map(|members| {
            members
                .iter()
                .map(|member| Box::from(&*spellings.canonical(config, member)))
                .collect::<Box<[Box<str>]>>()
        })
    };
    [
        class(&rule.backtrack),
        class(&rule.look1),
        class(&rule.look2),
        class(&rule.look3),
        class(&rule.look4),
    ]
}

/// One slot's class in canonical labels, `None` where the slot is unconstrained.
pub type CanonicalClass = Option<Box<[Box<str>]>>;

/// Each of `config`'s rules' [`bucket`], in rule order. The windows head carries them beside [`Spellings::fold_order`], and the emission refuses a table when either disagrees with the order it ships, so this module's model of that order is checked against the emitter on every build.
pub fn rule_buckets(spellings: &Spellings, config: usize, rules: &[Rule]) -> Vec<u8> {
    rules
        .iter()
        .map(|rule| {
            let slots = canonical_slots(spellings, config, rule);
            bucket(slots.each_ref().map(|slot| slot.as_deref()))
        })
        .collect()
}

impl SharedRules {
    /// The rules of `config` in canonical labels.
    pub fn of(spellings: &Spellings, config: usize, rules: &[Rule]) -> Self {
        let mut by_input: BTreeMap<Box<str>, Vec<SharedRule>> = BTreeMap::new();
        let mut keys: HashMap<Box<str>, Box<str>> = HashMap::default();
        for rule in rules {
            let slots = canonical_slots(spellings, config, rule);
            let bucket = bucket(slots.each_ref().map(|slot| slot.as_deref()));
            let input = spellings.canonical(config, &rule.input_glyph);
            let key = rule_key(&input, slots.each_ref().map(|slot| slot.as_deref()));
            let outcome: Box<str> =
                Box::from(&*spellings.canonical_outcome(config, &rule.input_glyph, &rule.outcome));
            keys.entry(key.clone()).or_insert_with(|| outcome.clone());
            by_input
                .entry(Box::from(&*input))
                .or_default()
                .push(SharedRule {
                    slots,
                    outcome,
                    bucket,
                    key,
                });
        }
        Self {
            config,
            by_input,
            keys,
        }
    }
}

/// Checks that no rule of `config` has a key another configuration publishes with another outcome. The emission folds the rules two tables share into one and refuses a key two tables give two outcomes, so the error names the first such rule's key, both configurations and both outcomes. `published` holds every configuration's rules, `config`'s own included, by list position.
pub fn one_outcome_per_key(
    spellings: &Spellings,
    config: usize,
    published: &[&SharedRules],
) -> Result<(), String> {
    let tokens = spellings.tokens();
    for rules in published[config].by_input.values() {
        for rule in rules {
            for (other, theirs) in published.iter().enumerate() {
                if other == config {
                    continue;
                }
                if let Some(outcome) = theirs.keys.get(&rule.key)
                    && *outcome != rule.outcome
                {
                    return Err(format!(
                        "{}: the rule ({}) gives {} here and {} under {}; the emitter folds the rules two tables share into one, so one shipped lookup cannot give both",
                        tokens[config],
                        rule.key.replace('\t', ", "),
                        rule.outcome,
                        outcome,
                        tokens[other],
                    ));
                }
            }
        }
    }
    Ok(())
}

/// The canonical inputs of the rules whose key two configurations publish with two outcomes ([`one_outcome_per_key`]).
pub fn contested(published: &[&SharedRules]) -> HashSet<Box<str>> {
    let mut inputs: HashSet<Box<str>> = HashSet::default();
    for (at, rules) in published.iter().enumerate() {
        for (input, rules) in &rules.by_input {
            let two = |rule: &SharedRule| {
                published[at + 1..].iter().any(|theirs| {
                    theirs
                        .keys
                        .get(&rule.key)
                        .is_some_and(|outcome| *outcome != rule.outcome)
                })
            };
            if !inputs.contains(input) && rules.iter().any(two) {
                inputs.insert(input.clone());
            }
        }
    }
    inputs
}

/// One row a source sends a receiver: its key and outcome in canonical labels, the configuration it is live in (by list position), the source row's provenance and joint flag, and the tokens a row chain to it fixes with its input's position among them (`certificate::fixed_tokens`), which a guard rule's certificate is completed from.
#[derive(Clone, Debug)]
pub struct ForeignRow {
    pub key: [String; 6],
    pub outcome: String,
    pub source: usize,
    pub provenance: Vec<String>,
    pub joint: bool,
    pub chain: Option<(Vec<RightToken>, usize)>,
}

/// One received row, in the receiver's labels. `source` is the first configuration that sent it, whose provenance and chain it holds, and `live` has the bit of every configuration that sent it, by list position.
#[derive(Clone, Debug)]
pub struct ImportedRow {
    pub key: [Rc<str>; 6],
    pub outcome: Rc<str>,
    pub source: usize,
    pub live: u64,
    pub provenance: Vec<String>,
    pub joint: bool,
    pub chain: Option<(Vec<RightToken>, usize)>,
}

impl ImportedRow {
    pub fn key_text(&self) -> [&str; 6] {
        self.key.each_ref().map(|label| &**label)
    }
}

/// A row's key in the receiver's labels and the bit of every configuration it is live in, by list position.
#[derive(Clone, Copy)]
struct Live<'k> {
    key: [&'k str; 6],
    configs: u64,
}

/// Two configurations that keep a common window live, the first through `one` and the second through `other`, two rows with the same input and left, or `None` when the rows describe no common window. They describe one when they agree on every slot both carry, up to the first slot either leaves open, and some configuration of the row that is open there can spell every label the other row carries from there on ([`Spellings::carries`]). `receiver` is the configuration whose labels both keys are in.
fn overlapping(
    spellings: &Spellings,
    receiver: usize,
    one: Live<'_>,
    other: Live<'_>,
) -> Option<(usize, usize)> {
    let [one_end, other_end] = [one, other].map(|row| open_slot(&row.key).unwrap_or(6));
    let end = one_end.min(other_end);
    if one.key[2..end] != other.key[2..end] {
        return None;
    }
    let live = |row: Live<'_>, past: &[&str]| {
        (0..spellings.tokens().len()).find(|&config| {
            row.configs & (1 << config) != 0
                && past
                    .iter()
                    .all(|label| spellings.carries(config, receiver, label))
        })
    };
    Some((
        live(one, &other.key[end..other_end])?,
        live(other, &one.key[end..one_end])?,
    ))
}

/// One rule of another configuration in the source's own labels: each class sorted, without the members that are tags here, which no row of the source carries. `collides` holds a bit per list position for each configuration that publishes the rule's key with another outcome than the rule's own configuration does.
struct Compiled {
    slots: [Option<Vec<Box<str>>>; 5],
    outcome: Box<str>,
    bucket: u8,
    key: Box<str>,
    collides: u64,
}

impl Compiled {
    fn admits(&self, slot: usize, label: &str) -> bool {
        self.slots[slot].as_ref().is_none_or(|members| {
            members
                .binary_search_by(|member| (**member).cmp(label))
                .is_ok()
        })
    }

    fn constrains(&self, slot: usize) -> bool {
        self.slots[slot].is_some()
    }
}

/// `rules` in `source`'s labels. A rule a class of which keeps no member can match no row of the source, so it is left out, which changes no first match.
fn compile(spellings: &Spellings, source: usize, rules: &[SharedRule]) -> Vec<Compiled> {
    rules
        .iter()
        .filter_map(|rule| {
            let mut slots: [Option<Vec<Box<str>>>; 5] = Default::default();
            for (held, slot) in slots.iter_mut().zip(&rule.slots) {
                if let Some(members) = slot {
                    let mut local: Vec<Box<str>> = members
                        .iter()
                        .map(|member| spellings.local(source, member))
                        .filter(|member| !member.contains(TAG_SEPARATOR))
                        .map(|member| Box::from(&*member))
                        .collect();
                    if local.is_empty() {
                        return None;
                    }
                    local.sort();
                    local.dedup();
                    *held = Some(local);
                }
            }
            Some(Compiled {
                slots,
                outcome: Box::from(&*spellings.local(source, &rule.outcome)),
                bucket: rule.bucket,
                key: rule.key.clone(),
                collides: 0,
            })
        })
        .collect()
}

/// The configurations whose first match on some window of a row's key gives an outcome other than `outcome` from a rule that ships ahead of every first match that gives it, as a bit per list position, never the source's own. `candidates` holds each configuration's rules for the row's input that admit its left, in rule order. The key's slots up to its open slot must match as they stand, and from the open slot on every continuation counts ([`open_slot`]). A first match's place in the shipped order is its [`bucket`] and then, inside a bucket, the configuration's [`Spellings::rank`] for a wrong rule and `shipped_rank` for a right one (where its earliest holder ships it). A wrong rule at the same place as a right one is its configuration's own and precedes it in that table. The configurations that publish the key of the source's own first match with another outcome (its `collides`) are flagged too, wherever their own rules ship, and so is a configuration whose wrong first match has a key that another one publishes with another outcome.
fn misanswering(
    candidates: &[Vec<&Compiled>],
    key: [&str; 6],
    outcome: &str,
    source: usize,
    ranks: &[usize],
    shipped_rank: &dyn Fn(&Compiled) -> usize,
) -> u64 {
    let open = open_slot(&key);
    let fixed = open.unwrap_or(6);
    let matching: Vec<Vec<&Compiled>> = candidates
        .iter()
        .map(|rules| {
            rules
                .iter()
                .copied()
                .filter(|rule| (2..fixed).all(|slot| rule.admits(slot - 1, key[slot])))
                .collect()
        })
        .collect();
    let leaf = |lists: &[Vec<&Compiled>]| -> u64 {
        let mut right: (u8, usize) = (u8::MAX, usize::MAX);
        for list in lists {
            if let Some(first) = list.first()
                && &*first.outcome == outcome
            {
                right = right.min((first.bucket, shipped_rank(first)));
            }
        }
        let mut flagged = 0u64;
        for (config, list) in lists.iter().enumerate() {
            if config == source {
                continue;
            }
            if let Some(first) = list.first()
                && &*first.outcome != outcome
                && ((first.bucket, ranks[config]) <= right || first.collides != 0)
            {
                flagged |= 1 << config;
            }
        }
        if let Some(own) = lists[source].first() {
            flagged |= own.collides;
        }
        flagged
    };
    match open {
        None => leaf(&matching),
        Some(slot) => continuations(&matching, slot - 1, &leaf),
    }
}

/// [`misanswering`] over the continuations from rule slot `slot` on: every label some configuration's candidate names there, and one label none names (the run edge, which no class holds), each with the candidates of every configuration that admit it, and `leaf` at each continuation every configuration's first match decides.
fn continuations(
    lists: &[Vec<&Compiled>],
    slot: usize,
    leaf: &dyn Fn(&[Vec<&Compiled>]) -> u64,
) -> u64 {
    let settled = |list: &Vec<&Compiled>| {
        list.first()
            .is_none_or(|first| (slot..5).all(|later| !first.constrains(later)))
    };
    if slot >= 5 || lists.iter().all(settled) {
        return leaf(lists);
    }
    let reach = |list: &Vec<&Compiled>| {
        list.iter()
            .position(|rule| (slot..5).all(|later| !rule.constrains(later)))
            .map_or(list.len(), |at| at + 1)
    };
    let lists: Vec<&[&Compiled]> = lists.iter().map(|list| &list[..reach(list)]).collect();
    let mut atoms: Vec<Option<&str>> = lists
        .iter()
        .flat_map(|list| list.iter())
        .filter_map(|rule| rule.slots[slot].as_ref())
        .flatten()
        .map(|member| Some(&**member))
        .collect();
    atoms.sort_unstable();
    atoms.dedup();
    atoms.push(None);
    let mut tried: HashSet<Vec<Vec<usize>>> = HashSet::default();
    let mut flagged = 0u64;
    for atom in atoms {
        let admitting: Vec<Vec<usize>> = lists
            .iter()
            .map(|list| {
                (0..list.len())
                    .filter(|&at| match atom {
                        Some(label) => list[at].admits(slot, label),
                        None => !list[at].constrains(slot),
                    })
                    .collect()
            })
            .collect();
        if !tried.insert(admitting.clone()) {
            continue;
        }
        let narrowed: Vec<Vec<&Compiled>> = admitting
            .iter()
            .zip(&lists)
            .map(|(picked, list)| picked.iter().map(|&at| list[at]).collect())
            .collect();
        flagged |= continuations(&narrowed, slot + 1, leaf);
    }
    flagged
}

/// One left of one input in a source's rows: its label-grain span and the class of lefts whose rows it shares.
struct SourceLeft {
    left: Rc<str>,
    start: usize,
    end: usize,
    class: u32,
}

/// One input of a source's rows: its span and its lefts in key order.
struct SourceInput {
    start: usize,
    end: usize,
    lefts: Vec<SourceLeft>,
}

/// A configuration's own rows indexed for evaluating other configurations' rules: per input, each left's span and a class id shared by the lefts whose rows are the same. Two lefts with the same rows that another configuration's rules admit alike are answered alike, so a source evaluates one left per such pair and repeats what it finds for the rest.
pub struct SourceRows {
    inputs: HashMap<Rc<str>, SourceInput>,
}

impl SourceRows {
    /// Indexes `rows`, a configuration's own label-grain rows in key order, before the product parks. Two lefts share a class when their class-grain rows carry the same right slots and outcomes, read as ids of the product's one label pool. A left's class rows are one contiguous run, since the product is in key order, but its label-grain rows sort by the members its class rows expand to, so the first and the last of them need not come from the run's ends. The lowest and the highest class row they name do, and the run between them decides every row of the left, because what a class row expands to depends on its labels alone.
    pub fn of(rows: &LabelRows<'_>) -> Self {
        let product = rows.product();
        let class_rows = rows.class_rows();
        let mut inputs: HashMap<Rc<str>, SourceInput> = HashMap::default();
        let mut start = 0;
        while start < rows.len() {
            let input_id = rows.base(start).input_glyph;
            let mut end = start + 1;
            while end < rows.len() && rows.base(end).input_glyph == input_id {
                end += 1;
            }
            let mut classes: HashMap<Vec<[u16; 5]>, u32> = HashMap::default();
            let mut lefts: Vec<SourceLeft> = Vec::new();
            let mut at = start;
            while at < end {
                let left_id = rows.base(at).left;
                let mut first = rows.class_row(at) as usize;
                let mut last = first;
                let mut stop = at + 1;
                while stop < end && rows.base(stop).left == left_id {
                    let class_row = rows.class_row(stop) as usize;
                    first = first.min(class_row);
                    last = last.max(class_row);
                    stop += 1;
                }
                let signature: Vec<[u16; 5]> = class_rows[first..=last]
                    .iter()
                    .map(|row| {
                        [
                            row.right1.0,
                            row.right2.0,
                            row.right3.0,
                            row.right4.0,
                            product.outcomes[row.settled.index()].0,
                        ]
                    })
                    .collect();
                let next = classes.len() as u32;
                let class = *classes.entry(signature).or_insert(next);
                lefts.push(SourceLeft {
                    left: Rc::clone(rows.left(at)),
                    start: at,
                    end: stop,
                    class,
                });
                at = stop;
            }
            inputs.insert(
                Rc::clone(rows.input_glyph(start)),
                SourceInput { start, end, lefts },
            );
            start = end;
        }
        Self { inputs }
    }
}

/// One configuration as a source of foreign rows: the spec, the build's spellings, its position among them, its own label-grain rows (`R`, whole or read from its parked product) with their index and row chains (`C`), and every configuration's published rules, its own included, indexed by list position.
pub struct Source<'a, R, C> {
    pub index: &'a SpecIndex,
    pub spellings: &'a Spellings,
    pub config: usize,
    pub rows: R,
    pub indexed: &'a SourceRows,
    pub chains: &'a C,
    pub published: &'a [&'a SharedRules],
}

/// The row of `rows[start..end]` whose key is `key`: the one a binary search of `start..end` over the key order comes to first. The rows that hold the key are found through the rows' own search of the order, and the binary search's probes are then read against that range, so which of several rows that tie on the key is returned does not depend on how the rows are held.
pub(crate) fn find_row<'a>(
    rows: &impl KeyedRows<'a>,
    start: usize,
    end: usize,
    key: [&str; 6],
) -> Option<usize> {
    let first = rows.lower_bound(start, end, &key);
    let after = rows.upper_bound(first, end, &key);
    let mut low = start;
    let mut high = end;
    while low < high {
        let mid = low + (high - low) / 2;
        if mid < first {
            low = mid + 1;
        } else if mid >= after {
            high = mid;
        } else {
            return Some(mid);
        }
    }
    None
}

/// The rows of the source `from` that each other configuration's rules answer wrongly where the shipped order lets that answer fire, and the rows the source's own rule answers where that configuration publishes the rule's key with another outcome, one list per configuration in list order (the source's own empty), each sorted by key. `inputs` limits the evaluation to those canonical inputs, `None` meaning every input.
///
/// The shipped first match on a window is the first match of whichever configuration's own first match ships earliest, since the emitter's sort keeps each table's order among the rules that match one window and the fold keeps a rule at its first occurrence. So a row is sent to a configuration when that configuration's first match on some window of the row gives another outcome and ships ahead of every first match, in any configuration, that gives the row's outcome (`misanswering`). The source's own first match is one of those, so a wrong rule shipped after it never needs a row; this is how a marker-copy rule's head start in the shipped order already protects the windows that name the copy. A row whose outcome no configuration's rule gives, because it settles to the input, is sent to every configuration whose rule matches it. In a `splitting` round, a row is also sent to a configuration whose wrong first match has a key that another configuration, the source or a third, publishes with another outcome, wherever that rule ships: two configurations can each hold the rows of only one of two outcomes under a glyph neither spells, and shorten their rules to one key, and the rows of the other outcome are what makes each rule name the slot that tells the two apart. A row is also sent to every configuration that publishes the key of the source's own first match on it with another outcome, since the emitter ships one rule for that key.
///
/// For each input, each class of lefts that share their rows and that every configuration's backtrack classes admit alike is evaluated once, over its first left's rows, and every left of the class sends the rows found. A row with a boundary in some slot also sends the rows that differ from it only by another boundary there, which the source holds beside it: the receiver's boundary lefts must keep one signature, and a boundary rule and the fallback behind it each need a row to reach them.
pub fn exports<'a, R: KeyedRows<'a>, C: Chains>(
    from: &Source<'_, R, C>,
    inputs: Option<&HashSet<Box<str>>>,
    splitting: bool,
) -> Vec<Vec<ForeignRow>> {
    let Source {
        index,
        spellings,
        config: source,
        rows,
        indexed: source_rows,
        chains,
        published,
    } = from;
    let (index, spellings, source, rows, chains) = (*index, *spellings, *source, *rows, *chains);
    let count = published.len();
    let ranks: Vec<usize> = (0..count).map(|config| spellings.rank(config)).collect();
    let shipped_rank = |rule: &Compiled| {
        published
            .iter()
            .filter(|rules| rules.keys.contains_key(&rule.key))
            .map(|rules| spellings.rank(rules.config))
            .min()
            .unwrap_or(usize::MAX)
    };
    let collides = |of: usize, key: &str| -> u64 {
        let Some(mine) = published[of].keys.get(key) else {
            return 0;
        };
        published
            .iter()
            .enumerate()
            .filter(|(config, rules)| {
                *config != of && rules.keys.get(key).is_some_and(|theirs| theirs != mine)
            })
            .fold(0, |bits, (config, _)| bits | 1 << config)
    };
    let all_inputs: std::collections::BTreeSet<&Box<str>> = published
        .iter()
        .flat_map(|rules| rules.by_input.keys())
        .collect();
    let mut picked: Vec<Vec<usize>> = vec![Vec::new(); count];
    for canonical_input in all_inputs {
        if inputs.is_some_and(|wanted| !wanted.contains(canonical_input)) {
            continue;
        }
        let input = spellings.local(source, canonical_input);
        if input.contains(TAG_SEPARATOR) {
            continue;
        }
        let Some(own) = source_rows.inputs.get(&*input) else {
            continue;
        };
        let mut compiled: Vec<Vec<Compiled>> = published
            .iter()
            .map(|rules| {
                rules
                    .by_input
                    .get(canonical_input)
                    .map(|rules| compile(spellings, source, rules))
                    .unwrap_or_default()
            })
            .collect();
        for (of, rules) in compiled.iter_mut().enumerate() {
            if of != source && !splitting {
                continue;
            }
            for rule in rules {
                rule.collides = collides(of, &rule.key);
            }
        }
        if compiled
            .iter()
            .enumerate()
            .all(|(config, rules)| config == source || rules.is_empty())
        {
            continue;
        }
        let admitted: Vec<HashMap<Box<str>, Vec<u32>>> = compiled
            .iter()
            .map(|rules| {
                let mut by_left: HashMap<Box<str>, Vec<u32>> = HashMap::default();
                for (at, rule) in rules.iter().enumerate() {
                    for member in rule.slots[0].iter().flatten() {
                        by_left.entry(member.clone()).or_default().push(at as u32);
                    }
                }
                by_left
            })
            .collect();
        let mut classes: HashMap<(u32, Vec<Vec<u32>>), usize> = HashMap::default();
        let mut groups: Vec<Vec<usize>> = Vec::new();
        for (at, left) in own.lefts.iter().enumerate() {
            let class = (
                left.class,
                admitted
                    .iter()
                    .map(|by_left| by_left.get(&*left.left).cloned().unwrap_or_default())
                    .collect(),
            );
            let next = groups.len();
            let group = *classes.entry(class).or_insert(next);
            if group == next {
                groups.push(Vec::new());
            }
            groups[group].push(at);
        }
        let mut found: Vec<Vec<usize>> = vec![Vec::new(); count];
        for group in &groups {
            let first = &own.lefts[group[0]];
            let candidates: Vec<Vec<&Compiled>> = compiled
                .iter()
                .map(|rules| {
                    rules
                        .iter()
                        .filter(|rule| rule.admits(0, &first.left))
                        .collect()
                })
                .collect();
            if candidates
                .iter()
                .enumerate()
                .all(|(config, rules)| config == source || rules.is_empty())
            {
                continue;
            }
            for row in first.start..first.end {
                let key = rows.key(row);
                let flagged = misanswering(
                    &candidates,
                    key,
                    rows.outcome(row),
                    source,
                    &ranks,
                    &shipped_rank,
                );
                if flagged == 0 {
                    continue;
                }
                for &other in group {
                    let left = &own.lefts[other];
                    let mut wanted = key;
                    wanted[1] = &left.left;
                    if let Some(at) = find_row(&rows, left.start, left.end, wanted) {
                        for (receiver, held) in found.iter_mut().enumerate() {
                            if flagged & (1 << receiver) != 0 {
                                held.push(at);
                            }
                        }
                    }
                }
            }
        }
        for (receiver, mut queue) in found.into_iter().enumerate() {
            let mut seen: HashSet<usize> = HashSet::default();
            while let Some(row) = queue.pop() {
                if !seen.insert(row) {
                    continue;
                }
                picked[receiver].push(row);
                let key = rows.key(row);
                for slot in 1..=5 {
                    if key[slot] == NA_LABEL || !boundaryish(key[slot]) {
                        continue;
                    }
                    let kin: &[&str] = if slot == 1 {
                        &BOUNDARY_LEFTS
                    } else {
                        &BOUNDARY_RIGHTS
                    };
                    for boundary in kin {
                        let mut wanted = key;
                        wanted[slot] = boundary;
                        if let Some(at) = find_row(&rows, own.start, own.end, wanted) {
                            queue.push(at);
                        }
                    }
                }
            }
        }
    }
    picked
        .into_iter()
        .map(|mut rows_for| {
            rows_for.sort_unstable();
            rows_for.dedup();
            rows_for
                .into_iter()
                .map(|row| {
                    let key = rows.key(row);
                    ForeignRow {
                        key: spellings.canonical_key(source, key),
                        outcome: spellings.canonical_outcome(source, key[0], rows.outcome(row)),
                        source,
                        provenance: rows.provenance(row).to_vec(),
                        joint: rows.joint(row),
                        chain: certificate::fixed_tokens(index, chains, &rows, row)
                            .ok()
                            .flatten(),
                    }
                })
                .collect()
        })
        .collect()
}

/// The rows one configuration has imported from the others, in key order, with their labels interned so the merged views and the rules share them.
#[derive(Default)]
pub struct Imports {
    rows: Vec<ImportedRow>,
    /// The keys of the receiver's own rows that other configurations sent with the same outcome, each with the bits of those configurations ([`ImportedRow::live`]). They are the own rows an open slot of which is read by more configurations than the receiver.
    shared: HashMap<[Rc<str>; 6], u64>,
    pool: LabelTexts,
}

/// The label texts the imported rows share.
#[derive(Default)]
struct LabelTexts(HashSet<Rc<str>>);

impl LabelTexts {
    fn share(&mut self, text: &str) -> Rc<str> {
        if let Some(found) = self.0.get(text) {
            return Rc::clone(found);
        }
        let shared: Rc<str> = Rc::from(text);
        self.0.insert(Rc::clone(&shared));
        shared
    }
}

impl Imports {
    pub fn rows(&self) -> &[ImportedRow] {
        &self.rows
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    /// The imported rows of one input, which the key order keeps contiguous.
    pub fn for_input(&self, input: &str) -> &[ImportedRow] {
        let start = self.rows.partition_point(|row| &*row.key[0] < input);
        let end = start + self.rows[start..].partition_point(|row| &*row.key[0] == input);
        &self.rows[start..end]
    }

    /// Takes in what each source sent `receiver` this round, one batch per source in list order, and returns the inputs that gained a row, sorted. `own` is the receiver's own rows.
    ///
    /// A key two sources send with different outcomes is an error naming both, and so is a key that overlaps one of the receiver's own rows, or a row it imported, with a different outcome (`overlapping` reads `#NA` after a letter as every label the row's configurations can spell): the shipped lookup cannot answer both. A key the receiver already holds with the same outcome adds only the configurations it is live in, so an imported row never repeats an own row's key. A row with a boundary left must arrive for each boundary left the receiver has for that input, so its default block keeps one signature.
    pub fn absorb<'a>(
        &mut self,
        spellings: &Spellings,
        receiver: usize,
        own: &impl KeyedRows<'a>,
        batches: Vec<Vec<ForeignRow>>,
    ) -> Result<Vec<Rc<str>>, String> {
        let tokens = spellings.tokens();
        let mut fresh: BTreeMap<[String; 6], (ForeignRow, u64)> = BTreeMap::new();
        for batch in batches {
            for row in batch {
                let key: [String; 6] = row
                    .key
                    .each_ref()
                    .map(|label| spellings.local(receiver, label).into_owned());
                let outcome = spellings.local(receiver, &row.outcome).into_owned();
                if let Some((held, live)) = fresh.get_mut(&key) {
                    if held.outcome != outcome {
                        return Err(format!(
                            "{}: the window {} settles to {} under {} and to {} under {}; one shipped lookup cannot give both",
                            tokens[receiver],
                            key_repr(key.each_ref().map(String::as_str)),
                            held.outcome,
                            tokens[held.source],
                            outcome,
                            tokens[row.source],
                        ));
                    }
                    *live |= 1 << row.source;
                    continue;
                }
                let live = 1 << row.source;
                fresh.insert(key, (ForeignRow { outcome, ..row }, live));
            }
        }
        let mut accepted: Vec<([String; 6], ForeignRow, u64)> = Vec::new();
        let mut pair_start = 0usize;
        for (key, (row, live)) in fresh {
            let text = key.each_ref().map(String::as_str);
            if accepted
                .get(pair_start)
                .is_some_and(|(held, _, _)| held[..2] != key[..2])
            {
                pair_start = accepted.len();
            }
            let sent = Live {
                key: text,
                configs: live,
            };
            let agrees = |held: Live<'_>, outcome: &str| {
                if *outcome == *row.outcome {
                    return Ok(());
                }
                overlapping(spellings, receiver, sent, held).map_or(Ok(()), |(source, holder)| {
                    Err(conflict(
                        tokens,
                        receiver,
                        (text, &row.outcome, source),
                        (held.key, outcome, holder),
                    ))
                })
            };
            let held_at = self
                .rows
                .binary_search_by(|held| held.key_text().cmp(&text))
                .ok();
            if held_at.is_some_and(|at| {
                let held = &self.rows[at];
                *held.outcome == *row.outcome && held.live | live == held.live
            }) {
                continue;
            }
            let mut covered = false;
            for at in overlapping_rows(own, text) {
                let held = own.key(at);
                let others = if self.shared.is_empty() {
                    0
                } else {
                    self.shared
                        .get(&held.map(Rc::from))
                        .copied()
                        .unwrap_or_default()
                };
                let configs = 1 << receiver | others;
                agrees(Live { key: held, configs }, own.outcome(at))?;
                covered |= held == text;
            }
            let first = self
                .rows
                .partition_point(|held| held.key_text()[..2] < text[..2]);
            for held in self.rows[first..]
                .iter()
                .take_while(|held| held.key_text()[..2] == text[..2])
            {
                let configs = held.live;
                let key = held.key_text();
                agrees(Live { key, configs }, &held.outcome)?;
            }
            for (other, other_row, configs) in &accepted[pair_start..] {
                let key = other.each_ref().map(String::as_str);
                let configs = *configs;
                agrees(Live { key, configs }, &other_row.outcome)?;
            }
            if covered {
                *self
                    .shared
                    .entry(text.map(|label| self.pool.share(label)))
                    .or_default() |= live;
            } else if let Some(at) = held_at {
                self.rows[at].live |= live;
            } else {
                accepted.push((key, row, live));
            }
        }
        check_boundary_lefts(tokens, receiver, own, &accepted)?;
        let mut changed: Vec<Rc<str>> = Vec::new();
        for (key, row, live) in accepted {
            let key: [Rc<str>; 6] = key.each_ref().map(|label| self.pool.share(label));
            if changed.last() != Some(&key[0]) {
                changed.push(Rc::clone(&key[0]));
            }
            let outcome = self.pool.share(&row.outcome);
            let mut provenance = row.provenance;
            provenance.push(format!("window live in {}", tokens[row.source]));
            self.rows.push(ImportedRow {
                key,
                outcome,
                source: row.source,
                live,
                provenance,
                joint: row.joint,
                chain: row.chain,
            });
        }
        self.rows
            .sort_by(|left, right| left.key_text().cmp(&right.key_text()));
        changed.sort();
        changed.dedup();
        Ok(changed)
    }
}

/// The own rows that agree with `key` on every slot both carry, among which [`overlapping`] picks: those that carry every slot `key` carries up to its open slot, which are contiguous in key order, and those that stop at an earlier slot after agreeing with `key` up to it, at most one per slot. Each is a search of the key order, so a row with a large left costs no scan of its rows.
fn overlapping_rows<'a>(rows: &impl KeyedRows<'a>, key: [&str; 6]) -> Vec<usize> {
    let open = open_slot(&key).unwrap_or(6);
    let mut found: Vec<usize> = Vec::new();
    for stop in 3..open {
        if boundaryish(key[stop - 1]) {
            break;
        }
        let mut shallow = key;
        for slot in &mut shallow[stop..] {
            *slot = NA_LABEL;
        }
        if let Some(at) = find_row(rows, 0, rows.len(), shallow) {
            found.push(at);
        }
    }
    let prefix = &key[..open];
    let start = rows.lower_bound(0, rows.len(), prefix);
    let end = rows.upper_bound(0, rows.len(), prefix);
    found.extend(start..end);
    found
}

/// The half-open range of `rows` whose input is `input` and whose left is `left`.
fn pair_span<'a>(rows: &impl KeyedRows<'a>, input: &str, left: &str) -> (usize, usize) {
    (
        rows.lower_bound(0, rows.len(), &[input, left]),
        rows.upper_bound(0, rows.len(), &[input, left]),
    )
}

/// The error for a received row that overlaps a held row with a different outcome, each given as its key, its outcome and the configuration it is live in.
fn conflict(
    tokens: &[String],
    receiver: usize,
    (key, outcome, source): ([&str; 6], &str, usize),
    (held, held_outcome, holder): ([&str; 6], &str, usize),
) -> String {
    format!(
        "{}: the window {} settles to {} under {}, but {} settles to {} under {}, and the two overlap; one shipped lookup cannot give both",
        tokens[receiver],
        key_repr(key),
        outcome,
        tokens[source],
        key_repr(held),
        held_outcome,
        tokens[holder],
    )
}

/// Checks that every accepted row with a boundary left arrived for exactly the boundary lefts `own` has for its input.
fn check_boundary_lefts<'a>(
    tokens: &[String],
    receiver: usize,
    own: &impl KeyedRows<'a>,
    accepted: &[([String; 6], ForeignRow, u64)],
) -> Result<(), String> {
    let mut arrived: BTreeMap<[&str; 5], Vec<&str>> = BTreeMap::new();
    for (key, _row, _live) in accepted {
        if boundaryish(&key[1]) {
            arrived
                .entry([&key[0], &key[2], &key[3], &key[4], &key[5]])
                .or_default()
                .push(&key[1]);
        }
    }
    let mut held: HashMap<&str, Vec<&str>> = HashMap::default();
    for (rest, lefts) in &mut arrived {
        let input = rest[0];
        let wanted = held.entry(input).or_insert_with(|| {
            let mut found: Vec<&str> = BOUNDARY_LEFTS
                .iter()
                .copied()
                .filter(|left| {
                    let (start, end) = pair_span(own, input, left);
                    start < end
                })
                .collect();
            found.sort_unstable();
            found
        });
        lefts.sort_unstable();
        if lefts != wanted {
            return Err(format!(
                "{}: {} has the boundary lefts {:?} here, but the windows another configuration keeps live after {} arrive for {:?}",
                tokens[receiver], input, wanted, rest[1], lefts
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fold::expand;
    use crate::stream::{FixpointProduct, LabelPool, TransitionRow};
    use crate::types::{NotesId, SettledId};

    /// `default`, `ss03`, `ss04` and `ss05`, over a marker rune `qsMay` that `ss03` and `ss05` rename, each to a glyph of its own.
    fn may_under_two_sets() -> Spellings {
        let states = ["", "ss03", "", "ss05"];
        Spellings {
            tokens: ["default", "ss03", "ss04", "ss05"]
                .map(str::to_owned)
                .to_vec(),
            states: states
                .map(|state| HashMap::from_iter([("qsMay".to_owned(), state.to_owned())]))
                .to_vec(),
            ranks: (0..4).collect(),
        }
    }

    #[test]
    fn keys_overlap_through_an_open_slot_and_not_past_a_difference() {
        let spellings = may_under_two_sets();
        let meet = |one, other| {
            let live = |key, config: usize| Live {
                key,
                configs: 1 << config,
            };
            overlapping(&spellings, 1, live(one, 1), live(other, 0)).is_some()
        };
        let shallow = ["I", "L", "a", "b", "#NA", "#NA"];
        assert!(meet(shallow, ["I", "L", "a", "b", "c", "#NA"]));
        assert!(meet(["I", "L", "a", "b", "c", "#NA"], shallow));
        assert!(!meet(shallow, ["I", "L", "a", "c", "#NA", "#NA"]));
        assert!(!meet(shallow, ["I", "L", "a", "#EDGE", "#NA", "#NA"]));
        assert!(meet(
            ["I", "L", "#EDGE", "#NA", "#NA", "#NA"],
            ["I", "L", "#EDGE", "#NA", "#NA", "#NA"]
        ));
    }

    /// An open slot meets a marker rune's glyph only where a configuration the open row is live in gives the rune that glyph, at whichever slot past the open one the glyph stands. The keys are in `ss03`'s labels, in which `qsMay` is `ss03`'s own glyph and `qsMay@` the one `default` and `ss04` share.
    #[test]
    fn an_open_slot_meets_no_glyph_its_configurations_never_spell() {
        let spellings = may_under_two_sets();
        let open = ["I", "L", "a", "#NA", "#NA", "#NA"];
        let meet = |configs: &[usize], key, other: usize| {
            let configs = configs.iter().fold(0, |bits, config| bits | 1 << config);
            let open = Live { key: open, configs };
            let carried = Live {
                key,
                configs: 1 << other,
            };
            let found = overlapping(&spellings, 1, open, carried);
            assert_eq!(
                overlapping(&spellings, 1, carried, open),
                found.map(|(one, other)| (other, one))
            );
            found
        };
        let bare = ["I", "L", "a", "b", "qsMay@", "#NA"];
        assert_eq!(meet(&[1], bare, 0), None);
        assert_eq!(meet(&[2], bare, 0), Some((2, 0)));
        assert_eq!(meet(&[1, 2, 3], bare, 0), Some((2, 0)));
        assert_eq!(meet(&[1, 3], bare, 0), None);
        let own = ["I", "L", "a", "qsMay", "space", "#NA"];
        assert_eq!(meet(&[0, 2], own, 1), None);
        assert_eq!(meet(&[1], own, 1), Some((1, 1)));
        let locked = ["I", "L", "a", "qsMay.noentry@ss05", "#EDGE", "#NA"];
        assert_eq!(meet(&[0, 1, 2], locked, 3), None);
        assert_eq!(meet(&[3], locked, 3), Some((3, 3)));
        assert_eq!(meet(&[1], ["I", "L", "a", "b", "c", "d"], 0), Some((1, 0)));
    }

    /// A receiver reads the open slot of a row by every configuration that sent the row, in this round or an earlier one, and not only by the first: `ss05` and `ss04` send `ss03` one open row, and `default` a row with another outcome that carries the bare `qsMay`, which `ss04` spells and `ss05` does not. The row can also be the receiver's own.
    #[test]
    fn a_row_is_read_by_every_configuration_that_sent_it() {
        let spellings = may_under_two_sets();
        let sent = |source: usize, key: [&str; 6], outcome: &str| ForeignRow {
            key: key.map(str::to_owned),
            outcome: outcome.to_owned(),
            source,
            provenance: Vec::new(),
            joint: false,
            chain: None,
        };
        let open = ["qsIt", "L", "a", "b", "#NA", "#NA"];
        let bare = ["qsIt", "L", "a", "b", "qsMay@", "#NA"];
        let absorbed = |own: &[[&str; 6]], rounds: Vec<Vec<ForeignRow>>| {
            let mut labels = LabelPool::default();
            let outcomes = vec![labels.intern("Y")];
            let transitions = own
                .iter()
                .map(|key| {
                    let [input_glyph, left, right1, right2, right3, right4] =
                        key.map(|text| labels.intern(text));
                    TransitionRow {
                        input_glyph,
                        left,
                        right1,
                        right2,
                        right3,
                        right4,
                        settled: SettledId::at(0),
                        left_settled: None,
                        provenance: NotesId::at(0),
                        prospect: 0,
                        joint: false,
                    }
                })
                .collect();
            let mut product = FixpointProduct {
                config: "ss03".to_owned(),
                transitions,
                labels,
                outcomes,
                deep_classes: Vec::new(),
                cited_provenance: Vec::new(),
                cells: Vec::new(),
                settled_records: Vec::new(),
                notes: vec![Vec::new()],
                passed_over: Vec::new(),
            };
            let fold = expand(&mut product);
            let rows = LabelRows::new(&product, &fold);
            let mut imports = Imports::default();
            for round in rounds {
                imports.absorb(&spellings, 1, &rows, vec![round])?;
            }
            Ok::<usize, String>(imports.rows().len())
        };
        for own in [&[][..], &[open][..]] {
            let kept = usize::from(own.is_empty());
            let apart = vec![vec![sent(3, open, "Y")], vec![sent(0, bare, "X")]];
            assert_eq!(absorbed(own, apart), Ok(1 + kept));
            for together in [
                vec![vec![
                    sent(3, open, "Y"),
                    sent(2, open, "Y"),
                    sent(0, bare, "X"),
                ]],
                vec![
                    vec![sent(3, open, "Y")],
                    vec![sent(2, open, "Y")],
                    vec![sent(0, bare, "X")],
                ],
                vec![
                    vec![sent(3, open, "Y"), sent(0, bare, "X")],
                    vec![sent(2, open, "Y")],
                ],
            ] {
                let error = absorbed(own, together).expect_err("ss04 and default share the window");
                assert!(
                    error.contains("under ss04") && error.contains("under default"),
                    "{error}"
                );
            }
        }
    }

    /// Checks that two lefts whose rows differ only in the class row of the deep class `apart` are two classes of the source rows. The product holds one row per left and class, at the third right slot, and `classes` gives each class's token and members.
    fn lefts_apart_only_at(apart: &str, classes: [(&str, &[&str]); 2]) {
        let mut labels = LabelPool::default();
        let outcomes = ["shared", "one", "other"].map(|text| labels.intern(text));
        let mut transitions = Vec::new();
        for (left, settled) in [("qsMay.x", 1), ("qsTea.x", 2)] {
            for (class, _) in classes {
                let [input_glyph, left, right1, right2, right3, right4] =
                    ["qsIt", left, "qsMay", "qsTea", class, NA_LABEL]
                        .map(|text| labels.intern(text));
                transitions.push(TransitionRow {
                    input_glyph,
                    left,
                    right1,
                    right2,
                    right3,
                    right4,
                    settled: SettledId::at(if class == apart { settled } else { 0 }),
                    left_settled: None,
                    provenance: NotesId::at(0),
                    prospect: 0,
                    joint: false,
                });
            }
        }
        let mut product = FixpointProduct {
            config: "default".to_owned(),
            transitions,
            labels,
            outcomes: outcomes.into(),
            deep_classes: classes
                .iter()
                .map(|(class, members)| {
                    let members = members.iter().map(|&member| member.to_owned()).collect();
                    ((*class).to_owned(), members)
                })
                .collect(),
            cited_provenance: Vec::new(),
            cells: Vec::new(),
            settled_records: Vec::new(),
            notes: vec![Vec::new()],
            passed_over: Vec::new(),
        };
        let fold = expand(&mut product);
        let sources = SourceRows::of(&LabelRows::new(&product, &fold));
        let lefts = &sources.inputs["qsIt"].lefts;
        assert_eq!(lefts.len(), 2);
        assert_ne!(lefts[0].class, lefts[1].class);
    }

    #[test]
    fn a_left_s_class_reads_a_class_row_whose_member_sorts_between_another_s() {
        lefts_apart_only_at("#Cb", [("#Ca", &["qsIt", "qsTea"]), ("#Cb", &["qsMay"])]);
    }

    #[test]
    fn a_left_s_class_reads_class_rows_whose_members_sort_the_other_way_round() {
        lefts_apart_only_at("#Ca", [("#Ca", &["qsTea"]), ("#Cb", &["qsMay"])]);
    }

    fn rule(slots: [Option<&[&str]>; 5], outcome: &str, bucket: u8) -> Compiled {
        Compiled {
            slots: slots.map(|slot| {
                slot.map(|members| {
                    let mut held: Vec<Box<str>> = members.iter().map(|m| Box::from(*m)).collect();
                    held.sort();
                    held
                })
            }),
            outcome: Box::from(outcome),
            bucket,
            key: Box::from(""),
            collides: 0,
        }
    }

    /// A row whose third slot is open meets every continuation: a configuration whose rule constraining that slot fires first for some label there with another outcome, ahead of every right answer, is flagged, and one whose every continuation gets the row's outcome, or whose wrong rule ships after a right one, is not. A carried slot is read as it stands.
    #[test]
    fn an_open_slot_reads_every_continuation_against_the_shipped_order() {
        let ranks = [0, 1, 2];
        let own_rank =
            |rule: &Compiled| -> usize { rule.key.parse().expect("the test keys a rank") };
        let ranked =
            |slots: [Option<&[&str]>; 5], outcome: &str, bucket: u8, rank: &str| Compiled {
                key: Box::from(rank),
                ..rule(slots, outcome, bucket)
            };
        let source = vec![ranked([None, Some(&["a"]), None, None, None], "Y", 3, "0")];
        let deep = ranked(
            [None, Some(&["a"]), Some(&["b"]), Some(&["z"]), None],
            "Z",
            3,
            "1",
        );
        let fallback = ranked([None, Some(&["a"]), None, None, None], "Y", 3, "1");
        let late = ranked([None, Some(&["a"]), None, None, None], "W", 7, "2");
        let row = ["I", "L", "a", "b", "#NA", "#NA"];
        fn lists<'r>(
            source: &'r [Compiled],
            one: Vec<&'r Compiled>,
            two: Vec<&'r Compiled>,
        ) -> Vec<Vec<&'r Compiled>> {
            vec![source.iter().collect(), one, two]
        }
        assert_eq!(
            misanswering(
                &lists(&source, vec![&deep, &fallback], vec![]),
                row,
                "Y",
                0,
                &ranks,
                &own_rank
            ),
            0,
            "configuration 1 ranks after the source's right rule in the same bucket"
        );
        let early = ranked(
            [None, Some(&["a"]), Some(&["b"]), Some(&["z"]), None],
            "Z",
            2,
            "1",
        );
        assert_eq!(
            misanswering(
                &lists(&source, vec![&early, &fallback], vec![&late]),
                row,
                "Y",
                0,
                &ranks,
                &own_rank
            ),
            0b10,
            "an earlier bucket ships first; a later one does not"
        );
        assert_eq!(
            misanswering(
                &lists(&source, vec![&early, &fallback], vec![]),
                ["I", "L", "a", "b", "q", "#NA"],
                "Y",
                0,
                &ranks,
                &own_rank
            ),
            0,
            "a carried slot is read as it stands"
        );
        assert_eq!(
            misanswering(
                &[vec![], vec![&late], vec![]],
                row,
                "I",
                0,
                &ranks,
                &own_rank
            ),
            0b10,
            "with no rule giving the outcome, any wrong rule fires"
        );
    }

    /// The emitter keeps one rule per key, so a configuration that publishes the key of the source's own first match with another outcome needs the row even though its rule ships after the source's: the source's rule carries a bit for that configuration, and its row goes there.
    #[test]
    fn a_source_rule_whose_key_another_configuration_ships_otherwise_sends_its_row() {
        let ranks = [0, 1];
        let shipped_rank = |_: &Compiled| -> usize { 0 };
        let slots: [Option<&[&str]>; 5] = [None, Some(&["a"]), None, None, None];
        let row = ["I", "L", "a", "c", "#NA", "#NA"];
        let theirs = rule(slots, "W", 3);
        for (collides, flagged) in [(0b10, 0b10), (0, 0)] {
            let own = Compiled {
                collides,
                ..rule(slots, "Y", 3)
            };
            assert_eq!(
                misanswering(
                    &[vec![&own], vec![&theirs]],
                    row,
                    "Y",
                    0,
                    &ranks,
                    &shipped_rank
                ),
                flagged,
                "configuration 1's rule ships after the source's, so only the collision sends the row"
            );
        }
    }

    /// Two configurations can publish one key with two outcomes from rows a third sent them. The third's rows go to each of the two whose rule answers them wrongly, though its rule ships after the right one, so that each folds the key apart.
    #[test]
    fn a_wrong_rule_whose_key_a_third_configuration_ships_otherwise_gets_the_row() {
        let ranks = [0, 1, 2];
        let shipped_rank = |_: &Compiled| -> usize { 0 };
        let row = ["I", "L", "a", "b", "#NA", "#NA"];
        let own = rule([None, Some(&["a"]), Some(&["b"]), None, None], "Y", 3);
        let slots: [Option<&[&str]>; 5] = [None, Some(&["a"]), None, None, None];
        let right = rule(slots, "Y", 3);
        for (collides, flagged) in [(0b100, 0b10), (0, 0)] {
            let wrong = Compiled {
                collides,
                ..rule(slots, "W", 3)
            };
            let candidates = [vec![&own], vec![&wrong], vec![&right]];
            assert_eq!(
                misanswering(&candidates, row, "Y", 0, &ranks, &shipped_rank),
                flagged
            );
        }
    }

    /// The emitter's sort key in buckets: a backtrack ahead of none, and a marker copy or `uni200C` in the lookahead ahead of the rest. A `uni200C` in the backtrack moves nothing. A tag without features is the bare rune, which is not a marker copy.
    #[test]
    fn a_rule_s_bucket_is_the_emitter_s_sort_key() {
        let of = |slots: [Option<&[&str]>; 5]| bucket(slots);
        let zwnj: &[&str] = &["uni200C"];
        let left: &[&str] = &["qsTea.full"];
        let copy: &[&str] = &["qsTea@ss03", "qsAt"];
        let bare: &[&str] = &["qsTea@", "qsAt"];
        let boundary: &[&str] = &["uni200C", "space", "periodcentered"];
        assert_eq!(of([Some(left), Some(copy), None, None, None]), 0);
        assert_eq!(of([Some(left), Some(boundary), None, None, None]), 0);
        assert_eq!(of([Some(left), Some(bare), None, None, None]), 1);
        assert_eq!(of([Some(zwnj), Some(bare), None, None, None]), 1);
        assert_eq!(of([None, None, Some(copy), None, None]), 2);
        assert_eq!(of([None, Some(bare), None, None, None]), 3);
    }

    /// A set no unlock row names marks the owner of a record gated on it, while a record gated on a set an unlock row names marks nothing: `qsMay` unlocks under `ss03`, `qsTea` owns a refuse gated on `ss03`, and `qsPea` owns a refuse gated on the policy-only `ss08`.
    #[test]
    fn a_policy_only_set_marks_the_owners_of_its_gated_records() {
        use crate::index::fixtures::*;
        let gated = |rune_name: &str, feature: &str| {
            let quoted = quote(feature);
            rune(
                rune_name,
                &[
                    ("stances", &map(&[("solo", &stance("solo", &[]))])),
                    (
                        "policy",
                        &policy(&[(
                            "refuse",
                            &seq(&[&record(&[
                                ("kind", "\"refuse\""),
                                ("when", &when(&[("feature", &quoted)])),
                            ])]),
                        )]),
                    ),
                ],
            )
        };
        let may_alt = stance(
            "alt",
            &[(
                "surface",
                &surface(&[(
                    "unlocks",
                    &seq(&[
                        r#"{"feature":"ss03","entry":"x-height","exit":null,"pairing":null,"when":null,"why":null,"provenance":null}"#,
                    ]),
                )]),
            )],
        );
        let runes = map(&[
            ("qsPea", &gated("qsPea", "ss08")),
            ("qsTea", &gated("qsTea", "ss03")),
            (
                "qsMay",
                &rune("qsMay", &[("stances", &map(&[("alt", &may_alt)]))]),
            ),
        ]);
        let index = index_of(&dump(&runes, &four_family_registry()));
        let ss03 = [sym(&index, "ss03")];
        let ss08 = [sym(&index, "ss08")];
        let spellings = Spellings::new(
            &index,
            [
                ("default", &[][..]),
                ("ss03", &ss03[..]),
                ("ss08", &ss08[..]),
            ],
        );
        assert_eq!(spellings.canonical(2, "qsPea"), "qsPea@ss08");
        assert_eq!(spellings.canonical(0, "qsPea.noentry"), "qsPea.noentry@");
        assert_eq!(spellings.canonical(1, "qsMay"), "qsMay@ss03");
        assert_eq!(spellings.canonical(2, "qsMay"), "qsMay@");
        assert_eq!(spellings.canonical(1, "qsTea"), "qsTea");
    }

    /// A `default` and an `ss03` configuration where `ss03` unlocks `qsTea`, so `qsTea` is a marker rune the two spell differently.
    fn tea_spellings() -> Spellings {
        let states: Vec<HashMap<String, String>> = ["", "ss03"]
            .iter()
            .map(|state| {
                [("qsTea".to_owned(), (*state).to_owned())]
                    .into_iter()
                    .collect()
            })
            .collect();
        Spellings {
            tokens: ["default", "ss03"].map(str::to_owned).to_vec(),
            states,
            ranks: fold_ranks(&[vec![], vec!["ss03"]]),
        }
    }

    /// A `qsPea` rule over the one left `left` and no lookahead.
    fn pea_after(left: &str, outcome: &str) -> Rule {
        Rule {
            input_glyph: Rc::from("qsPea"),
            backtrack: Some(vec![Rc::from(left)]),
            look1: None,
            look2: None,
            look3: None,
            look4: None,
            outcome: Rc::from(outcome),
            provenance: Vec::new(),
            joint: false,
        }
    }

    /// A row that settles to its own raw input leaves a marker rune's raw label as the next window's left, and the emitter renames it per configuration in the backtrack as in the lookahead. So the left is canonical like every other slot, and two configurations' rules over that raw left are two shipped rules, never one; a settled left reads the same under both.
    #[test]
    fn a_raw_left_is_spelled_per_configuration() {
        let spellings = tea_spellings();
        let key = ["qsPea", "qsTea", "qsAt", "#NA", "#NA", "#NA"];
        assert_eq!(spellings.canonical_key(0, key)[1], "qsTea@");
        assert_eq!(spellings.canonical_key(1, key)[1], "qsTea@ss03");
        let after = |left: &str| pea_after(left, "qsPea.half");
        let raw = [after("qsTea")];
        let default = SharedRules::of(&spellings, 0, &raw);
        let ss03 = SharedRules::of(&spellings, 1, &raw);
        assert!(!default.keys.keys().any(|key| ss03.keys.contains_key(key)));
        let settled = [after("qsTea.full")];
        assert_eq!(
            SharedRules::of(&spellings, 0, &settled).keys,
            SharedRules::of(&spellings, 1, &settled).keys
        );
    }

    /// Two configurations that publish one key with two outcomes would make the emitter fold two rules into one, so the check refuses it from either side and names the key, both configurations and both outcomes; one key with one outcome passes.
    #[test]
    fn a_key_two_configurations_publish_with_two_outcomes_is_refused() {
        let spellings = tea_spellings();
        let default = SharedRules::of(&spellings, 0, &[pea_after("qsTea.full", "qsPea.x")]);
        let ss03 = SharedRules::of(&spellings, 1, &[pea_after("qsTea.full", "qsPea.y")]);
        for config in 0..2 {
            let error = one_outcome_per_key(&spellings, config, &[&default, &ss03])
                .expect_err("one key, two outcomes");
            for named in [
                "default",
                "ss03",
                "(qsPea, qsTea.full, -, -, -, -)",
                "qsPea.x",
                "qsPea.y",
            ] {
                assert!(error.contains(named), "{error} names {named}");
            }
        }
        let same = SharedRules::of(&spellings, 1, &[pea_after("qsTea.full", "qsPea.x")]);
        for config in 0..2 {
            assert_eq!(
                one_outcome_per_key(&spellings, config, &[&default, &same]),
                Ok(())
            );
        }
    }

    /// The marker partition: a rune unlocked by ss03 only, one by ss05 only, and one by both, under default, ss03, ss05 and ss03+ss05. A configuration writes its own copy as the raw label and another's as a tag naming that configuration's features, and a translation through the canonical form round-trips.
    #[test]
    fn the_marker_partition_spells_each_configuration_s_copy() {
        let mut states: Vec<HashMap<String, String>> = Vec::new();
        for features in [vec![], vec!["ss03"], vec!["ss05"], vec!["ss03", "ss05"]] {
            let state: HashMap<String, String> = [
                ("qsMay", vec!["ss03"]),
                ("qsIt", vec!["ss05"]),
                ("qsTea", vec!["ss03", "ss05"]),
            ]
            .into_iter()
            .map(|(rune, unlocked)| {
                let on: Vec<&str> = unlocked
                    .into_iter()
                    .filter(|feature| features.contains(feature))
                    .collect();
                (rune.to_owned(), on.join("_"))
            })
            .collect();
            states.push(state);
        }
        let spellings = Spellings {
            tokens: ["default", "ss03", "ss05", "ss03+ss05"]
                .map(str::to_owned)
                .to_vec(),
            states,
            ranks: fold_ranks(&[vec![], vec!["ss03"], vec!["ss05"], vec!["ss03", "ss05"]]),
        };
        assert_eq!(
            (0..4)
                .map(|config| spellings.rank(config))
                .collect::<Vec<_>>(),
            [0, 1, 3, 2],
            "the emitter folds ss03+ss05 before ss05"
        );
        assert_eq!(
            spellings.fold_order(),
            ["default", "ss03", "ss03+ss05", "ss05"]
        );
        assert_eq!(spellings.canonical(0, "qsTea"), "qsTea@");
        assert_eq!(spellings.canonical(3, "qsTea"), "qsTea@ss03_ss05");
        assert_eq!(
            spellings.canonical(1, "qsTea.noentry"),
            "qsTea.noentry@ss03"
        );
        assert_eq!(spellings.canonical(1, "qsPea"), "qsPea");
        assert_eq!(
            spellings.canonical(1, "qsTea.full.en-y0"),
            "qsTea.full.en-y0"
        );
        assert_eq!(
            spellings.translate(0, 2, "qsMay"),
            "qsMay",
            "ss05 sets nothing for qsMay"
        );
        assert_eq!(spellings.translate(0, 1, "qsMay"), "qsMay@");
        assert_eq!(spellings.translate(1, 3, "qsMay"), "qsMay", "both set ss03");
        assert_eq!(spellings.translate(2, 0, "qsIt"), "qsIt@ss05");
        assert_eq!(spellings.translate(0, 3, "qsTea.noentry"), "qsTea.noentry@");
        assert_eq!(spellings.translate(3, 0, "qsTea"), "qsTea@ss03_ss05");
        assert_eq!(
            spellings.translate(0, 3, &spellings.translate(3, 0, "qsTea")),
            "qsTea",
            "a tag goes home as the raw label"
        );
    }
}
