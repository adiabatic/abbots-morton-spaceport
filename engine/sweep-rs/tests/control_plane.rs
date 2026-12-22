//! Tests of the review control plane's subcommands through their command lines: `ams-sweep land` over the cases under `tests/fixtures/control-plane/land/<case>/`, each landed in a scratch copy of its `before/` tree with the clock fixed and held to its `after/` tree, the lines and the exit status checked in beside it; and what only a process shows: a store the crate refuses left as it was, the lock that excludes a second writer, a land killed at any moment leaving the old store or the new one and never part of one, and a stop signal in the middle of the land's section, which waits for the section to finish.

use std::os::fd::AsRawFd as _;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::time::{Duration, Instant};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

/// The time the goldens were written with.
const NOW: &str = "2026-12-17T12:00:00Z";

fn fixtures() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/control-plane")
}

/// This test's own scratch directory under `target/`, cleared first.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/control-plane-cli")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

fn copy_tree(source: &Path, target: &Path) {
    std::fs::create_dir_all(target).expect("a directory");
    for entry in std::fs::read_dir(source).expect("the source reads") {
        let entry = entry.expect("an entry");
        let path = entry.path();
        if path.is_dir() {
            copy_tree(&path, &target.join(entry.file_name()));
        } else {
            std::fs::copy(&path, target.join(entry.file_name())).expect("a copy");
        }
    }
}

/// Every file under `root` by its path relative to it, `root` written `<root>` in each and a land report's `locked_s` written 0.
fn files(root: &Path) -> Vec<(String, Vec<u8>)> {
    fn walk(root: &Path, directory: &Path, found: &mut Vec<(String, Vec<u8>)>) {
        let mut entries: Vec<PathBuf> = std::fs::read_dir(directory)
            .expect("the tree reads")
            .map(|entry| entry.expect("an entry").path())
            .collect();
        entries.sort();
        for path in entries {
            if path.is_dir() {
                walk(root, &path, found);
                continue;
            }
            let mut data = std::fs::read(&path).expect("a file reads");
            let marker = root.to_string_lossy().into_owned();
            data = String::from_utf8_lossy(&data)
                .replace(&marker, "<root>")
                .into_bytes();
            if path
                .file_name()
                .is_some_and(|name| name == "land-report.json")
            {
                let text = String::from_utf8(data).expect("a report is text");
                let mut lines: Vec<String> = text.lines().map(str::to_owned).collect();
                for line in &mut lines {
                    if line.starts_with(" \"locked_s\": ") {
                        *line = " \"locked_s\": 0.0".to_owned();
                    }
                }
                data = format!("{}\n", lines.join("\n")).into_bytes();
            }
            let name = path
                .strip_prefix(root)
                .expect("under the root")
                .to_string_lossy()
                .into_owned();
            found.push((name, data));
        }
    }
    let mut found = Vec::new();
    walk(root, root, &mut found);
    found
}

fn land_arguments(root: &Path, args: &serde_json::Value) -> Vec<String> {
    let path = |key: &str| {
        root.join(args[key].as_str().expect("a path"))
            .to_string_lossy()
            .into_owned()
    };
    let mut argv = vec![
        "land".to_owned(),
        "--autosave".to_owned(),
        root.join("verdicts-autosave.json")
            .to_string_lossy()
            .into_owned(),
        "--run-dir".to_owned(),
        root.join("run").to_string_lossy().into_owned(),
        "--corpus".to_owned(),
        path("corpus"),
    ];
    if args.get("staged").is_some() {
        argv.extend([
            "--staged".to_owned(),
            path("staged"),
            "--live".to_owned(),
            path("live"),
        ]);
        if args
            .get("keep_discard")
            .and_then(serde_json::Value::as_bool)
            == Some(true)
        {
            argv.push("--keep-discard".to_owned());
        }
    }
    argv.push(format!("--now={NOW}"));
    argv
}

fn run(arguments: &[String]) -> Output {
    Command::new(SWEEP)
        .args(arguments)
        .env_remove("AMS_RUNES")
        .output()
        .expect("the binary runs")
}

