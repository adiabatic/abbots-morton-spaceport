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
mod tests {
    use super::*;

    /// An input that always has more to read is given up at its limit, as one that has nothing is, and so are bytes for a stream whose reader takes them as they come but not all of them in time.
    #[test]
    fn a_stream_that_is_always_ready_has_its_limit() {
        let (read, write) = kernel_proc::pipe().expect("a pipe");
        std::thread::spawn(move || {
            let mut endless = std::fs::File::from(write);
            // It ends well past the limit, so a read that has none ends too.
            let ends = Instant::now() + Duration::from_secs(3);
            while Instant::now() < ends && endless.write_all(&[b'x'; 64]).is_ok() {}
        });
        let path = format!("/dev/fd/{}", std::os::fd::AsRawFd::as_raw_fd(&read));
        let refused = read_input("the endless input", &path, Duration::from_millis(100));
        assert_eq!(
            refused.err(),
            Some(format!(
                "{path}: the endless input did not end within 0.1 seconds"
            ))
        );
        // A file is ready at every look, where a pipe's writer may leave a gap. This one holds nothing on the disk, and takes many times the limit to read.
        let path = std::env::temp_dir().join(format!("ams-build-long-{}", std::process::id()));
        let long = std::fs::File::create(&path).and_then(|file| file.set_len(1 << 28));
        long.expect("makeable");
        let path = path.to_str().expect("Unicode");
        let refused = read_input("the long input", path, Duration::from_millis(2));
        let _ = std::fs::remove_file(path);
        assert_eq!(
            refused.err(),
            Some(format!(
                "{path}: the long input did not end within 0.002 seconds"
            ))
        );
        let (read, write) = kernel_proc::pipe().expect("a pipe");
        let taken = std::thread::spawn(move || {
            std::io::copy(&mut std::fs::File::from(read), &mut std::io::sink())
        });
        // Tens of thousands of pieces, which take many times the limit.
        let bytes = vec![b'x'; 1 << 25];
        let refused = write_bounded(write.as_fd(), &bytes, Duration::from_millis(10));
        drop(write);
        assert_eq!(
            refused.err(),
            Some("the reader did not take it all within 0.01 seconds".to_owned())
        );
        let taken = taken.join().expect("no panic").expect("read");
        assert!(taken < bytes.len() as u64);
    }

    /// Starts `sleep` for `seconds` as `branch`'s child, and returns its pid.
    fn asleep(branch: &Watch, seconds: &str) -> u32 {
        let mut command = std::process::Command::new("sleep");
        command.arg(seconds);
        // Without this process's own streams, whose reader would wait for the sleep to end.
        for stream in [std::process::Command::stdout, std::process::Command::stderr] {
            stream(&mut command, std::process::Stdio::null());
        }
        let started = branch.start_child(
            |_| {},
            || {
                #[allow(clippy::zombie_processes)] // reaped by its pid
                let child = kernel_proc::spawn(&mut command, &[]).expect("sleep starts");
                Ok((child.id(), ()))
            },
        );
        started.expect("starts").0
    }

    /// The children an abandoned run kills are every branch's: one that is reaped is none of them, nor is one whose wait or reap failed, whose pid may be another process's; one seen to exit that has not after all still is.
    #[test]
    fn the_live_children_are_the_ones_a_signal_may_go_to() {
        let watch = Watch::new();
        let branches = [(); 5].map(|()| watch.branch());
        let reaped = asleep(&branches[0], "0");
        branches[0].wait_child(reaped).expect("exits");
        assert_eq!(watch.live().pids, [reaped], "a zombie is still a child");
        assert_eq!(branches[0].reap_child().expect("reaped").0.returncode, 0);
        // Reaped behind the watch's back, as nothing in the driver does.
        let gone = |branch: &Watch| {
            let pid = asleep(branch, "0");
            kernel_proc::wait_exit(pid).expect("exits");
            kernel_proc::reap(pid).expect("no error").expect("exited");
            assert_eq!(watch.live().pids, [pid]);
            pid
        };
        let pid = gone(&branches[1]);
        assert!(branches[1].wait_child(pid).is_err());
        assert!(watch.live().pids.is_empty() && !branches[1].has_child());
        gone(&branches[2]);
        assert!(branches[2].reap_child().is_err());
        assert!(watch.live().pids.is_empty() && !branches[2].has_child());

        let sleeping = [asleep(&branches[3], "60"), asleep(&branches[4], "60")];
        let early = branches[3].reap_child().expect_err("it has not exited");
        assert!(early.contains("is still running"), "{early}");
        assert!(branches[3].has_child());
        assert_eq!(watch.live().pids, sleeping);
        watch.kill_for_good();
        for (branch, pid) in branches[3..].iter().zip(sleeping) {
            branch.wait_child(pid).expect("exits");
            assert_eq!(branch.reap_child().expect("reaped").0.returncode, -9);
        }
        assert!(watch.live().pids.is_empty());
    }

