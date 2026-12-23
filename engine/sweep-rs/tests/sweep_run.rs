//! Tests of `ams-sweep sweep-run` through its command line: how a run ends, its exit status and its last line, when a unit fails, when a unit's process is killed from outside, on SIGINT, SIGTERM and SIGHUP sent to the driver or to its whole process group, when its lifeline closes, while its units run and while it still waits for its request, and when the driver itself is killed outright; the relink lock around each spawn; the reaping of many short units; and whole runs of real `sweep-font` units over the mini build `tests/fixtures/make_sweep_mini.py` writes ([`mini`]): at one width and at four with the units finishing out of order, and gate:conform's sweep under each perturbation of the build, the deep sweep with trigger letters and a window ceiling, and the targeted mode over the build's heads, each answering its golden under `tests/golden/sweep-run/`.
//!
//! Each golden holds a run's summary, the texts each configuration shaped, each configuration's merged result as the answer spells it, the targeted mode's counts, and the summary file with its font's path written `<font>`. A change that moves one is a change of what the sweep finds or reports. A change that means to move them writes them again with
//!
//! ```text
//! AMS_BLESS_GOLDEN=1 cargo test --manifest-path engine/sweep-rs/Cargo.toml --test sweep_run
//! ```
//!
//! and every changed line is read against the change, as `git diff tests/golden/sweep-run` shows them, before it is kept.
//!
//! Most units are stand-ins, shell scripts the request names as its `unit_program`, which record their pids and sleep, fail, answer at once, flood their pipes, list the descriptors they were started with or wait on their lifeline. Every driver runs in a process group of its own under a watchdog that kills the group at 1 GB resident or 120 seconds, and every test ends by checking that nothing is left in the group, killing what is. The tests take one lock between them ([`one_driver`]), so however wide libtest runs them, one driver and its units run at a time.

#![allow(unsafe_code)]

mod mini;

use std::io::Write as _;
use std::os::unix::process::{CommandExt as _, ExitStatusExt as _};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError};
use std::time::{Duration, Instant};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

/// Held by each test for its length, so one driver runs at a time.
static ONE_DRIVER: Mutex<()> = Mutex::new(());

/// Takes [`ONE_DRIVER`], over a test that failed while it held it too.
fn one_driver() -> MutexGuard<'static, ()> {
    ONE_DRIVER.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The most a test's process group may hold, and the longest it may run, before the watchdog kills it.
const GROUP_BYTES: u64 = 1_000_000_000;
const GROUP_SECONDS: u64 = 120;

/// The acceptance configurations, their rosters and features, as `sweep_run_exec.config_entries` writes them for the mini spec.
const CONFIGS: &str = r#"[
    {"name": "default", "roster": "settlement", "features": [], "settle_features": [], "cosmetic": false, "overlay": false},
    {"name": "ss03", "roster": "settlement", "features": ["ss03"], "settle_features": ["ss03"], "cosmetic": false, "overlay": false},
    {"name": "ss04", "roster": "settlement", "features": ["ss04"], "settle_features": ["ss04"], "cosmetic": false, "overlay": false},
    {"name": "ss05", "roster": "settlement", "features": ["ss05"], "settle_features": ["ss05"], "cosmetic": false, "overlay": false},
    {"name": "ss03+ss05", "roster": "settlement", "features": ["ss03", "ss05"], "settle_features": ["ss03", "ss05"], "cosmetic": false, "overlay": false},
    {"name": "ss07", "roster": "settlement", "features": ["ss07"], "settle_features": ["ss07"], "cosmetic": false, "overlay": false},
    {"name": "ss10", "roster": "overlay", "features": ["ss10"], "settle_features": ["ss10"], "cosmetic": false, "overlay": true},
    {"name": "ss06", "roster": "cosmetic", "features": ["ss06"], "settle_features": [], "cosmetic": true, "overlay": false},
    {"name": "ss06+ss07", "roster": "cosmetic", "features": ["ss06", "ss07"], "settle_features": ["ss07"], "cosmetic": true, "overlay": false}
]"#;

/// This test's own scratch directory under `target/`, cleared first.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/sweep-run")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// The `mini` build's file `name` (`spec.json`, `facts.json` or `Senior.otf`, the build as built), unpacked once into the crate's scratch directory.
fn mini(name: &str) -> String {
    static UNPACKED: OnceLock<PathBuf> = OnceLock::new();
    let directory = UNPACKED.get_or_init(|| {
        let directory = mini::scratch("sweep-run", "mini-files");
        let build = mini::build("mini", &directory);
        build.write_facts("facts", &build.facts["built"]);
        std::fs::copy(build.font("built"), directory.join("Senior.otf")).expect("copied");
        directory
    });
    directory.join(name).to_string_lossy().into_owned()
}

/// A stand-in unit program in `directory`: a shell script with `body`.
fn stand_in(directory: &Path, name: &str, body: &str) -> PathBuf {
    let path = directory.join(name);
    std::fs::write(&path, format!("#!/bin/sh\n{body}\n")).expect("the script is writable");
    let mut permissions = std::fs::metadata(&path).expect("written").permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut permissions, 0o755);
    std::fs::set_permissions(&path, permissions).expect("made executable");
    path
}

/// A stand-in that records its pid and its arguments and sleeps until it is killed.
const SLEEPER: &str = r#"echo "$$ $*" >> "$SWEEP_RUN_PIDS"
exec sleep 60"#;

/// A stand-in that answers at once as `sweep-font` does for a run whose every unit shapes one text, a whole configuration's one text a symbol.
const ANSWERER: &str = r#"config=default; n=$SWEEP_RUN_SIZE
for a; do case "$a" in --config=*) config="${a#--config=}";; --last=*) n=1;; esac; done
printf '[p] shaped %s\n' "$n" >&2
printf '{"config":"%s","sequences":%s,"shaping_runs":%s,"divergences_by_kind":{},"first_seen":{},"exemplars":[],"modes":[]}\n' "$config" "$n" "$n""#;

/// A stand-in that records its pid and waits on its lifeline, ending when the driver's write end closes.
const LIFELINER: &str = r#"echo $$ >> "$SWEEP_RUN_PIDS"
for a; do case "$a" in --lifeline=*) l="${a#--lifeline=}";; esac; done
exec cat "$l" > /dev/null"#;

/// A facts file holding only its format and an alphabet of `size` symbols from U+E650, which is all the driver reads of one.
fn facts(directory: &Path, size: u32) -> PathBuf {
    let path = directory.join("facts.json");
    let alphabet: Vec<String> = (0..size).map(|at| (0xE650 + at).to_string()).collect();
    std::fs::write(
        &path,
        format!(
            "{{\"format\": \"ams-sweep-facts/2\", \"alphabet\": [{}]}}",
            alphabet.join(", ")
        ),
    )
    .expect("the facts are writable");
    path
}

/// A request over stand-in units: every unit shapes one text, a whole configuration one a symbol, so an answering stand-in passes the count check.
fn stand_in_request(directory: &Path, program: &Path, size: u32, jobs: usize) -> PathBuf {
    let facts = facts(directory, size);
    let request = format!(
        r#"{{"format": "ams-sweep-run-request/2", "driver": "conform", "spec": "unread.json", "facts": {}, "font": "Senior-Regular.otf", "summary": {}, "jobs": {jobs}, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 1, "cosmetic_max_length": 1, "combined_max_length": 5, "texts": {{"kind": "exhaustive", "max_length": 1, "triggers": {{}}}}}}"#,
        quoted(&facts),
        quoted(&directory.join("summary.json")),
        quoted(&directory.join("relink.lock")),
        quoted(program),
    );
    let path = directory.join("request.json");
    std::fs::write(&path, request).expect("the request is writable");
    path
}

fn quoted(path: &Path) -> String {
    format!("{:?}", path.to_string_lossy())
}

/// The count of units a stand-in request of `size` symbols cuts: the overlay, the two cosmetic configurations and one unit a settlement configuration and symbol.
fn stand_in_units(size: u32) -> u32 {
    3 + 6 * size
}

/// A driver in a process group of its own under the watchdog, as the module docstring says.
struct Driver {
    child: Child,
    group: i32,
    done: Arc<AtomicBool>,
    killed_by_watchdog: Arc<AtomicBool>,
}

fn group_bytes(group: i32) -> u64 {
    let Ok(listing) = Command::new("ps").args(["-A", "-o", "pgid=,rss="]).output() else {
        return 0;
    };
    String::from_utf8_lossy(&listing.stdout)
        .lines()
        .filter_map(|line| {
            let mut fields = line.split_whitespace();
            let pgid: i32 = fields.next()?.parse().ok()?;
            let kib: u64 = fields.next()?.parse().ok()?;
            (pgid == group).then_some(kib * 1024)
        })
        .sum()
}

