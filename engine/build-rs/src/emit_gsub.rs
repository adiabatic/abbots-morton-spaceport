//! GSUB emission: the feature text, its structured plan for read-back, the behavior classes, the shipped settlement order and each configuration's label context for the kernel's `replay-emitted`. The settlement tables become positive rules whose backtrack matches settled glyphs, since GSUB backtrack sees the glyphs substituted earlier in the pass, and whose lookahead matches raw ones.
//!
//! **The stages.** Lookups are defined in the order they must apply, because definition order fixes their LookupList indices, and both HarfBuzz and CoreText apply lookups from different features in index order.
//!
//! 1. The ss10 input substitution: single substitutions from each letter's raw cmap glyph to its anchor-free `.ss10` copy. It comes first so that under ss10 it runs before formation. The copies appear in no formation sequence, marker line, ZWNJ lock class or settlement input, so under ss10 no ligature forms, nothing settles, and each letter keeps its own cluster.
//! 2. Formation: a type-4 lookup over the registry's ligature sequences. A ligature that the late-formation guard (`engine/kernel-rs/src/guard.rs`) ever blocks moves into its own chaining-context lookup, `qs_formation_guarded`, which runs first. Its generated `ignore sub` rows implement the guard over the two raw lookahead slots. ZWNJ-explicit forming rows come before them, because HarfBuzz skips a ZWNJ in contextual matching and a guard class could otherwise match across one. The verdicts do not depend on the configuration, so formation can run before the marker substitutions.
//! 3. The stylistic-set marker substitutions (unlock sets and policy-only sets): unconditional, one lookup per set, after formation so that turning on a set cannot undo a ligature. Composite markers represent several sets on at once.
//! 4. The ZWNJ lock: `sub uni200C @qs_lock_input' by @qs_lock_output`. The input class holds every rune, ligature runes included, and every marker copy ([`lock_inputs`]), and the output class each one's `.noentry` copy ([`locked`]), so no rune follows a ZWNJ raw. A rune with an entry on some stance settles from its lock output to `.locked` cells, which have no entry anchor; a rune with none settles from it to its ordinary cells.
//! 5. The settlement rows' outcome lookups, registered in no feature and referenced by name from those rows. Each is a single substitution, and lookup k holds each input glyph's k-th distinct outcome, for the input glyphs whose rows name that many, so there are as many as the most outcomes any input glyph has ([`outcome_lookups`]). A row names its lookup because feaLib resolves `lookup NAME` through a dict, while an inline `by` makes it rescan every rule since the last `subtable;` for a compatible inner lookup, which is quadratic in the rows per family.
//! 6. One settlement lookup, `qs_settle`, of chained-context rows of the form `sub <backtrack> X' lookup NAME <lookahead>;`, with a `subtable;` break between input families and positive rules only. It is marked `useExtension` so that its per-rule format-3 subtables sit behind 32-bit Extension offsets. Without it, the depth-4 rules push the uint16 subtable-offset headroom below read-back's floor (`SUBTABLE_OFFSET_HEADROOM_FLOOR` in engine/build-rs/src/readback.rs).
//! 7. The namer-dot `calt`, after settlement: the dot is lowered before a Short letter, except before a ZWNJ and after a mid-word glyph. Its follower class includes the ss10 copies of the Short letters, so the dot still lowers under ss10. The mid-word glyphs (the Latin letters and digits the glyph files hold, `midword_glyphs` in engine/build-rs/src/junior.rs) are the exception: after one, a `·` is a mid-word middot, as in Catalan `l·l`, and keeps its height. A ZWNJ between the two ends the word, and the dot after it lowers. HarfBuzz reads the mid-word row's backtrack through a ZWNJ, so a lowering row that names the ZWNJ comes ahead of the mid-word row. A font without Latin glyphs has neither row. [`namer_dot_lookup`] writes the lookup and its classes, which Junior's namer dot repeats under names without the `qs_` prefix (engine/build-rs/src/junior.rs).
//! 8. One single-substitution lookup per cosmetic set, `qs_<set>_cosmetic`, registered under that set alone: each unjoined cell glyph a `cosmetic:` record redraws to its cosmetic copy, which the glyph chain mints (`engine/build-rs/src/mint.rs`). It comes last, so every settlement row and the namer dot have read the cell glyph before it is redrawn, and the set changes no join.
//!
//! **The fold**, for a font whose rules are the configurations' tables' and not the one table's below. Every configuration's rules are folded into one list, the configurations visited in the order of their feature lists (`default` first, then `ss03`, `ss03+ss05`, `ss04`, …, compared as lists of names). Before a configuration's rules are read, a crate-built table's model of the shipped order is checked: one bucket for each rule when the head lists buckets, and its `fold_order` naming the configurations folded here in the order they are visited. Then each rule's marker tags are checked against the spec's marker features ([`check_tag`]), its raw labels are renamed to the configuration's marker copies and its tags spelled as the copies they name ([`Renamer`]), its bucket is checked against the sort key it ships under, and it is folded: a rule whose input and five slots equal an earlier row's adds its configuration and index to that row's sources, and one whose outcome differs is a fold conflict. Each table rule is the source of exactly one row.
//!
//! **The one table**, which Senior's rules are. In place of the configurations' tables the caller hands the emission the table [`EVERY_SET`] ([`Rules::EverySet`]), whose alphabet has a letter for each state of the letters the stylistic sets change. Its raw labels name their sets (`qsTea@ss03_ss05`), and each is spelled as the marker copy that state has in the font ([`Markers::every_set_renames`]); a label that names sets no copy stands for is refused ([`check_states`]). It must carry the model of the shipped order a configuration's table may leave out, a `fold_order` of its own name alone and one bucket for each rule, which is checked in the same way. Everything after the fold is the same for both forms.
//!
//! **The shipped order.** Each input's rows, in fold order, sorted stably by `(no backtrack, no marker copy or ZWNJ in a lookahead slot)`; the inputs' lists are grouped by family (the input's name up to its first dot) in the order each family first appears.
//!
//! **The feature text**, in order: the class definitions in the order rows first name them, the ZWNJ lock classes, the ss10 input substitution, the guarded and plain formation lookups, one marker lookup per stylistic set, the ZWNJ lock, the settlement outcome lookups, the settlement lookup with a `subtable;` between families, the namer dot, the cosmetic lookups, then the features. A class of one member is that member, and a class is named once for its sorted members, its name its first row's hint, suffixed `_1`, `_2`, … past a name already defined.
//!
//! **The checks** after the text, in this order, each a [`Failure::Emit`] with its message: no locked copy or lock output in a lookahead class and no glyph outside the planned set, no `ignore sub` line but the ones this module writes, no rule that HarfBuzz could match across a ZWNJ ([`assert_invariants`]), and no rule that sets a lookahead slot past a free one ([`assert_no_lookahead_gap`]). Two checks come ahead of the text, right after the formation lines ([`check_formation_order`]): no guarded ligature starts inside a plain one's sequence, or inside a guarded one where that one's guard blocks it, and no ligature's sequence takes a ligature. Before them [`formation`] refuses a guarded sequence that begins another ligature's ([`shares_a_longer_ligature`]).
//!
//! **The late-formation guard.** Its verdicts are [`GuardState`]'s, quantified over every subset of the capability features, which is what `guard-sweep` prints and `kernel_exec.guard_sweep` reads. The emission asks only the verdicts formation reads ([`formation`]): for each ligature rune in the spec's order, each rune with no sequence (a letter) at the first raw slot in name order, against each letter and then the run edge, a space, a ZWNJ and the namer dot at the second, each verdict once. A verdict the guard cannot give is a [`Failure::Run`] with the engine's message, so the binary exits 1 before any file the request names is written, the chain's own among them, and a build stops with that message before it writes `kern.tsv` (`run_build.failure_text`). No fixture and no build reaches a guard that cannot answer.

use std::fmt::Write as _;
use std::hash::BuildHasher;

use ams_kernel::guard::GuardState;
use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::index::SpecIndex;
use ams_kernel::types::{EDGE, NAMER_DOT, RightToken, SPACE, ZWNJ};

use crate::markers::{
    EVERY_SET, LOCKED_SUFFIX, MarkerLookups, Markers, TAG_SEPARATOR, locked, marker_glyph_name,
    marker_states,
};
use crate::mint::Minted;
use crate::pyjson::{repr_list, repr_text, repr_texts};
use crate::tables::{Labels, Shipping};
use crate::view::View;

/// The format of the behavior classes' file, which `artifact_cycle.BEHAVIOR_CLASSES_FORMAT` names too.
pub const BEHAVIOR_CLASSES_FORMAT: &str = "ams-behavior-classes/1";
/// The configuration the shipped order's header names, since the order covers all of them.
pub const EMITTED_ORDER_CONFIG: &str = "emitted";
/// The feature text's first line, which names this module. `Senior.fea` holds it, so a change to it moves that file's bytes.
pub const HEADER: &str = "# Generated by engine/build-rs/src/emit_gsub.rs. Do not hand-edit.";
/// The namer dot and its lowered form.
pub const NAMER_DOT_GLYPHS: (&str, &str) = ("periodcentered", "periodcentered.lowered");
const ZWNJ_GLYPH: &str = "uni200C";
/// The glyphs a settlement class names for a boundary.
const BOUNDARY_GLYPHS: [&str; 3] = ["uni200C", "space", "periodcentered"];
/// The predicate class whose letters lower the namer dot before them.
const SHORTS: &str = "shorts";
/// The `calt` lookups the behavior-class enumeration knows, so that a lookup under another name is a shape it gives no token.
const CALT_STAGES: [&str; 5] = [
    "qs_formation_guarded",
    "qs_formation",
    "qs_zwnj",
    "qs_settle",
    "qs_namer_dot_word_start",
];
/// What a refusal says of a rule whose glyph the ZWNJ lock's classes miss.
const LOCK_CLASS_FAULT: &str = "the ZWNJ lock's input class is every rune and every marker copy (`lock_inputs`), so this is a fault in the emission or the tables, not in a rune: the class misses a glyph the tables settle, or a table names a glyph that is neither";

/// How the emission can fail: a refusal with its message, or an error of the run.
#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    Emit(String),
    Run(String),
}

impl From<String> for Failure {
    fn from(message: String) -> Self {
        Failure::Emit(message)
    }
}

/// Each character that is not an ASCII letter, digit, dot or underscore becomes an underscore. Every label is ASCII ([`crate::tables::admissible_label`]).
pub fn fea_safe(label: &str) -> String {
    label
        .chars()
        .map(|character| {
            if character.is_ascii_alphanumeric() || character == '.' || character == '_' {
                character
            } else {
                '_'
            }
        })
        .collect()
}

/// The configuration's features, its name split at `+` less `default`, sorted with no repeat.
pub fn config_features(config: &str) -> Vec<&str> {
    let mut features: Vec<&str> = config
        .split('+')
        .filter(|feature| *feature != "default")
        .collect();
    features.sort_unstable();
    features.dedup();
    features
}

/// The named classes of the feature text.
#[derive(Default)]
pub struct Classes {
    by_members: HashMap<Vec<u32>, String>,
    defined: HashSet<String>,
    pub definitions: Vec<String>,
}

impl Classes {
    /// The member itself for one member; otherwise the class named for the sorted members, defined under `hint` on first sight.
    pub fn reference(&mut self, labels: &Labels, members: &[u32], hint: &str) -> String {
        if let [one] = members {
            return labels.name(*one).to_owned();
        }
        let mut sorted = members.to_vec();
        sorted.sort_by(|left, right| labels.name(*left).cmp(labels.name(*right)));
        if let Some(name) = self.by_members.get(&sorted) {
            return name.clone();
        }
        let mut name = format!("@{hint}");
        let mut suffix = 0;
        while self.defined.contains(&name) {
            suffix += 1;
            name = format!("@{hint}_{suffix}");
        }
        let mut definition = format!("{name} = [");
        for (position, member) in sorted.iter().enumerate() {
            if position > 0 {
                definition.push(' ');
            }
            definition.push_str(labels.name(*member));
        }
        definition.push_str("];");
        self.definitions.push(definition);
        self.defined.insert(name.clone());
        self.by_members.insert(sorted, name.clone());
        name
    }
}

/// One folded settlement row: a renamed rule at its first occurrence in the fold, and every table rule it folds, as each configuration's position in table order and the rule's index.
#[derive(Clone, Debug)]
pub struct Folded {
    pub input: u32,
    /// The backtrack and the four lookahead slots.
    pub slots: [Option<Box<[u32]>>; 5],
    pub outcome: u32,
    pub provenance: Box<[u32]>,
    pub joint: bool,
    pub sources: Vec<(usize, usize)>,
}

/// The fold: its rows in fold order and the order the settlement lookup ships them in.
pub struct Fold {
    pub rows: Vec<Folded>,
    pub order: Vec<usize>,
}

/// A configuration's table as the emission reads it.
pub struct ConfigTable<'t> {
    pub config: &'t str,
    pub shipping: &'t Shipping,
}

/// Where the settlement lookup's rules come from, which the caller chooses: every configuration's table, folded into one list, or the table [`EVERY_SET`] alone, as the module docstring says.
#[derive(Clone, Copy)]
pub enum Rules<'a> {
    Folded(&'a [ConfigTable<'a>]),
    EverySet(&'a ConfigTable<'a>),
}

impl<'a> Rules<'a> {
    /// The tables whose rules ship. A row's sources name them by position here.
    pub fn tables(self) -> &'a [ConfigTable<'a>] {
        match self {
            Rules::Folded(tables) => tables,
            Rules::EverySet(table) => std::slice::from_ref(table),
        }
    }
}

/// Renames a table's rules, a configuration's by [`Markers::renames`] and the table [`EVERY_SET`]'s by [`Markers::every_set_renames`], with every marker tag's spelling kept once it is made.
struct Renamer {
    renames: HashMap<u32, u32>,
    spelled: HashMap<u32, u32>,
}

impl Renamer {
    fn new(labels: &mut Labels, renames: &[(String, String)]) -> Self {
        Self {
            renames: renames
                .iter()
                .map(|(raw, copy)| (labels.intern(raw), labels.intern(copy)))
                .collect(),
            spelled: HashMap::default(),
        }
    }

    /// The glyph a marker tag names: `qsTea@` the bare rune, `qsTea@ss03_ss05` the marker copy qsTea.ss03_ss05, and `qsTea.noentry@ss03` that copy's lock output.
    fn spell(tag: &str) -> String {
        let (raw, state) = tag.split_once(TAG_SEPARATOR).unwrap_or((tag, ""));
        let rune = raw.strip_suffix(LOCKED_SUFFIX).unwrap_or(raw);
        let active: Vec<&str> = if state.is_empty() {
            Vec::new()
        } else {
            state.split('_').collect()
        };
        let name = marker_glyph_name(rune, &active);
        if raw == rune { name } else { locked(&name) }
    }

    fn relabel(&mut self, labels: &mut Labels, member: u32) -> u32 {
        if let Some(&renamed) = self.renames.get(&member) {
            return renamed;
        }
        if labels.name(member).contains(TAG_SEPARATOR) {
            if let Some(&spelled) = self.spelled.get(&member) {
                return spelled;
            }
            let text = Self::spell(labels.name(member));
            let spelled = labels.intern(&text);
            self.spelled.insert(member, spelled);
            return spelled;
        }
        member
    }

    /// The rule renamed, or `None` when it is kept as it is: no rename applies to the table and no lookahead slot names a tag.
    fn rename(
        &mut self,
        labels: &mut Labels,
        rule: &crate::tables::Rule,
    ) -> Option<crate::tables::Rule> {
        let tagged = rule.slots[1..].iter().flatten().any(|slot| {
            slot.iter()
                .any(|member| labels.name(*member).contains(TAG_SEPARATOR))
        });
        if self.renames.is_empty() && !tagged {
            return None;
        }
        let mut slots: [Option<Box<[u32]>>; 5] = Default::default();
        for (target, slot) in slots.iter_mut().zip(&rule.slots) {
            *target = slot.as_ref().map(|members| {
                members
                    .iter()
                    .map(|member| self.relabel(labels, *member))
                    .collect()
            });
        }
        Some(crate::tables::Rule {
            input: self.relabel(labels, rule.input),
            slots,
            outcome: self.relabel(labels, rule.outcome),
            provenance: rule.provenance.clone(),
            joint: rule.joint,
        })
    }
}

/// The key an input's rows ship in the order of: `(no backtrack, no marker copy or ZWNJ in a lookahead slot)`, lowest first.
fn sort_key(slots: &[Option<Box<[u32]>>; 5], early: &HashSet<u32>) -> (bool, bool) {
    let marked = slots[1..]
        .iter()
        .flatten()
        .any(|slot| slot.iter().any(|label| early.contains(label)));
    (slots[0].is_none(), !marked)
}

/// `repr` of a slot: `None`, or the tuple of its labels.
fn repr_slot(labels: &Labels, slot: Option<&[u32]>) -> String {
    slot.map_or_else(
        || "None".to_owned(),
        |members| {
            let names: Vec<&str> = members.iter().map(|id| labels.name(*id)).collect();
            repr_texts(&names)
        },
    )
}

