//! What the driver's tests need this process for: a stop at a chosen moment of the commits, which no signal sent from outside can be aimed at, the request's form, and the files' names. `tests/table_build.rs` runs everything else through the command line, over the same stand-in for the kernel.

#[allow(dead_code)]
mod support {
    include!("../../tests/support/table_build.rs");
}

use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use serde_json::{Value, json};

use super::request::{parse_build, parse_settle};
use super::watch::Stage;
use super::*;
use crate::windows_parts::{Step, hook};
use support::Stand;

const CONFIGS: [&str; 3] = ["default", "ss03", "ss04"];

fn scratch(name: &str) -> PathBuf {
    static MADE: AtomicUsize = AtomicUsize::new(0);
    let directory = std::env::temp_dir().join(format!(
        "ams-table-build-{name}-{}-{}",
        std::process::id(),
        MADE.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&directory).expect("makeable");
    directory
}

/// Builds what `document` asks for in this process, `watch` its stops, and settles the record of a build that ends well.
fn built(
    stand: &Stand,
    document: &Value,
    watch: &Watch,
    committed: Committed<'_>,
) -> Result<Built, Failure> {
    let request = parse_build(document.to_string().as_bytes()).expect("a request");
    let spec = std::fs::read(&request.spec).expect("there");
    let run = Run {
        request: &request,
        spec: &spec,
        counts: &Counts::default(),
        watch,
        lines: &Lines {
            timings: false,
            limit: Duration::from_secs(10),
        },
        decides: true,
    };
    let built = build(&run, committed)?;
    if let Some(pending) = &built.pending {
        let settling = request::Settle {
            directory: request.directory.clone(),
            lines: pending.lines.clone(),
            pending: pending.clone(),
        };
        assert_eq!(settle(&stand.tables, &settling, &Watch::new()), Ok(None));
    }
    Ok(built)
}

fn stand(name: &str) -> Stand {
    let stand = Stand::new(&scratch(name), &CONFIGS);
    built(
        &stand,
        &stand.request("stamp-1"),
        &Watch::new(),
        &mut |_, _| {},
    )
    .expect("built");
    stand
}

fn stamps(stamps: [&str; 3]) -> Vec<Option<String>> {
    stamps.map(|stamp| Some(stamp.to_owned())).to_vec()
}

/// Names of files that only a build under way or given up has.
fn unfinished(stand: &Stand) -> Vec<String> {
    let listed: Vec<String> = CONFIGS
        .iter()
        .flat_map(|config| {
            let head = stand.head(config);
            let parts = head["segments"].as_array().expect("a list").clone();
            std::iter::once(head["base"].clone()).chain(parts)
        })
        .map(|part| part["name"].as_str().expect("a name").to_owned())
        .collect();
    stand
        .files()
        .into_keys()
        .filter(|name| {
            name.ends_with(".partial")
                || name.ends_with(".tmp")
                || ((name.ends_with(".base") || name.ends_with(".delta")) && !listed.contains(name))
        })
        .collect()
}

/// A stop between two commits leaves each configuration committed before it its new head and each one after it its previous head, with no file of the pass left; the two paths, a kernel run and a reuse, keep one rule. A stop after the last commit but one, just before the check ahead of the last, still stops it.
#[test]
fn a_stop_between_two_commits_leaves_the_rest_their_previous_heads() {
    for (reused, stop_after, left) in [
        (false, 1, ["stamp-2", "stamp-1", "stamp-1"]),
        (false, 2, ["stamp-2", "stamp-2", "stamp-1"]),
        (true, 1, ["stamp-2", "stamp-1", "stamp-1"]),
        (true, 2, ["stamp-2", "stamp-2", "stamp-1"]),
    ] {
        let stand = stand("between");
        stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(!reused);
        let watch = Watch::new();
        let mut commits = 0;
        let ended = built(&stand, &request, &watch, &mut |_, _| {
            commits += 1;
            if commits == stop_after {
                assert_eq!(watch.stop(15), Stage::Running);
            }
        });
        assert_eq!(ended.err(), Some(Failure::Stopped(15)));
        assert_eq!(commits, stop_after);
        assert_eq!(
            stand.stamps(),
            stamps(left),
            "reused {reused}, {stop_after}"
        );
        assert_eq!(unfinished(&stand), Vec::<String>::new());
        assert!(!stand.tables.join(files::REUSE_FILENAME).exists());
        // The directory is one the next build builds over.
        let mut next = stand.request("stamp-2");
        next["reuse"]["force"] = json!(false);
        built(&stand, &next, &Watch::new(), &mut |_, _| {}).expect("built");
        assert_eq!(stand.stamps(), stamps(["stamp-2"; 3]));
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// A panic between two commits, a kernel's run or a reuse alike, is a failure the caller hears of as it hears of every other: the head committed before it stays, the others are given up, and no file of theirs is left.
#[test]
fn a_panic_between_two_commits_is_a_failure() {
    for reused in [false, true] {
        let stand = stand("panics");
        stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(!reused);
        let ended = built(&stand, &request, &Watch::new(), &mut |_, _| {
            panic!("the test's own")
        });
        let message = "the table build panicked".to_owned();
        assert_eq!(ended.err(), Some(Failure::Error(message)));
        assert_eq!(stand.stamps(), stamps(["stamp-2", "stamp-1", "stamp-1"]));
        assert_eq!(unfinished(&stand), Vec::<String>::new());
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// The last commit is where a stop comes too late: one that arrives as the last head's staging file is whole, after the check and before either rename, changes nothing, and the build ends as one no signal reached. The same step of the commit before it stops the build at the last one's check.
#[test]
fn a_stop_that_arrives_as_the_last_commit_happens_is_too_late() {
    for (at, stage, left) in [
        (3, Stage::Decided, ["stamp-2"; 3]),
        (2, Stage::Running, ["stamp-2", "stamp-2", "stamp-1"]),
    ] {
        let stand = stand("last");
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(false);
        let watch = Arc::new(Watch::new());
        let (stopping, mut staged) = (Arc::clone(&watch), 0);
        hook::set(move |step| {
            if step == Step::HeadStaged {
                staged += 1;
                if staged == at {
                    assert_eq!(stopping.stop(2), stage);
                }
            }
        });
        let ended = built(&stand, &request, &watch, &mut |_, _| {});
        hook::clear();
        match stage {
            Stage::Decided => assert_eq!(ended.expect("built").configs.len(), 3),
            _ => assert_eq!(ended.err(), Some(Failure::Stopped(2))),
        }
        assert_eq!(stand.stamps(), stamps(left));
        assert_eq!(unfinished(&stand), Vec::<String>::new());
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// A stop recorded before the run begins refuses it before anything is written, and one recorded before a child starts refuses the start.
#[test]
fn a_stop_before_the_first_write_writes_nothing() {
    let stand = stand("early");
    let before = stand.files();
    let watch = Watch::new();
    assert_eq!(watch.stop(1), Stage::Idle);
    let ended = built(&stand, &stand.request("stamp-2"), &watch, &mut |_, _| {});
    assert_eq!(ended.err(), Some(Failure::Stopped(1)));
    assert_eq!(stand.files(), before);
    let started = watch.start_child(
        |_| {},
        || -> Result<(u32, ()), Failure> { panic!("started after a stop") },
    );
    assert_eq!(started.err(), Some(Failure::Stopped(1)));
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A commit that fails partway through a pass gives up the configurations after it, and says of a configuration whose head was already in place that it is.
#[test]
fn a_failure_after_a_head_is_in_place_says_so() {
    let stand = stand("placed");
    stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
    let mut request = stand.request("stamp-2");
    request["reuse"]["force"] = json!(true);
    // A part that no head lists once this pass's is in place, and which cannot be deleted as a file: a directory under a part's name.
    let stray = stand.tables.join("windows-ss03.tsv.gz.7.base");
    let made = stray.clone();
    let mut staged = 0;
    hook::set(move |step| {
        if step == Step::HeadStaged {
            staged += 1;
            if staged == 2 {
                std::fs::create_dir(&made).expect("makeable");
            }
        }
    });
    let ended = built(&stand, &request, &Watch::new(), &mut |_, _| {});
    hook::clear();
    let Err(Failure::Error(message)) = ended else {
        panic!("the pass failed");
    };
    assert!(
        message.starts_with("ss03's new windows head is in place, and then: "),
        "{message}"
    );
    std::fs::remove_dir(&stray).expect("there");
    assert_eq!(stand.stamps(), stamps(["stamp-2", "stamp-2", "stamp-1"]));
    assert_eq!(unfinished(&stand), Vec::<String>::new());
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// The binary is hashed again in the hold of the relink lock the kernel starts under, and that lock is still held as the kernel's process starts, so what runs is the binary the key names.
#[test]
fn the_kernel_starts_as_the_binary_the_key_names_under_the_relink_lock() {
    use kernel_run::hook::{self, Moment};
    for rebuilt in [false, true] {
        let stand = stand("relinked");
        stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(true);
        let (kernel, lock) = (stand.root.join("kernel.sh"), stand.root.join("relink.lock"));
        let reached = Arc::new(AtomicUsize::new(0));
        let seen = Arc::clone(&reached);
        hook::set(move |moment| match moment {
            Moment::Locking if rebuilt => {
                let text = std::fs::read_to_string(&kernel).expect("there");
                std::fs::write(&kernel, text + "# built again\n").expect("writable");
            }
            Moment::Locking => {}
            Moment::Spawning => {
                let lock = std::fs::File::open(&lock).expect("made");
                assert!(lock.try_lock().is_err(), "a build could relink the kernel");
                seen.fetch_add(1, Ordering::Relaxed);
            }
            Moment::Waiting => {}
        });
        let _ = std::fs::remove_file(stand.root.join("pid"));
        let ended = built(&stand, &request, &Watch::new(), &mut |_, _| {});
        hook::clear();
        assert_eq!(reached.load(Ordering::Relaxed), usize::from(!rebuilt));
        assert_eq!(stand.root.join("pid").exists(), !rebuilt);
        if rebuilt {
            let Err(Failure::Error(message)) = ended else {
                panic!("the key names another binary");
            };
            assert!(
                message.contains("it was built again since the key was taken"),
                "{message}"
            );
            assert_eq!(stand.stamps(), stamps(["stamp-1"; 3]));
        } else {
            ended.expect("built");
        }
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// A panic of the calling thread while the kernel runs is a failure told at once, wherever a kernel that never exits is: the kernel is killed before anything waits for it and reaped, and no file of the pass is left.
#[test]
fn a_panic_while_the_kernel_runs_does_not_wait_for_it() {
    use kernel_run::hook::{self, Moment};
    for point in ["start", "payloads", "end"] {
        let stand = Arc::new(stand("panics-early"));
        stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(true);
        let reached = stand.root.join("reached");
        // Well past the test's own wait, and an end for the kernel of a run that does not kill it.
        stand.at(point, "echo $$ >\"$here/reached.new\"\nmv \"$here/reached.new\" \"$here/reached\"\nexec sleep 120\n");
        let (done, ended) = std::sync::mpsc::channel();
        let (built_over, seen) = (Arc::clone(&stand), reached.clone());
        std::thread::spawn(move || {
            hook::set(move |moment| {
                if moment == Moment::Waiting {
                    while !seen.exists() {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    panic!("the test's own")
                }
            });
            let watch = Watch::new();
            let ended = built(&built_over, &request, &watch, &mut |_, _| {});
            let _ = done.send((ended.err(), watch.has_child()));
        });
        let ended = ended.recv_timeout(Duration::from_secs(30));
        let (failure, child) = ended.expect("the run does not wait for the kernel");
        let message = "the wait for the kernel panicked".to_owned();
        assert_eq!(failure, Some(Failure::Error(message)), "{point}");
        assert!(!child, "{point}");
        let pid = std::fs::read_to_string(&reached).expect("there");
        let pid = pid.trim().parse().expect("a pid");
        assert!(
            kernel_proc::wait_exit(pid).is_err(),
            "{point}: it is reaped"
        );
        assert_eq!(stand.stamps(), stamps(["stamp-1"; 3]), "{point}");
        assert_eq!(unfinished(&stand), Vec::<String>::new(), "{point}");
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// The record is deleted before any table file, so a build that ends between the two leaves none that names a file it deleted; its staging file goes with it.
#[test]
fn the_record_goes_before_the_stale_tables() {
    let stand = stand("retracted");
    let partial = stand.tables.join("table-reuse.json.partial");
    std::fs::write(&partial, "half").expect("writable");
    assert!(stand.tables.join(files::REUSE_FILENAME).exists());
    // A stale table that cannot be deleted as a file, which ends the build there.
    let stale = stand.tables.join("joins-ss99.tsv");
    std::fs::create_dir(&stale).expect("makeable");
    let ended = built(
        &stand,
        &stand.request("stamp-2"),
        &Watch::new(),
        &mut |_, _| {},
    );
    let Err(Failure::Error(message)) = ended else {
        panic!("the stale table is a directory");
    };
    assert!(message.contains("joins-ss99.tsv"), "{message}");
    assert!(!stand.tables.join(files::REUSE_FILENAME).exists());
    assert!(!partial.exists());
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A pipe in a table file's place, put there once the directory was listed, is no file to reuse, and the check does not wait for its writer.
#[test]
fn a_pipe_in_a_table_file_s_place_is_not_waited_on() {
    let stand = stand("reuse-pipe");
    let configs = CONFIGS.map(str::to_owned);
    let request = parse_build(stand.request("stamp-2").to_string().as_bytes()).expect("one");
    let path = stand.tables.join("joins-ss03.tsv");
    let (done, ended) = std::sync::mpsc::channel();
    let tables = stand.tables.clone();
    std::thread::spawn(move || {
        let lines = &request.reuse.as_ref().expect("a key").lines;
        let listed = std::sync::Once::new();
        let found = files::reusable_tables(&tables, lines, &configs, &|| {
            // Before the first file is hashed.
            listed.call_once(|| {
                std::fs::remove_file(&path).expect("there");
                let made = std::process::Command::new("mkfifo").arg(&path).status();
                assert!(made.expect("mkfifo runs").success());
            });
            Ok(())
        });
        let _ = done.send(found.expect("no stop").err());
    });
    let why = ended.recv_timeout(Duration::from_secs(20));
    assert_eq!(
        why.expect("it does not wait").as_deref(),
        Some("joins-ss03.tsv does not read")
    );
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A part replaced once the reuse check has hashed it, by a file of the same size, is not committed: the route knows each part as the file that was hashed.
#[test]
fn a_part_replaced_after_its_hash_is_not_committed() {
    let stand = stand("replaced");
    let configs = CONFIGS.map(str::to_owned);
    let request = parse_build(stand.request("stamp-2").to_string().as_bytes()).expect("one");
    let lines = &request.reuse.as_ref().expect("a key").lines;
    let record = std::fs::read(stand.tables.join(files::REUSE_FILENAME)).expect("there");
    let record: Value = serde_json::from_slice(&record).expect("JSON");
    let (hashed, last) = (
        AtomicUsize::new(0),
        record["files"].as_object().expect("one").len(),
    );
    let base = stand.tables.join("windows-default.tsv.gz.0.base");
    let found = files::reusable_tables(&stand.tables, lines, &configs, &|| {
        // Before the last file is hashed, the first configuration's base long since.
        if hashed.fetch_add(1, Ordering::Relaxed) + 1 == last {
            let size = std::fs::metadata(&base).expect("there").len();
            std::fs::remove_file(&base).expect("there");
            std::fs::write(&base, vec![0; usize::try_from(size).expect("small")])
                .expect("writable");
        }
        Ok(())
    });
    let reusable = found.expect("no stop").expect("a hit");
    let heads = files::restamped_lines(&stand.tables, &configs, "stamp-2").expect("read");
    let (head, line) = heads.into_iter().next().expect("the default's");
    let mut route =
        Route::restamped("default", &stand.tables, head, &reusable.found).expect("a route");
    windows_parts::stage_restamp(&mut route, &line).expect("staged");
    let refusal = windows_parts::pack_config(
        &mut route,
        "stamp-2",
        &reusable.digests[0],
        &Counts::default(),
    )
    .expect_err("another file");
    assert_eq!(
        refusal.to_string(),
        "windows-default.tsv.gz.0.base is not the file this pass wrote or was planned over"
    );
    assert_eq!(stand.stamps(), stamps(["stamp-1"; 3]));
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A build hands over no record when a file it checked before it reused the tables, or a settlement or join table it checked as its kernel ended, is another by the time its heads are in place, or when a part no head lists is there by then; the tables are built all the same.
#[test]
fn a_file_changed_while_the_heads_commit_is_not_recorded() {
    for (reused, name) in [
        (true, "joins-ss03.tsv"),
        (true, "settlement-default.tsv"),
        (true, "windows-ss03.tsv.gz.9.base"),
        (false, "windows-ss03.tsv.gz.9.base"),
        (false, "joins-ss03.tsv"),
        (false, "settlement-default.tsv"),
    ] {
        let stand = stand("changed");
        stand.serve("stamp-2", &["other\t-\t-\t-\t-\t-\tother\n"], &["moved\n"]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(!reused);
        let mut commits = 0;
        let ended = built(&stand, &request, &Watch::new(), &mut |_, _| {
            commits += 1;
            if commits == 3 {
                let path = stand.tables.join(name);
                // A table of the same form where there is one, which a check of the form alone would take.
                let text = std::fs::read_to_string(&path).unwrap_or_default();
                let row = if name.starts_with("joins-") {
                    "qsPea\tqsPea\tbreak\t0\n"
                } else {
                    "other\t-\t-\t-\t-\t-\tother\t-\t\n"
                };
                std::fs::write(&path, text + row).expect("writable");
            }
        });
        let ended = ended.expect("built");
        assert_eq!(ended.reused, reused);
        assert!(ended.pending.is_none(), "{name}, reused {reused}");
        assert_eq!(stand.stamps(), stamps(["stamp-2"; 3]));
        let _ = std::fs::remove_dir_all(&stand.root);
    }
}

/// A settle stopped as its record's staging file is whole leaves neither that file nor a record, and writes no count.
#[test]
fn a_record_that_is_refused_its_place_leaves_no_file() {
    let directory = scratch("refused-record");
    let (target, counts) = (directory.join("record"), directory.join("counts"));
    std::fs::write(&counts, "").expect("writable");
    let staging = windows_parts::staging_path(&target);
    let refused = windows_parts::replace_file(&target, "text", &Counts::at(&counts), || {
        assert!(staging.exists(), "the staging file is whole by then");
        Err(windows_parts::Error::Value("stopped".to_owned()))
    });
    assert!(refused.is_err());
    assert!(!staging.exists() && !target.exists());
    assert_eq!(std::fs::read_to_string(&counts).expect("there"), "");
    let _ = std::fs::remove_dir_all(&directory);
}

/// Sets the value at a path of keys joined by dots, or removes it with `None`.
fn changed(document: &Value, path: &str, value: Option<Value>) -> Value {
    let mut document = document.clone();
    let (parents, name) = path.rsplit_once('.').unwrap_or(("", path));
    let mut at = &mut document;
    for key in parents.split('.').filter(|key| !key.is_empty()) {
        at = &mut at[key];
    }
    let members = at.as_object_mut().expect("an object");
    match value {
        Some(value) => members.insert(name.to_owned(), value),
        None => members.remove(name),
    };
    document
}

/// A build's request holds exactly its fields, each of its kind and in its range, and says nothing twice that does not agree.
#[test]
fn a_build_request_is_held_to_its_form() {
    let stand = Stand::new(&scratch("request"), &CONFIGS);
    let whole = stand.request("stamp-1");
    let request = parse_build(whole.to_string().as_bytes()).expect("a request");
    assert_eq!(request.configs, CONFIGS);
    assert_eq!(request.limits.kernel, Duration::from_secs(60));
    let digest = json!("0".repeat(64));
    for (path, value, refusal) in [
        (
            "format",
            Some(json!("ams-table-build-request/2")),
            "not an ams-table-build-request/1 request",
        ),
        ("spec", None, "the request has no spec"),
        ("extra", Some(json!(1)), "holds \"extra\""),
        (
            "kernel",
            Some(json!("")),
            "kernel is not a string that holds something",
        ),
        (
            "kernel",
            Some(json!("ams-kernel")),
            "kernel is \"ams-kernel\", a bare name",
        ),
        ("directory", Some(json!("a\0b")), "directory holds a NUL"),
        ("configs", Some(json!([])), "configs names no configuration"),
        (
            "configs",
            Some(json!(["ss03", "ss03"])),
            "configs names ss03 twice",
        ),
        (
            "settlement_configs",
            Some(json!(["default", "ss03", "ss04", "SS03"])),
            "settlement_configs names SS03 twice",
        ),
        (
            "configs",
            Some(json!(["../x"])),
            "names \"../x\", which is no configuration",
        ),
        (
            "configs",
            Some(json!(["-x"])),
            "names \"-x\", which is no configuration",
        ),
        (
            "configs",
            Some(json!(["a,b"])),
            "names \"a,b\", which is no configuration",
        ),
        (
            "settlement_configs",
            Some(json!(["default", "ss03"])),
            "configs names ss04, which settlement_configs does not",
        ),
        (
            "inputs",
            Some(json!("two words")),
            "inputs is \"two words\"",
        ),
        ("inputs", Some(json!("a\"b")), "inputs is "),
        (
            "inputs",
            Some(json!("unstamped")),
            "the kernel's word for no stamp",
        ),
        (
            "inputs",
            Some(json!(null)),
            "reuse is asked for by a build with no inputs",
        ),
        (
            "threads",
            Some(json!(0)),
            "threads is 0, not an integer from 1 to 1024",
        ),
        ("threads", Some(json!(-1)), "threads is -1"),
        ("threads", Some(json!(1.0)), "threads is 1.0"),
        (
            "threads",
            Some(json!(18_446_744_073_709_551_615_u64)),
            "threads is 18446744073709551615",
        ),
        (
            "threads",
            Some(json!(3)),
            "record.width is not the build's threads",
        ),
        (
            "scratch_beside_default",
            Some(json!("0")),
            "scratch_beside_default is \"0\"",
        ),
        (
            "modes",
            Some(json!(["--timings"])),
            "\"--timings\", which is no mode flag",
        ),
        (
            "modes",
            Some(json!(["--deep-classes-off", "--deep-classes-off"])),
            "modes holds --deep-classes-off twice",
        ),
        (
            "modes",
            Some(json!(["--deep-classes-off"])),
            "reuse.lines.modes is \"\"",
        ),
        ("seconds.kernel", Some(json!(0)), "seconds.kernel is 0"),
        ("seconds.grace", Some(json!(-1)), "seconds.grace is -1"),
        ("seconds.relink", Some(json!(1e300)), "seconds.relink is 1e"),
        ("seconds.relink", None, "seconds has no relink"),
        (
            "record",
            Some(json!(null)),
            "reuse is asked for by a build with no record",
        ),
        ("record.runes", Some(json!(1.5)), "record.runes is 1.5"),
        (
            "record.structure",
            Some(digest.clone()),
            "reuse.lines.structure is",
        ),
        (
            "record.code",
            Some(json!("c0de rss_gb=1")),
            "record.code is",
        ),
        (
            "reuse.force",
            Some(json!(0)),
            "reuse.force is not true or false",
        ),
        (
            "reuse.lines.spec",
            Some(json!("AB")),
            "reuse.lines.spec is \"AB\", not a SHA-256",
        ),
        (
            "reuse.lines.binary",
            Some(json!("A".repeat(64))),
            "not a SHA-256",
        ),
        (
            "reuse.lines.configs",
            Some(json!("default,ss03")),
            "reuse.lines.configs is",
        ),
        ("reuse.lines.driver", None, "reuse.lines has no driver"),
        (
            "reuse.lines.more",
            Some(digest),
            "reuse.lines holds \"more\"",
        ),
        (
            "reuse.lines.format",
            Some(json!("ams-table-reuse/2")),
            "reuse.lines is not an ams-table-reuse/1 key",
        ),
    ] {
        let refused = parse_build(changed(&whole, path, value.clone()).to_string().as_bytes());
        let message = refused.expect_err(&format!("{path} {value:?}"));
        assert!(message.contains(refusal), "{path} {value:?}: {message}");
    }
    let text = whole.to_string();
    for (once, twice, refusal) in [
        (
            "\"threads\":2",
            "\"threads\":2,\"threads\":2",
            "an object holds \"threads\" twice",
        ),
        (
            "\"force\":false",
            "\"force\":true,\"force\":false",
            "an object holds \"force\" twice",
        ),
        (
            "\"threads\":2",
            "\"threads\":99999999999999999999",
            "threads is",
        ),
        (
            "\"threads\":2",
            "\"threads\":2 2",
            "not an ams-table-build-request/1 request: expected",
        ),
    ] {
        assert!(text.contains(once));
        let message = parse_build(text.replacen(once, twice, 1).as_bytes()).expect_err(twice);
        assert!(message.contains(refusal), "{twice}: {message}");
    }
    assert!(parse_build(format!("{text} {{}}").as_bytes()).is_err());
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A settle's request holds a whole record, whose digests are of the configurations its key names.
#[test]
fn a_settle_request_is_held_to_its_form() {
    let stand = Stand::new(&scratch("settle-request"), &CONFIGS);
    let digest = "0".repeat(64);
    let whole = json!({
        "format": "ams-table-settle-request/1",
        "directory": "tables",
        "lines": stand.lines(),
        "pending": {
            "format": "ams-table-reuse/1",
            "lines": stand.lines(),
            "digests": {"default": digest, "ss03": digest, "ss04": digest},
            "files": {"joins-default.tsv": digest},
        },
    });
    let parsed = parse_settle(whole.to_string().as_bytes()).expect("a request");
    // The record is the text `json.dumps(record, indent=1)` writes, whose keys keep the request's order.
    let text = parsed.pending.text();
    assert!(
        text.starts_with("{\n \"format\": \"ams-table-reuse/1\",\n \"lines\": {\n  \"format\"")
    );
    assert!(text.ends_with(&format!("\"joins-default.tsv\": \"{digest}\"\n }}\n}}\n")));
    for (path, value, refusal) in [
        ("pending", Some(json!(null)), "pending is not an object"),
        (
            "pending.format",
            Some(json!("x")),
            "pending is not an ams-table-reuse/1 record",
        ),
        (
            "pending.digests",
            Some(json!({"default": digest})),
            "pending.digests holds",
        ),
        (
            "pending.digests.ss03",
            Some(json!(3)),
            "pending.digests.ss03 is not a string",
        ),
        (
            "pending.files",
            Some(json!([])),
            "pending.files is not an object",
        ),
        ("lines", None, "the request has no lines"),
    ] {
        let message =
            parse_settle(changed(&whole, path, value).to_string().as_bytes()).expect_err(path);
        assert!(message.contains(refusal), "{path}: {message}");
    }
    let _ = std::fs::remove_dir_all(&stand.root);
}

/// A table file's name gives its configuration, the kernel's staging file of a settlement or join table as well, and no other file's does.
#[test]
fn a_table_file_is_known_by_its_name() {
    for (name, config) in [
        ("settlement-ss03+ss05.tsv", Some("ss03+ss05")),
        ("joins-default.tsv", Some("default")),
        ("windows-ss03.head.json.gz", Some("ss03")),
        ("windows-ss03.head.json.gz.tmp", Some("ss03")),
        ("windows-ss03.tsv.gz.head", Some("ss03")),
        ("windows-ss03.tsv.gz.head.partial", Some("ss03")),
        ("windows-ss03.tsv.gz.12.base", Some("ss03")),
        ("windows-ss03.tsv.gz.0.12.delta.partial", Some("ss03")),
        ("windows-ss03.tsv.gz.0.delta", None),
        ("windows-ss03.tsv.gz.x.base", None),
        ("windows-ss03.tsv.gz.0.1.2.delta", None),
        ("windows-ss03.tsv.gz", None),
        ("windows-.tsv.gz.head", None),
        ("settlement-.tsv", None),
        ("settlement-ss03.tsv.partial", Some("ss03")),
        ("joins-every-set.tsv.partial", Some("every-set")),
        ("settlement-.tsv.partial", None),
        ("settlement-ss03.partial", None),
        ("table-reuse.json", None),
        ("kern.tsv", None),
    ] {
        assert_eq!(files::table_file_config(name), config, "{name}");
    }
}

/// The command line takes one request and `--timings`, or `--settle` and one request.
#[test]
fn a_command_line_names_one_request() {
    let plan_of = |line: &[&str]| {
        let line: Vec<String> = line.iter().map(|word| (*word).to_owned()).collect();
        match plan(&line) {
            Ok(Plan::Build { request, timings }) => format!("build {request} {timings}"),
            Ok(Plan::Settle { request }) => format!("settle {request}"),
            Err(line) => line.unwrap_or_else(|| "usage".to_owned()),
        }
    };
    assert_eq!(plan_of(&["r"]), "build r false");
    assert_eq!(plan_of(&["--timings", "r"]), "build r true");
    assert_eq!(plan_of(&["--settle", "r"]), "settle r");
    for refused in [
        &[][..],
        &["r", "s"],
        &["--settle"],
        &["--settle", "r", "--timings"],
    ] {
        assert_eq!(plan_of(refused), "usage", "{refused:?}");
    }
    assert_eq!(plan_of(&["r", "--help"]), "unknown flag --help");
}
