//! One process of the kernel ([`execute`]), and the one a table build runs, `ams-kernel build-tables` ([`run`]), as `kernel_exec.build_table_files` runs it under `kernel_exec.stream_payloads`: spawned under its relink lock, the spec dump and every prior part fed to it through pipes it inherits, each configuration's window payload taken from a pipe as it writes it ([`Taker`]), its stdout and stderr drained, its exit waited for, its peaks read and its answer held to what was asked.
//!
//! **The pipes.** Each input is a pipe whose read end the kernel opens as `/dev/fd/<number>`, with a thread of this process writing it; each payload is a pipe whose write end the kernel opens so, with a thread reading it. Nothing goes through the disk. This process closes its copies of the kernel's ends right after the spawn, so a feeder meets a broken pipe when the kernel exits early and a payload ends when it exits. A feeder whose pipe breaks ends quietly, since the kernel's exit says why; after an exit of 0 a broken pipe fails the run, since some of that input had not gone into the pipe when the kernel closed it. That is all a feeder can tell: an input that fits in what the pipe holds is written whole whether or not the kernel reads it, so what the kernel did with its inputs is for its answer to show.
//!
//! **The waits.** The calling thread waits for all of it at once, by the events the other threads send, and every wait for the kernel, for its pipes and for the relink lock has a limit ([`Limits`]). What the system does for the run itself has none: a read of a regular file, which every table file and the relink lock must be ([`crate::tables::open_regular`], [`relink_shared`]), and the start of the kernel's process, which holds up no stop ([`Watch::start_child`]). The kernel has [`Limits::kernel`] to exit, and [`Limits::grace`] once it has closed its stdout and its stderr, so one that closes its pipes and stays alive does not hold the run. Past either it is killed. Once it has exited its pipes have the grace to end, since another process may hold them open, and then every thread still waiting on one is woken and gives up ([`Wake`]). A killed kernel that does not exit within the grace, or a thread that does not end once woken, ends this process with a message ([`Watch::abandon`]): nothing else would return. A panic of the calling thread while the kernel runs kills it and wakes every thread at once, before anything joins them, and they have the same grace ([`put_down`]).
//!
//! **What ends it early.** A stop signal kills the kernel and wakes every thread ([`Watch`]). A payload's reader or a feeder that fails (a full disk, a payload that is not one) kills the kernel, where `kernel_exec` leaves it to meet its broken pipe: the build is lost either way, and the kernel holds gigabytes. The kill waits a moment ([`SETTLES`]), since a kernel that is ending by itself fails its readers too, and its own exit says more.
//!
//! **Which failure is told.** A stop, before anything else. Then a wait for the kernel or a reap of it that failed, by its cause, after which no signal is sent to its pid. Then an exit of the kernel's own that is not 0, with its stderr, and beside it the first reader or feeder that failed, which may be its cause (a pipe the kernel found closed) or its effect (a payload it cut short). Then what the kernel was killed for, with what it had written on stderr. After a clean exit: a feeder that failed, an input whose pipe broke, a reader that failed, a line on stderr that is no `[t]` line, and an answer that is not what was asked ([`parse_answer`]). A verb may name phrases of a finding, an answer the kernel gives by an exit that is not 0 ([`Child::findings`]): such an exit is no failure, unless the run killed the kernel or a feeder failed, since what the kernel found is then of an input cut short. A phrase that stands in an argument, a directory's name say, is no finding where the kernel's message repeats that argument ([`finds`]).

use std::ffi::OsString;
use std::io::{BufReader, Read as _, Write as _};
use std::os::fd::{AsFd as _, AsRawFd as _, BorrowedFd, OwnedFd};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender, channel};
use std::time::{Duration, Instant};

use serde_json::Value;

use super::request::{Limits, is_sha256, unique_json};
use super::watch::{Failure, Watch};
use crate::kernel_proc::{self, PipeSink, PipeSource, Shared, Wake};
use crate::windows_parts::{self, Counts, GzReader, Head, Route, Taken};

/// `kernel_exec.KERNEL_ALLOCATOR_ENVIRONMENT`, which macOS's allocator reads: the kernel gives the tables it outgrows back to the system as it frees them.
const ALLOCATOR: (&str, &str) = ("MallocLargeCache", "0");
/// What a pipe's reader or writer moves at once: the most a pipe holds on macOS.
const CHUNK: usize = 1 << 16;
/// How often a held relink lock is asked for again.
const RELINK_POLL: Duration = Duration::from_millis(20);
/// How long two ends that may have one cause are given to be told apart: a kernel's own exit from a reader's failure before the kernel is killed for it, and a stop signal, which a terminal sends the whole process group, from a kernel that ended by it.
const SETTLES: Duration = Duration::from_millis(100);
/// How often a kernel killed with nothing waiting for its exit is looked at.
const REAP_POLL: Duration = Duration::from_millis(5);
/// What a run says that ends its process since a killed kernel stays, and since a thread does.
const UNKILLED: &str = "the kernel does not end though it was killed";
const UNENDED: &str = "a thread of the run does not end";

/// What takes one configuration's payload.
pub enum Taker<'r> {
    /// A stamped build's: the head line and the rows go where the route says ([`windows_parts::take_windows`]).
    Route(&'r mut Route),
    /// An unstamped build's, which keeps the head line and drops the rest.
    Head,
}

/// What the run is asked for.
pub struct Call<'a> {
    pub kernel: &'a Path,
    pub relink_lock: &'a Path,
    /// The SHA-256 the binary must have, when the build's key names one.
    pub binary: Option<&'a str>,
    /// The spec dump.
    pub spec: &'a [u8],
    pub directory: &'a Path,
    pub configs: &'a [String],
    /// The stamp the kernel writes into every head line.
    pub inputs: &'a str,
    pub threads: u64,
    pub scratch_beside_default: u64,
    pub modes: &'a [String],
    pub limits: Limits,
    /// Run just before the kernel starts ([`Child::starting`]).
    pub starting: &'a dyn Fn() -> Result<(), String>,
}

