//! The check that the one table built for every combination of the stylistic sets answers every text someone can type. `ams-build check-sets <spec> <derived spec> <directory>` runs it, after the check of the derived spec ([`crate::set_projection`]), over the windows, `settlement-every-set.tsv` and `joins-every-set.tsv` there. The windows are `windows-every-set.tsv`, which the kernel writes by itself, or the parts a build keeps them in ([`crate::windows_parts`]).
//!
//! The table has no row for a window whose letters disagree on a set, nor for any other window no text reaches, so a missing row is a mistake only where a text holds the window. Which windows those are is worked out here, and nothing the kernel says of it is read: not the windows it passed over, nor its search for the rows a text reaches.
//!
//! **What is proved.**
//!
//! - *Every window a text reaches has its row.* The search starts at each boundary, before every letter, and goes on from each row it reaches: the row's outcome is the next letter's left cell, its lookahead the next letter and what follows, and a slot the row leaves unread (`#NA`) may hold anything. A row is followed for the combinations of the sets it was reached under, and in each only a letter's copy for that combination comes next, so the letters of a text agree. Only the row before says what follows a letter: what an earlier row read past it is not remembered where the row between leaves the slot unread, so the search can reach a window whose text contradicts itself, and never misses one a text holds. Where a ligature's letters stand side by side, or a ligature itself, a window counts only if some text forms so by the original spec ([`crate::text::Formation`]).
//! - *The rules answer each such row as the row says*, first match first, also where a rule reads a slot the row leaves unread, for each token a text can have there.
//! - *Each rule has a certificate*, a text whose letters agree on the sets, in which the rule is the first to match somewhere, and which the rules settle as the original spec does under those sets.
//! - `settlement-every-set.tsv` holds the head's rules, `joins-every-set.tsv` a line for each two cells a text sets side by side, and `cited_provenance` every record a rule cites.
//!
//! **What it does not see.**
//!
//! - Whether a row is right, beyond the texts of the certificates: a row and its rules that agree on a wrong answer pass. The kernel's replays settle texts by the original spec and find those.
//! - Whether `passed_over` is the right count. It has to be a count, and the answer repeats it. The windows it counts are gone from the table, and how many there are depends on where the kernel's own search over windows no text holds stops, so to count them again would be to run that search.
//! - A rule left out of every place that holds it (the head's `rules`, `certificates` and `buckets`, and `settlement-every-set.tsv`), where a later rule answers the same: every text still settles the same.
//! - Whether `cited_provenance` names a record only windows no text holds use, and whether a join's line says the right thing.
//!
//! A row no text reaches answers nothing and is no fault. The answer counts them.

use std::collections::hash_map::Entry;
use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::fmt;
use std::fs::File;
use std::io::{BufRead, BufReader};
use std::path::Path;

use ams_kernel::engine::EngineModes;
use ams_kernel::hash::HashMap as FastMap;
use ams_kernel::index::SpecIndex;
use ams_kernel::kern_document::rune_label;
use ams_kernel::model::Sym;
use ams_kernel::row_merge::KeyedMerge;
use ams_kernel::types::{EDGE, NAMER_DOT, RightToken, SPACE, ZWNJ, cell_label};
use ams_kernel::walk::Walk;
use serde_json::Value;

use crate::markers::marker_features;
use crate::set_projection::{Sets, copy_name, listed, subsets};
use crate::text::Formation;
use crate::view::View;
use crate::windows_parts::{self, GzReader};

/// The table's name in its files.
const EVERY_SET: &str = "every-set";
const WINDOWS: &str = "windows-every-set.tsv";

/// How many faults of one kind are written out. The rest are counted.
const SHOWN: usize = 5;

/// A token of a window: `#NA`, one of the four boundaries, or a letter's copy.
type Token = u8;

const NA: Token = 0;
const AT_EDGE: Token = 1;
const AT_ZWNJ: Token = 3;
const BOUNDARIES: [(&str, RightToken, &str); 4] = [
    ("#EDGE", EDGE, "the end of the text"),
    ("space", SPACE, "a space"),
    ("uni200C", ZWNJ, "a ZWNJ"),
    ("periodcentered", NAMER_DOT, "a namer dot"),
];
const FIRST_LETTER: Token = 1 + BOUNDARIES.len() as Token;

/// A left cell or an outcome, by its place in [`Table::cells`]. The boundaries come first, under their own token numbers.
type Cell = u16;

/// The combinations of the sets, one bit each, in the order of [`subsets`].
type Combinations = u32;

/// The slots of a window: the four after the letter.
const SLOTS: u32 = 4;
const CELL_BITS: u32 = 16;

/// A window as one number, so that the windows of one letter after one cell are together, and among them those with the same first slots.
fn key(input: Token, left: Cell, slots: [Token; 4]) -> u64 {
    let window = (u64::from(input) << CELL_BITS) | u64::from(left);
    slots
        .iter()
        .fold(window, |key, slot| (key << 8) | u64::from(*slot))
}

fn unpacked(key: u64) -> (Token, Cell, [Token; 4]) {
    let slot = |at: u32| (key >> (8 * (SLOTS - 1 - at))) as Token;
    let window = key >> (8 * SLOTS);
    (
        (window >> CELL_BITS) as Token,
        window as Cell,
        [slot(0), slot(1), slot(2), slot(3)],
    )
}

/// The letters of the table and what the original spec says of them.
struct Letters<'i> {
    /// Each token's name in the table's files.
    names: Vec<String>,
    ids: FastMap<String, Token>,
    /// Each token as the original spec has it: a copy as its letter.
    bare: Vec<RightToken>,
    /// The combinations a text can hold the token under.
    under: Vec<Combinations>,
    /// A ligature's letters, and for any other token itself, as the original spec has them.
    spelled: Vec<Vec<RightToken>>,
    /// Each copy as the token of its letter with no sets on, and any other token as itself.
    bare_ids: Vec<Token>,
    /// For each two tokens, whether they stand side by side in some ligature.
    pairs: Vec<Vec<bool>>,
    /// How many letters the longest ligature has.
    longest: usize,
    formation: Formation<'i>,
    /// The answers of [`Letters::stands`].
    formed: FastMap<Vec<Token>, bool>,
}

impl<'i> Letters<'i> {
    fn new(index: &'i SpecIndex, sets: &[String]) -> Result<Self, String> {
        let features = marker_features(View::new(index));
        let combinations = subsets(sets);
        if combinations.len() > Combinations::BITS as usize {
            return Err(format!(
                "{} sets have more combinations than this check follows at once",
                sets.len()
            ));
        }
        let every = (0..combinations.len()).fold(0, |mask, at| mask | 1 << at);
        let mut names = vec!["#NA".to_owned()];
        let mut bare = vec![EDGE];
        let mut under = vec![every];
        let mut spelled = vec![Vec::new()];
        let mut bare_ids = vec![NA];
        for (name, token, _) in BOUNDARIES {
            names.push(name.to_owned());
            bare.push(token);
            under.push(every);
            spelled.push(vec![token]);
            bare_ids.push(bare_ids.len() as Token);
        }
        let mut longest = 1;
        let mut side_by_side = BTreeSet::new();
        for (letter, rune) in index.runes().iter() {
            let token = index.letter(*letter).expect("the spec holds its letter");
            let letters: Vec<Sym> = rune.sequence.clone().unwrap_or_else(|| vec![*letter]);
            longest = longest.max(letters.len());
            side_by_side.extend(letters.windows(2).map(|pair| (pair[0], pair[1])));
            let raw: Option<Vec<RightToken>> =
                letters.iter().map(|letter| index.letter(*letter)).collect();
            let name = index.resolve(*letter);
            let own = features.get(name).map_or(&[][..], Vec::as_slice);
            let raw = raw.ok_or_else(|| {
                format!(
                    "the spec has {} and not each of its letters",
                    rune_label(name)
                )
            })?;
            let first = names.len() as Token;
            for state in subsets(own) {
                let mask = combinations
                    .iter()
                    .enumerate()
                    .filter(|(_, on)| {
                        own.iter()
                            .all(|set| on.contains(set) == state.contains(set))
                    })
                    .fold(0, |mask, (at, _)| mask | 1 << at);
                names.push(copy_name(name, &state));
                bare.push(token);
                under.push(mask);
                spelled.push(raw.clone());
                bare_ids.push(first);
            }
        }
        if names.len() > usize::from(Token::MAX) {
            return Err(format!(
                "the table has {} letters, more than this check numbers",
                names.len()
            ));
        }
        let ids = names.iter().cloned().zip(0..).collect();
        let pairs = bare
            .iter()
            .map(|first| {
                let beside = |second: &RightToken| {
                    first
                        .rune()
                        .zip(second.rune())
                        .is_some_and(|pair| side_by_side.contains(&pair))
                };
                bare.iter().map(beside).collect()
            })
            .collect();
        Ok(Self {
            names,
            ids,
            bare,
            under,
            spelled,
            bare_ids,
            pairs,
            longest,
            formation: Formation::new(index),
            formed: FastMap::default(),
        })
    }