fn group_alive(group: i32) -> bool {
    // SAFETY: `kill` with signal 0 sends nothing; it asks whether any process is in the group.
    unsafe { libc::kill(-group, 0) == 0 }
}

fn kill_group(group: i32, signal: i32) {
    // SAFETY: `kill` takes two integers and touches no memory of this process.
    unsafe {
        libc::kill(-group, signal);
    }
}

fn signal(pid: u32, signal: i32) {
    let pid = libc::pid_t::try_from(pid).expect("a pid");
    // SAFETY: as in `kill_group`.
    unsafe {
        libc::kill(pid, signal);
    }
}

impl Driver {
    fn start(request: &Path, lifeline: Option<&str>, env: &[(&str, String)]) -> Self {
        Self::start_with(request, lifeline, env, false)
    }

    /// The driver started, with SIGCHLD ignored when `ignore_sigchld` is set, as a parent that ignores it passes it on through `exec`.
    fn start_with(
        request: &Path,
        lifeline: Option<&str>,
        env: &[(&str, String)],
        ignore_sigchld: bool,
    ) -> Self {
        let mut command = Command::new(SWEEP);
        command.arg("sweep-run").arg(request);
        if ignore_sigchld {
            // SAFETY: the closure runs in the forked child before `exec` and makes one async-signal-safe call, `signal`, which installs no handler.
            unsafe {
                command.pre_exec(|| {
                    libc::signal(libc::SIGCHLD, libc::SIG_IGN);
                    Ok(())
                });
            }
        }
        if let Some(path) = lifeline {
            command.arg(format!("--lifeline={path}"));
        }
        for (key, value) in env {
            command.env(key, value);
        }
        Self::watched(command)
    }

    /// `command` started in a process group of its own, its stdout and stderr piped, under the watchdog, with the stop signals at their defaults, whatever this process was started ignoring, as `nohup` and a shell's background job ignore some.
    fn watched(mut command: Command) -> Self {
        // SAFETY: the closure runs in the forked child before `exec` and makes async-signal-safe calls alone, `signal` with `SIG_DFL`, which installs no handler.
        unsafe {
            command.pre_exec(|| {
                for stop in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
                    libc::signal(stop, libc::SIG_DFL);
                }
                Ok(())
            });
        }
        let child = command
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .process_group(0)
            .spawn()
            .expect("the driver starts");
        let group = i32::try_from(child.id()).expect("a pid");
        let done = Arc::new(AtomicBool::new(false));
        let killed_by_watchdog = Arc::new(AtomicBool::new(false));
        let (watching, killed) = (Arc::clone(&done), Arc::clone(&killed_by_watchdog));
        std::thread::spawn(move || {
            let started = Instant::now();
            while !watching.load(Ordering::SeqCst) {
                if started.elapsed() > Duration::from_secs(GROUP_SECONDS)
                    || group_bytes(group) > GROUP_BYTES
                {
                    killed.store(true, Ordering::SeqCst);
                    kill_group(group, libc::SIGKILL);
                    return;
                }
                std::thread::sleep(Duration::from_millis(200));
            }
        });
        Self {
            child,
            group,
            done,
            killed_by_watchdog,
        }
    }

    fn pid(&self) -> u32 {
        self.child.id()
    }

    /// Waits for the driver, and then checks, within `within`, that its group has emptied, killing what is left and failing when it has not.
    fn finish(self, within: Duration) -> (ExitStatus, String, String) {
        let Self {
            child,
            group,
            done,
            killed_by_watchdog,
        } = self;
        let output = child.wait_with_output().expect("the driver is waited for");
        let deadline = Instant::now() + within;
        while group_alive(group) && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(50));
        }
        let left = group_alive(group);
        done.store(true, Ordering::SeqCst);
        if left {
            let listing = Command::new("ps")
                .args(["-A", "-o", "pgid=,pid=,stat=,command="])
                .output()
                .map(|listing| String::from_utf8_lossy(&listing.stdout).into_owned())
                .unwrap_or_default();
            kill_group(group, libc::SIGKILL);
            let mine: Vec<&str> = listing
                .lines()
                .filter(|line| line.split_whitespace().next() == Some(&group.to_string()))
                .collect();
            panic!("the driver's group still holds processes: {mine:?}");
        }
        assert!(
            !killed_by_watchdog.load(Ordering::SeqCst),
            "the watchdog killed the driver's group"
        );
        (
            output.status,
            String::from_utf8_lossy(&output.stdout).into_owned(),
            String::from_utf8_lossy(&output.stderr).into_owned(),
        )
    }
}