    /// A stop recorded on the run's own watch is what a branch's run ends by from that moment, before the stop has reached the branch itself.
    #[test]
    fn a_branch_ends_by_the_stop_of_the_run() {
        let watch = Watch::new();
        let branch = watch.branch();
        let failure = Failure::Error("stderr: it is full".to_owned());
        assert_eq!(branch.verdict(&failure).1, 1);
        let (told, asked) = std::sync::mpsc::channel();
        let (asking, failed) = (Arc::clone(&branch), failure.clone());
        // The run's own child is told of the stop before any branch is.
        let started = watch.start_child(
            move |_| {
                let reached = asking.state().stop;
                told.send((reached, asking.verdict(&failed))).expect("held");
            },
            || {
                #[allow(clippy::zombie_processes)] // the watch reaps it
                let child = kernel_proc::spawn(&mut std::process::Command::new("true"), &[])
                    .expect("true starts");
                Ok((child.id(), ()))
            },
        );
        let (pid, ()) = started.expect("starts");
        watch.stop(2);
        let stopped = ("stopped by SIGINT".to_owned(), 130);
        assert_eq!(asked.recv(), Ok((None, stopped.clone())));
        assert_eq!(branch.verdict(&failure), stopped);
        assert_eq!(watch.branch().branch().verdict(&failure), stopped);
        watch.wait_child(pid).expect("exits");
        watch.reap_child().expect("reaped");
    }

    /// A branch the run gives up has its child killed, starts none, nor does a branch of its own made after it, and nothing else of the run is touched: no stop is recorded, and the run's own branch and its verdicts go on. A stop after it is the one the run ends by.
    #[test]
    fn a_branch_given_up_ends_alone() {
        let watch = Watch::new();
        let (given_up, beside) = (watch.branch(), watch.branch());
        let below = given_up.branch();
        let pids = [asleep(&given_up, "60"), asleep(&below, "60")];
        let other = asleep(&beside, "60");
        given_up.end();
        for (branch, pid) in [&given_up, &below].into_iter().zip(pids) {
            branch.wait_child(pid).expect("exits");
            assert_eq!(branch.reap_child().expect("reaped").0.returncode, -9);
        }
        for ended in [&given_up, &below, &given_up.branch()] {
            assert_eq!(ended.check(), Err(Failure::GivenUp));
            assert_eq!(ended.proceed(false), Err(Failure::GivenUp));
            let started = ended.start_child(
                |_| {},
                || -> Result<(u32, ()), Failure> {
                    unreachable!("nothing starts under a branch that is given up")
                },
            );
            assert_eq!(started, Err(Failure::GivenUp));
        }
        assert_eq!(watch.live().pids, [other]);
        assert_eq!((watch.check(), beside.check()), (Ok(()), Ok(())));
        let failure = Failure::Error("it is full".to_owned());
        assert_eq!(given_up.verdict(&failure), ("it is full".to_owned(), 1));
        assert_eq!(given_up.verdict(&Failure::GivenUp).1, 1);
        watch.stop(15);
        assert_eq!(given_up.verdict(&Failure::GivenUp).1, 143);
        beside.wait_child(other).expect("exits");
        beside.reap_child().expect("reaped");
    }

    /// What is done as the process ends runs once, whichever branch ends it, and is not waited for past its time.
    #[test]
    fn a_parting_runs_once_and_is_not_waited_out() {
        let watch = Watch::new();
        let (told, ran) = std::sync::mpsc::channel();
        watch.parting(move || told.send(()).expect("held"));
        watch.branch().part();
        watch.part();
        assert_eq!(ran.iter().count(), 1);
        watch.parting(|| std::thread::sleep(Duration::from_secs(60)));
        let began = std::time::Instant::now();
        watch.part();
        assert!(began.elapsed() < Duration::from_secs(30));
    }

