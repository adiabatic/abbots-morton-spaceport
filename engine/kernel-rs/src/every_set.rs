//! The spec behind the table `every-set`: one spec whose alphabet holds a rune for each state of the letters a stylistic set changes, so that one enumeration, with every set on, covers every combination of the sets.
//!
//! A letter a set changes is a marker rune: some stance of it has an unlock, or one of its own policy records is gated on a set that no rune's unlock names ([`marker_features`], `model.relevant_marker_features`). The font renames each such letter to a marker copy for the sets that are on before settlement reads it, so after the renames a raw letter carries its sets and nothing else in the window does. [`derive`] writes that down as a spec: each marker rune becomes one rune for each subset of its sets, its copies, the bare rune first for the empty subset. A copy is named `<rune>@<set>_<set>` ([`copy_label`]), and holds the unlocks and the own-rune records of its own sets and no others. Every condition that names a marker rune names all of its copies, and so does every class and group.
//!
//! What a set changes on a letter that no set renames is said by the letter on its right. Its refuse, extend, contract or resolve record gated on a set has a `right:` that names only letters the set renames, and the derived record names only their copies with the set on, and carries no gate, except a prefer. The letter on its left cannot say it: once a letter has settled, its glyph's name keeps no set, so a left condition always names every copy of a letter or none. A gated prefer has such a `right:` too, and is about its letter's exit alone, or it belongs to a renamed letter, whose copies carry the gate: a prefer counts as met where a look ahead has not read the letter on the right, and only one about the exit then changes nothing (`Copies::speaks_ahead`). A renamed letter's own gated prefer that lists the letter on its right also names only the copies of it with the set on, so that settlement ranks the two kinds as the rune files do (`Copies::record`). [`derive`] refuses a record the derived spec cannot say, with a sentence that says what to write instead.
//!
//! The letters of one text always agree on the sets, while the enumeration also visits windows that mix them, such as `qsTea@ss05` before `qsTea`. A window whose raw letters disagree on a set ([`LetterCombinations`]) and in which records conflict is passed over: it gets no row and is counted ([`crate::stream::FixpointProduct::passed_over`]). The other mixed windows get rows, which the fold reads so that the letters of a rule stay together, and [`crate::fold::Prepared::held`] then drops every row no text reaches, and with them the rules that answer nothing else, so none is written and every certificate is a text whose letters agree. The set a left letter needed shows in no name, so a window whose raw letters agree can still be one no text reaches, as its left cell settles only under another combination: such a row is dropped like the others, but a conflict there stops the build.
//!
//! A `resolve:` whose `against:` names a marker rune becomes one record for each of its copies, its own rune's included.
//!
//! The derivation loses one thing: whether a rune's cells after a ZWNJ carry the `locked` adjustment is a question about all of its unlocks, whichever sets they need ([`SpecIndex::is_entry_bearing`]). [`SpecIndex::every_set`] answers it, and the late-formation guard, from the original spec, which it keeps beside the derived one.

use std::collections::BTreeSet;

use crate::certificate::{self, ParkedChains};
use crate::emit;
use crate::engine;
use crate::error::SettleError;
use crate::fold::{self, KeyedRows as _, LabelRows, NA_LABEL};
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::model::{
    Condition, FamilyInfo, Pairing, Policy, PolicyRecord, Rune, Spec, Stance, Sym, Table, Unlock,
    When,
};
use crate::specificity;
use crate::stream::{FixpointProduct, Label, LabelPool};
use crate::types::RightToken;

/// The table's name, where a configuration's table has its token. It names no configuration: the sets of the letters differ from row to row.
pub const TOKEN: &str = "every-set";

/// What stands between a rune's name and its sets in a copy's name.
pub const COPY_SEPARATOR: char = '@';

/// The code point of the first copy, in the second-to-last private use plane. No text holds one and no glyph has one; each copy has its own so that code that keys on code points tells copies apart.
const FIRST_COPY_CODEPOINT: i64 = 0xF0000;

/// One copy of a marker rune: the rune it copies and the sets that are on in it, in name order.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Copy {
    pub bare: Sym,
    pub sets: Vec<Sym>,
}

/// A derived spec and what each of its marker runes' copies stands for, the bare rune among them with no sets.
#[derive(Clone, Debug)]
pub struct Derived {
    pub spec: Spec,
    pub copies: HashMap<Sym, Copy>,
}

impl Derived {
    /// The derived spec in the dump format, as [`emit::emit_spec`] writes it.
    pub fn dump(&self) -> String {
        emit::emit_spec(&self.spec)
    }
}

/// The five record lists of a policy, in the order the model declares them.
fn records(policy: &Policy) -> [&Vec<PolicyRecord>; 5] {
    [
        &policy.refuse,
        &policy.prefer,
        &policy.extend,
        &policy.contract,
        &policy.resolve,
    ]
}

/// Each marker rune's sets in name order, in the runes' own order: the sets its unlocks name, whatever an unlock's own `when:`, and each set that one of its own policy records is gated on and no rune's unlock names.
pub fn marker_features(index: &SpecIndex) -> Vec<(Sym, Vec<Sym>)> {
    let unlocks = |rune: &Rune| -> Vec<Sym> {
        rune.stances
            .iter()
            .flat_map(|(_, stance)| stance.surface.unlocks.iter())
            .map(|unlock| unlock.feature)
            .collect()
    };
    let unlocked: HashSet<Sym> = index
        .runes()
        .iter()
        .flat_map(|(_, rune)| unlocks(rune))
        .collect();
    let mut out = Vec::new();
    for (name, rune) in index.runes().iter() {
        let mut features = unlocks(rune);
        features.extend(
            records(&rune.policy)
                .into_iter()
                .flatten()
                .filter_map(|record| record.when.feature)
                .filter(|feature| !unlocked.contains(feature)),
        );
        features.sort_by_key(|feature| index.resolve(*feature));
        features.dedup();
        if !features.is_empty() {
            out.push((*name, features));
        }
    }
    out
}

/// A copy's name: the rune's own for no sets, and otherwise the sets after the separator.
pub fn copy_label(rune: &str, sets: &[&str]) -> String {
    if sets.is_empty() {
        rune.to_owned()
    } else {
        format!("{rune}{COPY_SEPARATOR}{}", sets.join("_"))
    }
}

/// Every set that gives some rune a copy, in symbol order: the features the table `every-set` is built under.
pub fn sets_of(index: &SpecIndex) -> Vec<Sym> {
    let mut sets: Vec<Sym> = marker_features(index)
        .into_iter()
        .flat_map(|(_, features)| features)
        .collect();
    sets.sort_unstable();
    sets.dedup();
    sets
}

/// Each marker rune that is another copy than the bare rune with the sets `features` on, with that copy's name: what the table `every-set` calls the letters of a text the original spec settles under `features`.
pub fn copies_under(index: &SpecIndex, features: &[Sym]) -> Vec<(Sym, String)> {
    marker_features(index)
        .into_iter()
        .filter_map(|(rune, own)| {
            let on: Vec<&str> = own
                .iter()
                .filter(|feature| features.contains(feature))
                .map(|feature| index.resolve(*feature))
                .collect();
            (!on.is_empty()).then(|| (rune, copy_label(index.resolve(rune), &on)))
        })
        .collect()
}

/// For each of the sets `features`, the runes it gives a copy to, two sets with the same runes sharing one group. A text that names no rune of some group settles as it does without that set, because every record and unlock a set gates reads one of its own letters or [`derive`] refuses the spec, so the texts that name a rune of every group are the ones the combination alone answers for. A set that gives no rune a copy is an error, because no text is its own.
pub fn text_groups(index: &SpecIndex, features: &[Sym]) -> Result<Vec<Vec<Sym>>, String> {
    let markers = marker_features(index);
    let mut groups: Vec<Vec<Sym>> = Vec::new();
    for feature in features {
        let group: Vec<Sym> = markers
            .iter()
            .filter(|(_, own)| own.contains(feature))
            .map(|(rune, _)| *rune)
            .collect();
        if group.is_empty() {
            return Err(format!(
                "{} changes no letter that joins, so every text settles as it does without it",
                index.resolve(*feature)
            ));
        }
        if !groups.contains(&group) {
            groups.push(group);
        }
    }
    Ok(groups)
}

/// Every combination of the sets that change a letter ([`sets_of`]), no set among them, each as its `--configs=` token ([`crate::stream::DEFAULT_CONFIG`] for no set, and otherwise its sets' names in order, joined by `+`) with its sets: the fewest sets first, and those of one size in the names' order.
pub fn combinations(index: &SpecIndex) -> Vec<(String, Vec<Sym>)> {
    let mut sets = sets_of(index);
    sets.sort_by_key(|set| index.resolve(*set));
    subsets(&sets)
        .into_iter()
        .map(|on| {
            let names: Vec<&str> = on.iter().map(|set| index.resolve(*set)).collect();
            let token = if names.is_empty() {
                crate::stream::DEFAULT_CONFIG.to_owned()
            } else {
                names.join("+")
            };
            (token, on)
        })
        .collect()
}

/// Every subset of `features`, the smaller first and those of one size in list order, as `itertools.combinations` yields them.
fn subsets(features: &[Sym]) -> Vec<Vec<Sym>> {
    let mut all: Vec<Vec<usize>> = vec![Vec::new()];
    let mut size: Vec<Vec<usize>> = vec![Vec::new()];
    for _ in 0..features.len() {
        size = size
            .iter()
            .flat_map(|held| {
                let next = held.last().map_or(0, |last| last + 1);
                (next..features.len()).map(|at| held.iter().copied().chain([at]).collect())
            })
            .collect();
        all.extend(size.iter().cloned());
    }
    all.into_iter()
        .map(|held| held.into_iter().map(|at| features[at]).collect())
        .collect()
}

/// The marker runes and their copies, while a derivation writes conditions over them.
struct Copies<'a> {
    index: &'a SpecIndex,
    features: HashMap<Sym, Vec<Sym>>,
    copies: HashMap<Sym, Vec<(Vec<Sym>, Sym)>>,
}