/// A tag in a lookahead slot names a marker rune and a subset of its marker features, and never the subset `features` itself gives the rune.
fn check_tag(
    markers: &Markers<'_>,
    config: &str,
    features: &[&str],
    input: &str,
    tag: &str,
) -> Result<(), String> {
    let (raw, state) = tag.split_once(TAG_SEPARATOR).unwrap_or((tag, ""));
    let rune = raw.strip_suffix(LOCKED_SUFFIX).unwrap_or(raw);
    let relevant = markers.of(rune);
    let named: HashSet<&str> = if state.is_empty() {
        HashSet::default()
    } else {
        state.split('_').collect()
    };
    let subset = named
        .iter()
        .all(|feature| relevant.iter().any(|held| held == feature));
    let own: HashSet<&str> = relevant
        .iter()
        .map(String::as_str)
        .filter(|feature| features.contains(feature))
        .collect();
    if relevant.is_empty() || !subset || named == own {
        return Err(format!(
            "{config}: the rule for {input} names the marker tag {tag}, which this spec's marker features do not give another configuration (relevant features {})",
            repr_list(relevant)
        ));
    }
    Ok(())
}

/// The table [`EVERY_SET`] carries its own name, a fold order of that name alone and one bucket for each rule.
fn check_every_set(table: &ConfigTable<'_>) -> Result<(), String> {
    let ConfigTable { config, shipping } = table;
    if *config != EVERY_SET {
        return Err(format!("{EVERY_SET}: the table given for it is {config}'s"));
    }
    if shipping.fold_order != [EVERY_SET] {
        return Err(format!(
            "{EVERY_SET}: the table's fold order is {}, and it ships alone, so its fold order is {}",
            repr_list(&shipping.fold_order),
            repr_list(&[EVERY_SET])
        ));
    }
    if shipping.buckets.len() != shipping.rules.len() {
        return Err(format!(
            "{EVERY_SET}: the table carries {} rule buckets for {} rules",
            shipping.buckets.len(),
            shipping.rules.len()
        ));
    }
    Ok(())
}

/// Every label of a rule of the table [`EVERY_SET`] that names sets is one `renames` spells as a glyph, and none in the backtrack or the outcome, where only a settled letter stands, is one of a letter that has not settled, with sets or without, in the locked form or not. The message says the letter and its sets, not the label.
fn check_states(
    labels: &Labels,
    markers: &Markers<'_>,
    renames: &HashMap<u32, u32>,
    rule: &crate::tables::Rule,
) -> Result<(), String> {
    let input = labels.name(rule.input);
    let input = match renames.get(&rule.input) {
        Some(&glyph) => labels.name(glyph),
        None => input.split(TAG_SEPARATOR).next().unwrap_or(input),
    };
    let sets = |state: &str| repr_list(&state.split('_').collect::<Vec<_>>());
    let slots = rule.slots.iter().enumerate().flat_map(|(at, slot)| {
        let settled = (at == 0).then_some("before it");
        slot.iter()
            .flat_map(|slot| slot.iter())
            .map(move |member| (*member, settled))
    });
    for (member, settled) in std::iter::once((rule.input, None))
        .chain(slots)
        .chain(std::iter::once((rule.outcome, Some("as its outcome"))))
    {
        let label = labels.name(member);
        let bare = label.strip_suffix(LOCKED_SUFFIX).unwrap_or(label);
        let named = bare.split_once(TAG_SEPARATOR);
        let (letter, state) = match named {
            Some((letter, state)) if !renames.contains_key(&member) => (letter, state),
            _ => {
                let letter = named.map_or(bare, |(letter, _)| letter);
                if let Some(place) = settled
                    && markers.runes.contains(&letter)
                {
                    let on = named.map_or_else(String::new, |(_, state)| {
                        format!(" with the sets {} on", sets(state))
                    });
                    return Err(format!(
                        "{EVERY_SET}: the rule for {input} names {letter}{on} {place}, where the letter has settled and is named by its stance"
                    ));
                }
                continue;
            }
        };
        let relevant = markers.of(letter);
        let has = if relevant.is_empty() {
            "has no copy for any set".to_owned()
        } else {
            format!(
                "has a copy for each combination of {}, its sets in that order",
                repr_list(relevant)
            )
        };
        return Err(format!(
            "{EVERY_SET}: the rule for {input} names {letter} with the sets {} on, and {letter} {has}",
            sets(state)
        ));
    }
    Ok(())
}

/// The fold and its shipped order, as the module docstring says. `early` holds every marker copy, its locked copy and the ZWNJ: a lookahead slot naming one sorts its rule ahead.
pub fn fold(
    labels: &mut Labels,
    markers: &Markers<'_>,
    source: Rules<'_>,
    early: &HashSet<u32>,
) -> Result<Fold, String> {
    let tables = source.tables();
    let every_set = matches!(source, Rules::EverySet(_));
    if every_set {
        check_every_set(&tables[0])?;
    } else if tables.iter().any(|table| table.config == EVERY_SET) {
        return Err(format!(
            "{EVERY_SET} is among the configurations' tables, and it is not a configuration: its rules ship in place of theirs, never folded with them"
        ));
    }
    let mut visiting: Vec<usize> = (0..tables.len()).collect();
    visiting.sort_by(|left, right| {
        config_features(tables[*left].config).cmp(&config_features(tables[*right].config))
    });
    let folded_names: Vec<&str> = visiting
        .iter()
        .map(|position| tables[*position].config)
        .collect();
    let hasher = std::hash::BuildHasherDefault::<ams_kernel::hash::FastHasher>::default();
    let mut rows: Vec<Folded> = Vec::new();
    let mut positions: HashMap<u64, Vec<usize>> = HashMap::default();
    for &position in &visiting {
        let ConfigTable { config, shipping } = &tables[position];
        let rules = &shipping.rules;
        if !shipping.buckets.is_empty() && shipping.buckets.len() != rules.len() {
            return Err(format!(
                "{config}: the table carries {} rule buckets for {} rules",
                shipping.buckets.len(),
                rules.len()
            ));
        }
        let expected = &shipping.fold_order;
        if !expected.is_empty() {
            let visited: Vec<&str> = folded_names
                .iter()
                .copied()
                .filter(|name| expected.iter().any(|held| held == name))
                .collect();
            let listed: Vec<&str> = expected
                .iter()
                .map(String::as_str)
                .filter(|name| folded_names.contains(name))
                .collect();
            if visited != listed {
                return Err(format!(
                    "{config}: the crate's exchange expects the fold to visit {} in that order, but the emission visits {}; `Spellings::rank` in engine/kernel-rs/src/crossconfig.rs and `fold` in engine/build-rs/src/emit_gsub.rs disagree",
                    repr_list(expected),
                    repr_list(&folded_names)
                ));
            }
        }
        let features = config_features(config);
        let renames = if every_set {
            markers.every_set_renames()
        } else {
            markers.renames(&features)
        };
        let mut renamer = Renamer::new(labels, &renames);
        for (index, raw) in rules.iter().enumerate() {
            if every_set {
                check_states(labels, markers, &renamer.renames, raw)?;
            }
            for slot in raw.slots[1..].iter().flatten() {
                for member in slot.iter() {
                    let text = labels.name(*member);
                    if !every_set && text.contains(TAG_SEPARATOR) {
                        check_tag(markers, config, &features, labels.name(raw.input), text)?;
                    }
                }
            }
            let renamed = renamer.rename(labels, raw);
            let rule = renamed.as_ref().unwrap_or(raw);
            if let Some(&bucket) = shipping.buckets.get(index) {
                let (backtrack_free, late) = sort_key(&rule.slots, early);
                let shipped = (u64::from(backtrack_free) << 1) | u64::from(late);
                if shipped != bucket {
                    let placed = if every_set {
                        "table"
                    } else {
                        "crate's exchange"
                    };
                    return Err(format!(
                        "{config}: rule {index} for {} sorts into bucket {shipped} here, but the {placed} placed it in bucket {bucket}; `bucket` in engine/kernel-rs/src/crossconfig.rs and `sort_key` in engine/build-rs/src/emit_gsub.rs disagree",
                        labels.name(rule.input)
                    ));
                }
            }
            let key = hasher.hash_one((rule.input, &rule.slots));
            let held = positions.entry(key).or_default();
            let found = held
                .iter()
                .copied()
                .find(|at| rows[*at].input == rule.input && rows[*at].slots == rule.slots);
            match found {
                Some(at) => {
                    if rows[at].outcome != rule.outcome {
                        let slots: Vec<String> = rule
                            .slots
                            .iter()
                            .map(|slot| repr_slot(labels, slot.as_deref()))
                            .collect();
                        return Err(format!(
                            "feature fold conflict at ({}, {}): {} vs {} — the marker encoding cannot express this",
                            repr_text(labels.name(rule.input)),
                            slots.join(", "),
                            labels.name(rows[at].outcome),
                            labels.name(rule.outcome)
                        ));
                    }
                    rows[at].sources.push((position, index));
                }
                None => {
                    held.push(rows.len());
                    let rule = renamed.unwrap_or_else(|| raw.clone());
                    rows.push(Folded {
                        input: rule.input,
                        slots: rule.slots,
                        outcome: rule.outcome,
                        provenance: rule.provenance,
                        joint: rule.joint,
                        sources: vec![(position, index)],
                    });
                }
            }
        }
    }
    let order = shipped_order(labels, &rows, early);
    Ok(Fold { rows, order })
}

/// The rows' shipped order, as the module docs say.
fn shipped_order(labels: &Labels, rows: &[Folded], early: &HashSet<u32>) -> Vec<usize> {
    let mut inputs: Vec<(u32, Vec<usize>)> = Vec::new();
    let mut input_at: HashMap<u32, usize> = HashMap::default();
    for (at, row) in rows.iter().enumerate() {
        let slot = *input_at.entry(row.input).or_insert_with(|| {
            inputs.push((row.input, Vec::new()));
            inputs.len() - 1
        });
        inputs[slot].1.push(at);
    }
    let mut families: Vec<(&str, Vec<usize>)> = Vec::new();
    let mut family_at: HashMap<&str, usize> = HashMap::default();
    for (input, mut members) in inputs {
        members.sort_by_key(|at| sort_key(&rows[*at].slots, early));
        let family = family_of(labels.name(input));
        let slot = *family_at.entry(family).or_insert_with(|| {
            families.push((family, Vec::new()));
            families.len() - 1
        });
        families[slot].1.extend(members);
    }
    families
        .into_iter()
        .flat_map(|(_, members)| members)
        .collect()
}

/// A glyph's family: its name up to its first dot.
fn family_of(name: &str) -> &str {
    name.split('.').next().unwrap_or(name)
}

/// One row of the guarded formation lookup as glyph sets: the input sequence, the lookahead slots nearest first, each sorted, and the ligature it forms, or `None` for an `ignore sub` row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FormationRow {
    pub sequence: Vec<String>,
    pub lookahead: Vec<Vec<String>>,
    pub ligature: Option<String>,
}

/// What [`formation`] returns: the guarded lookup's lines, the plain lookup's, the `ignore sub` statements among the guarded lines, the guarded rows and the plain ligatures.
struct Formation {
    guarded: Vec<String>,
    plain: Vec<String>,
    ignores: Vec<String>,
    rows: Vec<FormationRow>,
    pairs: Vec<(Vec<String>, String)>,
}

fn one(name: &str) -> Vec<String> {
    vec![name.to_owned()]
}

/// The second raw slot a late-formation verdict reads after the first: a letter, or one of the four boundaries formation tells apart.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Second<'n> {
    Letter(&'n str),
    Edge,
    Space,
    Zwnj,
    NamerDot,
}

/// The boundaries a verdict's second slot can hold, in the order formation asks them.
const BOUNDARIES: [Second<'static>; 4] =
    [Second::Edge, Second::Space, Second::Zwnj, Second::NamerDot];

/// A late-formation verdict: whether the ligature rune (the first argument) yields to its components before the letter (the second) and the second slot.
pub type Verdict<'v> = dyn FnMut(&str, &str, Second<'_>) -> Result<bool, Failure> + 'v;

/// The guard's verdicts ([`GuardState`]), each the first time formation asks it; a verdict the guard cannot give is a [`Failure::Run`].
fn guard_verdicts(
    index: &SpecIndex,
) -> impl FnMut(&str, &str, Second<'_>) -> Result<bool, Failure> + '_ {
    let mut guard = GuardState::new(index);
    move |liga: &str, follower: &str, second: Second<'_>| {
        let token = |name: &str| -> RightToken {
            index
                .sym_of(name)
                .and_then(|symbol| index.letter(symbol))
                .expect("a modeled rune has a token")
        };
        let right2 = match second {
            Second::Letter(name) => token(name),
            Second::Edge => EDGE,
            Second::Space => SPACE,
            Second::Zwnj => ZWNJ,
            Second::NamerDot => NAMER_DOT,
        };
        let symbol = index.sym_of(liga).expect("a modeled rune is interned");
        guard
            .formation_blocked(symbol, token(follower), right2)
            .map_err(|error| {
                Failure::Run(format!(
                    "the late-formation guard cannot answer for {liga}: {error}"
                ))
            })
    }
}

/// The formation lines, split by the late-formation guard, each verdict `verdict`'s, or a refusal: a guard the lookup cannot express, or a guarded sequence that begins another ligature's ([`shares_a_longer_ligature`]).
fn formation(
    view: View<'_>,
    labels: &mut Labels,
    classes: &mut Classes,
    verdict: &mut Verdict<'_>,
) -> Result<Formation, Failure> {
    let mut letters: Vec<&str> = view
        .runes()
        .filter(|(_, rune)| rune.sequence.as_ref().is_none_or(Vec::is_empty))
        .map(|(name, _)| name)
        .collect();
    letters.sort_unstable();
    let mut out = Formation {
        guarded: Vec::new(),
        plain: Vec::new(),
        ignores: Vec::new(),
        rows: Vec::new(),
        pairs: Vec::new(),
    };
    for (name, rune) in view.runes() {
        let Some(sequence) = rune.sequence.as_ref().filter(|parts| !parts.is_empty()) else {
            continue;
        };
        let mut full: Vec<&str> = Vec::new();
        let mut letter_blocked: Vec<(&str, Vec<&str>)> = Vec::new();
        let mut partly_blocked: Vec<(&str, Vec<&str>)> = Vec::new();
        for follower in &letters {
            let mut blocked: Vec<&str> = Vec::new();
            for second in &letters {
                if verdict(name, follower, Second::Letter(second))? {
                    blocked.push(second);
                }
            }
            let mut boundaries = Vec::with_capacity(BOUNDARIES.len());
            for boundary in BOUNDARIES {
                boundaries.push(verdict(name, follower, boundary)?);
            }
            let every_boundary = boundaries.iter().all(|blocked| *blocked);
            let any_boundary = boundaries.iter().any(|blocked| *blocked);
            if blocked.is_empty() && !any_boundary {
                continue;
            }
            if blocked.len() == letters.len() && every_boundary {
                full.push(follower);
            } else if every_boundary {
                let released: Vec<&str> = letters
                    .iter()
                    .copied()
                    .filter(|second| !blocked.contains(second))
                    .collect();
                partly_blocked.push((follower, released));
            } else if any_boundary {
                return Err(Failure::Emit(format!(
                    "late-formation guard for {name} before {follower} blocks at some but not all boundary second slots — inexpressible in the pre-marker formation lookup. A record of {follower}, {name} or one of {name}'s letters tells one kind of boundary after {follower} from another, with `is: namer-dot` or with a `word:`, since a namer dot does not end a word: have it name every boundary, with `is: boundary`, or only letters"
                )));
            } else {
                letter_blocked.push((follower, blocked));
            }
        }
        let parts: Vec<String> = sequence
            .iter()
            .map(|part| view.text(*part).to_owned())
            .collect();
        if full.is_empty() && letter_blocked.is_empty() && partly_blocked.is_empty() {
            out.plain
                .push(format!("    sub {} by {name};", parts.join(" ")));
            out.pairs.push((parts, name.to_owned()));
            continue;
        }
        let marked: Vec<String> = parts.iter().map(|part| format!("{part}'")).collect();
        let marked = marked.join(" ");
        let row = |lookahead: Vec<Vec<String>>, ligature: Option<&str>| FormationRow {
            sequence: parts.clone(),
            lookahead,
            ligature: ligature.map(str::to_owned),
        };
        out.guarded
            .push(format!("    sub {marked} {ZWNJ_GLYPH} by {name};"));
        out.rows.push(row(vec![one(ZWNJ_GLYPH)], Some(name)));
        for (follower, _) in &letter_blocked {
            out.guarded.push(format!(
                "    sub {marked} {follower} {ZWNJ_GLYPH} by {name};"
            ));
            out.rows
                .push(row(vec![one(follower), one(ZWNJ_GLYPH)], Some(name)));
        }
        for (follower, _) in &partly_blocked {
            let line = format!("ignore sub {marked} {follower} {ZWNJ_GLYPH};");
            out.guarded.push(format!("    {line}"));
            out.rows
                .push(row(vec![one(follower), one(ZWNJ_GLYPH)], None));
            out.ignores.push(line);
        }
        for (follower, released) in &partly_blocked {
            for second in released {
                out.guarded
                    .push(format!("    sub {marked} {follower} {second} by {name};"));
                out.rows
                    .push(row(vec![one(follower), one(second)], Some(name)));
            }
        }
        if !full.is_empty() {
            let members: Vec<u32> = full
                .iter()
                .map(|follower| labels.intern(follower))
                .collect();
            let reference = classes.reference(
                labels,
                &members,
                &format!("qs_form_guard_{}", fea_safe(name)),
            );
            let line = format!("ignore sub {marked} {reference};");
            out.guarded.push(format!("    {line}"));
            let mut set: Vec<String> = full.iter().map(|follower| (*follower).to_owned()).collect();
            set.sort_unstable();
            set.dedup();
            out.rows.push(row(vec![set], None));
            out.ignores.push(line);
        }
        for (follower, blocked) in &letter_blocked {
            let members: Vec<u32> = blocked.iter().map(|second| labels.intern(second)).collect();
            let reference = classes.reference(
                labels,
                &members,
                &format!("qs_form_guard_{}_{}", fea_safe(name), fea_safe(follower)),
            );
            let line = format!("ignore sub {marked} {follower} {reference};");
            out.guarded.push(format!("    {line}"));
            let mut set: Vec<String> = blocked.iter().map(|second| (*second).to_owned()).collect();
            set.sort_unstable();
            set.dedup();
            out.rows.push(row(vec![one(follower), set], None));
            out.ignores.push(line);
        }
        for (follower, _) in &partly_blocked {
            let line = format!("ignore sub {marked} {follower};");
            out.guarded.push(format!("    {line}"));
            out.rows.push(row(vec![one(follower)], None));
            out.ignores.push(line);
        }
        out.guarded.push(format!("    sub {marked} by {name};"));
        out.rows.push(row(Vec::new(), Some(name)));
    }
    match shares_a_longer_ligature(&out.rows, &out.pairs) {
        Some(message) => Err(Failure::Emit(message)),
        None => Ok(out),
    }
}