/// One configuration's answer: its table digest and the bytes the kernel wrote of its payload.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Answered {
    pub digest: String,
    pub windows_bytes: u64,
}

/// What a clean run came to, `answers` and `taken` in the order the configurations were asked for.
#[derive(Debug)]
pub struct Ran {
    pub answers: Vec<Answered>,
    pub taken: Vec<Taken>,
    /// The `[t]` lines the kernel wrote.
    pub timings: Vec<String>,
    pub resident: u64,
    pub footprint: Option<u64>,
}

enum Event {
    Stop,
    Exited(Result<(), String>),
    Stdout(std::io::Result<Vec<u8>>),
    Stderr(std::io::Result<Vec<u8>>),
    /// The payload of the configuration at this place.
    Taken(usize, Result<Taken, String>),
    /// The input this names, and whether all of it went into the pipe.
    Fed(String, Result<bool, String>),
}

/// An input the kernel reads through a pipe.
pub enum Input<'a> {
    Bytes(&'a [u8]),
    /// What a gzip file unpacks to, all of it.
    Whole(std::fs::File),
    /// The rows of one part of a windows head, the lines before them checked and left out.
    Part {
        head: Box<Head>,
        number: usize,
        handle: std::fs::File,
    },
}

/// Waits for the relink lock at `path`, shared, as long as `limit` allows. Anything there but a regular file is refused before each try, since opening a pipe to write it waits for a reader.
pub fn relink_shared(path: &Path, limit: Duration, watch: &Watch) -> Result<Shared, Failure> {
    let deadline = Instant::now() + limit;
    loop {
        if std::fs::metadata(path).is_ok_and(|found| !found.is_file()) {
            return Err(format!("{}: not a regular file", path.display()).into());
        }
        if let Some(held) = kernel_proc::try_shared(path)? {
            return Ok(held);
        }
        watch.check()?;
        if Instant::now() >= deadline {
            return Err(Failure::Error(format!(
                "a build of the kernel has held {} for {} seconds",
                path.display(),
                limit.as_secs_f64()
            )));
        }
        std::thread::sleep(RELINK_POLL);
    }
}

/// `kernel_exec._no_binary`.
fn no_binary(kernel: &Path) -> Failure {
    Failure::Error(format!(
        "no kernel binary at {} — run `make kernel-build` first, or let the caller's cargo_build() build it",
        kernel.display()
    ))
}

/// Holds the binary at `kernel` to the SHA-256 the build's key names, `None` for a build with no key. The caller holds the relink lock.
pub fn check_binary(kernel: &Path, binary: Option<&str>) -> Result<(), Failure> {
    let Some(binary) = binary else {
        return Ok(());
    };
    let found = windows_parts::file_sha256(kernel).map_err(|error| {
        if error.is_missing() {
            no_binary(kernel)
        } else {
            Failure::Error(error.to_string())
        }
    })?;
    if found == binary {
        return Ok(());
    }
    Err(Failure::Error(format!(
        "{} hashes to {found}, where the build's key names the binary {binary}: it was built again since the key was taken",
        kernel.display()
    )))
}

/// Feeds one input to the kernel's pipe, and returns whether all of it went in, read there or not: a broken pipe is an answer and any other refusal an error.
fn feed(input: Input<'_>, sink: &mut PipeSink<'_>) -> Result<bool, String> {
    let taken = |written: std::io::Result<()>| match written {
        Ok(()) => Ok(true),
        Err(error) if error.kind() == std::io::ErrorKind::BrokenPipe => Ok(false),
        Err(error) => Err(error.to_string()),
    };
    match input {
        Input::Bytes(bytes) => taken(sink.write_all(bytes)),
        Input::Whole(handle) => {
            let mut stream = BufReader::with_capacity(CHUNK, GzReader::new(handle));
            feed_rest(&mut stream, |held| taken(sink.write_all(held)))
        }
        Input::Part {
            head,
            number,
            handle,
        } => {
            let name = head
                .parts()
                .nth(number)
                .map_or_else(String::new, |part| part.name.clone());
            let mut stream = BufReader::with_capacity(CHUNK, GzReader::new(handle));
            windows_parts::strip_header(&mut stream, &head, number, &name)
                .map_err(|error| error.to_string())?;
            feed_rest(&mut stream, |held| taken(sink.write_all(held)))
        }
    }
}

/// Hands everything `stream` still holds to `give`, until it is refused.
fn feed_rest(
    stream: &mut impl std::io::BufRead,
    mut give: impl FnMut(&[u8]) -> Result<bool, String>,
) -> Result<bool, String> {
    loop {
        let held = match stream.fill_buf() {
            Ok(held) => held,
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error.to_string()),
        };
        if held.is_empty() {
            return Ok(true);
        }
        if !give(held)? {
            return Ok(false);
        }
        let count = held.len();
        stream.consume(count);
    }
}

/// Reads a payload whose rows are not kept: its head line, and how many bytes it held.
fn take_head(source: &mut impl std::io::BufRead) -> std::io::Result<Taken> {
    let mut head = Vec::new();
    let mut received = source.read_until(b'\n', &mut head)? as u64;
    loop {
        let count = match source.fill_buf() {
            Ok(held) => held.len(),
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(error) => return Err(error),
        };
        if count == 0 {
            return Ok(Taken { head, received });
        }
        received += count as u64;
        source.consume(count);
    }
}

/// `work`'s outcome, a panic in it as an error.
fn caught<T>(work: impl FnOnce() -> Result<T, String>) -> Result<T, String> {
    catch_unwind(AssertUnwindSafe(work)).unwrap_or_else(|_| Err("its thread panicked".to_owned()))
}

/// Why the run killed the kernel.
enum Killed {
    /// Something of the run's own failed.
    For(String),
    /// It ran past its limit.
    Late(String),
}