    fn token(&self, name: &str) -> Result<Token, String> {
        self.ids.get(name).copied().ok_or_else(|| {
            format!("names `{name}`, which is no letter of the derived spec and no boundary")
        })
    }

    fn tokens(&self) -> std::ops::Range<Token> {
        AT_EDGE..self.names.len() as Token
    }

    /// Whether forming ligatures says anything about these tokens side by side.
    fn may_form(&self, stream: &[Token]) -> bool {
        stream
            .iter()
            .any(|token| self.spelled[usize::from(*token)].len() > 1)
            || stream
                .windows(2)
                .any(|pair| self.pairs[usize::from(pair[0])][usize::from(pair[1])])
    }

    /// Whether some text goes on so that these tokens stand in it, its ligatures formed. `stream` starts at a boundary, or at a letter the letter before does not take into a ligature, and is one token longer than a stream asked about before, so only its last tokens are looked at: as many as the longest ligature has letters, and the two its formation reads after them.
    fn stands(&mut self, stream: &[Token]) -> Result<bool, String> {
        if stream[..stream.len() - 1].contains(&AT_EDGE) {
            return Ok(false);
        }
        let stream = &stream[stream.len().saturating_sub(self.longest + 2)..];
        if !self.may_form(stream) {
            return Ok(true);
        }
        let key: Vec<Token> = stream
            .iter()
            .map(|token| self.bare_ids[usize::from(*token)])
            .collect();
        if let Some(known) = self.formed.get(&key) {
            return Ok(*known);
        }
        let stands = self.continuation(stream)?.is_some();
        self.formed.insert(key, stands);
        Ok(stands)
    }

    /// The raw tokens to write after `stream` for it to form as it stands, or `None` where none do. The formation of a ligature reads two raw tokens past it, so two are enough, and what forms before the last of them is settled without them.
    fn continuation(&mut self, stream: &[Token]) -> Result<Option<Vec<RightToken>>, String> {
        let raw = self.raw(stream);
        let ends = stream.last() == Some(&AT_EDGE);
        let wanted: Vec<RightToken> = stream[..stream.len() - usize::from(ends)]
            .iter()
            .map(|token| self.bare[usize::from(*token)])
            .collect();
        let formed = self.formation.form(&raw)?;
        if formed == wanted {
            return Ok(Some(Vec::new()));
        }
        let same = formed
            .iter()
            .zip(&wanted)
            .take_while(|(formed, wanted)| formed == wanted)
            .count();
        let typed: usize = stream[..same]
            .iter()
            .map(|token| self.spelled[usize::from(*token)].len())
            .sum();
        if ends || typed + self.longest + 2 <= raw.len() {
            return Ok(None);
        }
        let tail: Vec<RightToken> = (usize::from(AT_EDGE) + 1..self.names.len())
            .filter(|at| usize::from(self.bare_ids[*at]) == *at && self.spelled[*at].len() == 1)
            .map(|at| self.bare[at])
            .collect();
        let one = tail.iter().map(|token| vec![*token]);
        let two = tail
            .iter()
            .flat_map(|first| tail.iter().map(|second| vec![*first, *second]));
        for more in one.chain(two) {
            let text: Vec<RightToken> = raw.iter().chain(&more).copied().collect();
            if self.formation.form(&text)?.starts_with(&wanted) {
                return Ok(Some(more));
            }
        }
        Ok(None)
    }

    /// The tokens as someone types them.
    fn raw(&self, stream: &[Token]) -> Vec<RightToken> {
        stream
            .iter()
            .filter(|token| **token != AT_EDGE)
            .flat_map(|token| self.spelled[usize::from(*token)].iter().copied())
            .collect()
    }

    /// A token as a message names it.
    fn label(&self, token: Token) -> String {
        match token {
            AT_EDGE..FIRST_LETTER => BOUNDARIES[usize::from(token - AT_EDGE)].2.to_owned(),
            _ => {
                let name = &self.names[usize::from(token)];
                rune_label(name.split('@').next().unwrap_or(name))
            }
        }
    }
}

/// A slot of a rule: the tokens it takes, or none where it takes any.
type Taken = Option<[u64; 4]>;

fn takes(slot: &Taken, token: Token) -> bool {
    slot.is_none_or(|taken| taken[usize::from(token >> 6)] >> (token & 63) & 1 == 1)
}

struct Rule {
    input: (Token, bool),
    left: Option<BTreeSet<Cell>>,
    slots: [Taken; 4],
    outcome: Cell,
}

/// The table as its files have it, each row of a class of tokens taken apart.
struct Table {
    cells: Vec<String>,
    cell_ids: FastMap<String, Cell>,
    /// Each cell's letter, as the token of its bare name.
    cell_letters: Vec<Token>,
    /// The windows that have a row, in order, and each one's outcome.
    keys: Vec<u64>,
    outcomes: Vec<Cell>,
    rules: Vec<Rule>,
    certificates: Vec<Vec<Token>>,
    passed_over: u64,
}

impl Table {
    /// A cell's number, given one if it is new.
    fn cell(&mut self, name: &str, letters: &Letters) -> Result<Cell, String> {
        if let Some(cell) = self.cell_ids.get(name) {
            return Ok(*cell);
        }
        let cell = Cell::try_from(self.cells.len())
            .map_err(|_| "the table has more cells than this check numbers".to_owned())?;
        let letter = letters.token(name.split('.').next().unwrap_or(name))?;
        self.cells.push(name.to_owned());
        self.cell_letters.push(letter);
        self.cell_ids.insert(name.to_owned(), cell);
        Ok(cell)
    }

    /// A table with the boundaries' cells and nothing else.
    fn new(letters: &Letters) -> Result<Self, String> {
        let mut table = Self {
            cells: Vec::new(),
            cell_ids: FastMap::default(),
            cell_letters: Vec::new(),
            keys: Vec::new(),
            outcomes: Vec::new(),
            rules: Vec::new(),
            certificates: Vec::new(),
            passed_over: 0,
        };
        table.cell("#NA", letters)?;
        for (name, _, _) in BOUNDARIES {
            table.cell(name, letters)?;
        }
        Ok(table)
    }

    fn read(directory: &Path, letters: &Letters, faults: &mut Faults) -> Result<Self, String> {
        let mut table = Self::new(letters)?;
        let name = WINDOWS;
        let (line, mut rows_of) = windows(directory)?;
        let head: Value = line
            .strip_prefix("# ams-windows/3\t")
            .and_then(|head| serde_json::from_str(head).ok())
            .ok_or_else(|| format!("{name}: the first line is no `ams-windows/3` head"))?;
        let classes = table
            .read_head(&head, letters, faults)
            .map_err(|error| format!("{name}: the head {error}"))?;
        table.read_settlement(directory, &head, faults)?;
        drop(line);
        let mut rows: Vec<(u64, Cell)> = Vec::new();
        let mut number = 0;
        let mut line = Vec::new();
        while rows_of.next_into(&mut line)? {
            number += 1;
            let at = |error: String| format!("{name}: row {number} {error}");
            let line = std::str::from_utf8(&line)
                .map_err(|error| at(error.to_string()))?
                .trim_end_matches('\n');
            let fields: Vec<&str> = line.split('\t').collect();
            let [input, left, near @ .., outcome] = fields.as_slice() else {
                return Err(at("has too few fields".to_owned()));
            };
            let [first, second, third, fourth] = near else {
                return Err(at("has not seven fields".to_owned()));
            };
            let left = table.cell(left, letters).map_err(at)?;
            let (input, after_zwnj) = letter_of(input, letters).map_err(at)?;
            if after_zwnj != (left == Cell::from(AT_ZWNJ)) {
                return Err(at(
                    "has a letter for after a ZWNJ and no ZWNJ before it, or the other way about"
                        .to_owned(),
                ));
            }
            let outcome = table.cell(outcome, letters).map_err(at)?;
            let [first, second] = [first, second].map(|slot| letters.token(slot));
            let (first, second) = (first.map_err(at)?, second.map_err(at)?);
            let deep = |slot: &str| match classes.get(slot) {
                Some(members) => Ok(members.clone()),
                None => letters.token(slot).map(|token| vec![token]),
            };
            let (third, fourth) = (deep(third).map_err(at)?, deep(fourth).map_err(at)?);
            for third in third {
                for fourth in &fourth {
                    rows.push((key(input, left, [first, second, third, *fourth]), outcome));
                }
            }
        }
        rows.sort_unstable();
        for pair in rows.windows(2) {
            if pair[0].0 == pair[1].0 {
                let (input, left, slots) = unpacked(pair[0].0);
                let window = table.window(letters, input, left, &slots);
                faults.add("windows that have two rows", window);
            }
        }
        (table.keys, table.outcomes) = rows.into_iter().unzip();
        Ok(table)
    }

