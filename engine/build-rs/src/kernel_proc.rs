//! The process calls of the table build's driver ([`crate::table_build`]), behind functions that are safe to call: the stop signals blocked and waited for ([`block_stops`], [`wait_stop`]); a pipe's end waited for with a limit and a way to be woken ([`wait_ready`]), and the two ends the driver keeps of the pipes its kernel inherits, read and written through it ([`PipeSource`], [`PipeSink`]); a spawn that hands the child exactly the descriptors it names ([`spawn`]); the relink lock taken shared without waiting ([`try_shared`]); SIGCHLD's default disposition restored ([`default_child_signal`]); the kill ([`kill`]), a child's exit waited for without reaping it ([`wait_exit`]), its peak footprint read while it is a zombie ([`peak_footprint`]) and its reap ([`reap`]); the limit on open descriptors raised ([`raise_descriptor_limit`]); and the end of this process at once ([`exit_now`]). A call into the C library is `unsafe`; this module and [`crate::peak`] are the only ones of the crate that allow it, which `engine/test_build_code_closure.py` holds.
//!
//! **Copies of the sweep crate's.** [`try_shared`], [`default_child_signal`], [`kill`], [`wait_exit`], [`peak_footprint`], `rusage_info` and [`reap`] are `engine/sweep-rs/src/sweep_proc.rs`'s functions of the same names, body for body, and `engine/test_build_code_closure.py` holds each pair to the same text. The two crates share no source, since a file they shared would join the sweeps' keys and the review corpus's stamp as well as the build's. [`block_stops`] differs from `engine/sweep-rs/src/stop_signal.rs`'s `block`: it leaves out a signal this process was started ignoring, which Linux queues while it is blocked, so a run under `nohup` outlives its terminal there too.
//!
//! **Why a pid is never signaled after its reap.** A process's pid is not reused while it is unreaped, a zombie included, so [`kill`] and [`peak_footprint`] are safe on a child the driver has not reaped. [`crate::table_build`] reaps its child under the lock its kills are made under and forgets the pid in that hold.
//!
//! **Which descriptors a child gets.** Every descriptor this crate opens closes on exec. [`spawn`] clears that mark in the child alone, between its fork and its exec, on the descriptors it is given, so of the descriptors this crate opens a child holds the pipe ends named to it and no other, and a pipe's reader meets its end when that one child exits. A descriptor this process inherited open and unmarked passes through to the child as it does through any spawn. On macOS the standard library makes a pipe and marks it in two calls, so [`pipe`] and [`spawn`] take one lock, and no fork falls between the two.

#![allow(unsafe_code)]

use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::mem::MaybeUninit;
use std::os::fd::{AsFd, AsRawFd as _, BorrowedFd, OwnedFd, RawFd};
use std::os::unix::process::CommandExt as _;
use std::path::Path;
use std::process::{Child, Command};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};

/// Held while a pipe is made and marked to close on exec, and across a spawn's fork.
static FORKING: Mutex<()> = Mutex::new(());

/// The signals [`block_stops`] blocks and [`wait_stop`] waits for.
#[derive(Clone, Copy)]
pub struct Stops(libc::sigset_t);

/// Blocks SIGINT, SIGTERM and SIGHUP in the calling thread, and so in every thread it starts after, but for one this process was started ignoring, which stays ignored; and returns the set to wait on, `None` when all three are ignored. Called before the process starts any thread, it leaves none of them able to end the process but through [`wait_stop`]. [`spawn`] starts a child with an empty mask.
pub fn block_stops() -> Result<Option<Stops>, String> {
    let mut set = MaybeUninit::<libc::sigset_t>::zeroed();
    let mut held = false;
    // SAFETY: `sigemptyset` writes the set it is given, a `sigset_t` of this frame's own.
    unsafe {
        libc::sigemptyset(set.as_mut_ptr());
    }
    for signal in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
        let mut action = MaybeUninit::<libc::sigaction>::zeroed();
        // SAFETY: with a null new action `sigaction` changes nothing and writes the present one into a buffer of this frame's own, zeroed first, whose fields are read only once the call succeeded; `sigaddset` writes the set above.
        unsafe {
            if libc::sigaction(signal, std::ptr::null(), action.as_mut_ptr()) == 0
                && action.assume_init().sa_sigaction == libc::SIG_IGN
            {
                continue;
            }
            libc::sigaddset(set.as_mut_ptr(), signal);
        }
        held = true;
    }
    // SAFETY: `pthread_sigmask` reads the set above and writes no old mask, its third argument being null.
    let status =
        unsafe { libc::pthread_sigmask(libc::SIG_BLOCK, set.as_ptr(), std::ptr::null_mut()) };
    if status != 0 {
        return Err(format!(
            "SIGINT, SIGTERM and SIGHUP cannot be blocked (error {status})"
        ));
    }
    // SAFETY: `sigemptyset` initialized the set above.
    Ok(held.then(|| Stops(unsafe { set.assume_init() })))
}

