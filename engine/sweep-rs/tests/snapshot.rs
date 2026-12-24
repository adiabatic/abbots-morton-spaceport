//! Tests of the snapshot side's subcommands through their command lines, `ams-sweep snapshot-take`, `snapshot-load`, `snapshot-install` and `accept-sweep`, over the two small builds `tests/fixtures/make_snapshot.py` writes (`tests/fixtures/snapshot/before/` and `after/`) and the golden outputs under `tests/fixtures/snapshot/golden/`: the record a take of `before/` writes, a snapshot of it that Python took (`python-snapshot/`, whose gzipped files the system's zlib packed), each configuration's window diff of that snapshot against `after/` (which `src/window_diff.rs`'s unit tests read), and the record the accept's sweep writes over them. The unit tests under `src/` call the readers, the diff and the merge as functions; these check what only a process shows: what each writes to disk and stdout, its exit status, and what it leaves behind when it refuses or its caller goes.
//!
//! **The goldens.** No program writes the golden files, and the crate's output is held to them. `python-snapshot/` is never rewritten: it stands for the snapshots under `var/keep/review-snapshot/` that Python took, which the crate must go on loading, diffing against and installing. A change that must rewrite another golden, a snapshot format bump, a changed record or a change to the builds, writes it from the crate's own output and checks it by hand before committing it, since a golden the code under test wrote proves nothing by itself: `snapshot.json`'s digest is the SHA-256 of the canonical JSON of its format, tables' stamp, configurations, files' content SHA-256 digests and windows' `table_digest`s, computed apart from the crate (the module doc of `src/snapshot.rs` gives the form), and each file's `sha256` and `bytes` are those of `before/`'s file, unpacked, as `sha256sum` and `wc -c` give them; a window diff's changed windows are the rows `after/` settles differently from `before/` (`make_snapshot.py`'s `_windows` lists the rows each build holds, a handful a configuration, so the windows, groups and cells can be counted by hand) and each witness spells a text that reaches its window; and the sweep's record lists every cell change of the window diffs as unwitnessed, since the fixture fonts hold no Quikscript letter, with the counts the diffs give. `engine/test_review_accept_sweep.py` holds a sweep with finds, over the engine suite's mini builds, to a golden of its own.

use std::io::Write as _;
use std::os::unix::fs::MetadataExt as _;
use std::os::unix::process::CommandExt as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

use serde_json::Value;

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

const CONFIGS: [&str; 6] = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];

fn fixtures() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures")
}

/// The mini fixture spec's dump.
fn spec() -> String {
    fixtures()
        .join("review-units/spec.json")
        .to_string_lossy()
        .into_owned()
}

/// This test's own scratch directory under `target/`, cleared first, holding copies of the two builds.
fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/snapshot-cli")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    for build in ["before", "after"] {
        let target = directory.join(build);
        std::fs::create_dir(&target).expect("a build directory");
        for entry in
            std::fs::read_dir(fixtures().join("snapshot").join(build)).expect("the fixture")
        {
            let entry = entry.expect("an entry");
            std::fs::copy(entry.path(), target.join(entry.file_name())).expect("a copy");
        }
    }
    directory
}

fn run(arguments: &[&str], stdin: &str) -> Output {
    let mut child = Command::new(SWEEP)
        .args(arguments)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    child
        .stdin
        .take()
        .expect("a stdin")
        .write_all(stdin.as_bytes())
        .expect("the request is written");
    child.wait_with_output().expect("the binary ends")
}

fn take_request(root: &Path, home: &Path) -> String {
    serde_json::json!({
        "format": "ams-snapshot-take-request/1",
        "tables": root.join("before"),
        "home": home,
        "spec": spec(),
        "configs": CONFIGS,
        "source": "before",
        "python": "3.15.2",
    })
    .to_string()
}

fn golden(name: &str) -> String {
    std::fs::read_to_string(fixtures().join("snapshot/golden").join(name)).expect("a golden file")
}

fn json(text: &str) -> Value {
    serde_json::from_str(text).expect("JSON")
}