/// What the wait for the kernel gathered.
#[derive(Default)]
struct Gathered {
    exited: Option<(i32, u64, Option<u64>)>,
    stdout: Option<Vec<u8>>,
    stderr: Option<Vec<u8>>,
    taken: Vec<Option<Taken>>,
    killed: Option<Killed>,
    /// The first failure of a stream, a feeder and a reader, in that order.
    failures: [Option<String>; 3],
    broken: Vec<String>,
}

impl Gathered {
    fn fail(&mut self, kind: usize, message: String) {
        self.failures[kind].get_or_insert(message);
    }
}

/// A process of the kernel, ready to start.
pub struct Child<'a, 'w> {
    pub verb: &'a str,
    pub kernel: &'a Path,
    pub relink_lock: &'a Path,
    /// The SHA-256 the binary must have, when something names one.
    pub binary: Option<&'a str>,
    pub arguments: Vec<OsString>,
    /// Whether it runs under [`ALLOCATOR`].
    pub allocator: bool,
    /// Its standard input, which is empty without one.
    pub stdin: Option<OwnedFd>,
    /// Its ends of the pipes its arguments name.
    pub theirs: Vec<OwnedFd>,
    /// What is written into each pipe it reads, its standard input among them.
    pub feeds: Vec<(String, Input<'a>, PipeSink<'w>)>,
    pub wake: &'w Wake,
    pub limits: Limits,
    /// Phrases of the stderr of an exit that is not 0 which make it an answer ([`Ended::finding`]).
    pub findings: &'a [&'a str],
    /// Run once the child's binary is checked and its lock held, just before it starts; an error starts nothing.
    pub starting: Option<&'a dyn Fn() -> Result<(), String>>,
}

/// The payloads a child writes into pipes: each one's configuration, its pipe and what takes it.
pub struct Payloads<'a, 'r, 'w> {
    pub configs: &'a [String],
    pub sources: Vec<PipeSource<'w>>,
    pub takers: Vec<Taker<'r>>,
    pub counts: &'a Counts,
}

/// How a child ended that nothing went wrong with.
pub struct Ended {
    /// What it found, its stderr, when it exited with a status that is not 0 and one of [`Child::findings`].
    pub finding: Option<String>,
    pub stdout: Vec<u8>,
    /// Its stderr, trimmed.
    pub errors: String,
    /// Each payload that was taken; every one is after a clean exit.
    taken: Vec<Option<Taken>>,
    pub resident: u64,
    pub footprint: Option<u64>,
}

/// Runs the kernel over `call`, each payload taken by its place in `takers`, and returns what it answered once everything it was given and wrote is accounted for. The routes among `takers` are left for the caller to commit or give up.
pub fn run(
    call: &Call<'_>,
    takers: Vec<Taker<'_>>,
    counts: &Counts,
    watch: &Watch,
) -> Result<Ran, Failure> {
    let failed = |error: std::io::Error| Failure::Error(format!("the kernel's pipes: {error}"));
    let wake = Wake::new().map_err(failed)?;
    let mut inputs = vec![("spec".to_owned(), None, Input::Bytes(call.spec))];
    let mut takers = takers;
    for (taker, config) in takers.iter_mut().zip(call.configs) {
        let Taker::Route(route) = taker else {
            continue;
        };
        let (Some(opened), Some(prior)) = (route.opened.take(), &route.prior) else {
            continue;
        };
        for (number, (handle, part)) in opened.handles.into_iter().zip(prior.parts()).enumerate() {
            let input = Input::Part {
                head: Box::new(prior.clone()),
                number,
                handle,
            };
            inputs.push((part.name.clone(), Some((config, part.rows)), input));
        }
    }
    // The kernel's ends, open until it is spawned, and this process's.
    let mut theirs: Vec<OwnedFd> = Vec::new();
    let mut feeds = Vec::new();
    let mut previous: Vec<(&String, String)> = Vec::new();
    let mut arguments: Vec<OsString> = Vec::new();
    for (label, part, input) in inputs {
        let (read, write) = kernel_proc::pipe().map_err(failed)?;
        let path = format!("/dev/fd/{}", read.as_raw_fd());
        match part {
            None => {
                arguments.extend(["build-tables".into(), path.into(), call.directory.into()]);
            }
            Some((config, rows)) => match previous.last_mut() {
                Some((held, parts)) if *held == config => {
                    parts.push_str(&format!(",{path}:{rows}"));
                }
                _ => previous.push((config, format!("{path}:{rows}"))),
            },
        }
        feeds.push((label, input, PipeSink::new(write, &wake).map_err(failed)?));
        theirs.push(read);
    }
    arguments.push(format!("--configs={}", call.configs.join(",")).into());
    arguments.push(format!("--inputs={}", call.inputs).into());
    arguments.push(format!("--threads={}", call.threads).into());
    arguments.extend(call.modes.iter().map(OsString::from));
    for (config, parts) in previous {
        arguments.push(format!("--previous={config}={parts}").into());
    }
    let mut sources = Vec::new();
    for config in call.configs {
        let (read, write) = kernel_proc::pipe().map_err(failed)?;
        arguments.push(format!("--windows={config}=/dev/fd/{}", write.as_raw_fd()).into());
        sources.push(PipeSource::new(read, &wake));
        theirs.push(write);
    }
    if call.scratch_beside_default > 0 {
        let count = call.scratch_beside_default;
        arguments.push(format!("--scratch-beside-default={count}").into());
    }
    arguments.push("--timings".into());
    let child = Child {
        verb: "build-tables",
        kernel: call.kernel,
        relink_lock: call.relink_lock,
        binary: call.binary,
        arguments,
        allocator: true,
        stdin: None,
        theirs,
        feeds,
        wake: &wake,
        limits: call.limits,
        findings: &[],
        starting: Some(call.starting),
    };
    let payloads = Payloads {
        configs: call.configs,
        sources,
        takers,
        counts,
    };
    let ended = execute(child, payloads, watch)?;
    let timings = timing_lines("build-tables", &ended.errors)?;
    let answers = parse_answer(&ended.stdout, call.configs)?;
    let taken: Option<Vec<Taken>> = ended.taken.into_iter().collect();
    let taken =
        taken.ok_or_else(|| Failure::Error("a payload's reader told nothing".to_owned()))?;
    for ((config, answer), taken) in call.configs.iter().zip(&answers).zip(&taken) {
        if taken.received != answer.windows_bytes {
            return Err(Failure::Error(format!(
                "{config}: the window payload's reader received {} bytes where the crate wrote {}",
                taken.received, answer.windows_bytes
            )));
        }
    }
    Ok(Ran {
        answers,
        taken,
        timings,
        resident: ended.resident,
        footprint: ended.footprint,
    })
}

