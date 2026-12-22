//! The process calls of the sweep driver ([`crate::sweep_run`]), each made as `engine/tools/peak_rss.py` or `engine/tools/sweep_binary.py` makes it for the engine's other children: the units' lifeline ([`UnitLifeline`]), a pipe whose read end every unit's process inherits and whose write end only the driver holds, so the units end when the driver does, by any means; the relink lock taken shared without waiting ([`try_shared`]), as `sweep_binary.spawn` takes it for a spawn; whether the driver's own lifeline has hung up, asked without waiting ([`hung_up`]); SIGCHLD's default disposition restored ([`default_child_signal`]); the kill ([`kill`]); a unit's exit waited for without reaping it ([`wait_exit`], `os.waitid` with `WNOWAIT`), its peak footprint read while it is a zombie ([`peak_footprint`], `peak_rss.peak_footprint_bytes`) and its reap without waiting ([`reap`], `os.wait4`, whose rusage gives its resident peak); a running unit's footprint now ([`footprint_now`], `peak_rss.footprint_bytes`) and the machine's swap in use ([`swap_used`], `peak_rss.swap_used_bytes`), which the deep sweep's report shows; and a time of day as the report writes it ([`day_and_time`], `time.strftime('%a %H:%M', time.localtime(…))`). A call into the C library is `unsafe`; this module, [`crate::stop_signal`], [`crate::peak`], [`crate::store_lock`], [`crate::rename_swap`] and [`crate::hb`] are the only ones that allow it, behind functions that are safe to call.
//!
//! **Why a pid is never signaled after its reap.** A process's pid is not reused while it is unreaped, a zombie included, so [`kill`] and [`peak_footprint`] are safe on any unit the driver has not reaped. [`crate::sweep_run`] reaps a unit only through [`reap`], under the same lock as its kills, and forgets the pid in that hold, so no kill can reach a later process that took the pid.

#![allow(unsafe_code)]

use std::fs::{File, OpenOptions};
use std::mem::MaybeUninit;
use std::os::fd::{AsRawFd as _, OwnedFd};
use std::path::Path;

/// The units' lifeline: the read end every unit's process inherits under its own descriptor number and names as `--lifeline=/dev/fd/<n>`, and the write end the driver holds until it exits. When the driver ends, by any signal, SIGKILL among them, the kernel closes the write end, every unit's read sees the end of the file, and each unit stops at once ([`crate::lifeline`]).
pub struct UnitLifeline {
    read: OwnedFd,
    _write: OwnedFd,
}