/// Each case lands in a copy of its tree as its golden says: every file it leaves, byte for byte, what it prints and its exit status.
#[test]
fn each_land_case_leaves_what_the_python_left() {
    let cases = fixtures().join("land");
    let mut names: Vec<String> = std::fs::read_dir(&cases)
        .expect("the cases")
        .map(|entry| {
            entry
                .expect("a case")
                .file_name()
                .to_string_lossy()
                .into_owned()
        })
        .collect();
    names.sort();
    assert!(names.len() >= 6, "{names:?}");
    for name in names {
        let case = cases.join(&name);
        let root = scratch("land").join(&name);
        copy_tree(&case.join("before"), &root);
        let args: serde_json::Value =
            serde_json::from_slice(&std::fs::read(case.join("args.json")).expect("the arguments"))
                .expect("the arguments read");
        let output = run(&land_arguments(&root, &args));
        let stdout = String::from_utf8(output.stdout).expect("text");
        let lines: String = stdout
            .replace(&*root.to_string_lossy(), "<root>")
            .lines()
            .filter(|line| !line.starts_with("[t] "))
            .map(|line| format!("{line}\n"))
            .collect();
        assert_eq!(
            lines,
            std::fs::read_to_string(case.join("stdout.txt")).expect("the lines"),
            "{name}"
        );
        assert_eq!(
            format!("{}\n", output.status.code().expect("an exit")),
            std::fs::read_to_string(case.join("exit.txt")).expect("the exit"),
            "{name}: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(files(&root), files(&case.join("after")), "{name}");
    }
}

fn tree_with(root: &Path, store: &[u8]) {
    let write = |name: &str, data: &[u8]| {
        let path = root.join(name);
        std::fs::create_dir_all(path.parent().expect("a parent")).expect("a directory");
        std::fs::write(path, data).expect("a file");
    };
    write("verdicts-autosave.json", store);
    write(
        "engine/out/review/manifest.json",
        br#"{"generated_at": "A", "human_unit_ids": ["u-1"]}"#,
    );
    write("engine/out/review/units-000.json", b"old");
    write(
        "engine/out/review.next/manifest.json",
        br#"{"generated_at": "B", "human_unit_ids": ["u-1"]}"#,
    );
    write("engine/out/review.next/units-000.json", b"new");
}

fn swap_arguments(root: &Path) -> Vec<String> {
    [
        "land",
        "--autosave",
        &root.join("verdicts-autosave.json").to_string_lossy(),
        "--run-dir",
        &root.join("run").to_string_lossy(),
        "--corpus",
        &root.join("engine/out/review.next").to_string_lossy(),
        "--staged",
        &root.join("engine/out/review.next").to_string_lossy(),
        "--live",
        &root.join("engine/out/review").to_string_lossy(),
    ]
    .iter()
    .map(|argument| (*argument).to_owned())
    .collect()
}

/// Kills `child`, so that a test that fails leaves no process behind, and fails with `why`.
fn give_up(child: &mut std::process::Child, why: &str) -> ! {
    let _ = child.kill();
    let _ = child.wait();
    panic!("{why}")
}

/// Opens the FIFO at `path` for writing once `child` has it open for reading, which for a land is inside its section, where it reads the store.
fn open_feed(child: &mut std::process::Child, path: &Path) -> std::fs::File {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        match std::fs::OpenOptions::new()
            .write(true)
            .custom_flags(libc::O_NONBLOCK)
            .open(path)
        {
            Ok(feed) => return feed,
            Err(error) if error.raw_os_error() == Some(libc::ENXIO) => {
                if child.try_wait().expect("waited").is_some() {
                    panic!("the land ended before it opened the store");
                }
                if Instant::now() >= deadline {
                    give_up(child, "the land never opened the store");
                }
                std::thread::sleep(Duration::from_millis(1));
            }
            Err(error) => give_up(child, &format!("the FIFO does not open: {error}")),
        }
    }
}

/// Writes `bytes` into a FIFO [`open_feed`] opened. macOS lets a writer in while the reader's own open is still under way, and answers a write made before that open ends with a broken pipe, so the write is tried again until the reader is there.
fn feed_store(child: &mut std::process::Child, feed: &mut std::fs::File, bytes: &[u8]) {
    let deadline = Instant::now() + Duration::from_secs(20);
    let mut rest = bytes;
    while !rest.is_empty() {
        match std::io::Write::write(feed, rest) {
            Ok(written) => rest = &rest[written..],
            Err(error)
                if matches!(
                    error.kind(),
                    std::io::ErrorKind::BrokenPipe | std::io::ErrorKind::WouldBlock
                ) && Instant::now() < deadline =>
            {
                std::thread::sleep(Duration::from_millis(1));
            }
            Err(error) => give_up(child, &format!("the FIFO does not take the store: {error}")),
        }
    }
}

/// A store Python would take for none, and so land beside and let the next save write over, the crate refuses: the land aborts with its reason in the report, and the store and both corpora are as they were.
#[test]
fn a_store_the_crate_does_not_read_is_left_as_it_was() {
    for (label, store) in [
        ("not-json", &b"{\"format\": \"ams-review-verdicts/1\", \"manifest_ge"[..]),
        ("format", b"{\"format\": \"ams-review-verdicts/2\", \"manifest_generated_at\": \"A\", \"verdicts\": []}"),
        ("cleared", b"{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"A\", \"verdicts\": [], \"cleared\": [{\"unit\": 1, \"at\": \"x\"}]}"),
    ] {
        let root = scratch("refused").join(label);
        tree_with(&root, store);
        let output = run(&swap_arguments(&root));
        assert_eq!(output.status.code(), Some(1), "{label}");
        let stdout = String::from_utf8(output.stdout).expect("text");
        assert!(stdout.starts_with("land aborted: the store ") && stdout.contains("does not read as an ams-review-verdicts/1 store") && stdout.ends_with("; nothing moved\n"), "{stdout}");
        assert_eq!(std::fs::read(root.join("verdicts-autosave.json")).unwrap(), store);
        assert_eq!(std::fs::read(root.join("engine/out/review/units-000.json")).unwrap(), b"old");
        assert_eq!(std::fs::read(root.join("engine/out/review.next/units-000.json")).unwrap(), b"new");
        let report: serde_json::Value = serde_json::from_slice(&std::fs::read(root.join("run/land-report.json")).unwrap()).unwrap();
        assert_eq!(report["landed"], serde_json::Value::Bool(false));
    }
}