/// Starts `child` under its relink lock, waits for it with everything it is given and writes, as the module docstring says, and returns how it ended once all of it is accounted for.
pub fn execute(
    child: Child<'_, '_>,
    payloads: Payloads<'_, '_, '_>,
    watch: &Watch,
) -> Result<Ended, Failure> {
    let Child {
        verb,
        kernel,
        relink_lock,
        binary,
        arguments,
        allocator,
        stdin,
        theirs,
        feeds,
        wake,
        limits,
        findings,
        starting,
    } = child;
    let Payloads {
        configs,
        sources,
        takers,
        counts,
    } = payloads;
    let (events, arrived) = channel();
    let mut command = Command::new(kernel);
    command
        .args(&arguments)
        .stdin(stdin.map_or_else(Stdio::null, Stdio::from))
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if allocator && cfg!(target_os = "macos") {
        command.env(ALLOCATOR.0, ALLOCATOR.1);
    }
    #[cfg(test)]
    hook::reached(hook::Moment::Locking);
    let relink = relink_shared(relink_lock, limits.relink, watch)?;
    check_binary(kernel, binary)?;
    let stopped = events.clone();
    let (pid, (stdout, stderr)) = watch.start_child(
        move |_| {
            let _ = stopped.send(Event::Stop);
        },
        || {
            #[cfg(test)]
            hook::reached(hook::Moment::Spawning);
            if let Some(starting) = starting {
                starting().map_err(Failure::Error)?;
            }
            let ends: Vec<BorrowedFd<'_>> = theirs.iter().map(|end| end.as_fd()).collect();
            #[allow(clippy::zombie_processes)]
            // the child is reaped by its pid, once its exit is seen
            let mut child = kernel_proc::spawn(&mut command, &ends).map_err(|error| {
                if error.kind() == std::io::ErrorKind::NotFound {
                    no_binary(kernel)
                } else {
                    Failure::Error(format!("{}: {error}", kernel.display()))
                }
            })?;
            let streams = (child.stdout.take(), child.stderr.take());
            Ok((child.id(), streams))
        },
    )?;
    drop(relink);
    drop(theirs);
    // It holds the read end of the child's standard input, which would keep a feeder from the broken pipe of a child that has exited.
    drop(command);
    let (Some(stdout), Some(stderr)) = (stdout, stderr) else {
        unreachable!("both streams are piped")
    };
    let gathered = std::thread::scope(|scope| {
        let started = AssertUnwindSafe(|| {
            // Dropped as this ends, a panic included, so [`put_down`] can tell when every thread has.
            let events = events;
            let send = |events: &Sender<Event>, event: Event| {
                let _ = events.send(event);
            };
            let exits = events.clone();
            scope.spawn(move || send(&exits, Event::Exited(watch.wait_child(pid))));
            for (end, event) in [
                (OwnedFd::from(stdout), Event::Stdout as fn(_) -> Event),
                (OwnedFd::from(stderr), Event::Stderr),
            ] {
                let events = events.clone();
                let mut source = PipeSource::new(end, wake);
                scope.spawn(move || {
                    let mut bytes = Vec::new();
                    let read = source.read_to_end(&mut bytes).map(|_| bytes);
                    send(&events, event(read));
                });
            }
            let waited_for = sources.len() + feeds.len() + 3;
            for (place, (source, taker)) in sources.into_iter().zip(takers).enumerate() {
                let events = events.clone();
                scope.spawn(move || {
                    let taken = caught(|| {
                        // The pipe closes before the outcome is told, so a kernel still writing it meets a broken pipe.
                        let mut source = BufReader::with_capacity(CHUNK, source);
                        match taker {
                            Taker::Route(route) => {
                                windows_parts::take_windows(&mut source, route, counts)
                                    .map_err(|error| error.to_string())
                            }
                            Taker::Head => {
                                take_head(&mut source).map_err(|error| error.to_string())
                            }
                        }
                    });
                    send(&events, Event::Taken(place, taken));
                });
            }
            for (label, input, mut sink) in feeds {
                let events = events.clone();
                scope.spawn(move || {
                    let fed = caught(|| feed(input, &mut sink));
                    drop(sink);
                    send(&events, Event::Fed(label, fed));
                });
            }
            gather(&arrived, waited_for, configs, &limits, wake, watch)
        });
        catch_unwind(started).inspect_err(|_| {
            // The scope joins every thread that started, with no limit, once this returns.
            if let Err(why) = put_down(&arrived, limits.grace, wake, watch) {
                watch.abandon(why);
            }
        })
    });
    watch.quiet();
    watch.check()?;
    let arguments: Vec<String> = std::iter::once(kernel.display().to_string())
        .chain(
            arguments
                .iter()
                .map(|argument| argument.to_string_lossy().into_owned()),
        )
        .collect();
    let gathered =
        gathered.map_err(|_| Failure::Error("the wait for the kernel panicked".to_owned()))?;
    came_to(gathered, verb, findings, &arguments, watch)
}

