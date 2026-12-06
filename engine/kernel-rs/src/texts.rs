//! Whole-text settlement behind the `settle-texts` subcommand: each text of a batch, given as code points, is tokenized ([`Tokenizer`]), then formed, labeled and settled front to back through one configuration's settled-window walk ([`crate::walk`]), as the string replay and the sweep settle a text, and answered with its settled slots in order. The kern inventory's witness ladder settles its candidate texts this way inside `kern-inventory` ([`crate::kern_ladder::WalkSettle`]), and `kernel_exec.settle_texts` hands `settle-texts` a batch for the tests.
//!
//! A text is refused, and answered with `null`, when it holds a code point that is neither a registered boundary token's nor a registered family's that the spec models, or when the engine refuses one of its windows; the rest of the batch settles as usual. A formation question the late-formation guard cannot answer is not a refusal of one text: it is a fault in the spec, as it is to `guard-sweep`, and it fails the run.
//!
//! The answer is one JSON object, `{"slots":[…],"texts":[…]}`. `slots` lists each distinct slot the batch's settled texts hold, once, in the order the texts first hold it: a letter's cell as `[rune, stance, entry, exit, [adjustments]]`, the shape of the `cell` of the settled record `settle-cases` writes, with a height as its name or `null`, and a boundary as its label ([`cell_label`]), `space`, `uni200C` or `periodcentered`. `texts` holds each text's slots in order as indexes into `slots`, or `null` for a refused text, one entry a text in input order. A batch's texts hold far fewer distinct cells than positions, so each cell is spelled once and a position costs one small integer.
//!
//! The walk keeps every window it settles for the whole batch, so a window two texts of the batch share is settled once.

use std::fmt::Write as _;

use crate::artifacts::cell_json;
use crate::emit::json_string;
use crate::hash::HashMap;
use crate::index::SpecIndex;
use crate::types::{CellId, RightToken, TokenKind, boundary_settled, cell_label};
use crate::walk::Walk;

/// The code points a text can hold, read as `settle.tokens_from_codepoints` reads them: a registered boundary token's code point is that boundary, and otherwise a registered family's code point is that family's letter, where the spec models the family. Where two entries share a code point, the boundary wins over the family and the later entry of either kind over the earlier, as in Python's two lookups.
pub struct Tokenizer {
    /// Each registered code point's token, or `None` for a registered family the spec does not model.
    tokens: HashMap<u32, Option<RightToken>>,
}

impl Tokenizer {
    /// The tokenizer for one spec. A registry boundary token that names no boundary kind other than the run edge is an error, because no text can hold it as a boundary.
    pub fn new(index: &SpecIndex) -> Result<Self, String> {
        let mut tokens: HashMap<u32, Option<RightToken>> = HashMap::default();
        for (family, info) in &index.registry().families {
            if let Some(codepoint) = info
                .codepoint
                .and_then(|codepoint| u32::try_from(codepoint).ok())
            {
                let letter = index
                    .is_modeled(*family)
                    .then(|| index.letter(*family))
                    .flatten();
                tokens.insert(codepoint, letter);
            }
        }
        for (name, token) in &index.registry().boundary_tokens {
            let kind = TokenKind::from_text(index.resolve(*name))
                .filter(|kind| kind.is_boundary() && *kind != TokenKind::Edge)
                .ok_or_else(|| {
                    format!(
                        "{} is a boundary token no text can hold, since it names no boundary kind",
                        index.resolve(*name)
                    )
                })?;
            if let Ok(codepoint) = u32::try_from(token.codepoint) {
                tokens.insert(codepoint, RightToken::of_kind(kind));
            }
        }
        Ok(Self { tokens })
    }

    /// Reads one text's code points into its raw tokens, returning false, with `raw` in no particular state, when a code point is not one a text can hold.
    pub fn read(&self, codepoints: &[u32], raw: &mut Vec<RightToken>) -> bool {
        raw.clear();
        for codepoint in codepoints {
            match self.tokens.get(codepoint) {
                Some(Some(token)) => raw.push(*token),
                _ => return false,
            }
        }
        true
    }
}