/// Waits for one of the signals [`block_stops`] blocked, and returns its number. macOS's `sigwait` can succeed without writing a number, when a second of the signals arrives before the waiting thread runs: a stop arrived all the same, and may be taken by then, so the wait is not made again and the stop is SIGTERM's, as `engine/sweep-rs/src/stop_signal.rs`'s `wait` names any but the other two.
pub fn wait_stop(stops: &Stops) -> i32 {
    loop {
        let mut signal: libc::c_int = 0;
        // SAFETY: `sigwait` reads the set it is given and writes one `c_int`, both this frame's own.
        let status = unsafe { libc::sigwait(&raw const stops.0, &raw mut signal) };
        if status == 0 {
            return stop_number(signal);
        }
    }
}

/// The stop signal `sigwait` wrote, SIGTERM where it wrote none.
fn stop_number(written: libc::c_int) -> i32 {
    if written == 0 { libc::SIGTERM } else { written }
}

/// The name of a stop signal.
pub fn stop_name(signal: i32) -> &'static str {
    match signal {
        libc::SIGINT => "SIGINT",
        libc::SIGHUP => "SIGHUP",
        _ => "SIGTERM",
    }
}

/// Ends this process at once with `status`, running nothing on the way out.
pub fn exit_now(status: i32) -> ! {
    // SAFETY: `_exit` takes one integer and does not return.
    unsafe { libc::_exit(status) }
}

/// Raises this process's soft limit on open descriptors to its hard limit, or, where the system refuses that, to `OPEN_MAX` (10240 on macOS, whose hard limit may be infinite and whose kernel takes no infinite soft one); a system that refuses both keeps its limit, and an open past it fails by name. A child inherits the limit. `kernel_exec.raise_descriptor_limit` tries the hard limit alone.
pub fn raise_descriptor_limit() {
    const OPEN_MAX: libc::rlim_t = 10_240;
    let mut limit = MaybeUninit::<libc::rlimit>::zeroed();
    // SAFETY: `getrlimit` writes one `rlimit` into a buffer of this frame's own, zeroed first, read only once the call succeeded.
    let limit = unsafe {
        if libc::getrlimit(libc::RLIMIT_NOFILE, limit.as_mut_ptr()) != 0 {
            return;
        }
        limit.assume_init()
    };
    for soft in [limit.rlim_max, OPEN_MAX.min(limit.rlim_max)] {
        if soft <= limit.rlim_cur {
            continue;
        }
        let raised = libc::rlimit {
            rlim_cur: soft,
            rlim_max: limit.rlim_max,
        };
        // SAFETY: `setrlimit` reads the one `rlimit` it is given, this frame's own.
        if unsafe { libc::setrlimit(libc::RLIMIT_NOFILE, &raw const raised) } == 0 {
            return;
        }
    }
}

/// What [`wait_ready`] ended on.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ready {
    /// The descriptor can be read or written without waiting, or has hung up, which the next read or write reports.
    Now,
    /// The wake's pipe hung up ([`Wake::wake`]).
    Woken,
    /// The limit passed.
    Late,
}

