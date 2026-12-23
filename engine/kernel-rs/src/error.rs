//! The crate's error types. An [`IngestError`] means a dump could not be read, and the run stops. A [`SettleError`] is the outcome for one window that does not settle, and callers record it as a value. A [`CheckError`] is how a check of built tables ends when it does not pass.

use std::fmt;

/// How a check of built tables ends when it does not pass, which the binary tells apart by its exit status.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CheckError {
    /// The check ran and found fault with the tables: they answer some window otherwise than they should, or the engine refuses a window they are to answer.
    Finding(String),
    /// The check could not run to its end, so it says nothing of the tables.
    Error(String),
}

impl CheckError {
    /// The same end, its message under `name`, the file or the configuration it is about.
    #[must_use]
    pub fn under(self, name: &str) -> Self {
        match self {
            Self::Finding(message) => Self::Finding(format!("{name}: {message}")),
            Self::Error(message) => Self::Error(format!("{name}: {message}")),
        }
    }
}

#[cfg(test)]
impl CheckError {
    /// The message of an end a test expects to be a finding.
    pub fn finding(self) -> String {
        match self {
            Self::Finding(message) => message,
            Self::Error(message) => panic!("not a finding: {message}"),
        }
    }
}

impl From<String> for CheckError {
    fn from(message: String) -> Self {
        Self::Error(message)
    }
}

impl fmt::Display for CheckError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (Self::Finding(message) | Self::Error(message)) = self;
        formatter.write_str(message)
    }
}

/// A dump this build cannot read: bad JSON, a wrong format marker, a record whose fields are not the ones `engine/pipeline/model.py` declares, a value of the wrong JSON type, or a number that is not an integer inside `i64`. The path names where in the tree the error was found, and prints with the innermost step last.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct IngestError {
    message: String,
    path: Vec<String>,
}

impl IngestError {
    /// An error with no path yet. Callers add the path on the way out with [`IngestError::at`].
    pub fn new(message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            path: Vec::new(),
        }
    }

    /// Adds one enclosing step (a field name, a mapping key, or an array index) as the error propagates outward.
    #[must_use]
    pub fn at(mut self, step: impl Into<String>) -> Self {
        self.path.push(step.into());
        self
    }

    /// The message without the path.
    pub fn message(&self) -> &str {
        &self.message
    }
}

impl fmt::Display for IngestError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.path.is_empty() {
            return write!(formatter, "{}", self.message);
        }
        let steps: Vec<&str> = self.path.iter().rev().map(String::as_str).collect();
        write!(formatter, "at {}: {}", steps.join("."), self.message)
    }
}

impl std::error::Error for IngestError {}

/// The error settlement returns for a window that does not settle.
///
/// [`crate::cases`] and [`crate::fiber`] read the variant through [`SettleError::kind`] and sort it into three outcomes: E-INCOMPARABLE, E-AMBIGUOUS, and unreachable, which covers E-UNACCEPTED-EXIT, [`SettleError::NoCandidate`] and [`SettleError::Plain`]. `cases` writes these as the buckets `E-INCOMPARABLE`, `E-AMBIGUOUS`, and `E-UNREACHABLE`, which `settle.SettleError.bucket` carries on the Python side. [`crate::liveness`] sorts the variants into two outcomes: a raise (E-INCOMPARABLE or E-AMBIGUOUS) and unreachable. The enumeration alone tells the plain error from the rest: over the table `every-set` it passes over a window no text holds that raises any other ([`crate::fixpoint`]).
///
/// The variants share one type so a caller can catch them all in one arm, as the simulated prospect's fallback in [`crate::engine`] does.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum SettleError {
    /// E-INCOMPARABLE, raised in four ways. Prefer records gathered at the two junction positions, the letter's own and its follower's, match the window and demand different outcomes, whatever their specificity, and no `resolve:` on either record's rune that names the other record in `against:` matches the window (at a doubled letter both records are one rune's, and the resolve that names the follower position's record is that rune's own); the message ends in a paste-ready `resolve:` stub for each pair that has none, and this is the only conflict a resolve settles (`Engine::apply_resolution` in [`crate::engine`]). Extend records, or contract records, of one rune co-match the window with equal or non-nested conditions and different demands ([`crate::specificity::pick_most_specific`]); that path never reads resolves, so the message tells the author to edit the records. An extend record and a contract record that both apply to one side bind it to different drawings (`adjustment_tokens` in [`crate::engine`]), and the message again tells the author to edit the records. Resolve records raise it themselves when two resolves that match for one pair pick differently, when a matching resolve's `pick:` admits no surviving candidate, or when the picks of all that apply leave none in common.
    Incomparable(String),
    /// E-AMBIGUOUS: prefer records gathered at the same junction position match the window and favor no cell in common, two of them or several together, and specificity leaves their order open. The engine raises it in the round where they stand, before that round consults any `resolve:` record, so no resolve settles it; the author edits the prefers instead, narrowing one's `when:` so the conditions nest or no longer overlap, making them demand the same outcome, or removing one.
    Ambiguous(String),
    /// E-UNACCEPTED-EXIT: the left neighbor committed an exit that this letter has no cell to accept. Where the second letter past this one is what closed the entry, the message names it and the edits that settle the window; otherwise it says the lookahead closure should have prevented the commitment (`Engine::unaccepted_exit_message` in [`crate::engine`]). Raised beneath a simulated prospect's replay, whose fallback discards it unread, it carries no text (`Engine::prospect_uncached` in [`crate::engine`]).
    UnacceptedExit(String),
    /// The letter has no candidate cell in this window, though nothing on its left committed an exit to it: the records refuse every one.
    NoCandidate(String),
    /// Any other window that does not settle: a spec defect found during settlement.
    Plain(String),
}

