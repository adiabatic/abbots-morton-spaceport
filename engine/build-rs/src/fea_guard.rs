//! The feature text on which the `fea-rs` feature compiler and fontTools' feaLib, the feature-file syntax's reference compiler, compile differently with neither raising an error, refused before [`crate::layout`] compiles it, so a font this crate compiles holds the lookups feaLib would build from the same text, or none.
//!
//! # The model
//!
//! The check walks the feature text's parse tree as `fea-rs` parses and validates it, resolving glyph names, glyph classes, mark classes and glyph ranges to glyph ids itself, and follows the lookups `fea-rs` builds (`compile_ctx.rs` in `fea-rs` 2.0.0):
//!
//! - A rule joins the lookup open in its block when the two are of one type under one set of flags; a single substitution joins a multiple or ligature substitution lookup, and a multiple or ligature substitution turns the single substitution lookup before it into its own type, a deletion (`sub … by NULL`) aside. A rule of another type or under other flags closes the open lookup and opens another; a `subtable;` break does neither.
//! - Flags are compared as `fea-rs` resolves a `lookupflag` statement: a number keeps its low five bits; a named flag sets its bit; a mark attachment class and a mark filtering set are numbered by their glyphs, in the order the text first names them, so two classes of one set of glyphs are one set. A feature block starts with no flags, a `script` statement that changes the language system clears them, and a lookup block inside a feature leaves its flags to the rules after it.
//! - A `script` or `language` statement and a lookup block close the open lookup; a lookup reference does not (`fea-rs` registers the referenced lookup and leaves the open one open).
//! - The `aalt` and `size` features build no lookup of their own rules.
//!
//! The lookups the model expects are held to the ones `fea-rs` builds ([`cross_check`], which [`crate::layout::front_end`] runs on the compiled tables before the dispatch): GSUB's and GPOS's lookups in their order, each of the expected type, flags and mark filtering set, less the lookups `fea-rs` adds right after a contextual lookup for its rules' inline substitutions and value records (those a contextual lookup's records name past its own index) and those the `aalt` feature names. A text the model reads otherwise than `fea-rs` is refused with one line naming the feature or lookup, so a construct the model gets wrong fails the compile instead of escaping the refusals below. What it does not hold: the subtables a lookup holds and which glyphs they cover, which the refusals below rest on the model for.
//!
//! # What it refuses
//!
//! Each was found by comparing the two compilers on the same text over the shipped glyph order:
//!
//! - **A `subtable;` break in a pair-positioning lookup.** `fea-rs` keeps the subtables in the order the breaks give, where feaLib writes every glyph pair ahead of every class pair whatever the breaks say, so a shaper reaches another subtable first and kerns a pair differently. An `enum pos` rule with no break compiles alike in both (glyph pairs first) and is not refused; a break with only glyph pairs before it, which puts them first in both, compiles alike and is refused all the same.
//! - **A glyph substituted twice in one lookup by different replacements**, by single or multiple substitutions (a deletion replacing it by none); **a glyph given alternates twice in one lookup**; **a glyph positioned twice in one single-positioning lookup by different values**; and **a glyph put twice in one mark class**. feaLib refuses each as already defined, and `fea-rs` keeps the later definition. A rule repeated with the same replacement or value compiles alike and is not refused, but alternates and a mark class's glyphs are refused at the second definition however alike, as feaLib refuses them. The `aalt` feature, whose alternates gather from the features it names, is not checked.
//! - **A lookup reference while a lookup of the block's own rules is open.** `fea-rs` registers the referenced lookup ahead of the open one and keeps the open one open past the reference, so a rule after it joins the lookup the rules before it build; feaLib closes the open lookup at the reference and registers it first. The two build different lookups, or the same lookups registered in another order, whatever follows.
//! - **A rule after a `script` statement that names the language system already in force, which joins the lookup open before the statement.** feaLib ignores such a statement and the rule joins that lookup; `fea-rs` closes the lookup at it.
//! - **A deletion beside a rule of another type**, in a feature block's top level or in a lookup block, with no `language` statement or `script` statement of another language system between them: feaLib leaves one of a feature block's lookups out of the feature, or folds the other rule into the deletion's lookup, and in a lookup block it makes one lookup where `fea-rs` makes two and names the second. This refuses some text the two compile alike (an alternate substitution, or a single substitution after the deletion), which no text of the build's holds.
//! - **Two mark attachment classes that share a glyph and are not one set of glyphs.** GDEF gives a glyph one attachment class: feaLib refuses the second, and `fea-rs` writes whichever of the glyph's classes it comes to last in an order that changes from run to run.
//! - **A `language` statement that inherits rules written before its feature's first `script` or `language` statement**, unless it says `exclude_dflt`. feaLib gives the language those rules, and `fea-rs` leaves them out unless the feature gave the script's default language a rule of its own first. The refusal takes every such statement, the ones the two compile alike among them.
//! - **A language, `dflt` aside, that a feature block names a second time under one script.** At the second statement, unless it says `exclude_dflt`, feaLib gives the language the rules the script's default language holds by then, if any, in place of those it had; `fea-rs` keeps the rules the first statement gave it, and registers no language that has none. The refusal takes every such statement, the ones the two compile alike among them.
//! - **A `script` or `language` statement in a feature's lookup block**, whose language can inherit the feature's rules before the block in the same way. The refusal takes every such statement; a lookup block outside a feature holds none, by the feature compiler's validation.
//! - **A bare number as a value record in a named lookup of a vertical feature** (`vkrn`, `vpal`, `vhal`, `valt`), which is a y advance to feaLib and an x advance to `fea-rs`. A full record (`<0 0 0 -50>`) says which.
//!
//! One refusal is no difference between the two: **a number that does not fit its 16-bit field**, -32,768 to 32,767, at which `fea-rs` panics.
//!
//! A rune kern text compiled alone ([`crate::kern_compile`]) is held to more ([`kern_alone`]).
//!
//! A value record is compared as written, a bare number being the x advance (the y advance in a vertical feature), so two records that write one value differently, a named record and the numbers it names among them, are taken as different. A rule that names a glyph or class the font does not hold is left to the feature compiler's validation, which runs first.
//!
//! `fea-rs` also merges a chained rule into the rule before it when the two have one input slot and the same backtrack, lookahead and lookups, which feaLib keeps apart: it shapes the same, and [`crate::layout`]'s module docs say what it changes.