/// Holds the exclusive `flock` on `path` for as long as the returned file is open, as another writer of the store does.
fn hold_lock(path: &Path) -> std::fs::File {
    let file = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(path)
        .expect("the lock file opens");
    #[allow(unsafe_code)]
    // SAFETY: `flock` reads only the descriptor, which `file` keeps open for the call.
    let status = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
    assert_eq!(status, 0, "the lock is free");
    file
}

/// Waits for `child` for at most `limit`, killing it and failing the test when it does not end, so a test never hangs.
fn wait_for(child: &mut std::process::Child, limit: Duration) -> std::process::ExitStatus {
    let deadline = Instant::now() + limit;
    loop {
        if let Some(status) = child.try_wait().expect("the child is waited for") {
            return status;
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!("the land did not end within {limit:?}");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// While another writer holds the store's lock the land waits, moving nothing, and once it lets go the land lands.
#[test]
fn the_land_waits_for_a_writer_that_holds_the_store_lock() {
    let root = scratch("excluded");
    let store = b"{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"A\", \"exported_at\": \"A\", \"verdicts\": [\n{\"unit\": \"u-1\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"1\"}\n]}\n";
    tree_with(&root, store);
    let held = hold_lock(&root.join("verdicts-autosave.json.lock"));
    let mut child = Command::new(SWEEP)
        .args(swap_arguments(&root))
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .expect("the land starts");
    std::thread::sleep(Duration::from_millis(700));
    assert!(
        child.try_wait().expect("waited").is_none(),
        "the land ran past a held lock"
    );
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        store
    );
    assert_eq!(
        std::fs::read(root.join("engine/out/review/units-000.json")).unwrap(),
        b"old"
    );
    drop(held);
    assert!(wait_for(&mut child, Duration::from_secs(20)).success());
    assert_eq!(
        std::fs::read(root.join("engine/out/review/units-000.json")).unwrap(),
        b"new"
    );
    assert!(
        std::fs::read_to_string(root.join("verdicts-autosave.json"))
            .unwrap()
            .contains("\"manifest_generated_at\": \"B\"")
    );
}

/// A store of `count` records on stamp `A`, every one on a unit the new corpus keeps.
fn big_store(count: usize) -> Vec<u8> {
    let mut text = String::from(
        "{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"A\", \"exported_at\": \"A\", \"verdicts\": [\n",
    );
    let lines: Vec<String> = (0..count)
        .map(|at| format!("{{\"unit\": \"u-{at:08}\", \"verdict\": \"approve\", \"note\": \"a note long enough to make the store large · {at}\", \"at\": \"2026-12-12T03:49:{:02}.{:03}Z\"}}", at % 60, at % 1000))
        .collect();
    text.push_str(&lines.join(",\n"));
    text.push_str("\n]}\n");
    text.into_bytes()
}

/// A swap the three renames cannot finish puts the live tree back: with the live corpus inside the staged one, the swap call answers `EINVAL` and the renames' second step, moving the staged tree into its own child, fails too, so the land renames the live tree back from `<live>.superseded` (the staged directory, which holds both names, changes as it does), says why, exits 1 and writes no report, leaving the store as it was.
#[test]
fn a_swap_the_renames_cannot_finish_puts_the_live_tree_back() {
    let root = scratch("put-back");
    let store = br#"{"format": "ams-review-verdicts/1", "manifest_generated_at": "A", "exported_at": "A", "verdicts": [
{"unit": "u-1", "verdict": "approve", "note": "", "at": "1"}
]}
"#;
    std::fs::write(root.join("verdicts-autosave.json"), store).unwrap();
    let staged = root.join("engine/out/review.next");
    let live = staged.join("inner");
    std::fs::create_dir_all(&live).unwrap();
    std::fs::write(
        staged.join("manifest.json"),
        br#"{"generated_at": "B", "human_unit_ids": ["u-1"]}"#,
    )
    .unwrap();
    std::fs::write(live.join("units-000.json"), b"old").unwrap();
    let listed = || std::fs::metadata(&staged).unwrap().modified().unwrap();
    let untouched = listed();
    std::thread::sleep(Duration::from_millis(20));
    let output = run(&[
        "land".into(),
        "--autosave".into(),
        root.join("verdicts-autosave.json")
            .to_string_lossy()
            .into_owned(),
        "--run-dir".into(),
        root.join("run").to_string_lossy().into_owned(),
        "--corpus".into(),
        staged.to_string_lossy().into_owned(),
        "--staged".into(),
        staged.to_string_lossy().into_owned(),
        "--live".into(),
        live.to_string_lossy().into_owned(),
        format!("--now={NOW}"),
    ]);
    assert_eq!(output.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&output.stderr).starts_with("ams-sweep: land: "));
    assert_eq!(std::fs::read(live.join("units-000.json")).unwrap(), b"old");
    assert!(!staged.join("inner.superseded").exists());
    assert_ne!(
        listed(),
        untouched,
        "the live tree was never renamed aside and back"
    );
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        store
    );
    assert!(!root.join("run/land-report.json").exists());
}