impl UnitLifeline {
    /// Opens the pipe: both ends close on exec as `std::io::pipe` makes them, so no process the driver starts inherits the write end, and the read end is then made inheritable.
    pub fn open() -> Result<Self, String> {
        let (reader, writer) =
            std::io::pipe().map_err(|error| format!("the units' lifeline: {error}"))?;
        let read = OwnedFd::from(reader);
        let write = OwnedFd::from(writer);
        // SAFETY: `fcntl` with `F_GETFD` and `F_SETFD` reads and writes only the flags of a descriptor `read` keeps open for the calls.
        let status = unsafe {
            let flags = libc::fcntl(read.as_raw_fd(), libc::F_GETFD);
            if flags < 0 {
                flags
            } else {
                libc::fcntl(read.as_raw_fd(), libc::F_SETFD, flags & !libc::FD_CLOEXEC)
            }
        };
        if status < 0 {
            return Err(format!(
                "the units' lifeline: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(Self {
            read,
            _write: write,
        })
    }

    /// The path a unit names the read end by.
    pub fn path(&self) -> String {
        format!("/dev/fd/{}", self.read.as_raw_fd())
    }
}

/// The relink lock, held shared until it is dropped.
pub struct Shared {
    _file: File,
}

/// Takes the relink lock at `path` shared without waiting, as `sweep_binary._RelinkLock` takes it with `LOCK_SH`, making the file and its directory when they are missing: `None` while a build holds it exclusively.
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

/// Whether every write end of the pipe `file` reads from has closed, asked of `poll` without waiting (`POLLHUP`): for the driver's `--lifeline`, whether the caller has gone, though the thread that reads it may not yet have seen its end ([`crate::sweep_run`]).
pub fn hung_up(file: &File) -> bool {
    let mut asked = libc::pollfd {
        fd: file.as_raw_fd(),
        events: libc::POLLIN,
        revents: 0,
    };
    // SAFETY: `poll` reads and writes the one `pollfd` it is given, this frame's own, for a descriptor `file` keeps open for the call, and with a timeout of 0 it waits for nothing.
    let ready = unsafe { libc::poll(&raw mut asked, 1, 0) };
    ready > 0 && asked.revents & libc::POLLHUP != 0
}

/// Gives SIGCHLD its default disposition. On Linux a process started with SIGCHLD ignored, which an ignoring parent passes on through `exec`, has its children reaped by the kernel as they exit, so [`wait_exit`] would find no child and no peak could be read; macOS reaps none for an ignore inherited through `exec`. The driver restores the default before it starts any unit, and its units start with it.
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

/// The memory the live process `pid` costs the machine now, in bytes, `peak_rss.footprint_bytes`: `ri_phys_footprint` on macOS, none while it reads 0, as it does from the moment a process starts to exit; `VmRSS` plus `VmSwap` on Linux.
pub fn footprint_now(pid: u32) -> Option<u64> {
    #[cfg(target_os = "macos")]
    {
        rusage_info(pid)
            .map(|info| info.ri_phys_footprint)
            .filter(|footprint| *footprint != 0)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let status = std::fs::read_to_string(format!("/proc/{pid}/status")).ok()?;
        let resident = status_kib(&status, "VmRSS")?;
        Some((resident + status_kib(&status, "VmSwap").unwrap_or(0)) * 1024)
    }
}

/// A `/proc/<pid>/status` or `/proc/meminfo` field in KiB.
#[cfg(not(target_os = "macos"))]
fn status_kib(text: &str, name: &str) -> Option<u64> {
    text.lines().find_map(|line| {
        let rest = line.strip_prefix(name)?.strip_prefix(':')?;
        rest.trim().strip_suffix("kB")?.trim().parse().ok()
    })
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

/// What a unit's reap gives: its exit status as `subprocess.Popen.returncode` gives it, a negative signal number for a process a signal ended, and its resident peak in bytes (`ru_maxrss`, bytes on macOS and KiB elsewhere).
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

/// The swap the machine has in use now, in bytes, `peak_rss.swap_used_bytes`: `vm.swapusage`'s `xsu_used` on macOS and `/proc/meminfo`'s `SwapTotal` less `SwapFree` on Linux.
pub fn swap_used() -> Option<u64> {
    #[cfg(target_os = "macos")]
    {
        let mut usage = MaybeUninit::<libc::xsw_usage>::zeroed();
        let mut size = std::mem::size_of::<libc::xsw_usage>();
        // SAFETY: `sysctlbyname` writes at most `size` bytes into the buffer it is given, which is one `xsw_usage` of this frame's own, zeroed first, and writes the size it wrote into `size`; the name is a NUL-terminated string.
        let status = unsafe {
            libc::sysctlbyname(
                c"vm.swapusage".as_ptr(),
                usage.as_mut_ptr().cast::<libc::c_void>(),
                &raw mut size,
                std::ptr::null_mut(),
                0,
            )
        };
        // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
        (status == 0).then(|| unsafe { usage.assume_init() }.xsu_used)
    }
    #[cfg(not(target_os = "macos"))]
    {
        let text = std::fs::read_to_string("/proc/meminfo").ok()?;
        let total = status_kib(&text, "SwapTotal")?;
        let free = status_kib(&text, "SwapFree")?;
        Some(total.saturating_sub(free) * 1024)
    }
}

unsafe extern "C" {
    /// The C library's `tzset`, which reads the time zone the process runs in; `libc` declares it on no Unix.
    fn tzset();
}

/// The weekday's abbreviation and the hour and minute, `%a %H:%M` in the C locale, of `epoch` seconds on the local clock, as `time.strftime('%a %H:%M', time.localtime(epoch))` writes them: the seconds are floored to a whole second, as `time.localtime` floors them.
pub fn day_and_time(epoch: f64) -> String {
    const DAYS: [&str; 7] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
    #[allow(clippy::cast_possible_truncation)]
    let seconds = epoch.floor() as libc::time_t;
    let mut tm = MaybeUninit::<libc::tm>::zeroed();
    // SAFETY: `tzset` reads the environment and writes the C library's own time zone state; `localtime_r` reads one `time_t` and writes one `tm` into a buffer of this frame's own, zeroed first.
    let converted = unsafe {
        tzset();
        !libc::localtime_r(&raw const seconds, tm.as_mut_ptr()).is_null()
    };
    if !converted {
        return "??? ??:??".to_owned();
    }
    // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
    let tm = unsafe { tm.assume_init() };
    let day = usize::try_from(tm.tm_wday)
        .ok()
        .and_then(|day| DAYS.get(day))
        .copied()
        .unwrap_or("???");
    format!("{day} {:02}:{:02}", tm.tm_hour, tm.tm_min)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `command` started under the driver's spawn lock ([`crate::sweep_run::SPAWN`]), so the child is given no pipe another test is making.
    fn spawned(command: &mut std::process::Command) -> std::process::Child {
        let _spawning = crate::sweep_run::SPAWN
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        command.spawn().expect("the child starts")
    }

    /// A child's exit is seen without reaping it, its peak footprint and its exit status are read once it is a zombie, and its reap gives the status `Popen` gives: the exit code, or the negative signal number of a kill.
    #[test]
    #[allow(clippy::zombie_processes)] // each child is reaped by its pid, as the driver reaps its units
    fn a_child_is_waited_for_read_and_reaped_in_that_order() {
        let child = spawned(std::process::Command::new("sh").args(["-c", "exit 7"]));
        let pid = child.id();
        wait_exit(pid).expect("the child exits");
        if cfg!(target_os = "macos") {
            assert!(peak_footprint(pid).is_some_and(|peak| peak > 0));
        }
        let reaped = reap(pid).expect("the reap").expect("an exited child");
        assert_eq!(reaped.returncode, 7);
        assert!(reaped.resident > 0);
        assert!(reap(pid).is_err(), "a child is reaped once");
        let sleeper = spawned(std::process::Command::new("sleep").arg("60"));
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

    /// The relink lock is taken shared beside another shared holder, and not while a build holds it exclusively.
    #[test]
    fn the_relink_lock_is_shared_and_refused_under_a_build() {
        let directory =
            std::env::temp_dir().join(format!("ams-sweep-relink-{}", std::process::id()));
        let path = directory.join("nested").join(".ams-sweep-relink.lock");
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
        // Another test's child forked meanwhile may hold the exclusive lock's descriptor until it execs.
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
        while try_shared(&path).expect("no error").is_none() {
            assert!(std::time::Instant::now() < deadline, "the lock stayed held");
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
        let _ = std::fs::remove_dir_all(directory);
    }

    /// The units' lifeline's read end is inherited and its write end is not, so a child that reads it sees the end of the file once the driver lets go of the write end.
    #[test]
    fn a_child_reading_the_lifeline_ends_when_the_driver_lets_go() {
        let lifeline = UnitLifeline::open().expect("the pipe");
        let mut child = spawned(
            std::process::Command::new("sh")
                .args(["-c", &format!("cat {} > /dev/null", lifeline.path())]),
        );
        std::thread::sleep(std::time::Duration::from_millis(200));
        assert!(
            child.try_wait().expect("polled").is_none(),
            "the lifeline holds"
        );
        drop(lifeline);
        let status = child.wait().expect("the child ends");
        assert!(status.success());
    }

    /// A time of day is the weekday's abbreviation, the hour and the minute.
    #[test]
    fn a_time_of_day_is_written_as_the_report_writes_it() {
        let written = day_and_time(1_790_000_000.5);
        assert_eq!(written.len(), 9, "{written}");
        assert!(
            ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].contains(&&written[..3]),
            "{written}"
        );
    }
}