/// The variant of a [`SettleError`] without its message, so outcomes can be counted, compared, and used as map keys.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum SettleErrorKind {
    Incomparable,
    Ambiguous,
    UnacceptedExit,
    NoCandidate,
    Plain,
}

impl SettleError {
    /// Which of the five outcomes this is.
    pub fn kind(&self) -> SettleErrorKind {
        match self {
            Self::Incomparable(_) => SettleErrorKind::Incomparable,
            Self::Ambiguous(_) => SettleErrorKind::Ambiguous,
            Self::UnacceptedExit(_) => SettleErrorKind::UnacceptedExit,
            Self::NoCandidate(_) => SettleErrorKind::NoCandidate,
            Self::Plain(_) => SettleErrorKind::Plain,
        }
    }

    /// The message this outcome carries.
    pub fn message(&self) -> &str {
        match self {
            Self::Incomparable(message)
            | Self::Ambiguous(message)
            | Self::UnacceptedExit(message)
            | Self::NoCandidate(message)
            | Self::Plain(message) => message,
        }
    }
}

impl fmt::Display for SettleError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.message())
    }
}

impl std::error::Error for SettleError {}

#[cfg(test)]
mod tests {
    use crate::hash::HashMap;

    use super::*;

    fn one_of_each() -> [SettleError; 5] {
        [
            SettleError::Incomparable("neither dominates".to_owned()),
            SettleError::Ambiguous("two left standing".to_owned()),
            SettleError::UnacceptedExit("nothing to settle into".to_owned()),
            SettleError::NoCandidate("nowhere to stand".to_owned()),
            SettleError::Plain("will not settle".to_owned()),
        ]
    }

    #[test]
    fn the_five_outcomes_have_five_distinct_kinds() {
        let kinds: Vec<SettleErrorKind> = one_of_each().iter().map(SettleError::kind).collect();
        assert_eq!(
            kinds,
            [
                SettleErrorKind::Incomparable,
                SettleErrorKind::Ambiguous,
                SettleErrorKind::UnacceptedExit,
                SettleErrorKind::NoCandidate,
                SettleErrorKind::Plain,
            ]
        );
        for (position, kind) in kinds.iter().enumerate() {
            for other in &kinds[position + 1..] {
                assert_ne!(kind, other);
            }
        }
    }

    #[test]
    fn a_kind_keys_a_map_and_survives_the_message_changing() {
        let mut tally: HashMap<SettleErrorKind, usize> = HashMap::default();
        for outcome in one_of_each() {
            *tally.entry(outcome.kind()).or_default() += 1;
        }
        *tally
            .entry(SettleError::Ambiguous("a different sentence".to_owned()).kind())
            .or_default() += 1;
        assert_eq!(tally.len(), 5);
        assert_eq!(tally[&SettleErrorKind::Ambiguous], 2);
        assert_eq!(tally[&SettleErrorKind::UnacceptedExit], 1);
    }

    #[test]
    fn an_outcome_keeps_its_message() {
        let outcome = SettleError::Incomparable("neither dominates".to_owned());
        assert_eq!(outcome.message(), "neither dominates");
        assert_eq!(outcome.to_string(), "neither dominates");
    }

    #[test]
    fn an_ingest_error_prints_the_path_it_was_found_at() {
        let error = IngestError::new("expected an integer, got a string")
            .at("y_offset")
            .at("bitmap")
            .at("deep")
            .at("stances")
            .at("qsZoo")
            .at("runes");
        assert_eq!(
            error.to_string(),
            "at runes.qsZoo.stances.deep.bitmap.y_offset: expected an integer, got a string"
        );
        assert_eq!(error.message(), "expected an integer, got a string");
        assert_eq!(IngestError::new("bare").to_string(), "bare");
    }
}
