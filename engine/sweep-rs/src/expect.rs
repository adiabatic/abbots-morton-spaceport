//! The `data-expect` grammar: [`Grammar::parse`] turns an expect string into tokens and the connections between them, [`Readings`] gives each reading of its maybe-ligatures, and [`token_char_spans`] maps each token onto the characters of the text it describes. `doc/data-expect.md` explains what each form asserts. The sections below specify the grammar this module reads, error messages included; it is the authority on `data-expect` notation.
//!
//! # The grammar
//!
//! Whitespace is Unicode's White_Space (`char::is_whitespace`), which leaves out the information separators U+001C to U+001F. An expect string is stripped of whitespace at both ends. What is left of it is empty, and has no tokens and no connections, or is read left to right as a token, then any number of a connection and a token. Whitespace before a token is skipped.
//!
//! A **token** is the first of these that matches where the reading stands:
//!
//! - `\X`, an escaped character: a backslash and a character that is neither whitespace nor a control character. It is a plain token whose base is the glyph name `postscript_glyph_names.yaml` gives the character (the map the crate embeds, [`Grammar::embedded`]), or `uniXXXX` (at least four uppercase hexadecimal digits) when the map has none.
//! - `◊name`, a lozenge: `◊` and one or more ASCII letters. `◊space` and `◊ZWNJ` are plain tokens with base `space`; any other name is an error.
//! - A letter: `·` (U+00B7), then the letter's name, then an optional ligature partner, then optional variant assertions.
//!   - The name is `-ing`, or `J`, an optional `'` or `’`, and `ai`, or an ASCII capital and any ASCII lowercase letters, tried in that order, the first that matches winning. `-ing` is the base `qsIng`; any other name is `qs` and the name with its apostrophes removed (`·J’ai` is `qsJai`).
//!   - The partner is `+`, then an optional `?` (a maybe-ligature) or `|` (a maybe-ligature that breaks when split), then an ASCII capital and any ASCII lowercase letters. A `+` not followed by that is not part of the token.
//!   - The assertions are any number of `.` followed by `∅` (U+2205), or by an optional `!`, an ASCII lowercase letter, and any ASCII lowercase letters, digits and hyphens. A `.` followed by anything else is not part of the token. `.name` asserts the modifier and `.!name` its negation; `.∅` asserts the isolated glyph, appears at most once, and stands alone.
//!
//! A **connection** is the first of these that matches, each with any whitespace on either side:
//!
//! - `~x~`, `~b~`, `~t~` or `~6~`: a join at height 5, 0, 8 or 6 (kind `height`).
//! - `|?|`: a break the checker does not hold to the isolation invariant (`break_no_isolation`).
//! - `?`: a maybe (`maybe`).
//! - `|`: a break (`break`).
//! - Whitespace alone: a join at any height (`join`).
//!
//! Anything else where a connection belongs, and anything that is not a token where a token belongs (the end of the string included), is an error. A position in an error message counts characters (code points) of the stripped string, and the rest of the string is quoted as [`crate::pystr::repr`] quotes text.
//!
//! A backslash before whitespace or a control character escapes nothing, so `\ ` is no `space` token and a backslash before a tab no `uni0009`: the string fails where it stands.
//!
//! # Readings and spans
//!
//! A token with a maybe-ligature (`+?` or `+|`) reads two ways: kept, one ligature glyph; or split, its two letters as plain tokens with a maybe between them for `+?` and a break for `+|`. A run with n of them has 2ⁿ readings, counted in binary over its maybe-ligatures, the first the most significant digit, a 0 keeping one and a 1 splitting it, so the first reading keeps every one and the last splits every one ([`Readings`]). A run with more than [`MAX_MAYBE_LIGATURES`] (16) maybe-ligatures is refused as not fitting its pin, since the checker tries the readings one after another and a failure lists every one.
//!
//! A token covers one character of the text it describes, two for a ligature, and the variation selectors (U+FE00 to U+FE0F) after its last one; the tokens fit the text when they cover each of its characters once ([`token_char_spans`]).
//!
//! The grammar is a leaf: it reads nothing but the string and the embedded map.

use std::collections::{HashMap, HashSet};

use crate::pystr::{repr, repr_bool, repr_list, repr_option};

/// The text of `postscript_glyph_names.yaml`, the map an escaped character's glyph name comes from.
const GLYPH_NAMES_YAML: &str = include_str!("../../../postscript_glyph_names.yaml");