/// Waits until `end` can be read, or with `writing` written (a pipe then takes 512 bytes at least without blocking), until `wake` is woken, or until `limit` passes. A woken wake is told before a limit that has passed, and that before an end that is ready, so a caller that waits again and again within one deadline, each time for what is left of it, reads and writes nothing past it, however much there is to read or room to write.
pub fn wait_ready(
    end: BorrowedFd<'_>,
    writing: bool,
    wake: Option<&Wake>,
    limit: Option<Duration>,
) -> std::io::Result<Ready> {
    let deadline = limit.map(|limit| Instant::now() + limit);
    loop {
        let mut asked = [
            libc::pollfd {
                fd: end.as_raw_fd(),
                events: if writing { libc::POLLOUT } else { libc::POLLIN },
                revents: 0,
            },
            libc::pollfd {
                fd: wake.map_or(-1, |wake| wake.read.as_raw_fd()),
                events: libc::POLLIN,
                revents: 0,
            },
        ];
        let timeout = deadline.map_or(-1, |deadline| {
            let left = deadline.saturating_duration_since(Instant::now());
            // A millisecond more than is left, so the last wait does not end just short of the deadline and spin.
            libc::c_int::try_from(left.as_millis().saturating_add(1)).unwrap_or(libc::c_int::MAX)
        });
        // SAFETY: `poll` reads and writes the two `pollfd`s it is given, this frame's own, for descriptors the caller and `wake` keep open for the call; it passes over a negative one.
        let ready = unsafe { libc::poll(asked.as_mut_ptr(), 2, timeout) };
        if ready < 0 {
            let error = std::io::Error::last_os_error();
            if error.kind() != std::io::ErrorKind::Interrupted {
                return Err(error);
            }
        } else if wake.is_some() && asked[1].revents != 0 {
            return Ok(Ready::Woken);
        }
        if deadline.is_some_and(|deadline| Instant::now() >= deadline) {
            return Ok(Ready::Late);
        }
        if ready > 0 && asked[0].revents != 0 {
            return Ok(Ready::Now);
        }
    }
}

/// A pipe, its read end and its write end, each closing on exec.
pub fn pipe() -> std::io::Result<(OwnedFd, OwnedFd)> {
    let _forking = FORKING.lock().unwrap_or_else(PoisonError::into_inner);
    let (reader, writer) = std::io::pipe()?;
    Ok((OwnedFd::from(reader), OwnedFd::from(writer)))
}

/// What ends every wait on a pipe at once: a pipe nothing is written into, whose write end [`Wake::wake`] closes, so every [`wait_ready`] that watches it sees it hang up, then and after.
pub struct Wake {
    read: OwnedFd,
    write: Mutex<Option<OwnedFd>>,
}

impl Wake {
    pub fn new() -> std::io::Result<Self> {
        let (read, write) = pipe()?;
        Ok(Self {
            read,
            write: Mutex::new(Some(write)),
        })
    }

    pub fn wake(&self) {
        *self.write.lock().unwrap_or_else(PoisonError::into_inner) = None;
    }
}

/// What a read or a write of a pipe is refused with once its wake is woken.
fn woken() -> std::io::Error {
    std::io::Error::other("the wait for the pipe was given up")
}

/// The read end of a pipe the kernel writes, whose reads end when `wake` is woken.
pub struct PipeSource<'w> {
    file: File,
    wake: &'w Wake,
}

impl<'w> PipeSource<'w> {
    pub fn new(end: OwnedFd, wake: &'w Wake) -> Self {
        Self {
            file: File::from(end),
            wake,
        }
    }
}

impl Read for PipeSource<'_> {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        match wait_ready(self.file.as_fd(), false, Some(self.wake), None)? {
            Ready::Now => self.file.read(buffer),
            _ => Err(woken()),
        }
    }
}

/// The write end of a pipe the kernel reads, whose writes end when `wake` is woken. It writes without blocking, since a pipe that can take some bytes makes a blocking write of more wait for the rest.
pub struct PipeSink<'w> {
    file: File,
    wake: &'w Wake,
}

impl<'w> PipeSink<'w> {
    pub fn new(end: OwnedFd, wake: &'w Wake) -> std::io::Result<Self> {
        // SAFETY: `fcntl` with `F_GETFL` and `F_SETFL` reads and writes only the status flags of the descriptor `end` keeps open for the calls. The write end is this process's own open file, so the child's read end keeps blocking.
        let status = unsafe {
            let flags = libc::fcntl(end.as_raw_fd(), libc::F_GETFL);
            if flags < 0 {
                flags
            } else {
                libc::fcntl(end.as_raw_fd(), libc::F_SETFL, flags | libc::O_NONBLOCK)
            }
        };
        if status < 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(Self {
            file: File::from(end),
            wake,
        })
    }
}

impl Write for PipeSink<'_> {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        loop {
            match wait_ready(self.file.as_fd(), true, Some(self.wake), None)? {
                Ready::Now => {}
                _ => return Err(woken()),
            }
            match self.file.write(bytes) {
                Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {}
                other => return other,
            }
        }
    }

    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