/// Ends the kernel and the threads of a run whose calling thread panicked before its wait was over: kills the kernel, wakes every thread, and returns once each has ended and the kernel is reaped, or after `grace` with what has not ended.
fn put_down(
    arrived: &Receiver<Event>,
    grace: Duration,
    wake: &Wake,
    watch: &Watch,
) -> Result<(), &'static str> {
    let deadline = Instant::now() + grace;
    watch.kill_child();
    wake.wake();
    // The caller a stop tells holds a sender too, and each thread holds one to its end.
    watch.quiet();
    let left = || deadline.saturating_duration_since(Instant::now());
    let ended = loop {
        match arrived.recv_timeout(left()) {
            Ok(_) => {}
            Err(RecvTimeoutError::Disconnected) => break true,
            Err(RecvTimeoutError::Timeout) => break false,
        }
    };
    // The thread that waits for the exit may be the one that did not start, so the reap is tried until it finds one.
    while watch.has_child() {
        if watch.reap_child().is_ok() {
            break;
        }
        if left().is_zero() {
            return Err(UNKILLED);
        }
        std::thread::sleep(REAP_POLL);
    }
    if ended { Ok(()) } else { Err(UNENDED) }
}

/// Whether `errors`, a kernel's stderr, holds one of `findings` outside what it repeats of `arguments`: a word of the command line, or the value after a flag's `=`, as it stands or as Rust quotes it.
fn finds(errors: &str, findings: &[&str], arguments: &[String]) -> bool {
    let says = |text: &str| findings.iter().any(|phrase| text.contains(phrase));
    let values = arguments
        .iter()
        .filter_map(|word| word.split_once('=').map(|(_, value)| value));
    let mut repeated: Vec<String> = arguments
        .iter()
        .map(String::as_str)
        .chain(values)
        .filter(|word| says(word))
        .flat_map(|word| {
            let quoted = format!("{word:?}");
            [word.to_owned(), quoted[1..quoted.len() - 1].to_owned()]
        })
        .collect();
    // A longer one may hold a shorter one.
    repeated.sort_by_key(|word| std::cmp::Reverse(word.len()));
    let mut left = errors.to_owned();
    for word in repeated {
        // A line's end, which no phrase holds, so what stood on either side makes none.
        left = left.replace(&word, "\n");
    }
    says(&left)
}

/// What a run whose wait is over came to, or the failure the module docstring's **Which failure is told** picks. `arguments` are the words of the kernel's command line, and `findings` the phrases [`Child::findings`] gives.
fn came_to(
    mut gathered: Gathered,
    verb: &str,
    findings: &[&str],
    arguments: &[String],
    watch: &Watch,
) -> Result<Ended, Failure> {
    let Some((returncode, resident, footprint)) = gathered.exited else {
        let cause = gathered.failures.iter_mut().find_map(Option::take);
        return Err(Failure::Error(
            cause.unwrap_or_else(|| "the kernel's exit was not seen".to_owned()),
        ));
    };
    if returncode != 0 && gathered.killed.is_none() {
        std::thread::sleep(SETTLES);
        watch.check()?;
    }
    let errors = gathered.stderr.take().unwrap_or_default();
    let errors = String::from_utf8_lossy(&errors).trim().to_owned();
    if returncode == 2 {
        return Err(Failure::Error(format!(
            "kernel does not support {verb} yet, or rejected the invocation as a usage error: {errors} ({})",
            arguments.join(" ")
        )));
    }
    let whole = gathered.killed.is_none() && gathered.failures.iter().all(Option::is_none);
    if returncode > 0 && whole && finds(&errors, findings, arguments) {
        return Ok(Ended {
            finding: Some(errors.clone()),
            stdout: gathered.stdout.take().unwrap_or_default(),
            errors,
            taken: gathered.taken,
            resident,
            footprint,
        });
    }
    if returncode > 0 || (returncode < 0 && gathered.killed.is_none()) {
        let beside = gathered
            .failures
            .iter_mut()
            .find_map(Option::take)
            .map_or_else(String::new, |failure| format!(" (and {failure})"));
        return Err(Failure::Error(format!(
            "the kernel exited {returncode} on {verb}: {errors}{beside}"
        )));
    }
    let wrote = if errors.is_empty() {
        String::new()
    } else {
        format!(" (the kernel wrote: {errors})")
    };
    match gathered.killed.take() {
        Some(Killed::Late(waited)) => {
            return Err(Failure::Error(format!(
                "{waited} on {verb} ({}){wrote}",
                arguments.join(" ")
            )));
        }
        Some(Killed::For(message)) => return Err(Failure::Error(message + &wrote)),
        None => {}
    }
    let [stream, fed, taken] = &mut gathered.failures;
    if let Some(message) = stream.take().or(fed.take()) {
        return Err(Failure::Error(message));
    }
    if !gathered.broken.is_empty() {
        gathered.broken.sort();
        return Err(Failure::Error(format!(
            "the kernel exited 0 on {verb} without reading all of {}",
            gathered.broken.join(", ")
        )));
    }
    if let Some(message) = taken.take() {
        return Err(Failure::Error(message));
    }
    Ok(Ended {
        finding: None,
        stdout: gathered.stdout.take().unwrap_or_default(),
        errors,
        taken: gathered.taken,
        resident,
        footprint,
    })
}