/// The variation selectors U+FE00 to U+FE0F, which attach to the character before them instead of forming a token.
pub fn is_modifier_char(ch: char) -> bool {
    ('\u{fe00}'..='\u{fe0f}').contains(&ch)
}

/// A maybe-ligature's mode: `+?` or `+|`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LigMode {
    Maybe,
    MaybeBreak,
}

impl LigMode {
    pub fn name(self) -> &'static str {
        match self {
            Self::Maybe => "maybe",
            Self::MaybeBreak => "maybe_break",
        }
    }
}

/// One glyph token: its base, its ligature partner and maybe-ligature mode, the modifiers it asserts and the ones it negates, and whether it asserts the isolated glyph (`.∅`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Token {
    pub base: String,
    pub lig_base: Option<String>,
    pub lig_mode: Option<LigMode>,
    pub variants: Vec<String>,
    pub neg_variants: Vec<String>,
    pub exact_glyph: bool,
}

impl Token {
    fn plain(base: String) -> Self {
        Self {
            base,
            lig_base: None,
            lig_mode: None,
            variants: Vec::new(),
            neg_variants: Vec::new(),
            exact_glyph: false,
        }
    }

    /// How many input characters the token covers, not counting variation selectors: two for a ligature, one otherwise.
    pub fn input_char_count(&self) -> usize {
        if self.lig_base.is_some() { 2 } else { 1 }
    }

    /// The token as the structural messages quote it: its fields as a dict in [`repr`]'s form, `{'base': 'qsPea', 'lig_base': None, 'lig_mode': None, 'variants': [], 'neg_variants': [], 'exact_glyph': False}`.
    pub fn repr(&self) -> String {
        let lig_mode = self.lig_mode.map(LigMode::name);
        format!(
            "{{'base': {}, 'lig_base': {}, 'lig_mode': {}, 'variants': {}, 'neg_variants': {}, 'exact_glyph': {}}}",
            repr(&self.base),
            repr_option(self.lig_base.as_deref()),
            repr_option(lig_mode),
            repr_list(&self.variants),
            repr_list(&self.neg_variants),
            repr_bool(self.exact_glyph),
        )
    }
}

/// A connection's kind.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Join,
    Break,
    BreakNoIsolation,
    Height,
    Maybe,
}

#[cfg(test)]
impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Join => "join",
            Self::Break => "break",
            Self::BreakNoIsolation => "break_no_isolation",
            Self::Height => "height",
            Self::Maybe => "maybe",
        }
    }
}

/// One connection: its kind, and for a `height` connection the height it asserts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Connection {
    pub kind: Kind,
    pub y: Option<i64>,
}

impl Connection {
    pub const fn of(kind: Kind) -> Self {
        Self { kind, y: None }
    }
}

/// A parsed expect string: its tokens, and one connection between each pair of adjacent tokens.
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct Parse {
    pub tokens: Vec<Token>,
    pub connections: Vec<Connection>,
}

/// The grammar over one character map.
pub struct Grammar {
    char_to_glyph: HashMap<char, String>,
}

/// Each height connector's letter and the junction height it asserts.
fn height_of(letter: char) -> Option<i64> {
    match letter {
        'x' => Some(5),
        'b' => Some(0),
        't' => Some(8),
        '6' => Some(6),
        _ => None,
    }
}

fn skip_spaces(chars: &[char], mut at: usize) -> usize {
    while at < chars.len() && chars[at].is_whitespace() {
        at += 1;
    }
    at
}

/// The connection that starts at `at` and where it ends, or `None`, as the module docstring orders the forms (whitespace alone aside, which the caller reads).
fn connection_at(chars: &[char], at: usize) -> Option<(Connection, usize)> {
    let start = skip_spaces(chars, at);
    let rest = &chars[start..];
    let (connection, length) = match rest {
        ['~', letter, '~', ..] if height_of(*letter).is_some() => (
            Connection {
                kind: Kind::Height,
                y: height_of(*letter),
            },
            3,
        ),
        ['|', '?', '|', ..] => (Connection::of(Kind::BreakNoIsolation), 3),
        ['?', ..] => (Connection::of(Kind::Maybe), 1),
        ['|', ..] => (Connection::of(Kind::Break), 1),
        _ => return None,
    };
    Some((connection, skip_spaces(chars, start + length)))
}

fn is_lower(ch: char) -> bool {
    ch.is_ascii_lowercase()
}