impl Copies<'_> {
    /// The names with every marker rune's copies in its place.
    fn expand(&self, names: &[Sym]) -> Vec<Sym> {
        names
            .iter()
            .flat_map(|name| match self.copies.get(name) {
                Some(copies) => copies.iter().map(|(_, label)| *label).collect(),
                None => vec![*name],
            })
            .collect()
    }

    fn condition(&self, cond: &mut Condition) {
        cond.family = self.expand(&cond.family);
        for excepted in &mut cond.except_ {
            self.condition(excepted);
        }
        if let Some(then) = cond.then.as_deref_mut() {
            self.condition(then);
        }
    }

    fn when(&self, when: &mut When) {
        for cond in [&mut when.left, &mut when.right].into_iter().flatten() {
            self.condition(cond);
        }
    }

    fn renames(&self, rune: Sym, feature: Sym) -> bool {
        self.features
            .get(&rune)
            .is_some_and(|features| features.contains(&feature))
    }

    /// Whether the condition's `family:` names only letters `feature` renames, and at least one.
    fn names_only_renamed(&self, cond: Option<&Condition>, feature: Sym) -> bool {
        cond.is_some_and(|cond| {
            !cond.family.is_empty() && cond.family.iter().all(|name| self.renames(*name, feature))
        })
    }

    /// One of rune `owner`'s policy records over the copies. A gate on one of the owner's own sets stays, and picks the copies that keep the record. Any other gate moves into the record's right slot, which then names only the copies with the set on, whatever the rest of the `when:` admits: ranking counts an `except:` of every letter as admitting nothing, while a boundary meets it (`specificity::subtract_carves`).
    ///
    /// Settlement ranks prefers of two letters against each other by whether one's match set lies inside the other's ([`specificity`]), and the derived records have to rank as the authored ones do. Write φ for a match set with every copy in its letter's place, and R for the combinations whose next letter, if the record's set renames it, has the set on. Each prefer gated on a set whose match set lists the next letter ([`specificity::lists_the_next_letter`]) is derived as φ∩R, whether the set is its owner's or another letter's, with its gate kept; every other prefer is derived as φ, and one whose match set is empty stays empty either way. Any two then rank as they did:
    ///
    /// - Both gated on one set, both φ∩R: φ covers whole letters and every letter has a copy in R, so φ(A)∩R lies inside φ(B)∩R just when A lies inside B. That holds whatever `left:`, `then:` and `except:` say, since φ writes every copy there.
    /// - Both gated on one set, and B lists no next letter: φ(A)∩R lies inside φ(B) just when A lies inside B, for the same reason, and B, which leaves the next letter open or open but for some, lies inside no list, before or after.
    /// - A gated and B not: B leaves the set open and A does not, so B is never inside A, and A is inside B as in the case above. This is why the gate stays.
    /// - Gated on two sets: neither is inside the other, by the gates alone.
    /// - Letters that the set does not rename keep all their copies in R, so a list that mixes both kinds is covered by the same argument.
    ///
    /// No text notices R: where the copy that holds the record has the set on, so has every letter of the text that the set renames, and a slot not yet read stays unread.
    ///
    /// A record of another kind that is gated on its owner's own set names every copy: a refuse and a resolve are never ranked, and an extend or a contract is ranked only within its own rune, where the kept gate says what R would. A resolve has to, because the enumeration also settles windows that mix copies, where the conflict it settles stands as well. One that another letter's set gates carries no gate, and an extend or a contract of that kind ranks as it did: against a record with no gate, which lies inside no R because it names the copies with the set off as well, or one gated on another set, for which neither R covers the copy with only the other set on.
    fn record(&self, owner: Sym, record: &mut PolicyRecord) -> Result<(), SettleError> {
        let Some(feature) = record.when.feature else {
            self.when(&mut record.when);
            return Ok(());
        };
        let own = self.renames(owner, feature);
        if !own {
            let ahead = self.speaks_ahead(owner, record);
            if ahead.is_some() || !self.names_only_renamed(record.when.right.as_ref(), feature) {
                return Err(self.unsayable(owner, record, feature, ahead));
            }
        }
        let prefer = self.index.resolve(record.kind) == "prefer";
        let narrowed = !own
            || (prefer && specificity::lists_the_next_letter(self.index, &record.when, owner)?);
        self.when(&mut record.when);
        if !own && !prefer {
            record.when.feature = None;
        }
        if narrowed && let Some(right) = record.when.right.as_mut() {
            self.with_the_set_on(right, feature);
        }
        Ok(())
    }

    /// Whether the record is about its letter's entry alone and reads nothing but the letters before it, all of them ones `feature` renames: then the letter before can say it of its own exit.
    fn moves_across(&self, record: &PolicyRecord, feature: Sym) -> bool {
        let vocab = self.index.vocab();
        let only = |cell: &Table<Sym>| cell.iter().all(|(side, _)| *side == vocab.entry);
        let when = &record.when;
        let about = match &record.cell {
            Some(cell) => only(cell) && record.over.as_ref().is_none_or(only),
            None => record.entry.is_some() && record.exit.is_none(),
        };
        let family_alone = when.left.as_ref().is_some_and(|cond| {
            reads_only_the_letter(cond)
                && cond.klass.is_empty()
                && cond.is_token.is_none()
                && cond.except_.is_empty()
                && cond.then.is_none()
        });
        about
            && family_alone
            && self.names_only_renamed(when.left.as_ref(), feature)
            && record.stance.is_none()
            && when.right.is_none()
            && when.word.is_none()
            && when.self_entry.is_none()
            && when.self_exit.is_none()
    }

    /// Takes the copies with `feature` off out of what the condition admits at its own slot, a letter `feature` does not rename keeping every copy: out of its `family:`, or, where it lists letters another way, by one more `except:` entry that names them.
    fn with_the_set_on(&self, cond: &mut Condition, feature: Sym) {
        let off: Vec<Sym> = self
            .index
            .runes()
            .iter()
            .filter(|(name, _)| self.renames(*name, feature))
            .flat_map(|(name, _)| &self.copies[name])
            .filter(|(sets, _)| !sets.contains(&feature))
            .map(|(_, label)| *label)
            .collect();
        if cond.family.is_empty() {
            cond.except_.push(Condition {
                family: off,
                klass: Vec::new(),
                stance: Vec::new(),
                joined_at: None,
                stroke: None,
                is_token: None,
                except_: Vec::new(),
                then: None,
            });
        } else {
            cond.family.retain(|label| !off.contains(label));
        }
    }

    /// Whether the record can act where the letter on its owner's right is unknown, so that no `right:` confines it. Only a prefer can. A refuse, an extend or a contract needs a definite match, and a resolve is read only where the records of two positions collide, the letter's own and the next one's, which leaves no unknown letter between them (`Engine::apply_resolution`).
    ///
    /// A prefer counts as met there (`Engine::follower_cells_favor`), and there is one such place: the letter before the owner settles inside a prospect whose window ends at the owner, so the owner's prefer is read over the owner's cells before an unknown letter. Every one of those cells ends without a join, since a cell joins only a letter that is there (`Engine::candidates_uncached`), so a prefer about the exit alone holds for all of them or for none of them. Held for none it favors no cell of the letter before, and held for all it favors every cell the owner can follow, and either way it narrows nothing (`Engine::apply_prefers`) and the set might as well be off. This takes three things of the record and its letter. The pattern and its `over:` name no entry and no stance. Its conditions read the same whichever cell the letter before takes, so none is on the owner's own entry or on how the letter before is drawn or joined. And a cell of the letter before that does not join the owner leaves the owner some cell, which [`Copies::stands_unjoined`] sees to; one that joins it leaves some by the closure (`Engine::acceptor_exists`). An owner that settles anywhere else has a letter on its right that is known, because a prospect past the window's end is worth nothing (`Engine::prospect`).
    ///
    /// The answer is what the record would have to be to stay silent there, for the refusal to say, or `None` when it is.
    fn speaks_ahead(&self, owner: Sym, record: &PolicyRecord) -> Option<String> {
        let vocab = self.index.vocab();
        if self.index.resolve(record.kind) != "prefer" {
            return None;
        }
        let exit_alone = |cell: &Table<Sym>| cell.iter().all(|(side, _)| *side == vocab.exit);
        let when = &record.when;
        let about_the_exit = record.stance.is_none()
            && record.cell.as_ref().is_some_and(exit_alone)
            && record.over.as_ref().is_none_or(exit_alone);
        if !about_the_exit {
            Some("it is about its `exit:` alone".to_owned())
        } else if when.self_entry.is_some() || when.self_exit.is_some() {
            Some("its `self:` says nothing of how its own letter is joined".to_owned())
        } else if !when.left.as_ref().is_none_or(reads_only_the_letter) {
            Some(
                "its `left:` says only which letters come before, not how they are drawn or joined"
                    .to_owned(),
            )
        } else if !self.stands_unjoined(owner) {
            Some(format!(
                "{} has a stance that can stand with no join on either side, whatever is beside it",
                self.index.resolve(owner)
            ))
        } else {
            None
        }
    }

    /// Whether some stance of the rune has a cell that joins neither neighbor whatever they are: it requires no join, its pairings admit the cell, and no refuse record is about the stance alone.
    fn stands_unjoined(&self, rune: Sym) -> bool {
        let none = self.index.vocab().none;
        let rune = self.index.rune(rune).expect("a record's owner is modeled");
        let unjoined = |pairing: &Pairing| pairing.entry == none && pairing.exit == none;
        rune.stances.iter().any(|(name, stance)| {
            let surface = &stance.surface;
            surface.require.is_empty()
                && !surface.pairings.never.iter().any(unjoined)
                && surface
                    .pairings
                    .only
                    .as_ref()
                    .is_none_or(|only| only.iter().any(unjoined))
                && !rune.policy.refuse.iter().any(|record| {
                    record.stance == Some(*name) && record.entry.is_none() && record.exit.is_none()
                })
        })
    }

    /// The refusal of a record whose gate no copy can carry, saying what to write instead.
    fn unsayable(
        &self,
        owner: Sym,
        record: &PolicyRecord,
        feature: Sym,
        ahead: Option<String>,
    ) -> SettleError {
        let index = self.index;
        let text = |symbol: Sym| index.resolve(symbol);
        let renamed: Vec<&str> = index
            .runes()
            .iter()
            .filter(|(name, _)| self.renames(*name, feature))
            .map(|(name, _)| text(*name))
            .collect();
        let named: Vec<Sym> = [&record.when.left, &record.when.right]
            .into_iter()
            .flatten()
            .flat_map(|cond| cond.family.iter().copied())
            .collect();
        let named: Vec<&str> = renamed
            .iter()
            .copied()
            .filter(|name| named.iter().any(|family| text(*family) == *name))
            .collect();
        let named = if named.is_empty() { &renamed } else { &named };
        let files: Vec<String> = named.iter().map(|name| format!("{name}.yaml")).collect();
        let (set, kind, owner) = (text(feature), text(record.kind), text(owner));
        let files = files.join(" or ");
        let named_by_the_left = self.names_only_renamed(record.when.left.as_ref(), feature)
            && !self.names_only_renamed(record.when.right.as_ref(), feature);
        let refuse_here = "say here what must not join, with a `refuse:` gated on the same set whose `right: family:` names only those letters";
        let said = if kind == "resolve" {
            let there = match record.against {
                Some((against, _)) if self.renames(against, feature) => format!(
                    ", or, for a pair that {owner} ends, a place in {}.yaml, with `against:` naming the record of {owner} it settles",
                    text(against)
                ),
                _ => String::new(),
            };
            format!("so it needs a `right: family:` that names only those letters{there}")
        } else if let Some(unless) = ahead.as_ref().filter(|_| !named_by_the_left) {
            format!(
                "but a gated `prefer:` of another letter applies while the letters after it are still unknown, whichever sets are on, unless {unless}: {refuse_here}"
            )
        } else if named_by_the_left {
            let there = if self.moves_across(record, feature) {
                let ranked = if kind == "prefer" {
                    ", which is close and not the same, since it is weighed when the letter before settles and against that letter's other records, so check the pair in longer words"
                } else {
                    ""
                };
                format!(
                    "write the record in {files} instead, on its `exit:`, with `right: {{family: [{owner}]}}` and `feature: {set}`{ranked}"
                )
            } else if ahead.is_some() {
                "take its `feature:` off".to_owned()
            } else {
                "take its `feature:` off, or name those letters in its `right:`".to_owned()
            };
            format!(
                "and it names them only in its `left:`, where a letter that has settled keeps no trace of the set: {there}"
            )
        } else {
            "so it needs a `right: family:` that names only those letters".to_owned()
        };
        SettleError::Plain(format!(
            "{}: {owner}'s `{kind}:` is gated on {set}, which changes only {}, {said}",
            engine::provenance_text(index, record.provenance.as_ref()),
            renamed.join(", ")
        ))
    }

    /// Refuse an unlock whose own `when:` is gated on a set its rune has no copies for.
    fn unlock(&self, owner: Sym, stance: &Stance, unlock: &Unlock) -> Result<(), SettleError> {
        let Some(gate) = unlock.when.as_ref().and_then(|when| when.feature) else {
            return Ok(());
        };
        if self.renames(owner, gate) {
            return Ok(());
        }
        let text = |symbol: Sym| self.index.resolve(symbol);
        Err(SettleError::Plain(format!(
            "{}: the {} unlock of {}.{} is gated on {} in its `when:`, a set {} has no unlock for: drop that gate",
            engine::provenance_text(self.index, unlock.provenance.as_ref()),
            text(unlock.feature),
            text(owner),
            text(stance.name),
            text(gate),
            text(owner)
        )))
    }
}

/// Whether a left condition reads which letter or boundary is there and nothing of how the letter is drawn or joined.
fn reads_only_the_letter(cond: &Condition) -> bool {
    cond.stance.is_empty()
        && cond.joined_at.is_none()
        && cond.stroke.is_none()
        && cond.except_.iter().all(reads_only_the_letter)
}

/// The spec of the table `every-set`, from the spec the letters are written in, as the module doc describes; or the refusal of a record or a ligature it has no form for. The copies of a rune follow it, and the rest keeps the original's order.
pub fn derive(index: &SpecIndex) -> Result<Derived, SettleError> {
    let mut spec = index.spec().clone();
    let markers = marker_features(index);
    let sets: BTreeSet<&str> = markers
        .iter()
        .flat_map(|(_, sets)| sets)
        .map(|set| index.resolve(*set))
        .collect();
    if sets.len() > MOST_SETS {
        let sets: Vec<&str> = sets.into_iter().collect();
        return Err(SettleError::Plain(format!(
            "{} each rename a letter, and the table for every set holds the combinations of {MOST_SETS} sets at most",
            sets.join(", ")
        )));
    }
    let mut copies: HashMap<Sym, Vec<(Vec<Sym>, Sym)>> = HashMap::default();
    for (name, features) in &markers {
        let rune = index.rune(*name).expect("a marker rune is modeled");
        if rune.sequence.is_some() {
            return Err(ligature_refusal(index, rune, features));
        }
        let labels = subsets(features)
            .into_iter()
            .map(|sets| {
                let texts: Vec<&str> = sets.iter().map(|set| index.resolve(*set)).collect();
                let label = copy_label(index.resolve(*name), &texts);
                (sets, spec.symbols.intern(&label))
            })
            .collect();
        copies.insert(*name, labels);
    }
    let over = Copies {
        index,
        features: markers.into_iter().collect(),
        copies,
    };
    let mut runes: Table<Rune> = Table::new();
    for (name, rune) in index.runes().iter() {
        let mut rune = rune.clone();
        rewrite(&over, *name, &mut rune)?;
        let Some(states) = over.copies.get(name) else {
            runes.push(*name, rune);
            continue;
        };
        for (sets, label) in states {
            let codepoint = if sets.is_empty() {
                rune.codepoint
            } else {
                let position = i64::try_from(runes.len()).expect("a spec has few runes");
                Some(FIRST_COPY_CODEPOINT + position)
            };
            runes.push(
                *label,
                copy_of(&rune, *label, sets, &over.features[name], codepoint),
            );
        }
    }
    let registry = &mut spec.root.registry;
    registry.predicate_classes = mapped(&registry.predicate_classes, |members| {
        let mut members = over.expand(members);
        members.sort_by_key(|member| spec.symbols.resolve(*member));
        members
    });
    let mut families: Table<FamilyInfo> = Table::new();
    for (name, family) in registry.families.iter() {
        families.push(*name, family.clone());
        for (_, label) in over.copies.get(name).into_iter().flatten().skip(1) {
            let codepoint = runes
                .iter()
                .find(|(rune, _)| rune == label)
                .and_then(|(_, rune)| rune.codepoint);
            families.push(
                *label,
                FamilyInfo {
                    codepoint,
                    ..family.clone()
                },
            );
        }
    }
    registry.families = families;
    spec.root.runes = runes;
    let copies = over
        .copies
        .iter()
        .flat_map(|(bare, states)| {
            states.iter().map(|(sets, label)| {
                let copy = Copy {
                    bare: *bare,
                    sets: sets.clone(),
                };
                (*label, copy)
            })
        })
        .collect();
    Ok(Derived { spec, copies })
}

/// Which sets are on and which are off, as a message says it: `with ss05 on and ss03 off`.
pub fn sets_text(on: &BTreeSet<&str>, off: &BTreeSet<&str>) -> String {
    let listed = |sets: &BTreeSet<&str>| sets.iter().copied().collect::<Vec<_>>().join(", ");
    match (on.is_empty(), off.is_empty()) {
        (true, _) => format!("with {} off", listed(off)),
        (_, true) => format!("with {} on", listed(on)),
        _ => format!("with {} on and {} off", listed(on), listed(off)),
    }
}

/// Under which combinations of the sets each raw letter of the table `every-set` can stand in a text, a bit a combination: a copy under those that turn on, of its letter's sets, the copy's own and no other, and every other letter under all of them. The letters of one text always agree on the sets, so letters whose bits have none in common stand together in no text. Over any other spec there is one combination, and every letter stands under it.
#[derive(Debug)]
pub struct LetterCombinations {
    /// The sets, each by its bit in a combination's number.
    sets: Vec<Sym>,
    of: HashMap<Sym, u32>,
    every: u32,
}

/// The most sets that may rename letters: a [`LetterCombinations`] holds a bit a combination in four bytes, and [`derive`] refuses a spec with more.
const MOST_SETS: usize = 5;

impl LetterCombinations {
    pub fn new(index: &SpecIndex) -> Self {
        let copies: Vec<(Sym, &Copy)> = index
            .runes()
            .iter()
            .filter_map(|(name, _)| Some((*name, index.copy(*name)?)))
            .collect();
        let mut sets: Vec<Sym> = copies
            .iter()
            .flat_map(|(_, copy)| &copy.sets)
            .copied()
            .collect();
        sets.sort_unstable();
        sets.dedup();
        assert!(
            sets.len() <= MOST_SETS,
            "the derivation refuses more sets than the bits hold"
        );
        let own = |bare: Sym| -> Vec<Sym> {
            let held = copies.iter().filter(|(_, copy)| copy.bare == bare);
            held.flat_map(|(_, copy)| &copy.sets).copied().collect()
        };
        let of = copies
            .iter()
            .map(|(name, copy)| {
                let own = own(copy.bare);
                let stands = (0..1usize << sets.len()).filter(|on| {
                    sets.iter().enumerate().all(|(at, set)| {
                        !own.contains(set) || copy.sets.contains(set) == (on >> at & 1 == 1)
                    })
                });
                (*name, stands.fold(0u32, |bits, on| bits | 1 << on))
            })
            .collect();
        Self {
            of,
            every: u32::MAX >> (u32::BITS as usize - (1 << sets.len())),
            sets,
        }
    }

