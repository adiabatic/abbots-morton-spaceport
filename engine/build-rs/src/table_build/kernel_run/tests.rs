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
