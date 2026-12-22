//! The stop signals of a table build, the child they kill, and the point past which they come too late ([`Watch`]); and the run's own streams, read and written with a limit ([`read_input`], [`write_bounded`]).
//!
//! **The rule for a stop.** A run is in one of three stages, and what SIGINT, SIGTERM or SIGHUP does depends on the stage alone:
//!
//! - [`Stage::Idle`], from the start until the run is about to change its directory: nothing is written, so the process ends at once.
//! - [`Stage::Running`], from then until the check before the last commit: the stop is recorded and the live child is killed, both under the lock that check takes, and whatever the run waits for is woken. The run reaps the child, commits nothing more, gives up every route it has not committed, and ends. The check comes before each commit ([`Watch::proceed`]), so a stop between two commits leaves each configuration not yet committed its previous head and each one committed its new head.
//! - [`Stage::Decided`], from the check before the last commit on: the stop is too late. The last head goes into place, the run writes its answer, and it exits as a run no signal reached. A stop and the check take one lock, so a stop that arrives as the last commit begins falls on one side or the other and never between.
//!
//! A stopped run exits with 128 and the signal's number. In the second and the third stage the process also ends that way once the run's grace has passed since the stop, whatever it is still waiting for (a reader that does not take its answer, a file system that does not return), so a stop is never waited out; what it leaves is what a kill at that point leaves ([`crate::windows_parts`]). Later stops change nothing.

use std::io::{Read as _, Write as _};
use std::os::fd::AsFd as _;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::Path;
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use crate::kernel_proc::{self, Ready, Reaped, Stops};

/// How a run ends without its answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Failure {
    /// A stop signal, by its number.
    Stopped(i32),
    /// An error, with its message.
    Error(String),
}

impl From<String> for Failure {
    fn from(message: String) -> Self {
        Self::Error(message)
    }
}

impl From<crate::windows_parts::Error> for Failure {
    fn from(error: crate::windows_parts::Error) -> Self {
        Self::Error(error.to_string())
    }
}

/// How far a run is, for what a stop does to it: the module docstring's three stages.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stage {
    Idle,
    Running,
    Decided,
}

/// What a caller is told of a stop.
type Listener = Box<dyn Fn(i32) + Send>;

struct State {
    stage: Stage,
    stop: Option<i32>,
    child: Option<u32>,
    listener: Option<Listener>,
}

/// A run's stop signals and its live child, as the module docstring says.
pub struct Watch {
    state: Mutex<State>,
    grace: Mutex<Duration>,
}

/// How long a stop waits for a run that has not yet read its request's own grace.
const FIRST_GRACE: Duration = Duration::from_secs(60);