/// Starts `command` with the descriptors `inherited` open in the child at their own numbers, and no other that this crate opened, as the module docstring says, and with no signal blocked, where the standard library hands a child the mask of the thread that starts it.
pub fn spawn(command: &mut Command, inherited: &[BorrowedFd<'_>]) -> std::io::Result<Child> {
    let numbers: Vec<RawFd> = inherited.iter().map(|end| end.as_raw_fd()).collect();
    // SAFETY: the closure runs in the child between its fork and its exec, where only calls that are async-signal-safe are allowed: it empties a signal set of its own frame and sets the mask to it, makes `fcntl` calls over a vector made before the fork, reads `errno`, and allocates nothing. The descriptors are open in the child, since `inherited` holds them open in this process across the fork.
    unsafe {
        command.pre_exec(move || {
            let mut none = MaybeUninit::<libc::sigset_t>::zeroed();
            libc::sigemptyset(none.as_mut_ptr());
            if libc::sigprocmask(libc::SIG_SETMASK, none.as_ptr(), std::ptr::null_mut()) < 0 {
                return Err(std::io::Error::last_os_error());
            }
            for number in &numbers {
                if libc::fcntl(*number, libc::F_SETFD, 0) < 0 {
                    return Err(std::io::Error::last_os_error());
                }
            }
            Ok(())
        });
    }
    let _forking = FORKING.lock().unwrap_or_else(PoisonError::into_inner);
    command.spawn()
}

/// The relink lock, held shared until it is dropped.
pub struct Shared {
    _file: File,
}

/// Takes the relink lock at `path` shared without waiting, as `kernel_exec._RelinkLock` takes it with `LOCK_SH`, making the file and its directory when they are missing: `None` while a build holds it exclusively.
pub fn try_shared(path: &Path) -> Result<Option<Shared>, String> {
    if let Some(parent) = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
    {
        std::fs::create_dir_all(parent)
            .map_err(|error| format!("{}: {error}", parent.display()))?;
    }
    let file = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .open(path)
        .map_err(|error| format!("{}: {error}", path.display()))?;
    loop {
        // SAFETY: `flock` reads only the descriptor it is given, which `file` keeps open for the call.
        let status = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_SH | libc::LOCK_NB) };
        if status == 0 {
            return Ok(Some(Shared { _file: file }));
        }
        let error = std::io::Error::last_os_error();
        match error.raw_os_error() {
            Some(libc::EINTR) => {}
            Some(libc::EWOULDBLOCK) => return Ok(None),
            _ => return Err(format!("{}: {error}", path.display())),
        }
    }
}

/// Gives SIGCHLD its default disposition. On Linux a process started with SIGCHLD ignored, which an ignoring parent passes on through `exec`, has its children reaped by the kernel as they exit, so [`wait_exit`] would find no child and no peak could be read; macOS reaps none for an ignore inherited through `exec`. The driver restores the default before it starts its kernel, which starts with it.
pub fn default_child_signal() {
    // SAFETY: `signal` with `SIG_DFL` installs no handler and touches no memory of this process.
    unsafe {
        libc::signal(libc::SIGCHLD, libc::SIG_DFL);
    }
}

/// Sends SIGKILL to `pid`, which the caller has not reaped; a process already gone is no error.
pub fn kill(pid: u32) {
    let Ok(pid) = libc::pid_t::try_from(pid) else {
        return;
    };
    // SAFETY: `kill` takes two integers and touches no memory of this process.
    unsafe {
        libc::kill(pid, libc::SIGKILL);
    }
}

/// Waits for the child `pid` to exit without reaping it (`waitid` with `WEXITED | WNOWAIT`), so its peak footprint can still be read and its pid is not reused.
pub fn wait_exit(pid: u32) -> Result<(), String> {
    let id = libc::id_t::from(pid);
    loop {
        let mut info = MaybeUninit::<libc::siginfo_t>::zeroed();
        // SAFETY: `waitid` writes one `siginfo_t` into the buffer it is given, which is that struct's own, zeroed first.
        let status = unsafe {
            libc::waitid(
                libc::P_PID,
                id,
                info.as_mut_ptr(),
                libc::WEXITED | libc::WNOWAIT,
            )
        };
        if status == 0 {
            return Ok(());
        }
        let error = std::io::Error::last_os_error();
        if error.raw_os_error() != Some(libc::EINTR) {
            return Err(format!("waiting for process {pid}: {error}"));
        }
    }
}

/// The most memory the unreaped process `pid` has cost the machine in its life, in bytes, `peak_rss.peak_footprint_bytes`: `proc_pid_rusage`'s `ri_lifetime_max_phys_footprint` on macOS, and none elsewhere, where a zombie's `/proc/<pid>/status` carries no `VmHWM`.
pub fn peak_footprint(pid: u32) -> Option<u64> {
    #[cfg(target_os = "macos")]
    {
        rusage_info(pid).map(|info| info.ri_lifetime_max_phys_footprint)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = pid;
        None
    }
}