/// A land killed outright at any moment leaves the old store or the whole new one, never part of one, and the corpus swapped or not: the store's write goes through a staging file renamed into place. Each kind of kill is checked for that, over a store of some megabytes. Two pin the two outcomes whatever the machine's speed: a kill while the land is held inside its section reading the store, which here comes from a FIFO fed only part of it, leaves the store and the corpus as they were; and a kill once the new store is seen in place leaves it whole beside the new corpus. The rest fall at moments spread across the time a whole land takes and a little past it, and may land on either side.
#[test]
fn a_land_killed_at_any_moment_leaves_the_old_store_or_the_new_one() {
    let store = big_store(30_000);
    let root = scratch("killed");
    tree_with(&root, &store);
    std::fs::write(
        root.join("engine/out/review.next/manifest.json"),
        format!(
            "{{\"generated_at\": \"B\", \"human_unit_ids\": [{}]}}",
            (0..60_000)
                .map(|at| format!("\"u-{at:08}\""))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    )
    .unwrap();
    let pristine = scratch("killed-pristine");
    copy_tree(&root, &pristine);
    let store_path = root.join("verdicts-autosave.json");
    let live = || {
        std::fs::read(root.join("engine/out/review/units-000.json")).expect("a corpus is served")
    };
    let fresh = || {
        let _ = std::fs::remove_dir_all(&root);
        copy_tree(&pristine, &root);
    };
    let spawn = || {
        Command::new(SWEEP)
            .args(swap_arguments(&root))
            .arg(format!("--now={NOW}"))
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .expect("the land starts")
    };
    let started = Instant::now();
    let full = Command::new(SWEEP)
        .args(swap_arguments(&root))
        .arg(format!("--now={NOW}"))
        .output()
        .expect("the land runs");
    let took = started.elapsed();
    assert!(full.status.success());
    let landed = std::fs::read(&store_path).unwrap();
    assert_ne!(landed, store);

    fresh();
    std::fs::remove_file(&store_path).unwrap();
    assert!(
        Command::new("mkfifo")
            .arg(&store_path)
            .status()
            .expect("mkfifo runs")
            .success()
    );
    let mut child = spawn();
    let mut feed = open_feed(&mut child, &store_path);
    feed_store(&mut child, &mut feed, &store[..4096]);
    let _ = child.kill();
    let _ = wait_for(&mut child, Duration::from_secs(20));
    drop(feed);
    assert!(
        std::os::unix::fs::FileTypeExt::is_fifo(
            &std::fs::metadata(&store_path).unwrap().file_type()
        ),
        "a kill inside the section, before the write, replaced the store"
    );
    assert_eq!(live(), b"old", "a kill before the swap swapped the corpus");

    fresh();
    let mut child = spawn();
    let deadline = Instant::now() + Duration::from_secs(20);
    while std::fs::read(&store_path).unwrap() != landed {
        if child.try_wait().expect("waited").is_some() {
            break;
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            panic!("the new store never appeared");
        }
        std::thread::sleep(Duration::from_millis(1));
    }
    let _ = child.kill();
    let _ = wait_for(&mut child, Duration::from_secs(20));
    assert_eq!(std::fs::read(&store_path).unwrap(), landed);
    assert_eq!(live(), b"new", "the store was written before the swap");

    for trial in 0..24u64 {
        fresh();
        let mut child = spawn();
        std::thread::sleep(took.mul_f64(1.2 * f64::from(u32::try_from(trial).unwrap()) / 24.0));
        let _ = child.kill();
        let _ = wait_for(&mut child, Duration::from_secs(20));
        let found = std::fs::read(&store_path).expect("a store is there");
        if found != store {
            assert_eq!(found, landed, "trial {trial} left part of a store");
            assert_eq!(
                live(),
                b"new",
                "trial {trial} wrote the store before the swap"
            );
        }
    }
}

/// A stop signal that reaches the land inside its section waits for the section: the land reads the store from a FIFO here, which holds it inside the lock until the store is written in, and a SIGTERM sent meanwhile lets it swap the corpus and write the carried store before it ends the process, by the signal and with no report.
#[test]
fn a_stop_signal_inside_the_section_waits_for_it() {
    let root = scratch("signaled");
    tree_with(&root, b"");
    let store = root.join("verdicts-autosave.json");
    std::fs::remove_file(&store).unwrap();
    assert!(
        Command::new("mkfifo")
            .arg(&store)
            .status()
            .expect("mkfifo runs")
            .success()
    );
    let mut child = Command::new(SWEEP)
        .args(swap_arguments(&root))
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .expect("the land starts");
    let mut feed = open_feed(&mut child, &store);
    assert!(
        Command::new("kill")
            .args(["-TERM", &child.id().to_string()])
            .status()
            .expect("kill runs")
            .success()
    );
    std::thread::sleep(Duration::from_millis(200));
    assert!(
        child.try_wait().expect("waited").is_none(),
        "the signal ended the land inside its section"
    );
    feed_store(&mut child, &mut feed, b"{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"A\", \"verdicts\": [{\"unit\": \"u-1\", \"verdict\": \"approve\", \"at\": \"1\"}]}");
    drop(feed);
    let status = wait_for(&mut child, Duration::from_secs(20));
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(libc::SIGTERM)
    );
    assert_eq!(
        std::fs::read(root.join("engine/out/review/units-000.json")).unwrap(),
        b"new"
    );
    let written = std::fs::read_to_string(&store).expect("the store is a file again");
    assert!(written.contains("\"manifest_generated_at\": \"B\"") && written.contains("\"u-1\""));
    assert!(!root.join("run/land-report.json").exists());
}