/// The end of a capitalized name (`[A-Z][a-z]*`) that starts at `at`, or `None`.
fn capitalized_at(chars: &[char], at: usize) -> Option<usize> {
    if !chars.get(at)?.is_ascii_uppercase() {
        return None;
    }
    let mut end = at + 1;
    while end < chars.len() && is_lower(chars[end]) {
        end += 1;
    }
    Some(end)
}

/// The end of a letter's name that starts at `at`, or `None`.
fn letter_name_at(chars: &[char], at: usize) -> Option<usize> {
    let rest = &chars[at..];
    if rest.starts_with(&['-', 'i', 'n', 'g']) {
        return Some(at + 4);
    }
    if let ['J', '\'' | '’', 'a', 'i', ..] = rest {
        return Some(at + 4);
    }
    if let ['J', 'a', 'i', ..] = rest {
        return Some(at + 3);
    }
    capitalized_at(chars, at)
}

/// The end of the variant assertions that start at `at`, which may be `at` itself.
fn variants_end(chars: &[char], mut at: usize) -> usize {
    loop {
        if chars.get(at) != Some(&'.') {
            return at;
        }
        let mut next = at + 1;
        match chars.get(next) {
            Some('∅') => {
                at = next + 1;
                continue;
            }
            Some('!') => next += 1,
            _ => {}
        }
        if !chars.get(next).copied().is_some_and(is_lower) {
            return at;
        }
        next += 1;
        while next < chars.len()
            && (is_lower(chars[next]) || chars[next].is_ascii_digit() || chars[next] == '-')
        {
            next += 1;
        }
        at = next;
    }
}

/// A letter's name as its rune's glyph name.
fn letter_to_qs(name: &str) -> String {
    if name == "-ing" {
        return "qsIng".to_owned();
    }
    format!("qs{}", name.replace(['’', '\''], ""))
}

impl Grammar {
    /// The grammar over the map `postscript_glyph_names.yaml` gives, which the crate embeds.
    pub fn embedded() -> Result<Self, String> {
        Ok(Self {
            char_to_glyph: read_glyph_names(GLYPH_NAMES_YAML)
                .map_err(|error| format!("postscript_glyph_names.yaml {error}"))?,
        })
    }

    /// The glyph name an escaped character stands for.
    pub fn escaped_glyph(&self, ch: char) -> String {
        self.char_to_glyph
            .get(&ch)
            .cloned()
            .unwrap_or_else(|| format!("uni{:04X}", u32::from(ch)))
    }

    /// Parses an expect string as the module docstring says, or returns the grammar's error message.
    pub fn parse(&self, raw: &str) -> Result<Parse, String> {
        let raw = raw.trim();
        let chars: Vec<char> = raw.chars().collect();
        let rest = |at: usize| repr(&chars[at..].iter().collect::<String>());
        let mut parse = Parse::default();
        let mut at = 0;
        let mut first = true;
        while at < chars.len() {
            if first {
                first = false;
            } else if let Some((connection, end)) = connection_at(&chars, at) {
                parse.connections.push(connection);
                at = end;
            } else {
                let end = skip_spaces(&chars, at);
                if end == at {
                    return Err(format!(
                        "Expected connection operator at pos {at}: {}",
                        rest(at)
                    ));
                }
                parse.connections.push(Connection::of(Kind::Join));
                at = end;
            }
            at = skip_spaces(&chars, at);

            if chars.get(at) == Some(&'\\')
                && chars
                    .get(at + 1)
                    .is_some_and(|ch| !(ch.is_whitespace() || ch.is_control()))
            {
                parse
                    .tokens
                    .push(Token::plain(self.escaped_glyph(chars[at + 1])));
                at += 2;
                continue;
            }

            if chars.get(at) == Some(&'◊') {
                let mut end = at + 1;
                while end < chars.len() && chars[end].is_ascii_alphabetic() {
                    end += 1;
                }
                if end > at + 1 {
                    let key: String = chars[at + 1..end].iter().collect();
                    if !matches!(key.as_str(), "space" | "ZWNJ") {
                        return Err(format!("Unknown lozenge name: ◊{key}"));
                    }
                    parse.tokens.push(Token::plain("space".to_owned()));
                    at = end;
                    continue;
                }
            }

            let name_end = (chars.get(at) == Some(&'·'))
                .then(|| letter_name_at(&chars, at + 1))
                .flatten();
            let Some(name_end) = name_end else {
                return Err(format!("Expected glyph token at pos {at}: {}", rest(at)));
            };
            let letter: String = chars[at + 1..name_end].iter().collect();
            let mut end = name_end;
            let mut lig_base = None;
            let mut lig_mode = None;
            if chars.get(end) == Some(&'+') {
                let mut partner = end + 1;
                let mode = match chars.get(partner) {
                    Some('?') => Some(LigMode::Maybe),
                    Some('|') => Some(LigMode::MaybeBreak),
                    _ => None,
                };
                if mode.is_some() {
                    partner += 1;
                }
                if let Some(partner_end) = capitalized_at(&chars, partner) {
                    let name: String = chars[partner..partner_end].iter().collect();
                    lig_base = Some(letter_to_qs(&name));
                    lig_mode = mode;
                    end = partner_end;
                }
            }
            let variants_stop = variants_end(&chars, end);
            let variant_text: String = chars[end..variants_stop].iter().collect();
            end = variants_stop;
            let mut token = Token::plain(letter_to_qs(&letter));
            token.lig_base = lig_base;
            token.lig_mode = lig_mode;
            for variant in variant_text.split('.').filter(|part| !part.is_empty()) {
                if variant == "∅" {
                    if token.exact_glyph {
                        return Err(format!(
                            "Exact glyph assertion .∅ appears more than once in {}",
                            repr(raw)
                        ));
                    }
                    token.exact_glyph = true;
                } else if let Some(negated) = variant.strip_prefix('!') {
                    token.neg_variants.push(negated.to_owned());
                } else {
                    token.variants.push(variant.to_owned());
                }
            }
            if token.exact_glyph && !(token.variants.is_empty() && token.neg_variants.is_empty()) {
                return Err(format!(
                    "Exact glyph assertion .∅ cannot be combined with other variant assertions in {}",
                    repr(raw)
                ));
            }
            parse.tokens.push(token);
            at = end;
        }
        Ok(parse)
    }
}

