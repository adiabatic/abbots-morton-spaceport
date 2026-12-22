//! The stop signals of a table build, the child they kill, and the point past which they come too late ([`Watch`]); and the run's own streams, read and written with a limit ([`read_input`], [`write_bounded`]).
//!
//! **The rule for a stop.** A run is in one of three stages, and what SIGINT, SIGTERM or SIGHUP does depends on the stage alone:
//!
//! - [`Stage::Idle`], from the start until the run is about to change its directory: nothing is written, so the process ends at once.
//! - [`Stage::Running`], from then until the check before the last commit: the stop is recorded and the live child is killed, both under the lock that check takes, and whatever the run waits for is woken. The run reaps the child, commits nothing more, gives up every route it has not committed, and ends. The check comes before each commit ([`Watch::proceed`]), so a stop between two commits leaves each configuration not yet committed its previous head and each one committed its new head.
//! - [`Stage::Decided`], from the check before the last commit on: the stop is too late. The last head goes into place, the run writes its answer, and it exits as a run no signal reached. A stop and the check take one lock, so a stop that arrives as the last commit begins falls on one side or the other and never between.
//!
//! A run that has several children at once gives each a watch of its own ([`Watch::branch`]), which a stop of the run's reaches in the same hold of the lock. The stop the run ends by ([`Watch::verdict`]) and the children still to be reaped are the whole run's, whichever branch asks.
//!
//! **The locks.** Each watch has a lock over its own state, and the run has one over the list of its live children. A stop, and what gives a part of the run up, takes the first of its watch and then of each branch's; a start's registration and a reap take the first of their own watch and then the second; [`Watch::abandon`] takes the second alone. Each is held for steps that wait for nothing, a kill, a reap of a child that has exited, a word to the caller, and never while a child is being started. So a child is registered, and looks for a stop, a part given up or an abandoned run, in one hold: either whoever kills the run's children finds it in the list, or it finds what they left and is killed there and then. A child is reaped, and its pid leaves the list, in one hold too, so no signal goes to a pid that may be another process's.
//!
//! A part of a run whose outcome can no longer matter is given up by the run itself ([`Watch::end`]): its child is killed, one that is being started as it is registered, and no other starts, as at a stop, and nothing else of the run is touched.
//!
//! A stopped run exits with 128 and the signal's number. In the second and the third stage the process also ends that way once the run's grace has passed since the stop, whatever it is still waiting for (a reader that does not take its answer, a file system that does not return), so a stop is never waited out; what it leaves is what a kill at that point leaves ([`crate::windows_parts`]), but for what the run asked to have done first ([`Watch::parting`]). Later stops change nothing.

use std::io::{Read as _, Write as _};
use std::os::fd::AsFd as _;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock, PoisonError, Weak};
use std::time::{Duration, Instant};

use crate::kernel_proc::{self, Ready, Reaped, Stops};

/// How a run ends without its answer.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Failure {
    /// A stop signal, by its number.
    Stopped(i32),
    /// An error, with its message.
    Error(String),
    /// The run gave this part of itself up ([`Watch::end`]), so nobody tells what it would have come to.
    GivenUp,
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

/// What is done before the process ends with no way back to the run.
type Parting = Box<dyn FnOnce() + Send>;

/// How far the run's [`Parting`] is.
#[derive(Default)]
enum Parted {
    /// There is none.
    #[default]
    Nothing,
    Asked(Parting),
    Running,
    Done,
}

/// How the process ends with no way back to the run, whichever of its threads end it and however many at once.
#[derive(Default)]
struct Leaving {
    parted: Mutex<Parted>,
    /// Told when the parting is done.
    done: Condvar,
    /// Whether one thread is telling why the process ends.
    told: AtomicBool,
}

struct State {
    stage: Stage,
    stop: Option<i32>,
    given_up: bool,
    child: Option<u32>,
    listener: Option<Listener>,
    branches: Vec<Weak<Watch>>,
}

impl State {
    /// Why nothing more may start, if anything says so.
    fn refusal(&self) -> Option<Failure> {
        self.stop
            .map(Failure::Stopped)
            .or(self.given_up.then_some(Failure::GivenUp))
    }
}

/// A run's stop signals and its live child, as the module docstring says.
pub struct Watch {
    state: Mutex<State>,
    grace: Mutex<Duration>,
    /// The stop the run ends by, once one is recorded, whichever branch asks.
    stopped: Arc<OnceLock<i32>>,
    live: Arc<Mutex<Live>>,
    /// The whole run's, whichever branch ends the process.
    leaving: Arc<Leaving>,
}

/// The whole run's children, whichever branch each is of.
#[derive(Default)]
struct Live {
    /// Every child a signal may still go to.
    pids: Vec<u32>,
    /// Whether the run is abandoned ([`Watch::abandon`]), so a child that joins the list is killed as it does.
    abandoned: bool,
}

/// How long the process waits for its [`Watch::parting`] before it ends all the same.
const PARTING: Duration = Duration::from_secs(1);
/// How long a stop waits for a run that has not yet read its request's own grace.
const FIRST_GRACE: Duration = Duration::from_secs(60);