    /// Reads the head's rules, certificates and counts, and returns its classes of tokens.
    fn read_head(
        &mut self,
        head: &Value,
        letters: &Letters,
        faults: &mut Faults,
    ) -> Result<HashMap<String, Vec<Token>>, String> {
        if head["config"] != EVERY_SET {
            return Err(format!(
                "is of the table {}, not of `every-set`",
                head["config"]
            ));
        }
        let list = |name: &str| {
            head[name]
                .as_array()
                .ok_or_else(|| format!("has no list `{name}`"))
        };
        self.passed_over = head["passed_over"]
            .as_u64()
            .ok_or("has no count `passed_over`")?;
        let texts = |value: &Value, what: &str| -> Result<Vec<String>, String> {
            serde_json::from_value(value.clone())
                .map_err(|_| format!("has a {what} that is no list of names"))
        };
        let mut classes = HashMap::new();
        for class in list("deep_classes")? {
            let members: Result<Vec<Token>, String> = texts(&class[1], "class")?
                .iter()
                .map(|name| letters.token(name))
                .collect();
            classes.insert(class[0].as_str().unwrap_or_default().to_owned(), members?);
        }
        let cited: BTreeSet<&str> = list("cited_provenance")?
            .iter()
            .filter_map(Value::as_str)
            .collect();
        let mut uncited: BTreeSet<String> = BTreeSet::new();
        for (number, rule) in list("rules")?.iter().enumerate() {
            let text = |at: usize| {
                rule[at].as_str().ok_or_else(|| {
                    format!("has rule {} without its input or its outcome", number + 1)
                })
            };
            let left = match &rule[1] {
                Value::Null => None,
                cells => Some(
                    texts(cells, "rule")?
                        .iter()
                        .map(|cell| self.cell(cell, letters))
                        .collect::<Result<_, _>>()?,
                ),
            };
            let mut slots = [None; 4];
            for (slot, named) in slots
                .iter_mut()
                .zip(&rule.as_array().map_or(&[][..], Vec::as_slice)[2..6])
            {
                if !named.is_null() {
                    let mut taken = [0; 4];
                    for name in texts(named, "rule")? {
                        let token = letters.token(&name)?;
                        taken[usize::from(token >> 6)] |= 1 << (token & 63);
                    }
                    *slot = Some(taken);
                }
            }
            let notes = rule[7].as_array().into_iter().flatten();
            for record in notes
                .filter_map(Value::as_str)
                .flat_map(str::split_whitespace)
                .filter(|word| word.contains(".yaml:"))
            {
                if !cited.contains(record) && !uncited.contains(record) {
                    uncited.insert(record.to_owned());
                    faults.add(
                        "records a rule cites and `cited_provenance` does not",
                        format!("`{record}`"),
                    );
                }
            }
            let outcome = self.cell(text(6)?, letters)?;
            self.rules.push(Rule {
                input: letter_of(text(0)?, letters)?,
                left,
                slots,
                outcome,
            });
        }
        let buckets = list("buckets")?.len();
        if buckets != self.rules.len() {
            faults.add(
                "counts that differ",
                format!(
                    "the head has {buckets} `buckets` for {} rules",
                    self.rules.len()
                ),
            );
        }
        for certificate in list("certificates")? {
            let tokens: Result<Vec<Token>, String> = texts(certificate, "certificate")?
                .iter()
                .map(|name| letters.token(name))
                .collect();
            self.certificates.push(tokens?);
        }
        Ok(classes)
    }

    /// Holds the settlement table to the head's rules, line by line.
    fn read_settlement(
        &self,
        directory: &Path,
        head: &Value,
        faults: &mut Faults,
    ) -> Result<(), String> {
        let name = "settlement-every-set.tsv";
        let lines: Result<Vec<String>, _> = open(directory, name)?.lines().skip(2).collect();
        let lines = lines.map_err(|error| format!("{name}: {error}"))?;
        let rules = head["rules"].as_array().map_or(&[][..], Vec::as_slice);
        if lines.len() != rules.len() {
            faults.add(
                "counts that differ",
                format!(
                    "{name} has {} rules and the head of the windows {}",
                    lines.len(),
                    rules.len()
                ),
            );
            return Ok(());
        }
        for (number, (line, rule)) in lines.iter().zip(rules).enumerate() {
            let wanted: Vec<String> = (0..7)
                .map(|at| match &rule[at] {
                    Value::Array(names) => names
                        .iter()
                        .filter_map(Value::as_str)
                        .collect::<Vec<_>>()
                        .join(" "),
                    Value::String(name) => name.clone(),
                    _ => "-".to_owned(),
                })
                .collect();
            if !line
                .split('\t')
                .take(7)
                .eq(wanted.iter().map(String::as_str))
            {
                faults.add(
                    "rules that differ between the settlement table and the head of the windows",
                    format!("rule {}", number + 1),
                );
            }
        }
        Ok(())
    }

    /// A window as a message names it.
    fn window(&self, letters: &Letters, input: Token, left: Cell, slots: &[Token]) -> String {
        let before = match left {
            0..=4 => letters.label(left as Token),
            _ => format!("`{}`", self.cells[usize::from(left)]),
        };
        let before = if left == Cell::from(AT_EDGE) {
            "the start of the text".to_owned()
        } else {
            before
        };
        let after: Vec<String> = slots
            .iter()
            .filter(|slot| **slot != NA)
            .map(|slot| letters.label(*slot))
            .collect();
        format!(
            "{} after {before} and before {}",
            letters.label(input),
            after.join(", ")
        )
    }

    /// The rows from `low` to `high` whose slot `at` holds `token`, given that all their slots before it are the same.
    fn narrowed(&self, (low, high): (usize, usize), at: u32, token: Token) -> (usize, usize) {
        let slot = |key: &u64| (key >> (8 * (SLOTS - 1 - at))) as Token;
        let rows = &self.keys[low..high];
        (
            low + rows.partition_point(|key| slot(key) < token),
            low + rows.partition_point(|key| slot(key) <= token),
        )
    }

    fn rows_of(&self, input: Token, left: Cell) -> (usize, usize) {
        let first = key(input, left, [0; 4]);
        let last = key(input, left, [Token::MAX; 4]);
        (
            self.keys.partition_point(|key| *key < first),
            self.keys.partition_point(|key| *key <= last),
        )
    }
}

/// A row's or a rule's letter, and whether it is the letter's form after a ZWNJ.
fn letter_of(name: &str, letters: &Letters) -> Result<(Token, bool), String> {
    let (letter, after_zwnj) = match name.strip_suffix(".noentry") {
        Some(letter) => (letter, true),
        None => (name, false),
    };
    Ok((letters.token(letter)?, after_zwnj))
}