use std::collections::{HashMap, HashSet};
use std::ops::Range;

use fea_rs::{Kind, Node, NodeOrToken};

/// A refused statement: its span in the feature text and why.
pub type Refusal = (Range<usize>, String);

/// The lookup types the check follows, as `fea-rs` builds them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LookupKind {
    SingleSub,
    MultipleSub,
    AlternateSub,
    LigatureSub,
    ContextSub,
    ReverseSub,
    SinglePos,
    PairPos,
    CursivePos,
    MarkBase,
    MarkLigature,
    MarkMark,
    ContextPos,
}

impl LookupKind {
    fn is_gsub(self) -> bool {
        matches!(
            self,
            LookupKind::SingleSub
                | LookupKind::MultipleSub
                | LookupKind::AlternateSub
                | LookupKind::LigatureSub
                | LookupKind::ContextSub
                | LookupKind::ReverseSub
        )
    }

    /// Whether a compiled lookup of `kind` (its type, an extension's inner type) is one of this kind: a contextual substitution compiles to type 5 or 6, and a contextual positioning to type 8.
    fn compiles_to(self, kind: u16) -> bool {
        match self {
            LookupKind::SingleSub | LookupKind::SinglePos => kind == 1,
            LookupKind::MultipleSub | LookupKind::PairPos => kind == 2,
            LookupKind::AlternateSub | LookupKind::CursivePos => kind == 3,
            LookupKind::LigatureSub | LookupKind::MarkBase => kind == 4,
            LookupKind::MarkLigature => kind == 5,
            LookupKind::MarkMark => kind == 6,
            LookupKind::ContextSub => kind == 5 || kind == 6,
            LookupKind::ReverseSub | LookupKind::ContextPos => kind == 8,
        }
    }
}

/// A lookup's flags as `fea-rs` resolves a `lookupflag` statement: the flag word, a mark attachment class's number in its high byte and the mark filtering set's bit, and the mark filtering set's index. The classes and sets are numbered by their glyphs, in the order the text first names them, as `fea-rs` numbers them.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Flags {
    pub value: u16,
    pub filter: Option<u16>,
}

/// One lookup the check expects `fea-rs` to build, in the order it adds lookups to its table: its kind, its flags, and the feature or named lookup whose rules build it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Expected {
    pub kind: LookupKind,
    pub flags: Flags,
    pub owner: String,
}

/// The lookups the check expects of GSUB and GPOS, each in its table's order, but the ones `fea-rs` adds for an inline substitution or value record of a contextual rule and for `aalt`, which [`cross_check`] leaves out of the compiled tables.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Model {
    pub gsub: Vec<Expected>,
    pub gpos: Vec<Expected>,
}

/// The lookup a block's rules are building, with what its rules have defined so far.
#[derive(Clone)]
struct Open {
    kind: LookupKind,
    flags: Flags,
    owner: String,
    substitutions: HashMap<u16, Vec<u16>>,
    alternates: HashSet<u16>,
    positions: HashMap<u16, String>,
}

impl Open {
    /// Whether a rule of `natural` kind (a deletion when `deletion`) under `flags` joins this lookup, as `fea-rs` merges a single substitution into a multiple or ligature substitution lookup and turns a single substitution lookup into either for one that follows it, a deletion aside.
    fn joins(&self, natural: LookupKind, deletion: bool, flags: Flags) -> bool {
        self.flags == flags
            && match (natural, self.kind) {
                (LookupKind::SingleSub, LookupKind::MultipleSub | LookupKind::LigatureSub) => true,
                (LookupKind::MultipleSub, LookupKind::SingleSub) => !deletion,
                (LookupKind::LigatureSub, LookupKind::SingleSub) => true,
                (natural, kind) => natural == kind,
            }
    }
}

/// The feature tags whose bare-number value records are a y advance.
const VERTICAL: [&str; 4] = ["vkrn", "vpal", "vhal", "valt"];

/// The glyph ids a glyph, class or deletion of a rule names: the glyphs, or a deletion's none.
enum Named {
    Glyphs(Vec<u16>),
    Null,
}

struct Guard<'g> {
    ids: HashMap<&'g str, u16>,
    names: &'g [&'g str],
    classes: HashMap<String, Vec<u16>>,
    mark_classes: HashMap<String, HashSet<u16>>,
    /// The mark attachment classes and mark filtering sets the text names, by their glyphs, in the order it first names them.
    attachment_classes: Vec<Vec<u16>>,
    filtering_sets: Vec<Vec<u16>>,
    /// The `languagesystem` statements' systems so far, script and language.
    systems: Vec<(String, String)>,
    model: Model,
}

/// A language system as a statement names it: its script and its language.
type System = (String, String);

fn significant(node: &Node) -> impl Iterator<Item = &NodeOrToken> {
    node.iter_children().filter(|child| {
        !matches!(
            child.kind(),
            Kind::Whitespace | Kind::Comment | Kind::Backslash
        )
    })
}

/// The statements of a feature or lookup block: its children between its braces.
fn block_statements(node: &Node) -> impl Iterator<Item = &NodeOrToken> {
    significant(node)
        .skip_while(|child| child.kind() != Kind::LBrace)
        .skip(1)
        .take_while(|child| child.kind() != Kind::RBrace)
}

/// A node's text as its tokens give it, each token once, separated by a space.
fn tokens(node: &Node) -> String {
    node.iter_tokens()
        .filter(|token| {
            !matches!(
                token.kind,
                Kind::Whitespace | Kind::Comment | Kind::Backslash
            )
        })
        .map(|token| token.text.as_str())
        .collect::<Vec<_>>()
        .join(" ")
}

/// The span of the bytes where `start` and `end`, two glyph names of one length, differ, widened to whole runs of digits (`fea-rs`'s `glyph_range::get_diff_range`).
fn differing(start: &str, end: &str) -> Range<usize> {
    let (one, two) = (start.as_bytes(), end.as_bytes());
    let front = one.iter().zip(two).take_while(|(a, b)| a == b).count();
    let back = one.len()
        - one
            .iter()
            .rev()
            .zip(two.iter().rev())
            .take_while(|(a, b)| a == b)
            .count();
    if back < front {
        return 0..0;
    }
    let (mut front, mut back) = (front, back);
    while front > 0 && one[front - 1].is_ascii_digit() {
        front -= 1;
    }
    while back < one.len() && one[back].is_ascii_digit() {
        back += 1;
    }
    front..back
}