    /// The sets that tell the combinations `these` from `others`: those on in all of `these` and in none of `others`, and those off in all of `these` and on in all of `others`.
    fn apart<'i>(
        &self,
        index: &'i SpecIndex,
        these: u32,
        others: u32,
    ) -> (BTreeSet<&'i str>, BTreeSet<&'i str>) {
        let (mut on, mut off) = (BTreeSet::new(), BTreeSet::new());
        for (at, set) in self.sets.iter().enumerate() {
            let with = (0..u32::BITS)
                .filter(|combination| self.every >> combination & 1 == 1)
                .filter(|combination| combination >> at & 1 == 1)
                .fold(0u32, |bits, combination| bits | 1 << combination);
            if these & !with == 0 && others & with == 0 {
                on.insert(index.resolve(*set));
            } else if these & with == 0 && others & !with == 0 {
                off.insert(index.resolve(*set));
            }
        }
        (on, off)
    }

    /// The combinations a text that holds `token` can stand under. A boundary stands under all of them.
    pub fn of(&self, token: RightToken) -> u32 {
        token
            .rune()
            .and_then(|rune| self.of.get(&rune))
            .map_or(self.every, |bits| *bits)
    }

    /// The combinations a text that holds all of `tokens` can stand under: 0 when no text does.
    pub fn of_all(&self, tokens: impl IntoIterator<Item = RightToken>) -> u32 {
        tokens
            .into_iter()
            .fold(self.every, |bits, token| bits & self.of(token))
    }

    /// A bit for each combination.
    pub fn every(&self) -> u32 {
        self.every
    }

    /// The combinations each label of `labels` can stand under, by its id. An input label carries its letter's stance or lock after the letter's name, and a label that names no copy, a boundary or a slot the window does not carry among them, stands under every combination.
    pub fn of_labels(&self, index: &SpecIndex, labels: &LabelPool) -> Vec<u32> {
        (0..labels.len())
            .map(|id| {
                let text = labels.text(Label(id as u16));
                let name = text.split('.').next().unwrap_or(text);
                index
                    .sym_of(name)
                    .and_then(|rune| self.of.get(&rune))
                    .map_or(self.every, |bits| *bits)
            })
            .collect()
    }
}

/// A window of the table `every-set` that does not settle though its letters agree on the sets, when no text was known to hold it: its labels, the combinations its letters stand under, and the error.
pub struct Unsettled {
    pub window: [Label; 6],
    pub under: u32,
    pub error: SettleError,
}

/// The message the table `every-set` stops with over the windows `unsettled`, from the rows of all the windows that settled. The first one a text holds is reported as any other. Where no text holds any, the first says so: the settled letter on its left is one that only another combination of the sets makes, which the letters of the window do not show.
pub fn stopped(
    index: &SpecIndex,
    product: &mut FixpointProduct,
    unsettled: &[Unsettled],
) -> Result<String, String> {
    let combinations = LetterCombinations::new(index);
    let stands = combinations.of_labels(index, &product.labels);
    let fold_rows = fold::expand(product);
    let rows = LabelRows::new(product, &fold_rows);
    let na = product.labels.find(NA_LABEL);
    let chains = ParkedChains::over_each(&rows, |ids| {
        let raw = [ids[0], ids[2], ids[3], ids[4], ids[5]];
        raw.iter().fold(combinations.every(), |bits, label| {
            bits & stands[label.0 as usize]
        })
    })?;
    let letter = |label: Label| {
        let text: &str = product.labels.text(label);
        text.split(COPY_SEPARATOR).next().unwrap_or(text)
    };
    // The combinations that settle the window's left letter before the window's letters, whichever sets those are read with, and the ones among them that the window's own letters allow.
    let mut made = vec![0u32; unsettled.len()];
    for row in 0..rows.len() {
        let ids = rows.ids(row);
        for (held, made) in unsettled.iter().zip(&mut made) {
            let [input, left, right1, right2, right3, _] = held.window;
            let after = [(ids[2], input), (ids[3], right1)];
            let further = [(ids[4], right2), (ids[5], right3)];
            if rows.outcome_id(row) == left
                && after.iter().all(|(row, own)| letter(*row) == letter(*own))
                && further.iter().all(|(row, own)| {
                    Some(*row) == na || Some(*own) == na || letter(*row) == letter(*own)
                })
            {
                *made |= chains.reached_under(row);
            }
        }
    }
    if let Some((held, _)) = unsettled
        .iter()
        .zip(&made)
        .find(|(held, made)| held.under & **made != 0)
    {
        return Ok(held.error.to_string());
    }
    let held = &unsettled[0];
    let window = product.labels.spelled(&held.window);
    let mut message = held.error.to_string();
    if !message.contains("example window:") {
        message.push_str(&format!(
            "\n  example window: {}",
            certificate::window_text(&window)
        ));
    }
    let (on, off) = combinations.apart(index, made[0], held.under);
    let form = if made[0] == 0 {
        "a form it takes here under no combination of the sets".to_owned()
    } else if on.is_empty() && off.is_empty() {
        "a form it takes here only with other sets on than the letters after it".to_owned()
    } else {
        format!(
            "a form it takes here only {}, and the letters after it stand {}",
            sets_text(&on, &off),
            sets_text(&off, &on)
        )
    };
    let settled = if message.contains("paste-ready resolve") {
        " The resolve above, without a `feature:`, settles it."
    } else {
        ""
    };
    Ok(format!(
        "{}\n  No text holds this window: its first letter is {}, {form}. The build stops at it all the same.{settled}",
        spoken(index, &message),
        window[1]
    ))
}

/// The sets under which `runes`, raw letters of one window, stand beside each other, or `None` when no set renames any of them. A window of the enumeration may mix the copies of a letter, which no text does, and the note says so and gives each letter's own sets.
pub fn sets_note(index: &SpecIndex, runes: &[Sym]) -> Option<String> {
    let mut states: Vec<(&str, BTreeSet<&str>, BTreeSet<&str>)> = Vec::new();
    for rune in runes {
        let Some(copy) = index.copy(*rune) else {
            continue;
        };
        let texts = |copy: &Copy| -> BTreeSet<&str> {
            copy.sets.iter().map(|set| index.resolve(*set)).collect()
        };
        let on = texts(copy);
        let off = index
            .copies(copy.bare)
            .into_iter()
            .filter_map(|other| index.copy(other))
            .flat_map(texts)
            .filter(|set| !on.contains(set))
            .collect();
        let state = (index.resolve(copy.bare), on, off);
        if !states.contains(&state) {
            states.push(state);
        }
    }
    if states.is_empty() {
        return None;
    }
    let on: BTreeSet<&str> = states.iter().flat_map(|(_, on, _)| on).copied().collect();
    let off: BTreeSet<&str> = states.iter().flat_map(|(_, _, off)| off).copied().collect();
    if on.is_disjoint(&off) {
        return Some(sets_text(&on, &off));
    }
    let letters: Vec<String> = states
        .iter()
        .map(|(rune, on, off)| format!("{rune} {}", sets_text(on, off)))
        .collect();
    Some(format!("in a window no text holds: {}", letters.join(", ")))
}

/// `message` with each copy's name written as its letter and the sets it is the letter's copy for, in place: `qsTea with ss05`. It suits a rule, whose slots list several copies of one letter side by side, where [`spoken`]'s one note for the whole message would not say which is which.
pub fn spoken_in_place(index: &SpecIndex, message: &str) -> String {
    let mut out = message.to_owned();
    let mut copies: Vec<(&str, String)> = index
        .runes()
        .iter()
        .filter_map(|(name, _)| index.copy(*name).map(|copy| (*name, copy)))
        .filter(|(_, copy)| !copy.sets.is_empty())
        .map(|(name, copy)| {
            let on: Vec<&str> = copy.sets.iter().map(|set| index.resolve(*set)).collect();
            let letter = index.resolve(copy.bare);
            (
                index.resolve(name),
                format!("{letter} with {}", on.join(" and ")),
            )
        })
        .collect();
    copies.sort_by_key(|(name, _)| std::cmp::Reverse(name.len()));
    for (name, said) in copies {
        out = out.replace(name, &said);
    }
    out
}

/// A message about the every-set spec as a reader of the rune files knows its letters: each marker copy's name is its letter's, and the sets that are on in the copies it named follow in parentheses. A message that names no copy comes back as it is, as does every message over another spec.
pub fn spoken(index: &SpecIndex, message: &str) -> String {
    let mut out = String::with_capacity(message.len());
    let mut named: Vec<Sym> = Vec::new();
    let part_of_name =
        |letter: char| letter.is_ascii_alphanumeric() || letter == '_' || letter == COPY_SEPARATOR;
    let mut rest = message;
    while !rest.is_empty() {
        let end = rest
            .find(|letter| !part_of_name(letter))
            .unwrap_or(rest.len());
        let (word, after) = rest.split_at(end);
        match index.sym_of(word).filter(|_| word.contains(COPY_SEPARATOR)) {
            Some(rune) if index.copy(rune).is_some() => {
                out.push_str(index.resolve(index.bare(rune)));
                named.push(rune);
            }
            _ => out.push_str(word),
        }
        let gap = after.find(part_of_name).unwrap_or(after.len());
        out.push_str(&after[..gap]);
        rest = &after[gap..];
    }
    if let Some(note) = sets_note(index, &named) {
        out.push_str(&format!(" ({note})"));
    }
    out
}

fn mapped<T, U>(table: &Table<T>, value: impl Fn(&T) -> U) -> Table<U> {
    let mut out = Table::new();
    for (key, held) in table.iter() {
        out.push(*key, value(held));
    }
    out
}

/// Write one rune's conditions, groups and gated records over the copies, before it is copied itself.
fn rewrite(over: &Copies<'_>, name: Sym, rune: &mut Rune) -> Result<(), SettleError> {
    let policy = &mut rune.policy;
    for list in [
        &mut policy.refuse,
        &mut policy.prefer,
        &mut policy.extend,
        &mut policy.contract,
        &mut policy.resolve,
    ] {
        for record in list {
            over.record(name, record)?;
        }
    }
    policy.groups = mapped(&policy.groups, |members| over.expand(members));
    policy.resolve = policy
        .resolve
        .iter()
        .flat_map(|record| match record.against {
            Some((rune, id)) if over.copies.contains_key(&rune) => over
                .expand(&[rune])
                .into_iter()
                .map(|label| PolicyRecord {
                    against: Some((label, id)),
                    ..record.clone()
                })
                .collect(),
            _ => vec![record.clone()],
        })
        .collect();
    let mut stances: Table<Stance> = Table::new();
    for (key, stance) in rune.stances.iter() {
        let mut stance = stance.clone();
        for unlock in &mut stance.surface.unlocks {
            if let Some(when) = unlock.when.as_mut() {
                over.when(when);
            }
        }
        for unlock in &stance.surface.unlocks {
            over.unlock(name, &stance, unlock)?;
        }
        for rows in [&mut stance.surface.entries, &mut stance.surface.exits] {
            *rows = mapped(rows, |row| {
                let mut row = row.clone();
                for cond in &mut row.scope {
                    over.condition(cond);
                }
                row
            });
        }
        stances.push(*key, stance);
    }
    rune.stances = stances;
    Ok(())
}

/// One copy of a rewritten marker rune: of what the rune's `own` sets gate, the unlocks and records under these sets alone. A gate on any other set is a prefer's, whose right slot carries it ([`Copies::record`]), so every copy holds that record.
fn copy_of(rune: &Rune, label: Sym, sets: &[Sym], own: &[Sym], codepoint: Option<i64>) -> Rune {
    let on = |when: &When| {
        when.feature
            .is_none_or(|feature| sets.contains(&feature) || !own.contains(&feature))
    };
    let mut copy = rune.clone();
    copy.name = label;
    copy.codepoint = codepoint;
    copy.stances = mapped(&rune.stances, |stance| {
        let mut stance = stance.clone();
        stance
            .surface
            .unlocks
            .retain(|unlock| sets.contains(&unlock.feature) && unlock.when.as_ref().is_none_or(on));
        stance
    });
    for list in [
        &mut copy.policy.refuse,
        &mut copy.policy.prefer,
        &mut copy.policy.extend,
        &mut copy.policy.contract,
        &mut copy.policy.resolve,
    ] {
        list.retain(|record| on(&record.when));
    }
    copy
}

/// The refusal of a ligature that a set changes.
fn ligature_refusal(index: &SpecIndex, rune: &Rune, features: &[Sym]) -> SettleError {
    let sets: Vec<&str> = features.iter().map(|set| index.resolve(*set)).collect();
    let letters: Vec<String> = rune
        .sequence
        .iter()
        .flatten()
        .map(|letter| format!("{}.yaml", index.resolve(*letter)))
        .collect();
    SettleError::Plain(format!(
        "{} is a ligature and changes with {}, but a ligature forms before the font reads which sets are on, so it has one form under all of them: write the change in {}, or take the set off",
        index.resolve(rune.name),
        sets.join(", "),
        letters.join(" or ")
    ))
}

/// The small spec the every-set tests are built over, and the record builders they add to it with.
#[cfg(test)]
pub(crate) mod fixture {
    use crate::index::SpecIndex;
    use crate::index::fixtures::{
        self, condition, map, names, policy, quote, record, registry, row, rune, seq, stance,
        surface, when,
    };

    pub fn family(names: &[&str]) -> String {
        condition(&[("family", &fixtures::names(names))])
    }

    fn rows(heights: &[&str]) -> String {
        let rows: Vec<(&str, String)> = heights
            .iter()
            .map(|height| (*height, row(height, &[])))
            .collect();
        let rows: Vec<(&str, &str)> = rows.iter().map(|(key, row)| (*key, row.as_str())).collect();
        map(&rows)
    }

    /// One unlock row for a set, adding an entry, an exit or neither.
    pub fn unlock(
        set: &str,
        entry: Option<&str>,
        exit: Option<&str>,
        gate: Option<&str>,
    ) -> String {
        let height = |height: Option<&str>| height.map_or("null".to_owned(), quote);
        let when = gate.map_or("null".to_owned(), |set| when(&[("feature", &quote(set))]));
        format!(
            r#"{{"feature":{},"entry":{},"exit":{},"pairing":null,"when":{when},"why":null,"provenance":["runes.yaml","unlocks"]}}"#,
            quote(set),
            height(entry),
            height(exit),
        )
    }