impl Watch {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(State {
                stage: Stage::Idle,
                stop: None,
                child: None,
                listener: None,
            }),
            grace: Mutex::new(FIRST_GRACE),
        }
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// How a run that failed with `failure` ends, its message and its exit status: as stopped when a stop is recorded, whatever the failure, since a stop is what fails most of what a run does after it.
    pub fn verdict(&self, failure: &Failure) -> (String, i32) {
        let stopped = match failure {
            Failure::Stopped(signal) => Some(*signal),
            Failure::Error(_) => self.state().stop,
        };
        match (stopped, failure) {
            (None, Failure::Error(message)) => (message.clone(), 1),
            (stopped, _) => {
                let signal = stopped.unwrap_or(libc::SIGTERM);
                (stopped_message(signal), 128 + signal)
            }
        }
    }

    /// Ends the process with `message` where a thread of it waits for something no kill and no wake has ended, so that no other way out returns; a run with a stop recorded ends as stopped, whichever of this and the thread [`Watch::listen`] starts is first.
    pub fn abandon(&self, message: &str) -> ! {
        let (message, status) = self.verdict(&Failure::Error(message.to_owned()));
        report(&message);
        kernel_proc::exit_now(status)
    }

    /// Starts the thread that waits for the signals `stops` holds, which the calling thread has blocked, and handles each as the module docstring says.
    pub fn listen(self: &Arc<Self>, stops: Stops) {
        let watch = Arc::clone(self);
        std::thread::spawn(move || {
            let signal = kernel_proc::wait_stop(&stops);
            if watch.stop(signal) != Stage::Idle {
                let grace = *watch.grace.lock().unwrap_or_else(PoisonError::into_inner);
                std::thread::sleep(grace);
            }
            report(&stopped_message(signal));
            kernel_proc::exit_now(128 + signal);
        });
    }

    /// Records the stop `signal` and kills the live child, unless it is too late, and returns the stage it found the run in.
    pub fn stop(&self, signal: i32) -> Stage {
        let mut state = self.state();
        if state.stage != Stage::Decided && state.stop.is_none() {
            state.stop = Some(signal);
            if let Some(pid) = state.child {
                kernel_proc::kill(pid);
            }
            if let Some(tell) = &state.listener {
                tell(signal);
            }
        }
        state.stage
    }

    /// Takes the grace the run's request gives.
    pub fn set_grace(&self, grace: Duration) {
        *self.grace.lock().unwrap_or_else(PoisonError::into_inner) = grace;
    }

    /// Enters [`Stage::Running`], before the run changes anything on disk.
    pub fn begin(&self) -> Result<(), Failure> {
        let mut state = self.state();
        state.stage = Stage::Running;
        state
            .stop
            .map_or(Ok(()), |signal| Err(Failure::Stopped(signal)))
    }

    /// Refuses to go on once a stop is recorded.
    pub fn check(&self) -> Result<(), Failure> {
        self.state()
            .stop
            .map_or(Ok(()), |signal| Err(Failure::Stopped(signal)))
    }

    /// The check before a commit: refuses it once a stop is recorded, and with `last` otherwise enters [`Stage::Decided`] in the same hold of the lock.
    pub fn proceed(&self, last: bool) -> Result<(), Failure> {
        let mut state = self.state();
        if let Some(signal) = state.stop {
            return Err(Failure::Stopped(signal));
        }
        if last {
            state.stage = Stage::Decided;
        }
        Ok(())
    }

    /// Starts a child through `start`, which returns its pid beside what the caller keeps of it, with stops held off until the child is the one they kill, and `tell` as what they are told to; it is told of nothing that came before, which refuses the start.
    pub fn start_child<T>(
        &self,
        tell: impl Fn(i32) + Send + 'static,
        start: impl FnOnce() -> Result<(u32, T), Failure>,
    ) -> Result<(u32, T), Failure> {
        let mut state = self.state();
        if let Some(signal) = state.stop {
            return Err(Failure::Stopped(signal));
        }
        let (pid, kept) = start()?;
        state.child = Some(pid);
        state.listener = Some(Box::new(tell));
        Ok((pid, kept))
    }

    /// Kills the live child, if there is one.
    pub fn kill_child(&self) {
        if let Some(pid) = self.state().child {
            kernel_proc::kill(pid);
        }
    }

    /// Waits for the live child `pid` to exit ([`kernel_proc::wait_exit`]). A wait that fails finds no child of this process at that pid, which may be another process's by then, so the child is forgotten and nothing signals it.
    pub fn wait_child(&self, pid: u32) -> Result<(), String> {
        kernel_proc::wait_exit(pid).inspect_err(|_| self.state().child = None)
    }

    /// Reads the peak footprint of the live child, which [`Watch::wait_child`] has seen exit, reaps it and forgets it, all in one hold of the lock its kills are made under. A reap that fails forgets it too, as that wait does; a child that has not exited after all stays the live one.
    pub fn reap_child(&self) -> Result<(Reaped, Option<u64>), String> {
        let mut state = self.state();
        let Some(pid) = state.child else {
            return Err("there is no child to reap".to_owned());
        };
        let footprint = kernel_proc::peak_footprint(pid);
        let reaped = kernel_proc::reap(pid)
            .inspect_err(|_| state.child = None)?
            .ok_or_else(|| format!("process {pid} was seen to exit and is still running"))?;
        state.child = None;
        Ok((reaped, footprint))
    }

    #[cfg(test)]
    pub fn has_child(&self) -> bool {
        self.state().child.is_some()
    }

    /// Stops telling the caller [`Watch::start_child`] named.
    pub fn quiet(&self) {
        self.state().listener = None;
    }
}

/// The line a stopped run writes.
pub fn stopped_message(signal: i32) -> String {
    format!("stopped by {}", kernel_proc::stop_name(signal))
}

/// Writes `ams-build: ` and `message` to stderr, waiting a second at most for a reader, for a process that is about to end whether or not the line is read.
pub fn report(message: &str) {
    let line = format!("ams-build: {message}\n");
    let _ = write_bounded(
        std::io::stderr().as_fd(),
        line.as_bytes(),
        Duration::from_secs(1),
    );
}

/// The most bytes [`write_bounded`] writes at once: the least that POSIX lets a pipe that can be written take without blocking.
const PIECE: usize = 512;