/// Waits for the `waiting` threads of a run to tell what they came to, the kernel's exit among them, as the module docstring's **The waits** and **What ends it early** say. The kernel is reaped as soon as it has exited.
fn gather(
    arrived: &Receiver<Event>,
    mut waiting: usize,
    configs: &[String],
    limits: &Limits,
    wake: &Wake,
    watch: &Watch,
) -> Gathered {
    #[cfg(test)]
    hook::reached(hook::Moment::Waiting);
    let mut gathered = Gathered {
        taken: configs.iter().map(|_| None).collect(),
        ..Gathered::default()
    };
    let grace = limits.grace;
    let mut limit = Instant::now() + limits.kernel;
    let mut late = format!(
        "the kernel gave no answer within {} seconds",
        limits.kernel.as_secs_f64()
    );
    let (mut exited, mut killed, mut woken, mut streams) = (false, false, false, 2);
    while waiting > 0 {
        let event = match arrived.recv_timeout(limit.saturating_duration_since(Instant::now())) {
            Ok(event) => event,
            Err(RecvTimeoutError::Disconnected) => break,
            Err(RecvTimeoutError::Timeout) => {
                if !exited && !killed {
                    gathered
                        .killed
                        .get_or_insert_with(|| Killed::Late(late.clone()));
                    watch.kill_child();
                    killed = true;
                } else if exited && !woken {
                    gathered.fail(
                        0,
                        format!(
                            "the kernel exited and something still holds its pipes open after {} seconds",
                            grace.as_secs_f64()
                        ),
                    );
                    wake.wake();
                    woken = true;
                } else {
                    watch.abandon(if exited { UNENDED } else { UNKILLED });
                }
                limit = Instant::now() + grace;
                continue;
            }
        };
        let mut lost = None;
        match event {
            Event::Stop => {
                // The watch has killed the kernel.
                wake.wake();
                (killed, woken) = (true, true);
                limit = Instant::now() + grace;
                continue;
            }
            Event::Exited(seen) => {
                match seen.and_then(|()| watch.reap_child()) {
                    Ok((reaped, footprint)) => {
                        gathered.exited = Some((reaped.returncode, reaped.resident, footprint));
                    }
                    Err(error) => {
                        watch.kill_child();
                        gathered.fail(0, error);
                    }
                }
                exited = true;
                if !killed {
                    // It ended by itself, whatever it was about to be killed for.
                    gathered.killed = None;
                }
                limit = Instant::now() + grace;
            }
            Event::Stdout(read) | Event::Stderr(read) if read.is_err() => {
                streams -= 1;
                lost = Some((0, format!("the kernel's output: {}", read.unwrap_err())));
            }
            Event::Stdout(read) => {
                streams -= 1;
                gathered.stdout = read.ok();
            }
            Event::Stderr(read) => {
                streams -= 1;
                gathered.stderr = read.ok();
            }
            Event::Taken(place, Ok(taken)) => gathered.taken[place] = Some(taken),
            Event::Taken(place, Err(error)) => {
                lost = Some((2, format!("{}: {error}", configs[place])));
            }
            Event::Fed(_, Ok(true)) => {}
            Event::Fed(label, Ok(false)) => gathered.broken.push(label),
            Event::Fed(label, Err(error)) => lost = Some((1, format!("{label}: {error}"))),
        }
        waiting -= 1;
        if let Some((kind, message)) = lost {
            if !exited && !killed && gathered.killed.is_none() {
                gathered.killed = Some(Killed::For(message.clone()));
                limit = limit.min(Instant::now() + SETTLES);
            }
            gathered.fail(kind, message);
        }
        if streams == 0 && !exited && !killed && gathered.killed.is_none() {
            let lingers = Instant::now() + grace;
            if lingers < limit {
                limit = lingers;
                late = format!(
                    "the kernel closed its output and did not exit within {} seconds",
                    grace.as_secs_f64()
                );
            }
        }
    }
    gathered
}

/// `kernel_exec._stderr_lines` for a run with `--timings`: the kernel's lines on a clean exit, each of which must be a `[t]` line.
pub fn timing_lines(verb: &str, errors: &str) -> Result<Vec<String>, String> {
    if errors.is_empty() {
        return Ok(Vec::new());
    }
    let lines: Vec<String> = errors.split('\n').map(str::to_owned).collect();
    let stray: Vec<&String> = lines
        .iter()
        .filter(|line| !line.starts_with("[t] "))
        .collect();
    match stray.first() {
        None => Ok(lines),
        Some(first) => Err(format!(
            "the kernel wrote {} non-timing lines to stderr on a clean {verb} exit: {first}",
            stray.len()
        )),
    }
}

/// The kernel's answer over `configs`: one line of JSON each, in the order asked for, exactly `config`, `digest`, a SHA-256, and `windows_bytes`, a count past zero, since a payload holds its head line at least. `kernel_exec.build_table_files` takes the lines in any order, takes the later of two for one configuration, and takes any string for a digest.
fn parse_answer(stdout: &[u8], configs: &[String]) -> Result<Vec<Answered>, String> {
    let text = std::str::from_utf8(stdout)
        .map_err(|error| format!("the kernel wrote non-UTF-8 build-tables output: {error}"))?;
    let mut named = Vec::new();
    let mut answers = Vec::new();
    for (number, line) in (1..).zip(text.lines()) {
        let answer = unique_json(line.as_bytes())
            .map_err(|error| format!("build-tables line {number} is not JSON: {error}"))?;
        let fields = answer.as_object().filter(|fields| fields.len() == 3);
        let field = |name: &str| fields.and_then(|fields| fields.get(name));
        let (Some(config), Some(digest), Some(windows_bytes)) = (
            field("config").and_then(Value::as_str),
            field("digest").and_then(Value::as_str),
            field("windows_bytes").and_then(Value::as_u64),
        ) else {
            return Err(format!(
                "build-tables line {number} is not a {{config, digest, windows_bytes}} answer"
            ));
        };
        if !is_sha256(digest) || windows_bytes == 0 {
            return Err(format!(
                "build-tables line {number} answers {config} with the digest {digest:?} and {windows_bytes} payload bytes"
            ));
        }
        named.push(config.to_owned());
        answers.push(Answered {
            digest: digest.to_owned(),
            windows_bytes,
        });
    }
    if named != configs {
        return Err(format!(
            "build-tables answered for {named:?} where {configs:?} were asked for"
        ));
    }
    Ok(answers)
}

#[cfg(test)]
pub use tests::hook;

#[cfg(test)]
mod tests {
    //! What a run over a stand-in kernel cannot fix: the order of two ends that may have one cause, whose events are queued here before the wait starts, and what the judgment of a run says of ends that are given to it.