    /// One letter with a single stance of these entries, exits and unlocks, and these policy lists.
    pub struct Letter<'a> {
        pub name: &'a str,
        pub entries: &'a [&'a str],
        pub exits: &'a [&'a str],
        pub unlocks: Vec<String>,
        pub policy: Vec<(&'a str, Vec<String>)>,
        pub sequence: Option<&'a [&'a str]>,
    }

    impl<'a> Letter<'a> {
        pub fn new(name: &'a str, entries: &'a [&'a str], exits: &'a [&'a str]) -> Self {
            Self {
                name,
                entries,
                exits,
                unlocks: Vec::new(),
                policy: Vec::new(),
                sequence: None,
            }
        }

        fn json(&self, position: usize) -> String {
            let unlocks: Vec<&str> = self.unlocks.iter().map(String::as_str).collect();
            let surface = surface(&[
                ("entries", &rows(self.entries)),
                ("exits", &rows(self.exits)),
                ("unlocks", &seq(&unlocks)),
            ]);
            let lists: Vec<(&str, String)> = self
                .policy
                .iter()
                .map(|(kind, records)| {
                    let records: Vec<&str> = records.iter().map(String::as_str).collect();
                    (*kind, seq(&records))
                })
                .collect();
            let lists: Vec<(&str, &str)> = lists
                .iter()
                .map(|(kind, list)| (*kind, list.as_str()))
                .collect();
            let stances = map(&[("sole", &stance("sole", &[("surface", &surface)]))]);
            let policy = policy(&lists);
            let mut fields = vec![("stances", stances.as_str()), ("policy", policy.as_str())];
            let (codepoint, sequence);
            match self.sequence {
                Some(letters) => {
                    sequence = names(letters);
                    fields.push(("sequence", &sequence));
                }
                None => {
                    codepoint = (0xE650 + position).to_string();
                    fields.push(("codepoint", &codepoint));
                }
            }
            rune(self.name, &fields)
        }
    }

    /// A policy record of `kind`, from its `when:` fields and its own.
    pub fn rule(kind: &str, gates: &[(&str, &str)], own: &[(&str, &str)]) -> String {
        let (kind, when) = (quote(kind), when(gates));
        let provenance = names(&["qsX.yaml", "policy[0]"]);
        let mut fields = vec![
            ("kind", kind.as_str()),
            ("when", when.as_str()),
            ("provenance", provenance.as_str()),
        ];
        fields.extend_from_slice(own);
        record(&fields)
    }

    /// ·Tea with an entry unlock for ss03 and an exit unlock for ss05, and ·It with an exit unlock for ss04.
    pub fn letters() -> Vec<Letter<'static>> {
        let mut tea = Letter::new("qsTea", &["baseline"], &["baseline"]);
        tea.unlocks = vec![
            unlock("ss03", Some("x-height"), None, None),
            unlock("ss05", None, Some("x-height"), None),
        ];
        let mut it = Letter::new("qsIt", &["baseline", "x-height"], &["baseline"]);
        it.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
        vec![
            Letter::new("qsPea", &["baseline"], &["x-height"]),
            tea,
            Letter::new("qsMay", &["x-height"], &["baseline", "x-height"]),
            it,
        ]
    }

    /// [`letters`] with everything a copy could settle differently in: ·Tea in conflict with itself where it is doubled and settling it, a condition on ·Tea from each side, gated and not, one two letters off, ·Owe with no entry but its unlock's, a ligature of ·Tea and ·It that yields to its letters before a join, and one of ·Pea and ·May that yields before ·Tea under every set but ss03, and so nowhere.
    pub fn busy_letters() -> Vec<Letter<'static>> {
        let exit = |height: &str| map(&[("exit", &quote(height))]);
        let mut letters = letters();
        letters[1].policy = vec![
            (
                "refuse",
                vec![rule(
                    "refuse",
                    &[("right", &family(&["qsMay"])), ("feature", "\"ss05\"")],
                    &[("exit", "\"baseline\"")],
                )],
            ),
            (
                "prefer",
                vec![
                    rule(
                        "prefer",
                        &[
                            ("left", &condition(&[("is_token", "\"boundary\"")])),
                            ("right", &family(&["qsTea"])),
                        ],
                        &[
                            ("id", "\"mine\""),
                            ("mode", "\"absolute\""),
                            ("cell", &exit("baseline")),
                        ],
                    ),
                    rule(
                        "prefer",
                        &[("left", &family(&["qsTea"]))],
                        &[
                            ("id", "\"theirs\""),
                            ("mode", "\"absolute\""),
                            ("cell", &map(&[("entry", "\"none\"")])),
                        ],
                    ),
                ],
            ),
            (
                "resolve",
                vec![rule(
                    "resolve",
                    &[],
                    &[
                        ("against", &names(&["qsTea", "theirs"])),
                        ("pick", &exit("baseline")),
                    ],
                )],
            ),
        ];
        letters[2].policy = vec![
            (
                "refuse",
                vec![rule(
                    "refuse",
                    &[("right", &family(&["qsTea"])), ("feature", "\"ss03\"")],
                    &[("exit", "\"baseline\"")],
                )],
            ),
            (
                "extend",
                vec![rule(
                    "extend",
                    &[("left", &family(&["qsTea", "qsIt"]))],
                    &[("entry", "\"x-height\""), ("by", "1")],
                )],
            ),
        ];
        let then = family(&["qsTea"]);
        letters[3].policy = vec![(
            "refuse",
            vec![rule(
                "refuse",
                &[(
                    "right",
                    &condition(&[("family", &names(&["qsPea", "qsIt"])), ("then", &then)]),
                )],
                &[("exit", "\"baseline\"")],
            )],
        )];
        let mut owe = Letter::new("qsOwe", &[], &["baseline"]);
        owe.unlocks = vec![unlock("ss07", Some("x-height"), None, None)];
        letters.push(owe);
        let mut yielding = Letter::new("qsTea_qsIt", &["baseline"], &[]);
        yielding.sequence = Some(&["qsTea", "qsIt"]);
        letters.push(yielding);
        let mut formed = Letter::new("qsPea_qsMay", &["baseline"], &["x-height"]);
        formed.sequence = Some(&["qsPea", "qsMay"]);
        letters.push(formed);
        letters
    }

    pub fn dump_of(letters: &[Letter<'_>]) -> String {
        let runes: Vec<(&str, String)> = letters
            .iter()
            .enumerate()
            .map(|(position, letter)| (letter.name, letter.json(position)))
            .collect();
        let runes: Vec<(&str, &str)> = runes
            .iter()
            .map(|(name, rune)| (*name, rune.as_str()))
            .collect();
        let families: Vec<(&str, String)> = letters
            .iter()
            .map(|letter| {
                let sequence = letter.sequence.map_or("null".to_owned(), names);
                (
                    letter.name,
                    format!(r#"{{"codepoint":null,"sequence":{sequence}}}"#),
                )
            })
            .collect();
        let families: Vec<(&str, &str)> = families
            .iter()
            .map(|(name, info)| (*name, info.as_str()))
            .collect();
        let registry = registry(&[
            ("heights", &map(&[("baseline", "0"), ("x-height", "5")])),
            (
                "boundary_tokens",
                &map(&[
                    ("space", r#"{"codepoint":32,"splits_runs":true}"#),
                    ("zwnj", r#"{"codepoint":8204,"splits_runs":false}"#),
                    ("namer-dot", r#"{"codepoint":183,"splits_runs":false}"#),
                ]),
            ),
            (
                "predicate_classes",
                &map(&[("shorts", &names(&["qsIt", "qsTea"]))]),
            ),
            ("families", &map(&families)),
        ]);
        fixtures::dump(&map(&runes), &registry)
    }

    pub fn index_of(letters: &[Letter<'_>]) -> SpecIndex {
        fixtures::index_of(&dump_of(letters))
    }
}

#[cfg(test)]
mod tests {
    use super::fixture::{Letter, busy_letters, family, index_of, letters, rule, unlock};
    use super::*;
    use crate::engine::{Engine, EngineModes, Slots};
    use crate::fixpoint::{EnumerationModes, enumerate_transitions};
    use crate::fold::fold_product;
    use crate::index::fixtures::{condition, map, names, quote, sym};
    use crate::replay::{Replay, TextSet};
    use crate::stream::{FixpointProduct, TransitionRow};
    use crate::types::{
        EDGE, LeftContext, NAMER_DOT, RightToken, SPACE, Settled, TokenKind, ZWNJ, cell_label,
    };
    use crate::walk::{Walk, spell_text};

    fn refusal(letters: &[Letter<'_>]) -> String {
        derive(&index_of(letters))
            .expect_err("the derivation refuses the spec")
            .to_string()
    }

    fn rune<'a>(derived: &'a Derived, name: &str) -> &'a Rune {
        let spec = &derived.spec;
        spec.root
            .runes
            .iter()
            .find(|(held, _)| spec.symbols.resolve(*held) == name)
            .map_or_else(
                || panic!("the derived spec models {name}"),
                |(_, rune)| rune,
            )
    }

    fn texts(derived: &Derived, symbols: &[Sym]) -> Vec<String> {
        symbols
            .iter()
            .map(|symbol| derived.spec.symbols.resolve(*symbol).to_owned())
            .collect()
    }

    const TEAS: [&str; 4] = ["qsTea", "qsTea@ss03", "qsTea@ss05", "qsTea@ss03_ss05"];

    #[test]
    fn each_state_of_a_renamed_letter_is_a_rune_of_its_own_with_its_own_unlocks() {
        let derived = derive(&index_of(&letters())).expect("the spec derives");
        let names: Vec<Sym> = derived
            .spec
            .root
            .runes
            .iter()
            .map(|(name, _)| *name)
            .collect();
        assert_eq!(
            texts(&derived, &names),
            [&["qsPea"], &TEAS[..], &["qsMay", "qsIt", "qsIt@ss04"]].concat()
        );
        let families: Vec<Sym> = derived
            .spec
            .root
            .registry
            .families
            .iter()
            .map(|(name, _)| *name)
            .collect();
        assert_eq!(families, names, "the registry knows each of them");
        for (name, unlocks) in
            TEAS.iter()
                .zip([vec![], vec!["ss03"], vec!["ss05"], vec!["ss03", "ss05"]])
        {
            let rune = rune(&derived, name);
            let held: Vec<Sym> = rune
                .stances
                .iter()
                .flat_map(|(_, stance)| &stance.surface.unlocks)
                .map(|unlock| unlock.feature)
                .collect();
            assert_eq!(texts(&derived, &held), unlocks, "{name}");
            assert_eq!(derived.spec.symbols.resolve(rune.name), *name);
        }
        let codepoints: HashSet<Option<i64>> = derived
            .spec
            .root
            .runes
            .iter()
            .map(|(_, rune)| rune.codepoint)
            .collect();
        assert_eq!(
            codepoints.len(),
            8,
            "every rune has a code point of its own"
        );
        let (_, shorts) = &derived
            .spec
            .root
            .registry
            .predicate_classes
            .iter()
            .next()
            .expect("one class");
        assert_eq!(
            texts(&derived, shorts),
            [
                "qsIt",
                "qsIt@ss04",
                "qsTea",
                "qsTea@ss03",
                "qsTea@ss03_ss05",
                "qsTea@ss05"
            ]
        );
    }

    #[test]
    fn a_gate_moves_into_the_right_slot_and_leaves_the_left_naming_every_copy() {
        let mut letters = letters();
        letters[2].policy = vec![(
            "extend",
            vec![rule(
                "extend",
                &[
                    ("left", &family(&["qsTea"])),
                    ("right", &family(&["qsTea"])),
                    ("feature", "\"ss03\""),
                ],
                &[("exit", "\"baseline\""), ("by", "1")],
            )],
        )];
        let derived = derive(&index_of(&letters)).expect("the right slot confines it");
        let when = &rune(&derived, "qsMay").policy.extend[0].when;
        assert_eq!(when.feature, None);
        assert_eq!(
            texts(&derived, &when.left.as_ref().expect("a left").family),
            TEAS
        );
        assert_eq!(
            texts(&derived, &when.right.as_ref().expect("a right").family),
            ["qsTea@ss03", "qsTea@ss03_ss05"]
        );
    }

    /// The shape ·Utter would write against ·Tea: no glyph ·Tea settles to says whether ss05 was on.
    #[test]
    fn a_gate_only_the_left_slot_confines_is_refused_with_what_to_write() {
        let mut letters = letters();
        letters[2].policy = vec![(
            "extend",
            vec![rule(
                "extend",
                &[("left", &family(&["qsTea"])), ("feature", "\"ss05\"")],
                &[("entry", "\"x-height\""), ("by", "1")],
            )],
        )];
        assert_eq!(
            refusal(&letters),
            "qsX.yaml:policy[0]: qsMay's `extend:` is gated on ss05, which changes only qsTea, and it names them only in its `left:`, where a letter that has settled keeps no trace of the set: write the record in qsTea.yaml instead, on its `exit:`, with `right: {family: [qsMay]}` and `feature: ss05`"
        );
    }

    /// A record about its letter's own exit has no counterpart on the letter before it.
    #[test]
    fn a_left_confined_gate_on_the_letters_own_exit_is_refused_without_that_advice() {
        let mut letters = letters();
        letters[2].policy = vec![(
            "refuse",
            vec![rule(
                "refuse",
                &[("left", &family(&["qsTea"])), ("feature", "\"ss05\"")],
                &[("exit", "\"baseline\"")],
            )],
        )];
        let said = refusal(&letters);
        assert!(
            said.ends_with("keeps no trace of the set: take its `feature:` off, or name those letters in its `right:`"),
            "{said}"
        );
    }

    #[test]
    fn a_gate_no_slot_confines_is_refused() {
        for right in [None, Some(&["qsTea", "qsPea"][..])] {
            let mut letters = letters();
            let right = right.map_or("null".to_owned(), family);
            letters[2].policy = vec![(
                "refuse",
                vec![rule(
                    "refuse",
                    &[("right", &right), ("feature", "\"ss05\"")],
                    &[("exit", "\"baseline\"")],
                )],
            )];
            assert_eq!(
                refusal(&letters),
                "qsX.yaml:policy[0]: qsMay's `refuse:` is gated on ss05, which changes only qsTea, so it needs a `right: family:` that names only those letters"
            );
        }
    }

    /// A gated prefer of a letter no set renames, and a gated resolve whose `right:` names no letter the set renames, and what each refusal says to write.
    #[test]
    fn a_gated_record_with_no_form_for_every_set_is_refused_with_what_to_write() {
        let tea = family(&["qsTea"]);
        let refused_under = |slot: &str, kind: &'static str, own: &[(&str, &str)]| {
            let mut letters = letters();
            let gates = [(slot, tea.as_str()), ("feature", "\"ss05\"")];
            letters[2].policy = vec![(kind, vec![rule(kind, &gates, own)])];
            refusal(&letters)
        };
        let refused = |kind, own: &[(&str, &str)]| refused_under("right", kind, own);
        let exit = map(&[("exit", "\"x-height\"")]);
        let entry = map(&[("entry", "\"none\"")]);
        assert_eq!(
            refused("prefer", &[("mode", "\"absolute\""), ("cell", &entry)]),
            "qsX.yaml:policy[0]: qsMay's `prefer:` is gated on ss05, which changes only qsTea, but a gated `prefer:` of another letter applies while the letters after it are still unknown, whichever sets are on, unless it is about its `exit:` alone: say here what must not join, with a `refuse:` gated on the same set whose `right: family:` names only those letters"
        );
        assert!(
            refused_under("left", "prefer", &[("mode", "\"absolute\""), ("cell", &entry)]).ends_with(
                "keeps no trace of the set: write the record in qsTea.yaml instead, on its `exit:`, with `right: {family: [qsMay]}` and `feature: ss05`, which is close and not the same, since it is weighed when the letter before settles and against that letter's other records, so check the pair in longer words"
            )
        );
        assert!(
            refused_under(
                "left",
                "prefer",
                &[("mode", "\"absolute\""), ("cell", &exit)]
            )
            .ends_with("keeps no trace of the set: take its `feature:` off, or name those letters in its `right:`")
        );
        let resolve = |slot: &str, against: &str| {
            let against = names(&[against, "theirs"]);
            refused_under(slot, "resolve", &[("against", &against), ("pick", &exit)])
        };
        assert!(resolve("left", "qsTea").ends_with(
            ", so it needs a `right: family:` that names only those letters, or, for a pair that qsMay ends, a place in qsTea.yaml, with `against:` naming the record of qsMay it settles"
        ));
        assert!(
            resolve("left", "qsPea")
                .ends_with(", so it needs a `right: family:` that names only those letters")
        );
    }

    /// `busy_letters` with one more prefer of the letter at `at`, about its exit before ·Tea under ss05.
    fn with_a_prefer(
        at: usize,
        conditions: &[(&str, &str)],
        own: &[(&str, &str)],
    ) -> Vec<Letter<'static>> {
        let tea = family(&["qsTea"]);
        let mut when = conditions.to_vec();
        if !conditions.iter().any(|(slot, _)| *slot == "right") {
            when.push(("right", tea.as_str()));
        }
        when.push(("feature", "\"ss05\""));
        let mut fields = vec![("mode", "\"absolute\"")];
        fields.extend_from_slice(own);
        let record = rule("prefer", &when, &fields);
        let mut letters = busy_letters();
        match letters[at]
            .policy
            .iter_mut()
            .find(|(kind, _)| *kind == "prefer")
        {
            Some((_, records)) => records.push(record),
            None => letters[at].policy.push(("prefer", vec![record])),
        }
        letters
    }

    /// ·May, which no set renames, and ·It, which another set than the record's does: every copy of ·It holds the record.
    #[test]
    fn a_gated_prefer_about_the_exit_alone_is_carried_by_its_right_slot() {
        let none = map(&[("exit", "\"none\"")]);
        for (at, owners) in [(2, vec!["qsMay"]), (3, vec!["qsIt", "qsIt@ss04"])] {
            let letters = with_a_prefer(at, &[], &[("cell", &none)]);
            assert_eq!(settles_as_under_its_sets(&letters, 400), 0);
            let derived = derive(&index_of(&letters)).expect("the right slot confines it");
            for owner in owners {
                let prefers = &rune(&derived, owner).policy.prefer;
                let when = &prefers.last().expect("the copy holds the prefer").when;
                assert_eq!(texts(&derived, when.feature.as_slice()), ["ss05"]);
                assert_eq!(
                    texts(&derived, &when.right.as_ref().expect("a right").family),
                    ["qsTea@ss05", "qsTea@ss03_ss05"]
                );
            }
        }
    }

    /// Each refusal of a prefer another letter's set gates says what is wrong with that one.
    #[test]
    fn a_gated_prefer_that_could_speak_ahead_is_refused_with_the_reason() {
        let none = map(&[("exit", "\"none\"")]);
        let refused = |letters: &[Letter<'_>], reason: &str| {
            let said = refusal(letters);
            assert!(
                said.contains(&format!("whichever sets are on, unless {reason}: say here")),
                "{said}"
            );
        };
        let joined = condition(&[("joined_at", "\"baseline\"")]);
        let excepted = condition(&[("except_", &format!("[{joined}]"))]);
        let own = "its `self:` says nothing of how its own letter is joined";
        let before =
            "its `left:` says only which letters come before, not how they are drawn or joined";
        for (state, reason) in [
            (("self_entry", "\"live\""), own),
            (("self_exit", "\"none\""), own),
            (("left", joined.as_str()), before),
            (("left", excepted.as_str()), before),
        ] {
            refused(&with_a_prefer(2, &[state], &[("cell", &none)]), reason);
        }
        let exit_alone = "it is about its `exit:` alone";
        let entry = map(&[("entry", "\"none\"")]);
        for own in [
            [("cell", entry.as_str()), ("over", "null")],
            [("cell", none.as_str()), ("over", entry.as_str())],
            [("cell", none.as_str()), ("stance", "\"sole\"")],
        ] {
            refused(&with_a_prefer(2, &[], &own), exit_alone);
        }
        let mut never_alone = with_a_prefer(2, &[], &[("cell", &none)]);
        never_alone[2].policy[0]
            .1
            .push(rule("refuse", &[], &[("stance", "\"sole\"")]));
        refused(
            &never_alone,
            "qsMay has a stance that can stand with no join on either side, whatever is beside it",
        );
        for right in ["null".to_owned(), family(&["qsTea", "qsPea"])] {
            let said = refusal(&with_a_prefer(2, &[("right", &right)], &[("cell", &none)]));
            assert!(
                said.ends_with("changes only qsTea, so it needs a `right: family:` that names only those letters"),
                "{said}"
            );
        }
    }

    /// Settles every text of up to four of these letters, or a space, under each combination of their sets, over the copies and over the letters as written, and asserts that the two agree.
    fn every_short_text_settles_as_under_its_sets(letters: &[Letter<'_>]) {
        let index = index_of(letters);
        let every = index.every_set().expect("the spec derives");
        let sets = sets_of(&index);
        let markers = marker_features(&index);
        let mut tokens = typed(&index);
        tokens.push(SPACE);
        let mut copies = Walk::new(&every, sets.clone(), EngineModes::default());
        for on in subsets(&sets) {
            let mut original = Walk::new(&index, on.clone(), EngineModes::default());
            let named = |token: &RightToken| {
                let Some(rune) = token.rune() else {
                    return *token;
                };
                let own = markers.iter().find(|(marker, _)| *marker == rune);
                let held = |copy: &Sym| {
                    own.is_none_or(|(_, own)| {
                        let sets = &every.copy(*copy).expect("a copy").sets;
                        own.iter().all(|set| on.contains(set) == sets.contains(set))
                    })
                };
                let copy = every.copies(rune).into_iter().find(held);
                every
                    .letter(copy.expect("each state has a copy"))
                    .expect("a copy has a token")
            };
            for length in 1..=4 {
                for mut at in 0..tokens.len().pow(length) {
                    let text: Vec<RightToken> = (0..length)
                        .map(|_| {
                            let token = tokens[at % tokens.len()];
                            at /= tokens.len();
                            token
                        })
                        .collect();
                    let renamed: Vec<RightToken> = text.iter().map(named).collect();
                    assert_eq!(
                        settled(&mut copies, &renamed).ok(),
                        settled(&mut original, &text).ok(),
                        "{} with {:?} on",
                        spell_text(&index, &text),
                        on.iter().map(|set| index.resolve(*set)).collect::<Vec<_>>()
                    );
                }
            }
        }
    }

    /// ·Pea's prefers and ·It's, all gated on ss04, which renames ·It alone, disagree on ·Pea·It, and which two meet at ·Pea's resolves depends on how the four rank: ·Pea·It·It is `·Pea ~x~ ·It ~b~ ·It`. However ·It's own `right:` lists ·It, it ranks inside ·Pea's.
    #[test]
    fn prefers_of_two_letters_gated_on_one_set_rank_as_they_are_written() {
        let both: &[&str] = &["baseline", "x-height"];
        let cell = |side: &str, height: &str| map(&[(side, &quote(height))]);
        let it = family(&["qsIt"]);
        let no = family(&["qsNo"]);
        let before = |listed: &[(&str, &str)], then: Option<&str>| {
            let mut fields = listed.to_vec();
            fields.extend(then.map(|then| ("then", then)));
            condition(&fields)
        };
        let named = names(&["qsIt"]);
        let others = format!("[{}]", family(&["qsPea", "qsNo"]));
        let twice = format!("[{}]", condition(&[("except_", &format!("[{it}]"))]));
        let twice_named = before(&[("family", &named)], Some(&it));
        let deeper = before(
            &[("family", &named)],
            Some(&before(&[("family", &named)], Some(&no))),
        );
        // What ·Pea's second prefer reads after ·It, what follows ·It in ·It's own, and which of ·Pea's resolves there are.
        for (second, own_then, resolves) in [
            (("word", "\"initial\""), None, 2),
            (("word", "\"initial\""), None, 1),
            (("right", twice_named.as_str()), None, 2),
            (("right", twice_named.as_str()), None, 1),
            (("right", deeper.as_str()), Some(no.as_str()), 2),
        ] {
            for listed in [
                ("family", named.as_str()),
                ("except_", others.as_str()),
                ("except_", twice.as_str()),
            ] {
                let prefer = |id: &str, gates: &[(&str, &str)], cell: &str, over: Option<&str>| {
                    let id = quote(id);
                    let mut when = vec![("feature", "\"ss04\"")];
                    when.extend_from_slice(gates);
                    let mut own = vec![
                        ("id", id.as_str()),
                        ("mode", "\"absolute\""),
                        ("cell", cell),
                    ];
                    own.extend(over.map(|over| ("over", over)));
                    rule("prefer", &when, &own)
                };
                let resolve = |id: &str, height: &str| {
                    rule(
                        "resolve",
                        &[("right", &it)],
                        &[
                            ("against", &names(&["qsIt", id])),
                            ("pick", &cell("exit", height)),
                        ],
                    )
                };
                let mut pea = Letter::new("qsPea", both, both);
                let mut wide = vec![("right", it.as_str())];
                if second.0 != "right" {
                    wide.push(second);
                } else {
                    wide = vec![second];
                }
                let resolves_written = [resolve("a", "x-height"), resolve("b", "baseline")];
                pea.policy = vec![
                    (
                        "prefer",
                        vec![
                            prefer(
                                "r1",
                                &[("right", &it)],
                                &cell("exit", "baseline"),
                                Some(&cell("exit", "x-height")),
                            ),
                            prefer(
                                "r4",
                                &wide,
                                &cell("exit", "none"),
                                Some(&cell("exit", "baseline")),
                            ),
                        ],
                    ),
                    ("resolve", resolves_written[..resolves].to_vec()),
                ];
                let mut own = Letter::new("qsIt", both, both);
                own.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
                let left = family(&["qsPea"]);
                let right = before(&[listed], own_then);
                let gates = [("left", left.as_str()), ("right", right.as_str())];
                own.policy = vec![(
                    "prefer",
                    vec![
                        prefer(
                            "b",
                            &gates,
                            &cell("entry", "x-height"),
                            Some(&cell("entry", "none")),
                        ),
                        prefer("a", &gates, &cell("entry", "x-height"), None),
                    ],
                )];
                let letters = [pea, own, Letter::new("qsNo", both, both)];
                every_short_text_settles_as_under_its_sets(&letters);
            }
        }
    }

    /// Every two prefers rank over the copies as they do as written: two of one letter, one of each of two, gated on one set, on two, or on none, with the letters around them listed every way a condition can.
    #[test]
    fn every_two_prefers_rank_over_the_copies_as_they_are_written() {
        let named = |list: &[&str]| ("family", names(list));
        let write = |fields: &[(&str, String)]| {
            let fields: Vec<(&str, &str)> = fields
                .iter()
                .map(|(key, value)| (*key, value.as_str()))
                .collect();
            condition(&fields)
        };
        let except = |entry: String| ("except_", format!("[{entry}]"));
        let (tea, pea) = (family(&["qsTea"]), family(&["qsPea"]));
        let moved = vec![
            write(&[named(&["qsTea"])]),
            write(&[named(&["qsTea"]), ("then", tea.clone())]),
            write(&[named(&["qsTea"]), ("then", pea.clone())]),
            write(&[
                named(&["qsTea"]),
                except(write(&[named(&["qsTea"]), ("then", tea.clone())])),
            ]),
        ];
        let mut any = moved.clone();
        any.extend([
            "null".to_owned(),
            write(&[named(&["qsPea"])]),
            write(&[named(&["qsTea", "qsPea"])]),
            write(&[named(&["qsPea", "qsTea", "qsMay", "qsIt"])]),
            write(&[named(&["qsTea", "qsIt"]), except(family(&["qsIt"]))]),
            write(&[("klass", names(&["just-tea"]))]),
            write(&[("klass", names(&["shorts"])), ("then", tea.clone())]),
            write(&[except(family(&["qsPea", "qsMay", "qsIt"]))]),
            write(&[except(tea.clone())]),
            write(&[except(write(&[except(tea.clone())]))]),
            write(&[except(write(&[named(&["qsTea"]), ("then", tea.clone())]))]),
            write(&[("then", tea.clone())]),
            write(&[("is_token", "\"boundary\"".to_owned())]),
        ]);
        let lefts = [
            "null".to_owned(),
            tea.clone(),
            write(&[except(tea.clone())]),
        ];
        let mut letters = letters();
        let exit = map(&[("exit", "\"none\"")]);
        // ·Tea's own sets and none, ·May's under ·Tea's sets and none, and ·It's own, under ·Tea's, and none.
        type Gated<'a> = (&'a str, &'a [String]);
        let sets: [(usize, &[Gated<'_>]); 3] = [
            (1, &[("ss03", &any), ("ss05", &any), ("", &any)]),
            (2, &[("ss03", &moved), ("ss05", &moved), ("", &any)]),
            (3, &[("ss04", &any), ("ss05", &moved)]),
        ];
        for (at, gated) in sets {
            let mut written = Vec::new();
            for (set, rights) in gated {
                for right in *rights {
                    for left in &lefts {
                        let set = if set.is_empty() {
                            "null".to_owned()
                        } else {
                            quote(set)
                        };
                        let gates = [
                            ("left", left.as_str()),
                            ("right", right.as_str()),
                            ("feature", set.as_str()),
                        ];
                        let place = names(&["qsX.yaml", &format!("{at}.{}", written.len())]);
                        written.push(rule(
                            "prefer",
                            &gates,
                            &[("cell", &exit), ("provenance", &place)],
                        ));
                    }
                }
            }
            letters[at].policy = vec![("prefer", written)];
        }
        let index = index_of(&letters);
        let mut spec = index.spec().clone();
        let [just, tea] = ["just-tea", "qsTea"].map(|name| spec.symbols.intern(name));
        spec.root.registry.predicate_classes.push(just, vec![tea]);
        let index = SpecIndex::new(spec);
        let every = index.every_set().expect("the spec derives");
        let all_on: Vec<Sym> = ["qsTea@ss03_ss05", "qsMay", "qsIt@ss04"]
            .map(|name| sym(&every, name))
            .to_vec();
        let prefers = |index: &SpecIndex, owner: Sym| -> Vec<(Sym, PolicyRecord)> {
            let rune = index.rune(owner).expect("modeled");
            rune.policy
                .prefer
                .iter()
                .map(|record| (owner, record.clone()))
                .collect()
        };
        let derived: Vec<_> = all_on
            .iter()
            .flat_map(|owner| prefers(&every, *owner))
            .collect();
        let written: Vec<_> = all_on
            .iter()
            .flat_map(|owner| prefers(&index, every.bare(*owner)))
            .collect();
        assert_eq!(derived.len(), written.len(), "each holds with every set on");
        let expand = |index: &SpecIndex,
                      records: &[(Sym, PolicyRecord)]|
         -> Vec<specificity::MatchSet> {
            records
                .iter()
                .map(|(owner, record)| {
                    specificity::match_set(index, &record.when, Some(*owner)).expect("it expands")
                })
                .collect()
        };
        let (over_copies, as_written) = (expand(&every, &derived), expand(&index, &written));
        let mut ranked = 0;
        for a in 0..derived.len() {
            for b in 0..derived.len() {
                let expected = specificity::compare_match_sets(&as_written[a], &as_written[b]);
                ranked += usize::from(expected != specificity::Ordering::Incomparable);
                assert_eq!(
                    specificity::compare_match_sets(&over_copies[a], &over_copies[b]),
                    expected,
                    "{:?} against {:?}",
                    written[a]
                        .1
                        .provenance
                        .as_ref()
                        .map(|at| index.resolve(at.path)),
                    written[b]
                        .1
                        .provenance
                        .as_ref()
                        .map(|at| index.resolve(at.path))
                );
            }
        }
        assert!(ranked > 2 * derived.len(), "{ranked} pairs rank");
    }

    /// Ranking counts a `when:` with an `except:` of every letter as admitting nothing, while a boundary meets it: the record acts at the start or the end of a word. One that another letter's set gates acts there under its set and no other, whichever way the letters are listed and wherever in the record.
    #[test]
    fn a_gate_holds_at_the_ends_of_a_word() {
        let both: &[&str] = &["baseline", "x-height"];
        let every_letter = condition(&[("family", &names(&["qsPea", "qsIt", "qsNo"]))]);
        let shorts = condition(&[("klass", &names(&["shorts"]))]);
        let by_class = format!("{shorts}, {}", family(&["qsPea", "qsNo"]));
        for listed in [every_letter, by_class] {
            let none = condition(&[("except_", &format!("[{listed}]"))]);
            let it = family(&["qsIt"]);
            let it_last = condition(&[("family", &names(&["qsIt"])), ("then", &none)]);
            for gates in [
                vec![("left", none.as_str()), ("right", it.as_str())],
                vec![("right", it_last.as_str())],
            ] {
                let gated = |kind: &str, own: &[(&str, &str)]| {
                    let mut when = gates.clone();
                    when.push(("feature", "\"ss04\""));
                    rule(kind, &when, own)
                };
                let unjoined = map(&[("exit", "\"none\"")]);
                for (kind, own) in [
                    ("refuse", vec![("exit", "\"baseline\"")]),
                    ("extend", vec![("exit", "\"baseline\""), ("by", "1")]),
                    ("contract", vec![("exit", "\"baseline\""), ("by", "1")]),
                    (
                        "prefer",
                        vec![("mode", "\"absolute\""), ("cell", unjoined.as_str())],
                    ),
                ] {
                    let mut pea = Letter::new("qsPea", both, both);
                    pea.policy = vec![(kind, vec![gated(kind, &own)])];
                    let mut own = Letter::new("qsIt", both, both);
                    own.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
                    let letters = [pea, own, Letter::new("qsNo", both, both)];
                    every_short_text_settles_as_under_its_sets(&letters);
                }
            }
        }
    }

    /// The letters of a rune's own `groups:` and of an unlock's `when:` are named by every copy, as a record's are.
    #[test]
    fn a_runes_groups_and_an_unlocks_conditions_name_every_copy() {
        let index = index_of(&letters());
        let mut spec = index.spec().clone();
        let [tea, may, near] = ["qsTea", "qsMay", "near"].map(|name| spec.symbols.intern(name));
        let naming = Condition {
            family: vec![tea],
            klass: Vec::new(),
            stance: Vec::new(),
            joined_at: None,
            stroke: None,
            is_token: None,
            except_: Vec::new(),
            then: None,
        };
        spec.root.runes = mapped(&spec.root.runes, |rune| {
            let mut rune = rune.clone();
            if rune.name == may {
                rune.policy.groups.push(near, vec![tea]);
            }
            rune.stances = mapped(&rune.stances, |stance| {
                let mut stance = stance.clone();
                for unlock in &mut stance.surface.unlocks {
                    unlock.when = Some(When {
                        left: None,
                        right: Some(naming.clone()),
                        self_entry: None,
                        self_exit: None,
                        word: None,
                        feature: None,
                    });
                }
                stance
            });
            rune
        });
        let derived = derive(&SpecIndex::new(spec)).expect("the spec derives");
        let (_, group) = &rune(&derived, "qsMay").policy.groups.iter().as_slice()[0];
        assert_eq!(texts(&derived, group), TEAS);
        let (_, stance) = &rune(&derived, "qsIt@ss04").stances.iter().as_slice()[0];
        let when = stance.surface.unlocks[0]
            .when
            .as_ref()
            .expect("a condition");
        assert_eq!(
            texts(&derived, &when.right.as_ref().expect("a right").family),
            TEAS
        );
    }

    /// A set that renames two letters, and a record that names one of them.
    #[test]
    fn the_advice_names_only_the_letters_the_record_names() {
        let mut letters = letters();
        letters[0].unlocks = vec![unlock("ss05", Some("x-height"), None, None)];
        letters[2].policy = vec![(
            "extend",
            vec![rule(
                "extend",
                &[("left", &family(&["qsTea"])), ("feature", "\"ss05\"")],
                &[("entry", "\"x-height\""), ("by", "1")],
            )],
        )];
        let said = refusal(&letters);
        assert!(said.contains("which changes only qsPea, qsTea,"), "{said}");
        assert!(
            said.contains("write the record in qsTea.yaml instead"),
            "{said}"
        );
    }

    #[test]
    fn a_renamed_letters_own_gate_picks_the_copies_that_keep_the_record() {
        let mut letters = letters();
        letters[1].policy = vec![(
            "refuse",
            vec![rule(
                "refuse",
                &[("left", &family(&["qsMay"])), ("feature", "\"ss05\"")],
                &[("exit", "\"baseline\"")],
            )],
        )];
        let derived = derive(&index_of(&letters)).expect("the letter's own set");
        let held: Vec<usize> = TEAS
            .iter()
            .map(|name| rune(&derived, name).policy.refuse.len())
            .collect();
        assert_eq!(held, [0, 0, 1, 1]);
    }

    /// A doubled ·Tea settles its own conflict, and a window may hold two different copies of it.
    #[test]
    fn a_resolve_against_a_renamed_letter_names_every_copy_even_from_the_letter_itself() {
        let resolve = |against: &str| {
            let against = names(&[against, "theirs"]);
            vec![(
                "resolve",
                vec![rule(
                    "resolve",
                    &[],
                    &[
                        ("against", &against),
                        ("pick", &map(&[("exit", "\"baseline\"")])),
                    ],
                )],
            )]
        };
        let mut letters = letters();
        letters[1].policy = resolve("qsTea");
        letters[2].policy = resolve("qsTea");
        letters[3].policy = resolve("qsMay");
        let derived = derive(&index_of(&letters)).expect("the spec derives");
        for name in TEAS.iter().chain(&["qsMay"]) {
            let against: Vec<Sym> = rune(&derived, name)
                .policy
                .resolve
                .iter()
                .map(|record| record.against.expect("each names a record").0)
                .collect();
            assert_eq!(texts(&derived, &against), TEAS, "{name}");
        }
        assert_eq!(rune(&derived, "qsIt@ss04").policy.resolve.len(), 1);
    }

    #[test]
    fn a_ligature_a_set_changes_is_refused_by_name() {
        let mut letters = letters();
        let sequence = ["qsPea", "qsMay"];
        let mut ligature = Letter::new("qsPea_qsMay", &["baseline"], &["baseline"]);
        ligature.sequence = Some(&sequence);
        ligature.unlocks = vec![unlock("ss04", Some("x-height"), None, None)];
        letters.push(ligature);
        assert_eq!(
            refusal(&letters),
            "qsPea_qsMay is a ligature and changes with ss04, but a ligature forms before the font reads which sets are on, so it has one form under all of them: write the change in qsPea.yaml or qsMay.yaml, or take the set off"
        );
    }

    #[test]
    fn an_unlock_gated_on_a_second_set_stands_only_where_both_are_on() {
        let mut both = letters();
        both[1]
            .unlocks
            .push(unlock("ss03", None, Some("x-height"), Some("ss05")));
        let derived = derive(&index_of(&both)).expect("both sets are the letter's own");
        let held: Vec<usize> = TEAS
            .iter()
            .map(|name| {
                let (_, stance) = rune(&derived, name)
                    .stances
                    .iter()
                    .next()
                    .expect("a stance");
                stance.surface.unlocks.len()
            })
            .collect();
        assert_eq!(held, [0, 1, 1, 3]);
        let mut foreign = letters();
        foreign[1]
            .unlocks
            .push(unlock("ss03", None, Some("x-height"), Some("ss04")));
        assert_eq!(
            refusal(&foreign),
            "runes.yaml:unlocks: the ss03 unlock of qsTea.sole is gated on ss04 in its `when:`, a set qsTea has no unlock for: drop that gate"
        );
    }

    /// A letter whose only entry comes from an unlock is locked after a ZWNJ under every set, so its bare copy is too.
    #[test]
    fn a_copy_bears_an_entry_when_its_letter_does_under_any_set() {
        let mut letters = letters();
        letters[1].entries = &[];
        let index = index_of(&letters);
        let every = index.every_set().expect("the spec derives");
        for name in TEAS {
            assert!(every.is_entry_bearing(sym(&every, name)), "{name}");
            assert_eq!(every.resolve(every.bare(sym(&every, name))), "qsTea");
        }
        assert!(index.is_entry_bearing(sym(&index, "qsTea")));
        assert_eq!(
            sym(&index, "qsTea"),
            sym(&every, "qsTea"),
            "the two share their symbols"
        );
        assert!(every.is_every_set() && !every.original().is_every_set());
        assert_eq!(quote(every.resolve(sym(&every, "qsPea"))), "\"qsPea\"");
    }

    /// A repeatable stream of numbers for the random texts (SplitMix64).
    struct Draws(u64);

    impl Draws {
        fn below(&mut self, count: usize) -> usize {
            self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut word = self.0;
            word = (word ^ (word >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            word = (word ^ (word >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            word ^= word >> 31;
            usize::try_from(word % count as u64).expect("a remainder of a usize")
        }

        fn text(&mut self, letters: &[RightToken]) -> Vec<RightToken> {
            (0..1 + self.below(7))
                .map(|_| match self.below(8) {
                    0 => [SPACE, ZWNJ, NAMER_DOT][self.below(3)],
                    _ => letters[self.below(letters.len())],
                })
                .collect()
        }
    }

    /// The settled record of each letter of a text, and nothing for a boundary.
    fn settled(walk: &mut Walk<'_>, text: &[RightToken]) -> Result<Vec<Option<Settled>>, String> {
        let mut formed = Vec::new();
        walk.walk_text(text, &mut formed)?;
        Ok(walk
            .stream()
            .iter()
            .map(|id| id.map(|id| walk.settled(id).clone()))
            .collect())
    }

    fn typed(index: &SpecIndex) -> Vec<RightToken> {
        index
            .runes()
            .iter()
            .filter(|(_, rune)| rune.sequence.is_none())
            .map(|(name, _)| index.letter(*name).expect("a rune has a token"))
            .collect()
    }

    /// Settles `texts` random texts under each combination of the sets, over the copies and over the letters as written, asserts that the two agree on each, a text neither settles included, and returns how many those are.
    fn settles_as_under_its_sets(letters: &[Letter<'_>], texts: usize) -> usize {
        let index = index_of(letters);
        let mut refused = 0;
        let every = index.every_set().expect("the spec derives");
        let sets: Vec<Sym> = ["ss03", "ss04", "ss05", "ss07"]
            .map(|set| sym(&index, set))
            .to_vec();
        let mut copies = Walk::new(&every, sets.clone(), EngineModes::default());
        let letters = typed(&index);
        let mut draws = Draws(1);
        for on in subsets(&sets) {
            let mut original = Walk::new(&index, on.clone(), EngineModes::default());
            for _ in 0..texts {
                let text = draws.text(&letters);
                let renamed: Vec<RightToken> = text
                    .iter()
                    .map(|token| {
                        let Some(rune) = token.rune() else {
                            return *token;
                        };
                        let copy = every
                            .copies(rune)
                            .into_iter()
                            .find(|copy| {
                                every.copy(*copy).is_none_or(|copy| {
                                    let held = &marker_features(&index)
                                        .into_iter()
                                        .find(|(marker, _)| *marker == rune)
                                        .expect("a copied rune is a marker rune")
                                        .1;
                                    held.iter()
                                        .all(|set| on.contains(set) == copy.sets.contains(set))
                                })
                            })
                            .expect("each state has a copy");
                        every.letter(copy).expect("a copy has a token")
                    })
                    .collect();
                let expected = settled(&mut original, &text);
                refused += usize::from(expected.is_err());
                assert_eq!(
                    settled(&mut copies, &renamed).ok(),
                    expected.ok(),
                    "{} with {:?} on",
                    spell_text(&every, &renamed),
                    on.iter().map(|set| index.resolve(*set)).collect::<Vec<_>>()
                );
            }
        }
        refused
    }

    /// Every combination of the sets: each text settles over the every-set spec, its letters named by the copies for those sets, to the records the original spec settles it to with the sets on.
    #[test]
    fn a_text_settles_over_the_copies_as_it_does_under_its_sets() {
        assert_eq!(settles_as_under_its_sets(&busy_letters(), 1500), 0);
    }

    /// A text that names no letter of one of its combination's sets settles as it does without that set, so leaving it out of the combination's texts ([`text_groups`]) leaves nothing unread.
    #[test]
    fn a_text_with_no_letter_of_a_set_settles_as_it_does_without_the_set() {
        let index = index_of(&busy_letters());
        let sets: Vec<Sym> = ["ss03", "ss04", "ss05", "ss07"]
            .map(|set| sym(&index, set))
            .to_vec();
        let letters = typed(&index);
        let mut draws = Draws(3);
        let mut left_out = 0;
        for on in subsets(&sets) {
            for set in &on {
                let without: Vec<Sym> = on.iter().copied().filter(|other| other != set).collect();
                let group = text_groups(&index, &[*set]).expect("each set changes a letter");
                let mut with = Walk::new(&index, on.clone(), EngineModes::default());
                let mut without = Walk::new(&index, without, EngineModes::default());
                for _ in 0..200 {
                    let text = draws.text(&letters);
                    let names = |token: &RightToken| {
                        token.rune().is_some_and(|rune| group[0].contains(&rune))
                    };
                    if text.iter().any(names) {
                        continue;
                    }
                    left_out += 1;
                    assert_eq!(
                        settled(&mut with, &text).ok(),
                        settled(&mut without, &text).ok(),
                        "{} for {}",
                        spell_text(&index, &text),
                        index.resolve(*set)
                    );
                }
            }
        }
        assert!(left_out > 500, "{left_out} texts were compared");
    }

    /// ·May and ·Tea demand different joins of ·May·Tea, and ·May's resolve settles it under ss05 alone: the resolve reads the ·Tea on its right, which is known wherever two letters' records collide.
    #[test]
    fn a_gated_resolve_settles_the_conflict_under_its_set_and_no_other() {
        let none = |side: &str| map(&[(side, "\"none\"")]);
        let baseline = |side: &str| map(&[(side, "\"baseline\"")]);
        let prefer = |slot: &str, letter: &str, id: &str, cell: &str| {
            let own = [("id", id), ("mode", "\"absolute\""), ("cell", cell)];
            rule("prefer", &[(slot, &family(&[letter]))], &own)
        };
        let mut letters = busy_letters();
        letters[1].policy = vec![(
            "prefer",
            vec![prefer("left", "qsMay", "\"theirs\"", &baseline("entry"))],
        )];
        let mine = prefer("right", "qsTea", "\"mine\"", &none("exit"));
        let resolve = |set: &str| {
            rule(
                "resolve",
                &[("right", &family(&["qsTea"])), ("feature", &quote(set))],
                &[
                    ("against", &names(&["qsTea", "theirs"])),
                    ("pick", &none("exit")),
                ],
            )
        };
        letters[2].policy = vec![("prefer", vec![mine.clone()])];
        let unsettled = settles_as_under_its_sets(&letters, 300);
        letters[2].policy = vec![("prefer", vec![mine]), ("resolve", vec![resolve("ss05")])];
        let refused = settles_as_under_its_sets(&letters, 300);
        assert!(
            0 < refused && refused < unsettled,
            "{refused} texts refused with the resolve, {unsettled} without"
        );
        let derived = derive(&index_of(&letters)).expect("a right-confined resolve derives");
        let index = SpecIndex::new(derived.spec);
        let may = index.rune(sym(&index, "qsMay")).expect("modeled");
        let named: Vec<Vec<&str>> = may
            .policy
            .resolve
            .iter()
            .map(|record| {
                assert_eq!(record.when.feature, None);
                let right = record
                    .when
                    .right
                    .as_ref()
                    .expect("it names its right letter");
                right
                    .family
                    .iter()
                    .map(|name| index.resolve(*name))
                    .collect()
            })
            .collect();
        assert_eq!(named, vec![vec!["qsTea@ss05", "qsTea@ss03_ss05"]; 4]);
    }

    /// ·It ends at the x-height only with ss04 on, and then two of its prefers conflict between one ·It and the next, which its own resolve settles. In a window that mixes ·It with ss04 on and ·It with ss04 off they conflict as well, and the resolve holds there too, so no window is passed over.
    #[test]
    fn a_letters_own_gated_resolve_settles_the_windows_that_mix_its_copies() {
        let it = family(&["qsIt"]);
        let cell = |side: &str, height: &str| map(&[(side, &quote(height))]);
        let prefer = |slot: &str, id: &str, cell: &str| {
            let own = [("id", id), ("mode", "\"absolute\""), ("cell", cell)];
            rule("prefer", &[(slot, &it)], &own)
        };
        let mut own = Letter::new("qsIt", &["baseline", "x-height"], &["baseline"]);
        own.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
        own.policy = vec![
            (
                "prefer",
                vec![
                    prefer("right", "\"mine\"", &cell("exit", "x-height")),
                    prefer("left", "\"theirs\"", &cell("entry", "baseline")),
                ],
            ),
            (
                "resolve",
                vec![rule(
                    "resolve",
                    &[("right", &it), ("feature", "\"ss04\"")],
                    &[
                        ("against", &names(&["qsIt", "theirs"])),
                        ("pick", &cell("exit", "x-height")),
                    ],
                )],
            ),
        ];
        let letters = [own, Letter::new("qsNo", &["baseline"], &["baseline"])];
        every_short_text_settles_as_under_its_sets(&letters);
        assert_eq!(tabled(&letters, 5), 0);
    }

    fn enumerated(index: &SpecIndex) -> Result<FixpointProduct, String> {
        enumerate_transitions(index, &sets_of(index), EnumerationModes::default())
    }

    /// Whether the letters of one window or one certificate, by name, all stand under some combination of the sets.
    fn agree<'t>(index: &SpecIndex, names: impl Iterator<Item = &'t str>) -> bool {
        let letters = names.filter_map(|name| {
            let name = name.split('.').next().expect("a split has a first part");
            index.letter(index.sym_of(name)?)
        });
        LetterCombinations::new(index).of_all(letters) != 0
    }

    /// The table `every-set` of `letters` with how many windows it passed over: every certificate is a text whose letters agree, and under each combination of the sets every text of up to `length` symbols settles over the letters as written to what the table's rules answer.
    fn tabled(letters: &[Letter<'_>], length: usize) -> usize {
        let index = index_of(letters);
        let every = index.every_set().expect("the spec derives");
        let product = enumerated(&every).expect("every window settles or is passed over");
        for window in &product.passed_over {
            let [input, _, rights @ ..] = product.labels.spelled(window);
            assert!(!agree(&every, [input].into_iter().chain(rights)));
        }
        let passed_over = product.passed_over.len();
        let decision = fold_product(&every, product)
            .expect("the table folds")
            .decision;
        assert_eq!(decision.passed_over, Some(passed_over));
        assert_eq!(decision.certificates.len(), decision.rules.len());
        let guards = decision.rules.iter();
        let guards = guards.filter(|rule| rule.outcome == rule.input_glyph);
        assert_eq!(decision.identity_guard_rules, guards.count() as i64);
        let settled: BTreeSet<String> = (decision.transitions.iter())
            .map(|row| decision.outcome(&row).to_string())
            .collect();
        for cell in &decision.cells {
            let label = cell_label(&every, cell);
            assert!(settled.contains(&label), "no text settles to {label}");
        }
        for certificate in &decision.certificates {
            let names = certificate.iter().map(String::as_str);
            assert!(agree(&every, names), "{certificate:?}");
        }
        for row in &decision.transitions {
            let [input, _, rights @ ..] = row.key(&decision.labels);
            let members = rights.map(|label| {
                let classes = &decision.deep_classes;
                let class = classes.iter().find(|(token, _)| token == label);
                class.map_or_else(|| vec![label.to_owned()], |(_, members)| members.clone())
            });
            let [first, second, thirds, fourths] = members;
            for third in &thirds {
                for fourth in &fourths {
                    let window = [input, &first[0], &second[0], third, fourth];
                    assert!(agree(&every, window.into_iter()), "{window:?}");
                }
            }
        }
        for on in subsets(&sets_of(&index)) {
            let modes = EngineModes::default();
            let mut replay = Replay::against_every_set(&index, on, modes, &decision.rules);
            replay
                .walk_texts(TextSet::all(length))
                .unwrap_or_else(|error| panic!("{error}"));
        }
        passed_over
    }

    /// ·It, which ends at the x-height too with ss04 on, with two prefers between one ·It and the next that conflict unless `settles` holds: one asks the first ·It of three for the x-height, the other the second ·It for the baseline.
    fn doubled_it(settles: &[String]) -> [Letter<'static>; 2] {
        doubled_it_before(&family(&["qsIt"]), settles)
    }

    /// [`doubled_it`], where the first asks only before `right`.
    fn doubled_it_before(right: &str, settles: &[String]) -> [Letter<'static>; 2] {
        let it = family(&["qsIt"]);
        let cell = |side: &str, height: &str| map(&[(side, &quote(height))]);
        let prefer = |gates: &[(&str, &str)], id: &str, cell: &str| {
            let own = [("id", id), ("mode", "\"absolute\""), ("cell", cell)];
            rule("prefer", gates, &own)
        };
        let between = [("left", it.as_str()), ("right", right)];
        let mut own = Letter::new("qsIt", &["baseline", "x-height"], &["baseline"]);
        own.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
        let mut prefers = vec![
            prefer(&between, "\"mine\"", &cell("exit", "x-height")),
            prefer(&between[..1], "\"theirs\"", &cell("entry", "baseline")),
        ];
        prefers.extend_from_slice(settles);
        own.policy = vec![("prefer", prefers)];
        [own, Letter::new("qsNo", &["baseline"], &["baseline"])]
    }

    /// Two records that conflict only where one ·It has ss04 on and the next has it off leave the table without rows for those windows, counted, and nothing a text reads goes missing. The same two in a text's own windows stop the build.
    #[test]
    fn a_conflict_in_windows_no_text_holds_is_passed_over_and_counted() {
        assert!(tabled(&doubled_it(&[settled_with_the_set(&family(&["qsIt"]))]), 6) > 0);
        let every = index_of(&doubled_it(&[]))
            .every_set()
            .expect("the spec derives");
        let error = enumerated(&every).expect_err("a text holds the conflict");
        assert!(error.contains("E-INCOMPARABLE"), "{error}");
        assert!(error.contains("ss04 on"), "{error}");
        assert!(!error.to_lowercase().contains("no text holds"), "{error}");
    }

    /// The table of the busy letters holds only what a text reaches: its cells, its certificates and its count of guard rules among the rest.
    #[test]
    fn the_table_of_the_busy_letters_holds_what_a_text_reaches() {
        assert_eq!(tabled(&busy_letters(), 3), 0);
    }

    /// The record that settles the conflict of [`doubled_it_before`] this `right` where ·It has ss04 on.
    fn settled_with_the_set(right: &str) -> String {
        let it = family(&["qsIt"]);
        rule(
            "prefer",
            &[("left", &it), ("right", right), ("feature", "\"ss04\"")],
            &[
                ("id", "\"settles\""),
                ("mode", "\"absolute\""),
                ("cell", &map(&[("exit", &quote("baseline"))])),
            ],
        )
    }

    /// Where a record reads the letter three on, the letters that settle alike there share one window, ·It with ss04 on and with it off among them. Such a window is passed over only where no letter it holds stands with the others in a text: one that a text holds with another of its letters stops the build.
    #[test]
    fn a_window_several_letters_share_is_passed_over_only_where_none_of_them_agrees() {
        let third = condition(&[
            ("family", &names(&["qsIt"])),
            ("then", &family(&["qsIt", "qsNo"])),
        ]);
        let deep = condition(&[("family", &names(&["qsIt"])), ("then", &third)]);
        let settled = doubled_it_before(&deep, &[settled_with_the_set(&deep)]);
        let every = index_of(&settled).every_set().expect("the spec derives");
        let product = enumerated(&every).expect("no text holds a conflict");
        let thirds: BTreeSet<&str> = (product.passed_over.iter())
            .map(|window| product.labels.spelled(window)[4])
            .collect();
        for name in ["qsIt", "qsIt@ss04", "qsNo"] {
            assert!(thirds.contains(name), "{thirds:?}");
        }
        assert!(tabled(&settled, 6) > 0);
        let every = index_of(&doubled_it_before(&deep, &[]))
            .every_set()
            .expect("the spec derives");
        let error = enumerated(&every).expect_err("a text holds the conflict");
        assert!(error.starts_with("E-INCOMPARABLE"), "{error}");
        assert!(!error.contains("No text holds"), "{error}");
    }

    /// ·No reads two ·It in the third and the fourth place after it, and settles alike before any two, so the enumeration keeps one row for them all. Only those with ss04 on both or on neither stand in a text, and the table holds each such pair in a row of its own.
    #[test]
    fn a_row_whose_letters_agree_only_in_pairs_is_kept_as_one_row_a_pair() {
        let nested =
            |names_: &[&str], then: &str| condition(&[("family", &names(names_)), ("then", then)]);
        let far = nested(
            &["qsNo"],
            &nested(&["qsNo"], &nested(&["qsIt"], &family(&["qsIt"]))),
        );
        let mut own = Letter::new("qsNo", &["baseline"], &["baseline"]);
        own.policy = vec![(
            "prefer",
            vec![rule(
                "prefer",
                &[("right", &far)],
                &[
                    ("id", "\"far\""),
                    ("mode", "\"absolute\""),
                    ("cell", &map(&[("exit", "\"none\"")])),
                ],
            )],
        )];
        let mut it = Letter::new("qsIt", &["baseline"], &["baseline"]);
        it.unlocks = vec![unlock("ss04", None, Some("x-height"), None)];
        let letters = [own, it];
        let every = index_of(&letters).every_set().expect("the spec derives");
        let product = enumerated(&every).expect("every window settles");
        let pairs = |rows: Vec<[&str; 6]>, classes: &[(String, Vec<String>)]| {
            let members = |label: &str| {
                let class = classes.iter().find(|(token, _)| token == label);
                class.map_or_else(|| vec![label.to_owned()], |(_, members)| members.clone())
            };
            rows.into_iter()
                .filter(|row| row[..4] == ["qsNo", "#EDGE", "qsNo", "qsNo"])
                .map(|row| (members(row[4]), members(row[5])))
                .filter(|(third, _)| third[0].starts_with("qsIt"))
                .filter(|(_, fourth)| fourth[0].starts_with("qsIt"))
                .collect::<BTreeSet<_>>()
        };
        let alone = |name: &str| (vec![name.to_owned()], vec![name.to_owned()]);
        let both = vec!["qsIt".to_owned(), "qsIt@ss04".to_owned()];
        let rows = product.transitions.iter();
        let rows = rows.map(|row| product.labels.spelled(&row.labels()));
        assert_eq!(
            pairs(rows.collect(), &product.deep_classes),
            BTreeSet::from([(both.clone(), both)])
        );
        let decision = fold_product(&every, product)
            .expect("the table folds")
            .decision;
        let rows: Vec<TransitionRow> = decision.transitions.iter().collect();
        let rows = rows.iter().map(|row| row.key(&decision.labels));
        assert_eq!(
            pairs(rows.collect(), &decision.deep_classes),
            BTreeSet::from([alone("qsIt"), alone("qsIt@ss04")])
        );
        assert_eq!(tabled(&letters, 6), 0);
    }

    /// ·It with ss04 on joins no ·It after it, and refuses a join from its left before an ·It and a ·No. In a text one ·It then never joins the next under ss04. An ·It with ss04 off beside one with it on does, and leaves an exit the other refuses: no text holds that, so the windows are passed over.
    #[test]
    fn a_join_only_a_mixed_window_leaves_without_a_taker_is_passed_over() {
        let it = family(&["qsIt"]);
        let before_no = condition(&[("family", &names(&["qsIt"])), ("then", &family(&["qsNo"]))]);
        let gate = ("feature", "\"ss04\"");
        let mut own = Letter::new("qsIt", &["baseline"], &["baseline"]);
        own.policy = vec![
            (
                "refuse",
                vec![rule(
                    "refuse",
                    &[("right", &before_no), gate],
                    &[("entry", "\"baseline\"")],
                )],
            ),
            (
                "prefer",
                vec![rule(
                    "prefer",
                    &[("right", &it), gate],
                    &[
                        ("id", "\"parts\""),
                        ("mode", "\"absolute\""),
                        ("cell", &map(&[("exit", "\"none\"")])),
                    ],
                )],
            ),
        ];
        let letters = [own, Letter::new("qsNo", &["baseline"], &[])];
        assert!(tabled(&letters, 6) > 0);
    }

    /// ·It after a ·Tea that ends at the x-height, which needs ss05, conflicts with the ·Tea after it, and ·It's resolve holds under ss05 alone. Every combination has its table. The table for every set also meets that settled ·Tea before an ·It and a ·Tea with ss05 off, whose letters agree, and the build stops there, since only letters that disagree on a set are passed over. A resolve under every set settles it.
    #[test]
    fn a_conflict_only_the_settled_letter_on_the_left_mixes_stops_the_build() {
        let (tea, it) = (family(&["qsTea"]), family(&["qsIt"]));
        let raised = condition(&[
            ("family", &names(&["qsTea"])),
            ("joined_at", &quote("x-height")),
        ]);
        let cell = |side: &str, height: &str| map(&[(side, &quote(height))]);
        let prefer = |gates: &[(&str, &str)], id: &str, cell: &str| {
            let own = [("id", id), ("mode", "\"absolute\""), ("cell", cell)];
            rule("prefer", gates, &own)
        };
        let letters = |gate: &[(&str, &str)]| {
            let heights = ["baseline", "x-height"];
            let mut own = Letter::new("qsTea", &["baseline", "x-height"], &["baseline"]);
            assert_eq!(own.entries, heights);
            own.unlocks = vec![unlock("ss05", None, Some("x-height"), None)];
            let raises = [("right", it.as_str()), ("feature", "\"ss05\"")];
            own.policy = vec![(
                "prefer",
                vec![
                    prefer(&[("left", &it)], "\"theirs\"", &cell("entry", "baseline")),
                    prefer(&raises, "\"raises\"", &cell("exit", "x-height")),
                ],
            )];
            let mut between =
                Letter::new("qsIt", &["baseline", "x-height"], &["baseline", "x-height"]);
            let mine = [("left", raised.as_str()), ("right", tea.as_str())];
            let resolve = rule(
                "resolve",
                &[&[("right", tea.as_str())], gate].concat(),
                &[
                    ("against", &names(&["qsTea", "theirs"])),
                    ("pick", &cell("exit", "x-height")),
                ],
            );
            between.policy = vec![
                (
                    "prefer",
                    vec![prefer(&mine, "\"mine\"", &cell("exit", "x-height"))],
                ),
                ("resolve", vec![resolve]),
            ];
            index_of(&[own, between])
        };
        let gated = letters(&[("feature", "\"ss05\"")]);
        for on in subsets(&sets_of(&gated)) {
            enumerate_transitions(&gated, &on, EnumerationModes::default())
                .unwrap_or_else(|error| panic!("each combination has a table: {error}"));
        }
        let every = gated.every_set().expect("the spec derives");
        let error = enumerated(&every).expect_err("its letters agree");
        assert!(error.starts_with("E-INCOMPARABLE"), "{error}");
        assert!(
            error.contains("  example window: qsTea qsIt qsTea (with ss05 off)\n"),
            "{error}"
        );
        assert!(
            error.ends_with("\n  No text holds this window: its first letter is qsTea.sole.en-y0.ex-y5, a form it takes here only with ss05 on, and the letters after it stand with ss05 off. The build stops at it all the same. The resolve above, without a `feature:`, settles it."),
            "{error}"
        );
        assert_eq!(spoken(&every, &error), error);
        let every = letters(&[]).every_set().expect("the spec derives");
        enumerated(&every).expect("the resolve settles it");
    }

    /// Where one window that does not settle is in no text and a later one is, the build stops on the later one, with its error as it is.
    #[test]
    fn a_window_a_text_holds_is_reported_before_one_none_does() {
        let every = index_of(&busy_letters())
            .every_set()
            .expect("the spec derives");
        let mut product = enumerated(&every).expect("every window settles");
        let reached = fold_product(&every, product.clone())
            .expect("the table folds")
            .decision
            .transitions;
        let stands = LetterCombinations::new(&every).of_labels(&every, &product.labels);
        let window = reached
            .iter()
            .map(|row| row.labels())
            .find(|labels| {
                let [_, left, .., third, fourth] = labels.map(|label| product.labels.text(label));
                left.starts_with("qs") && [third, fourth].iter().all(|deep| &***deep == NA_LABEL)
            })
            .expect("a text holds a window after a letter");
        let raw = [window[0], window[2], window[3]];
        let under = raw
            .iter()
            .fold(u32::MAX, |bits, label| bits & stands[label.0 as usize]);
        let unsettled = |under: u32, told: &str| Unsettled {
            window,
            under,
            error: SettleError::Incomparable(told.to_owned()),
        };
        let both = [unsettled(0, "first"), unsettled(under, "second")];
        assert_eq!(
            stopped(&every, &mut product, &both),
            Ok("second".to_owned())
        );
        let told = stopped(&every, &mut product, &both[..1]).expect("the rows read back");
        assert!(told.starts_with("first\n  example window: "), "{told}");
        assert!(told.contains("\n  No text holds this window: "), "{told}");
    }

    /// The same texts, over letters that agree on every set, settle to cells that name no set, and a text whose letters disagree on one is refused.
    #[test]
    fn a_text_whose_letters_disagree_on_a_set_is_refused() {
        let every = index_of(&busy_letters())
            .every_set()
            .expect("the spec derives");
        let combinations = LetterCombinations::new(&every);
        let mut walk = Walk::new(&every, sets_of(&every), EngineModes::default());
        let letters = typed(&every);
        let mut draws = Draws(2);
        let mut refused = 0;
        for _ in 0..5000 {
            let text = draws.text(&letters);
            let mut formed = Vec::new();
            let walked = walk.walk_text(&text, &mut formed);
            let agree = combinations.of_all(formed.iter().copied()) != 0;
            assert_eq!(walked.is_ok(), agree, "{walked:?}");
            if let Err(error) = walked {
                assert!(error.contains("disagree on a set"), "{error}");
                refused += 1;
                continue;
            }
            for id in walk.stream().iter().flatten() {
                let rune = walk.settled(*id).cell.rune;
                assert_eq!(every.bare(rune), rune, "a settled cell names no set");
            }
        }
        assert!((500..4500).contains(&refused), "{refused} of 5000");
    }

    /// A window a text can hold that the enumeration passed over stops the build, and a table that lost such a window's rows in silence does not get past the replay: a text that reads it settles to something else than the table's rules answer.
    #[test]
    fn a_window_a_text_reaches_without_a_row_is_found() {
        let index = index_of(&busy_letters());
        let every = index.every_set().expect("the spec derives");
        let whole = enumerated(&every).expect("the fixpoint closes");
        let stands = LetterCombinations::new(&every).of_labels(&every, &whole.labels);
        let starts: Vec<[Label; 6]> = whole
            .transitions
            .iter()
            .map(TransitionRow::labels)
            .filter(|labels| {
                let raw = [labels[0], labels[2], labels[3], labels[4], labels[5]];
                let under = raw.map(|label| stands[label.0 as usize]);
                &**whole.labels.text(labels[1]) == "#EDGE"
                    && under.iter().fold(u32::MAX, |bits, own| bits & own) != 0
            })
            .collect();
        let mut found = 0;
        for window in starts.iter().step_by(starts.len() / 12) {
            let mut counted = whole.clone();
            counted.passed_over.push(*window);
            let error = fold_product(&every, counted).expect_err("a text can hold it");
            assert!(error.contains("a text can hold it"), "{error}");

            let mut silent = whole.clone();
            silent
                .transitions
                .retain(|row| row.labels()[..3] != window[..3]);
            assert!(silent.transitions.len() < whole.transitions.len());
            let Ok(folded) = fold_product(&every, silent) else {
                found += 1;
                continue;
            };
            let walked = subsets(&sets_of(&index)).into_iter().try_for_each(|on| {
                let (modes, rules) = (EngineModes::default(), &folded.decision.rules);
                Replay::against_every_set(&index, on, modes, rules)
                    .walk_texts(TextSet::all(3))
                    .map(drop)
            });
            found += usize::from(walked.is_err());
        }
        assert!(found > 0, "no lost window was found");
    }

    /// A table built where a text's window conflicts, as if the conflict had been passed over, is caught by the replay: the letters as written refuse the text under the set.
    #[test]
    fn a_replay_finds_a_conflict_a_table_was_built_without() {
        let it = family(&["qsIt"]);
        let settles = rule(
            "prefer",
            &[("left", &it), ("right", &it), ("feature", "\"ss04\"")],
            &[
                ("id", "\"settles\""),
                ("mode", "\"absolute\""),
                ("cell", &map(&[("exit", &quote("baseline"))])),
            ],
        );
        let every = index_of(&doubled_it(&[settles]))
            .every_set()
            .expect("the spec derives");
        let product = enumerated(&every).expect("the fixpoint closes");
        let rules = fold_product(&every, product)
            .expect("the table folds")
            .decision
            .rules;
        let index = index_of(&doubled_it(&[]));
        let ss04 = vec![sym(&index, "ss04")];
        for (on, agrees) in [(Vec::new(), true), (ss04, false)] {
            let modes = EngineModes::default();
            let mut replay = Replay::against_every_set(&index, on, modes, &rules);
            let walked = replay.walk_texts(TextSet::all(4));
            assert_eq!(walked.is_ok(), agrees);
            if let Err(error) = walked {
                assert!(error.finding().contains("E-INCOMPARABLE"));
            }
        }
    }

    /// Six sets that each rename a letter have more combinations than the enumeration keeps apart.
    #[test]
    fn a_spec_with_more_sets_than_the_table_keeps_apart_is_refused() {
        let mut letters = letters();
        letters[0].unlocks = ["ss01", "ss02", "ss03", "ss04", "ss05", "ss06"]
            .map(|set| unlock(set, None, Some("x-height"), None))
            .to_vec();
        let refused = refusal(&letters);
        assert!(refused.contains("ss01, ss02"), "{refused}");
        assert!(refused.contains("5 sets at most"), "{refused}");
    }

    #[test]
    fn a_message_names_the_letters_and_the_sets_that_are_on() {
        let every = index_of(&letters()).every_set().expect("the spec derives");
        for (message, said) in [
            (
                "rows settle to qsTea.sole before qsTea@ss05, in qsTea@ss05.noentry",
                "rows settle to qsTea.sole before qsTea, in qsTea.noentry (with ss05 on and ss03 off)",
            ),
            (
                "('qsPea', 'qsTea@ss03_ss05', 'qsIt@ss04')",
                "('qsPea', 'qsTea', 'qsIt') (with ss03, ss04, ss05 on)",
            ),
            (
                "qsTea@ss03 qsTea@ss05",
                "qsTea qsTea (in a window no text holds: qsTea with ss03 on and ss05 off, qsTea with ss05 on and ss03 off)",
            ),
            (
                "qsTea beside qsMay@elsewhere",
                "qsTea beside qsMay@elsewhere",
            ),
            ("", ""),
        ] {
            assert_eq!(spoken(&every, message), said);
            assert_eq!(spoken(every.original(), message), message);
        }
        let note = |names: &[&str]| {
            sets_note(
                &every,
                &names
                    .iter()
                    .map(|name| sym(&every, name))
                    .collect::<Vec<_>>(),
            )
        };
        assert_eq!(note(&["qsPea", "qsMay"]), None);
        assert_eq!(
            note(&["qsPea", "qsTea"]).as_deref(),
            Some("with ss03, ss05 off")
        );
        assert_eq!(
            note(&["qsTea@ss05", "qsIt"]).as_deref(),
            Some("with ss05 on and ss03, ss04 off")
        );
        assert!(
            note(&["qsTea@ss05", "qsTea"])
                .is_some_and(|note| note.starts_with("in a window no text holds"))
        );
    }

    /// The conflict of the doubled ·Tea without the resolve that settles it.
    #[test]
    fn a_conflict_between_two_records_names_the_letters_and_the_sets() {
        let mut letters = busy_letters();
        letters[1].policy.retain(|(kind, _)| *kind != "resolve");
        let every = index_of(&letters).every_set().expect("the spec derives");
        let sets = ["ss03", "ss04", "ss05", "ss07"]
            .map(|set| sym(&every, set))
            .to_vec();
        let message = |second: &str| {
            let text = ["qsTea@ss05", second]
                .map(|name| every.letter(sym(&every, name)).expect("a copy has a token"));
            Engine::new(&every, sets.clone())
                .transition_trace(
                    &LeftContext::boundary(TokenKind::Edge),
                    text[0],
                    Slots::new(text[1], EDGE, EDGE, EDGE),
                )
                .expect_err("nothing settles the conflict")
                .to_string()
        };
        let same = message("qsTea@ss05");
        assert!(!same.contains(COPY_SEPARATOR), "{same}");
        assert!(
            same.contains("  example window: qsTea qsTea (with ss05 on and ss03 off)\n"),
            "{same}"
        );
        assert!(same.contains("glyph_data/runes/qsTea.yaml policy.resolve:\n  - against: {rune: qsTea, id: theirs}\n    when: {right: {family: qsTea}}\n"), "{same}");
        let mixed = message("qsTea");
        assert!(
            mixed.contains("  example window: qsTea qsTea (in a window no text holds: qsTea with ss05 on and ss03 off, qsTea with ss03, ss05 off)\n"),
            "{mixed}"
        );
    }
}