/// The rows of the windows, a line at a time.
enum Rows {
    Plain(BufReader<File>),
    Packed(Box<KeyedMerge<'static>>),
}

impl Rows {
    /// Puts the next row in `line`, or returns false after the last.
    fn next_into(&mut self, line: &mut Vec<u8>) -> Result<bool, String> {
        line.clear();
        match self {
            Self::Plain(rows) => rows
                .read_until(b'\n', line)
                .map(|read| read > 0)
                .map_err(|error| format!("{WINDOWS}: {error}")),
            Self::Packed(rows) => rows.next_into(line),
        }
    }
}

/// The head line and the rows of the windows: `windows-every-set.tsv` where the kernel wrote it whole, and otherwise the head file, base and segments a build keeps ([`crate::windows_parts`]).
fn windows(directory: &Path) -> Result<(String, Rows), String> {
    if directory.join(WINDOWS).exists() {
        let mut rows = open(directory, WINDOWS)?;
        let mut lines = [String::new(), String::new()];
        for line in &mut lines {
            rows.read_line(line)
                .map_err(|error| format!("{WINDOWS}: {error}"))?;
        }
        let [head, _] = lines;
        return Ok((head, Rows::Plain(rows)));
    }
    let said = |error: windows_parts::Error| format!("{}: {error}", directory.display());
    let (head, line) = windows_parts::read_head_line(directory, EVERY_SET).map_err(said)?;
    let opened = windows_parts::open_parts(directory, &head, true).map_err(said)?;
    let mut parts: Vec<(Box<dyn BufRead>, u64)> = Vec::new();
    for (number, (handle, part)) in opened.handles.into_iter().zip(head.parts()).enumerate() {
        let mut rows = BufReader::new(GzReader::new(handle));
        windows_parts::strip_header(&mut rows, &head, number, &part.name).map_err(said)?;
        parts.push((Box::new(rows), part.rows));
    }
    let base = parts.remove(0);
    let line = String::from_utf8(line).map_err(|error| format!("{WINDOWS}: {error}"))?;
    let rows = KeyedMerge::new(WINDOWS, base, parts)?;
    Ok((line, Rows::Packed(Box::new(rows))))
}

fn open(directory: &Path, name: &str) -> Result<BufReader<File>, String> {
    let path = directory.join(name);
    File::open(&path)
        .map(BufReader::new)
        .map_err(|error| format!("{}: {error}", path.display()))
}

/// A window a text reaches and no row answers: the letter, the cell before it, the slots up to the first that no row has, and the combinations.
type Missing = BTreeMap<Place, Combinations>;

type Place = (Token, Cell, Vec<Token>);

/// A text for each window that is missing, its ligatures formed.
type Texts = BTreeMap<Place, Vec<Token>>;

/// The search for the windows a text reaches.
struct Search<'t, 'i> {
    table: &'t Table,
    letters: &'t mut Letters<'i>,
    /// The combinations each row is reached under.
    reached: Vec<Combinations>,
    /// Rows still to go on from, with the combinations that are new to them, the first reached first, so that a text is about as short as it can be.
    waiting: VecDeque<(usize, Combinations)>,
    /// The combinations a step has been taken for, by all that decides where it leads: the letter and the cell before it, the slots known, and the letters before them where those can form a ligature with what follows. Many rows lead to one step.
    taken: FastMap<(u64, [Token; 2]), Combinations>,
    missing: Missing,
    /// The row each row was first reached from, kept where a text is wanted, and the texts of the missing windows.
    from: Option<Vec<Option<usize>>>,
    texts: Texts,
}

impl<'t, 'i> Search<'t, 'i> {
    /// Runs the search for the combinations in `under`.
    fn run(
        table: &'t Table,
        letters: &'t mut Letters<'i>,
        under: Combinations,
        with_texts: bool,
    ) -> Result<Self, String> {
        let mut search = Self {
            table,
            letters,
            reached: vec![0; table.keys.len()],
            waiting: VecDeque::new(),
            taken: FastMap::default(),
            missing: Missing::new(),
            from: with_texts.then(|| vec![None; table.keys.len()]),
            texts: Texts::new(),
        };
        for boundary in AT_EDGE..FIRST_LETTER {
            for input in FIRST_LETTER..search.letters.names.len() as Token {
                let under = under & search.letters.under[usize::from(input)];
                search.step(
                    None,
                    (input, Cell::from(boundary)),
                    [NA; 3],
                    &[input],
                    under,
                )?;
            }
        }
        while let Some((row, under)) = search.waiting.pop_front() {
            let (input, left, [next, second, third, fourth]) = unpacked(table.keys[row]);
            if next < FIRST_LETTER {
                continue;
            }
            let before = table.cell_letters[usize::from(left)];
            let stream = [before, input, next];
            let stream = if before < FIRST_LETTER {
                &stream[1..]
            } else {
                &stream[..]
            };
            let outcome = table.outcomes[row];
            let forming = if search.letters.may_form(stream) {
                [before, input]
            } else {
                [NA; 2]
            };
            let step = (key(next, outcome, [second, third, fourth, NA]), forming);
            let taken = search.taken.entry(step).or_default();
            let new = under & !*taken;
            *taken |= under;
            if new == 0 {
                continue;
            }
            let stream = stream.to_vec();
            search.step(
                Some(row),
                (next, outcome),
                [second, third, fourth],
                &stream,
                new,
            )?;
        }
        Ok(search)
    }

    /// Reaches the rows of the windows of `input` after `left` whose slots are the `known` ones, where one is known, and that a text can hold. `stream` ends in the letter.
    fn step(
        &mut self,
        from: Option<usize>,
        (input, left): (Token, Cell),
        known: [Token; 3],
        stream: &[Token],
        under: Combinations,
    ) -> Result<(), String> {
        if under == 0 {
            return Ok(());
        }
        let rows = self.table.rows_of(input, left);
        let mut stream = stream.to_vec();
        let window = Window {
            from,
            input,
            left,
            known,
            before: stream.len(),
        };
        self.slot(&window, rows, 0, &mut stream, under)
    }

    fn slot(
        &mut self,
        window: &Window,
        rows: (usize, usize),
        at: u32,
        stream: &mut Vec<Token>,
        under: Combinations,
    ) -> Result<(), String> {
        let (low, high) = rows;
        if at == SLOTS || (low < high && self.table.narrowed(rows, at, NA).1 > low) {
            let new = under & !self.reached[low];
            if new != 0 {
                if self.reached[low] == 0
                    && let Some(from) = &mut self.from
                {
                    from[low] = window.from;
                }
                self.reached[low] |= new;
                self.waiting.push_back((low, new));
            }
            return Ok(());
        }
        let known = window.known.get(at as usize).copied().unwrap_or(NA);
        let options = if known == NA {
            self.letters.tokens()
        } else {
            known..known + 1
        };
        for token in options {
            let under = under & self.letters.under[usize::from(token)];
            if under == 0 {
                continue;
            }
            stream.push(token);
            if self.letters.stands(stream)? {
                let rows = self.table.narrowed(rows, at, token);
                if rows.0 < rows.1 {
                    self.slot(window, rows, at + 1, stream, under)?;
                } else {
                    self.miss(window, stream, under);
                }
            }
            stream.pop();
        }
        Ok(())
    }

    fn miss(&mut self, window: &Window, stream: &[Token], under: Combinations) {
        let place = (window.input, window.left, stream[window.before..].to_vec());
        if let Some(from) = &self.from
            && !self.texts.contains_key(&place)
        {
            let mut text = stream[window.before - 1..].to_vec();
            let mut row = window.from;
            let mut left = window.left;
            while let Some(at) = row {
                let (input, before, _) = unpacked(self.table.keys[at]);
                text.insert(0, input);
                left = before;
                row = from[at];
            }
            text.insert(0, left as Token);
            self.texts.insert(place.clone(), text);
        }
        *self.missing.entry(place).or_default() |= under;
    }
}

/// The window a step looks up: where it comes from, its letter, the cell before it, the slots the row before it read, and how many tokens of the stream come before its slots.
struct Window {
    from: Option<usize>,
    input: Token,
    left: Cell,
    known: [Token; 3],
    before: usize,
}

/// What a table that passes holds.
#[derive(Debug)]
pub struct Passed {
    rows: usize,
    unreached: usize,
    rules: usize,
    passed_over: u64,
}

impl fmt::Display for Passed {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            out,
            "the table answers every window a text reaches: {} windows, {} rules, each with its certificate; {} windows no text reaches have a row, and the kernel passed over {}",
            self.rows, self.rules, self.unreached, self.passed_over
        )
    }
}

/// Every fault found, by its kind.
#[derive(Debug, Default)]
pub struct Faults(BTreeMap<&'static str, (usize, Vec<String>)>);

impl Faults {
    fn add(&mut self, kind: &'static str, fault: String) {
        let (count, shown) = self.0.entry(kind).or_default();
        *count += 1;
        if shown.len() < SHOWN {
            shown.push(fault);
        }
    }
}

impl fmt::Display for Faults {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            out,
            "the table for every combination of the sets is not whole:"
        )?;
        for (kind, (count, shown)) in &self.0 {
            write!(out, "\n  {kind} ({count}):")?;
            for fault in shown {
                write!(out, "\n    {fault}")?;
            }
        }
        Ok(())
    }
}

/// Checks the table `every-set` in `directory`, built for the spec `index` was read from, whose sets are `sets`. A file that is missing or malformed is one fault.
pub fn check(index: &SpecIndex, sets: &[String], directory: &Path) -> Result<Passed, String> {
    let mut faults = Faults::default();
    let mut letters = Letters::new(index, sets)?;
    let table = Table::read(directory, &letters, &mut faults)?;
    let combinations = subsets(sets);
    let every = letters.under[usize::from(AT_EDGE)];
    let Search {
        reached, missing, ..
    } = Search::run(&table, &mut letters, every, false)?;
    report_missing(
        index,
        &table,
        &mut letters,
        &combinations,
        missing,
        &mut faults,
    )?;
    check_rules(&table, &mut letters, &combinations, &reached, &mut faults)?;
    check_certificates(index, &table, &letters, &combinations, &mut faults)?;
    check_joins(directory, &table, &reached, &mut faults)?;
    if !faults.0.is_empty() {
        return Err(faults.to_string());
    }
    let unreached = reached.iter().filter(|under| **under == 0).count();
    Ok(Passed {
        rows: reached.len() - unreached,
        unreached,
        rules: table.rules.len(),
        passed_over: table.passed_over,
    })
}