/// The words YAML 1.1 reads as a boolean or a null, which a bare key cannot be and stay a glyph name.
const YAML_WORDS: [&str; 25] = [
    "y", "Y", "yes", "Yes", "YES", "n", "N", "no", "No", "NO", "true", "True", "TRUE", "false",
    "False", "FALSE", "on", "On", "ON", "off", "Off", "OFF", "null", "Null", "NULL",
];

/// A glyph name as the map's entries spell one: an ASCII letter or `_`, then ASCII letters, digits, `_` and `.`, and not one of [`YAML_WORDS`].
fn is_glyph_name(name: &str) -> bool {
    let mut chars = name.chars();
    chars
        .next()
        .is_some_and(|first| first.is_ascii_alphabetic() || first == '_')
        && chars.all(|ch| ch.is_ascii_alphanumeric() || ch == '_' || ch == '.')
        && !YAML_WORDS.contains(&name)
}

/// An entry line's name and code point: a glyph name ([`is_glyph_name`]), `: `, `0x` and one or more hexadecimal digits, and optionally one or more spaces, `#` and a comment.
fn glyph_name_entry(line: &str) -> Option<(&str, u32)> {
    let (name, value) = line.split_once(": ")?;
    let digits = value.strip_prefix("0x")?;
    let end = digits
        .find(|ch: char| !ch.is_ascii_hexdigit())
        .unwrap_or(digits.len());
    let (digits, rest) = digits.split_at(end);
    let comment = rest.trim_start_matches(' ');
    let rest_is_comment =
        rest.is_empty() || (comment.len() < rest.len() && comment.starts_with('#'));
    if !is_glyph_name(name) || digits.is_empty() || !rest_is_comment {
        return None;
    }
    u32::from_str_radix(digits, 16)
        .ok()
        .map(|point| (name, point))
}

/// Reads `postscript_glyph_names.yaml`, held to the three forms its lines take, each of which PyYAML reads as this does: a blank line (empty, or spaces alone), a comment line (`#` in its first column), and an entry ([`glyph_name_entry`]). Any other line is refused, naming its number, and so are a name or a code point given twice and a code point that is not a character. The result maps each code point's character to its name.
fn read_glyph_names(text: &str) -> Result<HashMap<char, String>, String> {
    let mut map: HashMap<char, String> = HashMap::new();
    let mut names: HashSet<&str> = HashSet::new();
    for (number, line) in (1usize..).zip(text.split('\n')) {
        if line.trim_start_matches(' ').is_empty() || line.starts_with('#') {
            continue;
        }
        let (name, point) = glyph_name_entry(line).ok_or_else(|| {
            format!(
                "line {number}: {line:?} is not a blank line, a comment, or a glyph name, `: ` and a `0x` code point"
            )
        })?;
        let ch = char::from_u32(point).ok_or_else(|| {
            format!("line {number}: {line:?} names {point:#x}, which is not a character")
        })?;
        if !names.insert(name) {
            return Err(format!(
                "line {number}: {line:?} names {name} a second time"
            ));
        }
        if let Some(earlier) = map.insert(ch, name.to_owned()) {
            return Err(format!(
                "line {number}: {line:?} names {point:#x}, which {earlier} names"
            ));
        }
    }
    Ok(map)
}