/// Reads one line of `settle-texts` input into `out`: code points in hexadecimal separated by spaces, the form the sweep's text lists take. An empty line is a text of no code point. A word that is not hexadecimal digits naming a `u32` is an error naming it; a value that is no code point of the alphabet is the text's refusal, not an error.
pub fn read_codepoints(line: &str, out: &mut Vec<u32>) -> Result<(), String> {
    out.clear();
    for word in line.split(' ').filter(|word| !word.is_empty()) {
        let codepoint = word
            .bytes()
            .all(|byte| byte.is_ascii_hexdigit())
            .then(|| u32::from_str_radix(word, 16).ok())
            .flatten()
            .ok_or_else(|| format!("{word:?} is not a code point in hexadecimal"))?;
        out.push(codepoint);
    }
    Ok(())
}

/// One batch's answer as the walk builds it: the slots spelled so far, each distinct cell's and boundary's index, and the texts' entries.
struct Answer<'i> {
    index: &'i SpecIndex,
    /// The `slots` array's members, comma-separated.
    slots: String,
    count: u32,
    cells: HashMap<CellId, u32>,
    /// The slot of each settled record the walk's pool holds, by its id's index, once a text has reached it.
    by_settled: Vec<Option<u32>>,
    boundaries: HashMap<TokenKind, u32>,
    /// The `texts` array's members, comma-separated.
    texts: String,
    answered: usize,
}

impl<'i> Answer<'i> {
    fn new(index: &'i SpecIndex) -> Self {
        Self {
            index,
            slots: String::new(),
            count: 0,
            cells: HashMap::default(),
            by_settled: Vec::new(),
            boundaries: HashMap::default(),
            texts: String::new(),
            answered: 0,
        }
    }

    fn separate(&mut self) {
        if self.answered > 0 {
            self.texts.push(',');
        }
        self.answered += 1;
    }

    fn refuse(&mut self) {
        self.separate();
        self.texts.push_str("null");
    }

    /// Appends the text `walk` has just settled, whose formed stream is `formed`.
    fn settled(&mut self, walk: &Walk<'_>, formed: &[RightToken]) {
        self.separate();
        self.texts.push('[');
        for (at, (token, settled)) in formed.iter().zip(walk.stream()).enumerate() {
            let slot = match settled {
                Some(id) => {
                    let position = id.index();
                    if position >= self.by_settled.len() {
                        self.by_settled.resize(position + 1, None);
                    }
                    match self.by_settled[position] {
                        Some(slot) => slot,
                        None => {
                            let slot = self.cell_slot(&walk.settled(*id).cell);
                            self.by_settled[position] = Some(slot);
                            slot
                        }
                    }
                }
                None => self.boundary_slot(token.kind()),
            };
            if at > 0 {
                self.texts.push(',');
            }
            let _ = write!(self.texts, "{slot}");
        }
        self.texts.push(']');
    }

    fn cell_slot(&mut self, cell: &CellId) -> u32 {
        if let Some(&slot) = self.cells.get(cell) {
            return slot;
        }
        let spelled = cell_json(self.index, cell);
        let slot = self.push_slot(&spelled);
        self.cells.insert(cell.clone(), slot);
        slot
    }

    fn boundary_slot(&mut self, kind: TokenKind) -> u32 {
        if let Some(&slot) = self.boundaries.get(&kind) {
            return slot;
        }
        let label = cell_label(self.index, &boundary_settled(self.index.vocab(), kind).cell);
        let slot = self.push_slot(&json_string(&label));
        self.boundaries.insert(kind, slot);
        slot
    }

    fn push_slot(&mut self, spelled: &str) -> u32 {
        if self.count > 0 {
            self.slots.push(',');
        }
        self.slots.push_str(spelled);
        self.count += 1;
        self.count - 1
    }

    fn finish(self) -> String {
        format!("{{\"slots\":[{}],\"texts\":[{}]}}", self.slots, self.texts)
    }
}