    /// Two threads that end the process at once, a stop's whose grace has passed and an abandoned wait's, both wait for what is done as it ends, whichever starts it, so neither ends the process with it half done.
    #[test]
    fn a_second_end_waits_for_the_first_one_s_parting() {
        let watch = Watch::new();
        let done = Arc::new(AtomicBool::new(false));
        let (began, begun) = std::sync::mpsc::channel();
        let parted = Arc::clone(&done);
        watch.parting(move || {
            began.send(()).expect("waited for");
            std::thread::sleep(Duration::from_millis(200));
            parted.store(true, Ordering::SeqCst);
        });
        std::thread::scope(|scope| {
            let first = scope.spawn(|| {
                watch.branch().part();
                done.load(Ordering::SeqCst)
            });
            begun.recv().expect("it begins");
            watch.part();
            assert!(done.load(Ordering::SeqCst), "the second did not wait");
            assert!(first.join().expect("no panic"), "the first did not wait");
        });
    }

    /// Runs `watched` over a branch whose child is being started, a child that is there already on the branch after it, and `finish`, which ends the slow start. The child is a process by then with `spawned`, and is made only once the start goes on without. The start is ended whatever `watched` finds, and what it returns comes back with how the child it started ended and what it was told.
    fn over_a_slow_start<T>(
        watch: &Watch,
        spawned: bool,
        watched: impl FnOnce(&Arc<Watch>, u32) -> T,
    ) -> (T, i32, Vec<i32>) {
        let (slow, later) = (watch.branch(), watch.branch());
        let other = asleep(&later, "60");
        let (told, heard) = std::sync::mpsc::channel();
        let (began, starting) = std::sync::mpsc::channel();
        let (go_on, waits) = std::sync::mpsc::channel::<()>();
        std::thread::scope(|scope| {
            let starting_one = Arc::clone(&slow);
            let starts = scope.spawn(move || {
                let started = starting_one.start_child(
                    move |signal| told.send(signal).expect("heard"),
                    || {
                        let mut command = std::process::Command::new("sleep");
                        command.arg("60");
                        #[allow(clippy::zombie_processes)] // the watch reaps it
                        let mut spawn =
                            || kernel_proc::spawn(&mut command, &[]).expect("sleep starts");
                        let early = spawned.then(&mut spawn);
                        began.send(()).expect("waited for");
                        waits.recv().expect("the test goes on");
                        Ok((early.unwrap_or_else(spawn).id(), ()))
                    },
                );
                started.expect("it had begun").0
            });
            starting.recv().expect("it begins");
            let found = watched(&later, other);
            go_on.send(()).expect("it waits");
            let pid = starts.join().expect("starts");
            slow.wait_child(pid).expect("exits");
            let ended = slow.reap_child().expect("reaped").0.returncode;
            (found, ended, heard.try_iter().collect())
        })
    }