/// A checkout the accept's section writes into: a copy of the snapshot side's fixture build, a corpus manifest that shows the build and names two human units, a store approving both, and the request of an apply over them, written to `request.json`, whose take reads the mini fixture spec's dump.
fn accept_checkout(root: &Path) -> PathBuf {
    copy_tree(
        &Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/snapshot/after"),
        &root.join("build"),
    );
    let write = |name: &str, data: &[u8]| {
        let path = root.join(name);
        std::fs::create_dir_all(path.parent().expect("a parent")).expect("a directory");
        std::fs::write(path, data).expect("a file");
    };
    let font = std::fs::read(root.join("build/Senior-Regular.otf")).expect("the build's font");
    let digest: String = <sha2::Sha256 as sha2::Digest>::digest(&font)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let shown = serde_json::json!({
        "generated_at": "S",
        "human_unit_ids": ["u-1", "u-2"],
        "totals": {"units": 2},
        "fonts": {"after": {"sha256": digest}},
        "inputs_fingerprint": {"tables": "fp-fixture"},
    });
    write(
        "engine/out/review/manifest.json",
        shown.to_string().as_bytes(),
    );
    write("verdicts-autosave.json", b"{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"S\", \"exported_at\": \"S\", \"verdicts\": [\n{\"unit\": \"u-1\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"1\"},\n{\"unit\": \"u-2\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"1\"}\n]}\n");
    let path = |name: &str| root.join(name).to_string_lossy().into_owned();
    let request = serde_json::json!({
        "format": "ams-accept-apply-request/1",
        "mode": "apply",
        "store": path("verdicts-autosave.json"),
        "corpus": path("engine/out/review"),
        "tables": path("build"),
        "home": path("home"),
        "pointer": path("engine/review-snapshot.json"),
        "retake": false,
        "checked": null,
        "git": {"commit": null, "digest": null},
        "sweep": null,
        "take": {
            "spec": fixtures().parent().expect("the fixtures directory").join("review-units/spec.json").to_string_lossy(),
            "configs": ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"],
            "source": "build",
            "python": "3.15.2",
        },
    });
    write("request.json", request.to_string().as_bytes());
    root.join("request.json")
}

/// What the home holds before an accept: no snapshot; another snapshot current with fifteen older ones beside it, which the install prunes; or, as in the retake recovery, the snapshot the accept takes already there and current with the fifteen older ones, so the install keeps it, deletes its staged copy and prunes.
#[derive(Clone, Copy, Debug)]
enum Home {
    Empty,
    Prune,
    Kept,
}

/// The older snapshot directories a home holds for the install to prune, each with `files` files, which makes the prune, after the commit, take a while.
const OLDER: [&str; 15] = [
    "000000000001",
    "000000000002",
    "000000000003",
    "000000000004",
    "000000000005",
    "000000000006",
    "000000000007",
    "000000000008",
    "000000000009",
    "00000000000a",
    "00000000000b",
    "00000000000c",
    "00000000000d",
    "00000000000e",
    "00000000000f",
];