impl Watch {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(State {
                stage: Stage::Idle,
                stop: None,
                given_up: false,
                child: None,
                listener: None,
                branches: Vec::new(),
            }),
            grace: Mutex::new(FIRST_GRACE),
            stopped: Arc::default(),
            live: Arc::default(),
            leaving: Arc::default(),
        }
    }

    /// A watch for one more child beside this one's: a stop recorded here, before now or later, is recorded there too and kills that child.
    pub fn branch(&self) -> Arc<Self> {
        let branch = Self {
            stopped: Arc::clone(&self.stopped),
            live: Arc::clone(&self.live),
            leaving: Arc::clone(&self.leaving),
            ..Self::new()
        };
        let mut state = self.state();
        {
            let mut made = branch.state();
            (made.stage, made.stop) = (state.stage, state.stop);
            made.given_up = state.given_up;
        }
        let branch = Arc::new(branch);
        state.branches.retain(|held| held.strong_count() > 0);
        state.branches.push(Arc::downgrade(&branch));
        branch
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// How a run that failed with `failure` ends, its message and its exit status: as stopped when the run has a stop recorded, whatever the failure and whichever branch asks, since a stop is what fails most of what a run does after it.
    pub fn verdict(&self, failure: &Failure) -> (String, i32) {
        let stopped = match failure {
            Failure::Stopped(signal) => Some(*signal),
            Failure::Error(_) | Failure::GivenUp => self.stopped.get().copied(),
        };
        match (stopped, failure) {
            (None, Failure::Error(message)) => (message.clone(), 1),
            (None, Failure::GivenUp) => ("the run gave itself up".to_owned(), 1),
            (stopped, _) => {
                let signal = stopped.unwrap_or(libc::SIGTERM);
                (stopped_message(signal), 128 + signal)
            }
        }
    }

    /// Ends the process with `message`, every child of the run killed and none started from then on, where a thread of it waits for something no kill and no wake has ended, so that no other way out returns; a run with a stop recorded ends as stopped, whichever of this and the thread [`Watch::listen`] starts is first. It does not wait for a child that is being started: one whose start returns before the process ends is killed then, and one whose start does not is sent no signal. The pipes it was given break with the process, so it reads the end of its inputs and nothing takes what it writes.
    pub fn abandon(&self, message: &str) -> ! {
        self.kill_for_good();
        self.leave(&Failure::Error(message.to_owned()))
    }

    /// Ends the process as `failure` ends the run ([`Watch::verdict`]), once the parting is done or has had its time. Of two threads that come here at once, a stop's and an abandoned wait's, both wait for the parting and one says its message; the other waits for the process to end, no longer than a line may take.
    fn leave(&self, failure: &Failure) -> ! {
        self.part();
        let (message, status) = self.verdict(failure);
        if self.leaving.told.swap(true, Ordering::SeqCst) {
            std::thread::sleep(PARTING);
        } else {
            report(&message);
        }
        kernel_proc::exit_now(status)
    }

    /// Kills every child of the run, and has each one that is being started killed as it joins them.
    fn kill_for_good(&self) {
        let mut live = self.live();
        live.abandoned = true;
        for pid in &live.pids {
            kernel_proc::kill(*pid);
        }
    }

    /// Takes `parting` as what is done before the process ends where nothing returns to the run: in [`Watch::abandon`], and once a stop's grace has passed. It runs once at most, on a thread of its own that everything that ends the process waits for, each no longer than [`PARTING`], since what holds the run up may hold it up too. Where the system gives no thread for it, it is not done, and the process ends all the same.
    pub fn parting(&self, parting: impl FnOnce() + Send + 'static) {
        *self.parted() = Parted::Asked(Box::new(parting));
    }

    fn parted(&self) -> MutexGuard<'_, Parted> {
        let parted = self.leaving.parted.lock();
        parted.unwrap_or_else(PoisonError::into_inner)
    }

    /// Runs the parting unless it has been run, and returns once it is done, whichever thread started it, or has had its time.
    fn part(&self) {
        let mut parted = self.parted();
        if let Parted::Asked(_) = *parted
            && let Parted::Asked(parting) = std::mem::replace(&mut *parted, Parted::Running)
        {
            let leaving = Arc::clone(&self.leaving);
            let started = std::thread::Builder::new().spawn(move || {
                parting();
                *leaving
                    .parted
                    .lock()
                    .unwrap_or_else(PoisonError::into_inner) = Parted::Done;
                leaving.done.notify_all();
            });
            if started.is_err() {
                *parted = Parted::Done;
            }
        }
        let running = |parted: &mut Parted| matches!(parted, Parted::Running);
        let waited = self
            .leaving
            .done
            .wait_timeout_while(parted, PARTING, running);
        drop(waited);
    }

    /// Starts the thread that waits for the signals `stops` holds, which the calling thread has blocked, and handles each as the module docstring says.
    pub fn listen(self: &Arc<Self>, stops: Stops) {
        let watch = Arc::clone(self);
        std::thread::spawn(move || {
            let signal = kernel_proc::wait_stop(&stops);
            let stopped = Instant::now();
            if watch.stop(signal) != Stage::Idle {
                let grace = *watch.grace.lock().unwrap_or_else(PoisonError::into_inner);
                std::thread::sleep(grace.saturating_sub(stopped.elapsed()));
                watch.leave(&Failure::Stopped(signal));
            }
            report(&stopped_message(signal));
            kernel_proc::exit_now(128 + signal);
        });
    }

    /// Gives up what runs under this watch, its branches included: the live child is killed and none starts from then on, with [`Failure::GivenUp`] where a stop gives [`Failure::Stopped`]. It is no stop of the run's, so [`Watch::verdict`] says nothing of it, and one that comes after it is recorded as ever.
    pub fn end(&self) {
        let mut state = self.state();
        if state.stage == Stage::Decided || state.refusal().is_some() {
            return;
        }
        state.given_up = true;
        if let Some(pid) = state.child {
            kernel_proc::kill(pid);
        }
        if let Some(tell) = &state.listener {
            tell(libc::SIGKILL);
        }
        for branch in state.branches.iter().filter_map(Weak::upgrade) {
            branch.end();
        }
    }

    /// Records the stop `signal` and kills the live child, unless it is too late, and returns the stage it found the run in.
    pub fn stop(&self, signal: i32) -> Stage {
        let mut state = self.state();
        if state.stage != Stage::Decided && state.stop.is_none() {
            state.stop = Some(signal);
            let _ = self.stopped.set(signal);
            if let Some(pid) = state.child {
                kernel_proc::kill(pid);
            }
            if let Some(tell) = &state.listener {
                tell(signal);
            }
            for branch in state.branches.iter().filter_map(Weak::upgrade) {
                branch.stop(signal);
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
        state.refusal().map_or(Ok(()), Err)
    }

    /// Refuses to go on once a stop is recorded.
    pub fn check(&self) -> Result<(), Failure> {
        self.state().refusal().map_or(Ok(()), Err)
    }

    /// The check before a commit: refuses it once a stop is recorded, and with `last` otherwise enters [`Stage::Decided`] in the same hold of the lock.
    pub fn proceed(&self, last: bool) -> Result<(), Failure> {
        let mut state = self.state();
        if let Some(refusal) = state.refusal() {
            return Err(refusal);
        }
        if last {
            state.stage = Stage::Decided;
        }
        Ok(())
    }

    /// Starts a child through `start`, which returns its pid beside what the caller keeps of it, and registers it as the one a stop kills, with `tell` as what the stop is told to, which must take no lock of the watch. A stop that came before refuses the start. One that comes while `start` runs does not wait for it: the child is killed and `tell` called as it is registered, and it is returned as any other, for the caller to reap.
    pub fn start_child<T>(
        &self,
        tell: impl Fn(i32) + Send + 'static,
        start: impl FnOnce() -> Result<(u32, T), Failure>,
    ) -> Result<(u32, T), Failure> {
        self.check()?;
        if self.live().abandoned {
            return Err(Failure::Error("the run is abandoned".to_owned()));
        }
        let (pid, kept) = start()?;
        let mut state = self.state();
        let mut live = self.live();
        live.pids.push(pid);
        state.child = Some(pid);
        if state.refusal().is_some() || live.abandoned {
            kernel_proc::kill(pid);
        }
        match state.refusal() {
            Some(Failure::Stopped(signal)) => tell(signal),
            Some(_) => tell(libc::SIGKILL),
            None => {}
        }
        state.listener = Some(Box::new(tell));
        Ok((pid, kept))
    }

    fn live(&self) -> MutexGuard<'_, Live> {
        self.live.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Kills the live child, if there is one.
    pub fn kill_child(&self) {
        if let Some(pid) = self.state().child {
            kernel_proc::kill(pid);
        }
    }

    /// Waits for the live child `pid` to exit ([`kernel_proc::wait_exit`]). A wait that fails finds no child of this process at that pid, which may be another process's by then, so the child is forgotten and nothing signals it.
    pub fn wait_child(&self, pid: u32) -> Result<(), String> {
        kernel_proc::wait_exit(pid).inspect_err(|_| {
            self.state().child = None;
            self.live().pids.retain(|held| *held != pid);
        })
    }

    /// Reads the peak footprint of the live child, which [`Watch::wait_child`] has seen exit, reaps it and forgets it, all in one hold of the lock its kills are made under. A reap that fails forgets it too, as that wait does; a child that has not exited after all stays the live one.
    pub fn reap_child(&self) -> Result<(Reaped, Option<u64>), String> {
        let mut state = self.state();
        let Some(pid) = state.child else {
            return Err("there is no child to reap".to_owned());
        };
        let footprint = kernel_proc::peak_footprint(pid);
        let mut live = self.live();
        let reaped = kernel_proc::reap(pid);
        if !matches!(reaped, Ok(None)) {
            state.child = None;
            live.pids.retain(|held| *held != pid);
        }
        let reaped = reaped?
            .ok_or_else(|| format!("process {pid} was seen to exit and is still running"))?;
        Ok((reaped, footprint))
    }

    /// Whether there is a live child, one that has exited and is not reaped yet among them.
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
mod tests;