/// Why the font would form the wrong ligature, when a guarded row's sequence begins another ligature's, guarded or `plain`. The feature compiler gathers the ligatures the guarded rows form into one nested ligature lookup, and a shaper does not hold a nested lookup to the glyphs its row matched, so the shorter ligature's row would form the longer ligature wherever the longer sequence's other letters follow, past the row that guards it. A plain ligature forms in a lookup after the guarded one, so a guarded row whose sequence begins its forms the shorter ligature first, where settlement takes the longer. One is refused whatever its guard blocks, a guard that blocks the shorter ligature before the longer's next letter among them.
fn shares_a_longer_ligature(
    rows: &[FormationRow],
    plain: &[(Vec<String>, String)],
) -> Option<String> {
    let mut formed: Vec<(&[String], &str)> = rows
        .iter()
        .filter_map(|row| Some((row.sequence.as_slice(), row.ligature.as_deref()?)))
        .collect();
    formed.dedup();
    for (shorter, short) in &formed {
        for (longer, long) in &formed {
            if longer.len() > shorter.len() && longer.starts_with(shorter) {
                return Some(format!(
                    "the guarded formation of {short} ({}) begins that of {long} ({}): the two share one ligature lookup, in which a shaper takes the longest ligature that matches, so a row that guards {short} would form {long} — inexpressible in the pre-marker formation lookup",
                    shorter.join(" "),
                    longer.join(" ")
                ));
            }
        }
        for (longer, long) in plain {
            if longer.len() > shorter.len() && longer.starts_with(shorter) {
                return Some(format!(
                    "the guarded formation of {short} ({}) begins the plain one of {long} ({}): the guarded lookup runs first, so {short} would form where settlement forms {long} — inexpressible in the pre-marker formation lookup",
                    shorter.join(" "),
                    longer.join(" ")
                ));
            }
        }
    }
    None
}

/// The namer-dot lookup: its lines in order, its name and its mid-word row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NamerDotLookup {
    pub lines: Vec<String>,
    pub name: String,
    pub midword_ignore: Option<String>,
}

/// The lookup that lowers the namer dot before a follower, with its classes, its names starting with `prefix`, Senior's under `qs_` and Junior's under none.
pub fn namer_dot_lookup(
    dot: &str,
    lowered: &str,
    followers: &[String],
    midword: &[String],
    prefix: &str,
) -> NamerDotLookup {
    let followers_class = format!("@{prefix}namer_short_followers");
    let mut followers: Vec<&str> = followers.iter().map(String::as_str).collect();
    followers.sort_unstable();
    followers.dedup();
    let mut lines = vec![format!("{followers_class} = [{}];", followers.join(" "))];
    let mut body = vec![format!("    ignore sub {dot}' {ZWNJ_GLYPH};")];
    let mut names: Vec<&str> = midword.iter().map(String::as_str).collect();
    names.sort_unstable();
    names.dedup();
    let mut midword_ignore = None;
    if !names.is_empty() {
        let midword_class = format!("@{prefix}namer_midword");
        lines.push(format!("{midword_class} = [{}];", names.join(" ")));
        let ignore = format!("ignore sub {midword_class} {dot}' {followers_class};");
        body.push(format!(
            "    sub {ZWNJ_GLYPH} {dot}' {followers_class} by {lowered};"
        ));
        body.push(format!("    {ignore}"));
        midword_ignore = Some(ignore);
    }
    body.push(format!("    sub {dot}' {followers_class} by {lowered};"));
    let name = format!("{prefix}namer_dot_word_start");
    lines.push(format!("lookup {name} {{\n{}\n}} {name};", body.join("\n")));
    NamerDotLookup {
        lines,
        name,
        midword_ignore,
    }
}

/// Refuses ligatures whose formation the font's two lookups cannot make as settlement does, reading the text from the left and forming the longest ligature that its guard allows at each letter.
///
/// - The guarded lookup runs over the whole text before the plain one, so a guarded ligature that starts inside a plain one's sequence takes its letters first: with ·It+Day plain and ·Day+Utter guarded, ·It·Day·Utter would be ·It and ·Day+Utter in the font and ·It+Day and ·Utter in the tables. One that starts at a plain one's first letter is [`shares_a_longer_ligature`]'s to refuse, or parts from it.
/// - A guard's `ignore sub` row takes the letters it matches, as a row that forms a ligature does, so the guarded lookup never tries a ligature that starts inside a blocked one: with ·Utter+Tea and ·Day+Utter guarded, and ·Day+Utter blocked before ·Tea, ·Day·Utter·Tea would be three bare letters in the font and ·Day and ·Utter+Tea in the tables. A guarded ligature is refused wherever it can start inside a guarded one, itself among them, at letters the other's guard blocks, whether or not its own guard then blocks it too.
/// - A sequence that takes a ligature forms from an earlier formation's output, which settlement never reads: it forms the text's own letters.
fn check_formation_order(
    view: View<'_>,
    plain: &[(Vec<String>, String)],
    guarded: &[FormationRow],
) -> Result<(), String> {
    for (name, rune) in view.runes() {
        for part in rune.sequence.iter().flatten() {
            let part = view.text(*part);
            if view
                .rune(part)
                .and_then(|rune| rune.sequence.as_ref())
                .is_some_and(|parts| !parts.is_empty())
            {
                return Err(format!(
                    "the formation of {name} takes {part}, which is itself a ligature, and settlement forms a ligature from the text's letters alone: spell {name}'s sequence in letters"
                ));
            }
        }
    }
    let mut formed: Vec<(&[String], &str)> = guarded
        .iter()
        .filter_map(|row| Some((row.sequence.as_slice(), row.ligature.as_deref()?)))
        .collect();
    formed.dedup();
    for row in guarded.iter().filter(|row| row.ligature.is_none()) {
        let name = formed
            .iter()
            .find(|(sequence, _)| *sequence == row.sequence.as_slice())
            .map_or_else(|| row.sequence.join("_"), |(_, name)| (*name).to_owned());
        for start in 1..row.sequence.len() {
            for (inner, other) in &formed {
                let starts_here = inner.iter().enumerate().all(|(offset, letter)| {
                    let at = start + offset;
                    match row.sequence.get(at) {
                        Some(part) => part == letter,
                        None => row
                            .lookahead
                            .get(at - row.sequence.len())
                            .is_none_or(|members| members.contains(letter)),
                    }
                });
                if starts_here {
                    return Err(format!(
                        "the guard of {name} ({}) blocks it where {other} ({}) starts at the {} inside it: the row that blocks {name} takes its letters, so the font never tries {other} there, where settlement can form it — inexpressible in the pre-marker formation lookup",
                        row.sequence.join(" "),
                        inner.join(" "),
                        row.sequence[start]
                    ));
                }
            }
        }
    }
    for (sequence, name) in plain {
        for (guarded, other) in &formed {
            let overlap = (1..sequence.len()).find(|start| {
                let shared = guarded.len().min(sequence.len() - start);
                sequence[*start..start + shared] == guarded[..shared]
            });
            if let Some(start) = overlap {
                return Err(format!(
                    "the guarded formation of {other} ({}) starts at {} inside the plain formation of {name} ({}): the font forms every guarded ligature before any plain one, so it would form {other} where settlement forms {name} — inexpressible in the pre-marker formation lookups",
                    guarded.join(" "),
                    sequence[start],
                    sequence.join(" ")
                ));
            }
        }
    }
    Ok(())
}

/// Each (input, outcome) pair's settlement outcome lookup, by its number.
type OutcomeNames = HashMap<(u32, u32), usize>;

/// Each (input, outcome) pair's lookup, the `k`th for its input's `k`th distinct outcome in shipped order, and each lookup's substitution lines.
fn outcome_lookups(labels: &Labels, fold: &Fold) -> (OutcomeNames, Vec<Vec<String>>) {
    let mut outcome_names: HashMap<(u32, u32), usize> = HashMap::default();
    let mut outcomes_seen: HashMap<u32, usize> = HashMap::default();
    let mut outcome_lines: Vec<Vec<String>> = Vec::new();
    for &at in &fold.order {
        let row = &fold.rows[at];
        if outcome_names.contains_key(&(row.input, row.outcome)) {
            continue;
        }
        let seen = outcomes_seen.entry(row.input).or_insert(0);
        let position = *seen;
        *seen += 1;
        if position == outcome_lines.len() {
            outcome_lines.push(Vec::new());
        }
        outcome_names.insert((row.input, row.outcome), position);
        outcome_lines[position].push(format!(
            "    sub {} by {};",
            labels.name(row.input),
            labels.name(row.outcome)
        ));
    }
    (outcome_names, outcome_lines)
}

/// One line a row in shipped order, its classes named under `classes`, with a `subtable;` where the input's family changes and its provenance and joint flag in a comment; the lines joined by newlines, with no newline after the last.
fn settle_lines(
    labels: &Labels,
    classes: &mut Classes,
    fold: &Fold,
    outcome_names: &OutcomeNames,
) -> String {
    let mut text = String::with_capacity(fold.order.len() * 160);
    let mut counters: HashMap<String, usize> = HashMap::default();
    let mut current: Option<&str> = None;
    let mut provenance: Vec<&str> = Vec::new();
    for &at in &fold.order {
        let row = &fold.rows[at];
        let input = labels.name(row.input);
        let family = family_of(input);
        if current.is_some_and(|held| held != family) {
            text.push_str("    subtable;\n");
        }
        current = Some(family);
        let base = fea_safe(input);
        let counter = counters.entry(base.clone()).or_insert(0);
        let number = *counter;
        *counter += 1;
        text.push_str("    sub");
        if let Some(backtrack) = &row.slots[0] {
            let reference = classes.reference(labels, backtrack, &format!("s_{base}_bk{number}"));
            text.push(' ');
            text.push_str(&reference);
        }
        let _ = write!(
            text,
            " {input}' lookup qs_settle_outcome_{}",
            outcome_names[&(row.input, row.outcome)]
        );
        for (depth, slot) in row.slots[1..].iter().enumerate() {
            if let Some(members) = slot {
                let reference = classes.reference(
                    labels,
                    members,
                    &format!("s_{base}_la{}_{number}", depth + 1),
                );
                text.push(' ');
                text.push_str(&reference);
            }
        }
        text.push(';');
        provenance.clear();
        for pointer in row.provenance.iter() {
            let pointer = labels.name(*pointer);
            if !pointer.is_empty() && !provenance.contains(&pointer) {
                provenance.push(pointer);
            }
        }
        if row.joint || !provenance.is_empty() {
            text.push_str("  # ");
            if row.joint {
                text.push_str("joint row");
                if !provenance.is_empty() {
                    text.push_str(" | ");
                }
            }
            text.push_str(&provenance.join("; "));
        }
        text.push('\n');
    }
    text.pop();
    text
}

/// Every rune and every marker copy of one, sorted.
pub fn lock_inputs(markers: &Markers<'_>) -> Vec<String> {
    let mut inputs: Vec<String> = Vec::new();
    for rune in &markers.runes {
        inputs.push((*rune).to_owned());
        for (glyph, _) in marker_states(rune, markers.of(rune)) {
            inputs.push(glyph);
        }
    }
    inputs.sort_unstable();
    inputs
}

/// The plan's structured copy of every stage but the settlement rows, beside the feature text; the settlement rows are the fold's, in its shipped order.
#[derive(Debug, Default)]
pub struct GsubPlan {
    pub fea: String,
    pub rule_count: usize,
    /// Each marker copy with its rune.
    pub marker_glyphs: Vec<(String, String)>,
    /// Each lock output with its lock input, in the lock inputs' order.
    pub locked_glyphs: Vec<(String, String)>,
    /// Every glyph the plan names, sorted.
    pub named_glyphs: Vec<String>,
    pub ss10_input: Vec<(String, String)>,
    pub guarded_rows: Vec<FormationRow>,
    pub plain: Vec<(Vec<String>, String)>,
    pub marker_lines: Vec<(String, Vec<(String, String)>)>,
    /// The dot, its lowered form and the followers, sorted.
    pub namer_dot_stage: Option<(String, String, Vec<String>)>,
    pub namer_midword: Vec<String>,
    pub calt_stages: Vec<&'static str>,
    pub cosmetic_lines: Vec<(String, Vec<(String, String)>)>,
}

/// What the GSUB emission reads beside the spec: the tables its rules come from, the minted glyphs (the settled cells, the bare glyphs and the variation glyphs name the planned glyphs and the namer dot's followers, beside the ss10 copies and the cosmetic substitutions) and the namer dot's mid-word glyphs.
pub struct Inputs<'a> {
    pub rules: Rules<'a>,
    pub minted: &'a Minted,
    pub midword: &'a [String],
    pub markers: &'a Markers<'a>,
}