/// The pids the stand-ins recorded in `file`, once there are `count` of them, waiting up to 30 seconds.
fn recorded_pids(file: &Path, count: usize) -> Vec<u32> {
    let deadline = Instant::now() + Duration::from_secs(30);
    loop {
        let pids: Vec<u32> = std::fs::read_to_string(file)
            .unwrap_or_default()
            .lines()
            .filter_map(|line| line.split_whitespace().next()?.parse().ok())
            .collect();
        if pids.len() >= count {
            return pids;
        }
        assert!(
            Instant::now() < deadline,
            "only {} units started",
            pids.len()
        );
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn process_alive(pid: u32) -> bool {
    let pid = libc::pid_t::try_from(pid).expect("a pid");
    // SAFETY: as in `group_alive`.
    unsafe { libc::kill(pid, 0) == 0 }
}

/// Whether `pid` has ended within five seconds: gone, or a zombie its new parent has yet to reap, as an orphan whose driver was killed is until launchd reaps it.
fn process_ended(pid: u32) -> bool {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        if !process_alive(pid) {
            return true;
        }
        let state = Command::new("ps")
            .args(["-o", "stat=", "-p", &pid.to_string()])
            .output()
            .map(|listing| String::from_utf8_lossy(&listing.stdout).trim().to_owned())
            .unwrap_or_default();
        if state.is_empty() || state.starts_with('Z') {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// When a unit fails, every other unit's process is killed, no more start, no summary is written, and the run exits 1 with the unit's failure after the unit it names.
#[test]
fn a_failing_unit_kills_every_unit_and_exits_naming_it() {
    let _one = one_driver();
    let directory = scratch("failing-unit");
    let program = stand_in(
        &directory,
        "unit",
        &format!(
            "case \"$*\" in *--config=ss06+ss07*) until [ -e \"$SWEEP_RUN_PIDS\" ] && [ \"$(wc -l < \"$SWEEP_RUN_PIDS\")\" -ge 2 ]; do sleep 0.05; done; echo 'ams-sweep: boom' >&2; echo 'a second line' >&2; exit 1;; esac\n{SLEEPER}"
        ),
    );
    let request = stand_in_request(&directory, &program, 3, 3);
    let pids = directory.join("pids");
    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    let clock = Instant::now();
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert!(clock.elapsed() < Duration::from_secs(20));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        format!(
            "ams-sweep: unit 3 of {} (ss06+ss07, swept whole): the sweep binary exited 1 on sweep-font: ams-sweep: boom\nams-sweep: a second line\n",
            stand_in_units(3)
        )
    );
    let started = recorded_pids(&pids, 2);
    assert_eq!(started.len(), 2, "no unit started after the failure");
    assert!(started.iter().all(|pid| process_ended(*pid)));
    assert!(!directory.join("summary.json").exists());
}

/// A unit that answers as it should and exits 0 but writes a line to its stderr that is no progress line fails the run with that line, and no summary is written.
#[test]
fn a_unit_that_complains_on_a_clean_exit_fails_the_run() {
    let _one = one_driver();
    let directory = scratch("complaining-unit");
    let program = stand_in(
        &directory,
        "unit",
        &format!("echo 'a complaint' >&2\n{ANSWERER}"),
    );
    let request = stand_in_request(&directory, &program, 1, 1);
    let (status, stdout, stderr) =
        Driver::start(&request, None, &[("SWEEP_RUN_SIZE", "1".to_owned())])
            .finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        "ams-sweep: unit 1 of 9 (ss10, swept whole): the sweep binary wrote to stderr on a clean exit: a complaint\n"
    );
    assert!(!directory.join("summary.json").exists());
}

/// A unit's process killed from outside is that unit failing, with the negative signal number `Popen` gives and the unit named.
#[test]
fn a_unit_killed_from_outside_is_that_unit_failing() {
    let _one = one_driver();
    let directory = scratch("killed-unit");
    let program = stand_in(&directory, "unit", SLEEPER);
    let request = stand_in_request(&directory, &program, 2, 2);
    let pids = directory.join("pids");
    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    let started = recorded_pids(&pids, 2);
    let cosmetic = std::fs::read_to_string(&pids)
        .expect("recorded")
        .lines()
        .find(|line| line.contains(" --config=ss06 "))
        .and_then(|line| line.split_whitespace().next()?.parse::<u32>().ok())
        .expect("ss06's unit started");
    signal(cosmetic, libc::SIGKILL);
    let (status, _stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert_eq!(
        stderr,
        format!(
            "ams-sweep: unit 2 of {} (ss06, swept whole): the sweep binary exited -9 on sweep-font: \n",
            stand_in_units(2)
        )
    );
    assert!(started.iter().all(|pid| process_ended(*pid)));
}

/// SIGINT, SIGTERM and SIGHUP sent to the driver alone each kill every unit's process and end the run with 128 plus the signal's number and its line, writing no summary.
#[test]
fn each_stop_signal_kills_every_unit_and_exits_with_its_number() {
    let _one = one_driver();
    for (name, number) in [
        ("sigint", libc::SIGINT),
        ("sigterm", libc::SIGTERM),
        ("sighup", libc::SIGHUP),
    ] {
        let directory = scratch(name);
        let program = stand_in(&directory, "unit", SLEEPER);
        let request = stand_in_request(&directory, &program, 3, 3);
        let pids = directory.join("pids");
        let driver = Driver::start(
            &request,
            None,
            &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
        );
        let started = recorded_pids(&pids, 3);
        signal(driver.pid(), number);
        let (status, stdout, stderr) = driver.finish(Duration::from_secs(10));
        assert_eq!(status.code(), Some(128 + number), "{name}: {stderr}");
        assert_eq!(stdout, "");
        assert_eq!(
            stderr,
            format!(
                "ams-sweep: sweep-run: stopped by signal {number}, every unit's process killed — nothing written\n"
            )
        );
        assert!(started.iter().all(|pid| process_ended(*pid)));
        assert!(!directory.join("summary.json").exists());
    }
}

/// A stop signal sent to the whole group, as a terminal's Ctrl-C is, reaches the units too, and the run still ends as a stop, not as their failure.
#[test]
fn a_stop_signal_to_the_whole_group_ends_the_run_as_a_stop() {
    let _one = one_driver();
    let directory = scratch("group-signal");
    let program = stand_in(&directory, "unit", SLEEPER);
    let request = stand_in_request(&directory, &program, 3, 3);
    let pids = directory.join("pids");
    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    recorded_pids(&pids, 3);
    kill_group(driver.group, libc::SIGINT);
    let (status, _stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(128 + libc::SIGINT), "{stderr}");
    assert!(
        stderr.ends_with("stopped by signal 2, every unit's process killed — nothing written\n")
    );
}

/// A closed lifeline kills every unit's process and ends the run with 3 and its line.
#[test]
fn a_closed_lifeline_kills_every_unit_and_exits_3() {
    let _one = one_driver();
    let directory = scratch("lifeline");
    let program = stand_in(&directory, "unit", SLEEPER);
    let request = stand_in_request(&directory, &program, 3, 3);
    let pids = directory.join("pids");
    let (reader, writer) = std::io::pipe().expect("a pipe");
    let read_end = std::os::fd::OwnedFd::from(reader);
    let raw = std::os::fd::AsRawFd::as_raw_fd(&read_end);
    // SAFETY: `fcntl` reads and writes only the flags of a descriptor `read_end` keeps open.
    unsafe {
        let flags = libc::fcntl(raw, libc::F_GETFD);
        libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC);
    }
    let driver = Driver::start(
        &request,
        Some(&format!("/dev/fd/{raw}")),
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    drop(read_end);
    let started = recorded_pids(&pids, 3);
    drop(writer);
    let (status, _stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(3), "{stderr}");
    assert_eq!(
        stderr,
        "ams-sweep: sweep-run: the lifeline closed, so the caller is gone, every unit's process killed — nothing written\n"
    );
    assert!(started.iter().all(|pid| process_ended(*pid)));
}

/// A named pipe in `directory` for a request, which a driver given its path waits on once it has opened it.
fn piped_request(directory: &Path) -> PathBuf {
    let path = directory.join("request.fifo");
    let name = std::ffi::CString::new(path.to_string_lossy().into_owned()).expect("no NUL");
    // SAFETY: `mkfifo` reads the path it is given, which outlives the call.
    assert_eq!(unsafe { libc::mkfifo(name.as_ptr(), 0o600) }, 0);
    path
}

/// The write end of the named pipe `path`, once the driver has opened it to read, waiting up to 30 seconds. The driver takes its stops from before it opens its request, so a signal sent after this returns finds them blocked and never ends the driver by its default disposition.
fn waited_on(path: &Path) -> std::fs::File {
    let deadline = Instant::now() + Duration::from_secs(30);
    loop {
        // An open that would wait for a reader fails instead, so this never waits on a driver that has ended.
        let opened = std::os::unix::fs::OpenOptionsExt::custom_flags(
            std::fs::OpenOptions::new().write(true),
            libc::O_NONBLOCK,
        )
        .open(path);
        match opened {
            Ok(file) => return file,
            Err(error) => assert!(Instant::now() < deadline, "{}: {error}", path.display()),
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A plan's lifeline closing ends it at once with 3 and its line, while it still waits for its request: the plan cuts no unit, so it has nothing to kill, and its caller, which closes the lifeline when it stops, need not wait out a grace for it.
#[test]
fn a_plan_stops_at_once_when_its_lifeline_closes() {
    let _one = one_driver();
    let (reader, writer) = std::io::pipe().expect("a pipe");
    let read_end = std::os::fd::OwnedFd::from(reader);
    let raw = std::os::fd::AsRawFd::as_raw_fd(&read_end);
    // SAFETY: as in `a_closed_lifeline_kills_every_unit_and_exits_3`.
    unsafe {
        let flags = libc::fcntl(raw, libc::F_GETFD);
        libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC);
    }
    let mut command = Command::new(SWEEP);
    command
        .args([
            "sweep-run",
            "-",
            &format!("--lifeline=/dev/fd/{raw}"),
            "--plan",
        ])
        .stdin(Stdio::piped());
    let mut driver = Driver::watched(command);
    drop(read_end);
    let request = driver.child.stdin.take().expect("the plan's stdin");
    std::thread::sleep(Duration::from_millis(200));
    let closed = Instant::now();
    drop(writer);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(5));
    let took = closed.elapsed();
    drop(request);
    assert_eq!(status.code(), Some(3), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        "ams-sweep: sweep-run --plan: the lifeline closed, so the caller is gone — nothing planned\n"
    );
    assert!(
        took < Duration::from_secs(2),
        "the plan took {took:?} to stop"
    );
}

/// A stop signal sent to a plan ends it at once with 128 plus the signal's number, as it ends a run, while it still waits for its request.
#[test]
fn a_plan_stops_at_once_on_a_stop_signal() {
    let _one = one_driver();
    let path = piped_request(&scratch("plan-signal"));
    let mut command = Command::new(SWEEP);
    command.arg("sweep-run").arg(&path).arg("--plan");
    let driver = Driver::watched(command);
    let request = waited_on(&path);
    signal(driver.pid(), libc::SIGTERM);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(5));
    drop(request);
    assert_eq!(status.code(), Some(128 + libc::SIGTERM), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        format!(
            "ams-sweep: sweep-run --plan: stopped by signal {} — nothing planned\n",
            libc::SIGTERM
        )
    );
}

/// A run's lifeline closing while the run still waits for its request, its standard input held open, ends it at once with 3 and its line: the request is read on a thread of its own, so the stop does not wait for the request's end of file.
#[test]
fn a_run_stops_at_once_when_its_lifeline_closes_while_it_waits_for_its_request() {
    let _one = one_driver();
    let (reader, writer) = std::io::pipe().expect("a pipe");
    let read_end = std::os::fd::OwnedFd::from(reader);
    let raw = std::os::fd::AsRawFd::as_raw_fd(&read_end);
    // SAFETY: as in `a_closed_lifeline_kills_every_unit_and_exits_3`.
    unsafe {
        let flags = libc::fcntl(raw, libc::F_GETFD);
        libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC);
    }
    let mut command = Command::new(SWEEP);
    command
        .args(["sweep-run", "-", &format!("--lifeline=/dev/fd/{raw}")])
        .stdin(Stdio::piped());
    let mut driver = Driver::watched(command);
    drop(read_end);
    let request = driver.child.stdin.take().expect("the run's stdin");
    std::thread::sleep(Duration::from_millis(200));
    let closed = Instant::now();
    drop(writer);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(5));
    let took = closed.elapsed();
    drop(request);
    assert_eq!(status.code(), Some(3), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        "ams-sweep: sweep-run: the lifeline closed, so the caller is gone, every unit's process killed — nothing written\n"
    );
    assert!(
        took < Duration::from_secs(2),
        "the run took {took:?} to stop"
    );
}

/// A stop signal sent to a run that still waits for its request, a pipe held open, ends it at once with 128 plus the signal's number.
#[test]
fn a_run_stops_at_once_on_a_stop_signal_while_it_waits_for_its_request() {
    let _one = one_driver();
    let path = piped_request(&scratch("run-signal"));
    let driver = Driver::start(&path, None, &[]);
    let request = waited_on(&path);
    let sent = Instant::now();
    signal(driver.pid(), libc::SIGTERM);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(5));
    let took = sent.elapsed();
    drop(request);
    assert_eq!(status.code(), Some(128 + libc::SIGTERM), "{stderr}");
    assert_eq!(stdout, "");
    assert_eq!(
        stderr,
        format!(
            "ams-sweep: sweep-run: stopped by signal {}, every unit's process killed — nothing written\n",
            libc::SIGTERM
        )
    );
    assert!(
        took < Duration::from_secs(2),
        "the run took {took:?} to stop"
    );
}

