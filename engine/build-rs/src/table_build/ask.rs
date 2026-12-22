//! One question put to the kernel ([`ask`]): a process of it that reads what it is given through pipes, writes its answer on stdout, and writes no payload, run as a table build's kernel is ([`super::kernel_run::execute`]), with its limits, its stops and its order of failures. The table gates ([`crate::table_gates`]) and the ligature outgoing check ([`crate::outgoing`]) ask theirs through it.

use std::ffi::OsString;
use std::os::fd::{AsRawFd as _, OwnedFd};
use std::path::Path;

use serde_json::{Map, Value};

use super::Peaks;
use super::kernel_run::{self, Child, Payloads};
use super::request::{Limits, unique_json};
use super::watch::{Failure, Watch};
use crate::kernel_proc::{self, PipeSink, Wake};
use crate::windows_parts::Counts;

pub use super::kernel_run::Input;

/// What is asked, but for its inputs and its arguments.
#[derive(Clone, Copy)]
pub struct Question<'a> {
    pub verb: &'a str,
    pub kernel: &'a Path,
    pub relink_lock: &'a Path,
    pub limits: Limits,
    /// Whether the kernel gives the memory it frees back to the system (`kernel_exec.KERNEL_ALLOCATOR_ENVIRONMENT`).
    pub allocator: bool,
    /// Whether the arguments ask for `[t]` lines on stderr; without them a clean exit writes nothing there.
    pub timings: bool,
    /// Phrases of the stderr of a finding, an exit that is an answer.
    pub findings: &'a [&'a str],
}

/// What the kernel answered.
#[derive(Debug, PartialEq, Eq)]
pub enum Reply {
    /// It exited with a status that is not 0 and one of [`Question::findings`]: its stderr, trimmed.
    Finding(String),
    Answer(Answer),
}

impl Reply {
    /// The answer of a question that names no findings.
    pub fn clean(self) -> Answer {
        match self {
            Self::Answer(answer) => answer,
            Self::Finding(_) => unreachable!("the question names no finding"),
        }
    }
}

/// A clean exit's stdout, `[t]` lines and peaks.
#[derive(Debug, PartialEq, Eq)]
pub struct Answer {
    pub stdout: String,
    pub lines: Vec<String>,
    pub peaks: Peaks,
}

