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
    let directory = std::env::temp_dir().join(format!("ams-build-relink-{}", std::process::id()));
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