/// A request cut short as `sweep_run_exec.run` cuts it when it is stopped, the lifeline closed and then the request's standard input, ends the run as the lifeline's stop with 3, not as a request that does not read. The two closes come so close together that either of the driver's threads may see its end of file first, so this is tried three times; the case where the request's comes first is held without timing by `a_run_and_a_plan_whose_request_does_not_read_yield_to_the_hung_up_lifeline` in `src/sweep_run.rs`.
#[test]
fn a_request_cut_short_by_a_stopping_caller_ends_the_run_as_the_stop() {
    let _one = one_driver();
    for _ in 0..3 {
        let (reader, writer) = std::io::pipe().expect("a pipe");
        let read_end = std::os::fd::OwnedFd::from(reader);
        let raw = std::os::fd::AsRawFd::as_raw_fd(&read_end);
        // SAFETY: as in `a_closed_lifeline_kills_every_unit_and_exits_3`.
        unsafe {
            let flags = libc::fcntl(raw, libc::F_GETFD);
            libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC);
        }
        let mut command = Command::new(SWEEP);
        command
            .args(["sweep-run", "-", &format!("--lifeline=/dev/fd/{raw}")])
            .stdin(Stdio::piped());
        let mut driver = Driver::watched(command);
        drop(read_end);
        let mut request = driver.child.stdin.take().expect("the run's stdin");
        request
            .write_all(b"{\"format\": \"ams-sweep-run-request/2\", ")
            .expect("written");
        std::thread::sleep(Duration::from_millis(50));
        drop(writer);
        drop(request);
        let (status, _stdout, stderr) = driver.finish(Duration::from_secs(5));
        assert_eq!(status.code(), Some(3), "{stderr}");
        assert!(
            stderr.ends_with("the lifeline closed, so the caller is gone, every unit's process killed — nothing written\n"),
            "{stderr}"
        );
    }
}

/// The driver killed outright kills nothing, and each unit ends by itself through the units' lifeline, whose write end only the driver held: stand-ins that wait on it, and real `sweep-font` units over the mini font.
#[test]
fn the_driver_killed_outright_leaves_units_that_end_by_their_lifeline() {
    let _one = one_driver();
    let directory = scratch("driver-killed");
    let program = stand_in(&directory, "unit", LIFELINER);
    let request = stand_in_request(&directory, &program, 3, 3);
    let pids = directory.join("pids");
    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    let started = recorded_pids(&pids, 3);
    std::thread::sleep(Duration::from_millis(200));
    assert!(
        started.iter().all(|pid| process_alive(*pid)),
        "the units wait on their lifeline"
    );
    signal(driver.pid(), libc::SIGKILL);
    let (status, _stdout, _stderr) = driver.finish(Duration::from_secs(5));
    assert_eq!(status.signal(), Some(libc::SIGKILL));
    assert!(started.iter().all(|pid| process_ended(*pid)));

    let directory = scratch("driver-killed-real");
    let request = real_request(&directory, 6, 2, None, "summary.json");
    let driver = Driver::start(&request, None, &[]);
    wait_for_units(driver.group, driver.pid(), 2);
    std::thread::sleep(Duration::from_millis(1500));
    let units = wait_for_units(driver.group, driver.pid(), 2);
    signal(driver.pid(), libc::SIGKILL);
    let (status, _stdout, _stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.signal(), Some(libc::SIGKILL));
    assert!(units.iter().all(|pid| process_ended(*pid)));
}