    /// What `call` returns when it does within ten seconds, more than anything here takes that waits for no start. It is left to end by itself when it does not.
    fn soon<T: Send + 'static>(
        watch: &Arc<Watch>,
        call: impl FnOnce(&Watch) -> T + Send + 'static,
    ) -> Option<T> {
        let (done, ended) = std::sync::mpsc::channel();
        let watch = Arc::clone(watch);
        std::thread::spawn(move || {
            let _ = done.send(call(&watch));
        });
        ended.recv_timeout(Duration::from_secs(10)).ok()
    }

    /// Waits for `branch`'s child `pid` to exit, reaps it and returns its status.
    fn reaped(branch: &Watch, pid: u32) -> Result<i32, String> {
        branch.wait_child(pid)?;
        branch.reap_child().map(|(reaped, _)| reaped.returncode)
    }

    /// A stop that comes while one branch's child is being started kills the others' at once, which are reaped at once too, and the one being started as soon as its start returns, whether or not it was a process when the stop came. No other starts, and nothing is committed.
    #[test]
    fn a_stop_does_not_wait_for_a_start() {
        for spawned in [false, true] {
            let watch = Arc::new(Watch::new());
            watch.begin().expect("no stop yet");
            let (found, ended, told) = over_a_slow_start(&watch, spawned, |later, other| {
                let stage = soon(&watch, |watch| watch.stop(2));
                (stage, soon(later, move |later| reaped(later, other)))
            });
            assert_eq!(found, (Some(Stage::Running), Some(Ok(-9))), "{spawned}");
            assert_eq!((ended, told), (-9, vec![2]), "{spawned}");
            let stopped = Err(Failure::Stopped(2));
            assert_eq!(watch.proceed(true), stopped);
            let refused = none_starts(&watch);
            assert_eq!(refused.err(), stopped.err());
            assert!(watch.live().pids.is_empty());
        }
    }

    /// What gives a part of the run up does not wait for a start of it: the children it has are killed at once, and the one being started as its start returns, its caller told. No other starts there, and the rest of the run goes on.
    #[test]
    fn giving_a_part_up_does_not_wait_for_a_start() {
        for spawned in [false, true] {
            let run = Watch::new();
            run.begin().expect("no stop yet");
            let part = run.branch();
            let (found, ended, told) = over_a_slow_start(&part, spawned, |later, other| {
                let given_up = soon(&part, Watch::end);
                (given_up, soon(later, move |later| reaped(later, other)))
            });
            assert_eq!(found, (Some(()), Some(Ok(-9))), "{spawned}");
            assert_eq!((ended, told), (-9, vec![libc::SIGKILL]), "{spawned}");
            assert_eq!(none_starts(&part).err(), Some(Failure::GivenUp));
            assert!(run.live().pids.is_empty());
            let goes_on = run.branch();
            let pid = asleep(&goes_on, "0");
            assert_eq!(reaped(&goes_on, pid), Ok(0));
            assert_eq!(run.proceed(true), Ok(()));
        }
    }

    /// What a branch of `watch` answers a start that must not be made.
    fn none_starts(watch: &Watch) -> Result<(u32, ()), Failure> {
        watch
            .branch()
            .start_child(|_| {}, || panic!("a start that is refused is not made"))
    }

    /// A stop that is too late leaves a child that is being started alone, and tells its caller nothing.
    #[test]
    fn a_stop_too_late_kills_no_child_that_is_being_started() {
        let watch = Arc::new(Watch::new());
        watch.proceed(true).expect("no stop yet");
        let (told, heard) = std::sync::mpsc::channel();
        let started = watch.branch().start_child(
            move |signal| told.send(signal).expect("heard"),
            || {
                assert_eq!(soon(&watch, |watch| watch.stop(2)), Some(Stage::Decided));
                let mut command = std::process::Command::new("sh");
                command.args(["-c", "sleep 0.2; exit 7"]);
                #[allow(clippy::zombie_processes)] // reaped by its pid
                let child = kernel_proc::spawn(&mut command, &[]).expect("sh starts");
                Ok((child.id(), ()))
            },
        );
        let (pid, ()) = started.expect("starts");
        kernel_proc::wait_exit(pid).expect("exits");
        let ended = kernel_proc::reap(pid).expect("no error").expect("exited");
        assert_eq!(ended.returncode, 7);
        assert!(heard.try_iter().next().is_none());
    }

    /// What ends an abandoned run does not wait for a start either: the child that was being started is killed as its start returns, and no other starts.
    #[test]
    fn abandoning_a_run_does_not_wait_for_a_start() {
        for spawned in [false, true] {
            let watch = Watch::new();
            let (found, ended, told) = over_a_slow_start(&watch, spawned, |later, other| {
                let killed = soon(later, Watch::kill_for_good);
                (killed, soon(later, move |later| reaped(later, other)))
            });
            assert_eq!(found, (Some(()), Some(Ok(-9))), "{spawned}");
            assert_eq!((ended, told), (-9, Vec::new()), "{spawned}");
            let refused = none_starts(&watch);
            assert!(matches!(refused, Err(Failure::Error(_))));
        }
    }

    /// Says to a test that it is the process it runs itself as, and what it is asked there.
    const ASKED: &str = "AMS_TEST_WATCH";

    /// Runs the test `name` of this module as a process of its own that is asked `asked`, and returns its status, its stderr and how long it ran.
    fn alone(name: &str, asked: &str) -> (Option<i32>, String, Duration) {
        let began = Instant::now();
        let output = std::process::Command::new(std::env::current_exe().expect("this test"))
            .args(["--exact", "--test-threads=1"])
            .arg(format!("table_build::watch::tests::{name}"))
            .env(ASKED, asked)
            .output()
            .expect("runs");
        let errors = String::from_utf8_lossy(&output.stderr).into_owned();
        (output.status.code(), errors, began.elapsed())
    }

    fn asked() -> Option<String> {
        std::env::var_os(ASKED).map(|asked| asked.into_string().expect("Unicode"))
    }

    /// A run abandoned from one branch kills every other's child and ends with the message and exit 1, or as stopped when the run's own watch has a stop recorded. It does not wait for a child that is being started, whose pipes break with the process.
    #[test]
    fn an_abandoned_run_kills_every_child() {
        if let Some(asked) = asked() {
            let (signal, path) = asked.split_once(' ').expect("two words");
            let watch = Watch::new();
            let branches = [(); 4].map(|()| watch.branch());
            let mut pids = vec![asleep(&branches[1], "60"), asleep(&branches[2], "60")];
            let (began, starting) = std::sync::mpsc::channel();
            let slow = Arc::clone(&branches[3]);
            std::thread::spawn(move || {
                // It reads its input to the end, as the kernel does.
                let mut command = std::process::Command::new("cat");
                command
                    .stdin(std::process::Stdio::piped())
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null());
                slow.start_child(
                    |_| {},
                    || {
                        #[allow(clippy::zombie_processes)] // it outlives this process
                        let child = kernel_proc::spawn(&mut command, &[]).expect("cat starts");
                        began.send(child.id()).expect("waited for");
                        std::thread::sleep(Duration::from_secs(30));
                        Ok((child.id(), child))
                    },
                )
            });
            pids.push(starting.recv().expect("it starts"));
            let pids: Vec<String> = pids.iter().map(u32::to_string).collect();
            std::fs::write(path, pids.join(" ")).expect("writable");
            match signal.parse().expect("a number") {
                0 => {}
                signal => {
                    // As a stop is that no branch has been told of.
                    watch.stopped.set(signal).expect("the first");
                }
            }
            branches[0].abandon("a thread of the run does not end");
        }
        for (signal, status, message) in [
            (0, 1, "ams-build: a thread of the run does not end\n"),
            (15, 143, "ams-build: stopped by SIGTERM\n"),
        ] {
            let name = format!("ams-build-abandons-{}-{signal}", std::process::id());
            let path = std::env::temp_dir().join(name);
            let asked = format!("{signal} {}", path.display());
            let (code, errors, took) = alone("an_abandoned_run_kills_every_child", &asked);
            assert_eq!(code, Some(status), "{errors}");
            assert!(errors.ends_with(message), "{errors}");
            assert!(took < Duration::from_secs(20), "it waited for the start");
            let pids = std::fs::read_to_string(&path).expect("written");
            let _ = std::fs::remove_file(&path);
            assert_eq!(pids.split(' ').count(), 3);
            for pid in pids.split(' ') {
                let deadline = Instant::now() + Duration::from_secs(20);
                let alive = || {
                    let mut probe = std::process::Command::new("kill");
                    let probe = probe.args(["-0", pid]).stderr(std::process::Stdio::null());
                    probe.status().expect("kill runs").success()
                };
                while alive() {
                    assert!(Instant::now() < deadline, "{pid} is alive");
                    std::thread::sleep(Duration::from_millis(10));
                }
            }
        }
    }

    /// A run that a stop cannot bring to its end ends once its grace has passed since the stop, as stopped.
    #[test]
    fn a_stop_is_never_waited_out() {
        if asked().is_some() {
            let stops = kernel_proc::block_stops().expect("blocked").expect("some");
            let watch = Arc::new(Watch::new());
            watch.set_grace(Duration::from_secs(1));
            watch.listen(stops);
            watch.begin().expect("no stop yet");
            let own = std::process::id().to_string();
            let sent = std::process::Command::new("kill")
                .args(["-TERM", &own])
                .status();
            assert!(sent.expect("kill runs").success());
            std::thread::sleep(Duration::from_secs(60));
            return;
        }
        // A test run that ignores the signal hands that on.
        let ignores = std::process::Command::new("sh")
            .args(["-c", "kill -TERM $$; exit 0"])
            .status();
        if ignores.expect("runs").success() {
            return;
        }
        // Every thread of the process starts with the signals blocked, as the thread that starts it has them, so the one that waits for them gets them.
        let ran = std::thread::spawn(|| {
            kernel_proc::block_stops().expect("blocked");
            alone("a_stop_is_never_waited_out", "1")
        });
        let (code, errors, took) = ran.join().expect("runs");
        assert_eq!(code, Some(143), "{errors}");
        assert!(
            errors.ends_with("ams-build: stopped by SIGTERM\n"),
            "{errors}"
        );
        assert!(took >= Duration::from_secs(1) && took < Duration::from_secs(30));
    }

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

    /// A stop reaches every branch, the ones made after it too, and a branch that is gone is no obstacle; one that comes too late reaches none.
    #[test]
    fn a_stop_reaches_the_branches() {
        let stopped = Err(Failure::Stopped(2));
        let watch = Watch::new();
        assert_eq!(watch.begin(), Ok(()));
        let (before, gone) = (watch.branch(), watch.branch());
        drop(gone);
        assert_eq!(before.check(), Ok(()));
        assert_eq!(watch.stop(2), Stage::Running);
        assert_eq!(before.check(), stopped);
        assert_eq!(watch.branch().check(), stopped);
        let watch = Watch::new();
        let branch = watch.branch();
        assert_eq!(watch.proceed(true), Ok(()));
        assert_eq!(watch.stop(2), Stage::Decided);
        assert_eq!(branch.check(), Ok(()));
    }
}