/// The glyph names a named glyph range spans, as the feature file specification (and `fea-rs`) reads one: two names of one length that differ in one letter of one case, or in one run of digits written to the same width; `None` for another.
fn range_names(start: &str, end: &str) -> Option<Vec<String>> {
    if start.len() != end.len() || !start.is_ascii() || !end.is_ascii() {
        return None;
    }
    let span = differing(start, end);
    if span.len() == 1 {
        let (one, two) = (start.as_bytes()[span.start], end.as_bytes()[span.start]);
        if one < two
            && one.is_ascii_alphabetic()
            && two.is_ascii_alphabetic()
            && one.is_ascii_uppercase() == two.is_ascii_uppercase()
        {
            return Some(
                (one..=two)
                    .map(|byte| {
                        let mut name = start.as_bytes().to_vec();
                        name[span.start] = byte;
                        String::from_utf8(name).expect("ASCII")
                    })
                    .collect(),
            );
        }
    }
    let (one, two) = (
        start[span.clone()].parse::<u16>().ok()?,
        end[span.clone()].parse::<u16>().ok()?,
    );
    if one >= two {
        return None;
    }
    let width = span.len();
    Some(
        (one..=two)
            .map(|value| {
                let mut name = start.to_owned();
                name.replace_range(span.clone(), &format!("{value:0width$}"));
                name
            })
            .collect(),
    )
}