/// Names the sets of the first combination in `under`.
fn sets_on(combinations: &[Sets], under: Combinations) -> String {
    let on: Vec<&String> = combinations[under.trailing_zeros() as usize]
        .iter()
        .collect();
    if on.is_empty() {
        "no set on".to_owned()
    } else {
        format!("{} on", listed(&on))
    }
}

/// Reports the windows without a row, the first few of them each with a text that holds it.
fn report_missing(
    index: &SpecIndex,
    table: &Table,
    letters: &mut Letters,
    combinations: &[Sets],
    missing: Missing,
    faults: &mut Faults,
) -> Result<(), String> {
    let mut texts: HashMap<u32, Texts> = HashMap::new();
    for (number, (place, under)) in missing.into_iter().enumerate() {
        let mut fault = String::new();
        if number < SHOWN {
            let at = under.trailing_zeros();
            let texts = match texts.entry(at) {
                Entry::Occupied(texts) => texts.into_mut(),
                Entry::Vacant(place) => {
                    place.insert(Search::run(table, letters, 1 << at, true)?.texts)
                }
            };
            let (input, left, slots) = &place;
            let window = table.window(letters, *input, *left, slots);
            fault = format!("{window}, with {}", sets_on(combinations, under));
            if let Some(text) = texts.get(&place) {
                let position = text.len() - slots.len() - 1;
                let more = letters
                    .continuation(&text[position.saturating_sub(1)..])?
                    .unwrap_or_default();
                let mut raw = letters.raw(text);
                raw.extend(more);
                fault.push_str(&format!(", in {}", spelled(index, &raw)));
                let on = features(index, &combinations[at as usize]);
                let mut walk = Walk::new(index, on, EngineModes::default());
                let mut formed = Vec::new();
                walk.walk_text(&raw, &mut formed)?;
                let before = position - usize::from(text[0] == AT_EDGE);
                let settled = before
                    .checked_sub(1)
                    .and_then(|at| walk.stream()[at])
                    .map(|id| cell_label(index, &walk.settled(id).cell));
                if let Some(settled) = settled
                    && settled != table.cells[usize::from(*left)]
                {
                    fault.push_str(&format!(
                        ", where the rune files settle the letter before as `{settled}`"
                    ));
                }
            }
        }
        faults.add("windows a text holds and no row answers", fault);
    }
    Ok(())
}

/// Raw tokens as a message writes them.
fn spelled(index: &SpecIndex, raw: &[RightToken]) -> String {
    let tokens: String = raw
        .iter()
        .map(|token| match token.rune() {
            Some(rune) => rune_label(index.resolve(rune)),
            None if *token == SPACE => "␣".to_owned(),
            None if *token == ZWNJ => "<ZWNJ>".to_owned(),
            None => "<namer dot>".to_owned(),
        })
        .collect();
    format!("`{tokens}`")
}

fn features(index: &SpecIndex, on: &Sets) -> Vec<Sym> {
    on.iter().filter_map(|set| index.sym_of(set)).collect()
}

