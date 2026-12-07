//! Settling a batch of texts, each under its own configuration, one position at a time, with the kernel in process. Each text's code points are read into raw tokens and formed ([`crate::text`]); each letter of the formed stream is then settled by [`Engine::transition_trace`] against the settled letter before it and the four formed tokens after it, the run edge past the end; and each boundary settles to its boundary without the engine, leaving the next letter a boundary left (the run edge for the first). The Python side's `kernel_exec.settle_sequences` settles a batch the same way through the `settle-cases` subcommand.
//!
//! A text under a configuration that turns on an isolated overlay (a registry feature whose `overlay` is `isolated`, ss10) is not formed and settles nothing, because the font's input substitution replaces every letter with its anchor-free copy before formation: each raw token is an outcome of its own, a letter its rune's default stance with no entry, exit or junction, and a boundary its boundary. A rune's default stance is the first name of its `policy.order`, whether or not a stance has that name, or its first declared stance when the order is empty.
//!
//! One engine serves each configuration, in the modes `settle-cases` runs in: the trace memo on, and the simulated prospect and the shifted follower prefer slots on unless the caller turns them off. A window settles the same through a warm engine as through a cold one, because every memo is a pure cache.
//!
//! A batch fails on its first error, in this order: every overlay text's tokens, in request order; then every other text's tokens and then its formation, text by text in request order; then the positions in waves, the first position of every text before any second one, within a wave the configurations in the order their first text names them, and within a configuration the texts in request order. The errors are the tokenizer's and the guard's ([`crate::text`]), the guard's written `<spec>: <engine message>`; `<spec>: <feature> is a feature this spec never mentions` for the first feature of a configuration, in sorted order, that the spec never names, raised at the configuration's first letter, so a configuration whose texts hold no letter raises none; and a window the engine refuses, with the engine's message as it stands. The guard answers only the questions formation asks, so a spec whose guard cannot answer some question fails only on a text whose formation asks that one; a letterless text, a text whose formation asks none, and a text with a code point no text can hold fail as they would under any guard.

use ams_kernel::engine::{Engine, EngineModes, Slots};
use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use ams_kernel::types::{EDGE, LeftContext, LeftOrdinals, RightToken, TokenKind, TransitionTrace};

use crate::literals::Codepoint;
use crate::text::{Formation, Tokenizer};

/// What one position settled into: a token of the formed stream, or under an isolated overlay a raw token.
#[derive(Clone, Debug)]
pub enum Outcome {
    /// A space, a ZWNJ or a namer dot.
    Boundary(TokenKind),
    /// A letter under an isolated overlay: its rune and the rune's default stance.
    Overlay { rune: Sym, stance: Sym },
    /// A letter the engine settled, with the trace of how.
    Settled(Box<TransitionTrace>),
}

/// One text to settle and the configuration to settle it under, its features sorted with no repeat.
#[derive(Clone, Debug)]
pub struct Request {
    pub codepoints: Vec<Codepoint>,
    pub features: Vec<String>,
}

impl Request {
    /// A request for `codepoints` under `features`, which are sorted and deduplicated here.
    pub fn new(codepoints: Vec<Codepoint>, features: &[String]) -> Self {
        let mut features = features.to_vec();
        features.sort();
        features.dedup();
        Self {
            codepoints,
            features,
        }
    }
}

/// The two settlement modes a caller may turn off, which `kernel_exec.settlement_flags` passes as `--candidacy-prospect` and `--follower-prefer-slots-off`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Modes {
    pub simulated_prospect: bool,
    pub follower_prefer_slots: bool,
}

impl Default for Modes {
    fn default() -> Self {
        Self {
            simulated_prospect: true,
            follower_prefer_slots: true,
        }
    }
}

/// Whether any of the features is registered as an isolated overlay (`model.isolated_overlay_active`).
pub fn isolated_overlay_active(index: &SpecIndex, features: &[String]) -> bool {
    index.registry().features.iter().any(|(name, info)| {
        info.overlay
            .is_some_and(|overlay| index.resolve(overlay) == "isolated")
            && features
                .iter()
                .any(|feature| feature == index.resolve(*name))
    })
}

/// A text being settled: its formed tokens, its configuration, what each position settled into so far, and the left the next position settles against.
struct Sequence {
    tokens: Vec<RightToken>,
    features: Vec<String>,
    outcomes: Vec<Outcome>,
    left: LeftContext,
}

/// The settler over one spec: its tokenizer, its formation, and one engine per configuration, made when a configuration's first letter is settled.
pub struct Settler<'i> {
    index: &'i SpecIndex,
    spec: &'i str,
    modes: Modes,
    tokenizer: Tokenizer<'i>,
    formation: Formation<'i>,
    engines: Vec<(Vec<String>, Engine<'i>)>,
}