impl Guard<'_> {
    fn glyph(&self, name: &str) -> Option<u16> {
        self.ids.get(name).copied()
    }

    fn name(&self, id: u16) -> &str {
        self.names.get(usize::from(id)).copied().unwrap_or("?")
    }

    /// The glyphs a class literal (`[…]`) holds, in order, or `None` when one of them does not resolve.
    fn literal(&self, node: &Node) -> Option<Vec<u16>> {
        let mut glyphs = Vec::new();
        for item in significant(node) {
            match item.kind() {
                Kind::LSquare | Kind::RSquare => {}
                Kind::GlyphName => glyphs.push(self.glyph(item.token_text()?)?),
                Kind::NamedGlyphClass => {
                    glyphs.extend(self.classes.get(item.token_text()?)?.iter().copied())
                }
                Kind::GlyphRange => {
                    let ends: Vec<&str> = significant(item.as_node()?)
                        .filter(|end| end.kind() == Kind::GlyphName)
                        .filter_map(NodeOrToken::token_text)
                        .collect();
                    let [start, end] = ends.as_slice() else {
                        return None;
                    };
                    for name in range_names(start, end)? {
                        glyphs.push(self.glyph(&name)?);
                    }
                }
                _ => return None,
            }
        }
        Some(glyphs)
    }

    /// What a glyph, class or `NULL` a rule names resolves to, or `None` when it does not.
    fn named(&self, item: &NodeOrToken) -> Option<Named> {
        Some(match item.kind() {
            Kind::NullKw => Named::Null,
            Kind::GlyphName => Named::Glyphs(vec![self.glyph(item.token_text()?)?]),
            Kind::NamedGlyphClass => Named::Glyphs(self.classes.get(item.token_text()?)?.clone()),
            Kind::GlyphClass => Named::Glyphs(self.literal(item.as_node()?)?),
            _ => return None,
        })
    }

    fn is_named(item: &NodeOrToken) -> bool {
        matches!(
            item.kind(),
            Kind::NullKw | Kind::GlyphName | Kind::NamedGlyphClass | Kind::GlyphClass | Kind::Cid
        )
    }

    /// The glyphs, classes and `NULL`s a rule names before its `by` or `from` and after it.
    fn sides(node: &Node) -> (Vec<&NodeOrToken>, Vec<&NodeOrToken>) {
        let mut before = Vec::new();
        let mut after = Vec::new();
        let mut past = false;
        for child in significant(node) {
            match child.kind() {
                Kind::ByKw | Kind::FromKw => past = true,
                _ if Self::is_named(child) => {
                    if past {
                        after.push(child)
                    } else {
                        before.push(child)
                    }
                }
                _ => {}
            }
        }
        (before, after)
    }

    fn define_class(&mut self, node: &Node) {
        let mut names = significant(node).filter(|child| child.kind() == Kind::NamedGlyphClass);
        let Some(name) = names.next().and_then(NodeOrToken::token_text) else {
            return;
        };
        let glyphs = match names.next() {
            Some(alias) => alias
                .token_text()
                .and_then(|alias| self.classes.get(alias).cloned()),
            None => significant(node)
                .find(|child| child.kind() == Kind::GlyphClass)
                .and_then(NodeOrToken::as_node)
                .and_then(|literal| self.literal(literal)),
        };
        if let Some(glyphs) = glyphs {
            self.classes.insert(name.to_owned(), glyphs);
        }
    }

    fn define_mark_class(&mut self, node: &Node) -> Result<(), Refusal> {
        let glyphs = significant(node)
            .find(|child| Self::is_named(child))
            .and_then(|item| self.named(item));
        let name = significant(node)
            .skip_while(|child| child.kind() != Kind::AnchorNode)
            .find(|child| child.kind() == Kind::NamedGlyphClass)
            .and_then(NodeOrToken::token_text);
        let (Some(Named::Glyphs(glyphs)), Some(name)) = (glyphs, name) else {
            return Ok(());
        };
        let held = self.mark_classes.entry(name.to_owned()).or_default();
        for glyph in &glyphs {
            if !held.insert(*glyph) {
                return Err((
                    node.range(),
                    format!(
                        "`{}` is put in the mark class `{name}` a second time, which feaLib refuses as already defined and fea-rs takes in place of the first",
                        self.name(*glyph)
                    ),
                ));
            }
        }
        let class = self.classes.entry(name.to_owned()).or_default();
        class.extend(glyphs);
        Ok(())
    }

    /// The flags a `lookupflag` statement sets (the `Flags` docs), as `fea-rs` resolves them: a number keeps its low five bits and sets no class or set, and a class's glyphs name its number.
    ///
    /// A mark attachment class that shares a glyph with another, unequal one is refused.
    fn flags(&mut self, node: &Node) -> Result<Flags, Refusal> {
        let items: Vec<&NodeOrToken> = significant(node).skip(1).collect();
        if let Some(number) = items.iter().find(|item| item.kind() == Kind::Number) {
            let raw: u16 = number
                .token_text()
                .and_then(|text| text.parse().ok())
                .unwrap_or(0);
            return Ok(Flags {
                value: raw & 0x1F,
                filter: None,
            });
        }
        let mut flags = Flags::default();
        let mut items = items.into_iter();
        while let Some(item) = items.next() {
            let mut class = |guard: &Guard<'_>| -> Vec<u16> {
                let mut glyphs = items
                    .next()
                    .and_then(|class| match guard.named(class) {
                        Some(Named::Glyphs(glyphs)) => Some(glyphs),
                        _ => None,
                    })
                    .unwrap_or_default();
                glyphs.sort_unstable();
                glyphs.dedup();
                glyphs
            };
            match item.kind() {
                Kind::RightToLeftKw => flags.value |= 0x1,
                Kind::IgnoreBaseGlyphsKw => flags.value |= 0x2,
                Kind::IgnoreLigaturesKw => flags.value |= 0x4,
                Kind::IgnoreMarksKw => flags.value |= 0x8,
                Kind::MarkAttachmentTypeKw => {
                    let glyphs = class(self);
                    let number = match self
                        .attachment_classes
                        .iter()
                        .position(|held| *held == glyphs)
                    {
                        Some(at) => at + 1,
                        None => {
                            if let Some(shared) = glyphs.iter().find(|glyph| {
                                self.attachment_classes
                                    .iter()
                                    .any(|held| held.contains(glyph))
                            }) {
                                return Err((
                                    node.range(),
                                    format!(
                                        "`{}` is in this mark attachment class and in another of other glyphs, where GDEF gives a glyph one, which feaLib refuses and fea-rs settles by an order that changes from run to run",
                                        self.name(*shared)
                                    ),
                                ));
                            }
                            self.attachment_classes.push(glyphs);
                            self.attachment_classes.len()
                        }
                    };
                    flags.value = (flags.value & 0x00FF) | ((number as u16) << 8);
                }
                Kind::UseMarkFilteringSetKw => {
                    let glyphs = class(self);
                    let index = match self.filtering_sets.iter().position(|held| *held == glyphs) {
                        Some(at) => at,
                        None => {
                            self.filtering_sets.push(glyphs);
                            self.filtering_sets.len() - 1
                        }
                    };
                    flags.value |= 0x10;
                    flags.filter = Some(index as u16);
                }
                _ => {}
            }
        }
        Ok(flags)
    }

    /// Records the lookup `open` builds, if any, as `fea-rs` adds it to its table once it is finished.
    fn finish(&mut self, open: &mut Option<Open>) {
        if let Some(open) = open.take() {
            let expected = Expected {
                kind: open.kind,
                flags: open.flags,
                owner: open.owner,
            };
            if expected.kind.is_gsub() {
                self.model.gsub.push(expected);
            } else {
                self.model.gpos.push(expected);
            }
        }
    }

    /// Checks a block's statements, a feature block's top level (`feature` its tag) or a lookup block's (`feature` the enclosing feature's tag, if any), whose lookups `owner` names (`named` for a lookup block), starting under `flags` and the language systems `systems`; returns the flags in force at its end.
    fn block(
        &mut self,
        node: &Node,
        owner: &str,
        named: bool,
        feature: Option<&str>,
        mut flags: Flags,
        systems: &mut Vec<System>,
    ) -> Result<Flags, Refusal> {
        let mut open: Option<Open> = None;
        let mut redundant: Option<Open> = None;
        let mut deletion: Option<Range<usize>> = None;
        let mut other_type = false;
        let vertical = feature.is_some_and(|tag| VERTICAL.contains(&tag));
        // Whether the block has reached a `script` or `language` statement, and whether it gave rules before one, which a language inherits.
        let (mut scoped, mut inherited) = (false, false);
        // The languages this block has named, each under its script.
        let mut languages: HashSet<System> = HashSet::new();
        for statement in block_statements(node) {
            let range = statement.range();
            let Some(node) = statement.as_node() else {
                continue;
            };
            let natural = match statement.kind() {
                Kind::GlyphClassDefNode => {
                    self.define_class(node);
                    continue;
                }
                Kind::MarkClassNode => {
                    self.define_mark_class(node)?;
                    continue;
                }
                Kind::LookupFlagNode => {
                    flags = self.flags(node)?;
                    continue;
                }
                Kind::ScriptNode | Kind::LanguageNode if named => {
                    return Err((
                        range,
                        "a `script` or `language` statement in a lookup block, whose language can inherit the rules before the block, which feaLib gives it and fea-rs can leave out of it: write the statement in the feature, outside its lookup blocks".to_owned(),
                    ));
                }
                Kind::ScriptNode => {
                    scoped = true;
                    let script = tags(node).into_iter().next().unwrap_or_default();
                    let system = (script, "dflt".to_owned());
                    if systems.as_slice() == std::slice::from_ref(&system) {
                        // A second such statement in a row finds no lookup open and keeps the one before the first.
                        redundant = open.clone().or(redundant);
                    } else {
                        flags = Flags::default();
                        deletion = None;
                        other_type = false;
                        redundant = None;
                    }
                    self.finish(&mut open);
                    *systems = vec![system];
                    continue;
                }
                Kind::LanguageNode => {
                    scoped = true;
                    if inherited
                        && tags(node).iter().any(|tag| tag != "dflt")
                        && !significant(node).any(|child| child.kind() == Kind::ExcludeDfltKw)
                    {
                        return Err((
                            range,
                            "a `language` statement that inherits the rules before this feature's first `script` or `language` statement, which feaLib gives the language and fea-rs can leave out of it: write the rules again under the language, with `exclude_dflt`".to_owned(),
                        ));
                    }
                    let script = systems
                        .first()
                        .map_or_else(|| "DFLT".to_owned(), |system| system.0.clone());
                    *systems = tags(node)
                        .into_iter()
                        .map(|language| (script.clone(), language))
                        .collect();
                    for system in systems.iter().filter(|(_, language)| language != "dflt") {
                        if !languages.insert(system.clone()) {
                            return Err((
                                range,
                                format!(
                                    "the feature names the language `{}` a second time under the script `{}`, where feaLib can give the language the rules the script's default language holds by then in place of those it had, and fea-rs keeps what the first statement gave it: write the language's rules under one statement",
                                    system.1, system.0
                                ),
                            ));
                        }
                    }
                    self.finish(&mut open);
                    deletion = None;
                    other_type = false;
                    redundant = None;
                    continue;
                }
                Kind::LookupRefNode => {
                    if open.is_some() {
                        return Err((
                            range,
                            "a lookup reference after a rule of this block whose lookup is still open, which fea-rs registers ahead of that lookup and keeps it open past the reference, where feaLib registers it after that lookup and closes it, so the two compilers build different lookups".to_owned(),
                        ));
                    }
                    inherited |= !scoped;
                    continue;
                }
                Kind::LookupBlockNode => {
                    inherited |= !scoped;
                    self.finish(&mut open);
                    redundant = None;
                    let name = significant(node)
                        .find(|child| child.kind() == Kind::Label)
                        .and_then(NodeOrToken::token_text)
                        .unwrap_or("")
                        .to_owned();
                    let mut inner = systems.clone();
                    let after = self.block(node, &name, true, feature, flags, &mut inner)?;
                    if feature.is_some() {
                        flags = after;
                    }
                    continue;
                }
                Kind::SubtableNode => {
                    if open.as_ref().map(|open| open.kind) == Some(LookupKind::PairPos) {
                        return Err((
                            range,
                            "a `subtable;` break in a pair-positioning lookup, which fea-rs keeps in its place where feaLib writes every glyph pair ahead of every class pair, so the two compilers kern differently".to_owned(),
                        ));
                    }
                    continue;
                }
                Kind::GsubType1 => {
                    let (_, after) = Self::sides(node);
                    if after
                        .first()
                        .is_some_and(|item| item.kind() == Kind::NullKw)
                    {
                        LookupKind::MultipleSub
                    } else {
                        LookupKind::SingleSub
                    }
                }
                Kind::GsubType2 => LookupKind::MultipleSub,
                Kind::GsubType3 => LookupKind::AlternateSub,
                Kind::GsubType4 => LookupKind::LigatureSub,
                Kind::GsubType6 | Kind::GsubIgnore => LookupKind::ContextSub,
                Kind::GsubType8 => LookupKind::ReverseSub,
                Kind::GposType1 => LookupKind::SinglePos,
                Kind::GposType2 => LookupKind::PairPos,
                Kind::GposType3 => LookupKind::CursivePos,
                Kind::GposType4 => LookupKind::MarkBase,
                Kind::GposType5 => LookupKind::MarkLigature,
                Kind::GposType6 => LookupKind::MarkMark,
                Kind::GposType7 | Kind::GposType8 | Kind::GposIgnore => LookupKind::ContextPos,
                _ => continue,
            };
            inherited |= !scoped;
            if vertical && named && !natural.is_gsub() && holds_bare_value(node) {
                return Err((
                    range,
                    "a bare number as a value record in a named lookup of a vertical feature, which feaLib reads as a y advance and fea-rs as an x advance: write the whole record, `<0 0 0 y>`".to_owned(),
                ));
            }
            let is_deletion =
                statement.kind() == Kind::GsubType1 && natural == LookupKind::MultipleSub;
            if is_deletion {
                deletion.get_or_insert(range.clone());
            }
            if natural != LookupKind::MultipleSub {
                other_type = true;
            }
            if let Some(previous) = redundant.take()
                && previous.joins(natural, is_deletion, flags)
            {
                return Err((
                    range,
                    "a rule after a `script` statement that names the language system already in force, which fea-rs starts another lookup at where feaLib adds the rule to the lookup before the statement, so the two compilers build different lookups".to_owned(),
                ));
            }
            match open.as_mut() {
                Some(held) if held.joins(natural, is_deletion, flags) => {
                    if held.kind == LookupKind::SingleSub
                        && matches!(natural, LookupKind::MultipleSub | LookupKind::LigatureSub)
                    {
                        held.kind = natural;
                    }
                }
                _ => {
                    self.finish(&mut open);
                    open = Some(Open {
                        kind: natural,
                        flags,
                        owner: owner.to_owned(),
                        substitutions: HashMap::new(),
                        alternates: HashSet::new(),
                        positions: HashMap::new(),
                    });
                }
            }
            let lookup = open.as_mut().expect("a lookup is open");
            match (statement.kind(), lookup.kind) {
                (
                    Kind::GsubType1 | Kind::GsubType2,
                    LookupKind::SingleSub | LookupKind::MultipleSub,
                ) => {
                    for (target, replacement) in self.substitutions(node) {
                        if let Some(held) = lookup.substitutions.get(&target)
                            && *held != replacement
                        {
                            return Err((
                                range,
                                format!(
                                    "`{}` is substituted a second time in one lookup, by another replacement, which feaLib refuses as already defined and fea-rs takes in place of the first",
                                    self.name(target)
                                ),
                            ));
                        }
                        lookup.substitutions.insert(target, replacement);
                    }
                }
                (Kind::GsubType3, _) => {
                    let (before, _) = Self::sides(node);
                    if let Some(Named::Glyphs(targets)) =
                        before.first().and_then(|item| self.named(item))
                    {
                        for target in targets {
                            if !lookup.alternates.insert(target) {
                                return Err((
                                    range,
                                    format!(
                                        "`{}` is given alternates a second time in one lookup, which feaLib refuses as already defined and fea-rs takes in place of the first",
                                        self.name(target)
                                    ),
                                ));
                            }
                        }
                    }
                }
                (Kind::GposType1, _) => {
                    let target = significant(node).find(|child| Self::is_named(child));
                    let value = significant(node)
                        .find(|child| child.kind() == Kind::ValueRecordNode)
                        .and_then(NodeOrToken::as_node)
                        .map(tokens);
                    let (Some(Named::Glyphs(targets)), Some(value)) =
                        (target.and_then(|item| self.named(item)), value)
                    else {
                        continue;
                    };
                    let value = if value.parse::<i32>().is_ok() {
                        if vertical {
                            format!("< 0 0 0 {value} >")
                        } else {
                            format!("< 0 0 {value} 0 >")
                        }
                    } else {
                        value
                    };
                    for target in targets {
                        if let Some(held) = lookup.positions.get(&target)
                            && *held != value
                        {
                            return Err((
                                range,
                                format!(
                                    "`{}` is positioned a second time in one lookup, by another value, which feaLib refuses as already defined and fea-rs takes in place of the first",
                                    self.name(target)
                                ),
                            ));
                        }
                        lookup.positions.insert(target, value.clone());
                    }
                }
                _ => {}
            }
        }
        self.finish(&mut open);
        if let (Some(range), true) = (deletion, other_type) {
            return Err((
                range,
                "a deletion (`by NULL`) beside a rule of another type, with no `language` statement or `script` statement of another language system between them, whose lookups feaLib and fea-rs register differently".to_owned(),
            ));
        }
        Ok(flags)
    }

    /// The target-to-replacement pairs a single or multiple substitution (or a deletion) gives, as `fea-rs` pairs them; none for a rule that does not resolve or that the compiler refuses itself.
    fn substitutions(&self, node: &Node) -> Vec<(u16, Vec<u16>)> {
        let (before, after) = Self::sides(node);
        let Some(Named::Glyphs(targets)) = before.first().and_then(|item| self.named(item)) else {
            return Vec::new();
        };
        let mut sequence = Vec::new();
        for item in &after {
            match self.named(item) {
                Some(Named::Null) => {}
                Some(Named::Glyphs(glyphs)) => sequence.push(glyphs),
                None => return Vec::new(),
            }
        }
        let mut pairs = Vec::with_capacity(targets.len());
        for (at, target) in targets.iter().enumerate() {
            let mut replacement = Vec::with_capacity(sequence.len());
            for glyphs in &sequence {
                match glyphs.as_slice() {
                    [only] => replacement.push(*only),
                    many if many.len() == targets.len() => replacement.push(many[at]),
                    _ => return Vec::new(),
                }
            }
            pairs.push((*target, replacement));
        }
        pairs
    }
}