/// A checkout ready for an accept over `home` ([`accept_checkout`]), and the current snapshot's name before it, if any.
fn accept_trial(root: &Path, home: Home, files: usize) -> (PathBuf, Option<String>) {
    let request = accept_checkout(root);
    let store = std::fs::read(root.join("verdicts-autosave.json")).unwrap();
    match home {
        Home::Empty => return (request, None),
        Home::Prune => {
            std::fs::create_dir_all(root.join("home/000000000000")).unwrap();
            std::fs::write(root.join("home/000000000000/snapshot.json"), b"{}").unwrap();
            std::fs::write(root.join("home/current"), b"000000000000\n").unwrap();
        }
        Home::Kept => {
            let first = Command::new(SWEEP)
                .args([
                    "accept-apply",
                    &request.to_string_lossy(),
                    &format!("--now={NOW}"),
                ])
                .output()
                .expect("the first accept runs");
            assert!(
                first.status.success(),
                "{}",
                String::from_utf8_lossy(&first.stderr)
            );
            std::fs::write(root.join("verdicts-autosave.json"), &store).unwrap();
            std::fs::remove_file(root.join("engine/review-snapshot.json")).unwrap();
            std::fs::remove_dir_all(root.join("var")).unwrap();
        }
    }
    for name in OLDER {
        let directory = root.join("home").join(name);
        std::fs::create_dir_all(&directory).unwrap();
        for index in 0..files {
            std::fs::write(directory.join(format!("f{index}")), b"x").unwrap();
        }
    }
    let current = std::fs::read_to_string(root.join("home/current"))
        .ok()
        .map(|name| name.trim().to_owned());
    (request, current)
}

/// What an accept left: `Some(true)` when the snapshot is current, the pointer names it and the store is empty and kept as found, `Some(false)` when nothing is written, `current` naming what it named before, and `None` for anything between.
fn accepted_whole(root: &Path, store: &[u8], before: Option<&str>) -> Option<bool> {
    let current = std::fs::read_to_string(root.join("home/current"))
        .ok()
        .map(|name| name.trim().to_owned());
    let pointer = std::fs::read_to_string(root.join("engine/review-snapshot.json")).ok();
    let found = std::fs::read(root.join("verdicts-autosave.json")).expect("a store is there");
    let kept = root.join("var/keep/review-accept/store.json.gz").exists();
    match pointer {
        Some(pointer) => (current
            .as_deref()
            .is_some_and(|current| pointer.contains(current))
            && String::from_utf8_lossy(&found).contains("\"verdicts\": [\n\n]")
            && kept)
            .then_some(true),
        None => (found == store && !kept && current.as_deref() == before).then_some(false),
    }
}