/// The answer's one line, the command having written nothing to stderr.
fn answer(output: &Output) -> Value {
    assert_eq!(
        output.status.code(),
        Some(0),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let stdout = String::from_utf8(output.stdout.clone()).expect("UTF-8");
    assert!(
        stdout.ends_with('\n') && stdout.matches('\n').count() == 1,
        "{stdout}"
    );
    json(&stdout)
}

/// One refusal line on stderr and exit 1.
fn refused(output: &Output) -> String {
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    let stderr = String::from_utf8(output.stderr.clone()).expect("UTF-8");
    assert!(
        stderr.starts_with("ams-sweep: ") && stderr.matches('\n').count() == 1,
        "{stderr}"
    );
    stderr
}

/// Takes the snapshot of `before` into `home` and returns its directory.
fn take(root: &Path, home: &Path) -> PathBuf {
    let answer = answer(&run(&["snapshot-take", "-"], &take_request(root, home)));
    PathBuf::from(answer["directory"].as_str().expect("a directory"))
}

/// Every file under `root`, by its path relative to it, sorted.
fn tree(root: &Path) -> Vec<String> {
    let mut found = Vec::new();
    let mut stack = vec![root.to_owned()];
    while let Some(directory) = stack.pop() {
        for entry in std::fs::read_dir(&directory).expect("a directory") {
            let path = entry.expect("an entry").path();
            found.push(
                path.strip_prefix(root)
                    .expect("under the root")
                    .to_string_lossy()
                    .into_owned(),
            );
            if path.is_dir() {
                stack.push(path);
            }
        }
    }
    found.sort();
    found
}

/// The take writes the golden record but for the clock, names its directory for its digest, points `current` at it, gzips the tables to their own content, and links the windows files.
#[test]
fn a_take_writes_the_golden_snapshot() {
    let root = scratch("take");
    let home = root.join("home");
    let output = run(&["snapshot-take", "-"], &take_request(&root, &home));
    let answer = answer(&output);
    assert!(output.stderr.is_empty());
    let expected = json(&golden("snapshot.json"));
    let digest = expected["digest"].as_str().expect("a digest");
    let directory = home.join(&digest[..12]);
    assert_eq!(
        answer["directory"].as_str(),
        Some(directory.to_str().expect("a path"))
    );
    let written = std::fs::read_to_string(directory.join("snapshot.json")).expect("a record");
    let mut record = json(&written);
    let taken_at = record["taken_at"].as_str().expect("a time").to_owned();
    assert_eq!(taken_at.len(), 20);
    record["taken_at"] = expected["taken_at"].clone();
    assert_eq!(record, expected);
    assert_eq!(
        written.replace(&taken_at, expected["taken_at"].as_str().expect("a time")),
        golden("snapshot.json")
    );
    assert_eq!(answer["record"], json(&written));
    assert_eq!(
        std::fs::read_to_string(home.join("current")).expect("current"),
        format!("{}\n", &digest[..12])
    );
    let unpacked = |path: &Path| {
        let mut out = Vec::new();
        let mut reader = std::process::Command::new("gzip")
            .args(["-dc", path.to_str().expect("a path")])
            .output()
            .expect("gzip runs");
        assert!(reader.status.success());
        out.append(&mut reader.stdout);
        out
    };
    for config in CONFIGS {
        for (name, source) in [
            (
                format!("settlement-{config}.tsv.gz"),
                format!("settlement-{config}.tsv"),
            ),
            (
                format!("joins-{config}.tsv.gz"),
                format!("joins-{config}.tsv"),
            ),
        ] {
            assert_eq!(
                unpacked(&directory.join(name)),
                std::fs::read(root.join("before").join(source)).expect("a table")
            );
        }
        for name in [
            format!("windows-{config}.head.json.gz"),
            format!("windows-{config}.tsv.gz.1.base"),
        ] {
            let placed = std::fs::metadata(directory.join("windows").join(&name)).expect("a part");
            let source = std::fs::metadata(root.join("before").join(&name)).expect("a part");
            assert_eq!(
                placed.ino(),
                source.ino(),
                "{name} is a link to the build's"
            );
        }
        let head = format!("windows-{config}.tsv.gz.head");
        assert_eq!(
            std::fs::read(directory.join("windows").join(&head)).expect("a head"),
            std::fs::read(root.join("before").join(&head)).expect("a head")
        );
    }
    assert_eq!(
        std::fs::metadata(&directory).expect("the snapshot").mode() & 0o777,
        0o755
    );
    assert!(
        tree(&home)
            .iter()
            .all(|name| !name.starts_with(".taking-") && !name.ends_with(".partial"))
    );
}

/// A second take of a build already taken keeps the directory there, and a take of another build keeps the one `current` named as the previous and deletes the rest.
#[test]
fn a_take_keeps_the_previous_snapshot() {
    let root = scratch("previous");
    let home = root.join("home");
    let first = take(&root, &home);
    std::fs::create_dir_all(home.join("0123456789ab")).expect("an older snapshot");
    let again = take(&root, &home);
    assert_eq!(first, again);
    assert!(!home.join("0123456789ab").exists());
    let other = root.join("other");
    std::fs::rename(root.join("after"), &other).expect("a rename");
    std::fs::rename(root.join("before"), root.join("after")).expect("a rename");
    std::fs::rename(&other, root.join("before")).expect("a rename");
    let second = take(&root, &home);
    assert_ne!(first, second);
    let names = tree(&home)
        .into_iter()
        .filter(|name| !name.contains('/'))
        .collect::<Vec<_>>();
    let mut expected = vec![
        first
            .file_name()
            .expect("a name")
            .to_string_lossy()
            .into_owned(),
        second
            .file_name()
            .expect("a name")
            .to_string_lossy()
            .into_owned(),
        "current".to_owned(),
    ];
    expected.sort();
    assert_eq!(names, expected);
}

/// An install moves a snapshot taken into another home in under its digest's name, makes it current and keeps the one current before; installing the same snapshot again drops the copy and keeps the directory there; a directory that does not read is refused, exiting 1 with one line.
#[test]
fn an_install_moves_a_snapshot_in() {
    let root = scratch("install");
    let home = root.join("home");
    let first = take(&root, &home);
    let other = root.join("other");
    std::fs::rename(root.join("after"), &other).expect("a rename");
    std::fs::rename(root.join("before"), root.join("after")).expect("a rename");
    std::fs::rename(&other, root.join("before")).expect("a rename");
    let scratch_home = root.join("scratch-home");
    let taken = take(&root, &scratch_home);
    let output = run(
        &[
            "snapshot-install",
            taken.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    );
    let installed = answer(&output);
    assert_eq!(installed["format"], "ams-snapshot-install/1");
    let directory = home.join(taken.file_name().expect("a name"));
    assert_eq!(installed["directory"].as_str(), directory.to_str());
    assert!(!taken.exists() && directory.is_dir() && first.is_dir());
    assert_eq!(
        std::fs::read_to_string(home.join("current")).expect("current"),
        format!("{}\n", taken.file_name().expect("a name").to_string_lossy())
    );
    std::fs::remove_file(scratch_home.join("current")).expect("the scratch home's current");
    let again = take(&root, &scratch_home);
    answer(&run(
        &[
            "snapshot-install",
            again.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    assert!(!again.exists() && directory.is_dir());
    let error = refused(&run(
        &[
            "snapshot-install",
            root.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    assert!(error.contains("does not read"), "{error}");
    assert_eq!(run(&["snapshot-install", "a"], "").status.code(), Some(2));
}

/// A take that refuses, before or after it stages the configurations before the refused one, exits 1 with one line and leaves the home as it was.
#[test]
fn a_refused_take_leaves_the_home_as_it_was() {
    let root = scratch("refused");
    let home = root.join("home");
    take(&root, &home);
    let before = tree(&home);
    for (name, break_it) in [
        (
            "no font",
            Box::new(|build: &Path| {
                std::fs::remove_file(build.join("Senior-Regular.otf")).expect("a font")
            }) as Box<dyn Fn(&Path)>,
        ),
        (
            "a missing head",
            Box::new(|build: &Path| {
                std::fs::remove_file(build.join("windows-ss04.tsv.gz.head")).expect("a head")
            }),
        ),
        (
            "two builds' heads",
            Box::new(|build: &Path| restamp(build, "ss07", "fp-other")),
        ),
        (
            "a part missing",
            Box::new(|build: &Path| {
                std::fs::remove_file(build.join("windows-ss07.tsv.gz.1.base")).expect("a part")
            }),
        ),
        (
            "a rule short",
            Box::new(|build: &Path| {
                let path = build.join("settlement-ss07.tsv");
                let text = std::fs::read_to_string(&path).expect("a table");
                let kept: Vec<&str> = text.lines().collect();
                std::fs::write(&path, kept[..kept.len() - 1].join("\n") + "\n").expect("a table");
            }),
        ),
    ] {
        let copy = root.join(name.replace(' ', "-"));
        std::fs::create_dir(&copy).expect("a copy");
        for entry in std::fs::read_dir(root.join("before")).expect("the build") {
            let entry = entry.expect("an entry");
            std::fs::copy(entry.path(), copy.join(entry.file_name())).expect("a copy");
        }
        break_it(&copy);
        let mut request = json(&take_request(&root, &home));
        request["tables"] = Value::from(copy.to_str().expect("a path"));
        let error = refused(&run(&["snapshot-take", "-"], &request.to_string()));
        assert!(
            error.contains(copy.to_str().expect("a path")),
            "{name}: {error}"
        );
        assert_eq!(tree(&home), before, "{name}");
    }
}

/// Stamps `config`'s windows head and head file in `build` with `stamp`, as another build's would be: the head line's `inputs` and the head's, and the head file's size and SHA-256 the head records, the head file packed by the system's `gzip`.
fn restamp(build: &Path, config: &str, stamp: &str) {
    let head_file = build.join(format!("windows-{config}.head.json.gz"));
    let line = Command::new("gzip")
        .arg("-dc")
        .arg(&head_file)
        .output()
        .expect("gzip runs")
        .stdout;
    let line = String::from_utf8(line).expect("a head line").replace(
        "\"inputs\":\"fp-fixture\"",
        &format!("\"inputs\":\"{stamp}\""),
    );
    let mut packer = Command::new("gzip")
        .args(["-c", "-n"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .expect("gzip runs");
    packer
        .stdin
        .take()
        .expect("a stdin")
        .write_all(line.as_bytes())
        .expect("the line is written");
    let packed = packer.wait_with_output().expect("gzip ends").stdout;
    std::fs::remove_file(&head_file).expect("the head file");
    std::fs::write(&head_file, &packed).expect("a head file");
    let digest: String = sha2::Digest::finalize(sha2::Digest::chain_update(
        <sha2::Sha256 as sha2::Digest>::new(),
        &packed,
    ))
    .iter()
    .map(|byte| format!("{byte:02x}"))
    .collect();
    let head_path = build.join(format!("windows-{config}.tsv.gz.head"));
    let mut head = json(&std::fs::read_to_string(&head_path).expect("a head"));
    head["stamps"]["inputs"] = Value::from(stamp);
    head["stamps"]["head_file"]["size"] = Value::from(packed.len());
    head["stamps"]["head_file"]["sha256"] = Value::from(digest);
    std::fs::remove_file(&head_path).expect("the head");
    std::fs::write(&head_path, head.to_string()).expect("a head");
}

/// A take into a home whose `current` is not UTF-8 or names no snapshot directory's name is refused before anything is written, naming the file and its mend, and the home keeps every snapshot it held. Deleting `current` as the refusal says, or a `current` that names a snapshot that is gone, lets the take go ahead: it makes its snapshot current and deletes nothing, since nothing says what a lost name kept. The next take over a `current` that names a snapshot deletes every snapshot directory but those two, so the home does not grow without bound.
#[test]
fn a_take_refuses_a_current_it_cannot_read_and_deletes_nothing_without_a_current_snapshot() {
    let root = scratch("current");
    let home = root.join("home");
    let first = take(&root, &home);
    for wrong in [
        &b"00b7ac02c56c\xff\n"[..],
        b"not a name\n",
        b"../00b7ac02c56c\n",
    ] {
        std::fs::write(home.join("current"), wrong).expect("a current");
        let before = tree(&home);
        let error = refused(&run(&["snapshot-take", "-"], &take_request(&root, &home)));
        assert!(
            error.contains("current") && error.contains("or delete it"),
            "{error}"
        );
        assert_eq!(tree(&home), before);
    }
    let stray = home.join("0123456789ab");
    let plant = || {
        std::fs::create_dir_all(&stray).expect("an older snapshot");
        std::fs::write(stray.join("snapshot.json"), "{}").expect("a record");
    };
    let swap = || {
        let other = root.join("other");
        std::fs::rename(root.join("after"), &other).expect("a rename");
        std::fs::rename(root.join("before"), root.join("after")).expect("a rename");
        std::fs::rename(&other, root.join("before")).expect("a rename");
    };
    let named = || std::fs::read_to_string(home.join("current")).expect("current");
    let name = |path: &Path| format!("{}\n", path.file_name().expect("a name").to_string_lossy());
    plant();
    std::fs::remove_file(home.join("current")).expect("current, deleted as the refusal says");
    swap();
    let second = take(&root, &home);
    assert_ne!(first, second);
    assert!(first.is_dir() && stray.is_dir() && second.is_dir());
    assert_eq!(named(), name(&second));
    swap();
    assert_eq!(take(&root, &home), first);
    assert!(first.is_dir() && second.is_dir() && !stray.exists());
    assert_eq!(named(), name(&first));
    plant();
    std::fs::write(home.join("current"), "fedcba987654\n").expect("a current");
    swap();
    assert_eq!(take(&root, &home), second);
    assert!(first.is_dir() && stray.is_dir() && second.is_dir());
    assert_eq!(named(), name(&second));
}

/// A directory under the name the staged snapshot's digest gives that reads as another snapshot is not taken for it: the install is refused, naming the directory and what it holds, and the home and the staged snapshot are left as they were.
#[test]
fn an_install_refuses_a_directory_under_its_name_that_holds_another_snapshot() {
    let root = scratch("install-misnamed");
    let home = root.join("home");
    let first = take(&root, &home);
    let elsewhere = root.join("elsewhere");
    let other = root.join("other");
    std::fs::rename(root.join("after"), &other).expect("a rename");
    std::fs::rename(root.join("before"), root.join("after")).expect("a rename");
    std::fs::rename(&other, root.join("before")).expect("a rename");
    let second = take(&root, &elsewhere);
    let misnamed = home.join(second.file_name().expect("a name"));
    std::fs::rename(&first, &misnamed).expect("the first snapshot under the second's name");
    std::fs::write(home.join("current"), name_line(&misnamed)).expect("a current");
    let before = tree(&home);
    let staged = tree(&second);
    let error = refused(&run(
        &[
            "snapshot-install",
            second.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    let first_name = first
        .file_name()
        .expect("a name")
        .to_string_lossy()
        .into_owned();
    assert!(
        error.contains(&format!("holds the snapshot {first_name}, not "))
            && error.contains("move it aside or delete it"),
        "{error}"
    );
    assert_eq!(tree(&home), before);
    assert_eq!(tree(&second), staged);
}

fn name_line(path: &Path) -> String {
    format!("{}\n", path.file_name().expect("a name").to_string_lossy())
}

/// An install of a snapshot directory the home already holds under its own name only makes it current, keeping the one current before and deleting the rest, as `snapshot.make_current` asks; with `current` naming a snapshot that is gone it deletes nothing.
#[test]
fn an_install_of_a_held_snapshot_makes_it_current() {
    let root = scratch("install-in-place");
    let home = root.join("home");
    let first = take(&root, &home);
    let other = root.join("other");
    std::fs::rename(root.join("after"), &other).expect("a rename");
    std::fs::rename(root.join("before"), root.join("after")).expect("a rename");
    std::fs::rename(&other, root.join("before")).expect("a rename");
    let second = take(&root, &home);
    std::fs::create_dir_all(home.join("0123456789ab")).expect("an older snapshot");
    let installed = answer(&run(
        &[
            "snapshot-install",
            first.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    assert_eq!(installed["directory"].as_str(), first.to_str());
    assert_eq!(
        std::fs::read_to_string(home.join("current")).expect("current"),
        format!("{}\n", first.file_name().expect("a name").to_string_lossy())
    );
    assert!(first.is_dir() && second.is_dir() && !home.join("0123456789ab").exists());
    std::fs::create_dir_all(home.join("0123456789ab")).expect("an older snapshot");
    std::fs::write(home.join("current"), "fedcba987654\n").expect("a current");
    answer(&run(
        &[
            "snapshot-install",
            second.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    assert!(first.is_dir() && second.is_dir() && home.join("0123456789ab").is_dir());
}

/// A snapshot Python took, its tables and certificates packed by zlib, loads to the record it was written with, and installs as one the crate took.
#[test]
fn a_snapshot_python_took_loads() {
    let directory = fixtures().join("snapshot/golden/python-snapshot");
    let loaded = answer(&run(
        &["snapshot-load", directory.to_str().expect("a path")],
        "",
    ));
    let taken = json(
        &std::fs::read_to_string(directory.join("snapshot.json"))
            .expect("the record it was taken with"),
    );
    assert_eq!(taken["format"], "ams-review-snapshot/6");
    assert_eq!(loaded["record"], taken);
    let root = scratch("python-install");
    let staged = root.join("staged");
    copy_tree(&directory, &staged);
    let home = root.join("home");
    let installed = answer(&run(
        &[
            "snapshot-install",
            staged.to_str().expect("a path"),
            home.to_str().expect("a path"),
        ],
        "",
    ));
    assert_eq!(installed["record"], taken);
    assert!(!staged.exists());
    let accepted = installed["directory"].as_str().expect("a directory");
    let swept = answer(&run(
        &["accept-sweep", "-", "--threads=1"],
        &sweep_request(&root, &home, true, Some(spec())),
    ));
    let mut expected = json(&golden("accept-sweep.json"));
    expected["key"]["snapshot"] = taken["digest"].clone();
    assert_eq!(untimed(swept["record"].clone()), expected);
    assert!(Path::new(accepted).join("windows").is_dir());
}

/// Copies the tree at `source` into `target`.
fn copy_tree(source: &Path, target: &Path) {
    std::fs::create_dir_all(target).expect("a directory");
    for entry in std::fs::read_dir(source).expect("a directory") {
        let entry = entry.expect("an entry");
        let path = entry.path();
        if path.is_dir() {
            copy_tree(&path, &target.join(entry.file_name()));
        } else {
            std::fs::copy(&path, target.join(entry.file_name())).expect("a copy");
        }
    }
}

/// A load answers the record of a snapshot that reads, and refuses one whose file is not the one its record names, exiting 1 with one line.
#[test]
fn a_load_answers_the_record_and_refuses_a_changed_file() {
    let root = scratch("load");
    let directory = take(&root, &root.join("home"));
    let loaded = answer(&run(
        &["snapshot-load", directory.to_str().expect("a path")],
        "",
    ));
    assert_eq!(
        loaded,
        serde_json::json!({
            "format": "ams-snapshot-load/1",
            "record": json(&std::fs::read_to_string(directory.join("snapshot.json")).expect("a record")),
        })
    );
    std::fs::remove_file(directory.join("kern.tsv.gz")).expect("the kern table");
    std::fs::write(directory.join("kern.tsv.gz"), b"not gzip").expect("a file");
    let error = refused(&run(
        &["snapshot-load", directory.to_str().expect("a path")],
        "",
    ));
    assert!(
        error.contains("kern.tsv.gz is not the file snapshot.json records"),
        "{error}"
    );
    assert_eq!(run(&["snapshot-load"], "").status.code(), Some(2));
    assert_eq!(run(&["snapshot-load", "a", "b"], "").status.code(), Some(2));
}

fn sweep_request(root: &Path, home: &Path, run: bool, spec: Option<String>) -> String {
    serde_json::json!({
        "format": "ams-accept-sweep-request/1",
        "home": home,
        "tables": root.join("after"),
        "record": root.join("var/review/accept-sweep.json"),
        "run": run,
        "context": 0,
        "spec": spec,
    })
    .to_string()
}

/// A record with its times and peaks set to zero, as the golden record holds them, and the time it ran at set to the golden record's.
fn untimed(mut record: Value) -> Value {
    for field in [
        "diff_seconds",
        "seconds",
        "peak_diff_bytes",
        "peak_scan_bytes",
    ] {
        record["cost"][field] = Value::from(0);
    }
    record["ran_at"] = Value::from("2026-12-13T00:00:00Z");
    record
}

/// The sweep writes the golden record but for its time and its peaks, says what it does on stderr, answers it; answers it again without sweeping; and answers none when it may not sweep and no record answers.
#[test]
fn the_accept_sweep_writes_the_golden_record() {
    let root = scratch("accept-sweep");
    let home = root.join("home");
    take(&root, &home);
    let record_path = root.join("var/review/accept-sweep.json");
    let idle = answer(&run(
        &["accept-sweep", "-"],
        &sweep_request(&root, &home, false, Some(spec())),
    ));
    assert_eq!(
        idle,
        serde_json::json!({"format": "ams-accept-sweep/1", "state": "answered", "swept": false, "record": null})
    );
    assert!(!record_path.exists());
    let output = run(
        &["accept-sweep", "-", "--threads=1"],
        &sweep_request(&root, &home, true, Some(spec())),
    );
    let swept = answer(&output);
    let said = String::from_utf8(output.stderr).expect("UTF-8");
    assert!(
        said.lines().all(|line| line.starts_with("accept sweep: ")),
        "{said}"
    );
    assert!(said.contains("no text shows settlement qsTea: qsTea.full -> qsTea.half under ss07"));
    assert_eq!(swept["state"], "answered");
    assert_eq!(swept["swept"], true);
    let expected = json(&golden("accept-sweep.json"));
    assert_eq!(untimed(swept["record"].clone()), expected);
    let written = std::fs::read_to_string(&record_path).expect("a record");
    assert_eq!(json(&written), swept["record"]);
    assert_eq!(
        written.lines().count(),
        golden("accept-sweep.json").lines().count()
    );
    let again = answer(&run(
        &["accept-sweep", "-", "--threads=1"],
        &sweep_request(&root, &home, true, Some(spec())),
    ));
    assert_eq!(again["swept"], false);
    assert_eq!(again["record"], swept["record"]);
}

/// With no spec the sweep answers `unspelled` once a settlement row changed, writing nothing; with no current snapshot it answers none.
#[test]
fn the_accept_sweep_asks_for_the_spec_and_answers_none_without_a_snapshot() {
    let root = scratch("unspelled");
    let home = root.join("home");
    take(&root, &home);
    let unspelled = answer(&run(
        &["accept-sweep", "-"],
        &sweep_request(&root, &home, true, None),
    ));
    assert_eq!(
        unspelled,
        serde_json::json!({"format": "ams-accept-sweep/1", "state": "unspelled"})
    );
    assert!(!root.join("var").exists());
    let empty = root.join("empty");
    std::fs::create_dir(&empty).expect("a home");
    let output = run(
        &["accept-sweep", "-"],
        &sweep_request(&root, &empty, true, None),
    );
    assert_eq!(answer(&output)["record"], Value::Null);
    assert!(
        String::from_utf8(output.stderr)
            .expect("UTF-8")
            .contains("no snapshot is current under")
    );
    for wrong in [
        &["accept-sweep"][..],
        &["accept-sweep", "-", "--threads=0"],
        &["accept-sweep", "-", "--other"],
    ] {
        assert_eq!(run(wrong, "").status.code(), Some(2), "{wrong:?}");
    }
    assert!(refused(&run(&["accept-sweep", "-"], "{}")).contains("the request"));
}

/// A take whose lifeline, a FIFO here, closes while the take waits for its request exits 3 and writes nothing.
#[test]
fn a_take_whose_caller_is_gone_exits_and_writes_nothing() {
    let root = scratch("lifeline");
    let fifo = root.join("lifeline");
    assert!(
        Command::new("mkfifo")
            .arg(&fifo)
            .status()
            .expect("mkfifo runs")
            .success()
    );
    let mut child = Command::new(SWEEP)
        .args([
            "snapshot-take",
            "-",
            &format!("--lifeline={}", fifo.display()),
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    let writer = std::fs::OpenOptions::new()
        .write(true)
        .open(&fifo)
        .expect("the lifeline opens");
    let held_open = child.stdin.take();
    drop(writer);
    let status = child.wait().expect("the binary ends");
    assert_eq!(status.code(), Some(3));
    drop(held_open);
    assert!(!root.join("home").exists());
}

/// A take whose lifeline closes once it has staged a configuration, held there by a head file that is a FIFO no one writes, deletes its staging directory and exits 3, leaving the home with nothing but what it held.
#[test]
fn a_take_whose_caller_goes_mid_take_deletes_its_staging() {
    let root = scratch("lifeline-staged");
    let home = root.join("home");
    let fifo = root.join("lifeline");
    let held_head = root.join("before/windows-ss03.head.json.gz");
    std::fs::remove_file(&held_head).expect("the head file");
    for path in [&fifo, &held_head] {
        assert!(
            Command::new("mkfifo")
                .arg(path)
                .status()
                .expect("mkfifo runs")
                .success()
        );
    }
    let mut child = Command::new(SWEEP)
        .args([
            "snapshot-take",
            "-",
            &format!("--lifeline={}", fifo.display()),
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    let writer = std::fs::OpenOptions::new()
        .write(true)
        .open(&fifo)
        .expect("the lifeline opens");
    let mut stdin = child.stdin.take().expect("a stdin");
    stdin
        .write_all(take_request(&root, &home).as_bytes())
        .expect("the request is written");
    drop(stdin);
    let staged = || {
        std::fs::read_dir(&home).ok().and_then(|entries| {
            entries
                .filter_map(Result::ok)
                .find(|entry| {
                    entry.file_name().to_string_lossy().starts_with(".taking-")
                        && entry.path().is_dir()
                })
                .map(|entry| entry.path())
        })
    };
    let started = std::time::Instant::now();
    let staging = loop {
        if let Some(staging) =
            staged().filter(|staging| staging.join("certificates-default.ndjson.gz").exists())
        {
            break staging;
        }
        assert!(started.elapsed().as_secs() < 30, "the take staged nothing");
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    drop(writer);
    let status = child.wait().expect("the binary ends");
    assert_eq!(status.code(), Some(3));
    assert!(!staging.exists());
    assert_eq!(tree(&home), Vec::<String>::new());
}

/// An install whose lifeline, a FIFO here, closes while it reads the staged snapshot's record, itself a FIFO no one writes, exits 3 and leaves the home and the staged snapshot as they were; a usage mistake exits 2.
#[test]
fn an_install_whose_caller_is_gone_leaves_the_home_as_it_was() {
    let root = scratch("install-lifeline");
    let home = root.join("home");
    take(&root, &home);
    let before = tree(&home);
    let staged = root.join("staged");
    std::fs::create_dir(&staged).expect("a staged directory");
    let fifo = root.join("lifeline");
    for path in [&fifo, &staged.join("snapshot.json")] {
        assert!(
            Command::new("mkfifo")
                .arg(path)
                .status()
                .expect("mkfifo runs")
                .success()
        );
    }
    let child = Command::new(SWEEP)
        .args([
            "snapshot-install",
            staged.to_str().expect("a path"),
            home.to_str().expect("a path"),
            &format!("--lifeline={}", fifo.display()),
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    let writer = std::fs::OpenOptions::new()
        .write(true)
        .open(&fifo)
        .expect("the lifeline opens");
    std::thread::sleep(std::time::Duration::from_millis(200));
    drop(writer);
    let output = child.wait_with_output().expect("the binary ends");
    assert_eq!(output.status.code(), Some(3));
    assert!(
        String::from_utf8_lossy(&output.stderr).contains("snapshot-install: the lifeline closed")
    );
    assert_eq!(tree(&home), before);
    assert_eq!(tree(&staged), ["snapshot.json"]);
    for wrong in [
        &["snapshot-install", "a"][..],
        &["snapshot-install", "a", "b", "c"],
        &["snapshot-install", "a", "b", "--lifeline="],
        &["snapshot-install", "a", "b", "--lifeline=x", "--lifeline=y"],
        &["snapshot-install", "a", "b", "--threads=2"],
    ] {
        assert_eq!(run(wrong, "").status.code(), Some(2), "{wrong:?}");
    }
}

/// A take held mid-way, its `ss03` head file a FIFO no one writes, its lifeline a FIFO the test holds open: the take's process, running, the lifeline's write end, and its staging directory in the home, which is not `other`.
fn held_take(
    root: &Path,
    home: &Path,
    name: &str,
    other: Option<&Path>,
) -> (std::process::Child, std::fs::File, PathBuf) {
    let fifo = root.join(format!("{name}-lifeline"));
    let held_head = root.join("before/windows-ss03.head.json.gz");
    if held_head.is_file() {
        std::fs::remove_file(&held_head).expect("the head file");
        assert!(
            Command::new("mkfifo")
                .arg(&held_head)
                .status()
                .expect("mkfifo runs")
                .success()
        );
    }
    assert!(
        Command::new("mkfifo")
            .arg(&fifo)
            .status()
            .expect("mkfifo runs")
            .success()
    );
    let mut command = Command::new(SWEEP);
    command.args([
        "snapshot-take",
        "-",
        &format!("--lifeline={}", fifo.display()),
    ]);
    // SAFETY: the closure runs in the forked child before `exec` and makes async-signal-safe calls alone, `signal` with `SIG_DFL`, which installs no handler.
    unsafe {
        command.pre_exec(|| {
            for stop in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
                libc::signal(stop, libc::SIG_DFL);
            }
            Ok(())
        });
    }
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    let writer = std::fs::OpenOptions::new()
        .write(true)
        .open(&fifo)
        .expect("the lifeline opens");
    let mut stdin = child.stdin.take().expect("a stdin");
    stdin
        .write_all(take_request(root, home).as_bytes())
        .expect("the request is written");
    drop(stdin);
    let started = std::time::Instant::now();
    let staging = loop {
        let staged = std::fs::read_dir(home).ok().and_then(|entries| {
            entries
                .filter_map(Result::ok)
                .map(|entry| entry.path())
                .find(|path| {
                    path.file_name().is_some_and(|name| {
                        let name = name.to_string_lossy();
                        name.starts_with(".taking-") && !name.ends_with(".lock")
                    }) && Some(path.as_path()) != other
                        && path.join("certificates-default.ndjson.gz").exists()
                })
        });
        if let Some(staging) = staged {
            break staging;
        }
        assert!(started.elapsed().as_secs() < 30, "the take staged nothing");
        std::thread::sleep(std::time::Duration::from_millis(20));
    };
    (child, writer, staging)
}

fn lock_of(staging: &Path) -> PathBuf {
    PathBuf::from(format!("{}.lock", staging.display()))
}

/// With a lifeline, SIGINT, SIGTERM and SIGHUP stop a take as its lifeline closing does: it deletes its staging directory and lock file and exits 3, never dying mid-staging by a signal's default disposition.
#[test]
fn a_stop_signal_stops_a_take_as_its_lifeline_closing_does() {
    for signal in ["INT", "TERM", "HUP"] {
        let root = scratch(&format!("stop-{signal}"));
        let home = root.join("home");
        let (mut child, writer, staging) = held_take(&root, &home, "take", None);
        assert!(lock_of(&staging).is_file());
        assert!(
            Command::new("kill")
                .args([&format!("-{signal}"), &child.id().to_string()])
                .status()
                .expect("kill runs")
                .success()
        );
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
        while child.try_wait().expect("a wait").is_none() {
            if std::time::Instant::now() > deadline {
                let _ = child.kill();
                let _ = child.wait();
                panic!("SIG{signal} did not stop the take");
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        let output = child.wait_with_output().expect("the binary ends");
        drop(writer);
        assert_eq!(output.status.code(), Some(3), "{signal}");
        assert!(
            String::from_utf8_lossy(&output.stderr).contains(&format!(
                "snapshot-take: SIG{signal} arrived; stopping with the home as it was"
            )),
            "{signal}"
        );
        assert_eq!(tree(&home), Vec::<String>::new(), "{signal}");
    }
}

/// A take killed outright, SIGKILL being the one signal it cannot handle, leaves its staging directory and its lock file; the next take into the home removes both. A take still running holds its lock file, so a take beside it leaves its staging directory alone, and the running take, stopped, removes its own.
#[test]
fn a_take_removes_what_a_killed_take_left_and_nothing_a_live_take_holds() {
    let root = scratch("stale-staging");
    let home = root.join("home");
    let (mut killed, writer, staging) = held_take(&root, &home, "killed", None);
    killed.kill().expect("a SIGKILL");
    killed.wait().expect("the binary ends");
    drop(writer);
    assert!(staging.is_dir() && lock_of(&staging).is_file());
    for entry in std::fs::read_dir(fixtures().join("snapshot/before")).expect("the fixture") {
        let entry = entry.expect("an entry");
        let target = root.join("before").join(entry.file_name());
        if target.exists()
            && std::fs::metadata(&target)
                .expect("metadata")
                .file_type()
                .is_file()
        {
            continue;
        }
        let _ = std::fs::remove_file(&target);
        std::fs::copy(entry.path(), &target).expect("a copy");
    }
    let (live, live_writer, live_staging) = held_take(&root, &home, "live", Some(&staging));
    assert!(
        !staging.exists() && !lock_of(&staging).exists(),
        "the held take removed the killed one's leftovers"
    );
    // The take beside the held one reads a copy of the build, so the head file the held take waits on stays a FIFO whether or not that take has opened it yet.
    let beside = scratch("stale-staging-beside");
    let taken = take(&beside, &home);
    assert!(taken.is_dir() && live_staging.is_dir() && lock_of(&live_staging).is_file());
    drop(live_writer);
    let output = live.wait_with_output().expect("the binary ends");
    assert_eq!(output.status.code(), Some(3));
    assert!(!live_staging.exists() && !lock_of(&live_staging).exists());
    assert!(
        tree(&home).iter().all(|name| !name.starts_with(".taking-")),
        "{:?}",
        tree(&home)
    );
}

/// A staging directory whose lock file is there and does not open is no sign of a dead take: the next take leaves it, says so on stderr, and goes ahead.
#[test]
fn a_take_leaves_staging_whose_lock_file_does_not_open() {
    use std::os::unix::fs::PermissionsExt as _;
    let root = scratch("unopenable-lock");
    let home = root.join("home");
    let staging = home.join(".taking-deadbeef");
    std::fs::create_dir_all(&staging).expect("a staging directory");
    let lock = lock_of(&staging);
    std::fs::write(&lock, "").expect("a lock file");
    std::fs::set_permissions(&lock, std::fs::Permissions::from_mode(0o000)).expect("a mode");
    if std::fs::OpenOptions::new().write(true).open(&lock).is_ok() {
        std::fs::set_permissions(&lock, std::fs::Permissions::from_mode(0o644)).expect("a mode");
        eprintln!("this process opens a file of mode 000, so the case cannot be set up here");
        return;
    }
    let output = run(&["snapshot-take", "-"], &take_request(&root, &home));
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    std::fs::set_permissions(&lock, std::fs::Permissions::from_mode(0o644)).expect("a mode");
    answer(&output);
    assert!(staging.is_dir() && lock.is_file());
    assert!(
        stderr.contains(".taking-deadbeef.lock")
            && stderr.contains("is left as a take's that may be running"),
        "{stderr}"
    );
}