/// Whether a rule holds a value record that is a bare number.
fn holds_bare_value(node: &Node) -> bool {
    significant(node).any(|child| match child.as_node() {
        Some(record) if child.kind() == Kind::ValueRecordNode => {
            tokens(record).parse::<i64>().is_ok()
        }
        Some(inner) => holds_bare_value(inner),
        None => false,
    })
}

/// Refuses the first number that does not fit the signed 16-bit field `fea-rs` parses it into, but a `lookupflag` statement's, which its validation holds to an unsigned one.
fn check_numbers(root: &Node) -> Result<(), Refusal> {
    let mut before = Kind::Eof;
    for token in root.iter_tokens() {
        if matches!(token.kind, Kind::Whitespace | Kind::Comment) {
            continue;
        }
        if token.kind == Kind::Number
            && before != Kind::LookupflagKw
            && token.text.parse::<i16>().is_err()
        {
            return Err((
                token.range(),
                format!(
                    "the number {} does not fit its 16-bit field, -32,768 to 32,767",
                    token.text
                ),
            ));
        }
        before = token.kind;
    }
    Ok(())
}

/// Refuses the first of a rune kern text's `statements`, compiled alone, that the splice would not carry into the font as a whole compile does ([`crate::kern_compile`]): anything but a glyph class definition, a lookup block, and the `kern` feature's lookup blocks and references, holding single, pair and chained positioning rules under a `lookupflag`. [`crate::emit_gpos::emit_kern`] writes class definitions, lookup blocks of single and chained positioning rules, and the `kern` feature.
pub fn kern_alone<'n>(statements: impl Iterator<Item = &'n NodeOrToken>) -> Result<(), Refusal> {
    for statement in statements {
        let Some(node) = statement.as_node() else {
            continue;
        };
        match statement.kind() {
            Kind::FeatureNode | Kind::LookupBlockNode => {
                kern_alone(&mut block_statements(node) as &mut dyn Iterator<Item = _>)?
            }
            Kind::GlyphClassDefNode
            | Kind::LookupRefNode
            | Kind::LookupFlagNode
            | Kind::GposType1
            | Kind::GposType2
            | Kind::GposType8 => {}
            _ => {
                return Err((
                    node.range(),
                    "a rune kern text holds glyph classes, and lookups of single, pair and chained positioning rules in the `kern` feature, and a kern recompile would leave this statement out of the font".to_owned(),
                ));
            }
        }
    }
    Ok(())
}