    use super::*;

    pub mod hook {
        //! A call the tests make on the thread that starts the kernel, at a [`Moment`] nothing outside the process can be aimed at.

        use std::cell::RefCell;

        #[derive(Clone, Copy, Debug, PartialEq, Eq)]
        pub enum Moment {
            /// The run is about to take the relink lock that it starts the kernel under.
            Locking,
            /// The kernel's process is about to start.
            Spawning,
            /// The kernel runs, with every thread started, and the wait for it begins.
            Waiting,
        }

        type Call = Box<dyn FnMut(Moment)>;

        thread_local! {
            static HOOK: RefCell<Option<Call>> = const { RefCell::new(None) };
        }

        pub fn reached(moment: Moment) {
            HOOK.with(|hook| {
                if let Some(call) = hook.borrow_mut().as_mut() {
                    call(moment);
                }
            });
        }

        pub fn set(call: impl FnMut(Moment) + 'static) {
            HOOK.with(|hook| *hook.borrow_mut() = Some(Box::new(call)));
        }

        pub fn clear() {
            HOOK.with(|hook| *hook.borrow_mut() = None);
        }
    }

    const MINUTE: Duration = Duration::from_secs(60);
    const LIMITS: Limits = Limits {
        kernel: MINUTE,
        relink: MINUTE,
        grace: MINUTE,
    };

    /// Starts `script` as the watch's live child, and returns its pid.
    fn started(watch: &Watch, script: &str) -> u32 {
        let started = watch.start_child(
            |_| {},
            || {
                #[allow(clippy::zombie_processes)] // `gather` reaps it
                let child = kernel_proc::spawn(Command::new("/bin/sh").args(["-c", script]), &[])
                    .map_err(|error| Failure::Error(error.to_string()))?;
                Ok((child.id(), ()))
            },
        );
        let Ok((pid, ())) = started else {
            panic!("the child does not start");
        };
        pid
    }

    /// A reader's or a feeder's failure told before the kernel's own exit is no kill of it, so the exit is what the run reports; one told of a kernel that stays alive kills it, and not before the moment its own end is given.
    #[test]
    fn a_failure_of_the_run_s_own_is_a_kill_only_of_a_kernel_that_stays() {
        let reader: fn() -> Event = || Event::Taken(0, Err("no space".to_owned()));
        let feeder: fn() -> Event = || Event::Fed("spec".to_owned(), Err("no space".to_owned()));
        for (script, code) in [("exit 3", 3), ("exec sleep 60", -9)] {
            for (event, kind, message) in [
                (reader, 2, "default: no space"),
                (feeder, 1, "spec: no space"),
            ] {
                let watch = Watch::new();
                let pid = started(&watch, script);
                let (events, arrived) = channel();
                assert!(events.send(event()).is_ok());
                let own = code > 0;
                if own {
                    assert!(events.send(Event::Exited(watch.wait_child(pid))).is_ok());
                }
                let began = Instant::now();
                let gathered = std::thread::scope(|scope| {
                    if !own {
                        scope.spawn(|| events.send(Event::Exited(watch.wait_child(pid))));
                    }
                    let wake = Wake::new().expect("a pipe");
                    let configs = ["default".to_owned()];
                    gather(&arrived, 2, &configs, &LIMITS, &wake, &watch)
                });
                assert!(own || began.elapsed() >= SETTLES);
                assert_eq!(gathered.exited.map(|(code, ..)| code), Some(code));
                // Not for its limit, a minute later.
                match gathered.killed {
                    None => assert!(own, "{script}"),
                    Some(Killed::For(told)) => assert_eq!((own, told.as_str()), (false, message)),
                    Some(Killed::Late(told)) => panic!("{script}: {told}"),
                }
                assert_eq!(gathered.failures[kind].as_deref(), Some(message));
            }
        }
    }

    /// The judgment of a run of `build-tables` whose ends are `gathered`, and for which an exit that says `disagreement` is a finding.
    fn judged(gathered: Gathered, watch: &Watch) -> Result<Ended, Failure> {
        came_to(
            gathered,
            "build-tables",
            &["disagreement"],
            &["ams-kernel".to_owned(), "build-tables".to_owned()],
            watch,
        )
    }

    /// A phrase counts where the kernel says it and not where it repeats an argument that holds it, whole, after its flag, or quoted.
    #[test]
    fn a_phrase_of_an_argument_is_no_finding() {
        let arguments = [
            "/k/ams-kernel",
            "replay-emitted",
            "/a disagreement/tables",
            "--table=/a disagreement/tables/settlement-ss03.tsv",
            "--order=/b \"disagreement\"/order",
            "/c disagreement",
            "--context=/c disagreement disagreement",
        ]
        .map(str::to_owned);
        let found = |errors: &str| finds(errors, &["disagreement"], &arguments);
        for errors in [
            "",
            "ams-kernel: /a disagreement/tables: no such directory",
            "ams-kernel: /a disagreement/tables/joins-ss03.tsv: too short",
            "ams-kernel: /a disagreement/tables/settlement-ss03.tsv: too short",
            "ams-kernel: --table=/a disagreement/tables/settlement-ss03.tsv: too short",
            "ams-kernel: \"/b \\\"disagreement\\\"/order\": too short",
            "ams-kernel: \"/b \\\"disagreement\\\"/order.part\": too short",
            // The longer of two arguments that begin alike.
            "ams-kernel: /c disagreement disagreement: too short",
            // What stood on either side of an argument makes no phrase.
            "disagree/a disagreement/tablesment",
        ] {
            assert!(!found(errors), "{errors}");
        }
        for errors in [
            "1 disagreement(s)",
            "ams-kernel: /a disagreement/tables: default: 1 disagreement(s)",
            "ams-kernel: /another disagreement/tables: too short",
        ] {
            assert!(found(errors), "{errors}");
        }
    }