/// What [`settle_texts`] answered: the answer line, and how many texts it read and refused.
#[derive(Debug)]
pub struct Settlement {
    pub answer: String,
    pub texts: usize,
    pub refused: usize,
}

/// Settles every text of `input`, one a line as [`read_codepoints`] reads it, through `walk`, and returns the answer the module docs lay out. A malformed line, and a formation question the guard cannot answer, are errors naming the line; a code point no text can hold and a window the engine refuses refuse their text alone.
pub fn settle_texts(
    walk: &mut Walk<'_>,
    tokenizer: &Tokenizer,
    input: &str,
) -> Result<Settlement, String> {
    let mut answer = Answer::new(walk.index());
    let mut refused = 0;
    let mut codepoints: Vec<u32> = Vec::new();
    let mut raw: Vec<RightToken> = Vec::new();
    let mut formed: Vec<RightToken> = Vec::new();
    for (number, line) in (1usize..).zip(input.lines()) {
        read_codepoints(line, &mut codepoints)
            .map_err(|error| format!("line {number}: {error}"))?;
        if !tokenizer.read(&codepoints, &mut raw) {
            answer.refuse();
            refused += 1;
            continue;
        }
        walk.form(&raw, &mut formed)
            .map_err(|error| format!("line {number}: {error}"))?;
        if walk.settle_formed(&raw, &formed).is_err() {
            answer.refuse();
            refused += 1;
            continue;
        }
        answer.settled(walk, &formed);
    }
    let texts = answer.answered;
    Ok(Settlement {
        answer: answer.finish(),
        texts,
        refused,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::EngineModes;
    use crate::index::fixtures;
    use crate::model::Sym;
    use crate::replay::alphabet;

    /// Every text of length 1 through `max_length` over the fixture's alphabet, as code points.
    fn texts(index: &SpecIndex, max_length: usize) -> Vec<Vec<u32>> {
        let symbols: Vec<u32> = alphabet(index)
            .expect("the fixture has an alphabet")
            .iter()
            .map(|token| match token.rune() {
                Some(rune) => u32::try_from(
                    crate::replay::codepoint_of(index, rune)
                        .expect("a letter of the alphabet has a code point"),
                )
                .expect("and it is a u32"),
                None => {
                    let (_, boundary) = index
                        .registry()
                        .boundary_tokens
                        .iter()
                        .find(|(name, _)| index.resolve(*name) == token.kind().as_str())
                        .expect("a boundary of the alphabet is a registered token");
                    u32::try_from(boundary.codepoint).expect("a u32")
                }
            })
            .collect();
        let mut out = Vec::new();
        for length in 1..=max_length {
            let exponent = u32::try_from(length).expect("a short text");
            for number in 0..symbols.len().pow(exponent) {
                let mut text = vec![0; length];
                let mut rest = number;
                for slot in (0..length).rev() {
                    text[slot] = symbols[rest % symbols.len()];
                    rest /= symbols.len();
                }
                out.push(text);
            }
        }
        out
    }

    fn input(texts: &[Vec<u32>]) -> String {
        texts
            .iter()
            .map(|text| {
                let words: Vec<String> = text
                    .iter()
                    .map(|codepoint| format!("{codepoint:X}"))
                    .collect();
                words.join(" ") + "\n"
            })
            .collect()
    }

    /// The answer read back into each text's slots spelled out, `None` for a refused text.
    fn spelled(answer: &str) -> Vec<Option<Vec<String>>> {
        let value: serde_json::Value = serde_json::from_str(answer).expect("the answer is JSON");
        let slots: Vec<String> = value["slots"]
            .as_array()
            .expect("a slot list")
            .iter()
            .map(|slot| slot.to_string())
            .collect();
        let distinct: crate::hash::HashSet<&String> = slots.iter().collect();
        assert_eq!(distinct.len(), slots.len(), "each slot is spelled once");
        value["texts"]
            .as_array()
            .expect("a text list")
            .iter()
            .map(|text| {
                text.as_array().map(|positions| {
                    positions
                        .iter()
                        .map(|position| {
                            let position = usize::try_from(position.as_u64().expect("an index"))
                                .expect("a small index");
                            slots[position].clone()
                        })
                        .collect()
                })
            })
            .collect()
    }

    /// The slots a walk of its own gives one text, spelled as the answer spells them, or `None` when the walk refuses it.
    fn walked(walk: &mut Walk<'_>, tokenizer: &Tokenizer, text: &[u32]) -> Option<Vec<String>> {
        let index = walk.index();
        let mut raw = Vec::new();
        let mut formed = Vec::new();
        if !tokenizer.read(text, &mut raw) {
            return None;
        }
        walk.walk_text(&raw, &mut formed).ok()?;
        Some(
            formed
                .iter()
                .zip(walk.stream())
                .map(|(token, settled)| match settled {
                    Some(id) => cell_json(index, &walk.settled(*id).cell),
                    None => json_string(&cell_label(
                        index,
                        &boundary_settled(index.vocab(), token.kind()).cell,
                    )),
                })
                .collect(),
        )
    }

    fn settled(index: &SpecIndex, features: Vec<Sym>, texts: &[Vec<u32>]) -> Settlement {
        let mut walk = Walk::new(index, features, EngineModes::default());
        let tokenizer = Tokenizer::new(index).expect("the fixture's boundaries are boundaries");
        settle_texts(&mut walk, &tokenizer, &input(texts)).expect("the batch settles")
    }

    /// Every text to length four over the mini fixture's alphabet, the space and the ZWNJ among its symbols, settles in one batch to the slots a fresh walk gives it alone, in either configuration the fixture distinguishes, each cell is spelled once, and a boundary is its label.
    #[test]
    fn every_text_settles_to_the_slots_a_walk_of_its_own_gives_it() {
        let index = fixtures::mini();
        let texts = texts(&index, 4);
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        for features in [Vec::new(), vec![fixtures::sym(&index, "ss03")]] {
            let settlement = settled(&index, features.clone(), &texts);
            assert_eq!((settlement.texts, settlement.refused), (texts.len(), 0));
            let answered = spelled(&settlement.answer);
            assert_eq!(answered.len(), texts.len());
            for (text, slots) in texts.iter().zip(&answered) {
                let mut alone = Walk::new(&index, features.clone(), EngineModes::default());
                assert_eq!(slots, &walked(&mut alone, &tokenizer, text), "{text:X?}");
            }
            assert!(
                answered
                    .iter()
                    .flatten()
                    .flatten()
                    .any(|slot| slot == "\"uni200C\"")
            );
            assert!(
                answered
                    .iter()
                    .flatten()
                    .flatten()
                    .any(|slot| slot == "\"space\"")
            );
        }
    }

    /// A code point no registered family or boundary has, and the code point of a registered family the spec does not model, refuse their text alone: the texts around them settle, an empty text to no slot, and the counts say how many were refused.
    #[test]
    fn a_code_point_no_text_can_hold_refuses_its_text_alone() {
        let registry = fixtures::registry(&[
            (
                "heights",
                &fixtures::map(&[("baseline", "0"), ("x-height", "5")]),
            ),
            (
                "boundary_tokens",
                &fixtures::map(&[("space", r#"{"codepoint":32,"splits_runs":true}"#)]),
            ),
            (
                "families",
                &fixtures::map(&[
                    ("qsPea", r#"{"codepoint":58960,"sequence":null}"#),
                    ("qsZoo", r#"{"codepoint":58961,"sequence":null}"#),
                ]),
            ),
        ]);
        let runes = fixtures::map(&[(
            "qsPea",
            &fixtures::rune(
                "qsPea",
                &[(
                    "stances",
                    &fixtures::map(&[("half", &fixtures::stance("half", &[]))]),
                )],
            ),
        )]);
        let index = fixtures::index_of(&fixtures::dump(&runes, &registry));
        let texts = vec![
            vec![0xE650],
            vec![0xE650, 0x41, 0xE650],
            vec![0xE651],
            vec![],
            vec![0xE650, 0x20, 0xE650],
            vec![0x1F600],
        ];
        let settlement = settled(&index, Vec::new(), &texts);
        assert_eq!((settlement.texts, settlement.refused), (6, 3));
        let pea = "[\"qsPea\",\"half\",null,null,[]]".to_owned();
        assert_eq!(
            spelled(&settlement.answer),
            [
                Some(vec![pea.clone()]),
                None,
                None,
                Some(Vec::new()),
                Some(vec![pea.clone(), "\"space\"".to_owned(), pea]),
                None,
            ]
        );
    }

    /// In the fixture where `qsIt` before `qsMay` is ambiguous ([`fixtures::ambiguous_dump`]), a text holding that window is refused, and the texts before and after it in the batch, one of them sharing every other window with it, settle to what a walk of their own gives them.
    #[test]
    fn a_window_the_engine_refuses_refuses_its_text_alone() {
        let index = fixtures::index_of(&fixtures::ambiguous_dump(false));
        let (it, may) = (0xE670, 0xE665);
        let texts = vec![
            vec![it],
            vec![may, it, may],
            vec![it, 0x20, may],
            vec![may, it],
        ];
        let settlement = settled(&index, Vec::new(), &texts);
        assert_eq!((settlement.texts, settlement.refused), (4, 1));
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        let answered = spelled(&settlement.answer);
        assert_eq!(answered[1], None);
        for (text, slots) in texts.iter().zip(&answered) {
            let mut alone = Walk::new(&index, Vec::new(), EngineModes::default());
            assert_eq!(slots, &walked(&mut alone, &tokenizer, text), "{text:X?}");
        }
    }

    /// With the ligature of `qsMay` and `qsIt` modeled, whether it forms before `qsMay` is a question the guard cannot answer, since its trail's window is the ambiguous one. That fails the batch, naming the line, where the same window met in settlement refuses its text alone; a text whose formation the guard can answer, the ligature at the end of the text, settles in a batch of its own.
    #[test]
    fn a_formation_question_the_guard_cannot_answer_fails_the_batch() {
        let index = fixtures::index_of(&fixtures::ambiguous_dump(true));
        let (it, may) = (0xE670, 0xE665);
        let mut walk = Walk::new(&index, Vec::new(), EngineModes::default());
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        let error = settle_texts(
            &mut walk,
            &tokenizer,
            &input(&[vec![it], vec![may, it, may]]),
        )
        .expect_err("the guard cannot answer");
        assert!(
            error.starts_with("line 2: ") && error.contains("E-AMBIGUOUS"),
            "{error}"
        );
        let settlement = settled(&index, Vec::new(), &[vec![may, it]]);
        assert_eq!(
            spelled(&settlement.answer),
            [Some(vec![
                "[\"qsMay_qsIt\",\"joined\",null,null,[]]".to_owned()
            ])]
        );
    }

    /// A word that is not hexadecimal digits is an error naming its line, and a batch of no line answers no text.
    #[test]
    fn a_line_that_is_not_code_points_fails_the_batch_naming_it() {
        let index = fixtures::mini();
        let tokenizer = Tokenizer::new(&index).expect("the fixture's boundaries are boundaries");
        for (input, wanted) in [
            ("E650\nE6x0\n", "line 2: \"E6x0\""),
            ("+E650\n", "line 1: \"+E650\""),
            ("E650\t20\n", "line 1: \"E650\\t20\""),
            ("100000000\n", "line 1: \"100000000\""),
        ] {
            let mut walk = Walk::new(&index, Vec::new(), EngineModes::default());
            let error = settle_texts(&mut walk, &tokenizer, input).expect_err("a malformed line");
            assert!(error.starts_with(wanted), "{error}");
        }
        let mut walk = Walk::new(&index, Vec::new(), EngineModes::default());
        let empty = settle_texts(&mut walk, &tokenizer, "").expect("no text is a batch");
        assert_eq!(empty.answer, "{\"slots\":[],\"texts\":[]}");
    }
}