/// The pids of `count` processes in `group` other than the driver's, once they are there, waiting up to 30 seconds.
fn wait_for_units(group: i32, driver: u32, count: usize) -> Vec<u32> {
    let deadline = Instant::now() + Duration::from_secs(30);
    loop {
        let listing = Command::new("ps")
            .args(["-A", "-o", "pgid=,pid="])
            .output()
            .expect("ps runs");
        let units: Vec<u32> = String::from_utf8_lossy(&listing.stdout)
            .lines()
            .filter_map(|line| {
                let mut fields = line.split_whitespace();
                let pgid: i32 = fields.next()?.parse().ok()?;
                let pid: u32 = fields.next()?.parse().ok()?;
                (pgid == group && pid != driver).then_some(pid)
            })
            .collect();
        if units.len() >= count {
            return units;
        }
        assert!(Instant::now() < deadline, "the units did not start");
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// A request over the mini font's real units at `max_length`, `jobs` wide, the gate:conform sweep's, its summary at `summary` in `directory`.
fn real_request(
    directory: &Path,
    max_length: usize,
    jobs: usize,
    program: Option<&Path>,
    summary: &str,
) -> PathBuf {
    let request = format!(
        r#"{{"format": "ams-sweep-run-request/2", "driver": "conform", "spec": {:?}, "facts": {:?}, "font": {:?}, "summary": {}, "jobs": {jobs}, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "combined_max_length": 5, "texts": {{"kind": "exhaustive", "max_length": {max_length}, "triggers": {{}}}}}}"#,
        mini("spec.json"),
        mini("facts.json"),
        mini("Senior.otf"),
        quoted(&directory.join(summary)),
        quoted(&directory.join("relink.lock")),
        program.map_or_else(|| "null".to_owned(), quoted),
    );
    let path = directory.join(format!("request-{summary}"));
    std::fs::write(&path, request).expect("the request is writable");
    path
}

/// The relink lock is held shared around each spawn and never across a wait: while a build holds it, no unit starts, and a stop then ends the run with nothing started; once it is free the units start, and while they run a build can take it.
#[test]
fn the_relink_lock_holds_each_spawn_and_no_wait() {
    let _one = one_driver();
    let directory = scratch("relink-lock");
    let program = stand_in(&directory, "unit", SLEEPER);
    let request = stand_in_request(&directory, &program, 3, 3);
    let pids = directory.join("pids");
    let lock = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .open(directory.join("relink.lock"))
        .expect("the lock file");
    let raw = std::os::fd::AsRawFd::as_raw_fd(&lock);
    // SAFETY: `flock` reads only the descriptor `lock` keeps open.
    assert_eq!(unsafe { libc::flock(raw, libc::LOCK_EX) }, 0);
    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    std::thread::sleep(Duration::from_millis(800));
    assert!(!pids.exists(), "a unit started while a build held the lock");
    signal(driver.pid(), libc::SIGTERM);
    let (status, _stdout, _stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(128 + libc::SIGTERM));
    assert!(!pids.exists(), "a unit started after the stop");

    let driver = Driver::start(
        &request,
        None,
        &[("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned())],
    );
    std::thread::sleep(Duration::from_millis(300));
    assert!(!pids.exists());
    // SAFETY: as above.
    assert_eq!(unsafe { libc::flock(raw, libc::LOCK_UN) }, 0);
    let started = recorded_pids(&pids, 3);
    // SAFETY: as above.
    assert_eq!(
        unsafe { libc::flock(raw, libc::LOCK_EX | libc::LOCK_NB) },
        0,
        "the driver holds the lock while its units run"
    );
    signal(driver.pid(), libc::SIGTERM);
    let (status, _stdout, _stderr) = driver.finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(128 + libc::SIGTERM));
    assert!(started.iter().all(|pid| process_ended(*pid)));
}

/// Many short units, four at a time, each exiting while another may be reaped: every one is reaped once with its peak read, its count reaches the merge, and the run answers.
#[test]
fn many_short_units_are_each_reaped_with_their_peaks() {
    let _one = one_driver();
    let directory = scratch("many-units");
    let program = stand_in(&directory, "unit", ANSWERER);
    let size = 40;
    let request = stand_in_request(&directory, &program, size, 4);
    let driver = Driver::start(&request, None, &[("SWEEP_RUN_SIZE", size.to_string())]);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    let units = stand_in_units(size);
    let progress: Vec<&str> = stderr.lines().collect();
    assert_eq!(progress.len(), units as usize);
    assert_eq!(
        progress.last(),
        Some(&format!("[progress] {units}/{units} units").as_str())
    );
    let answer: serde_json::Value = serde_json::from_str(&stdout).expect("the answer is JSON");
    assert_eq!(answer["units"], units);
    assert_eq!(answer["width"], 4);
    let peaks = answer["peaks"].as_object().expect("the peaks");
    assert_eq!(peaks.len(), 9);
    assert!(
        peaks
            .values()
            .all(|peak| peak.as_u64().is_some_and(|peak| peak > 0))
    );
    assert_eq!(answer["summary"]["sequences"], u64::from(size));
    assert_eq!(
        answer["summary"]["shaping_runs"],
        u64::from(6 * size + 3 * size)
    );
    assert_eq!(answer["sequences_by_config"]["ss10"], u64::from(size));
}

/// A sweep of the mini font's real units writes the same summary and answers the same results at one width and at four with the units finishing out of order, and keeps a summary it would write again as it was.
#[test]
fn a_real_sweep_answers_alike_at_any_width_and_finishing_order() {
    let _one = one_driver();
    let directory = scratch("real");
    let log = directory.join("finished");
    let program = stand_in(
        &directory,
        "delayed",
        &format!(
            "echo \"start $*\" >> {log:?}\nwait=$(( $(printf '%s' \"$*\" | cksum | cut -d ' ' -f 1) % 91 ))\nsleep \"$(printf '0.%03d' \"$wait\")\"\n\"{SWEEP}\" \"$@\"\nstatus=$?\necho \"end $*\" >> {log:?}\nexit $status",
            log = log.to_string_lossy()
        ),
    );
    let one = real_request(&directory, 3, 1, None, "one.json");
    let (status, first, stderr) = Driver::start(&one, None, &[]).finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    let four = real_request(&directory, 3, 4, Some(&program), "four.json");
    let (status, second, stderr) = Driver::start(&four, None, &[]).finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    let logged = std::fs::read_to_string(&log).expect("the delayed units ran");
    let order = |prefix: &str| -> Vec<&str> {
        logged
            .lines()
            .filter_map(|line| line.strip_prefix(prefix))
            .collect()
    };
    let (starts, ends) = (order("start "), order("end "));
    assert_eq!(starts.len(), 75);
    assert_eq!(ends.len(), 75);
    assert_ne!(starts, ends, "the delays reordered the finishes");
    let read = |text: &str| -> serde_json::Value { serde_json::from_str(text).expect("JSON") };
    let (first, second) = (read(&first), read(&second));
    assert_eq!(first["summary"], second["summary"]);
    assert_eq!(first["results"], second["results"]);
    assert_eq!(first["sequences_by_config"], second["sequences_by_config"]);
    assert_eq!(second["width"], 4);
    let one_bytes = std::fs::read(directory.join("one.json")).expect("written");
    assert_eq!(
        one_bytes,
        std::fs::read(directory.join("four.json")).expect("written")
    );
    let text = String::from_utf8(one_bytes).expect("UTF-8");
    assert!(text.starts_with("{\n  \"font\": \""), "{text}");
    assert!(text.ends_with("\n}\n"));
    let written = std::fs::metadata(directory.join("one.json"))
        .expect("written")
        .modified()
        .expect("a time");
    std::thread::sleep(Duration::from_millis(20));
    let (status, _stdout, stderr) = Driver::start(&one, None, &[]).finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    assert_eq!(
        std::fs::metadata(directory.join("one.json"))
            .expect("kept")
            .modified()
            .expect("a time"),
        written,
        "a summary that holds the same bytes is kept"
    );
}

/// A request the driver cannot run is refused with exit 1 and a message, before any unit starts; a usage mistake exits 2.
#[test]
fn a_request_it_cannot_run_is_refused() {
    let _one = one_driver();
    let directory = scratch("refused");
    let program = stand_in(&directory, "unit", SLEEPER);
    let request = stand_in_request(&directory, &program, 2, 2);
    let text = std::fs::read_to_string(&request).expect("written");
    for (edit, message) in [
        (
            text.replace("\"driver\": \"conform\"", "\"driver\": \"other\""),
            "ams-sweep: the request's driver is neither conform nor deep\n",
        ),
        (
            text.replace("\"triggers\": {}", "\"triggers\": {\"ss03\": [[57936]]}"),
            "ams-sweep: the conform driver sweeps every text of a settlement configuration, with no triggers, window ceiling or report\n",
        ),
        (
            text.replace("\"jobs\": 2", "\"jobs\": 0"),
            "ams-sweep: jobs is not a count of at least one\n",
        ),
        (
            text.replace("\"cosmetic\": true", "\"cosmetic\": false").replace(
                "{\"name\": \"default\", \"roster\": \"settlement\", \"features\": [], \"settle_features\": [], \"cosmetic\": false",
                "{\"name\": \"default\", \"roster\": \"settlement\", \"features\": [], \"settle_features\": [], \"cosmetic\": true",
            ),
            "ams-sweep: default is a cosmetic configuration, swept whole to its own maximum length: give it no texts, last or triggers\n",
        ),
    ] {
        std::fs::write(&request, &edit).expect("rewritten");
        let output = Command::new(SWEEP)
            .args(["sweep-run", &request.to_string_lossy()])
            .output()
            .expect("the driver runs");
        assert_eq!(output.status.code(), Some(1));
        assert_eq!(String::from_utf8_lossy(&output.stderr), message);
    }
    let usage = Command::new(SWEEP)
        .args(["sweep-run", "a.json", "b.json"])
        .output()
        .expect("the driver runs");
    assert_eq!(usage.status.code(), Some(2));
    let mut fed = Command::new(SWEEP)
        .args(["sweep-run", "-", "--plan"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("the driver runs");
    fed.stdin
        .take()
        .expect("stdin")
        .write_all(text.as_bytes())
        .expect("fed");
    let plan = fed.wait_with_output().expect("answered");
    assert!(plan.status.success());
    let plan: serde_json::Value = serde_json::from_slice(&plan.stdout).expect("JSON");
    assert_eq!(
        plan["units"].as_array().map(Vec::len),
        Some(stand_in_units(2) as usize)
    );
}

/// `sweep-font` given a lifeline stops with 3 when it closes, mid-sweep.
#[test]
fn a_unit_stops_when_its_lifeline_closes() {
    let _one = one_driver();
    let (reader, writer) = std::io::pipe().expect("a pipe");
    let read_end = std::os::fd::OwnedFd::from(reader);
    let raw = std::os::fd::AsRawFd::as_raw_fd(&read_end);
    // SAFETY: as in `a_closed_lifeline_kills_every_unit_and_exits_3`.
    unsafe {
        let flags = libc::fcntl(raw, libc::F_GETFD);
        libc::fcntl(raw, libc::F_SETFD, flags & !libc::FD_CLOEXEC);
    }
    let child = Command::new(SWEEP)
        .args([
            "sweep-font",
            &mini("spec.json"),
            &mini("facts.json"),
            &mini("Senior.otf"),
            "--max-length=7",
            "--last=U+E650",
            &format!("--lifeline=/dev/fd/{raw}"),
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .process_group(0)
        .spawn()
        .expect("the unit starts");
    drop(read_end);
    let group = i32::try_from(child.id()).expect("a pid");
    std::thread::sleep(Duration::from_millis(500));
    drop(writer);
    let clock = Instant::now();
    let output = child.wait_with_output().expect("waited");
    assert!(clock.elapsed() < Duration::from_secs(10));
    kill_group(group, libc::SIGKILL);
    assert_eq!(output.status.code(), Some(3));
    assert_eq!(
        String::from_utf8_lossy(&output.stderr),
        "ams-sweep: sweep-font: the lifeline closed, so the caller is gone; nothing written\n"
    );
}

/// A stand-in's first lines: it records its pid and the descriptors it was started with, as `/dev/fd` lists them.
const FD_LISTER: &str = r#"fds=""; for f in /dev/fd/*; do fds="$fds ${f##*/}"; done
echo "$$:$fds" >> "$SWEEP_RUN_PIDS"
"#;

/// How many runs of 243 instant units at width 4 the descriptor test makes. Without the lock around each spawn, on the M5 Pro MacBook Pro, every run of this test's debug build leaked into dozens of units, and the review's release build leaked into 7 units of 1,458, about one in two hundred, at which rate ten runs without a leak would be a chance under one in a hundred thousand.
const LEAK_RUNS: usize = 10;

/// The descriptor sets the stand-ins of `file` recorded, one a unit.
fn descriptor_sets(file: &Path) -> Vec<String> {
    std::fs::read_to_string(file)
        .expect("the units recorded their descriptors")
        .lines()
        .map(|line| {
            line.split_once(':')
                .map_or("", |(_, fds)| fds.trim())
                .to_owned()
        })
        .collect()
}

/// No unit holds another unit's pipe ends: every unit of many instant ones, four at a time, is started with exactly the descriptors a unit started alone holds (its standard streams, its lifeline and the shell's own), so no concurrent spawn handed it another unit's stdout, stderr or stdin.
#[test]
fn no_unit_holds_another_units_pipes() {
    let _one = one_driver();
    let directory = scratch("descriptors");
    let program = stand_in(&directory, "unit", &format!("{FD_LISTER}{ANSWERER}"));
    let pids = directory.join("pids");
    let alone = stand_in_request(&directory, &program, 1, 1);
    let env = |size: u32| {
        vec![
            ("SWEEP_RUN_PIDS", pids.to_string_lossy().into_owned()),
            ("SWEEP_RUN_SIZE", size.to_string()),
        ]
    };
    let (status, _stdout, stderr) =
        Driver::start(&alone, None, &env(1)).finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    let expected = descriptor_sets(&pids);
    assert_eq!(expected.len(), 9);
    assert!(
        expected.iter().all(|set| *set == expected[0]),
        "{expected:?}"
    );
    let size = 40;
    let request = stand_in_request(&directory, &program, size, 4);
    let mut odd = Vec::new();
    for _ in 0..LEAK_RUNS {
        std::fs::remove_file(&pids).expect("the last run's record");
        let (status, _stdout, stderr) =
            Driver::start(&request, None, &env(size)).finish(Duration::from_secs(10));
        assert!(status.success(), "{stderr}");
        let sets = descriptor_sets(&pids);
        assert_eq!(sets.len(), stand_in_units(size) as usize);
        odd.extend(sets.into_iter().filter(|set| *set != expected[0]));
    }
    assert!(
        odd.is_empty(),
        "units held descriptors beyond {:?}: {odd:?}",
        expected[0]
    );
}

/// A unit that floods its stderr fails the run with the first and the last of its lines and a count of those left out between, each line cut at its ceiling; one that writes more than any answer holds to its stdout fails the run naming the ceiling; and the driver holds neither flood.
#[test]
fn a_flooding_unit_fails_the_run_with_its_output_bounded() {
    let _one = one_driver();
    for (name, body, check) in [
        (
            "flood-lines",
            "yes 'a line of the flood' | head -n 200000 >&2\nexit 1",
            Box::new(|stderr: &str| {
                let lines: Vec<&str> = stderr.lines().collect();
                assert_eq!(
                    lines.len(),
                    64 + 1 + 64,
                    "{}",
                    &stderr[..400.min(stderr.len())]
                );
                assert_eq!(
                    lines[0],
                    "ams-sweep: unit 1 of 9 (ss10, swept whole): the sweep binary exited 1 on sweep-font: a line of the flood"
                );
                assert_eq!(lines[64], "ams-sweep: [… 199872 lines left out …]");
                assert_eq!(lines[128], "ams-sweep: a line of the flood");
            }) as Box<dyn Fn(&str)>,
        ),
        (
            "flood-one-line",
            "head -c 5000000 /dev/zero | tr '\\0' 'x' >&2\nexit 1",
            Box::new(|stderr: &str| {
                assert_eq!(
                    stderr,
                    format!(
                        "ams-sweep: unit 1 of 9 (ss10, swept whole): the sweep binary exited 1 on sweep-font: {} [… 4995904 bytes left out]\n",
                        "x".repeat(4096)
                    )
                );
            }),
        ),
        (
            "flood-answer",
            "head -c 20000000 /dev/zero",
            Box::new(|stderr: &str| {
                assert_eq!(
                    stderr,
                    "ams-sweep: unit 1 of 9 (ss10, swept whole): the sweep binary's answer on sweep-font passed 16777216 bytes, more than any answer holds\n"
                );
            }),
        ),
    ] {
        let directory = scratch(name);
        let program = stand_in(&directory, "unit", body);
        let request = stand_in_request(&directory, &program, 1, 1);
        let (status, stdout, stderr) =
            Driver::start(&request, None, &[]).finish(Duration::from_secs(10));
        assert_eq!(status.code(), Some(1), "{name}");
        assert_eq!(stdout, "", "{name}");
        check(&stderr);
    }
}

/// A driver started with SIGCHLD ignored, which a parent that ignores it passes on through `exec`, restores its default before it starts a unit, so its units are not reaped behind its back: every one is waited for, reaped with its peak, and the run answers. Linux reaps the children of a process that ignores SIGCHLD; macOS does not for an ignore inherited through `exec`, with or without the flag that asks it to (tried on the M5 Pro MacBook Pro), so there this test passes without the reset and it is the Linux run that holds the driver to it.
#[test]
fn a_driver_started_with_sigchld_ignored_reaps_its_units() {
    let _one = one_driver();
    let directory = scratch("sigchld-ignored");
    let program = stand_in(&directory, "unit", ANSWERER);
    let request = stand_in_request(&directory, &program, 3, 3);
    let driver = Driver::start_with(&request, None, &[("SWEEP_RUN_SIZE", "3".to_owned())], true);
    let (status, stdout, stderr) = driver.finish(Duration::from_secs(10));
    assert!(status.success(), "{stderr}");
    let answer: serde_json::Value = serde_json::from_str(&stdout).expect("the answer is JSON");
    let peaks = answer["peaks"].as_object().expect("the peaks");
    assert_eq!(peaks.len(), 9);
}

/// The stand-in that runs each unit in this binary after a delay fixed by its arguments, so the units finish out of order.
fn delaying(directory: &Path) -> PathBuf {
    stand_in(
        directory,
        "delayed",
        &format!(
            "wait=$(( $(printf '%s' \"$*\" | cksum | cut -d ' ' -f 1) % 91 ))\nsleep \"$(printf '0.%03d' \"$wait\")\"\nexec \"{SWEEP}\" \"$@\""
        ),
    )
}

/// A golden run's mode: gate:conform's sweep, the deep sweep with ss03 shaping only the texts that name ·Tea, the rune it renames, and every walk releasing its memos every seven windows, or the targeted mode over the mini build's heads, cut into units of at least 60 texts.
#[derive(Clone, Copy)]
enum Mode {
    Conform,
    Deep,
    Targeted,
}

/// The request of `mode` over the `mini` build perturbed by `perturbation` (`mini::perturbed`), in `directory`, `jobs` wide, its units run by `program` when given, its summary written as `summary`.
fn golden_request(
    directory: &Path,
    mode: Mode,
    perturbation: &str,
    jobs: usize,
    program: Option<&Path>,
    summary: &str,
) -> PathBuf {
    let build = mini::build("mini", &directory.join("build"));
    let font = mini::perturbed_font(perturbation);
    let facts = build.write_facts(
        perturbation,
        &mini::perturbed(&build.facts[font], perturbation),
    );
    let heads = directory.join("heads");
    std::fs::create_dir_all(&heads).expect("makeable");
    for (name, digest) in mini::manifest()["mini"]["heads"]
        .as_object()
        .expect("heads")
    {
        std::fs::write(
            heads.join(name),
            mini::unpack(digest.as_str().expect("a hash"), "bin"),
        )
        .expect("writable");
    }
    let (driver, memo, report, texts) = match mode {
        Mode::Conform => (
            "conform",
            "null",
            "null",
            r#"{"kind": "exhaustive", "max_length": 3, "triggers": {}}"#.to_owned(),
        ),
        Mode::Deep => (
            "deep",
            "7",
            "60.0",
            format!(
                r#"{{"kind": "exhaustive", "max_length": 3, "triggers": {{"ss03": [[{}]]}}}}"#,
                0xE652
            ),
        ),
        Mode::Targeted => (
            "deep",
            "7",
            "60.0",
            format!(
                r#"{{"kind": "targeted", "build": {}, "unit_texts": 60}}"#,
                quoted(&heads)
            ),
        ),
    };
    let flags = serde_json::to_string(&mini::settlement_flags()).expect("JSON");
    let request = format!(
        r#"{{"format": "ams-sweep-run-request/2", "driver": "{driver}", "spec": {}, "facts": {}, "font": {}, "summary": {}, "jobs": {jobs}, "memo_windows": {memo}, "settlement_flags": {flags}, "report_seconds": {report}, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "combined_max_length": 5, "texts": {texts}}}"#,
        quoted(&build.spec),
        quoted(&facts),
        quoted(build.font(font)),
        quoted(&directory.join(summary)),
        quoted(&directory.join("relink.lock")),
        program.map_or_else(|| "null".to_owned(), quoted),
    );
    let path = directory.join(format!("request-{summary}"));
    std::fs::write(&path, request).expect("the request is writable");
    path
}

/// What a golden holds of a run: the answer's summary, texts by configuration, merged results and targeted counts, each as JSON text in the answer's order, and the summary file with its font's path written `<font>`.
fn golden_form(answer: &serde_json::Value, summary_file: &str, font: &str) -> serde_json::Value {
    let placed = format!("\"font\": {}", serde_json::to_string(font).expect("JSON"));
    assert!(summary_file.contains(&placed), "{summary_file}");
    serde_json::json!({
        "summary": answer["summary"],
        "sequences_by_config": answer["sequences_by_config"],
        "results": answer["results"],
        "targeted": answer["targeted"],
        "summary_file": summary_file.replace(&placed, "\"font\": \"<font>\""),
    })
}

/// Runs `mode` under `perturbation` at one width and at four with the units finishing out of order, and holds each run to the golden `<mode>-<perturbation>.json`, or writes it there from the first with `AMS_BLESS_GOLDEN` set.
fn expect_golden(mode: Mode, perturbation: &str) {
    let label = match mode {
        Mode::Conform => "conform",
        Mode::Deep => "deep",
        Mode::Targeted => "targeted",
    };
    let name = format!("{label}-{perturbation}");
    let directory = scratch(&format!("golden-{name}"));
    let program = delaying(&directory);
    let path =
        Path::new(env!("CARGO_MANIFEST_DIR")).join(format!("tests/golden/sweep-run/{name}.json"));
    for (jobs, unit_program, summary) in [
        (1, None, "one.json"),
        (4, Some(program.as_path()), "four.json"),
    ] {
        let request = golden_request(&directory, mode, perturbation, jobs, unit_program, summary);
        let (status, stdout, stderr) =
            Driver::start(&request, None, &[]).finish(Duration::from_secs(20));
        assert!(status.success(), "{name} at width {jobs}: {stderr}");
        let answer: serde_json::Value = serde_json::from_str(&stdout).expect("the answer is JSON");
        assert_eq!(answer["width"], jobs);
        let font = mini::perturbed_font(perturbation);
        let font_path = directory.join("build").join(format!("{font}.otf"));
        let written =
            std::fs::read_to_string(directory.join(summary)).expect("the summary is written");
        let actual = golden_form(&answer, &written, &font_path.to_string_lossy());
        if std::env::var_os("AMS_BLESS_GOLDEN").is_some() && jobs == 1 {
            std::fs::write(
                &path,
                format!("{}\n", serde_json::to_string_pretty(&actual).expect("JSON")),
            )
            .expect("writable");
            continue;
        }
        let expected: serde_json::Value =
            serde_json::from_str(&std::fs::read_to_string(&path).expect("the golden"))
                .expect("JSON");
        for key in [
            "summary",
            "sequences_by_config",
            "results",
            "targeted",
            "summary_file",
        ] {
            assert_eq!(
                serde_json::to_string(&actual[key]).expect("JSON"),
                serde_json::to_string(&expected[key]).expect("JSON"),
                "{name} at width {jobs}: {key}"
            );
        }
    }
}

/// gate:conform's sweep over the `mini` build as built and under each perturbation, the build's facts edited or its font swapped, so its units diverge: every configuration's merged result, the summary and the summary file are the golden's at one width and at four out of order.
#[test]
fn a_conform_sweep_answers_its_golden_under_each_perturbation() {
    let _one = one_driver();
    for perturbation in [
        "built", "misnamed", "shifted", "zeroed", "unled", "unkerned", "doubled", "swapped",
        "renamed",
    ] {
        expect_golden(Mode::Conform, perturbation);
    }
}

/// gate:conform's sweep over the `mini` build as built, asked only for the configurations its golden finds clean (all but ss04, ss05 and ss03+ss05, which the build's `·It.ss04` and ss05 names leave diverging), passes: real `sweep-font` units answer `pass` true, no divergence and no exemplar line, and every text of each configuration's lengths, and the summary file says the same. Each write of the summary is counted on the file `AMS_OUTPUT_COUNTS` names, as `output_sink.write_output` counts a write with `keep_if_equal`: `changed` for a summary written where none was, `kept` for the same summary again, and `written` over a target that is no regular file, here a link; a counts file that is not there is not created.
#[test]
fn a_conform_sweep_of_clean_configurations_passes_and_counts_each_write_of_its_summary() {
    let _one = one_driver();
    let directory = scratch("clean");
    let path = golden_request(&directory, Mode::Conform, "built", 2, None, "summary.json");
    let mut request: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&path).expect("the request")).expect("JSON");
    let clean = ["default", "ss03", "ss07", "ss10", "ss06", "ss06+ss07"];
    request["configs"]
        .as_array_mut()
        .expect("configs")
        .retain(|config| clean.contains(&config["name"].as_str().expect("a name")));
    std::fs::write(&path, request.to_string()).expect("writable");
    let summary = directory.join("summary.json");
    let counts = directory.join("counts");
    std::fs::write(&counts, "").expect("writable");
    let run = |counts: &Path| {
        let (status, stdout, stderr) = Driver::start(
            &path,
            None,
            &[("AMS_OUTPUT_COUNTS", counts.to_string_lossy().into_owned())],
        )
        .finish(Duration::from_secs(20));
        assert!(status.success(), "{stderr}");
        serde_json::from_str::<serde_json::Value>(&stdout).expect("the answer is JSON")
    };
    let answer = run(&counts);
    let every: u64 = 12 + 12 * 12 + 12 * 12 * 12;
    assert_eq!(
        answer["summary"],
        serde_json::json!({"sequences": every, "shaping_runs": 9576, "divergences": 0, "pass": true, "notes": []})
    );
    assert_eq!(
        answer["sequences_by_config"],
        serde_json::json!({"default": every, "ss03": every, "ss07": every, "ss10": 12 + 12 * 12, "ss06": every, "ss06+ss07": every})
    );
    let names: Vec<&str> = answer["results"]
        .as_array()
        .expect("results")
        .iter()
        .map(|result| result["config"].as_str().expect("a name"))
        .collect();
    assert_eq!(names, clean);
    let written = std::fs::read_to_string(&summary).expect("the summary is written");
    let file: serde_json::Value = serde_json::from_str(&written).expect("JSON");
    assert_eq!(
        (
            &file["pass"],
            &file["divergences"],
            &file["divergences_by_kind"]
        ),
        (
            &serde_json::json!(true),
            &serde_json::json!(0),
            &serde_json::json!({})
        )
    );
    let bytes = written.len();
    assert_eq!(
        std::fs::read_to_string(&counts).expect("the counts"),
        format!("changed\t{bytes}\n")
    );
    run(&counts);
    assert_eq!(
        std::fs::read_to_string(&counts).expect("the counts"),
        format!("changed\t{bytes}\nkept\t{bytes}\n")
    );
    std::fs::remove_file(&summary).expect("removable");
    std::os::unix::fs::symlink(directory.join("elsewhere.json"), &summary).expect("a link");
    run(&counts);
    assert_eq!(
        std::fs::read_to_string(&counts).expect("the counts"),
        format!("changed\t{bytes}\nkept\t{bytes}\nwritten\t{bytes}\n")
    );
    assert_eq!(
        std::fs::read_to_string(&summary).expect("the summary"),
        written
    );
    let missing = directory.join("no-counts");
    run(&missing);
    assert!(!missing.exists());
}

/// The deep sweep, ss03 shaping only the texts that name ·Tea and every walk releasing its memos every seven windows, over the build as built and with every exit anchor a pixel off: its golden at one width and at four out of order.
#[test]
fn a_deep_sweep_with_trigger_letters_and_a_ceiling_answers_its_golden() {
    let _one = one_driver();
    for perturbation in ["built", "shifted"] {
        expect_golden(Mode::Deep, perturbation);
    }
}

/// The targeted mode, its texts read from the mini build's heads, where one rule of `default`'s carries a guard certificate naming ss03, and cut into units of at least 60 texts: its counts by configuration (twelve rules and one guard in `default`) and its golden, at one width and at four out of order, over the build as built and with every exit anchor a pixel off.
#[test]
fn a_targeted_sweep_answers_its_golden() {
    let _one = one_driver();
    for perturbation in ["built", "shifted"] {
        expect_golden(Mode::Targeted, perturbation);
    }
    let golden: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("tests/golden/sweep-run/targeted-built.json"),
        )
        .expect("the golden"),
    )
    .expect("JSON");
    assert_eq!(golden["targeted"]["default"]["rules"], 12);
    assert_eq!(golden["targeted"]["default"]["guards"], 1);
}

/// A stand-in for a targeted unit: it answers the count of texts on its standard input, one fewer for `ss03`'s units.
const LISTED_ANSWERER: &str = r#"config=default
for a; do case "$a" in --config=*) config="${a#--config=}";; esac; done
n=$(wc -l | tr -d ' ')
if [ "$config" = ss03 ]; then n=$((n - 1)); fi
printf '{"config":"%s","sequences":%s,"shaping_runs":%s,"divergences_by_kind":{},"first_seen":{},"exemplars":[],"modes":[]}\n' "$config" "$n" "$n""#;

/// A configuration whose units shaped other than every text it was to shape fails the run with exit 1, naming the sweep and the configuration, before the summary is written: gate:conform's count of every text of its lengths, the deep sweep's of the texts that hold a trigger letter, and the targeted mode's count of the texts planned for it.
#[test]
fn a_short_count_fails_the_run_before_the_summary_is_written() {
    let _one = one_driver();
    let directory = scratch("short-count");
    let program = stand_in(&directory, "unit", ANSWERER);
    let request = stand_in_request(&directory, &program, 3, 2);
    let (status, _stdout, stderr) =
        Driver::start(&request, None, &[("SWEEP_RUN_SIZE", "2".to_owned())])
            .finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert!(
        stderr.contains("ams-sweep: conformance sweep[ss10]: its units shaped 2 texts, not the 3 of every length it sweeps\n"),
        "{stderr}"
    );
    assert!(!directory.join("summary.json").exists());
    let text = std::fs::read_to_string(&request).expect("written");
    let deep = text
        .replace(r#""driver": "conform""#, r#""driver": "deep""#)
        .replace(r#""triggers": {}"#, r#""triggers": {"ss03": [[58960]]}"#);
    std::fs::write(&request, deep).expect("written");
    let (status, _stdout, stderr) =
        Driver::start(&request, None, &[("SWEEP_RUN_SIZE", "3".to_owned())])
            .finish(Duration::from_secs(10));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert!(
        stderr.contains("ams-sweep: deep sweep[ss03]: its units shaped 3 texts, not the 1 of every length it sweeps that contain one of its trigger letters\n"),
        "{stderr}"
    );
    assert!(!directory.join("summary.json").exists());

    let listed = stand_in(&directory, "listed", LISTED_ANSWERER);
    let heads = directory.join("heads");
    std::fs::create_dir_all(&heads).expect("makeable");
    for (name, digest) in mini::manifest()["mini"]["heads"]
        .as_object()
        .expect("heads")
    {
        std::fs::write(
            heads.join(name),
            mini::unpack(digest.as_str().expect("a hash"), "bin"),
        )
        .expect("writable");
    }
    let targeted = format!(
        r#"{{"format": "ams-sweep-run-request/2", "driver": "deep", "spec": {}, "facts": {:?}, "font": "Senior-Regular.otf", "summary": {}, "jobs": 2, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "combined_max_length": 5, "texts": {{"kind": "targeted", "build": {}, "unit_texts": 60}}}}"#,
        quoted(Path::new(&mini("spec.json"))),
        mini("facts.json"),
        quoted(&directory.join("summary.json")),
        quoted(&directory.join("relink.lock")),
        quoted(&listed),
        quoted(&heads),
    );
    let path = directory.join("targeted.json");
    std::fs::write(&path, targeted).expect("written");
    let (status, _stdout, stderr) = Driver::start(&path, None, &[]).finish(Duration::from_secs(20));
    assert_eq!(status.code(), Some(1), "{stderr}");
    assert!(
        stderr.contains("ams-sweep: deep sweep[ss03]: its targeted units shaped "),
        "{stderr}"
    );
    assert!(stderr.contains(" planned for it\n"), "{stderr}");
    assert!(!directory.join("summary.json").exists());
}

/// The targeted plan over the toy alphabet of `engine/test_deep_sweep.py` (the `toy` entry `tests/fixtures/make_sweep_mini.py` writes, `toy_entry`), cut at 5 texts a unit: only `default`'s `settle:bk1-la4` rule counts, and its certificate and its four contexts, each alone and after each of the three symbols, are its 17 texts, in units of 8, 8 and 1, each holding the texts the golden's digest names (`tests/golden/sweep-run/targeted-plan-toy.json`, written again with `AMS_BLESS_GOLDEN`).
#[test]
fn the_targeted_plan_holds_each_bk1_la4_rules_certificate_and_its_contexts() {
    let _one = one_driver();
    let directory = scratch("targeted-toy");
    let toy = &mini::manifest()["toy"];
    let spec = directory.join("spec.json");
    std::fs::write(
        &spec,
        mini::unpack(toy["spec"].as_str().expect("a hash"), "json"),
    )
    .expect("written");
    let heads = directory.join("heads");
    std::fs::create_dir_all(&heads).expect("makeable");
    for (name, digest) in toy["heads"].as_object().expect("heads") {
        std::fs::write(
            heads.join(name),
            mini::unpack(digest.as_str().expect("a hash"), "bin"),
        )
        .expect("writable");
    }
    let alphabet: Vec<String> = toy["alphabet"]
        .as_array()
        .expect("an alphabet")
        .iter()
        .map(ToString::to_string)
        .collect();
    let facts = directory.join("facts.json");
    std::fs::write(
        &facts,
        format!(
            "{{\"format\": \"ams-sweep-facts/2\", \"alphabet\": [{}]}}",
            alphabet.join(", ")
        ),
    )
    .expect("written");
    let request = directory.join("request.json");
    std::fs::write(
        &request,
        format!(
            r#"{{"format": "ams-sweep-run-request/2", "driver": "deep", "spec": {}, "facts": {}, "font": "Senior-Regular.otf", "summary": {}, "jobs": 1, "memo_windows": 7, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": null, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "combined_max_length": 5, "texts": {{"kind": "targeted", "build": {}, "unit_texts": 5}}}}"#,
            quoted(&spec),
            quoted(&facts),
            quoted(&directory.join("summary.json")),
            quoted(&directory.join("relink.lock")),
            quoted(&heads),
        ),
    )
    .expect("written");
    let output = Command::new(SWEEP)
        .args(["sweep-run", &request.to_string_lossy(), "--plan"])
        .output()
        .expect("the driver plans");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let plan: serde_json::Value = serde_json::from_slice(&output.stdout).expect("the plan is JSON");
    let actual = serde_json::json!({
        "units": plan["units"]
            .as_array()
            .expect("units")
            .iter()
            .map(|unit| serde_json::json!({"config": unit["config"], "texts": unit["texts"], "digest": unit["digest"]}))
            .collect::<Vec<_>>(),
        "targeted": plan["targeted"],
    });
    let path =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/golden/sweep-run/targeted-plan-toy.json");
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::write(
            &path,
            format!("{}\n", serde_json::to_string_pretty(&actual).expect("JSON")),
        )
        .expect("writable");
        return;
    }
    let expected: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(&path).expect("the golden")).expect("JSON");
    assert_eq!(
        serde_json::to_string(&actual).expect("JSON"),
        serde_json::to_string(&expected).expect("JSON")
    );
    assert_eq!(plan["targeted"]["default"]["rules"], 1);
    assert_eq!(plan["targeted"]["default"]["texts"], 17);
}