/// Runs one stopped accept over `home`: started with a lifeline, stopped `trigger` after it starts or, with `after_prune`, that long after the prune first deletes an older snapshot, by closing the lifeline or by SIGTERM; it must end within twenty seconds, and a stop before the commit must leave nothing written and exit 3, one after it everything written, exit 0 and the answer. Returns whether it wrote everything.
fn stopped_accept(
    root: &Path,
    home: Home,
    files: usize,
    trigger: Duration,
    after_prune: bool,
    by_signal: bool,
) -> bool {
    let (request, before) = accept_trial(root, home, files);
    let store = std::fs::read(root.join("verdicts-autosave.json")).unwrap();
    let mut child = Command::new(SWEEP)
        .args([
            "accept-apply",
            &request.to_string_lossy(),
            "--lifeline=/dev/stdin",
            &format!("--now={NOW}"),
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("the accept starts");
    if after_prune {
        let deadline = Instant::now() + Duration::from_secs(20);
        while OLDER
            .iter()
            .all(|name| root.join("home").join(name).exists())
        {
            assert!(Instant::now() < deadline, "the prune never began");
            std::thread::sleep(Duration::from_micros(200));
        }
    }
    std::thread::sleep(trigger);
    if by_signal {
        let _ = Command::new("kill")
            .args(["-TERM", &child.id().to_string()])
            .status();
    } else {
        drop(child.stdin.take());
    }
    let status = wait_for(&mut child, Duration::from_secs(20));
    drop(child.stdin.take());
    let mut answer = String::new();
    if let Some(mut stdout) = child.stdout.take() {
        let _ = std::io::Read::read_to_string(&mut stdout, &mut answer);
    }
    let left = accepted_whole(root, &store, before.as_deref());
    let label = format!(
        "{home:?} at {trigger:?}{} by {}",
        if after_prune { " into the prune" } else { "" },
        if by_signal { "SIGTERM" } else { "the lifeline" }
    );
    match left {
        Some(true) => {
            assert_eq!(status.code(), Some(0), "{label}: a finished accept exits 0");
            assert!(
                answer.contains("\"state\": \"accepted\""),
                "{label}: {answer}"
            );
            true
        }
        Some(false) => {
            let by_default =
                std::os::unix::process::ExitStatusExt::signal(&status) == Some(libc::SIGTERM);
            assert!(
                status.code() == Some(3) || by_default,
                "{label}: a stop before the commit exits 3, or a SIGTERM that arrives before the process watches for it ends it by its default ({status:?})"
            );
            assert!(answer.is_empty(), "{label}: {answer}");
            false
        }
        None => panic!("{label} ({status:?}) left part of an accept"),
    }
}

/// The accept's section stopped at any moment, by its caller's end or by SIGTERM, over each kind of home, ends within its limit and leaves everything it writes or nothing: a stop before the take installs the snapshot exits 3 with nothing written (a SIGTERM that comes before the process has begun to watch for it ends it by its default, with nothing written either), and one after it lets the accept write the pointer, the store and its answer and exit 0, so no stop leaves the snapshot current with the pointer or the store unwritten, and none waits on itself while it holds the commit lock. The moments are spread evenly across the time a whole section takes over that home and a little past it, and some stops land on each side.
#[test]
fn an_accept_stopped_at_any_moment_writes_all_of_it_or_none() {
    for home in [Home::Empty, Home::Prune, Home::Kept] {
        let root = scratch("accept-whole").join(format!("{home:?}"));
        let (request, before) = accept_trial(&root, home, 300);
        let store = std::fs::read(root.join("verdicts-autosave.json")).unwrap();
        let started = Instant::now();
        let whole = Command::new(SWEEP)
            .args([
                "accept-apply",
                &request.to_string_lossy(),
                &format!("--now={NOW}"),
            ])
            .output()
            .expect("the accept runs");
        let took = started.elapsed();
        assert!(
            whole.status.success(),
            "{}",
            String::from_utf8_lossy(&whole.stderr)
        );
        assert!(String::from_utf8_lossy(&whole.stdout).contains("\"state\": \"accepted\""));
        assert_eq!(accepted_whole(&root, &store, before.as_deref()), Some(true));
        let mut outcomes = [0usize; 2];
        for trial in 0..16u32 {
            let root = scratch("accept-stopped").join(format!("{home:?}-{trial}"));
            let whole = stopped_accept(
                &root,
                home,
                300,
                took.mul_f64(1.2 * f64::from(trial / 2) / 8.0),
                false,
                trial % 2 == 1,
            );
            outcomes[usize::from(whole)] += 1;
        }
        // A machine that slows down after the timed accept stops all sixteen before their commit, so later stops follow until one accept finishes.
        let mut later = took.mul_f64(2.4);
        for trial in 16..22u32 {
            if outcomes[1] > 0 {
                break;
            }
            let root = scratch("accept-stopped").join(format!("{home:?}-{trial}"));
            let whole = stopped_accept(&root, home, 300, later, false, trial % 2 == 1);
            outcomes[usize::from(whole)] += 1;
            later *= 2;
        }
        assert!(outcomes[0] > 0 && outcomes[1] > 0, "{home:?}: {outcomes:?}");
    }
}

/// Stops that land after the commit, in the prune and the cleanup that follow it, where a stop that waited for the writer while it held the commit lock would never end: at many offsets from the moment the prune first deletes an older snapshot, over a home whose snapshot is new and over one that holds it already, by the lifeline and by SIGTERM, each accept ends within its limit, exit 0, with everything written.
#[test]
fn stops_through_the_commit_and_its_cleanup_never_hang() {
    for home in [Home::Prune, Home::Kept] {
        for offset in 0..10u64 {
            for by_signal in [false, true] {
                let root = scratch("accept-stress").join(format!("{home:?}-{offset}-{by_signal}"));
                assert!(stopped_accept(
                    &root,
                    home,
                    400,
                    Duration::from_millis(offset * 3),
                    true,
                    by_signal
                ));
                let _ = std::fs::remove_dir_all(&root);
            }
        }
    }
}

/// A store the crate does not read refuses the apply, which writes nothing, where a Python retake would keep it and empty it.
#[test]
fn an_accept_refuses_a_store_it_does_not_read() {
    let root = scratch("accept-refused");
    let request = accept_checkout(&root);
    std::fs::write(root.join("verdicts-autosave.json"), b"[]").unwrap();
    let output = Command::new(SWEEP)
        .args(["accept-apply", &request.to_string_lossy()])
        .output()
        .expect("the accept runs");
    assert_eq!(output.status.code(), Some(1));
    assert!(
        String::from_utf8_lossy(&output.stderr)
            .contains("does not read as an ams-review-verdicts/1 store: it is not a JSON object")
    );
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        b"[]"
    );
    assert!(
        !root.join("home/current").exists() && !root.join("engine/review-snapshot.json").exists()
    );
}

/// A store the review server reads as a verdict store but the crate refuses, here for a key held twice, is refused by the accept's plan and by the land with the remedy and the account of the server that the readiness check's store row gives it (`verdict_store::Refused`), and neither advises moving aside a store the server may be serving.
#[test]
fn the_accept_and_the_land_word_a_store_they_refuse_as_readiness_does() {
    let server = "the review server reads it as a verdict store and may be serving its verdicts";
    let mend = "Change any verdict in the review app, which rewrites the store in the writers' shape and keeps its verdicts; if that save fails, rewrite the file in that shape by hand, keeping its verdicts";
    let store = |stamp: &str| {
        format!(
            "{{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"{stamp}\", \"exported_at\": \"x\", \"verdicts\": [\n{{\"unit\": \"u-1\", \"verdict\": \"approve\", \"note\": \"x\", \"note\": \"\", \"at\": \"1\"}}\n]}}\n"
        )
    };

    let root = scratch("accept-plan-twice");
    let request = accept_checkout(&root);
    std::fs::write(root.join("verdicts-autosave.json"), store("S")).unwrap();
    let mut planned: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&request).unwrap()).unwrap();
    planned["mode"] = "plan".into();
    planned["take"] = serde_json::Value::Null;
    std::fs::write(&request, planned.to_string()).unwrap();
    let output = Command::new(SWEEP)
        .args(["accept-apply", &request.to_string_lossy()])
        .output()
        .expect("the accept runs");
    assert_eq!(
        output.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let answer: serde_json::Value =
        serde_json::from_slice(&output.stdout).expect("the plan's answer");
    let refusal = answer["refusal"].as_str().expect("a refusal");
    assert!(
        refusal.contains("holds the key \"note\" twice"),
        "{refusal}"
    );
    assert!(refusal.ends_with(&format!("{server}. {mend}")), "{refusal}");
    assert!(!refusal.contains("move it aside"), "{refusal}");

    let root = scratch("land-twice");
    tree_with(&root, store("A").as_bytes());
    let output = run(&swap_arguments(&root));
    assert_eq!(output.status.code(), Some(1));
    let stdout = String::from_utf8(output.stdout).expect("text");
    assert!(
        stdout.ends_with(&format!("{server}. {mend}; nothing moved\n")),
        "{stdout}"
    );
    assert!(!stdout.contains("move it aside"), "{stdout}");
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        store("A").as_bytes()
    );
}