/// The tags a `script` or `language` statement names, as written.
fn tags(node: &Node) -> Vec<String> {
    significant(node)
        .filter(|child| child.kind() == Kind::Tag)
        .filter_map(NodeOrToken::token_text)
        .map(|tag| tag.trim().to_owned())
        .collect()
}

/// Refuses the feature text whose parse tree is `root` (the module docs give what and why), for a font whose glyphs are `glyph_names` in glyph order; the refusal is the first statement found, by its span in the text. Returns the lookups the check expects `fea-rs` to build, which [`cross_check`] holds the compiled tables to.
pub fn check(root: &Node, glyph_names: &[&str]) -> Result<Model, Refusal> {
    check_numbers(root)?;
    let mut guard = Guard {
        ids: glyph_names
            .iter()
            .enumerate()
            .map(|(id, name)| (*name, id as u16))
            .collect(),
        names: glyph_names,
        classes: HashMap::new(),
        mark_classes: HashMap::new(),
        attachment_classes: Vec::new(),
        filtering_sets: Vec::new(),
        systems: Vec::new(),
        model: Model::default(),
    };
    for statement in significant(root) {
        let Some(node) = statement.as_node() else {
            continue;
        };
        match statement.kind() {
            Kind::LanguageSystemNode => {
                let named = tags(node);
                if let [script, language] = named.as_slice() {
                    let system = (script.clone(), language.clone());
                    if !guard.systems.contains(&system) {
                        guard.systems.push(system);
                    }
                }
            }
            Kind::GlyphClassDefNode => guard.define_class(node),
            Kind::MarkClassNode => guard.define_mark_class(node)?,
            Kind::FeatureNode => {
                let tag = significant(node)
                    .find(|child| child.kind() == Kind::Tag)
                    .and_then(NodeOrToken::token_text)
                    .unwrap_or("")
                    .to_owned();
                if tag == "aalt" || tag == "size" {
                    continue;
                }
                let mut systems = if guard.systems.is_empty() {
                    vec![("DFLT".to_owned(), "dflt".to_owned())]
                } else {
                    guard.systems.clone()
                };
                guard.block(
                    node,
                    &tag,
                    false,
                    Some(&tag),
                    Flags::default(),
                    &mut systems,
                )?;
            }
            Kind::LookupBlockNode => {
                let name = significant(node)
                    .find(|child| child.kind() == Kind::Label)
                    .and_then(NodeOrToken::token_text)
                    .unwrap_or("")
                    .to_owned();
                guard.block(node, &name, true, None, Flags::default(), &mut Vec::new())?;
            }
            _ => {}
        }
    }
    Ok(guard.model)
}