/// Checks that the rules answer each row a text reaches as the row does.
fn check_rules<'t>(
    table: &'t Table,
    letters: &mut Letters,
    combinations: &[Sets],
    reached: &[Combinations],
    faults: &mut Faults,
) -> Result<(), String> {
    // The rows of one letter after one cell are together, and among them those with one first slot, so the rules are narrowed by each of these as it moves.
    let mut place = None;
    let mut at_place: Vec<(usize, &Rule)> = Vec::new();
    let mut at_next: Vec<(usize, &Rule)> = Vec::new();
    let mut near: Vec<(usize, &Rule)> = Vec::new();
    for (row, under) in reached.iter().enumerate().filter(|(_, under)| **under != 0) {
        let (input, left, slots) = unpacked(table.keys[row]);
        let was = place.replace((input, left, slots[0], slots[1]));
        if was.is_none_or(|was| (was.0, was.1) != (input, left)) {
            let after_zwnj = left == Cell::from(AT_ZWNJ);
            at_place = table
                .rules
                .iter()
                .enumerate()
                .filter(|(_, rule)| rule.input == (input, after_zwnj))
                .filter(|(_, rule)| rule.left.as_ref().is_none_or(|cells| cells.contains(&left)))
                .collect();
        }
        let narrowed = |rules: &[(usize, &'t Rule)], at: usize| -> Vec<(usize, &'t Rule)> {
            let holds = |rule: &Rule| slots[at] == NA || takes(&rule.slots[at], slots[at]);
            rules
                .iter()
                .copied()
                .filter(|(_, rule)| holds(rule))
                .collect()
        };
        if was.is_none_or(|was| (was.0, was.1, was.2) != (input, left, slots[0])) {
            at_next = narrowed(&at_place, 0);
        }
        if was != place {
            near = narrowed(&at_next, 1);
        }
        let window = |letters: &Letters| {
            format!(
                "{}, with {}",
                table.window(letters, input, left, &slots),
                sets_on(combinations, *under)
            )
        };
        let read = slots.iter().take_while(|slot| **slot != NA).count();
        let mut answered = false;
        let mut earlier: Vec<&Rule> = Vec::new();
        for (number, rule) in &near {
            if !slots[..read]
                .iter()
                .zip(&rule.slots)
                .all(|(slot, taken)| takes(taken, *slot))
            {
                continue;
            }
            let sure = rule.slots[read..].iter().all(Option::is_none);
            let wrong = rule.outcome != table.outcomes[row];
            if wrong
                && some_text(
                    letters,
                    table,
                    (input, left),
                    &slots[..read],
                    (rule, &earlier),
                    *under,
                )?
            {
                faults.add(
                    "windows a rule answers otherwise than their row",
                    format!(
                        "{}: rule {} gives `{}`, and the row `{}`",
                        window(letters),
                        number + 1,
                        table.cells[usize::from(rule.outcome)],
                        table.cells[usize::from(table.outcomes[row])]
                    ),
                );
                answered = true;
                break;
            }
            if sure {
                answered = true;
                break;
            }
            earlier.push(rule);
        }
        if !answered {
            faults.add("windows no rule answers", window(letters));
        }
    }
    Ok(())
}

/// Whether some text holds a window with these slots in which `rule` takes the slots after them and none of the `earlier` rules does.
fn some_text(
    letters: &mut Letters,
    table: &Table,
    (input, left): (Token, Cell),
    slots: &[Token],
    (rule, earlier): (&Rule, &[&Rule]),
    under: Combinations,
) -> Result<bool, String> {
    let read = std::iter::once(rule)
        .chain(earlier.iter().copied())
        .filter_map(|rule| rule.slots.iter().rposition(Option::is_some))
        .max()
        .map_or(0, |last| last + 1);
    let mut stream = vec![table.cell_letters[usize::from(left)], input];
    if stream[0] < FIRST_LETTER {
        stream.remove(0);
    }
    let before = stream.len();
    stream.extend(slots);
    let mut open = vec![(stream, under)];
    while let Some((stream, under)) = open.pop() {
        let at = stream.len() - before;
        if at >= read {
            let takes_all = |rule: &&Rule| {
                let mut slots = rule.slots.iter().zip(&stream[before..]);
                slots.all(|(taken, token)| takes(taken, *token))
            };
            if !earlier.iter().any(takes_all) {
                return Ok(true);
            }
            continue;
        }
        for token in letters.tokens() {
            let under = under & letters.under[usize::from(token)];
            if under == 0 || !takes(&rule.slots[at], token) {
                continue;
            }
            let mut stream = stream.clone();
            stream.push(token);
            if letters.stands(&stream)? {
                open.push((stream, under));
            }
        }
    }
    Ok(false)
}

/// Checks each rule's certificate.
fn check_certificates(
    index: &SpecIndex,
    table: &Table,
    letters: &Letters,
    combinations: &[Sets],
    faults: &mut Faults,
) -> Result<(), String> {
    if table.certificates.len() != table.rules.len() {
        faults.add(
            "counts that differ",
            format!(
                "there are {} certificates for {} rules",
                table.certificates.len(),
                table.rules.len()
            ),
        );
        return Ok(());
    }
    let mut by_input: HashMap<(Token, bool), Vec<usize>> = HashMap::new();
    for (number, rule) in table.rules.iter().enumerate() {
        by_input.entry(rule.input).or_default().push(number);
    }
    let mut walks: HashMap<u32, Walk> = HashMap::new();
    let kind = "certificates that show nothing";
    for (number, certificate) in table.certificates.iter().enumerate() {
        let raw = letters.raw(certificate);
        let named =
            |problem: String| format!("rule {}, {}: {problem}", number + 1, spelled(index, &raw));
        let under = certificate
            .iter()
            .fold(letters.under[usize::from(AT_EDGE)], |under, token| {
                under & letters.under[usize::from(*token)]
            });
        if under == 0 {
            faults.add(kind, named("its letters disagree on a set".to_owned()));
            continue;
        }
        let at = under.trailing_zeros();
        let walk = walks.entry(at).or_insert_with(|| {
            Walk::new(
                index,
                features(index, &combinations[at as usize]),
                EngineModes::default(),
            )
        });
        let mut formed = Vec::new();
        walk.walk_text(&raw, &mut formed)?;
        if !formed.iter().copied().eq(certificate
            .iter()
            .map(|token| letters.bare[usize::from(*token)]))
        {
            faults.add(kind, named("its letters form other ligatures".to_owned()));
            continue;
        }
        let mut left = Cell::from(AT_EDGE);
        let mut fired = false;
        for (position, input) in certificate.iter().enumerate() {
            if *input < FIRST_LETTER {
                left = Cell::from(*input);
                continue;
            }
            let slot = |at: usize| {
                certificate
                    .get(position + 1 + at)
                    .copied()
                    .unwrap_or(AT_EDGE)
            };
            let answer = by_input
                .get(&(*input, left == Cell::from(AT_ZWNJ)))
                .into_iter()
                .flatten()
                .find(|rule| {
                    let rule = &table.rules[**rule];
                    rule.left.as_ref().is_none_or(|cells| cells.contains(&left))
                        && rule
                            .slots
                            .iter()
                            .enumerate()
                            .all(|(at, taken)| takes(taken, slot(at)))
                });
            let wanted =
                walk.stream()[position].map(|id| cell_label(index, &walk.settled(id).cell));
            let found = answer.map(|rule| &table.cells[usize::from(table.rules[*rule].outcome)]);
            if found != wanted.as_ref() {
                let cell = |cell: Option<&String>| {
                    cell.map_or("nothing".to_owned(), |cell| format!("`{cell}`"))
                };
                faults.add(
                    "certificates the rules settle otherwise than the rune files",
                    named(format!(
                        "with {}, letter {} is {} by the rules and {} by the rune files",
                        sets_on(combinations, under),
                        position + 1,
                        cell(found),
                        cell(wanted.as_ref())
                    )),
                );
                fired = true;
                break;
            }
            fired |= answer == Some(&number);
            left = table.rules[*answer.expect("a cell was found")].outcome;
        }
        if !fired {
            faults.add(
                kind,
                named("the rule answers none of its letters".to_owned()),
            );
        }
    }
    Ok(())
}

/// Checks that each two cells a text sets side by side have a line in the join table.
fn check_joins(
    directory: &Path,
    table: &Table,
    reached: &[Combinations],
    faults: &mut Faults,
) -> Result<(), String> {
    let name = "joins-every-set.tsv";
    let mut held = BTreeSet::new();
    for line in open(directory, name)?.lines().skip(2) {
        let line = line.map_err(|error| format!("{name}: {error}"))?;
        let mut cells = line
            .split('\t')
            .map(|cell| table.cell_ids.get(cell).copied());
        if let (Some(Some(left)), Some(Some(right))) = (cells.next(), cells.next()) {
            held.insert((left, right));
        }
    }
    let mut wanted = BTreeSet::new();
    for (row, _) in reached.iter().enumerate().filter(|(_, under)| **under != 0) {
        let (_, left, _) = unpacked(table.keys[row]);
        if left >= Cell::from(FIRST_LETTER) {
            wanted.insert((left, table.outcomes[row]));
        }
    }
    for (left, right) in wanted.difference(&held) {
        let [left, right] = [left, right].map(|cell| &table.cells[usize::from(*cell)]);
        faults.add("joins without a line", format!("`{left}` before `{right}`"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A table the kernel wrote for ·Tea, ·Oy and ·Tea+Oy, whose texts the tests take rows, rules and certificates out of.
    struct Files {
        windows: String,
        settlement: String,
        joins: String,
    }

    impl Files {
        fn new() -> Self {
            Self {
                windows: include_str!("../tests/fixtures/check-sets/table/windows-every-set.tsv")
                    .to_owned(),
                settlement: include_str!(
                    "../tests/fixtures/check-sets/table/settlement-every-set.tsv"
                )
                .to_owned(),
                joins: include_str!("../tests/fixtures/check-sets/table/joins-every-set.tsv")
                    .to_owned(),
            }
        }

        fn check(&self, test: &str) -> Result<Passed, String> {
            let index = original();
            let directory =
                std::env::temp_dir().join(format!("ams-set-table-{test}-{}", std::process::id()));
            std::fs::create_dir_all(&directory).expect("a directory for the files");
            for (name, text) in [
                ("windows", &self.windows),
                ("settlement", &self.settlement),
                ("joins", &self.joins),
            ] {
                std::fs::write(directory.join(format!("{name}-every-set.tsv")), text)
                    .expect("a file is written");
            }
            let answer = check(&index, &["ss03".to_owned(), "ss05".to_owned()], &directory);
            std::fs::remove_dir_all(&directory).expect("the directory is removed");
            answer
        }

        /// The one fault's text, or what the check answers for a table it takes.
        fn said(&self, test: &str) -> String {
            match self.check(test) {
                Ok(passed) => passed.to_string(),
                Err(fault) => fault,
            }
        }

        fn head(&self) -> Value {
            let line = self.windows.lines().next().expect("a head");
            serde_json::from_str(line.split_once('\t').expect("a marker").1).expect("JSON")
        }

        fn with_head(&mut self, change: impl FnOnce(&mut Value)) {
            let mut head = self.head();
            change(&mut head);
            let rest = self.windows.split_once('\n').expect("rows").1;
            self.windows = format!("# ams-windows/3\t{head}\n{rest}");
        }

        /// Puts `lines` where the line `line` stands.
        fn replace(&mut self, line: &str, lines: &str) {
            let line = format!("\n{line}\n");
            assert_eq!(self.windows.matches(&line).count(), 1, "{line}");
            self.windows = self.windows.replace(&line, &format!("\n{lines}"));
        }

        /// Takes out a rule from every place that holds it.
        fn without_rule(&mut self, rule: usize) {
            self.with_head(|head| {
                for list in ["rules", "certificates", "buckets"] {
                    head[list].as_array_mut().expect("a list").remove(rule);
                }
            });
            self.settlement = without_line(&self.settlement, rule + 2);
        }

        /// Puts a rule first, with its line, and the certificate of the rule it goes before.
        fn with_first_rule(&mut self, rule: Value) {
            let line: Vec<String> = (0..7)
                .map(|at| match &rule[at] {
                    Value::Array(names) => names
                        .iter()
                        .map(|name| name.as_str().expect("a name"))
                        .collect::<Vec<_>>()
                        .join(" "),
                    Value::String(name) => name.clone(),
                    _ => "-".to_owned(),
                })
                .collect();
            let mut lines: Vec<&str> = self.settlement.lines().collect();
            let line = format!("{}\t-\t", line.join("\t"));
            lines.insert(2, &line);
            self.settlement = lines.join("\n") + "\n";
            self.with_head(|head| {
                head["rules"].as_array_mut().expect("rules").insert(0, rule);
                let certificates = head["certificates"].as_array_mut().expect("certificates");
                certificates.insert(0, certificates[0].clone());
                head["buckets"]
                    .as_array_mut()
                    .expect("buckets")
                    .insert(0, 2.into());
            });
        }
    }

    fn original() -> SpecIndex {
        let text = include_str!("../tests/fixtures/check-sets/table/original.json");
        SpecIndex::new(ams_kernel::parse::parse_spec(text).expect("the fixture is a spec"))
    }

    fn without_line(text: &str, at: usize) -> String {
        text.lines()
            .enumerate()
            .filter(|(number, _)| *number != at)
            .map(|(_, line)| format!("{line}\n"))
            .collect()
    }

    #[test]
    fn a_whole_table_passes_with_no_row_for_what_no_text_holds() {
        let files = Files::new();
        assert_eq!(
            files.said("whole"),
            "the table answers every window a text reaches: 1496 windows, 36 rules, each with its certificate; 0 windows no text reaches have a row, and the kernel passed over 0"
        );
        assert!(!files.windows.contains("\nqsTea@ss03\t#EDGE\tqsTea\t"));
        assert!(!files.windows.contains("\nqsTea\t#EDGE\tqsOy\t"));
    }

    #[test]
    fn each_row_taken_out_is_missed() {
        let files = Files::new();
        let rows = files.windows.lines().count();
        for row in (2..rows).step_by(7) {
            let mut files = Files::new();
            files.windows = without_line(&files.windows, row);
            let said = files.said("row");
            assert!(
                said.contains("\n  windows a text holds and no row answers ("),
                "{row}: {said}"
            );
        }
    }

    #[test]
    fn a_missing_row_is_named_with_the_sets_and_a_text() {
        let mut files = Files::new();
        files.replace(
            "qsTea@ss03\tqsOy.sole.ex-y0\tqsTea@ss03\tqsTea_qsOy\t#NA\t#NA\tqsTea.full.en-y0",
            "",
        );
        assert_eq!(
            files.said("named"),
            "the table for every combination of the sets is not whole:\n  windows a text holds and no row answers (1):\n    ·Tea after `qsOy.sole.ex-y0` and before ·Tea, ·Tea+Oy, with ss03 on, in `·Oy·Tea·Tea·Tea·Oy`"
        );
    }

    #[test]
    fn a_row_no_text_reaches_is_counted_and_no_fault() {
        let mut files = Files::new();
        files
            .windows
            .push_str("qsTea@ss03\t#EDGE\tqsTea\t#EDGE\t#NA\t#NA\tqsTea.full\n");
        let passed = files.check("mixed").expect("the row answers nothing");
        assert_eq!((passed.rows, passed.unreached), (1496, 1));
    }

    #[test]
    fn a_row_answers_for_what_the_row_before_it_read() {
        let mut files = Files::new();
        let tea = "qsTea@ss03\tqsOy.sole.ex-y0\tqsTea@ss03\t";
        files.replace(
            "qsOy\t#EDGE\tqsTea@ss03\tqsTea@ss03\t#NA\t#NA\tqsOy.sole.ex-y0",
            "qsOy\t#EDGE\tqsTea@ss03\tqsTea@ss03\t#NA\t#NA\tqsOy.other\n",
        );
        let rows: String = files
            .windows
            .lines()
            .filter(|line| line.starts_with(tea))
            .map(|line| line.replace("qsOy.sole.ex-y0", "qsOy.other") + "\n")
            .collect();
        assert_eq!(rows.lines().count(), 6);
        files.windows.push_str(&rows);
        let said = files.said("other-left");
        assert!(said.contains("gives `qsOy.sole.ex-y0`, and the row `qsOy.other`"));
        assert!(!said.contains("no row answers"), "{said}");
    }

    #[test]
    fn a_letter_after_a_zwnj_has_its_own_form() {
        let mut files = Files::new();
        let row = "qsTea@ss03.noentry\tuni200C\t#EDGE\t#NA\t#NA\t#NA\tqsTea.full.locked";
        files.replace(row, &format!("{}\n", row.replace(".noentry", "")));
        assert!(files.said("noentry").contains(
            "has a letter for after a ZWNJ and no ZWNJ before it, or the other way about"
        ));
    }

    /// ·Day+Utter forms before ·At only where ·May comes after it. What [`Letters::stands`] answers, asked token by token, is held to every text of six letters and spaces.
    #[test]
    fn tokens_stand_where_some_text_forms_so() {
        let index = SpecIndex::new(
            ams_kernel::parse::parse_spec(include_str!(
                "../tests/fixtures/check-sets/forming.json"
            ))
            .expect("the fixture is a spec"),
        );
        let mut letters = Letters::new(&index, &[]).expect("the letters are few");
        let tokens: Vec<Token> = letters
            .tokens()
            .filter(|token| *token <= AT_EDGE + 1 || *token >= FIRST_LETTER)
            .filter(|token| letters.bare_ids[usize::from(*token)] == *token)
            .collect();
        let raw: Vec<Token> = tokens
            .iter()
            .copied()
            .filter(|token| *token != AT_EDGE && letters.spelled[usize::from(*token)].len() == 1)
            .collect();
        let mut held: BTreeSet<Vec<Token>> = BTreeSet::new();
        let mut texts: Vec<Vec<Token>> = vec![Vec::new()];
        for _ in 0..6 {
            texts = texts
                .iter()
                .flat_map(|text| raw.iter().map(|token| [&text[..], &[*token]].concat()))
                .collect();
            for text in &texts {
                let text = letters.raw(text);
                let formed = letters.formation.form(&text).expect("the guard answers");
                let mut stream: Vec<Token> = formed
                    .iter()
                    .map(|token| {
                        let at = tokens
                            .iter()
                            .find(|at| letters.bare[usize::from(**at)] == *token);
                        *at.expect("a token of the spec")
                    })
                    .collect();
                stream.push(AT_EDGE);
                held.extend((1..=stream.len()).map(|end| stream[..end].to_vec()));
            }
        }
        let mut open: Vec<Vec<Token>> = vec![Vec::new()];
        let mut asked = [0, 0];
        while let Some(stream) = open.pop() {
            for token in &tokens {
                let stream = [&stream[..], &[*token]].concat();
                if stream[0] == AT_EDGE || letters.raw(&stream).len() > 4 {
                    continue;
                }
                let stands = letters.stands(&stream).expect("the guard answers");
                assert_eq!(stands, held.contains(&stream), "{stream:?}");
                asked[usize::from(stands)] += 1;
                if stands {
                    open.push(stream);
                }
            }
        }
        assert!(asked[0] > 100 && asked[1] > 100, "{asked:?}");
    }

    /// Every letter reads the one after it and nothing more, and ·Utter has one cell after ·Day and ·May. After ·Day it stands before ·At only where ·May does not follow, since ·Day+Utter forms there, and after ·May before ·At and anything.
    #[test]
    fn a_step_two_rows_share_is_taken_for_what_each_lets_follow() {
        let text = include_str!("../tests/fixtures/check-sets/forming.json");
        let index =
            SpecIndex::new(ams_kernel::parse::parse_spec(text).expect("the fixture is a spec"));
        let mut letters = Letters::new(&index, &[]).expect("the letters are few");
        let mut table = Table::new(&letters).expect("the boundaries have cells");
        let bare: Vec<Token> = letters
            .tokens()
            .filter(|token| letters.bare_ids[usize::from(*token)] == *token)
            .collect();
        let named = |name: &str| letters.token(name).expect("a letter");
        let [at, day, may, utter] = ["qsAt", "qsDay", "qsMay", "qsUtter"].map(named);
        let mut cells: BTreeMap<Token, Cell> = BTreeMap::new();
        for token in bare.iter().filter(|token| **token >= FIRST_LETTER) {
            let name = format!("{}.cell", letters.names[usize::from(*token)]);
            cells.insert(*token, table.cell(&name, &letters).expect("a cell"));
        }
        let joined = table.cell("qsUtter.joined", &letters).expect("a cell");
        let lefts: Vec<Cell> = (1..table.cells.len() as Cell).collect();
        let mut rows = Vec::new();
        for (input, cell) in &cells {
            for left in &lefts {
                for next in &bare {
                    let after = [cells[&day], cells[&may]].contains(left);
                    let outcome = if *input == utter && after {
                        joined
                    } else {
                        *cell
                    };
                    rows.push((key(*input, *left, [*next, NA, NA, NA]), outcome));
                }
            }
        }
        let gone = key(at, joined, [may, NA, NA, NA]);
        rows.retain(|(row, _)| *row != gone);
        rows.sort_unstable();
        (table.keys, table.outcomes) = rows.into_iter().unzip();
        let search = Search::run(&table, &mut letters, 1, false).expect("the guard answers");
        assert_eq!(
            search.missing.into_keys().collect::<Vec<_>>(),
            [(at, joined, vec![may])]
        );
    }

    #[test]
    fn a_class_of_tokens_stands_for_each_of_them() {
        let row = "qsTea@ss03\tqsOy.sole.ex-y0\tqsTea@ss03\tqsTea@ss03";
        let tokens = [
            "#EDGE",
            "space",
            "uni200C",
            "periodcentered",
            "qsTea@ss03",
            "qsTea_qsOy",
        ];
        for left_out in [None, Some(4)] {
            let mut files = Files::new();
            files.replace(
                &format!("{row}\t#NA\t#NA\tqsTea.full.en-y0"),
                &format!("{row}\t#C1\t#NA\tqsTea.full.en-y0\n"),
            );
            let members: Vec<&str> = (0..tokens.len())
                .filter(|at| Some(*at) != left_out)
                .map(|at| tokens[at])
                .collect();
            files.with_head(|head| head["deep_classes"] = serde_json::json!([["#C1", members]]));
            let said = files.said("class");
            match left_out {
                None => assert!(said.contains(": 1501 windows"), "{said}"),
                Some(_) => assert!(
                    said.contains("before ·Tea, ·Tea, ·Tea, with ss03 on"),
                    "{said}"
                ),
            }
        }
    }

    /// A build keeps the windows as a packed base and the segments of rows that later builds change.
    #[test]
    fn a_table_is_read_from_the_parts_a_build_keeps() {
        let whole = Files::new();
        let index = original();
        let directory =
            std::env::temp_dir().join(format!("ams-set-table-parts-{}", std::process::id()));
        std::fs::create_dir_all(&directory).expect("a directory for the files");
        for (name, text) in [("settlement", &whole.settlement), ("joins", &whole.joins)] {
            std::fs::write(directory.join(format!("{name}-every-set.tsv")), text)
                .expect("a file is written");
        }
        let counts = windows_parts::Counts::at(&directory.join("counts"));
        let commit = |payload: &str| {
            let mut route =
                windows_parts::route_of(&directory, EVERY_SET).expect("a route is planned");
            windows_parts::take_windows(&mut payload.as_bytes(), &mut route, &counts)
                .expect("the payload is taken");
            windows_parts::pack_config(&mut route, "x", "digest", &counts)
                .expect("the parts are committed");
        };
        let answer = || check(&index, &["ss03".to_owned(), "ss05".to_owned()], &directory);
        let head = whole.windows.lines().next().expect("a head");
        let row = whole.windows.lines().nth(9).expect("a row");
        commit(&without_line(&whole.windows, 9));
        assert!(
            answer()
                .expect_err("a row is missing")
                .contains("no row answers (1)")
        );
        commit(&format!("{head}\n+\t{row}\n"));
        assert_eq!(answer().expect("the segment holds the row").rows, 1496);
        let key = row.rsplit_once('\t').expect("an outcome").0;
        commit(&format!("{head}\n-\t{key}\n"));
        assert!(
            answer()
                .expect_err("the row is gone")
                .contains("no row answers (1)")
        );
        std::fs::remove_dir_all(&directory).expect("the directory is removed");
    }

    #[test]
    fn a_window_has_one_row() {
        let mut files = Files::new();
        let row = "qsTea@ss03\t#EDGE\t#EDGE\t#NA\t#NA\t#NA\tqsTea.full";
        files.replace(row, &format!("{row}\n{row}\n"));
        assert!(
            files
                .said("twice")
                .contains("windows that have two rows (1)")
        );
    }

    #[test]
    fn a_rule_taken_out_is_missed_where_no_other_answers_alike() {
        let mut files = Files::new();
        files.without_rule(1);
        let said = files.said("rule");
        assert!(
            said.contains("windows a rule answers otherwise than their row")
                && said.contains("gives `qsOy.sole`, and the row `qsOy.sole.ex-y0`"),
            "{said}"
        );
        let mut files = Files::new();
        files.without_rule(5);
        assert!(files.said("last").contains("windows no rule answers ("));
        let mut files = Files::new();
        files.without_rule(0);
        assert!(
            files.check("alike").is_ok(),
            "rule 3 answers what rule 1 does"
        );
        let mut files = Files::new();
        files.with_head(|head| {
            head["buckets"].as_array_mut().expect("a list").pop();
        });
        assert!(
            files
                .said("buckets")
                .contains("the head has 35 `buckets` for 36 rules")
        );
        let mut files = Files::new();
        files.settlement = without_line(&files.settlement, 3);
        assert!(
            files
                .said("line")
                .contains("settlement-every-set.tsv has 35 rules and the head of the windows 36")
        );
        let mut files = Files::new();
        files.settlement = files
            .settlement
            .replacen("\tqsOy.sole\t", "\tqsOy.sole.ex-y0\t", 1);
        assert!(files.said("differs").contains(
            "rules that differ between the settlement table and the head of the windows (1):\n    rule 1"
        ));
    }

    #[test]
    fn a_rule_that_reads_past_its_row_is_followed_where_a_text_goes() {
        let rule = |third: &str| {
            serde_json::json!([
                "qsTea@ss03",
                null,
                ["qsTea@ss03"],
                ["qsTea@ss03"],
                [third],
                null,
                "qsTea.half",
                [],
                false
            ])
        };
        let wrong = "windows a rule answers otherwise than their row";
        let mut files = Files::new();
        files.with_first_rule(rule("qsTea@ss03"));
        assert!(files.said("past").contains(wrong));
        let mut files = Files::new();
        files.with_first_rule(rule("qsTea@ss03"));
        let mut right = rule("qsTea@ss03");
        right[6] = "qsTea.full".into();
        files.with_first_rule(right);
        let said = files.said("past-earlier");
        assert!(
            said.contains("windows a rule answers otherwise than their row (3)"),
            "{said}"
        );
        let mut files = Files::new();
        files.with_first_rule(rule("uni200C"));
        let mut right = rule("qsTea@ss03");
        right[6] = "qsTea.full".into();
        files.with_first_rule(right);
        let said = files.said("past-other");
        assert!(
            said.contains("gives `qsTea.half`, and the row `qsTea.full`"),
            "{said}"
        );
        for third in ["qsTea@ss05", "qsOy"] {
            let mut files = Files::new();
            files.with_first_rule(rule(third));
            let said = files.said("past-none");
            assert!(!said.contains(wrong), "{said}");
            assert!(
                said.contains("the rule answers none of its letters"),
                "{said}"
            );
        }
    }

    #[test]
    fn a_certificate_shows_its_rule_in_a_text_whose_letters_agree() {
        let mut files = Files::new();
        files.with_head(|head| {
            head["certificates"].as_array_mut().expect("a list").pop();
        });
        assert!(
            files
                .said("certificate")
                .contains("there are 35 certificates for 36 rules")
        );
        for (tokens, problem) in [
            (
                serde_json::json!(["qsTea", "qsTea@ss03"]),
                "`·Tea·Tea`: its letters disagree on a set",
            ),
            (
                serde_json::json!(["qsTea", "qsOy"]),
                "`·Tea·Oy`: its letters form other ligatures",
            ),
            (
                serde_json::json!(["qsTea"]),
                "`·Tea`: the rule answers none of its letters",
            ),
        ] {
            let mut files = Files::new();
            files.with_head(|head| head["certificates"][0] = tokens);
            let said = files.said("shows");
            assert!(said.contains(&format!("rule 1, {problem}")), "{said}");
        }
    }

    #[test]
    fn a_certificate_the_rune_files_settle_otherwise_is_a_fault() {
        let mut files = Files::new();
        for text in [&mut files.windows, &mut files.settlement, &mut files.joins] {
            *text = text
                .replace("qsOy.sole.ex-y0.locked", "KEPT")
                .replace("qsOy.sole.ex-y0", "qsOy.other")
                .replace("KEPT", "qsOy.sole.ex-y0.locked");
        }
        let said = files.said("settles");
        assert!(
            said.contains(
                "letter 1 is `qsOy.other` by the rules and `qsOy.sole.ex-y0` by the rune files"
            ),
            "{said}"
        );
    }

    #[test]
    fn the_head_counts_the_windows_passed_over_and_names_the_records_cited() {
        let mut files = Files::new();
        files.with_head(|head| {
            head.as_object_mut().expect("a head").remove("passed_over");
        });
        assert_eq!(
            files.said("no-count"),
            "windows-every-set.tsv: the head has no count `passed_over`"
        );
        let mut files = Files::new();
        files.with_head(|head| head["passed_over"] = 7.into());
        assert!(files.said("count").ends_with("the kernel passed over 7"));
        for (note, record) in [
            (
                "prefer applied: ",
                "glyph_data/runes/qsTea.yaml:policy.refuse[1]",
            ),
            (
                "",
                "glyph_data/runes/qsTea.yaml:stances.half.surface.exits.baseline",
            ),
        ] {
            let mut files = Files::new();
            files.with_head(|head| {
                head["rules"][0][7] = serde_json::json!([format!("{note}{record}")])
            });
            assert!(files.said("cited").contains(&format!(
                "records a rule cites and `cited_provenance` does not (1):\n    `{record}`"
            )));
        }
        let mut files = Files::new();
        files.with_head(|head| head["config"] = "default".into());
        assert!(files.said("other").contains("is of the table \"default\""));
    }

    #[test]
    fn two_cells_side_by_side_have_a_line_in_the_joins() {
        let mut files = Files::new();
        files.joins = without_line(&files.joins, 2);
        assert!(
            files
                .said("joins")
                .contains("joins without a line (1):\n    `qsOy.sole` before `qsOy.sole`")
        );
    }
}