/// The store as found is kept before the store is emptied, and a keep that fails leaves the store as it was: with the archive's directory unmakeable, the apply installs the snapshot and writes the pointer, answers that it wrote part of the accept and what to run, and the store still holds every verdict. Once the archive can be written, the kept copy unpacks to the store's bytes as they were.
#[test]
fn the_store_is_kept_before_it_is_emptied() {
    let root = scratch("accept-kept");
    let request = accept_checkout(&root);
    let store = std::fs::read(root.join("verdicts-autosave.json")).unwrap();
    std::fs::create_dir_all(root.join("var/keep")).unwrap();
    std::fs::write(
        root.join("var/keep/review-accept"),
        b"a file where the directory goes",
    )
    .unwrap();
    let output = Command::new(SWEEP)
        .args([
            "accept-apply",
            &request.to_string_lossy(),
            &format!("--now={NOW}"),
        ])
        .output()
        .expect("the accept runs");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let answer = String::from_utf8_lossy(&output.stdout);
    assert!(
        answer.contains("\"state\": \"partly-written\"")
            && answer.contains("is not emptied")
            && answer.contains("still holds the verdicts the accept took"),
        "{answer}"
    );
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        store
    );
    assert!(root.join("engine/review-snapshot.json").exists());
    std::fs::remove_file(root.join("var/keep/review-accept")).unwrap();
    let again = Command::new(SWEEP)
        .args([
            "accept-apply",
            &request.to_string_lossy(),
            &format!("--now={NOW}"),
        ])
        .output()
        .expect("the accept runs");
    assert!(String::from_utf8_lossy(&again.stdout).contains("\"state\": \"accepted\""));
    let kept = std::fs::read(root.join("var/keep/review-accept/store.json.gz")).unwrap();
    assert_eq!(&kept[..10], &[0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff]);
    let mut unpacked = Vec::new();
    std::io::Read::read_to_end(&mut flate_reader(&kept), &mut unpacked).unwrap();
    assert_eq!(unpacked, store);
}

/// The gzip member's deflate stream inflated with `miniz_oxide`, which the crate links, for a test that reads one file back.
fn flate_reader(member: &[u8]) -> std::io::Cursor<Vec<u8>> {
    let stream = &member[10..member.len() - 8];
    std::io::Cursor::new(
        miniz_oxide::inflate::decompress_to_vec(stream).expect("the stream inflates"),
    )
}

/// A write of the store that fails leaves the old store whole and no staging file: here the store's directory takes no new file.
#[test]
fn a_store_write_that_fails_leaves_the_old_store() {
    let root = scratch("land-unwritable");
    let store = b"{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"A\", \"exported_at\": \"A\", \"verdicts\": [\n{\"unit\": \"u-1\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"1\"}\n]}\n";
    tree_with(&root, store);
    let lock = root.join("verdicts-autosave.json.lock");
    std::fs::write(&lock, b"").unwrap();
    let directory = std::fs::metadata(&root).unwrap().permissions();
    let mut read_only = directory.clone();
    std::os::unix::fs::PermissionsExt::set_mode(&mut read_only, 0o555);
    std::fs::set_permissions(&root, read_only).unwrap();
    let output = run(&swap_arguments(&root));
    std::fs::set_permissions(&root, directory).unwrap();
    assert_eq!(
        output.status.code(),
        Some(1),
        "{}",
        String::from_utf8_lossy(&output.stdout)
    );
    assert!(String::from_utf8_lossy(&output.stderr).starts_with("ams-sweep: land: "));
    assert_eq!(
        std::fs::read(root.join("verdicts-autosave.json")).unwrap(),
        store
    );
    assert!(!root.join("verdicts-autosave.json.tmp").exists());
}