impl<'i> Settler<'i> {
    /// A settler over `index`, read from the dump at `spec`, which an unknown feature's message names.
    pub fn new(index: &'i SpecIndex, spec: &'i str, modes: Modes) -> Self {
        Self {
            index,
            spec,
            modes,
            tokenizer: Tokenizer::new(index),
            formation: Formation::new(index),
            engines: Vec::new(),
        }
    }

    /// Each request's outcomes, one per position ([`Outcome`]), in request order; or the first error, in the order the module documentation gives.
    pub fn settle(&mut self, requests: &[Request]) -> Result<Vec<Vec<Outcome>>, String> {
        let mut answers: Vec<Option<Vec<Outcome>>> = vec![None; requests.len()];
        for (answer, request) in answers.iter_mut().zip(requests) {
            if isolated_overlay_active(self.index, &request.features) {
                let tokens = self.tokenizer.tokens(&request.codepoints)?;
                *answer = Some(self.overlay_outcomes(&tokens));
            }
        }
        let mut pending: Vec<(usize, Sequence)> = Vec::new();
        for (position, request) in requests.iter().enumerate() {
            if answers[position].is_some() {
                continue;
            }
            let raw = self.tokenizer.tokens(&request.codepoints)?;
            let tokens = self
                .formation
                .form(&raw)
                .map_err(|error| format!("{}: {error}", self.spec))?;
            pending.push((
                position,
                Sequence {
                    tokens,
                    features: request.features.clone(),
                    outcomes: Vec::new(),
                    left: LeftContext::boundary(TokenKind::Edge),
                },
            ));
        }
        let longest = pending
            .iter()
            .map(|(_, sequence)| sequence.tokens.len())
            .max()
            .unwrap_or(0);
        for at in 0..longest {
            let mut waves: Vec<(Vec<String>, Vec<usize>)> = Vec::new();
            for (slot, (_, sequence)) in pending.iter_mut().enumerate() {
                let Some(&token) = sequence.tokens.get(at) else {
                    continue;
                };
                if token.kind() != TokenKind::Letter {
                    sequence.outcomes.push(Outcome::Boundary(token.kind()));
                    sequence.left = LeftContext::boundary(token.kind());
                    continue;
                }
                match waves
                    .iter_mut()
                    .find(|(features, _)| *features == sequence.features)
                {
                    Some((_, slots)) => slots.push(slot),
                    None => waves.push((sequence.features.clone(), vec![slot])),
                }
            }
            for (features, slots) in waves {
                let engine = self.engine(&features)?;
                for slot in slots {
                    let sequence = &mut pending[slot].1;
                    settle_position(engine, sequence, at)?;
                }
            }
        }
        for (position, sequence) in pending {
            answers[position] = Some(sequence.outcomes);
        }
        Ok(answers
            .into_iter()
            .map(|answer| answer.expect("every request is settled or overlaid"))
            .collect())
    }

    /// The outcomes under an isolated overlay: each letter its rune's default stance, each boundary its boundary.
    fn overlay_outcomes(&self, tokens: &[RightToken]) -> Vec<Outcome> {
        tokens
            .iter()
            .map(|token| match token.rune() {
                Some(rune) => Outcome::Overlay {
                    rune,
                    stance: self
                        .index
                        .default_stance(rune)
                        .expect("a letter token names a modeled rune, which has a stance"),
                },
                None => Outcome::Boundary(token.kind()),
            })
            .collect()
    }

    /// The configuration's engine, made on first use. A feature the spec never interned is an error naming the first such feature in sorted order, as `settle-cases` names it.
    fn engine(&mut self, features: &[String]) -> Result<&mut Engine<'i>, String> {
        if let Some(at) = self.engines.iter().position(|(held, _)| held == features) {
            return Ok(&mut self.engines[at].1);
        }
        let mut symbols = Vec::with_capacity(features.len());
        for feature in features {
            symbols.push(self.index.sym_of(feature).ok_or_else(|| {
                format!(
                    "{}: {feature} is a feature this spec never mentions",
                    self.spec
                )
            })?);
        }
        let engine = Engine::with_modes(
            self.index,
            symbols,
            EngineModes {
                simulated_prospect: self.modes.simulated_prospect,
                follower_prefer_slots: self.modes.follower_prefer_slots,
                trace_memo: true,
                ..EngineModes::default()
            },
        );
        self.engines.push((features.to_vec(), engine));
        Ok(&mut self.engines.last_mut().expect("just pushed").1)
    }
}