/// The most maybe-ligatures one run may hold. A run with n of them has 2ⁿ readings, which the checker tries one after another and a failure lists one a line, so past this bound a run's check and its message would run to millions; the checker refuses such a run as not fitting its pin ([`Readings::new`]).
pub const MAX_MAYBE_LIGATURES: usize = 16;

/// The readings of a run's maybe-ligatures (`+?`, `+|`), made one at a time ([`Readings::get`]) in the module docstring's order: the parse itself when there are none, and otherwise one per way of keeping or splitting each. A split token becomes its two letters with no assertions, joined by a `maybe` connection for `+?` and a `break` for `+|`; a kept one loses its mode.
pub struct Readings<'a> {
    tokens: &'a [Token],
    connections: &'a [Connection],
    maybe: Vec<usize>,
}

impl<'a> Readings<'a> {
    /// The readings of `tokens` and the `connections` between them. Refuses a run with more than [`MAX_MAYBE_LIGATURES`] maybe-ligatures.
    pub fn new(tokens: &'a [Token], connections: &'a [Connection]) -> Result<Self, String> {
        let maybe: Vec<usize> = tokens
            .iter()
            .enumerate()
            .filter(|(_, token)| token.lig_mode.is_some())
            .map(|(index, _)| index)
            .collect();
        if maybe.len() > MAX_MAYBE_LIGATURES {
            return Err(format!(
                "the run holds {} maybe-ligatures, and the checker reads at most {MAX_MAYBE_LIGATURES} in one run",
                maybe.len()
            ));
        }
        Ok(Self {
            tokens,
            connections,
            maybe,
        })
    }

    /// How many readings there are.
    pub fn count(&self) -> usize {
        1 << self.maybe.len()
    }

    /// The reading at `combination`, below [`Readings::count`]: its maybe-ligatures kept or split as the bits of `combination` say, the first maybe-ligature's the highest bit and a clear bit keeping it.
    pub fn get(&self, combination: usize) -> Parse {
        let count = self.maybe.len();
        let kept = |index: usize| {
            self.maybe
                .iter()
                .position(|&at| at == index)
                .is_none_or(|place| (combination >> (count - 1 - place)) & 1 == 0)
        };
        let mut reading = Parse::default();
        for (index, token) in self.tokens.iter().enumerate() {
            if index > 0 {
                reading.connections.push(self.connections[index - 1]);
            }
            if kept(index) {
                reading.tokens.push(Token {
                    lig_mode: None,
                    ..token.clone()
                });
            } else {
                let kind = if token.lig_mode == Some(LigMode::Maybe) {
                    Kind::Maybe
                } else {
                    Kind::Break
                };
                reading.tokens.push(Token::plain(token.base.clone()));
                reading.connections.push(Connection::of(kind));
                let partner = token
                    .lig_base
                    .clone()
                    .expect("a maybe-ligature names its partner");
                reading.tokens.push(Token::plain(partner));
            }
        }
        reading
    }
}

/// Every reading of the run, [`Readings`]' in order. Refuses as [`Readings::new`] does.
#[cfg(test)]
pub fn expand_maybe_ligatures(
    tokens: &[Token],
    connections: &[Connection],
) -> Result<Vec<Parse>, String> {
    let readings = Readings::new(tokens, connections)?;
    Ok((0..readings.count())
        .map(|combination| readings.get(combination))
        .collect())
}