    /// A finding is the kernel's own exit over everything it was given: one the run killed, one whose feeder or output failed and one whose wait failed found nothing.
    #[test]
    fn a_finding_is_none_of_a_run_that_went_wrong() {
        let found = || Gathered {
            exited: Some((1, 1, None)),
            stderr: Some(b"a disagreement\n".to_vec()),
            ..Gathered::default()
        };
        let finding = |gathered| judged(gathered, &Watch::new()).map(|ended| ended.finding);
        assert_eq!(finding(found()), Ok(Some("a disagreement".to_owned())));
        for kind in 0..3 {
            let mut gathered = found();
            gathered.fail(kind, "no space".to_owned());
            assert_eq!(
                finding(gathered),
                Err(Failure::Error(
                    "the kernel exited 1 on build-tables: a disagreement (and no space)".to_owned()
                ))
            );
        }
        for killed in [
            Killed::For("no space".to_owned()),
            Killed::Late("it is late".to_owned()),
        ] {
            let mut gathered = found();
            gathered.killed = Some(killed);
            assert!(finding(gathered).is_err());
        }
        let mut gathered = found();
        gathered.exited = None;
        gathered.fail(0, "waiting for process 7: gone".to_owned());
        assert_eq!(
            finding(gathered),
            Err(Failure::Error("waiting for process 7: gone".to_owned()))
        );
        let watch = Watch::new();
        watch.stop(2);
        assert_eq!(judged(found(), &watch).err(), Some(Failure::Stopped(2)));
    }

    /// What a panic of the calling thread leaves is ended within the grace: a kernel that never exits is killed and reaped, whether or not the thread that waits for its exit had started, a thread on a pipe that something else holds open is woken, and a thread that nothing wakes is told of, for the process to end by.
    #[test]
    fn a_run_whose_calling_thread_panicked_is_put_down_within_its_grace() {
        for (waited_for, stuck) in [(true, false), (false, false), (true, true)] {
            let watch = Watch::new();
            let pid = started(&watch, "exec sleep 120");
            let (events, arrived) = channel();
            let (free, held) = channel::<()>();
            let grace = if stuck {
                Duration::from_millis(500)
            } else {
                MINUTE
            };
            let wake = Wake::new().expect("a pipe");
            let (read, open) = kernel_proc::pipe().expect("a pipe");
            let mut source = PipeSource::new(read, &wake);
            let began = Instant::now();
            let put = std::thread::scope(|scope| {
                if waited_for {
                    let (events, watch) = (events.clone(), &watch);
                    scope.spawn(move || events.send(Event::Exited(watch.wait_child(pid))).is_ok());
                }
                let reader = events.clone();
                scope.spawn(move || {
                    let read = source.read_to_end(&mut Vec::new()).map(|_| Vec::new());
                    reader.send(Event::Stdout(read)).is_ok()
                });
                if stuck {
                    let events = events.clone();
                    scope.spawn(move || {
                        let _ = held.recv();
                        drop(events);
                    });
                }
                drop(events);
                let put = put_down(&arrived, grace, &wake, &watch);
                drop((free, open));
                put
            });
            assert_eq!(put, if stuck { Err(UNENDED) } else { Ok(()) });
            assert!(began.elapsed() < MINUTE / 2);
            assert!(!watch.has_child());
            assert!(kernel_proc::wait_exit(pid).is_err(), "it is reaped");
        }
    }

    /// A wait for the kernel that fails is told by its cause, and the pid it was made on is signaled no more.
    #[test]
    fn a_wait_that_fails_is_told_by_its_cause() {
        let watch = Watch::new();
        let pid = started(&watch, "exit 0");
        // The child is reaped behind the watch's back, as nothing in the driver does.
        kernel_proc::wait_exit(pid).expect("it exits");
        kernel_proc::reap(pid).expect("no error").expect("exited");
        let (events, arrived) = channel();
        let seen = watch.wait_child(pid);
        let cause = seen.clone().expect_err("no child is there");
        assert!(
            cause.starts_with(&format!("waiting for process {pid}: ")),
            "{cause}"
        );
        assert!(!watch.has_child(), "nothing is left to signal");
        assert!(events.send(Event::Exited(seen)).is_ok());
        let wake = Wake::new().expect("a pipe");
        let gathered = gather(&arrived, 1, &["default".to_owned()], &LIMITS, &wake, &watch);
        assert_eq!(judged(gathered, &watch).err(), Some(Failure::Error(cause)));
    }

    /// An exit of the kernel's own that is not 0 is given a moment for the stop that may have reached both, and the stop is what is told.
    #[test]
    fn an_exit_waits_a_moment_for_the_stop_that_may_have_caused_it() {
        let ended = || Gathered {
            exited: Some((7, 1, None)),
            ..Gathered::default()
        };
        let watch = Watch::new();
        let began = Instant::now();
        let Err(Failure::Error(message)) = judged(ended(), &watch) else {
            panic!("a run whose kernel exits 7 fails");
        };
        assert_eq!(message, "the kernel exited 7 on build-tables: ");
        assert!(began.elapsed() >= SETTLES);
        watch.stop(2);
        assert_eq!(judged(ended(), &watch).err(), Some(Failure::Stopped(2)));
    }

    /// A kernel the run killed is told by what it was killed for, with what it had written on stderr.
    #[test]
    fn a_killed_kernel_s_stderr_is_told() {
        for (killed, told) in [
            (Killed::For("no space".to_owned()), "no space"),
            (
                Killed::Late("it is late".to_owned()),
                "it is late on build-tables (ams-kernel build-tables)",
            ),
        ] {
            let gathered = Gathered {
                exited: Some((-9, 1, None)),
                stderr: Some(b"[t] parse 0.1s\n".to_vec()),
                killed: Some(killed),
                ..Gathered::default()
            };
            assert_eq!(
                judged(gathered, &Watch::new()).err(),
                Some(Failure::Error(format!(
                    "{told} (the kernel wrote: [t] parse 0.1s)"
                )))
            );
        }
    }
}