#[cfg(target_os = "macos")]
fn rusage_info(pid: u32) -> Option<libc::rusage_info_v4> {
    let pid = libc::c_int::try_from(pid).ok()?;
    let mut info = MaybeUninit::<libc::rusage_info_v4>::zeroed();
    // SAFETY: `proc_pid_rusage` writes at most one `rusage_info_v4` for the `RUSAGE_INFO_V4` flavor into the buffer it is given, which is that struct's own, zeroed first.
    let status = unsafe {
        libc::proc_pid_rusage(
            pid,
            libc::RUSAGE_INFO_V4,
            info.as_mut_ptr().cast::<libc::rusage_info_t>(),
        )
    };
    // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
    (status == 0).then(|| unsafe { info.assume_init() })
}

/// What a child's reap gives: its exit status as `subprocess.Popen.returncode` gives it, a negative signal number for a process a signal ended, and its resident peak in bytes (`ru_maxrss`, bytes on macOS and KiB elsewhere).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Reaped {
    pub returncode: i32,
    pub resident: u64,
}

/// Reaps the child `pid` without waiting (`wait4` with `WNOHANG`), for a process [`wait_exit`] has seen exit, so the call returns at once: `None` when it has not exited after all.
pub fn reap(pid: u32) -> Result<Option<Reaped>, String> {
    let wanted = libc::pid_t::try_from(pid).map_err(|_| format!("{pid} is not a pid"))?;
    loop {
        let mut status: libc::c_int = 0;
        let mut usage = MaybeUninit::<libc::rusage>::zeroed();
        // SAFETY: `wait4` writes one `c_int` and one `rusage` into buffers of this frame's own, the second zeroed first.
        let got =
            unsafe { libc::wait4(wanted, &raw mut status, libc::WNOHANG, usage.as_mut_ptr()) };
        if got == wanted {
            // SAFETY: the call reaped the child, so it filled the rusage, which was zeroed before it.
            let usage = unsafe { usage.assume_init() };
            let maxrss = u64::try_from(usage.ru_maxrss).unwrap_or(0);
            let resident = if cfg!(target_os = "macos") {
                maxrss
            } else {
                maxrss * 1024
            };
            let returncode = if libc::WIFSIGNALED(status) {
                -libc::WTERMSIG(status)
            } else {
                libc::WEXITSTATUS(status)
            };
            return Ok(Some(Reaped {
                returncode,
                resident,
            }));
        }
        if got == 0 {
            return Ok(None);
        }
        let error = std::io::Error::last_os_error();
        if error.raw_os_error() != Some(libc::EINTR) {
            return Err(format!("reaping process {pid}: {error}"));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A child's exit is seen without reaping it, its peak footprint and its exit status are read once it is a zombie, and its reap gives the status `Popen` gives: the exit code, or the negative signal number of a kill. `engine/sweep-rs/src/sweep_proc.rs` holds its own copies to the same test.
    #[test]
    #[allow(clippy::zombie_processes)] // each child is reaped by its pid, as the driver reaps its kernel
    fn a_child_is_waited_for_read_and_reaped_in_that_order() {
        let child = spawn(Command::new("sh").args(["-c", "exit 7"]), &[]).expect("starts");
        let pid = child.id();
        wait_exit(pid).expect("the child exits");
        if cfg!(target_os = "macos") {
            assert!(peak_footprint(pid).is_some_and(|peak| peak > 0));
        }
        let reaped = reap(pid).expect("the reap").expect("an exited child");
        assert_eq!(reaped.returncode, 7);
        assert!(reaped.resident > 0);
        assert!(reap(pid).is_err(), "a child is reaped once");
        let sleeper = spawn(Command::new("sleep").arg("60"), &[]).expect("starts");
        assert_eq!(reap(sleeper.id()).expect("no error"), None);
        kill(sleeper.id());
        wait_exit(sleeper.id()).expect("the kill ends it");
        assert_eq!(
            reap(sleeper.id())
                .expect("the reap")
                .map(|reaped| reaped.returncode),
            Some(-libc::SIGKILL)
        );
    }

    /// A wait that succeeds and names no signal is a stop's, SIGTERM's, whose number and name agree; a named one keeps its number.
    #[test]
    fn a_stop_with_no_number_is_a_sigterm() {
        assert_eq!(stop_number(0), libc::SIGTERM);
        for signal in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
            assert_eq!(stop_number(signal), signal);
        }
    }

    /// The relink lock is taken shared beside another shared holder, and not while a build holds it exclusively.
    #[test]
    fn the_relink_lock_is_shared_and_refused_under_a_build() {
        let directory =
            std::env::temp_dir().join(format!("ams-build-relink-{}", std::process::id()));
        let path = directory.join("nested").join(".relink.lock");
        let first = try_shared(&path).expect("the lock").expect("free");
        let second = try_shared(&path)
            .expect("the lock")
            .expect("shared beside the first");
        drop((first, second));
        let file = File::open(&path).expect("made");
        // SAFETY: `flock` reads only the descriptor `file` keeps open.
        assert_eq!(unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX) }, 0);
        assert!(try_shared(&path).expect("no error").is_none());
        drop(file);
        let deadline = Instant::now() + Duration::from_secs(5);
        while try_shared(&path).expect("no error").is_none() {
            assert!(Instant::now() < deadline, "the lock stayed held");
            std::thread::sleep(Duration::from_millis(10));
        }
        let _ = std::fs::remove_dir_all(directory);
    }

    /// A child holds the descriptors its spawn names, at their numbers, and not the others this process has open, and starts with no signal blocked though the thread that starts it blocks some.
    #[test]
    #[allow(clippy::zombie_processes)] // reaped by its pid
    fn a_child_inherits_the_named_descriptors_alone() {
        // A test run that ignores the signal hands that on.
        let mut ignores = Command::new("sh");
        ignores.args(["-c", "kill -TERM $$; exit 0"]);
        if ignores.status().expect("runs").success() {
            return;
        }
        let (named, named_write) = pipe().expect("a pipe");
        let (other, _other_write) = pipe().expect("a pipe");
        let blocked = std::thread::spawn(move || {
            block_stops().expect("blocked");
            let script = format!(
                "[ -e /dev/fd/{} ] || exit 3; [ ! -e /dev/fd/{} ] || exit 4; kill -TERM $$; exit 5",
                named.as_raw_fd(),
                other.as_raw_fd()
            );
            let child =
                spawn(Command::new("sh").args(["-c", &script]), &[named.as_fd()]).expect("starts");
            wait_exit(child.id()).expect("exits");
            reap(child.id()).expect("the reap").expect("exited")
        });
        assert_eq!(
            blocked.join().expect("no panic").returncode,
            -libc::SIGTERM,
            "the child holds the one and not the other, and its own SIGTERM ends it"
        );
        drop(named_write);
    }

    /// A wait on a pipe ends when the pipe is ready, when its limit passes, whether or not the pipe is ready by then, and when its wake is woken; a source and a sink whose wake is woken refuse, and a woken wake stays so.
    #[test]
    fn a_wait_on_a_pipe_ends_at_its_limit_or_when_woken() {
        let wake = Wake::new().expect("a pipe");
        let (read, write) = pipe().expect("a pipe");
        let short = Some(Duration::from_millis(30));
        let began = Instant::now();
        assert_eq!(
            wait_ready(read.as_fd(), false, Some(&wake), short).expect("polled"),
            Ready::Late
        );
        assert!(began.elapsed() >= Duration::from_millis(30));
        let ample = Some(Duration::from_secs(60));
        assert_eq!(
            wait_ready(write.as_fd(), true, Some(&wake), ample).expect("polled"),
            Ready::Now
        );
        assert_eq!(
            wait_ready(write.as_fd(), true, Some(&wake), Some(Duration::ZERO)).expect("polled"),
            Ready::Late
        );
        let mut sink = PipeSink::new(write, &wake).expect("a sink");
        sink.write_all(b"held").expect("written");
        assert_eq!(
            wait_ready(read.as_fd(), false, Some(&wake), None).expect("polled"),
            Ready::Now
        );
        let mut source = PipeSource::new(read, &wake);
        let mut taken = [0u8; 4];
        source.read_exact(&mut taken).expect("read");
        assert_eq!(&taken, b"held");
        std::thread::scope(|scope| {
            let filled = scope.spawn(|| sink.write_all(&vec![0u8; 1 << 20]));
            let waited = scope.spawn(|| {
                // The sink's pipe fills and its write waits; nothing reads it.
                std::thread::sleep(Duration::from_millis(50));
                wake.wake();
            });
            waited.join().expect("no panic");
            assert!(filled.join().expect("no panic").is_err());
        });
        assert!(source.read(&mut taken).is_err());
    }
}