/// The GSUB emission over `inputs`: the plan with its feature text and the fold, or the first failure in the module docs' order.
pub fn emit(
    view: View<'_>,
    index: &SpecIndex,
    labels: &mut Labels,
    inputs: &Inputs<'_>,
) -> Result<(GsubPlan, Fold), Failure> {
    let markers = inputs.markers;
    let MarkerLookups {
        lines: marker_text,
        glyphs: marker_glyphs,
        pairs: marker_pairs,
    } = markers.lookups();
    let mut early: HashSet<u32> = HashSet::default();
    for (glyph, _) in &marker_glyphs {
        early.insert(labels.intern(glyph));
        early.insert(labels.intern(&locked(glyph)));
    }
    early.insert(labels.intern(ZWNJ_GLYPH));
    let tables = inputs.rules.tables();
    let fold = fold(labels, markers, inputs.rules, &early)?;
    let mut classes = Classes::default();
    let formation = formation(view, labels, &mut classes, &mut guard_verdicts(index))?;
    check_formation_order(view, &formation.pairs, &formation.rows)?;

    let (outcome_names, outcome_lines) = outcome_lookups(labels, &fold);
    let settle_lines = settle_lines(labels, &mut classes, &fold, &outcome_names);

    let lock_inputs = lock_inputs(markers);
    let lock_outputs: Vec<String> = lock_inputs.iter().map(|name| locked(name)).collect();

    let minted = inputs.minted;
    let named_records = minted
        .cells
        .iter()
        .chain(&minted.bare)
        .chain(&minted.variation);
    let has_names =
        !(minted.cells.is_empty() && minted.bare.is_empty() && minted.variation.is_empty());

    let definitions: usize = classes
        .definitions
        .iter()
        .map(|definition| definition.len() + 1)
        .sum();
    let outcomes: usize = outcome_lines
        .iter()
        .flatten()
        .map(|line| line.len() + 1)
        .sum();
    let mut fea = String::with_capacity(settle_lines.len() + definitions + outcomes + (1 << 20));
    fea.push_str(HEADER);
    fea.push_str("\n\n");
    for definition in &classes.definitions {
        fea.push_str(definition);
        fea.push('\n');
    }
    let _ = writeln!(fea, "@qs_lock_input = [{}];", lock_inputs.join(" "));
    let _ = writeln!(fea, "@qs_lock_output = [{}];", lock_outputs.join(" "));
    // A blank line stands between the class definitions and the first lookup, and between each two lookups after it.
    fea.push('\n');
    let ss10 = &minted.ss10_copies;
    if !ss10.is_empty() {
        let mut sorted: Vec<&(String, String)> = ss10.iter().collect();
        sorted.sort();
        fea.push_str("lookup qs_ss10_isolated_input {\n");
        for (raw, copy) in sorted {
            let _ = writeln!(fea, "    sub {raw} by {copy};");
        }
        fea.push_str("} qs_ss10_isolated_input;\n\n");
    }
    let guarded = !formation.guarded.is_empty();
    if guarded {
        fea.push_str("lookup qs_formation_guarded {\n");
        fea.push_str(&formation.guarded.join("\n"));
        fea.push_str("\n} qs_formation_guarded;\n\n");
    }
    let plain = !formation.plain.is_empty() || !guarded;
    if plain {
        fea.push_str("lookup qs_formation {\n");
        fea.push_str(&formation.plain.join("\n"));
        fea.push_str("\n} qs_formation;\n");
    }
    let mut marker_features: Vec<&(String, Vec<String>)> = marker_text.iter().collect();
    marker_features.sort_by(|left, right| left.0.cmp(&right.0));
    for (feature, lines) in &marker_features {
        let _ = write!(
            fea,
            "\nlookup qs_{feature}_marker {{\n{}\n}} qs_{feature}_marker;\n",
            lines.join("\n")
        );
    }
    fea.push_str(
        "\nlookup qs_zwnj {\n    sub uni200C @qs_lock_input' by @qs_lock_output;\n} qs_zwnj;\n",
    );
    if !outcome_lines.is_empty() {
        fea.push('\n');
        for (position, subs) in outcome_lines.iter().enumerate() {
            if position > 0 {
                fea.push('\n');
            }
            let _ = write!(
                fea,
                "lookup qs_settle_outcome_{position} {{\n{}\n}} qs_settle_outcome_{position};",
                subs.join("\n")
            );
        }
        fea.push('\n');
    }
    drop(outcome_lines);
    fea.push_str("\nlookup qs_settle useExtension {\n");
    fea.push_str(&settle_lines);
    fea.push_str("\n} qs_settle;\n");
    drop(settle_lines);

    let (dot, lowered) = NAMER_DOT_GLYPHS;
    let mut midword: Vec<String> = inputs.midword.to_vec();
    midword.sort_unstable();
    midword.dedup();
    let mut namer_dot_stage = None;
    let mut midword_ignore = None;
    let mut namer = false;
    if has_names {
        let shorts: Vec<&str> = index
            .registry()
            .predicate_classes
            .iter()
            .find(|(name, _)| view.text(*name) == SHORTS)
            .map(|(_, members)| members.iter().map(|member| view.text(*member)).collect())
            .unwrap_or_default();
        let mut followers: Vec<String> = named_records
            .clone()
            .filter(|(cell, _)| shorts.contains(&cell.rune.as_str()))
            .map(|(_, record)| record.name.clone())
            .collect();
        followers.extend(
            ss10.iter()
                .filter(|(raw, _)| shorts.contains(&raw.as_str()))
                .map(|(_, copy)| copy.clone()),
        );
        followers.sort_unstable();
        followers.dedup();
        if !followers.is_empty() {
            let lookup = namer_dot_lookup(dot, lowered, &followers, &midword, "qs_");
            fea.push('\n');
            for line in &lookup.lines {
                fea.push_str(line);
                fea.push('\n');
            }
            midword_ignore = lookup.midword_ignore;
            namer_dot_stage = Some((dot.to_owned(), lowered.to_owned(), followers));
            namer = true;
        }
    }

    let mut cosmetic_lines: Vec<(String, Vec<(String, String)>)> = minted
        .cosmetic_substitutions
        .iter()
        .filter(|(_, pairs)| !pairs.is_empty())
        .map(|(feature, pairs)| {
            let mut pairs = pairs.clone();
            pairs.sort();
            (feature.clone(), pairs)
        })
        .collect();
    cosmetic_lines.sort_by(|left, right| left.0.cmp(&right.0));
    for (feature, pairs) in &cosmetic_lines {
        let _ = write!(fea, "\nlookup qs_{feature}_cosmetic {{\n");
        for (position, (source, copy)) in pairs.iter().enumerate() {
            if position > 0 {
                fea.push('\n');
            }
            let _ = write!(fea, "    sub {source} by {copy};");
        }
        let _ = writeln!(fea, "\n}} qs_{feature}_cosmetic;");
    }

    let mut calt_stages: Vec<&'static str> = Vec::new();
    if guarded {
        calt_stages.push("qs_formation_guarded");
    }
    if plain {
        calt_stages.push("qs_formation");
    }
    calt_stages.extend(["qs_zwnj", "qs_settle"]);
    if namer {
        calt_stages.push("qs_namer_dot_word_start");
    }
    fea.push_str("\nfeature calt {\n");
    for name in &calt_stages {
        let _ = writeln!(fea, "    lookup {name};");
    }
    fea.push_str("} calt;\n");
    for (feature, _) in &marker_features {
        let _ = write!(
            fea,
            "\nfeature {feature} {{\n    lookup qs_{feature}_marker;\n}} {feature};\n"
        );
    }
    if ss10.is_empty() {
        fea.push_str("\n# ss10 input substitution skipped: no ss10 copy inventory supplied.\n");
    } else {
        fea.push_str("\nfeature ss10 {\n    lookup qs_ss10_isolated_input;\n} ss10;\n");
    }
    for (feature, _) in &cosmetic_lines {
        let _ = write!(
            fea,
            "\nfeature {feature} {{\n    lookup qs_{feature}_cosmetic;\n}} {feature};\n"
        );
    }

    let mut named: HashSet<String> = HashSet::default();
    named.extend(lock_inputs.iter().cloned());
    named.extend(lock_outputs.iter().cloned());
    named.extend(marker_glyphs.iter().map(|(glyph, _)| glyph.clone()));
    named.extend(named_records.map(|(_, record)| record.name.clone()));
    named.extend(markers.runes.iter().map(|rune| (*rune).to_owned()));
    named.extend(ss10.iter().map(|(_, copy)| copy.clone()));
    for (_, pairs) in &cosmetic_lines {
        named.extend(pairs.iter().map(|(_, copy)| copy.clone()));
    }
    let named_ids: HashSet<u32> = named.iter().map(|name| labels.intern(name)).collect();
    let mut locked_ids: HashSet<u32> = named
        .iter()
        .filter(|name| name.contains(LOCKED_SUFFIX))
        .map(|name| labels.intern(name))
        .collect();
    locked_ids.extend(lock_outputs.iter().map(|name| labels.intern(name)));
    let lock_input_ids: HashSet<u32> = lock_inputs.iter().map(|name| labels.intern(name)).collect();
    let boundary_ids: Vec<u32> = BOUNDARY_GLYPHS
        .iter()
        .map(|name| labels.intern(name))
        .collect();
    let mut allowed: HashSet<&str> = HashSet::default();
    let guard_line = format!("ignore sub {dot}' {ZWNJ_GLYPH};");
    allowed.insert(&guard_line);
    allowed.extend(formation.ignores.iter().map(String::as_str));
    if let Some(ignore) = &midword_ignore {
        allowed.insert(ignore);
    }
    assert_invariants(
        labels,
        &fold,
        &Checked {
            named: &named_ids,
            locked: &locked_ids,
            boundary: &boundary_ids,
            lock_inputs: &lock_input_ids,
        },
        &fea,
        &allowed,
        tables,
    )?;
    assert_no_lookahead_gap(labels, &fold, tables)?;

    let mut named_glyphs: Vec<String> = named.into_iter().collect();
    named_glyphs.sort_unstable();
    let plan = GsubPlan {
        fea,
        rule_count: fold.order.len(),
        marker_glyphs,
        locked_glyphs: lock_inputs
            .iter()
            .map(|raw| (locked(raw), raw.clone()))
            .collect(),
        named_glyphs,
        ss10_input: ss10.clone(),
        guarded_rows: formation.rows,
        plain: formation.pairs,
        marker_lines: marker_pairs,
        namer_dot_stage,
        namer_midword: if midword_ignore.is_some() {
            midword
        } else {
            Vec::new()
        },
        calt_stages,
        cosmetic_lines,
    };
    Ok((plan, fold))
}

/// The glyph sets the checks read, as label integers.
struct Checked<'c> {
    named: &'c HashSet<u32>,
    locked: &'c HashSet<u32>,
    boundary: &'c [u32],
    lock_inputs: &'c HashSet<u32>,
}

fn sorted_names(labels: &Labels, ids: impl IntoIterator<Item = u32>) -> Vec<String> {
    let mut names: Vec<String> = ids
        .into_iter()
        .map(|id| labels.name(id).to_owned())
        .collect();
    names.sort_unstable();
    names.dedup();
    names
}

