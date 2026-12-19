//! Tests of `ams-sweep sweep-run` through its command line: how a run ends, its exit status and its last line, when a unit fails, when a unit's process is killed from outside, on SIGINT, SIGTERM and SIGHUP sent to the driver or to its whole process group, when its lifeline closes, and when the driver itself is killed outright; the relink lock around each spawn; the reaping of many short units; and whole runs of real `sweep-font` units over the mini font `tests/fixtures/make_sweep_run.py` writes, at one width and at four with the units finishing out of order.
//!
//! Most units are stand-ins, shell scripts the request names as its `unit_program`, which record their pids and sleep, fail, answer at once, flood their pipes, list the descriptors they were started with or wait on their lifeline. Every driver runs in a process group of its own under a watchdog that kills the group at 1 GB resident or 120 seconds, and every test ends by checking that nothing is left in the group, killing what is. The tests take one lock between them ([`one_driver`]), so however wide libtest runs them, one driver and its units run at a time.

#![allow(unsafe_code)]

use std::io::Write as _;
use std::os::unix::process::{CommandExt as _, ExitStatusExt as _};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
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

fn mini(name: &str) -> String {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("tests/fixtures/sweep-run")
        .join(name)
        .to_string_lossy()
        .into_owned()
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
        r#"{{"format": "ams-sweep-run-request/1", "driver": "conform", "spec": "unread.json", "facts": {}, "font": "Senior-Regular.otf", "summary": {}, "jobs": {jobs}, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 1, "cosmetic_max_length": 1, "texts": {{"kind": "exhaustive", "max_length": 1, "triggers": {{}}}}}}"#,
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

/// When a unit fails, every other unit's process is killed, no more start, no summary is written, and the run exits 1 with the unit's failure in the Python driver's words after the unit it names.
#[test]
fn a_failing_unit_kills_every_unit_and_exits_naming_it() {
    let _one = one_driver();
    let directory = scratch("failing-unit");
    let program = stand_in(
        &directory,
        "unit",
        &format!(
            "case \"$*\" in *--config=ss06+ss07*) while [ \"$(wc -l < \"$SWEEP_RUN_PIDS\" 2>/dev/null || echo 0)\" -lt 2 ]; do sleep 0.05; done; echo 'ams-sweep: boom' >&2; echo 'a second line' >&2; exit 1;; esac\n{SLEEPER}"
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
        r#"{{"format": "ams-sweep-run-request/1", "driver": "conform", "spec": {:?}, "facts": {:?}, "font": {:?}, "summary": {}, "jobs": {jobs}, "memo_windows": null, "settlement_flags": [], "report_seconds": null, "relink_lock": {}, "unit_program": {}, "configs": {CONFIGS}, "overlay_max_length": 2, "cosmetic_max_length": 3, "texts": {{"kind": "exhaustive", "max_length": {max_length}, "triggers": {{}}}}}}"#,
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
            text.replace("\"triggers\": {}", "\"triggers\": {\"ss03\": [57936]}"),
            "ams-sweep: the conform driver sweeps every text with no triggers, window ceiling or report\n",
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