/// One compiled lookup as [`cross_check`] reads it: its type (an extension's inner type), its flag word and its mark filtering set, and the lookups its contextual records name.
struct Compiled {
    kind: u16,
    flags: Flags,
    named: Vec<u16>,
}

fn records(each: &mut Vec<u16>, records: &[write_fonts::tables::layout::SequenceLookupRecord]) {
    each.extend(records.iter().map(|record| record.lookup_list_index));
}

fn context_named(table: &write_fonts::tables::layout::SequenceContext) -> Vec<u16> {
    use write_fonts::tables::layout::SequenceContext;
    let mut named = Vec::new();
    match table {
        SequenceContext::Format1(table) => {
            for rule in table
                .seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .flat_map(|set| set.seq_rules.iter())
            {
                records(&mut named, &rule.seq_lookup_records);
            }
        }
        SequenceContext::Format2(table) => {
            for rule in table
                .class_seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .flat_map(|set| set.class_seq_rules.iter())
            {
                records(&mut named, &rule.seq_lookup_records);
            }
        }
        SequenceContext::Format3(table) => records(&mut named, &table.seq_lookup_records),
        _ => {}
    }
    named
}

fn chain_named(table: &write_fonts::tables::layout::ChainedSequenceContext) -> Vec<u16> {
    use write_fonts::tables::layout::ChainedSequenceContext;
    let mut named = Vec::new();
    match table {
        ChainedSequenceContext::Format1(table) => {
            for rule in table
                .chained_seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .flat_map(|set| set.chained_seq_rules.iter())
            {
                records(&mut named, &rule.seq_lookup_records);
            }
        }
        ChainedSequenceContext::Format2(table) => {
            for rule in table
                .chained_class_seq_rule_sets
                .iter()
                .filter_map(|set| set.as_ref())
                .flat_map(|set| set.chained_class_seq_rules.iter())
            {
                records(&mut named, &rule.seq_lookup_records);
            }
        }
        ChainedSequenceContext::Format3(table) => records(&mut named, &table.seq_lookup_records),
        _ => {}
    }
    named
}