/// Asks the kernel `question` with `arguments`, which is given the path of each of `inputs`, in order, as the kernel opens it (`/dev/fd/<number>`), and returns the words after the verb. `stdin`, when given, is fed to its standard input. Each input goes by its label in a message.
pub fn ask(
    question: Question<'_>,
    inputs: Vec<(String, Input<'_>)>,
    stdin: Option<(String, Input<'_>)>,
    arguments: impl FnOnce(&[String]) -> Vec<String>,
    watch: &Watch,
) -> Result<Reply, Failure> {
    let failed = |error: std::io::Error| Failure::Error(format!("the kernel's pipes: {error}"));
    let wake = Wake::new().map_err(failed)?;
    let mut theirs: Vec<OwnedFd> = Vec::new();
    let mut feeds = Vec::new();
    let mut paths = Vec::new();
    for (label, input) in inputs {
        let (read, write) = kernel_proc::pipe().map_err(failed)?;
        paths.push(format!("/dev/fd/{}", read.as_raw_fd()));
        feeds.push((label, input, PipeSink::new(write, &wake).map_err(failed)?));
        theirs.push(read);
    }
    let stdin = match stdin {
        None => None,
        Some((label, input)) => {
            let (read, write) = kernel_proc::pipe().map_err(failed)?;
            feeds.push((label, input, PipeSink::new(write, &wake).map_err(failed)?));
            Some(read)
        }
    };
    let words = std::iter::once(question.verb.to_owned()).chain(arguments(&paths));
    let child = Child {
        verb: question.verb,
        kernel: question.kernel,
        relink_lock: question.relink_lock,
        binary: None,
        arguments: words.map(OsString::from).collect(),
        allocator: question.allocator,
        stdin,
        theirs,
        feeds,
        wake: &wake,
        limits: question.limits,
        findings: question.findings,
        starting: None,
    };
    let payloads = Payloads {
        configs: &[],
        sources: Vec::new(),
        takers: Vec::new(),
        counts: &Counts::default(),
    };
    let ended = kernel_run::execute(child, payloads, watch)?;
    if let Some(finding) = ended.finding {
        return Ok(Reply::Finding(finding));
    }
    let verb = question.verb;
    let lines = if question.timings {
        kernel_run::timing_lines(verb, &ended.errors)?
    } else if ended.errors.is_empty() {
        Vec::new()
    } else {
        return Err(Failure::Error(format!(
            "the kernel wrote to stderr on a clean {verb} exit: {}",
            ended.errors
        )));
    };
    Ok(Reply::Answer(Answer {
        stdout: String::from_utf8(ended.stdout)
            .map_err(|error| format!("the kernel wrote non-UTF-8 {verb} output: {error}"))?,
        lines,
        peaks: Peaks {
            resident: Some(ended.resident),
            footprint: ended.footprint,
        },
    }))
}

/// The lines of `stdout`, each a JSON object holding exactly `fields` and no key twice. The last must end in its newline, so an answer cut short is refused.
pub fn json_lines(
    verb: &str,
    stdout: &str,
    fields: &[&str],
) -> Result<Vec<Map<String, Value>>, String> {
    if !stdout.is_empty() && !stdout.ends_with('\n') {
        return Err(format!("{verb}'s last line has no end"));
    }
    (1..)
        .zip(stdout.lines())
        .map(|(number, line)| {
            let answer = unique_json(line.as_bytes())
                .map_err(|error| format!("{verb} line {number} is not JSON: {error}"))?;
            match answer {
                Value::Object(members)
                    if members.len() == fields.len()
                        && fields.iter().all(|field| members.contains_key(*field)) =>
                {
                    Ok(members)
                }
                _ => Err(format!(
                    "{verb} line {number} is not a {{{}}} answer",
                    fields.join(", ")
                )),
            }
        })
        .collect()
}

/// The count `members` holds at `field`, an integer that is not negative.
pub fn count_at(verb: &str, members: &Map<String, Value>, field: &str) -> Result<u64, String> {
    let value = &members[field];
    value
        .as_u64()
        .ok_or_else(|| format!("{verb} answered {field}={value}, which is no count"))
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use super::*;

    /// A kernel that exits with more of its standard input to come than a pipe holds breaks the pipe of what feeds it at once, since this process holds no read end of it: the run says what was not read, and does not wait for the grace to say that something holds the pipe.
    #[test]
    fn a_standard_input_nobody_reads_is_told_at_once() {
        let lock = std::env::temp_dir().join(format!("ams-build-ask-{}", std::process::id()));
        let grace = Duration::from_secs(20);
        let question = Question {
            verb: "replay-emitted",
            kernel: Path::new("/usr/bin/true"),
            relink_lock: &lock,
            limits: Limits {
                kernel: grace,
                relink: grace,
                grace,
            },
            allocator: false,
            timings: false,
            findings: &[],
        };
        // More than a pipe holds.
        let rows = vec![b'x'; 1 << 20];
        let stdin = ("the rows".to_owned(), Input::Bytes(&rows));
        let began = Instant::now();
        let asked = ask(
            question,
            Vec::new(),
            Some(stdin),
            |_| Vec::new(),
            &Watch::new(),
        );
        let _ = std::fs::remove_file(&lock);
        assert_eq!(
            asked,
            Err(Failure::Error(
                "the kernel exited 0 on replay-emitted without reading all of the rows".to_owned()
            ))
        );
        assert!(began.elapsed() < grace);
    }
}