/// Writes `bytes` to `end`, one of the process's own streams, waiting at most `limit` in all for a reader to take them: a piece at a time once the stream can take it, so no write blocks, and a line shorter than a piece goes in one.
pub fn write_bounded(
    end: std::os::fd::BorrowedFd<'_>,
    bytes: &[u8],
    limit: Duration,
) -> Result<(), String> {
    let deadline = Instant::now() + limit;
    let mut file = std::fs::File::from(
        end.try_clone_to_owned()
            .map_err(|error| error.to_string())?,
    );
    let mut rest = bytes;
    while !rest.is_empty() {
        let left = deadline.saturating_duration_since(Instant::now());
        match kernel_proc::wait_ready(end, true, None, Some(left)).map_err(|e| e.to_string())? {
            Ready::Now => {}
            _ => {
                return Err(format!(
                    "the reader did not take it all within {} seconds",
                    limit.as_secs_f64()
                ));
            }
        }
        match file.write(&rest[..rest.len().min(PIECE)]) {
            Ok(0) => return Err("the stream took no bytes".to_owned()),
            Ok(count) => rest = &rest[count..],
            Err(error)
                if matches!(
                    error.kind(),
                    std::io::ErrorKind::Interrupted | std::io::ErrorKind::WouldBlock
                ) => {}
            Err(error) => return Err(error.to_string()),
        }
    }
    Ok(())
}

/// Reads the input `what` at `path`, a file or a pipe the caller hands the binary (`/dev/fd/<number>`), to its end, within `limit`, and returns its bytes with the metadata of what was open there.
pub fn read_input(
    what: &str,
    path: &str,
    limit: Duration,
) -> Result<(Vec<u8>, std::fs::Metadata), String> {
    let at = |error: std::io::Error| format!("{path}: {error}");
    let deadline = Instant::now() + limit;
    let mut file = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK)
        .open(Path::new(path))
        .map_err(at)?;
    let meta = file.metadata().map_err(at)?;
    let mut bytes = Vec::new();
    let mut buffer = vec![0u8; 1 << 16];
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        if kernel_proc::wait_ready(file.as_fd(), false, None, Some(left)).map_err(at)? != Ready::Now
        {
            return Err(format!(
                "{path}: {what} did not end within {} seconds",
                limit.as_secs_f64()
            ));
        }
        match file.read(&mut buffer) {
            Ok(0) => return Ok((bytes, meta)),
            Ok(count) => bytes.extend_from_slice(&buffer[..count]),
            Err(error)
                if matches!(
                    error.kind(),
                    std::io::ErrorKind::Interrupted | std::io::ErrorKind::WouldBlock
                ) => {}
            Err(error) => return Err(at(error)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A stop is recorded, and refuses every step after it, until the check before the last commit, and not from then on.
    #[test]
    fn a_stop_counts_until_the_last_commit_is_decided() {
        let watch = Watch::new();
        assert_eq!(watch.begin(), Ok(()));
        assert_eq!(watch.proceed(true), Ok(()));
        assert_eq!(watch.stop(15), Stage::Decided);
        assert_eq!(watch.check(), Ok(()));
        let watch = Watch::new();
        assert_eq!(watch.stop(15), Stage::Idle);
        assert_eq!(watch.stop(2), Stage::Idle);
        let stopped = Err(Failure::Stopped(15));
        assert_eq!(watch.begin(), stopped);
        assert_eq!(watch.check(), stopped);
        assert_eq!(watch.proceed(true), stopped);
        assert_eq!(watch.stop(15), Stage::Running);
    }

    /// A run that fails once a stop is recorded ends as stopped, whatever failed, and one whose stop came too late to be recorded ends by its failure.
    #[test]
    fn a_recorded_stop_is_what_a_run_ends_by() {
        let failure = Failure::Error("stderr: it is full".to_owned());
        let watch = Watch::new();
        assert_eq!(
            watch.verdict(&failure),
            ("stderr: it is full".to_owned(), 1)
        );
        assert_eq!(watch.stop(1), Stage::Idle);
        assert_eq!(
            watch.verdict(&failure),
            ("stopped by SIGHUP".to_owned(), 129)
        );
        let watch = Watch::new();
        assert_eq!(watch.proceed(true), Ok(()));
        assert_eq!(watch.stop(15), Stage::Decided);
        assert_eq!(watch.verdict(&failure).1, 1);
        assert_eq!(watch.verdict(&Failure::Stopped(2)).1, 130);
    }

    /// A child that is reaped is forgotten, so no later kill is of a pid another process may have by then.
    #[test]
    fn a_reaped_child_is_forgotten() {
        let watch = Watch::new();
        let started = watch.start_child(
            |_| {},
            || {
                #[allow(clippy::zombie_processes)] // the watch reaps it
                let child = kernel_proc::spawn(&mut std::process::Command::new("true"), &[])
                    .map_err(|error| Failure::Error(error.to_string()))?;
                Ok((child.id(), ()))
            },
        );
        let (pid, ()) = started.expect("starts");
        watch.wait_child(pid).expect("it exits");
        assert!(watch.has_child(), "a zombie is still the live child");
        assert_eq!(watch.reap_child().expect("reaped").0.returncode, 0);
        assert!(!watch.has_child());
        assert_eq!(
            watch.reap_child().err().as_deref(),
            Some("there is no child to reap")
        );
    }
}