fn gsub_lookups(gsub: &write_fonts::tables::gsub::Gsub) -> (Vec<Compiled>, Vec<u16>) {
    use write_fonts::tables::gsub::{ExtensionSubtable, SubstitutionLookup};
    let lookups = gsub
        .lookup_list
        .as_ref()
        .map_or(&[][..], |list| &list.lookups[..]);
    let compiled = lookups
        .iter()
        .map(|lookup| {
            let (kind, flag, filter, named) = match &**lookup {
                SubstitutionLookup::Single(l) => {
                    (1, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                SubstitutionLookup::Multiple(l) => {
                    (2, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                SubstitutionLookup::Alternate(l) => {
                    (3, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                SubstitutionLookup::Ligature(l) => {
                    (4, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                SubstitutionLookup::Contextual(l) => (
                    5,
                    l.lookup_flag,
                    l.mark_filtering_set,
                    l.subtables
                        .iter()
                        .flat_map(|table| context_named(table))
                        .collect(),
                ),
                SubstitutionLookup::ChainContextual(l) => (
                    6,
                    l.lookup_flag,
                    l.mark_filtering_set,
                    l.subtables
                        .iter()
                        .flat_map(|table| chain_named(table))
                        .collect(),
                ),
                SubstitutionLookup::Reverse(l) => {
                    (8, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                SubstitutionLookup::Extension(l) => {
                    let mut named = Vec::new();
                    let mut kind = 7;
                    for table in &l.subtables {
                        kind = match &**table {
                            ExtensionSubtable::Single(_) => 1,
                            ExtensionSubtable::Multiple(_) => 2,
                            ExtensionSubtable::Alternate(_) => 3,
                            ExtensionSubtable::Ligature(_) => 4,
                            ExtensionSubtable::Contextual(table) => {
                                named.extend(context_named(&table.extension));
                                5
                            }
                            ExtensionSubtable::ChainContextual(table) => {
                                named.extend(chain_named(&table.extension));
                                6
                            }
                            ExtensionSubtable::Reverse(_) => 8,
                        };
                    }
                    (kind, l.lookup_flag, l.mark_filtering_set, named)
                }
            };
            Compiled {
                kind,
                flags: Flags {
                    value: flag.to_bits(),
                    filter,
                },
                named,
            }
        })
        .collect();
    let aalt = gsub.feature_list.as_ref().map_or(Vec::new(), |list| {
        list.feature_records
            .iter()
            .filter(|record| record.feature_tag == write_fonts::types::Tag::new(b"aalt"))
            .flat_map(|record| record.feature.lookup_list_indices.iter().copied())
            .collect()
    });
    (compiled, aalt)
}

fn gpos_lookups(gpos: &write_fonts::tables::gpos::Gpos) -> Vec<Compiled> {
    use write_fonts::tables::gpos::{ExtensionSubtable, PositionLookup};
    let lookups = gpos
        .lookup_list
        .as_ref()
        .map_or(&[][..], |list| &list.lookups[..]);
    lookups
        .iter()
        .map(|lookup| {
            let (kind, flag, filter, named) = match &**lookup {
                PositionLookup::Single(l) => (1, l.lookup_flag, l.mark_filtering_set, Vec::new()),
                PositionLookup::Pair(l) => (2, l.lookup_flag, l.mark_filtering_set, Vec::new()),
                PositionLookup::Cursive(l) => (3, l.lookup_flag, l.mark_filtering_set, Vec::new()),
                PositionLookup::MarkToBase(l) => {
                    (4, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                PositionLookup::MarkToLig(l) => {
                    (5, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                PositionLookup::MarkToMark(l) => {
                    (6, l.lookup_flag, l.mark_filtering_set, Vec::new())
                }
                PositionLookup::Contextual(l) => (
                    7,
                    l.lookup_flag,
                    l.mark_filtering_set,
                    l.subtables
                        .iter()
                        .flat_map(|table| context_named(table))
                        .collect(),
                ),
                PositionLookup::ChainContextual(l) => (
                    8,
                    l.lookup_flag,
                    l.mark_filtering_set,
                    l.subtables
                        .iter()
                        .flat_map(|table| chain_named(table))
                        .collect(),
                ),
                PositionLookup::Extension(l) => {
                    let mut named = Vec::new();
                    let mut kind = 9;
                    for table in &l.subtables {
                        kind = match &**table {
                            ExtensionSubtable::Single(_) => 1,
                            ExtensionSubtable::Pair(_) => 2,
                            ExtensionSubtable::Cursive(_) => 3,
                            ExtensionSubtable::MarkToBase(_) => 4,
                            ExtensionSubtable::MarkToLig(_) => 5,
                            ExtensionSubtable::MarkToMark(_) => 6,
                            ExtensionSubtable::Contextual(table) => {
                                named.extend(context_named(&table.extension));
                                7
                            }
                            ExtensionSubtable::ChainContextual(table) => {
                                named.extend(chain_named(&table.extension));
                                8
                            }
                        };
                    }
                    (kind, l.lookup_flag, l.mark_filtering_set, named)
                }
            };
            Compiled {
                kind,
                flags: Flags {
                    value: flag.to_bits(),
                    filter,
                },
                named,
            }
        })
        .collect()
}

/// Holds one table's compiled lookups to the ones the model expects: the compiled lookups in their order, less those `aalt` names and those a contextual lookup's records name past its own index (the lookups `fea-rs` adds for its rules' inline substitutions and value records, right after it), must be as many as expected, each of the expected kind and flags.
fn hold(
    table: &str,
    compiled: &[Compiled],
    aalt: &[u16],
    expected: &[Expected],
) -> Result<(), String> {
    let mut inline: HashSet<usize> = HashSet::new();
    for (index, lookup) in compiled.iter().enumerate() {
        inline.extend(
            lookup
                .named
                .iter()
                .map(|named| usize::from(*named))
                .filter(|named| *named > index),
        );
    }
    let kept: Vec<(usize, &Compiled)> = compiled
        .iter()
        .enumerate()
        .filter(|(index, _)| !inline.contains(index) && !aalt.contains(&(*index as u16)))
        .collect();
    let describe = |kind: u16, flags: Flags| match flags.filter {
        Some(set) => format!(
            "type {kind} with flag {:#06x} and mark filtering set {set}",
            flags.value
        ),
        None => format!("type {kind} with flag {:#06x}", flags.value),
    };
    for (at, want) in expected.iter().enumerate() {
        let Some((index, got)) = kept.get(at) else {
            return Err(format!(
                "the check expects a {table} lookup of `{}` that fea-rs did not build: this compile's reading of the feature text and fea-rs's disagree, so the text is refused rather than compiled to lookups feaLib might not build",
                want.owner
            ));
        };
        if !want.kind.compiles_to(got.kind) || want.flags != got.flags {
            return Err(format!(
                "fea-rs built {table} lookup {index} for `{}` as {}, where the check expects {:?} with flag {:#06x}: this compile's reading of the feature text and fea-rs's disagree, so the text is refused rather than compiled to lookups feaLib might not build",
                want.owner,
                describe(got.kind, got.flags),
                want.kind,
                want.flags.value
            ));
        }
    }
    if let Some((index, got)) = kept.get(expected.len()) {
        return Err(format!(
            "fea-rs built {table} lookup {index}, {}, which the check does not expect after {}: this compile's reading of the feature text and fea-rs's disagree, so the text is refused rather than compiled to lookups feaLib might not build",
            describe(got.kind, got.flags),
            expected
                .last()
                .map_or("no lookup".to_owned(), |last| format!(
                    "the lookups of `{}`",
                    last.owner
                ))
        ));
    }
    Ok(())
}

/// Holds the compiled GSUB and GPOS, as `fea-rs` builds them and before the dispatch, to the lookups the check expects (`model`), so a construct the check reads otherwise than `fea-rs` fails the compile instead of escaping the check's refusals; the refusal is one line naming the feature or lookup.
pub fn cross_check(
    model: &Model,
    gsub: Option<&write_fonts::tables::gsub::Gsub>,
    gpos: Option<&write_fonts::tables::gpos::Gpos>,
) -> Result<(), String> {
    let (compiled, aalt) = gsub.map(gsub_lookups).unwrap_or_default();
    hold("GSUB", &compiled, &aalt, &model.gsub)?;
    let compiled = gpos.map(gpos_lookups).unwrap_or_default();
    hold("GPOS", &compiled, &[], &model.gpos)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_glyph_range_spans_one_letter_or_one_run_of_digits() {
        assert_eq!(
            range_names("l", "n").unwrap(),
            ["l", "m", "n"].map(str::to_owned)
        );
        assert_eq!(
            range_names("a.sc", "c.sc").unwrap(),
            ["a.sc", "b.sc", "c.sc"].map(str::to_owned)
        );
        assert_eq!(
            range_names("uni0041", "uni0043").unwrap(),
            ["uni0041", "uni0042", "uni0043"].map(str::to_owned)
        );
        assert_eq!(
            range_names("x08", "x10").unwrap(),
            ["x08", "x09", "x10"].map(str::to_owned)
        );
        assert_eq!(range_names("a", "B"), None);
        assert_eq!(range_names("c", "a"), None);
        assert_eq!(range_names("ab", "abc"), None);
    }
}