/// Settles the letter at `at` against the sequence's left, and makes its settled record the next left.
fn settle_position(
    engine: &mut Engine<'_>,
    sequence: &mut Sequence,
    at: usize,
) -> Result<(), String> {
    let right = |offset: usize| sequence.tokens.get(at + offset).copied().unwrap_or(EDGE);
    let slots = Slots::new(right(1), right(2), right(3), right(4));
    let trace = engine
        .transition_trace(&sequence.left, sequence.tokens[at], slots)
        .map_err(|error| error.message().to_owned())?;
    let index = engine.index();
    let ordinals = LeftOrdinals::of(index, &trace.settled).ok_or_else(|| {
        format!(
            "a letter left settles into a cell of a registered family in a declared stance at a height the spec offers, and {}.{} at {} does not",
            index.resolve(trace.settled.cell.rune),
            index.resolve(trace.settled.cell.stance),
            trace
                .settled
                .junction
                .map_or("none", |junction| index.resolve(junction))
        )
    })?;
    sequence.left = LeftContext::with_ordinals(trace.settled.clone(), ordinals);
    sequence.outcomes.push(Outcome::Settled(Box::new(trace)));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use ams_kernel::index::fixtures;
    use ams_kernel::types::cell_label;

    fn request(values: &[i64], features: &[&str]) -> Request {
        let features: Vec<String> = features
            .iter()
            .map(|feature| (*feature).to_owned())
            .collect();
        Request::new(
            values.iter().copied().map(Codepoint::of).collect(),
            &features,
        )
    }

    fn labels(index: &SpecIndex, outcomes: &[Outcome]) -> Vec<String> {
        outcomes
            .iter()
            .map(|outcome| match outcome {
                Outcome::Boundary(kind) => kind.as_str().to_owned(),
                Outcome::Overlay { rune, stance } => {
                    format!(
                        "{}.{} (overlay)",
                        index.resolve(*rune),
                        index.resolve(*stance)
                    )
                }
                Outcome::Settled(trace) => cell_label(index, &trace.settled.cell),
            })
            .collect()
    }

    /// A text settles each letter against the one before it and resets the left at a boundary, whatever else the batch holds: a batch of texts settles each as it settles alone.
    #[test]
    fn a_batch_settles_each_text_as_it_settles_alone() {
        let index = fixtures::mini();
        let requests = [
            request(&[0xE650, 0xE652, 0x20, 0xE665], &[]),
            request(&[0xE665, 0xE670], &["ss03"]),
            request(&[0xE652], &[]),
        ];
        let mut batch = Settler::new(&index, "spec.json", Modes::default());
        let together = batch.settle(&requests).expect("the fixture settles");
        for (request, outcomes) in requests.iter().zip(&together) {
            let mut alone = Settler::new(&index, "spec.json", Modes::default());
            let single = alone
                .settle(std::slice::from_ref(request))
                .expect("the fixture settles");
            assert_eq!(labels(&index, &single[0]), labels(&index, outcomes));
        }
        assert_eq!(labels(&index, &together[0])[2], "space");
        assert_eq!(together[0].len(), 4);
    }

    /// Under an isolated overlay no ligature forms and nothing settles: each letter is its default stance, and an unknown feature beside the overlay feature is no error.
    #[test]
    fn an_isolated_overlay_settles_nothing() {
        let index = fixtures::index_of(&fixtures::kern_dump(true));
        let mut settler = Settler::new(&index, "spec.json", Modes::default());
        let outcomes = settler
            .settle(&[request(&[0xE670, 0xB7, 0xE652], &["ss10", "ss99"])])
            .expect("the overlay settles nothing");
        assert_eq!(
            labels(&index, &outcomes[0]),
            ["qsIt.sole (overlay)", "namer-dot", "qsTea.full (overlay)"]
        );
        assert!(isolated_overlay_active(&index, &["ss12".to_owned()]));
        assert!(!isolated_overlay_active(&index, &["ss03".to_owned()]));
    }

    /// An unknown feature fails the batch only where a letter settles under it, naming the spec and the first unknown feature in sorted order; a refused window fails with the engine's message.
    #[test]
    fn an_unknown_feature_or_a_refused_window_fails_the_batch() {
        let index = fixtures::mini();
        let mut settler = Settler::new(&index, "spec.json", Modes::default());
        assert!(
            settler
                .settle(&[request(&[0x20, 0x200C], &["zz", "ss99"])])
                .is_ok()
        );
        assert_eq!(
            settler
                .settle(&[request(&[0xE650], &["zz", "ss99"])])
                .expect_err("an unknown feature"),
            "spec.json: ss99 is a feature this spec never mentions"
        );
        let ambiguous = fixtures::index_of(&fixtures::ambiguous_dump(false));
        let mut settler = Settler::new(&ambiguous, "spec.json", Modes::default());
        let refusal = settler
            .settle(&[request(&[0xE670, 0xE665], &[])])
            .expect_err("a refused window");
        assert!(refusal.starts_with("E-AMBIGUOUS"), "{refusal}");
    }

    /// Tokens fail before any window settles, overlay texts first: the overlay text's unknown code point is the error, though a settling text before it in the batch holds another.
    #[test]
    fn tokens_fail_before_settlement_and_overlay_texts_first() {
        let index = fixtures::index_of(&fixtures::kern_dump(true));
        let mut settler = Settler::new(&index, "spec.json", Modes::default());
        assert_eq!(
            settler
                .settle(&[request(&[0x41], &[]), request(&[0x42], &["ss10"])])
                .expect_err("an unregistered code point"),
            "U+0042 is not in the registry"
        );
    }
}