/// How a refusal names a row: the input, the outcome and the table rules the row folds, `<configuration>#<rule index>`.
fn rule_label(labels: &Labels, row: &Folded, tables: &[ConfigTable<'_>]) -> String {
    let sources: Vec<String> = row
        .sources
        .iter()
        .map(|(position, index)| format!("{}#{index}", tables[*position].config))
        .collect();
    let mut label = format!("{} -> {}", labels.name(row.input), labels.name(row.outcome));
    if !sources.is_empty() {
        let _ = write!(label, " (from {})", sources.join("; "));
    }
    label
}

/// The checks of the glyphs the rows name and of the `ignore sub` lines, over the rows in fold order, then the check that no rule can match across a ZWNJ, over them in the shipped order. That check holds because every rule's input is a lock input or a lock output, every lookahead member is a boundary glyph or a lock input, a rule whose input is a lock output has no backtrack unless it names `uni200C`, and every class that names `space` or `periodcentered` names `uni200C` too.
fn assert_invariants(
    labels: &Labels,
    fold: &Fold,
    checked: &Checked<'_>,
    fea: &str,
    allowed: &HashSet<&str>,
    tables: &[ConfigTable<'_>],
) -> Result<(), String> {
    for row in &fold.rows {
        for slot in row.slots[1..].iter().flatten() {
            let leaked: Vec<u32> = slot
                .iter()
                .copied()
                .filter(|member| checked.locked.contains(member))
                .collect();
            if !leaked.is_empty() {
                return Err(format!(
                    "locked copy or ZWNJ lock output in a raw lookahead class: {}",
                    repr_list(&sorted_names(labels, leaked))
                ));
            }
        }
    }
    let mut missing: Vec<u32> = Vec::new();
    for row in &fold.rows {
        for id in [row.input, row.outcome] {
            if !checked.named.contains(&id) {
                missing.push(id);
            }
        }
        for slot in row.slots.iter().flatten() {
            for member in slot.iter() {
                if !checked.named.contains(member) && !checked.boundary.contains(member) {
                    missing.push(*member);
                }
            }
        }
    }
    if !missing.is_empty() {
        return Err(format!(
            "rules name glyphs outside the planned glyph set: {}",
            repr_list(&sorted_names(labels, missing))
        ));
    }
    let leaked: Vec<&str> = fea
        .split('\n')
        .filter(|line| {
            line.contains("ignore sub")
                && !allowed.contains(line.split('#').next().unwrap_or("").trim())
        })
        .take(3)
        .collect();
    if !leaked.is_empty() {
        return Err(format!(
            "selection-semantics ignore sub leaked into the emitted FEA: {}",
            repr_list(&leaked)
        ));
    }
    let zwnj = labels.get(ZWNJ_GLYPH);
    let space_like: Vec<u32> = ["space", "periodcentered"]
        .iter()
        .filter_map(|name| labels.get(name))
        .collect();
    for &at in &fold.order {
        let row = &fold.rows[at];
        let names_zwnj = |members: &[u32]| zwnj.is_some_and(|id| members.contains(&id));
        for (slot_name, members) in std::iter::once(("its backtrack".to_owned(), &row.slots[0]))
            .chain(
                row.slots[1..]
                    .iter()
                    .enumerate()
                    .map(|(depth, slot)| (format!("its lookahead slot {}", depth + 1), slot)),
            )
        {
            let members = members.as_deref().unwrap_or(&[]);
            let bare = sorted_names(
                labels,
                members
                    .iter()
                    .copied()
                    .filter(|member| space_like.contains(member)),
            );
            if !bare.is_empty() && !names_zwnj(members) {
                return Err(format!(
                    "settlement rule {}: {slot_name} names {} but not uni200C, so HarfBuzz skips a ZWNJ there and tries the slot on the {} after it, across the ZWNJ — name uni200C in every class that names a boundary glyph, so that a ZWNJ there is matched rather than skipped",
                    rule_label(labels, row, tables),
                    bare.join(" and "),
                    bare[0]
                ));
            }
        }
        for (depth, slot) in row.slots[1..].iter().enumerate() {
            let members = slot.as_deref().unwrap_or(&[]);
            let unlocked = sorted_names(
                labels,
                members.iter().copied().filter(|member| {
                    !checked.boundary.contains(member) && !checked.lock_inputs.contains(member)
                }),
            );
            if !unlocked.is_empty() {
                let mut shown = unlocked
                    .iter()
                    .take(5)
                    .cloned()
                    .collect::<Vec<_>>()
                    .join(", ");
                if unlocked.len() > 5 {
                    let _ = write!(shown, " and {} more", unlocked.len() - 5);
                }
                return Err(format!(
                    "settlement rule {}: its lookahead slot {} names {shown}, which the ZWNJ lock does not replace, so it can follow a ZWNJ raw and a class that names it can match it across a skipped ZWNJ — {LOCK_CLASS_FAULT}",
                    rule_label(labels, row, tables),
                    depth + 1
                ));
            }
        }
        if checked.locked.contains(&row.input) {
            if let Some(backtrack) = &row.slots[0]
                && !names_zwnj(backtrack)
            {
                return Err(format!(
                    "settlement rule {}: its input is a ZWNJ lock output, which always follows a ZWNJ, and its backtrack does not name uni200C, so HarfBuzz skips that ZWNJ and tries the backtrack on the glyph before it, across the ZWNJ — the crate files a lock output's rows with the ZWNJ as their only left, so its rules carry no backtrack, and one here is a fault in the crate's enumeration or its fold",
                    rule_label(labels, row, tables)
                ));
            }
        } else if !checked.lock_inputs.contains(&row.input) {
            return Err(format!(
                "settlement rule {}: its input is neither a ZWNJ lock input nor a lock output, so it follows a ZWNJ raw, where HarfBuzz tries a backtrack of its rules on the glyph before the ZWNJ and the tables' rows for it sit under a lock output the font never makes — {LOCK_CLASS_FAULT}",
                rule_label(labels, row, tables)
            ));
        }
    }
    Ok(())
}

/// Refuses a rule that sets a lookahead slot past one it leaves free. A rule's line lists the classes of its set slots one after another, so the font would read the class past the gap one letter too early.
fn assert_no_lookahead_gap(
    labels: &Labels,
    fold: &Fold,
    tables: &[ConfigTable<'_>],
) -> Result<(), String> {
    let set = |slot: &Option<Box<[u32]>>| slot.as_ref().is_some_and(|members| !members.is_empty());
    for &at in &fold.order {
        let row = &fold.rows[at];
        let lookahead = &row.slots[1..];
        if let Some(free) =
            (1..lookahead.len()).find(|&slot| set(&lookahead[slot]) && !set(&lookahead[slot - 1]))
        {
            return Err(format!(
                "settlement rule {}: its lookahead slot {} is set and slot {free} is free, and the font's rule lists its set slots one after another, so it would read slot {}'s class at slot {free} — a fault in the crate's enumeration or its fold, not in a rune",
                rule_label(labels, row, tables),
                free + 1,
                free + 1
            ));
        }
    }
    Ok(())
}

/// A settlement row as the plan holds it: the input, the backtrack as a sorted set or `None`, the lookahead slots that are not empty as sorted sets in slot order, and the outcome.
pub fn plan_row(labels: &Labels, row: &Folded) -> (Option<Vec<String>>, Vec<Vec<String>>) {
    let set = |members: &[u32]| sorted_names(labels, members.iter().copied());
    (
        row.slots[0].as_deref().map(set),
        row.slots[1..]
            .iter()
            .flatten()
            .map(|slot| set(slot))
            .collect(),
    )
}

/// The sorted class tokens of every HarfBuzz-facing shape in the plan, which `behavior_classes.json` lists and the conformance sweep's and the deep sweep's keys hash (`artifact_cycle.deep_sweep_skip_lines`), or a refusal naming a shape the enumeration gives no token, so that a shape no token covers fails the build instead of leaving those keys where they were. A token names a shape (a slot count, a guard row's arity, a ZWNJ in a backtrack, a locked input, rows of several families, so falling through a `subtable;` break), never a rule.
pub fn behavior_classes(
    labels: &Labels,
    plan: &GsubPlan,
    fold: &Fold,
) -> Result<Vec<String>, String> {
    // Every field of the plan is named here, none left to `..`, so a field added to `GsubPlan` does not compile until this enumeration decides what shape it gives HarfBuzz and its token, or that it gives none: a shape no token covers would leave the conformance sweep's and the deep sweep's keys where they were. The fields bound to `_` give no shape of their own: the text is what the structured fields describe, the count is the fold's rows, which `fold` gives, and the marker copies, the lock outputs and the planned names are glyph sets the marker lines, the fold's locked inputs and the rows name.
    let GsubPlan {
        fea: _,
        rule_count: _,
        marker_glyphs: _,
        locked_glyphs: _,
        named_glyphs: _,
        ss10_input,
        guarded_rows,
        plain,
        marker_lines,
        namer_dot_stage,
        namer_midword,
        calt_stages,
        cosmetic_lines,
    } = plan;
    let mut tokens: Vec<String> = Vec::new();
    if !ss10_input.is_empty() {
        tokens.push("ss10-input".to_owned());
    }
    if !cosmetic_lines.is_empty() {
        tokens.push("cosmetic-substitution".to_owned());
    }
    for sequence in plain
        .iter()
        .map(|(sequence, _)| sequence)
        .chain(guarded_rows.iter().map(|row| &row.sequence))
    {
        if sequence.len() < 2 {
            return Err(format!(
                "formation row with fewer than two components: {} — teach behavior_classes what that shape asks of the shaper",
                repr_texts(sequence)
            ));
        }
        tokens.push(format!("formation:{}", sequence.len()));
    }
    for row in guarded_rows {
        let depth = row.lookahead.len();
        let sequence = repr_texts(&row.sequence);
        match (&row.ligature, depth) {
            (None, 1 | 2) => tokens.push(format!("guard-ignore:{depth}-slot")),
            (None, _) => {
                return Err(format!(
                    "guard ignore row over {depth} lookahead slots: {sequence} — the guard emits one- and two-slot rows only"
                ));
            }
            (Some(_), 0) => tokens.push("guard-form:fallback".to_owned()),
            (Some(_), 1) => {
                if row.lookahead[0] != [ZWNJ_GLYPH] {
                    return Err(format!(
                        "one-slot forming row over {}: {sequence} — the guard forms at one slot only against an explicit ZWNJ",
                        repr_list(&row.lookahead[0])
                    ));
                }
                tokens.push("guard-form:zwnj".to_owned());
            }
            (Some(_), 2) => tokens.push("guard-form:2-slot".to_owned()),
            (Some(_), _) => {
                return Err(format!(
                    "forming row over {depth} lookahead slots: {sequence} — the guard emits at most two"
                ));
            }
        }
    }
    for (feature, _) in marker_lines {
        tokens.push(format!("marker-rename:{feature}"));
    }
    let zwnj = labels.get(ZWNJ_GLYPH);
    let mut families: HashSet<&str> = HashSet::default();
    for &at in &fold.order {
        let row = &fold.rows[at];
        let depth = row.slots[1..].iter().flatten().count();
        tokens.push(format!(
            "settle:bk{}-la{depth}",
            u8::from(row.slots[0].is_some())
        ));
        let names_zwnj = |members: &[u32]| zwnj.is_some_and(|id| members.contains(&id));
        if row.slots[0].as_deref().is_some_and(names_zwnj) {
            tokens.push("settle:zwnj-in-backtrack".to_owned());
        }
        if row.slots[1..].iter().flatten().any(|slot| names_zwnj(slot)) {
            tokens.push("settle:zwnj-in-lookahead".to_owned());
        }
        let input = labels.name(row.input);
        if input.contains(LOCKED_SUFFIX) {
            tokens.push("settle:locked-input".to_owned());
        }
        families.insert(family_of(input));
    }
    if families.len() > 1 {
        tokens.push("settle:cross-subtable".to_owned());
    }
    if namer_dot_stage.is_some() {
        tokens.push("namer-dot".to_owned());
        if !namer_midword.is_empty() {
            tokens.push("namer-dot:midword-backtrack".to_owned());
            tokens.push("namer-dot:zwnj-in-backtrack".to_owned());
        }
    }
    for name in calt_stages {
        if !CALT_STAGES.contains(name) {
            return Err(format!(
                "calt stage under an unknown name: {name} — teach behavior_classes what that lookup asks of the shaper"
            ));
        }
    }
    tokens.sort_unstable();
    tokens.dedup();
    Ok(tokens)
}

/// The shipped order as a settlement TSV the kernel reads (`artifacts::read_settlement_tsv`), which a build's walks hand `replay-emitted` ([`crate::table_gates`]): one line a row in the order it ships, its slots as the renamed labels in the rule's own order, its provenance the table rules it folds as `<configuration>#<rule index>`.
pub fn emitted_order_tsv(labels: &Labels, fold: &Fold, tables: &[ConfigTable<'_>]) -> String {
    // The text's length to within the digits of the rule indexes, so the text is allocated once.
    let length: usize = fold
        .rows
        .iter()
        .map(|row| {
            let slots: usize = row
                .slots
                .iter()
                .map(|slot| {
                    slot.as_deref().map_or(1, |members| {
                        members
                            .iter()
                            .map(|member| labels.name(*member).len() + 1)
                            .sum()
                    })
                })
                .sum();
            let sources: usize = row
                .sources
                .iter()
                .map(|(position, _)| tables[*position].config.len() + 24)
                .sum();
            labels.name(row.input).len() + labels.name(row.outcome).len() + slots + sources + 16
        })
        .sum();
    let mut out = String::with_capacity(length + 128);
    let _ = writeln!(out, "# settlement table, config {EMITTED_ORDER_CONFIG}");
    out.push_str(
        "input\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\n",
    );
    for &at in &fold.order {
        let row = &fold.rows[at];
        out.push_str(labels.name(row.input));
        for slot in &row.slots {
            out.push('\t');
            match slot {
                None => out.push('-'),
                Some(members) => {
                    for (position, member) in members.iter().enumerate() {
                        if position > 0 {
                            out.push(' ');
                        }
                        out.push_str(labels.name(*member));
                    }
                }
            }
        }
        out.push('\t');
        out.push_str(labels.name(row.outcome));
        out.push_str(if row.joint { "\tjoint\t" } else { "\t-\t" });
        for (number, (position, index)) in row.sources.iter().enumerate() {
            if number > 0 {
                out.push_str("; ");
            }
            let _ = write!(out, "{}#{index}", tables[*position].config);
        }
        out.push('\n');
    }
    out
}

/// One configuration's label context for `replay-emitted` (`shipped_order::read_context`), its renames, its deep classes and the labels foreign to it, each kind sorted: a `rename` record for each raw label the configuration's marker renaming changes, a `class` record for each deep class of its table's rows with its raw members, and a `foreign` record for each label the shipped lookup can name that the configuration's stream never carries, every marker rune's bare glyph and marker copies that stand for another subset of its marker features than the configuration sets, with their locked copies. The walk never reads a foreign label as a continuation of an open slot, and refuses a row that carries one. The table [`EVERY_SET`] names a letter's sets in its raw labels, so its renames are those labels' ([`Markers::every_set_renames`]), and no label is foreign to it.
pub fn emitted_context_tsv(markers: &Markers<'_>, config: &str, shipping: &Shipping) -> String {
    let every_set = config == EVERY_SET;
    let features = config_features(config);
    let mut renames = if every_set {
        markers.every_set_renames()
    } else {
        markers.renames(&features)
    };
    renames.sort();
    let mut out = String::new();
    for (raw, copy) in &renames {
        let _ = writeln!(out, "rename\t{raw}\t{copy}");
    }
    let mut classes: Vec<(&str, &[String])> = Vec::new();
    for (token, members) in &shipping.deep_classes {
        match classes.iter_mut().find(|(held, _)| *held == token) {
            Some(slot) => slot.1 = members,
            None => classes.push((token, members)),
        }
    }
    classes.sort_by(|left, right| left.0.cmp(right.0));
    for (token, members) in classes {
        let _ = writeln!(out, "class\t{token}\t{}", members.join(" "));
    }
    let mut foreign: Vec<String> = Vec::new();
    for rune in &markers.runes {
        let relevant = markers.of(rune);
        if every_set || relevant.is_empty() {
            continue;
        }
        let own: Vec<&String> = relevant
            .iter()
            .filter(|feature| features.contains(&feature.as_str()))
            .collect();
        let states =
            std::iter::once(((*rune).to_owned(), Vec::new())).chain(marker_states(rune, relevant));
        for (glyph, state) in states {
            if state.iter().collect::<Vec<_>>() != own {
                foreign.push(locked(&glyph));
                foreign.push(glyph);
            }
        }
    }
    foreign.sort_unstable();
    foreign.dedup();
    for label in foreign {
        let _ = writeln!(out, "foreign\t{label}");
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_label_is_made_fea_safe() {
        assert_eq!(fea_safe("qsTea.ss03_ss05"), "qsTea.ss03_ss05");
        assert_eq!(fea_safe("qsTea.en-y5.ex-ext-1"), "qsTea.en_y5.ex_ext_1");
        assert_eq!(fea_safe("qsTea@ss03"), "qsTea_ss03");
    }

    #[test]
    fn a_configuration_s_features_are_its_name_less_default() {
        assert_eq!(config_features("default"), Vec::<&str>::new());
        assert_eq!(config_features("ss05+ss03"), ["ss03", "ss05"]);
    }

    #[test]
    fn a_marker_tag_is_spelled_as_the_copy_it_names() {
        assert_eq!(Renamer::spell("qsTea@"), "qsTea");
        assert_eq!(Renamer::spell("qsTea@ss05_ss03"), "qsTea.ss03_ss05");
        assert_eq!(Renamer::spell("qsTea.noentry@ss03"), "qsTea.ss03.noentry");
    }

    /// A class of one member is the member; a class is named once for its sorted members, and a hint already taken gets a numbered suffix.
    #[test]
    fn classes_are_named_once_for_their_members() {
        let mut labels = Labels::default();
        let [a, b, c] = ["qsIt", "qsMay", "qsTea"].map(|name| labels.intern(name));
        let mut classes = Classes::default();
        assert_eq!(classes.reference(&labels, &[c], "s_x_bk0"), "qsTea");
        assert_eq!(classes.reference(&labels, &[c, a], "s_x_bk0"), "@s_x_bk0");
        assert_eq!(classes.reference(&labels, &[a, c], "other"), "@s_x_bk0");
        assert_eq!(classes.reference(&labels, &[a, b], "s_x_bk0"), "@s_x_bk0_1");
        assert_eq!(
            classes.definitions,
            ["@s_x_bk0 = [qsIt qsTea];", "@s_x_bk0_1 = [qsIt qsMay];"]
        );
    }

    fn rule(
        labels: &mut Labels,
        input: &str,
        backtrack: &[&str],
        look1: &[&str],
        outcome: &str,
    ) -> crate::tables::Rule {
        let slot = |labels: &mut Labels, members: &[&str]| {
            (!members.is_empty()).then(|| members.iter().map(|name| labels.intern(name)).collect())
        };
        crate::tables::Rule {
            input: labels.intern(input),
            slots: [
                slot(labels, backtrack),
                slot(labels, look1),
                None,
                None,
                None,
            ],
            outcome: labels.intern(outcome),
            provenance: vec![labels.intern("p.yaml:prefer[0]")].into_boxed_slice(),
            joint: false,
        }
    }

    /// A rule two configurations share is one row naming both; each input's rows ship with the backtrack rules first, grouped by family in the order the families first appear; and the shipped order's text names each row's sources. A bucket, a fold order or an outcome the fold cannot ship is refused with its message.
    #[test]
    fn the_fold_ships_each_window_once_in_the_shipped_order() {
        let index = crate::fixture::index();
        let markers = Markers::new(View::new(&index));
        let mut labels = Labels::default();
        let default = Shipping {
            rules: vec![
                rule(&mut labels, "qsNo", &[], &["qsMay"], "qsNo.bare"),
                rule(&mut labels, "qsNo", &["qsMay.loop"], &[], "qsNo.bare.en-y0"),
                rule(&mut labels, "qsMay", &[], &[], "qsMay.loop"),
            ],
            fold_order: vec!["default".to_owned(), "ss09".to_owned()],
            buckets: vec![3, 1, 3],
            deep_classes: Vec::new(),
        };
        let cosmetic = Shipping {
            rules: vec![rule(&mut labels, "qsNo", &[], &["qsMay"], "qsNo.bare")],
            ..Shipping::default()
        };
        let early = HashSet::default();
        let tables = [
            ConfigTable {
                config: "ss09",
                shipping: &cosmetic,
            },
            ConfigTable {
                config: "default",
                shipping: &default,
            },
        ];
        let folded = fold(&mut labels, &markers, Rules::Folded(&tables), &early).expect("folds");
        assert_eq!(folded.rows.len(), 3);
        assert_eq!(folded.rows[0].sources, [(1, 0), (0, 0)]);
        assert_eq!(folded.order, [1, 0, 2]);
        assert_eq!(
            emitted_order_tsv(&labels, &folded, &tables),
            "# settlement table, config emitted\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\nqsNo\tqsMay.loop\t-\t-\t-\t-\tqsNo.bare.en-y0\t-\tdefault#1\nqsNo\t-\tqsMay\t-\t-\t-\tqsNo.bare\t-\tdefault#0; ss09#0\nqsMay\t-\t-\t-\t-\t-\tqsMay.loop\t-\tdefault#2\n"
        );

        let mut wrong = Shipping {
            rules: default.rules.clone(),
            fold_order: default.fold_order.clone(),
            buckets: vec![3, 3, 3],
            deep_classes: Vec::new(),
        };
        let refusal = |labels: &mut Labels, wrong: &Shipping| {
            let tables = [
                ConfigTable {
                    config: "default",
                    shipping: wrong,
                },
                ConfigTable {
                    config: "ss09",
                    shipping: &cosmetic,
                },
            ];
            fold(labels, &markers, Rules::Folded(&tables), &early)
                .err()
                .expect("refused")
        };
        assert_eq!(
            refusal(&mut labels, &wrong),
            "default: rule 1 for qsNo sorts into bucket 1 here, but the crate's exchange placed it in bucket 3; `bucket` in engine/kernel-rs/src/crossconfig.rs and `sort_key` in engine/build-rs/src/emit_gsub.rs disagree"
        );
        wrong.buckets = default.buckets.clone();
        wrong.fold_order = vec!["ss09".to_owned(), "default".to_owned()];
        assert_eq!(
            refusal(&mut labels, &wrong),
            "default: the crate's exchange expects the fold to visit ['ss09', 'default'] in that order, but the emission visits ['default', 'ss09']; `Spellings::rank` in engine/kernel-rs/src/crossconfig.rs and `fold` in engine/build-rs/src/emit_gsub.rs disagree"
        );
        let conflicting = Shipping {
            rules: vec![rule(&mut labels, "qsNo", &[], &["qsMay"], "qsNo.flat")],
            ..Shipping::default()
        };
        let tables = [
            ConfigTable {
                config: "default",
                shipping: &default,
            },
            ConfigTable {
                config: "ss09",
                shipping: &conflicting,
            },
        ];
        assert_eq!(
            fold(&mut labels, &markers, Rules::Folded(&tables), &early)
                .err()
                .expect("refused"),
            "feature fold conflict at ('qsNo', None, ('qsMay',), None, None, None): qsNo.bare vs qsNo.flat — the marker encoding cannot express this"
        );
    }

    /// The table `every-set` ships with every label that names a letter's sets spelled as its marker copy, its rules sorted as a configuration's are, a rule whose lookahead names a copy ahead of one that names bare letters alone. It is refused without the order it was written for: another name, a fold order that is not its own name alone, a missing bucket or a bucket the sort disagrees with. It is refused for sets the spec gives no copy for, in any slot, in words that name the letter and its sets, and among the configurations' tables.
    #[test]
    fn the_every_set_table_ships_alone_with_its_order_checked() {
        let index = mini();
        let markers = Markers::new(View::new(&index));
        let mut labels = Labels::default();
        let mut early: HashSet<u32> = HashSet::default();
        for (glyph, _) in markers.lookups().glyphs {
            early.insert(labels.intern(&glyph));
        }
        let rules = vec![
            rule(&mut labels, "qsMay", &[], &["qsPea"], "qsMay.loop"),
            rule(
                &mut labels,
                "qsMay",
                &[],
                &["qsTea", "qsTea@ss03_ss05"],
                "qsMay.loop.ex-y5",
            ),
            rule(&mut labels, "qsTea@ss03.noentry", &[], &[], "qsTea.half"),
            rule(&mut labels, "qsTea", &["qsMay.loop"], &[], "qsTea.full"),
        ];
        let whole = || Shipping {
            rules: rules.clone(),
            fold_order: vec![EVERY_SET.to_owned()],
            buckets: vec![3, 2, 3, 1],
            deep_classes: Vec::new(),
        };
        let folded = |labels: &mut Labels, config: &str, shipping: &Shipping| {
            let table = ConfigTable { config, shipping };
            fold(labels, &markers, Rules::EverySet(&table), &early)
        };
        let ships = folded(&mut labels, EVERY_SET, &whole()).expect("folds");
        assert_eq!(ships.order, [1, 0, 2, 3]);
        let names = |ids: &[u32]| -> Vec<String> {
            ids.iter().map(|id| labels.name(*id).to_owned()).collect()
        };
        assert_eq!(
            names(ships.rows[1].slots[1].as_deref().expect("a slot")),
            ["qsTea", "qsTea.ss03_ss05"]
        );
        assert_eq!(names(&[ships.rows[2].input]), ["qsTea.ss03.noentry"]);
        assert_eq!(names(&[ships.rows[3].input]), ["qsTea"]);

        let mut refusal = |config: &str, edit: &dyn Fn(&mut Shipping, &mut Labels)| {
            let mut shipping = whole();
            edit(&mut shipping, &mut labels);
            folded(&mut labels, config, &shipping)
                .err()
                .expect("refused")
        };
        assert_eq!(
            refusal("ss03+ss04+ss05+ss07", &|_, _| {}),
            "every-set: the table given for it is ss03+ss04+ss05+ss07's"
        );
        assert_eq!(
            refusal(EVERY_SET, &|table, _| table.fold_order.clear()),
            "every-set: the table's fold order is [], and it ships alone, so its fold order is ['every-set']"
        );
        assert_eq!(
            refusal(EVERY_SET, &|table, _| table.buckets.clear()),
            "every-set: the table carries 0 rule buckets for 4 rules"
        );
        assert_eq!(
            refusal(EVERY_SET, &|table, _| table.buckets[1] = 3),
            "every-set: rule 1 for qsMay sorts into bucket 2 here, but the table placed it in bucket 3; `bucket` in engine/kernel-rs/src/crossconfig.rs and `sort_key` in engine/build-rs/src/emit_gsub.rs disagree"
        );
        let tea = "every-set: the rule for qsMay names qsTea with the sets ['ss05', 'ss03'] on, and qsTea has a copy for each combination of ['ss02', 'ss03', 'ss05'], its sets in that order";
        for slot in 0..5 {
            assert_eq!(
                refusal(EVERY_SET, &|table, labels| {
                    let id = labels.intern("qsTea@ss05_ss03");
                    table.rules[0].slots[slot] = Some([id].into());
                }),
                tea,
                "slot {slot}"
            );
        }
        assert_eq!(
            refusal(EVERY_SET, &|table, labels| {
                table.rules[3].input = labels.intern("qsTea@ss04.noentry");
            }),
            "every-set: the rule for qsTea names qsTea with the sets ['ss04'] on, and qsTea has a copy for each combination of ['ss02', 'ss03', 'ss05'], its sets in that order"
        );
        assert_eq!(
            refusal(EVERY_SET, &|table, labels| {
                table.rules[2].outcome = labels.intern("qsPea@ss03");
            }),
            "every-set: the rule for qsTea.ss03.noentry names qsPea with the sets ['ss03'] on, and qsPea has no copy for any set"
        );
        for (label, letter) in [
            ("qsPea", "qsPea"),
            ("qsTea.noentry", "qsTea"),
            ("qsTea@ss03", "qsTea with the sets ['ss03'] on"),
            (
                "qsTea@ss03_ss05.noentry",
                "qsTea with the sets ['ss03', 'ss05'] on",
            ),
        ] {
            assert_eq!(
                refusal(EVERY_SET, &|table, labels| {
                    table.rules[0].outcome = labels.intern(label);
                }),
                format!(
                    "every-set: the rule for qsMay names {letter} as its outcome, where the letter has settled and is named by its stance"
                )
            );
            assert_eq!(
                refusal(EVERY_SET, &|table, labels| {
                    table.rules[3].slots[0] = Some([labels.intern(label)].into());
                }),
                format!(
                    "every-set: the rule for qsTea names {letter} before it, where the letter has settled and is named by its stance"
                )
            );
        }

        let whole = whole();
        let tables = [ConfigTable {
            config: EVERY_SET,
            shipping: &whole,
        }];
        assert!(
            fold(&mut labels, &markers, Rules::Folded(&tables), &early)
                .err()
                .expect("refused")
                .starts_with("every-set is among the configurations' tables")
        );
    }

    /// Over the pipeline's mini fixture (`tests/fixtures/mini-spec.json`, `fixtures.mini_spec()`'s dump), the guard splits ·Day+Utter's formation into every kind of row (·Low blocks before everything, ·Tea before ·Tea alone, and ·See before every boundary and every letter but ·Low), and ·Tea+Oy forms plainly.
    #[test]
    fn formation_follows_the_guard() {
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        let index = SpecIndex::new(ams_kernel::parse::parse_spec(&text).expect("parses"));
        let mut labels = Labels::default();
        let mut classes = Classes::default();
        let formation = formation(
            View::new(&index),
            &mut labels,
            &mut classes,
            &mut guard_verdicts(&index),
        )
        .expect("formed");
        assert_eq!(
            formation.guarded,
            [
                "    sub qsDay' qsUtter' uni200C by qsDay_qsUtter;",
                "    sub qsDay' qsUtter' qsTea uni200C by qsDay_qsUtter;",
                "    ignore sub qsDay' qsUtter' qsSee uni200C;",
                "    sub qsDay' qsUtter' qsSee qsLow by qsDay_qsUtter;",
                "    ignore sub qsDay' qsUtter' qsLow;",
                "    ignore sub qsDay' qsUtter' qsTea qsTea;",
                "    ignore sub qsDay' qsUtter' qsSee;",
                "    sub qsDay' qsUtter' by qsDay_qsUtter;",
            ]
        );
        assert_eq!(formation.plain, ["    sub qsTea qsOy by qsTea_qsOy;"]);
        assert!(classes.definitions.is_empty());
        let rows: Vec<(Vec<Vec<&str>>, Option<&str>)> = formation
            .rows
            .iter()
            .map(|row| {
                assert_eq!(row.sequence, ["qsDay", "qsUtter"]);
                (
                    row.lookahead
                        .iter()
                        .map(|slot| slot.iter().map(String::as_str).collect())
                        .collect(),
                    row.ligature.as_deref(),
                )
            })
            .collect();
        let formed = Some("qsDay_qsUtter");
        assert_eq!(
            rows,
            [
                (vec![vec!["uni200C"]], formed),
                (vec![vec!["qsTea"], vec!["uni200C"]], formed),
                (vec![vec!["qsSee"], vec!["uni200C"]], None),
                (vec![vec!["qsSee"], vec!["qsLow"]], formed),
                (vec![vec!["qsLow"]], None),
                (vec![vec!["qsTea"], vec!["qsTea"]], None),
                (vec![vec!["qsSee"]], None),
                (vec![], formed),
            ]
        );
        assert_eq!(
            formation.ignores,
            [
                "ignore sub qsDay' qsUtter' qsSee uni200C;",
                "ignore sub qsDay' qsUtter' qsLow;",
                "ignore sub qsDay' qsUtter' qsTea qsTea;",
                "ignore sub qsDay' qsUtter' qsSee;",
            ]
        );
    }

    /// The followers are sorted with no repeat, and the mid-word row and the ZWNJ row ahead of it come only with mid-word glyphs.
    #[test]
    fn the_namer_dot_lookup_lowers_the_dot_before_its_followers() {
        let followers = vec![
            "qsTea.ss10".to_owned(),
            "qsIt".to_owned(),
            "qsIt".to_owned(),
        ];
        let plain = namer_dot_lookup(
            "periodcentered",
            "periodcentered.lowered",
            &followers,
            &[],
            "qs_",
        );
        assert_eq!(
            plain.lines,
            [
                "@qs_namer_short_followers = [qsIt qsTea.ss10];",
                "lookup qs_namer_dot_word_start {\n    ignore sub periodcentered' uni200C;\n    sub periodcentered' @qs_namer_short_followers by periodcentered.lowered;\n} qs_namer_dot_word_start;"
            ]
        );
        assert_eq!(plain.midword_ignore, None);
        let midword = vec!["a".to_owned(), "A".to_owned()];
        let junior = namer_dot_lookup(
            "periodcentered",
            "periodcentered.lowered",
            &followers,
            &midword,
            "",
        );
        assert_eq!(
            junior.lines,
            [
                "@namer_short_followers = [qsIt qsTea.ss10];",
                "@namer_midword = [A a];",
                "lookup namer_dot_word_start {\n    ignore sub periodcentered' uni200C;\n    sub uni200C periodcentered' @namer_short_followers by periodcentered.lowered;\n    ignore sub @namer_midword periodcentered' @namer_short_followers;\n    sub periodcentered' @namer_short_followers by periodcentered.lowered;\n} namer_dot_word_start;"
            ]
        );
        assert_eq!(junior.name, "namer_dot_word_start");
        assert_eq!(
            junior.midword_ignore.as_deref(),
            Some("ignore sub @namer_midword periodcentered' @namer_short_followers;")
        );
    }

    /// The pipeline's mini fixture (`tests/fixtures/mini-spec.json`, `fixtures.mini_spec()`'s dump).
    fn mini() -> SpecIndex {
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        SpecIndex::new(ams_kernel::parse::parse_spec(&text).expect("parses"))
    }

    /// A rule with every slot given, an empty list for `None`.
    fn full_rule(
        labels: &mut Labels,
        input: &str,
        slots: [&[&str]; 5],
        outcome: &str,
        provenance: &str,
        joint: bool,
    ) -> crate::tables::Rule {
        let mut held: [Option<Box<[u32]>>; 5] = Default::default();
        for (slot, members) in held.iter_mut().zip(slots) {
            *slot = (!members.is_empty())
                .then(|| members.iter().map(|name| labels.intern(name)).collect());
        }
        crate::tables::Rule {
            input: labels.intern(input),
            slots: held,
            outcome: labels.intern(outcome),
            provenance: vec![labels.intern(provenance)].into_boxed_slice(),
            joint,
        }
    }

    fn plain_record(name: &str) -> ams_kernel::kern_input::GlyphRecord {
        ams_kernel::kern_input::GlyphRecord {
            name: name.to_owned(),
            bitmap: vec!["#".to_owned()],
            y_offset: 0,
            entry: None,
            exit: None,
            entry_curs_only: None,
            advance_width: None,
            exit_ink_y: None,
            convention_exempt: Vec::new(),
            safety_checks: Vec::new(),
            provenance: String::new(),
        }
    }

    /// The hand tables' glyphs: eleven of the mini fixture's cells, each named by its label.
    fn hand_minted(view: View<'_>) -> Minted {
        let cells = [
            ("qsIt", "sole", None, None, ""),
            ("qsIt", "sole", None, Some("baseline"), ""),
            ("qsIt", "sole", Some("x-height"), Some("baseline"), ""),
            ("qsTea", "full", None, None, ""),
            ("qsTea", "half", None, Some("x-height"), ""),
            ("qsMay", "loop", None, Some("x-height"), ""),
            ("qsMay", "loop", Some("baseline"), Some("x-height"), ""),
            ("qsOy", "sole", None, None, ""),
            ("qsTea_qsOy", "sole", None, Some("baseline"), ""),
            ("qsTea", "full", None, None, "locked"),
            ("qsPea", "full", Some("y6"), None, ""),
        ];
        let cells = cells
            .iter()
            .map(|(rune, stance, entry, exit, adjustment)| {
                let mut cell = crate::view::cell(rune, stance, *entry, *exit);
                if !adjustment.is_empty() {
                    cell.adjustments.push((*adjustment).to_owned());
                }
                let label = view.label(&cell).expect("a label");
                (cell, plain_record(&label))
            })
            .collect();
        Minted {
            cells,
            ..Minted::default()
        }
    }

    /// The hand tables' rules, one configuration's: two with a lookahead (one naming a boundary class), a joint backtrack rule, and a marker copy's rule.
    fn hand_rules(labels: &mut Labels) -> Shipping {
        let none: &[&str] = &[];
        Shipping {
            rules: vec![
                full_rule(
                    labels,
                    "qsIt",
                    [none, &["qsMay"], &["uni200C", "space"], none, none],
                    "qsIt.sole.ex-y0",
                    "p1",
                    false,
                ),
                full_rule(
                    labels,
                    "qsIt",
                    [none, &["qsMay"], none, none, none],
                    "qsIt.sole.ex-y0",
                    "p1",
                    false,
                ),
                full_rule(
                    labels,
                    "qsMay",
                    [&["qsIt.sole.ex-y0"], none, none, none, none],
                    "qsMay.loop.en-y0.ex-y5",
                    "p2",
                    true,
                ),
                full_rule(
                    labels,
                    "qsTea.ss03",
                    [&["qsMay.loop.en-y0.ex-y5"], none, none, none, none],
                    "qsTea.half.ex-y5",
                    "p3",
                    false,
                ),
            ],
            ..Shipping::default()
        }
    }

    /// The emission over one configuration's `shipping`.
    fn hand_emit(
        index: &SpecIndex,
        labels: &mut Labels,
        shipping: &Shipping,
        minted: &Minted,
        midword: &[String],
    ) -> Result<(GsubPlan, Fold), Failure> {
        let view = View::new(index);
        let markers = Markers::new(view);
        let tables = [ConfigTable {
            config: "default",
            shipping,
        }];
        emit(
            view,
            index,
            labels,
            &Inputs {
                rules: Rules::Folded(&tables),
                minted,
                midword,
                markers: &markers,
            },
        )
    }

    /// The behavior classes the hand tables' emission enumerates ([`behavior_classes`]), one token a rule shape they hold.
    const HAND_TOKENS: [&str; 16] = [
        "formation:2",
        "guard-form:2-slot",
        "guard-form:fallback",
        "guard-form:zwnj",
        "guard-ignore:1-slot",
        "guard-ignore:2-slot",
        "marker-rename:ss02",
        "marker-rename:ss03",
        "marker-rename:ss04",
        "marker-rename:ss05",
        "namer-dot",
        "settle:bk0-la1",
        "settle:bk0-la2",
        "settle:bk1-la0",
        "settle:cross-subtable",
        "settle:zwnj-in-lookahead",
    ];

    /// Over the hand-made tables the feature text is its golden (`tests/golden/emit/units/hand.fea`, which `AMS_BLESS_GOLDEN=1` writes again): the stages in definition order, the composite marker lookups, the ZWNJ lock's classes, a `subtable;` between each two families, the joint row's comment, and the namer dot before the Short letters' cells with no mid-word row; and its behavior classes are exactly [`HAND_TOKENS`].
    #[test]
    fn the_hand_tables_emit_the_golden_text() {
        let index = mini();
        let view = View::new(&index);
        let mut labels = Labels::default();
        let shipping = hand_rules(&mut labels);
        let minted = hand_minted(view);
        let (plan, fold) = hand_emit(&index, &mut labels, &shipping, &minted, &[]).expect("emits");
        let golden = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/golden/emit/units/hand.fea");
        if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
            std::fs::write(&golden, &plan.fea).expect("writable");
        }
        assert_eq!(
            plan.fea,
            std::fs::read_to_string(&golden).expect("the golden")
        );
        assert_eq!(plan.rule_count, 4);
        assert!(plan.fea.contains(
            "    sub qsIt.sole.ex-y0 qsMay' lookup qs_settle_outcome_0;  # joint row | p2\n"
        ));
        assert_eq!(plan.fea.matches("    subtable;").count(), 2);
        assert_eq!(
            plan.namer_dot_stage
                .as_ref()
                .map(|(_, _, followers)| followers.clone()),
            Some(vec![
                "qsIt.sole".to_owned(),
                "qsIt.sole.en-y5.ex-y0".to_owned(),
                "qsIt.sole.ex-y0".to_owned(),
                "qsOy.sole".to_owned()
            ])
        );
        assert!(plan.namer_midword.is_empty());
        assert_eq!(
            plan.locked_glyphs
                .iter()
                .find(|(locked, _)| locked == "qsTea.ss03.noentry"),
            Some(&("qsTea.ss03.noentry".to_owned(), "qsTea.ss03".to_owned()))
        );
        assert_eq!(
            behavior_classes(&labels, &plan, &fold).expect("classes"),
            HAND_TOKENS
        );
    }

    /// Mid-word glyphs add the namer dot's ZWNJ row and mid-word row between its guard and its lowering row, and their two tokens; ss10 copies add the ss10 input and its token.
    #[test]
    fn the_namer_dot_keeps_its_height_after_a_midword_glyph() {
        let index = mini();
        let view = View::new(&index);
        let mut labels = Labels::default();
        let shipping = hand_rules(&mut labels);
        let minted = hand_minted(view);
        let midword = ["zero".to_owned(), "a".to_owned(), "a".to_owned()];
        let (plan, fold) =
            hand_emit(&index, &mut labels, &shipping, &minted, &midword).expect("emits");
        assert!(plan.fea.contains("@qs_namer_midword = [a zero];\n"));
        assert!(plan.fea.contains("lookup qs_namer_dot_word_start {\n    ignore sub periodcentered' uni200C;\n    sub uni200C periodcentered' @qs_namer_short_followers by periodcentered.lowered;\n    ignore sub @qs_namer_midword periodcentered' @qs_namer_short_followers;\n    sub periodcentered' @qs_namer_short_followers by periodcentered.lowered;\n} qs_namer_dot_word_start;"));
        assert_eq!(plan.namer_midword, ["a", "zero"]);
        let tokens = behavior_classes(&labels, &plan, &fold).expect("classes");
        assert!(tokens.contains(&"namer-dot:midword-backtrack".to_owned()));
        assert!(tokens.contains(&"namer-dot:zwnj-in-backtrack".to_owned()));

        let mut copied = hand_minted(view);
        copied.ss10_copies = ["qsIt", "qsMay", "qsTea", "qsOy"]
            .iter()
            .map(|rune| ((*rune).to_owned(), format!("{rune}.ss10")))
            .collect();
        let (plan, fold) = hand_emit(&index, &mut labels, &shipping, &copied, &[]).expect("emits");
        assert!(plan.fea.contains("lookup qs_ss10_isolated_input {\n    sub qsIt by qsIt.ss10;\n    sub qsMay by qsMay.ss10;\n    sub qsOy by qsOy.ss10;\n    sub qsTea by qsTea.ss10;\n} qs_ss10_isolated_input;"));
        assert!(
            plan.fea
                .contains("feature ss10 {\n    lookup qs_ss10_isolated_input;\n} ss10;")
        );
        let followers = &plan.namer_dot_stage.as_ref().expect("a namer dot").2;
        assert!(followers.contains(&"qsIt.ss10".to_owned()));
        let mut expected: Vec<&str> = HAND_TOKENS.to_vec();
        expected.push("ss10-input");
        assert_eq!(
            behavior_classes(&labels, &plan, &fold).expect("classes"),
            expected
        );
    }

    /// A third and a fourth lookahead slot each name a class of their own, after the first two slots (`test_three_slot…`, `test_four_slot…`).
    #[test]
    fn the_third_and_fourth_lookahead_slots_name_classes_of_their_own() {
        let index = mini();
        let view = View::new(&index);
        let mut labels = Labels::default();
        let none: &[&str] = &[];
        let shipping = Shipping {
            rules: vec![
                full_rule(
                    &mut labels,
                    "qsIt",
                    [
                        none,
                        &["qsMay"],
                        &["qsTea"],
                        &["qsOy", "qsPea"],
                        &["qsPea", "qsTea"],
                    ],
                    "qsIt.sole.ex-y0",
                    "p9",
                    false,
                ),
                full_rule(
                    &mut labels,
                    "qsIt",
                    [none, &["qsMay"], &["qsTea"], none, none],
                    "qsIt",
                    "p9",
                    false,
                ),
            ],
            ..Shipping::default()
        };
        let (plan, _fold) =
            hand_emit(&index, &mut labels, &shipping, &hand_minted(view), &[]).expect("emits");
        assert!(plan.fea.contains("lookup qs_settle useExtension {\n    sub qsIt' lookup qs_settle_outcome_0 qsMay qsTea @s_qsIt_la3_0 @s_qsIt_la4_0;  # p9\n    sub qsIt' lookup qs_settle_outcome_1 qsMay qsTea;  # p9\n} qs_settle;"));
        assert!(
            plan.fea
                .contains("@s_qsIt_la3_0 = [qsOy qsPea];\n@s_qsIt_la4_0 = [qsPea qsTea];\n")
        );
    }

    /// The checks after the text refuse a rule the fold cannot ship: a fold conflict, a lock output in a lookahead class, and a glyph outside the planned set.
    #[test]
    fn a_rule_the_emission_cannot_ship_is_refused() {
        let index = mini();
        let view = View::new(&index);
        let none: &[&str] = &[];
        let refusal = |extra: &dyn Fn(&mut Labels) -> crate::tables::Rule| {
            let mut labels = Labels::default();
            let mut shipping = hand_rules(&mut labels);
            let rule = extra(&mut labels);
            shipping.rules.push(rule);
            match hand_emit(&index, &mut labels, &shipping, &hand_minted(view), &[]) {
                Err(Failure::Emit(message)) => message,
                _ => panic!("refused"),
            }
        };
        assert_eq!(
            refusal(&|labels| full_rule(
                labels,
                "qsIt",
                [none, &["qsMay"], none, none, none],
                "qsIt.sole",
                "p1",
                false
            )),
            "feature fold conflict at ('qsIt', None, ('qsMay',), None, None, None): qsIt.sole.ex-y0 vs qsIt.sole — the marker encoding cannot express this"
        );
        assert_eq!(
            refusal(&|labels| full_rule(
                labels,
                "qsIt",
                [none, none, none, &["qsTea.noentry"], none],
                "qsIt.sole",
                "p1",
                false
            )),
            "locked copy or ZWNJ lock output in a raw lookahead class: ['qsTea.noentry']"
        );
        assert_eq!(
            refusal(&|labels| full_rule(
                labels,
                "qsIt",
                [none, &["qsZoo"], none, none, none],
                "qsZoo.sole",
                "p1",
                false
            )),
            "rules name glyphs outside the planned glyph set: ['qsZoo', 'qsZoo.sole']"
        );
    }

    /// A rule whose lookahead has a gap is refused, whichever slot is free, and a rule whose set slots run from the first is not (`TestNoLookaheadGap`).
    #[test]
    fn a_rule_that_leaves_a_lookahead_slot_free_before_a_set_one_is_refused() {
        let index = mini();
        let view = View::new(&index);
        let none: &[&str] = &[];
        let tea: &[&str] = &["qsTea"];
        let answer = |look: [&[&str]; 4]| {
            let mut labels = Labels::default();
            let mut shipping = hand_rules(&mut labels);
            let slots = [none, look[0], look[1], look[2], look[3]];
            let rule = full_rule(&mut labels, "qsOy", slots, "qsIt.sole", "p1", false);
            shipping.rules.push(rule);
            let at = shipping.rules.len() - 1;
            match hand_emit(&index, &mut labels, &shipping, &hand_minted(view), &[]) {
                Err(Failure::Emit(message)) => Err(message.replace(&format!("#{at}"), "#N")),
                Err(_) => panic!("not an emission refusal"),
                Ok(_) => Ok(()),
            }
        };
        let refusal = |set: usize, free: usize| {
            Err(format!(
                "settlement rule qsOy -> qsIt.sole (from default#N): its lookahead slot {set} is set and slot {free} is free, and the font's rule lists its set slots one after another, so it would read slot {set}'s class at slot {free} — a fault in the crate's enumeration or its fold, not in a rune"
            ))
        };
        assert_eq!(answer([none, tea, none, none]), refusal(2, 1));
        assert_eq!(answer([tea, none, tea, none]), refusal(3, 2));
        assert_eq!(answer([tea, tea, none, tea]), refusal(4, 3));
        for look in [[none; 4], [tea, none, none, none], [tea, tea, tea, tea]] {
            assert_eq!(answer(look), Ok(()), "{look:?}");
        }
    }

    /// An `ignore sub` line that the emission did not plan is refused, listing at most three, and a planned one is not, whatever comment follows it.
    #[test]
    fn an_ignore_line_the_emission_did_not_plan_is_refused() {
        let (named, locked, lock_inputs) = Default::default();
        let checked = Checked {
            named: &named,
            locked: &locked,
            boundary: &[],
            lock_inputs: &lock_inputs,
        };
        let allowed = HashSet::from_iter(["ignore sub a b';"]);
        let check = |fea: &str| {
            let fold = Fold {
                rows: Vec::new(),
                order: Vec::new(),
            };
            assert_invariants(&Labels::default(), &fold, &checked, fea, &allowed, &[])
        };
        let planned = "lookup x {\n    ignore sub a b'; # why\n    sub a b' by c;\n} x;\n";
        assert_eq!(check(planned), Ok(()));
        assert_eq!(
            check(&format!("{planned}    ignore sub c d'; # stray\n")),
            Err("selection-semantics ignore sub leaked into the emitted FEA: [\"    ignore sub c d'; # stray\"]".to_owned())
        );
        assert_eq!(
            check("ignore sub c;\nignore sub d;\nignore sub e;\nignore sub f;\n"),
            Err("selection-semantics ignore sub leaked into the emitted FEA: ['ignore sub c;', 'ignore sub d;', 'ignore sub e;']".to_owned())
        );
    }

    /// The four ways a settlement rule could match across a ZWNJ under HarfBuzz's skip are each refused with a message of their own, a lookahead member the lock does not replace listing at most five.
    #[test]
    fn a_rule_that_could_match_across_a_zwnj_is_refused() {
        let index = mini();
        let markers = Markers::new(View::new(&index));
        let inputs = lock_inputs(&markers);
        let none: &[&str] = &[];
        let shipping = Shipping::default();
        let tables = [ConfigTable {
            config: "default",
            shipping: &shipping,
        }];
        let refusal = |input: &str, slots: [&[&str]; 5], outcome: &str| -> String {
            let mut labels = Labels::default();
            let rule = full_rule(&mut labels, input, slots, outcome, "p", false);
            let row = Folded {
                input: rule.input,
                slots: rule.slots,
                outcome: rule.outcome,
                provenance: rule.provenance,
                joint: false,
                sources: vec![(0, 0)],
            };
            let lock_input_ids: HashSet<u32> =
                inputs.iter().map(|name| labels.intern(name)).collect();
            let locked_ids: HashSet<u32> = inputs
                .iter()
                .map(|name| labels.intern(&locked(name)))
                .collect();
            let boundary: Vec<u32> = BOUNDARY_GLYPHS
                .iter()
                .map(|name| labels.intern(name))
                .collect();
            let named: HashSet<u32> = (0..u32::try_from(labels.len()).expect("few")).collect();
            let fold = Fold {
                rows: vec![row],
                order: vec![0],
            };
            let checked = Checked {
                named: &named,
                locked: &locked_ids,
                boundary: &boundary,
                lock_inputs: &lock_input_ids,
            };
            assert_invariants(&labels, &fold, &checked, "", &HashSet::default(), &tables)
                .expect_err("refused")
        };
        const FAULT: &str = "the ZWNJ lock's input class is every rune and every marker copy (`lock_inputs`), so this is a fault in the emission or the tables, not in a rune: the class misses a glyph the tables settle, or a table names a glyph that is neither";
        assert_eq!(
            refusal(
                "qsIt",
                [none, none, &["qsTea", "qsTea.full"], none, none],
                "qsIt.sole"
            ),
            format!(
                "settlement rule qsIt -> qsIt.sole (from default#0): its lookahead slot 2 names qsTea.full, which the ZWNJ lock does not replace, so it can follow a ZWNJ raw and a class that names it can match it across a skipped ZWNJ — {FAULT}"
            )
        );
        assert_eq!(
            refusal(
                "qsIt",
                [
                    none,
                    &["qsTea.full", "a", "b", "c", "d", "e", "f"],
                    none,
                    none,
                    none
                ],
                "qsIt.sole"
            ),
            format!(
                "settlement rule qsIt -> qsIt.sole (from default#0): its lookahead slot 1 names a, b, c, d, e and 2 more, which the ZWNJ lock does not replace, so it can follow a ZWNJ raw and a class that names it can match it across a skipped ZWNJ — {FAULT}"
            )
        );
        assert_eq!(
            refusal(
                "qsTea.noentry",
                [&["qsMay.loop"], &["qsIt"], none, none, none],
                "qsTea.full.locked"
            ),
            "settlement rule qsTea.noentry -> qsTea.full.locked (from default#0): its input is a ZWNJ lock output, which always follows a ZWNJ, and its backtrack does not name uni200C, so HarfBuzz skips that ZWNJ and tries the backtrack on the glyph before it, across the ZWNJ — the crate files a lock output's rows with the ZWNJ as their only left, so its rules carry no backtrack, and one here is a fault in the crate's enumeration or its fold"
        );
        assert_eq!(
            refusal(
                "qsTea.full",
                [none, &["qsIt"], none, none, none],
                "qsTea.full"
            ),
            format!(
                "settlement rule qsTea.full -> qsTea.full (from default#0): its input is neither a ZWNJ lock input nor a lock output, so it follows a ZWNJ raw, where HarfBuzz tries a backtrack of its rules on the glyph before the ZWNJ and the tables' rows for it sit under a lock output the font never makes — {FAULT}"
            )
        );
        assert_eq!(
            refusal(
                "qsMay",
                [&["periodcentered", "space"], none, none, none, none],
                "qsMay.loop"
            ),
            "settlement rule qsMay -> qsMay.loop (from default#0): its backtrack names periodcentered and space but not uni200C, so HarfBuzz skips a ZWNJ there and tries the slot on the periodcentered after it, across the ZWNJ — name uni200C in every class that names a boundary glyph, so that a ZWNJ there is matched rather than skipped"
        );
        assert_eq!(
            refusal("qsMay", [none, none, none, none, &["space"]], "qsMay.loop"),
            "settlement rule qsMay -> qsMay.loop (from default#0): its lookahead slot 4 names space but not uni200C, so HarfBuzz skips a ZWNJ there and tries the slot on the space after it, across the ZWNJ — name uni200C in every class that names a boundary glyph, so that a ZWNJ there is matched rather than skipped"
        );
    }

    /// Verdicts that block a ligature at some boundaries and not others are refused; a follower blocked before several letters and the followers blocked before everything each make a guard class.
    #[test]
    fn chosen_verdicts_shape_the_guarded_formation_lookup() {
        let index = mini();
        let view = View::new(&index);
        let mut labels = Labels::default();
        let mut classes = Classes::default();
        let mut inexpressible = |liga: &str, follower: &str, second: Second<'_>| {
            Ok(liga == "qsTea_qsOy" && follower == "qsIt" && second == Second::Edge)
        };
        assert_eq!(
            formation(view, &mut labels, &mut classes, &mut inexpressible).err(),
            Some(Failure::Emit("late-formation guard for qsTea_qsOy before qsIt blocks at some but not all boundary second slots — inexpressible in the pre-marker formation lookup. A record of qsIt, qsTea_qsOy or one of qsTea_qsOy's letters tells one kind of boundary after qsIt from another, with `is: namer-dot` or with a `word:`, since a namer dot does not end a word: have it name every boundary, with `is: boundary`, or only letters".to_owned()))
        );
        let mut classed = |liga: &str, follower: &str, second: Second<'_>| {
            Ok(liga == "qsDay_qsUtter"
                && ((follower == "qsTea" && matches!(second, Second::Letter("qsTea" | "qsPea")))
                    || matches!(follower, "qsLow" | "qsSee")))
        };
        let mut classes = Classes::default();
        let formed = formation(view, &mut labels, &mut classes, &mut classed).expect("formed");
        assert_eq!(
            formed.guarded,
            [
                "    sub qsDay' qsUtter' uni200C by qsDay_qsUtter;",
                "    sub qsDay' qsUtter' qsTea uni200C by qsDay_qsUtter;",
                "    ignore sub qsDay' qsUtter' @qs_form_guard_qsDay_qsUtter;",
                "    ignore sub qsDay' qsUtter' qsTea @qs_form_guard_qsDay_qsUtter_qsTea;",
                "    sub qsDay' qsUtter' by qsDay_qsUtter;",
            ]
        );
        assert_eq!(
            classes.definitions,
            [
                "@qs_form_guard_qsDay_qsUtter = [qsLow qsSee];",
                "@qs_form_guard_qsDay_qsUtter_qsTea = [qsPea qsTea];"
            ]
        );
        assert_eq!(
            formed.ignores,
            [
                "ignore sub qsDay' qsUtter' @qs_form_guard_qsDay_qsUtter;",
                "ignore sub qsDay' qsUtter' qsTea @qs_form_guard_qsDay_qsUtter_qsTea;"
            ]
        );
    }

    /// Two guarded ligatures of which one's sequence begins the other's are refused, whichever comes first, since their rows would share one nested ligature lookup, and so is a guarded one whose sequence begins a plain one's, since the guarded lookup runs first; a plain one whose sequence begins a guarded one's is not, and two that part before the shorter ends are not, and the rows of one ligature are not held to each other.
    #[test]
    fn a_guarded_sequence_that_begins_another_is_refused() {
        let row = |sequence: &[&str], ligature: Option<&str>| FormationRow {
            sequence: sequence.iter().map(|part| (*part).to_owned()).collect(),
            lookahead: Vec::new(),
            ligature: ligature.map(str::to_owned),
        };
        let short = || row(&["qsDay", "qsUtter"], Some("qsDay_qsUtter"));
        let long = || row(&["qsDay", "qsUtter", "qsTea"], Some("qsDay_qsUtter_qsTea"));
        let refusal = "the guarded formation of qsDay_qsUtter (qsDay qsUtter) begins that of qsDay_qsUtter_qsTea (qsDay qsUtter qsTea): the two share one ligature lookup, in which a shaper takes the longest ligature that matches, so a row that guards qsDay_qsUtter would form qsDay_qsUtter_qsTea — inexpressible in the pre-marker formation lookup";
        for rows in [
            vec![short(), short(), long()],
            vec![long(), row(&["qsTea"], None), short()],
        ] {
            assert_eq!(
                shares_a_longer_ligature(&rows, &[]).as_deref(),
                Some(refusal)
            );
        }
        let pair = |row: FormationRow| (row.sequence, row.ligature.expect("a ligature"));
        assert_eq!(
            shares_a_longer_ligature(&[short()], &[pair(long())]).as_deref(),
            Some(
                "the guarded formation of qsDay_qsUtter (qsDay qsUtter) begins the plain one of qsDay_qsUtter_qsTea (qsDay qsUtter qsTea): the guarded lookup runs first, so qsDay_qsUtter would form where settlement forms qsDay_qsUtter_qsTea — inexpressible in the pre-marker formation lookup"
            )
        );
        assert_eq!(shares_a_longer_ligature(&[long()], &[pair(short())]), None);
        assert_eq!(
            shares_a_longer_ligature(
                &[
                    short(),
                    short(),
                    row(&["qsDay", "qsEat", "qsTea"], Some("qsDay_qsEat_qsTea")),
                    row(&["qsDay", "qsUtter", "qsTea"], None),
                ],
                &[]
            ),
            None
        );
        // The refusal reaches `formation`'s answer: the mini fixture's two ligatures, each guarded, with ·Day·Utter's sequence begun by the other's.
        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        let longer = text.replacen(r#"["qsTea","qsOy"]"#, r#"["qsDay","qsUtter","qsTea"]"#, 1);
        assert_ne!(longer, text);
        let index = ams_kernel::index::SpecIndex::new(
            ams_kernel::parse::parse_spec(&longer).expect("parses"),
        );
        let mut guarded = |_: &str, follower: &str, _: Second<'_>| Ok(follower == "qsLow");
        let refused = formation(
            View::new(&index),
            &mut Labels::default(),
            &mut Classes::default(),
            &mut guarded,
        );
        let Err(Failure::Emit(message)) = refused else {
            panic!("refused");
        };
        assert!(
            message.starts_with(
                "the guarded formation of qsDay_qsUtter (qsDay qsUtter) begins that of qsTea_qsOy (qsDay qsUtter qsTea)"
            ),
            "{message}"
        );
    }

    /// The mini fixture's ·Tea+Oy is plain and its ·Day+Utter guarded. A plain ligature a guarded one starts inside is refused with both names, whichever of the plain one's letters it starts at past the first; the overlaps the two lookups form as settlement does pass, and so does a guarded ligature that parts from a plain one after a shared first letter; and a ligature that takes a ligature is refused whether or not either is guarded.
    #[test]
    fn ligatures_the_two_formation_lookups_form_out_of_order_are_refused() {
        let index = mini();
        let view = View::new(&index);
        let letters = |sequence: &[&str]| -> Vec<String> {
            sequence.iter().map(|part| (*part).to_owned()).collect()
        };
        let check = |plain: &[&str], guarded: &[&str]| {
            check_formation_order(
                view,
                &[(letters(plain), plain.join("_"))],
                &[
                    FormationRow {
                        sequence: letters(guarded),
                        lookahead: Vec::new(),
                        ligature: None,
                    },
                    FormationRow {
                        sequence: letters(guarded),
                        lookahead: Vec::new(),
                        ligature: Some(guarded.join("_")),
                    },
                ],
            )
        };
        assert_eq!(
            check(&["qsIt", "qsDay"], &["qsDay", "qsUtter"]),
            Err("the guarded formation of qsDay_qsUtter (qsDay qsUtter) starts at qsDay inside the plain formation of qsIt_qsDay (qsIt qsDay): the font forms every guarded ligature before any plain one, so it would form qsDay_qsUtter where settlement forms qsIt_qsDay — inexpressible in the pre-marker formation lookups".to_owned())
        );
        assert!(check(&["qsIt", "qsPea", "qsDay"], &["qsDay", "qsUtter"]).is_err());
        assert!(check(&["qsIt", "qsDay", "qsUtter"], &["qsDay", "qsUtter"]).is_err());
        for plain in [["qsUtter", "qsIt"], ["qsTea", "qsOy"], ["qsDay", "qsEat"]] {
            assert_eq!(check(&plain, &["qsDay", "qsUtter"]), Ok(()), "{plain:?}");
        }

        let text = std::fs::read_to_string(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/fixtures/mini-spec.json"
        ))
        .expect("readable");
        let emitted = |sequence: &str| {
            let respelled = text.replacen(r#"["qsTea","qsOy"]"#, sequence, 1);
            assert_ne!(respelled, text);
            let index = SpecIndex::new(ams_kernel::parse::parse_spec(&respelled).expect("parses"));
            let mut labels = Labels::default();
            let shipping = hand_rules(&mut labels);
            let minted = hand_minted(View::new(&index));
            hand_emit(&index, &mut labels, &shipping, &minted, &[]).err()
        };
        assert_eq!(
            emitted(r#"["qsTea","qsDay"]"#),
            Some(Failure::Emit("the guarded formation of qsDay_qsUtter (qsDay qsUtter) starts at qsDay inside the plain formation of qsTea_qsOy (qsTea qsDay): the font forms every guarded ligature before any plain one, so it would form qsDay_qsUtter where settlement forms qsTea_qsOy — inexpressible in the pre-marker formation lookups".to_owned()))
        );
        assert_eq!(
            emitted(r#"["qsDay_qsUtter","qsOy"]"#),
            Some(Failure::Emit("the formation of qsTea_qsOy takes qsDay_qsUtter, which is itself a ligature, and settlement forms a ligature from the text's letters alone: spell qsTea_qsOy's sequence in letters".to_owned()))
        );
    }

    /// A guard's blocking row takes the letters it matches, so a guarded ligature that starts inside the blocked one there is refused with both names, a doubled ligature before a third of its letter and one that runs past the last letter the row looks at among them; one that starts at a letter the guard does not block before, or at a ZWNJ, and a row that forms are not.
    #[test]
    fn a_guarded_ligature_that_starts_where_a_guard_blocks_another_is_refused() {
        let index = mini();
        let texts =
            |list: &[&str]| -> Vec<String> { list.iter().map(|text| (*text).to_owned()).collect() };
        let row = |sequence: &[&str], lookahead: &[&[&str]], ligature: Option<&str>| FormationRow {
            sequence: texts(sequence),
            lookahead: lookahead.iter().map(|members| texts(members)).collect(),
            ligature: ligature.map(str::to_owned),
        };
        let check = |rows: &[FormationRow]| check_formation_order(View::new(&index), &[], rows);
        let (day, tea) = (["qsDay", "qsUtter"], ["qsUtter", "qsTea"]);
        let forming = || [row(&day, &[], Some("day")), row(&tea, &[], Some("tea"))];
        let refusal = Err("the guard of day (qsDay qsUtter) blocks it where tea (qsUtter qsTea) starts at the qsUtter inside it: the row that blocks day takes its letters, so the font never tries tea there, where settlement can form it — inexpressible in the pre-marker formation lookup".to_owned());
        for blocked in [
            &[&["qsLow", "qsTea"][..]][..],
            &[&["qsTea"], &["qsSee"]],
            &[&["qsTea"], &["uni200C"]],
        ] {
            let mut rows = vec![row(&day, blocked, None)];
            rows.extend(forming());
            assert_eq!(check(&rows), refusal, "{blocked:?}");
        }
        assert_eq!(
            check(&[
                row(&day, &[&["qsTea"]], None),
                row(&day, &[], Some("day")),
                row(&["qsUtter", "qsTea", "qsOy"], &[], Some("long")),
            ]),
            Err("the guard of day (qsDay qsUtter) blocks it where long (qsUtter qsTea qsOy) starts at the qsUtter inside it: the row that blocks day takes its letters, so the font never tries long there, where settlement can form it — inexpressible in the pre-marker formation lookup".to_owned())
        );
        for (lookahead, ligature) in [
            (&["qsLow"], None),
            (&["uni200C"], None),
            (&["qsTea"], Some("day")),
        ] {
            let mut rows = vec![row(&day, &[lookahead], ligature)];
            rows.extend(forming());
            assert_eq!(check(&rows), Ok(()), "{lookahead:?}");
        }
        let doubled = |follower: &str| {
            check(&[
                row(&["qsTea", "qsTea"], &[&[follower]], None),
                row(&["qsTea", "qsTea"], &[], Some("double")),
            ])
        };
        assert!(doubled("qsTea").is_err_and(|message| message.starts_with(
            "the guard of double (qsTea qsTea) blocks it where double (qsTea qsTea) starts at the qsTea"
        )));
        assert_eq!(doubled("qsLow"), Ok(()));
    }

    /// A tag names a marker rune and a subset of its marker features other than the one its own configuration sets (`test_a_tag_the_marker_features_do_not_give_another_configuration_is_refused`), and is spelled as the copy it names before the configuration's own renaming (`test_a_marker_tag_is_spelled_as_the_copy_it_names`).
    #[test]
    fn a_tag_is_checked_and_spelled_as_the_copy_it_names() {
        let index = mini();
        let markers = Markers::new(View::new(&index));
        let check = |config: &str, tag: &str| {
            check_tag(&markers, config, &config_features(config), "qsPea", tag)
        };
        assert_eq!(check("default", "qsTea@ss03"), Ok(()));
        assert_eq!(check("ss03", "qsTea@"), Ok(()));
        for (config, tag, relevant) in [
            ("default", "qsPea@", "[]"),
            ("default", "qsTea@ss04", "['ss02', 'ss03', 'ss05']"),
            ("ss03", "qsTea@ss03", "['ss02', 'ss03', 'ss05']"),
            ("default", "qsTea@", "['ss02', 'ss03', 'ss05']"),
        ] {
            assert_eq!(
                check(config, tag),
                Err(format!(
                    "{config}: the rule for qsPea names the marker tag {tag}, which this spec's marker features do not give another configuration (relevant features {relevant})"
                ))
            );
        }
        let mut labels = Labels::default();
        let none: &[&str] = &[];
        let tagged = full_rule(
            &mut labels,
            "qsPea",
            [none, &["qsTea@", "qsPea"], &["qsTea"], none, none],
            "qsPea.half",
            "p",
            false,
        );
        let names = |labels: &Labels, slot: &Option<Box<[u32]>>| -> Vec<String> {
            slot.as_deref()
                .unwrap_or(&[])
                .iter()
                .map(|id| labels.name(*id).to_owned())
                .collect()
        };
        let mut bare = Renamer::new(&mut labels, &[]);
        let spelled = bare.rename(&mut labels, &tagged).expect("a tag is spelled");
        assert_eq!(names(&labels, &spelled.slots[1]), ["qsTea", "qsPea"]);
        assert_eq!(names(&labels, &spelled.slots[2]), ["qsTea"]);
        let mut ss03 = Renamer::new(&mut labels, &markers.renames(&["ss03"]));
        let renamed = ss03.rename(&mut labels, &tagged).expect("renamed");
        assert_eq!(names(&labels, &renamed.slots[1]), ["qsTea", "qsPea"]);
        assert_eq!(names(&labels, &renamed.slots[2]), ["qsTea.ss03"]);
        let untagged = full_rule(
            &mut labels,
            "qsPea",
            [none, &["qsPea"], none, none, none],
            "qsPea.half",
            "p",
            false,
        );
        assert!(bare.rename(&mut labels, &untagged).is_none());
    }

    /// The fold visits the configurations sorted by their feature lists, so `ss03+ss05` before `ss05`, and a rule two configurations share stays where its first configuration put it, naming both (`test_the_fold_keeps_each_rule_at_its_first_occurrence_in_sorted_feature_order`).
    #[test]
    fn the_fold_keeps_each_rule_at_its_first_occurrence_in_sorted_feature_order() {
        let index = mini();
        let markers = Markers::new(View::new(&index));
        let mut labels = Labels::default();
        let none: &[&str] = &[];
        let mut rule = |look1: &str, outcome: &str| {
            full_rule(
                &mut labels,
                "qsPea",
                [none, &[look1], none, none, none],
                outcome,
                "p",
                false,
            )
        };
        let shared = rule("qsPea", "qsTea.full");
        let ss05 = Shipping {
            rules: vec![rule("qsTea.ss05", "qsTea.ss05.out"), shared.clone()],
            ..Shipping::default()
        };
        let default = Shipping {
            rules: vec![rule("qsTea.default", "qsTea.default.out")],
            ..Shipping::default()
        };
        let both = Shipping {
            rules: vec![shared, rule("qsTea.ss03+ss05", "qsTea.ss03+ss05.out")],
            ..Shipping::default()
        };
        let tables = [
            ConfigTable {
                config: "ss05",
                shipping: &ss05,
            },
            ConfigTable {
                config: "default",
                shipping: &default,
            },
            ConfigTable {
                config: "ss03+ss05",
                shipping: &both,
            },
        ];
        let folded = fold(
            &mut labels,
            &markers,
            Rules::Folded(&tables),
            &HashSet::default(),
        )
        .expect("folds");
        let outcomes: Vec<&str> = folded
            .rows
            .iter()
            .map(|row| labels.name(row.outcome))
            .collect();
        assert_eq!(
            outcomes,
            [
                "qsTea.default.out",
                "qsTea.full",
                "qsTea.ss03+ss05.out",
                "qsTea.ss05.out"
            ]
        );
        assert_eq!(folded.rows[1].sources, [(2, 0), (0, 1)]);
    }

    /// A configuration's context lists its renames, its deep classes (the last of a token listed twice) and the marker labels foreign to it, each kind sorted, over the mini fixture.
    #[test]
    fn a_context_carries_the_renames_the_classes_and_the_foreign_labels() {
        let index = mini();
        let markers = Markers::new(View::new(&index));
        let classed = Shipping {
            deep_classes: vec![
                ("#Cabc".to_owned(), vec!["qsMay".to_owned()]),
                (
                    "#Cabc".to_owned(),
                    vec!["qsPea".to_owned(), "qsTea".to_owned()],
                ),
                ("#Aold".to_owned(), vec!["qsIt".to_owned()]),
            ],
            ..Shipping::default()
        };
        assert_eq!(
            emitted_context_tsv(&markers, "ss03", &classed),
            "rename\tqsTea\tqsTea.ss03\nrename\tqsTea.noentry\tqsTea.ss03.noentry\nclass\t#Aold\tqsIt\nclass\t#Cabc\tqsPea qsTea\nforeign\tqsIt.ss04\nforeign\tqsIt.ss04.noentry\nforeign\tqsTea\nforeign\tqsTea.noentry\nforeign\tqsTea.ss02\nforeign\tqsTea.ss02.noentry\nforeign\tqsTea.ss02_ss03\nforeign\tqsTea.ss02_ss03.noentry\nforeign\tqsTea.ss02_ss03_ss05\nforeign\tqsTea.ss02_ss03_ss05.noentry\nforeign\tqsTea.ss02_ss05\nforeign\tqsTea.ss02_ss05.noentry\nforeign\tqsTea.ss03_ss05\nforeign\tqsTea.ss03_ss05.noentry\nforeign\tqsTea.ss05\nforeign\tqsTea.ss05.noentry\n"
        );
        assert_eq!(
            emitted_context_tsv(&markers, "default", &Shipping::default()),
            "foreign\tqsIt.ss04\nforeign\tqsIt.ss04.noentry\nforeign\tqsTea.ss02\nforeign\tqsTea.ss02.noentry\nforeign\tqsTea.ss02_ss03\nforeign\tqsTea.ss02_ss03.noentry\nforeign\tqsTea.ss02_ss03_ss05\nforeign\tqsTea.ss02_ss03_ss05.noentry\nforeign\tqsTea.ss02_ss05\nforeign\tqsTea.ss02_ss05.noentry\nforeign\tqsTea.ss03\nforeign\tqsTea.ss03.noentry\nforeign\tqsTea.ss03_ss05\nforeign\tqsTea.ss03_ss05.noentry\nforeign\tqsTea.ss05\nforeign\tqsTea.ss05.noentry\n"
        );
    }

    /// A locked input and a ZWNJ in a backtrack each add a token; one family's rows cross no subtable; and a guard row of a shape the emission does not write, a formation of one component and an unknown `calt` stage are refused, each with its message.
    #[test]
    fn the_behavior_classes_name_every_shape_and_refuse_an_unknown_one() {
        let mut labels = Labels::default();
        let none: &[&str] = &[];
        let row = |labels: &mut Labels, input: &str, backtrack: &[&str]| {
            let rule = full_rule(
                labels,
                input,
                [backtrack, none, none, none, none],
                "qsTea",
                "p",
                false,
            );
            Folded {
                input: rule.input,
                slots: rule.slots,
                outcome: rule.outcome,
                provenance: rule.provenance,
                joint: false,
                sources: vec![(0, 0)],
            }
        };
        let fold = Fold {
            rows: vec![
                row(&mut labels, "qsTea.noentry", &["uni200C"]),
                row(&mut labels, "qsTea", &[]),
            ],
            order: vec![0, 1],
        };
        let plan = GsubPlan::default();
        assert_eq!(
            behavior_classes(&labels, &plan, &fold).expect("classes"),
            [
                "settle:bk0-la0",
                "settle:bk1-la0",
                "settle:locked-input",
                "settle:zwnj-in-backtrack"
            ]
        );
        let set = |names: &[&str]| -> Vec<String> {
            names.iter().map(|name| (*name).to_owned()).collect()
        };
        let shaped = |row: FormationRow| GsubPlan {
            guarded_rows: vec![row],
            ..GsubPlan::default()
        };
        let empty = Fold {
            rows: Vec::new(),
            order: Vec::new(),
        };
        let see = set(&["qsSee"]);
        for (row, message) in [
            (
                FormationRow {
                    sequence: set(&["qsDay", "qsUtter"]),
                    lookahead: vec![see.clone(), see.clone(), see.clone()],
                    ligature: None,
                },
                "guard ignore row over 3 lookahead slots: ('qsDay', 'qsUtter') — the guard emits one- and two-slot rows only",
            ),
            (
                FormationRow {
                    sequence: set(&["qsDay", "qsUtter"]),
                    lookahead: vec![see.clone()],
                    ligature: Some("qsDay_qsUtter".to_owned()),
                },
                "one-slot forming row over ['qsSee']: ('qsDay', 'qsUtter') — the guard forms at one slot only against an explicit ZWNJ",
            ),
            (
                FormationRow {
                    sequence: set(&["qsDay", "qsUtter"]),
                    lookahead: vec![see.clone(), see.clone(), see.clone()],
                    ligature: Some("qsDay_qsUtter".to_owned()),
                },
                "forming row over 3 lookahead slots: ('qsDay', 'qsUtter') — the guard emits at most two",
            ),
            (
                FormationRow {
                    sequence: set(&["qsDay"]),
                    lookahead: Vec::new(),
                    ligature: Some("qsDay_qsUtter".to_owned()),
                },
                "formation row with fewer than two components: ('qsDay',) — teach behavior_classes what that shape asks of the shaper",
            ),
        ] {
            assert_eq!(
                behavior_classes(&labels, &shaped(row), &empty),
                Err(message.to_owned())
            );
        }
        let unknown = GsubPlan {
            calt_stages: vec!["qs_settle", "qs_something_new"],
            ..GsubPlan::default()
        };
        assert_eq!(
            behavior_classes(&labels, &unknown, &empty),
            Err("calt stage under an unknown name: qs_something_new — teach behavior_classes what that lookup asks of the shaper".to_owned())
        );
    }
}