/// One half-open character range per token in `text`, covering the token's characters and the variation selectors after its last one. Returns a message when the text runs out before the last token ends or has characters left over.
pub fn token_char_spans(text: &[char], tokens: &[Token]) -> Result<Vec<(usize, usize)>, String> {
    let mut spans = Vec::with_capacity(tokens.len());
    let mut at = 0;
    for token in tokens {
        while at < text.len() && is_modifier_char(text[at]) {
            at += 1;
        }
        if at >= text.len() {
            return Err(format!(
                "Not enough input chars for token {} at char {at}",
                token.repr()
            ));
        }
        let start = at;
        let mut consumed = 0;
        while consumed < token.input_char_count() {
            if at >= text.len() {
                return Err(format!("Token {} overruns text at char {at}", token.repr()));
            }
            if !is_modifier_char(text[at]) {
                consumed += 1;
            }
            at += 1;
        }
        while at < text.len() && is_modifier_char(text[at]) {
            at += 1;
        }
        spans.push((start, at));
    }
    if at != text.len() {
        return Err(format!(
            "Text not fully consumed by tokens: used {at} of {} chars",
            text.len()
        ));
    }
    Ok(spans)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// One parse as the frozen corpus records it: `error` and the message, or each token as [`Token::repr`] gives it and each connection's kind, with its height for a `height` connection.
    fn rendered(parse: &Result<Parse, String>) -> String {
        match parse {
            Err(error) => format!("error {error}"),
            Ok(parse) => {
                let tokens: Vec<String> = parse.tokens.iter().map(Token::repr).collect();
                let connections: Vec<String> = parse
                    .connections
                    .iter()
                    .map(|connection| match connection.y {
                        Some(y) => format!("{} {y}", connection.kind.name()),
                        None => connection.kind.name().to_owned(),
                    })
                    .collect();
                format!(
                    "tokens [{}] connections [{}]",
                    tokens.join(", "),
                    connections.join(", ")
                )
            }
        }
    }

    /// Every expect string of `tests/fixtures/grammar/corpus.txt` parses as the file records: each line is the string as a JSON string, a tab, and its parse as [`rendered`] writes it. The corpus holds each connector, ligatures and maybe-ligatures, modifiers and their negations, `.∅`, the lozenges, an escape of a character the glyph-name map names, of one it does not name inside and past the Basic Multilingual Plane, of a Quikscript letter and of a backslash, and the mistakes the grammar refuses, among them a backslash before whitespace or a control character. The renderings were written from the crate's own parses: with `AMS_WRITE_GRAMMAR_CORPUS` set, `cargo test --manifest-path engine/sweep-rs/Cargo.toml a_frozen_corpus_parses_as_recorded` rewrites each line's rendering from the string it holds, in place of comparing, so a change to the grammar shows in the file's diff.
    #[test]
    fn a_frozen_corpus_parses_as_recorded() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/grammar/corpus.txt");
        let text = std::fs::read_to_string(&path).expect("the corpus reads");
        let grammar = grammar();
        let mut written = String::new();
        let mut checked = 0;
        for line in text.lines() {
            let (expect, recorded) = line.split_once('\t').expect("a string, a tab and a parse");
            let expect: String = serde_json::from_str(expect).expect("the string is JSON");
            let parse = rendered(&grammar.parse(&expect));
            written.push_str(&format!(
                "{}\t{parse}\n",
                serde_json::to_string(&expect).expect("a string writes")
            ));
            if std::env::var_os("AMS_WRITE_GRAMMAR_CORPUS").is_none() {
                assert_eq!(parse, recorded, "{expect:?}");
            }
            checked += 1;
        }
        assert!(checked > 30, "the corpus holds {checked} strings");
        if std::env::var_os("AMS_WRITE_GRAMMAR_CORPUS").is_some() {
            std::fs::write(&path, written).expect("the corpus writes");
        }
    }

    fn grammar() -> Grammar {
        Grammar::embedded().expect("the embedded map reads")
    }

    fn bases(parse: &Parse) -> Vec<&str> {
        parse
            .tokens
            .iter()
            .map(|token| token.base.as_str())
            .collect()
    }

    fn kinds(parse: &Parse) -> Vec<&str> {
        parse
            .connections
            .iter()
            .map(|connection| connection.kind.name())
            .collect()
    }

    #[test]
    fn escapes_map_through_the_glyph_name_map() {
        let parse = grammar()
            .parse("·Way.half | \\= ~x~ ◊ZWNJ")
            .expect("a valid string");
        assert_eq!(bases(&parse), ["qsWay", "equal", "space"]);
        assert_eq!(kinds(&parse), ["break", "height"]);
        assert_eq!(parse.connections[1].y, Some(5));
        assert_eq!(grammar().escaped_glyph('\u{e650}'), "qsPea");
        assert_eq!(grammar().escaped_glyph('\u{2603}'), "uni2603");
        assert_eq!(grammar().escaped_glyph('\u{1f600}'), "uni1F600");
    }

    #[test]
    fn names_ligatures_and_variants() {
        let parse = grammar()
            .parse(" ·J’ai+?Utter.half.!ex-y0 ·-ing|?|·Day+|Utter ? ·Pea.∅ ")
            .expect("a valid string");
        assert_eq!(bases(&parse), ["qsJai", "qsIng", "qsDay", "qsPea"]);
        assert_eq!(kinds(&parse), ["join", "break_no_isolation", "maybe"]);
        let first = &parse.tokens[0];
        assert_eq!(first.lig_base.as_deref(), Some("qsUtter"));
        assert_eq!(first.lig_mode, Some(LigMode::Maybe));
        assert_eq!(first.variants, ["half"]);
        assert_eq!(first.neg_variants, ["ex-y0"]);
        assert_eq!(parse.tokens[2].lig_mode, Some(LigMode::MaybeBreak));
        assert!(parse.tokens[3].exact_glyph);
    }

    /// Each error names where the reading stands, positions counted in characters, and quotes the rest of the string.
    #[test]
    fn errors_name_where_the_reading_stands() {
        let error = |text: &str| grammar().parse(text).expect_err(text);
        assert_eq!(
            error("·Pea·Tea"),
            "Expected connection operator at pos 4: '·Tea'"
        );
        assert_eq!(error("·Pea |"), "Expected glyph token at pos 6: ''");
        assert_eq!(error("◊tab"), "Unknown lozenge name: ◊tab");
        assert_eq!(error("| ·Pea"), "Expected glyph token at pos 0: '| ·Pea'");
        assert_eq!(
            error("·Pea.∅.∅"),
            "Exact glyph assertion .∅ appears more than once in '·Pea.∅.∅'"
        );
        assert_eq!(
            error("·Pea.∅.half"),
            "Exact glyph assertion .∅ cannot be combined with other variant assertions in '·Pea.∅.half'"
        );
        assert_eq!(error("·Jaix"), "Expected connection operator at pos 4: 'x'");
        assert_eq!(
            error("·Pea.X"),
            "Expected connection operator at pos 4: '.X'"
        );
        assert_eq!(
            error("·Pea+x"),
            "Expected connection operator at pos 4: '+x'"
        );
    }

    #[test]
    fn readings_keep_then_split_each_maybe_ligature() {
        let parse = grammar()
            .parse("·Day+?Utter ·Low+|Utter")
            .expect("a valid string");
        let readings =
            expand_maybe_ligatures(&parse.tokens, &parse.connections).expect("two maybe-ligatures");
        let shapes: Vec<(Vec<&str>, Vec<&str>)> = readings
            .iter()
            .map(|reading| (bases(reading), kinds(reading)))
            .collect();
        assert_eq!(
            shapes,
            [
                (vec!["qsDay", "qsLow"], vec!["join"]),
                (vec!["qsDay", "qsLow", "qsUtter"], vec!["join", "break"]),
                (vec!["qsDay", "qsUtter", "qsLow"], vec!["maybe", "join"]),
                (
                    vec!["qsDay", "qsUtter", "qsLow", "qsUtter"],
                    vec!["maybe", "join", "break"]
                ),
            ]
        );
        assert!(
            readings[0]
                .tokens
                .iter()
                .all(|token| token.lig_mode.is_none())
        );
    }

    #[test]
    fn spans_take_the_variation_selectors_after_a_token() {
        let parse = grammar().parse("·Day+Utter ·Pea").expect("a valid string");
        let text: Vec<char> = "\u{e653}\u{e67a}\u{fe00}\u{e650}".chars().collect();
        assert_eq!(
            token_char_spans(&text, &parse.tokens),
            Ok(vec![(0, 3), (3, 4)])
        );
        let short: Vec<char> = "\u{e653}".chars().collect();
        assert_eq!(
            token_char_spans(&short, &parse.tokens),
            Err(format!(
                "Token {} overruns text at char 1",
                parse.tokens[0].repr()
            ))
        );
        assert_eq!(
            parse.tokens[1].repr(),
            "{'base': 'qsPea', 'lig_base': None, 'lig_mode': None, 'variants': [], 'neg_variants': [], 'exact_glyph': False}"
        );
    }

    /// The three forms the file's lines take read as PyYAML reads them.
    #[test]
    fn the_glyph_name_reader_reads_blank_lines_comments_and_entries() {
        let map = read_glyph_names(
            "# Space\n\n   \nspace: 0x0020\nA_b.c1: 0x41 # a comment\n_x: 0x1F600  #\nlast: 0xe650",
        )
        .expect("a valid map");
        assert_eq!(map.get(&' ').map(String::as_str), Some("space"));
        assert_eq!(map.get(&'A').map(String::as_str), Some("A_b.c1"));
        assert_eq!(map.get(&'\u{1f600}').map(String::as_str), Some("_x"));
        assert_eq!(map.get(&'\u{e650}').map(String::as_str), Some("last"));
        assert_eq!(map.len(), 4);
    }

    /// Every other line is refused with its number, each of these being one PyYAML reads otherwise or not at all: an octal or decimal value, a quoted or indented key, a key YAML reads as a boolean, a null or a number, a missing or doubled space, an underscore or a capital `X` in the number, a comment with no space before it, trailing spaces, a value past the characters, and a name or a code point given twice.
    #[test]
    fn the_glyph_name_reader_refuses_every_other_line() {
        for (text, line) in [
            ("a: 0020", 1),
            ("a: 32", 1),
            ("# c\n\"a\": 0x20", 2),
            ("'a': 0x20", 1),
            ("  a: 0x20", 1),
            ("on: 0x20", 1),
            ("Null: 0x20", 1),
            ("y: 0x20", 1),
            ("1a: 0x20", 1),
            (".inf: 0x20", 1),
            ("a:0x20", 1),
            ("a:  0x20", 1),
            ("a 0x20", 1),
            ("a: 0x2_0", 1),
            ("a: 0X20", 1),
            ("a: 0x", 1),
            ("a: 0x20#c", 1),
            ("a: 0x20 ", 1),
            ("a: 0x20 x", 1),
            ("a: twenty", 1),
            ("a-b: 0x20", 1),
            ("a: 0xD800", 1),
            ("a: 0x110000", 1),
            ("a: 0x1000000000", 1),
            ("a: 0x20\nb: 0x21\na: 0x22", 3),
            ("a: 0x20\nb: 0x20", 2),
        ] {
            let error = read_glyph_names(text).expect_err(text);
            assert!(
                error.starts_with(&format!("line {line}: ")),
                "{text:?}: {error}"
            );
        }
    }

    /// The embedded file reads, and gives the Quikscript letters their names.
    #[test]
    fn the_embedded_map_reads() {
        let grammar = grammar();
        assert_eq!(grammar.escaped_glyph('\u{e650}'), "qsPea");
        assert_eq!(grammar.escaped_glyph(' '), "space");
    }

    /// A run at the bound has every reading, and one past it is refused.
    #[test]
    fn readings_stop_at_the_bound() {
        let at_bound = vec!["·Day+?Utter"; MAX_MAYBE_LIGATURES].join(" ");
        let parse = grammar().parse(&at_bound).expect("a valid string");
        let readings = Readings::new(&parse.tokens, &parse.connections).expect("at the bound");
        assert_eq!(readings.count(), 1 << MAX_MAYBE_LIGATURES);
        let last = readings.get(readings.count() - 1);
        assert_eq!(last.tokens.len(), 2 * MAX_MAYBE_LIGATURES);
        let past = vec!["·Day+|Utter"; 64].join(" ");
        let parse = grammar().parse(&past).expect("a valid string");
        assert_eq!(
            Readings::new(&parse.tokens, &parse.connections).err(),
            Some(
                "the run holds 64 maybe-ligatures, and the checker reads at most 16 in one run"
                    .to_owned()
            )
        );
    }

    #[test]
    fn an_empty_string_has_no_tokens() {
        assert_eq!(grammar().parse(" \t\u{3000}"), Ok(Parse::default()));
        assert_eq!(grammar().parse(""), Ok(Parse::default()));
    }

    /// A backslash before whitespace or a control character escapes nothing, so the string fails where it stands.
    #[test]
    fn an_escape_takes_neither_whitespace_nor_a_control_character() {
        assert_eq!(
            grammar().parse("\\ ·Pea"),
            Err("Expected glyph token at pos 0: '\\\\ ·Pea'".to_owned())
        );
        assert_eq!(
            grammar().parse("·Pea | \\\u{1} ·Tea"),
            Err("Expected glyph token at pos 7: '\\\\\\x01 ·Tea'".to_owned())
        );
        assert_eq!(
            grammar().parse("·Pea | \\\u{a0} ·Tea"),
            Err("Expected glyph token at pos 7: '\\\\\\xa0 ·Tea'".to_owned())
        );
    }
}
