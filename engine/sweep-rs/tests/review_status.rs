//! Tests of the readiness check through its command line, `ams-sweep review-status -`, each row over a scratch checkout: a table-diff corpus's manifest and its shards, the build's font, the cycle summary, the verdict store and its orphan documents, and a snapshot home whose current snapshot is the crate's fixture snapshot, which the tracked pointer names. The request gives the table-diff components the corpus records, as a recompute over unchanged sources gives them, unless a test moves one.

use std::io::Write as _;
use std::os::fd::AsRawFd as _;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

const STAMP: &str = "2026-07-17T20:24:44Z";
const OTHER_STAMP: &str = "2026-07-10T00:00:00Z";
const HUMAN: [&str; 3] = ["u-1", "u-2", "u-3"];
const AFTER_FONT: &[u8] = b"OTTO-after";
const GATES: [&str; 4] = ["js", "engine_contracts", "conform", "make_test"];
const CYCLE: &str = "make artifact-cycle";

/// The fixture snapshot every checkout's home makes current.
fn snapshot_fixture() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/snapshot/golden/python-snapshot")
}

fn snapshot_digest() -> String {
    let record: Value = serde_json::from_slice(
        &std::fs::read(snapshot_fixture().join("snapshot.json")).expect("the fixture's record"),
    )
    .expect("the record is JSON");
    record["digest"].as_str().expect("a digest").to_owned()
}

fn components() -> Value {
    json!({"snapshot": "s", "tables": "t", "font_inputs": "f", "review_code": "r", "static": "x", "accept_sweep": "a"})
}

fn verdict(unit: &str, kind: &str) -> Value {
    json!({"unit": unit, "verdict": kind, "note": "", "at": "2026-07-17T21:00:00Z"})
}

fn sha256_hex(bytes: &[u8]) -> String {
    use sha2::Digest as _;
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn write(path: &Path, data: &[u8]) {
    std::fs::create_dir_all(path.parent().expect("a parent")).expect("the parent is makeable");
    std::fs::write(path, data).expect("the file writes");
}

fn write_json(path: &Path, value: &Value) {
    write(path, serde_json::to_string(value).expect("JSON").as_bytes());
}

/// A green checkout under the crate's scratch directory: a current snapshot the pointer names, a corpus of seven units built against it (the three human units, two machine-approved units beside them, and two units of a class that takes no verdict), a green cycle summary for that corpus, and a store stamped for it holding an approve on every human unit.
struct Checkout {
    root: PathBuf,
}

impl Checkout {
    fn new(name: &str) -> Self {
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch/review-status")
            .join(name);
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).expect("the scratch directory is makeable");
        let checkout = Self { root };
        let digest = snapshot_digest();
        let home = checkout.home();
        std::fs::create_dir_all(&home).expect("the home");
        std::os::unix::fs::symlink(snapshot_fixture(), home.join(&digest[..12]))
            .expect("the snapshot is linked");
        write(
            &home.join("current"),
            format!("{}\n", &digest[..12]).as_bytes(),
        );
        checkout.write_pointer(&digest, "ams-review-snapshot/6");
        checkout.write_manifest(&checkout.manifest(7, &HUMAN));
        write(&checkout.build().join("Senior-Regular.otf"), AFTER_FONT);
        checkout.write_summary(&checkout.summary("ok", &checkout.green_gates()));
        checkout.write_store(STAMP, &HUMAN.map(|unit| verdict(unit, "approve")));
        checkout
    }

    fn review(&self) -> PathBuf {
        self.root.join("engine/out/review")
    }

    fn build(&self) -> PathBuf {
        self.root.join("engine/out/build")
    }

    fn home(&self) -> PathBuf {
        self.root.join("var/keep/review-snapshot")
    }

    fn pointer(&self) -> PathBuf {
        self.root.join("engine/review-snapshot.json")
    }

    fn store(&self) -> PathBuf {
        self.root.join("verdicts-autosave.json")
    }

    fn summary_path(&self) -> PathBuf {
        self.root.join("engine/out/cycle_summary.json")
    }

    fn write_pointer(&self, digest: &str, format: &str) {
        write_json(
            &self.pointer(),
            &json!({"format": "ams-review-snapshot-pointer/1", "snapshot_format": format, "digest": digest, "taken_at": "2026-11-26T00:00:00Z"}),
        );
    }

    /// A table-diff manifest of `units` units, `human` among them, with its classes' shards, the after font's digest and the components [`components`] gives.
    fn manifest(&self, units: i64, human: &[&str]) -> Value {
        let shown = i64::try_from(human.len()).expect("a count");
        let classes = if units == 0 {
            json!([])
        } else {
            json!([
                {"id": "joins", "shards": ["units/joins.json"], "status": null, "section": "open-questions", "no_verdict": false, "unit_count": shown + 2},
                {"id": "kerning", "shards": ["units/kerning.json"], "status": null, "section": "no-review-needed", "no_verdict": true, "unit_count": units - shown - 2},
            ])
        };
        json!({
            "format": "ams-review-manifest/2",
            "mode": "table-diff",
            "generated_at": STAMP,
            "repo_head": "abc1234",
            "classes": classes,
            "human_unit_ids": human,
            "totals": {"units": units, "rows": units, "batches": 1},
            "baseline": {"commit": null, "taken_at": "2026-11-26T00:00:00Z", "digest": snapshot_digest(), "present": true},
            "inputs_fingerprint": components(),
            "fonts": {"after": {"file": "fonts/after.otf", "sha256": sha256_hex(AFTER_FONT)}},
        })
    }

    /// Writes `manifest` and an empty shard for each shard its classes list.
    fn write_manifest(&self, manifest: &Value) {
        write_json(&self.review().join("manifest.json"), manifest);
        for class in manifest["classes"].as_array().into_iter().flatten() {
            for shard in class["shards"].as_array().into_iter().flatten() {
                write(&self.review().join(shard.as_str().expect("a shard")), b"[]");
            }
        }
    }

    fn green_gates(&self) -> Value {
        Value::Object(
            GATES
                .iter()
                .map(|gate| {
                    (
                        (*gate).to_owned(),
                        json!({"status": "passed", "green": true, "skip": null}),
                    )
                })
                .collect(),
        )
    }

    fn summary(&self, exit: &str, gates: &Value) -> Value {
        json!({
            "format": "ams-cycle-summary/1",
            "finished_at": "2026-07-17T21:30:00Z",
            "exit": exit,
            "gates": gates,
            "corpus": {"dir": "engine/out/review", "generated_at": STAMP, "inputs_fingerprint": components()},
        })
    }

    fn write_summary(&self, summary: &Value) {
        write_json(&self.summary_path(), summary);
    }

    fn write_store(&self, stamp: &str, records: &[Value]) {
        write_json(
            &self.store(),
            &json!({"format": "ams-review-verdicts/1", "manifest_generated_at": stamp, "exported_at": stamp, "verdicts": records}),
        );
    }

    /// The request a caller writes for this checkout: the components unchanged, no human unit ids, and git naming no commit.
    fn request(&self) -> Value {
        let path = |path: PathBuf| Value::String(path.to_string_lossy().into_owned());
        json!({
            "format": "ams-review-status-request/1",
            "repo_root": path(self.root.clone()),
            "review_dir": path(self.review()),
            "build_out": path(self.build()),
            "autosave": path(self.store()),
            "cycle_summary": path(self.summary_path()),
            "pointer": path(self.pointer()),
            "snapshot_home": path(self.home()),
            "human_ids": null,
            "components": components(),
            "git": {"commit": null, "digest": null},
        })
    }

    fn status(&self) -> Value {
        status_of(&self.request())
    }
}

/// Runs the binary over `request` on standard input, killing it and failing the test when it has not ended within a minute, and returns its exit code, stdout and stderr.
fn run(request: &[u8]) -> (i32, Vec<u8>, String) {
    let mut child = Command::new(SWEEP)
        .args(["review-status", "-"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    child
        .stdin
        .take()
        .expect("stdin")
        .write_all(request)
        .expect("the request is written");
    let deadline = Instant::now() + Duration::from_secs(60);
    while child.try_wait().expect("the child is waited for").is_none() {
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            panic!("review-status did not end within a minute");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let output = child.wait_with_output().expect("the output");
    (
        output.status.code().unwrap_or(-1),
        output.stdout,
        String::from_utf8_lossy(&output.stderr).into_owned(),
    )
}

/// The status the binary answers over `request`, held to the answer's form: one line, `{"format", "status"}`, exit 0 and nothing on stderr.
fn status_of(request: &Value) -> Value {
    let (code, stdout, stderr) = run(request.to_string().as_bytes());
    assert_eq!((code, stderr.as_str()), (0, ""), "review-status failed");
    assert!(stdout.ends_with(b"\n") && !stdout[..stdout.len() - 1].contains(&b'\n'));
    let answer: Value = serde_json::from_slice(&stdout).expect("the answer is JSON");
    assert_eq!(answer["format"], "ams-review-status/1");
    assert_eq!(
        answer.as_object().expect("an object").len(),
        2,
        "the answer holds the format and the status alone"
    );
    answer["status"].clone()
}

fn row<'a>(status: &'a Value, name: &str) -> &'a Value {
    &status["checks"][name]
}

/// The row's level, detail and remedy.
fn said(status: &Value, name: &str) -> (String, String, Value) {
    let found = row(status, name);
    (
        found["level"].as_str().expect("a level").to_owned(),
        found["detail"].as_str().expect("a detail").to_owned(),
        found["remedy"].clone(),
    )
}

const BLOCKING: [&str; 5] = ["corpus", "freshness", "gates", "snapshot", "verdict_store"];

/// A green checkout is ready, every blocking row passing, and the answer names the corpus, its keys and rows in their order.
#[test]
fn a_green_checkout_is_ready_and_names_its_corpus() {
    let checkout = Checkout::new("green");
    let status = checkout.status();
    assert_eq!(status["ready"], true);
    let keys: Vec<&str> = status
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(keys, ["ready", "corpus", "checks", "orphans", "conflicts"]);
    let rows: Vec<&str> = status["checks"]
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        rows,
        [
            "corpus",
            "freshness",
            "gates",
            "snapshot",
            "verdict_store",
            "blanks",
            "diff"
        ]
    );
    for name in BLOCKING {
        assert_eq!(row(&status, name)["level"], "ok", "{name}");
        assert_eq!(row(&status, name)["remedy"], Value::Null, "{name}");
    }
    assert_eq!(
        status["corpus"],
        json!({"dir": checkout.review().to_string_lossy(), "generated_at": STAMP, "repo_head": "abc1234", "mode": "table-diff"})
    );
    assert!(said(&status, "snapshot").1.starts_with(&format!(
        "The current snapshot is the accepted one the pointer names, {}, taken at 2026-12-13T00:00:00Z.",
        &snapshot_digest()[..12]
    )));
    assert_eq!(
        said(&status, "gates").1,
        "The last artifact cycle finished green at 2026-07-17T21:30:00Z."
    );
}

/// A corpus with no manifest that reads fails the corpus row, never stops the check, and gets no freshness or diff row.
#[test]
fn a_missing_manifest_fails_the_corpus_row_and_leaves_out_freshness_and_diff() {
    let checkout = Checkout::new("no-manifest");
    std::fs::remove_file(checkout.review().join("manifest.json")).unwrap();
    let status = checkout.status();
    assert_eq!(status["ready"], false);
    assert_eq!(
        said(&status, "corpus"),
        (
            "fail".into(),
            "The review corpus has no readable manifest.json.".into(),
            json!(CYCLE)
        )
    );
    assert!(row(&status, "freshness").is_null() && row(&status, "diff").is_null());
    assert_eq!(row(&status, "blanks")["count"], Value::Null);
    assert_eq!(
        status["corpus"],
        json!({"dir": checkout.review().to_string_lossy(), "generated_at": null, "repo_head": null, "mode": null})
    );
}

/// A manifest that records no fingerprint, and components the caller could not compute, fail the freshness row with every component unknown.
#[test]
fn freshness_that_cannot_be_compared_fails_with_every_component_unknown() {
    let unknown = json!({"snapshot": "unknown", "tables": "unknown", "font_inputs": "unknown", "review_code": "unknown", "static": "unknown", "accept_sweep": "unknown"});
    let checkout = Checkout::new("no-fingerprint");
    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest
        .as_object_mut()
        .unwrap()
        .remove("inputs_fingerprint");
    checkout.write_manifest(&manifest);
    let status = checkout.status();
    assert_eq!(
        said(&status, "freshness"),
        (
            "fail".into(),
            "The corpus manifest records no input fingerprint, so its freshness cannot be verified."
                .into(),
            json!(CYCLE)
        )
    );
    assert_eq!(row(&status, "freshness")["components"], unknown);

    let checkout = Checkout::new("no-components");
    let mut request = checkout.request();
    request["components"] = Value::Null;
    let status = status_of(&request);
    assert_eq!(
        said(&status, "freshness").1,
        "The current build inputs could not be recomputed, so the corpus freshness is unknown."
    );
    assert_eq!(row(&status, "freshness")["components"], unknown);
    assert_eq!(status["ready"], false);
}

/// Holds the exclusive `flock` on `path` with `pid` written in it, as a cycle pass holds its pass lock, until [`release_pass_lock`].
fn hold_pass_lock(path: &Path, pid: &str) -> std::fs::File {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    let file = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(true)
        .open(path)
        .expect("the lock file opens");
    #[allow(unsafe_code)]
    // SAFETY: `flock` reads only the descriptor, which `file` keeps open for the call.
    let locked = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
    assert_eq!(locked, 0, "the lock is free");
    std::os::unix::fs::FileExt::write_all_at(&file, format!("{pid}\n").as_bytes(), 0)
        .expect("the pid is written");
    file
}

/// Lets go of the lock [`hold_pass_lock`] took. Closing the file is not enough: the lock lives until every copy of the descriptor is closed, and a process that another test's thread is starting holds a copy until it runs its program.
fn release_pass_lock(held: std::fs::File) {
    #[allow(unsafe_code)]
    // SAFETY: `flock` reads only the descriptor, which `held` keeps open for the call.
    let released = unsafe { libc::flock(held.as_raw_fd(), libc::LOCK_UN) };
    assert_eq!(released, 0, "the lock is let go");
}

/// A component that moved fails the freshness row, naming it, with the cycle as the remedy, and while a pass holds the pass lock the remedy is to wait for it.
#[test]
fn a_moved_component_fails_freshness_and_a_running_pass_names_waiting_for_it() {
    let checkout = Checkout::new("moved");
    let mut request = checkout.request();
    request["components"]["font_inputs"] = json!("kern edit");
    let status = status_of(&request);
    let (level, detail, remedy) = said(&status, "freshness");
    assert_eq!(
        (level.as_str(), detail.as_str(), remedy),
        (
            "fail",
            "The build inputs changed since the corpus was generated: font_inputs.",
            json!(CYCLE)
        )
    );
    assert_eq!(
        row(&status, "freshness")["components"]["font_inputs"],
        "stale"
    );
    let held = hold_pass_lock(&checkout.root.join("var/cycle/pass.lock"), "4242");
    let status = status_of(&request);
    release_pass_lock(held);
    let waiting = json!("wait for the running pass (pid 4242) to finish");
    assert_eq!(row(&status, "freshness")["remedy"], waiting);
    checkout.write_store(OTHER_STAMP, &[]);
    let held = hold_pass_lock(&checkout.root.join("var/cycle/pass.lock"), "4242");
    let status = checkout.status();
    release_pass_lock(held);
    assert_eq!(row(&status, "verdict_store")["remedy"], waiting);
}

/// A corpus built with no snapshot is fresh while the sources give none either; only a stale `static` warns, leaving the corpus ready; an accept-sweep record that moved says which way.
#[test]
fn each_component_reads_fresh_stale_or_unknown() {
    let checkout = Checkout::new("components");
    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest["inputs_fingerprint"]["snapshot"] = Value::Null;
    checkout.write_manifest(&manifest);
    let mut summary = checkout.summary("ok", &checkout.green_gates());
    summary["corpus"]["inputs_fingerprint"]["snapshot"] = Value::Null;
    checkout.write_summary(&summary);
    let mut request = checkout.request();
    request["components"]["snapshot"] = Value::Null;
    let status = status_of(&request);
    assert_eq!(row(&status, "freshness")["level"], "ok");
    assert_eq!(row(&status, "freshness")["components"]["snapshot"], "fresh");

    let checkout = Checkout::new("static");
    let mut request = checkout.request();
    request["components"]["static"] = json!("new");
    let status = status_of(&request);
    assert_eq!(
        said(&status, "freshness"),
        (
            "warn".into(),
            "Only the review UI assets changed since the corpus was generated; the units are unchanged, and the cycle refreshes the served copy in place.".into(),
            json!(CYCLE)
        )
    );
    assert_eq!(status["ready"], true);

    let checkout = Checkout::new("font-inputs-unknown");
    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest["inputs_fingerprint"]["font_inputs"] = Value::Null;
    checkout.write_manifest(&manifest);
    let status = checkout.status();
    assert_eq!(
        said(&status, "freshness").1,
        "These components cannot be verified until the next build records them: font_inputs."
    );
    assert_eq!(
        row(&status, "freshness")["components"]["font_inputs"],
        "unknown"
    );

    let checkout = Checkout::new("accept-sweep");
    let mut request = checkout.request();
    request["components"]["accept_sweep"] = json!(sha256_hex(b"ams-review-accept-sweep: no finds"));
    assert!(said(&status_of(&request), "freshness").1.ends_with(
        "accept_sweep. The corpus was built with an accept-sweep record that no longer applies."
    ));
    request["components"]["accept_sweep"] = json!("e");
    assert!(said(&status_of(&request), "freshness").1.ends_with(
        "accept_sweep. The accept's sweep found changes this corpus does not show, which a corpus build adds."
    ));
}

/// The components do not hash the built font, so the freshness row compares the manifest's after font with the one on disk: a font that moved on, or a manifest that records none, fails it with every component fresh.
#[test]
fn freshness_fails_unless_the_after_font_is_the_built_font_on_disk() {
    for case in ["moved", "omitted"] {
        let checkout = Checkout::new(&format!("after-font-{case}"));
        if case == "moved" {
            write(&checkout.build().join("Senior-Regular.otf"), b"OTTO-newer");
        } else {
            let mut manifest = checkout.manifest(7, &HUMAN);
            manifest.as_object_mut().unwrap().remove("fonts");
            checkout.write_manifest(&manifest);
        }
        let status = checkout.status();
        let (level, detail, _) = said(&status, "freshness");
        assert_eq!(level, "fail", "{case}");
        assert!(
            detail.contains("engine/out/build/Senior-Regular.otf"),
            "{case}"
        );
        let states: Vec<&Value> = row(&status, "freshness")["components"]
            .as_object()
            .unwrap()
            .values()
            .collect();
        assert!(states.iter().all(|state| *state == "fresh"), "{case}");
        assert_eq!(status["ready"], false, "{case}");
    }
}

/// A manifest that lists a shard not on disk is not one a finished build left, so the freshness row fails naming the shard.
#[test]
fn freshness_fails_naming_a_shard_the_manifest_lists_that_is_missing() {
    let checkout = Checkout::new("missing-shard");
    std::fs::remove_file(checkout.review().join("units/joins.json")).unwrap();
    let status = checkout.status();
    assert_eq!(
        said(&status, "freshness").1,
        "These shards the manifest lists are missing: units/joins.json. The build writes the manifest after its shards, so this corpus is not the one a build left."
    );
    assert_eq!(status["ready"], false);
}

/// The gates row fails without a summary, and with one for another corpus by stamp or by fingerprint.
#[test]
fn the_gates_row_fails_without_a_summary_for_the_served_corpus() {
    let checkout = Checkout::new("no-summary");
    std::fs::remove_file(checkout.summary_path()).unwrap();
    assert_eq!(
        said(&checkout.status(), "gates"),
        (
            "fail".into(),
            "There is no recorded artifact cycle for this corpus.".into(),
            json!(CYCLE)
        )
    );
    let mut summary = checkout.summary("ok", &checkout.green_gates());
    summary["corpus"]["generated_at"] = json!(OTHER_STAMP);
    checkout.write_summary(&summary);
    let other = "The recorded cycle is for a different corpus than the one being served.";
    assert_eq!(said(&checkout.status(), "gates").1, other);
    let mut summary = checkout.summary("ok", &checkout.green_gates());
    summary["corpus"]["inputs_fingerprint"]["tables"] = json!("X");
    checkout.write_summary(&summary);
    assert_eq!(said(&checkout.status(), "gates").1, other);
}

/// A pass whose gates did not run leaves them unverified, which blocks as a forced skip does.
#[test]
fn gates_that_did_not_run_leave_the_row_unverified() {
    let checkout = Checkout::new("not-run");
    let gates = Value::Object(
        GATES
            .iter()
            .map(|gate| {
                (
                    (*gate).to_owned(),
                    json!({"status": "not run", "green": false, "skip": null}),
                )
            })
            .collect(),
    );
    checkout.write_summary(&checkout.summary("ok", &gates));
    let status = checkout.status();
    assert_eq!(
        said(&status, "gates"),
        (
            "fail".into(),
            "The last artifact cycle left gates unverified: conform, engine_contracts, js, make_test.".into(),
            json!(CYCLE)
        )
    );
    assert_eq!(status["ready"], false);
}

/// The snapshot row fails, naming the mend, unless the snapshot current under the home is the one the pointer names: a missing, gone or other snapshot is remade, a missing pointer or one of another format retaken, and a `current` that names nothing pointed at a snapshot or deleted.
#[test]
fn the_snapshot_row_fails_unless_the_current_snapshot_is_the_one_the_pointer_names() {
    let remake = json!("make review-snapshot-remake");
    let retake = json!("make review-accept ARGS='--apply --retake'");
    let digest = snapshot_digest();
    for case in [
        "no-current",
        "dangling",
        "garbage",
        "another",
        "no-pointer",
        "other-format",
    ] {
        let checkout = Checkout::new(&format!("snapshot-{case}"));
        let current = checkout.home().join("current");
        match case {
            "no-current" => std::fs::remove_file(&current).unwrap(),
            "dangling" => write(&current, b"0123456789ab\n"),
            "garbage" => write(&current, b"not a name\n"),
            "another" => checkout.write_pointer(&"0".repeat(64), "ams-review-snapshot/6"),
            "no-pointer" => std::fs::remove_file(checkout.pointer()).unwrap(),
            _ => checkout.write_pointer(&digest, "ams-review-snapshot/1"),
        }
        let status = checkout.status();
        let (level, detail, remedy) = said(&status, "snapshot");
        assert_eq!(level, "fail", "{case}");
        assert_eq!(status["ready"], false, "{case}");
        let expected = match case {
            "no-current" => (
                format!(
                    "No snapshot is current on this machine; the pointer names {}.",
                    &digest[..12]
                ),
                remake.clone(),
            ),
            "dangling" => (
                format!(
                    "The current snapshot, 0123456789ab, is gone from this machine; the pointer names {}.",
                    &digest[..12]
                ),
                remake.clone(),
            ),
            "another" => (
                format!(
                    "The current snapshot, {}, is not the accepted one the pointer names, 000000000000.",
                    &digest[..12]
                ),
                remake.clone(),
            ),
            "no-pointer" => (
                "review-snapshot.json is missing, so no snapshot is the accepted one.".to_owned(),
                retake.clone(),
            ),
            "other-format" => (
                "The pointer names an 'ams-review-snapshot/1' snapshot, and this checkout reads only ams-review-snapshot/6 and ams-review-snapshot/7.".to_owned(),
                retake.clone(),
            ),
            _ => {
                assert!(detail.contains("names no snapshot directory"), "{detail}");
                (
                    detail.clone(),
                    json!(format!(
                        "point {} at a snapshot directory or delete it",
                        current.display()
                    )),
                )
            }
        };
        assert_eq!((detail, remedy), expected, "{case}");
    }
}

/// A missing store warns with no remedy and no blank count, and the corpus stays ready.
#[test]
fn a_missing_store_warns_with_no_remedy_and_no_blank_count() {
    let checkout = Checkout::new("no-store");
    std::fs::remove_file(checkout.store()).unwrap();
    let status = checkout.status();
    assert_eq!(
        said(&status, "verdict_store"),
        (
            "warn".into(),
            "There is no autosave yet, so no in-progress verdicts are loaded.".into(),
            Value::Null
        )
    );
    assert_eq!(row(&status, "blanks")["count"], Value::Null);
    assert_eq!(status["ready"], true);
}

/// The land carries the store onto the corpus it lands, so a store stamped for another corpus waits for the next pass.
#[test]
fn a_store_stamped_for_another_corpus_points_at_the_cycle() {
    let checkout = Checkout::new("other-stamp");
    checkout.write_store(OTHER_STAMP, &HUMAN.map(|unit| verdict(unit, "approve")));
    let status = checkout.status();
    assert_eq!(
        said(&status, "verdict_store"),
        (
            "fail".into(),
            format!(
                "The autosave is stamped for a different corpus ({OTHER_STAMP}) than the one being served."
            ),
            json!(CYCLE)
        )
    );
    assert_eq!(row(&status, "blanks")["count"], Value::Null);
    assert_eq!(status["ready"], false);
}

/// A store holding a record the review server refuses fails the row, naming the record, whatever corpus it is stamped for, counts nothing and is left as it was, and the remedy names mending the record before moving the file, whose verdicts the move keeps, aside.
#[test]
fn a_store_holding_a_record_the_server_refuses_fails_naming_it_and_is_left_as_it_was() {
    for stamp in [STAMP, OTHER_STAMP] {
        for (record, place) in [
            (
                json!({"unit": "u-2", "verdict": "approve", "note": "", "at": 5}),
                "on u-2",
            ),
            (
                json!({"verdict": "approve", "at": "2026-07-17T21:00:00Z"}),
                "at index 1 of its `verdicts` list",
            ),
        ] {
            let checkout = Checkout::new("malformed");
            checkout.write_store(stamp, &[verdict("u-1", "approve"), record]);
            let before = std::fs::read(checkout.store()).unwrap();
            let status = checkout.status();
            let (level, detail, remedy) = said(&status, "verdict_store");
            assert_eq!((level.as_str(), &remedy), ("fail", &json!(MEND_MALFORMED)));
            assert!(
                detail.contains(&format!(
                    "verdicts-autosave.json holds a verdict record {place}"
                )),
                "{detail}"
            );
            assert!(detail.ends_with(REFUSED_BY_THE_SERVER), "{detail}");
            assert_eq!(row(&status, "blanks")["count"], Value::Null);
            assert_eq!(status["ready"], false);
            assert_eq!(std::fs::read(checkout.store()).unwrap(), before);
        }
    }
}

const MEND_MALFORMED: &str = "Mend the record it names, which keeps the store's other verdicts, or replace the store with a readable one; a store moved aside keeps its verdicts in the moved file, and the review server starts an empty one.";
const REFUSED_BY_THE_SERVER: &str = ", so the review server serves no verdict from it and refuses every save, and a pass refuses to land over it.";

/// A store the crate does not read fails the row, which says what the review server makes of it by how far a read of it gets, and never advises moving aside a file that holds verdicts without saying so: a head that is not a verdict store's is no store to the server, which writes over it; a key held twice or a `cleared` entry out of shape is a store the server reads and may be serving, which a save that changes a verdict rewrites; a key held twice beside a record the server refuses is that refusal; and text the crate cannot parse at all gets both remedies, each with its condition. Each store is left as it was.
#[test]
fn a_store_the_crate_does_not_read_is_worded_by_what_the_server_makes_of_it() {
    let head = format!(
        "{{\"format\": \"ams-review-verdicts/1\", \"manifest_generated_at\": \"{STAMP}\", \"exported_at\": \"x\", \"verdicts\": [\n"
    );
    let line = |unit: &str| {
        format!(
            "{{\"unit\": \"{unit}\", \"verdict\": \"approve\", \"note\": \"\", \"at\": \"2026-07-17T21:00:00Z\"}}"
        )
    };
    let no_store = "Replace the store with a readable one, or move it aside so the review server starts an empty one.";
    let out_of_shape = "Change any verdict in the review app, which rewrites the store in the writers' shape and keeps its verdicts; if that save fails, rewrite the file in that shape by hand, keeping its verdicts.";
    let unknown = "If the review app shows verdicts from it, change any verdict there, which rewrites the store in the writers' shape and keeps them, or rewrite the file in that shape by hand if that save fails; otherwise replace it with a readable store, or move it aside, which keeps any verdicts it holds in the moved file, so the review server starts an empty one.";
    let cases: Vec<(&str, String, &str, &str)> = vec![
        (
            "another-format",
            format!(
                "{{\"format\": \"ams-review-verdicts/0\", \"manifest_generated_at\": \"{STAMP}\", \"verdicts\": []}}\n"
            ),
            ", so the review server takes it for no store and writes over it at its next save, a pass refuses to land over it, and the accept refuses to empty it.",
            no_store,
        ),
        (
            "a-key-held-twice",
            format!(
                "{head}{}\n]}}\n",
                line("u-1").replace("\"note\": \"\"", "\"note\": \"x\", \"note\": \"\"")
            ),
            ". The review server reads it as a verdict store and may be serving its verdicts, but a pass refuses to land over it and the accept to empty it until it is in the shape the writers write.",
            out_of_shape,
        ),
        (
            "a-cleared-entry-out-of-shape",
            format!(
                "{head}{}\n], \"cleared\": [{{\"unit\": \"u-3\", \"at\": \"2026-07-17T20:00:00Z\", \"why\": 1}}]}}\n",
                line("u-1")
            ),
            ". The review server reads it as a verdict store and may be serving its verdicts, but a pass refuses to land over it and the accept to empty it until it is in the shape the writers write.",
            out_of_shape,
        ),
        (
            "a-key-held-twice-beside-a-refused-record",
            format!(
                "{head}{},\n{{\"unit\": \"u-2\", \"verdict\": \"approve\", \"at\": 5}}\n]}}\n",
                line("u-1").replace("\"note\": \"\"", "\"note\": \"x\", \"note\": \"\"")
            ),
            REFUSED_BY_THE_SERVER,
            MEND_MALFORMED,
        ),
        (
            "not-json",
            "{not json".to_owned(),
            ", so a pass refuses to land over it and the accept to empty it; the review server may read it as a verdict store and serve its verdicts, or take it for no store and write over it at its next save.",
            unknown,
        ),
        (
            "a-lone-surrogate",
            format!(
                "{head}{}\n]}}\n",
                line("u-1").replace("\"note\": \"\"", "\"note\": \"\\ud800\"")
            ),
            ", so a pass refuses to land over it and the accept to empty it; the review server may read it as a verdict store and serve its verdicts, or take it for no store and write over it at its next save.",
            unknown,
        ),
    ];
    for (case, text, ending, mend) in cases {
        let checkout = Checkout::new(&format!("unread-{case}"));
        write(&checkout.store(), text.as_bytes());
        let status = checkout.status();
        let (level, detail, remedy) = said(&status, "verdict_store");
        assert_eq!((level.as_str(), &remedy), ("fail", &json!(mend)), "{case}");
        assert!(detail.ends_with(ending), "{case}: {detail}");
        assert!(
            detail.starts_with("The store verdicts-autosave.json "),
            "{case}: {detail}"
        );
        if case == "a-key-held-twice-beside-a-refused-record" {
            assert!(detail.contains("holds a verdict record on u-2"), "{detail}");
        }
        assert_eq!(status["ready"], false, "{case}");
        assert_eq!(
            std::fs::read(checkout.store()).unwrap(),
            text.as_bytes(),
            "{case}"
        );
    }
}

/// The freshness row compares exactly the crate's components: a request that names one outside them or lacks one, as a fingerprint grown or shrunk on the Python side gives, fails it, naming them, with the remedy that holds the two lists together; so does a manifest that records one outside them, with the cycle that rebuilds the corpus as the remedy. A request that lacks `snapshot` beside a manifest that records none, which a comparison by name alone reads as fresh, fails too.
#[test]
fn a_component_either_side_adds_or_drops_fails_freshness_naming_it() {
    let components_remedy = json!(
        "when the process asking predates a change to fingerprint.TABLE_DIFF_COMPONENTS, start it again; otherwise hold TABLE_DIFF_COMPONENTS in engine/sweep-rs/src/review_status.rs to fingerprint.TABLE_DIFF_COMPONENTS, then make sweep-build"
    );
    let checkout = Checkout::new("seventh-component");
    let mut request = checkout.request();
    request["components"]["shaper"] = json!("the value the sources give now");
    let status = status_of(&request);
    assert_eq!(
        said(&status, "freshness"),
        (
            "fail".into(),
            "The corpus freshness cannot be checked: the current build inputs name shaper, which this check does not compare.".into(),
            components_remedy.clone()
        )
    );
    assert_eq!(status["ready"], false);

    let mut request = checkout.request();
    request["components"]
        .as_object_mut()
        .unwrap()
        .remove("tables");
    request["components"]["shaper"] = json!("s");
    assert_eq!(
        said(&status_of(&request), "freshness").1,
        "The corpus freshness cannot be checked: the current build inputs name shaper, which this check does not compare, and lack tables, which it compares."
    );

    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest["inputs_fingerprint"]["snapshot"] = Value::Null;
    checkout.write_manifest(&manifest);
    let mut request = checkout.request();
    request["components"]
        .as_object_mut()
        .unwrap()
        .remove("snapshot");
    let status = status_of(&request);
    assert_eq!(
        said(&status, "freshness").1,
        "The corpus freshness cannot be checked: the current build inputs lack snapshot, which this check compares."
    );
    assert_eq!(status["ready"], false);

    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest["inputs_fingerprint"]["shaper"] = json!("the value the corpus was built with");
    checkout.write_manifest(&manifest);
    let status = checkout.status();
    assert_eq!(
        said(&status, "freshness"),
        (
            "fail".into(),
            "The corpus manifest records components this check does not compare: shaper.".into(),
            json!(CYCLE)
        )
    );
    assert_eq!(status["ready"], false);
}

/// The store row counts the verdicts that are not skips, the blank count counts a skip as blank over the human units, the caller's or the manifest's, and each unit's latest record by `at` is the one both read.
#[test]
fn the_rows_count_each_units_latest_verdict_and_a_skip_as_blank() {
    let checkout = Checkout::new("counts");
    checkout.write_store(
        STAMP,
        &[
            verdict("u-1", "approve"),
            verdict("u-2", "skip"),
            verdict("u-9", "approve"),
        ],
    );
    let status = checkout.status();
    assert_eq!(
        said(&status, "verdict_store").1,
        "The autosave is aligned with this corpus and holds 2 effective verdicts."
    );
    assert_eq!(
        *row(&status, "blanks"),
        json!({"level": "ok", "detail": "2 blanks remaining.", "count": 2})
    );
    let mut request = checkout.request();
    request["human_ids"] = json!(["u-1", "u-2"]);
    assert_eq!(row(&status_of(&request), "blanks")["count"], 1);

    let mut later = verdict("u-1", "reject");
    later["at"] = json!("2026-07-17T22:00:00Z");
    checkout.write_store(STAMP, &[later, verdict("u-1", "skip")]);
    let status = checkout.status();
    assert_eq!(row(&status, "blanks")["count"], 2);
    assert_eq!(row(&status, "diff")["rejected"], 1);
}

/// The saves the store kept aside are counted by reason, newest first, naming the document that holds the newest relative to the repo root.
#[test]
fn the_saves_kept_aside_are_counted_by_reason() {
    let checkout = Checkout::new("kept-aside");
    let orphans = checkout.root.join("var/verdict-orphans");
    let document = |stamp: &str, records: Value| json!({"format": "ams-review-verdicts/1", "manifest_generated_at": stamp, "exported_at": stamp, "verdicts": records});
    write_json(
        &orphans.join("A.json"),
        &document(
            "A",
            json!([
                {"unit": "u-8", "verdict": "approve", "note": "", "at": "1", "reason": "orphan", "recorded_at": "2026-12-01T00:00:00Z"},
                {"unit": "u-1", "verdict": "reject", "note": "", "at": "1", "reason": "conflict", "recorded_at": "2026-12-02T00:00:00Z"},
            ]),
        ),
    );
    write_json(
        &orphans.join("B.json"),
        &document(
            "B",
            json!([
                {"unit": "u-7", "verdict": null, "note": "", "at": "1", "reason": "orphan", "recorded_at": "2026-12-03T00:00:00Z"},
                {"unit": "u-6", "verdict": "approve", "note": "", "at": "1", "reason": "orphan", "recorded_at": "2026-12-03T00:00:00Z"},
            ]),
        ),
    );
    write(&orphans.join("C.json"), b"{not json");
    let status = checkout.status();
    assert_eq!(
        status["orphans"],
        json!({"count": 3, "newest_at": "2026-12-03T00:00:00Z", "file": "var/verdict-orphans/B.json", "recent": [["2026-12-03T00:00:00Z", 2], ["2026-12-01T00:00:00Z", 1]]})
    );
    assert_eq!(
        status["conflicts"],
        json!({"count": 1, "newest_at": "2026-12-02T00:00:00Z", "file": "var/verdict-orphans/A.json", "recent": [["2026-12-02T00:00:00Z", 1]]})
    );
}

/// The diff row counts every kind of change and names what they are since; it never fails, and once every human unit holds a verdict and none is rejected it warns, naming the accept.
#[test]
fn the_diff_row_counts_each_kind_of_change_and_names_the_accept_once_every_unit_is_verdicted() {
    let checkout = Checkout::new("diff");
    checkout.write_store(
        STAMP,
        &[
            verdict("u-1", "approve"),
            verdict("u-2", "reject"),
            verdict("u-3", "skip"),
        ],
    );
    let status = checkout.status();
    assert_eq!(
        *row(&status, "diff"),
        json!({
            "level": "ok",
            "detail": "7 unaccepted changes since the snapshot taken at 2026-11-26T00:00:00Z: 3 need a verdict (1 blank, 1 rejected), 2 machine-approved, 2 need none.",
            "remedy": null, "count": 7, "human": 3, "blank": 1, "rejected": 1, "machine": 2, "none": 2,
            "since": "the snapshot taken at 2026-11-26T00:00:00Z", "unshown": 0, "unchecked": false,
        })
    );
    checkout.write_store(STAMP, &HUMAN.map(|unit| verdict(unit, "either")));
    let status = checkout.status();
    assert_eq!(
        said(&status, "diff").2,
        json!("make review-accept ARGS=--apply")
    );
    let mut manifest = checkout.manifest(7, &HUMAN);
    manifest["font_changes"] =
        json!({"glyphs": {}, "kern": {}, "unshown": ["the gasp table is gone"]});
    checkout.write_manifest(&manifest);
    let said_so = said(&checkout.status(), "diff").1;
    assert!(
        said_so.ends_with(
            " 1 difference between the fonts that no unit shows, which `make review-accept` lists."
        ),
        "{said_so}"
    );
    assert_eq!(row(&status, "diff")["level"], "warn");
    assert_eq!(status["ready"], true);

    let mut request = checkout.request();
    request["git"] = json!({"commit": "0123456789abcdef0123", "digest": snapshot_digest()});
    assert_eq!(row(&status_of(&request), "diff")["since"], "0123456789ab");
    request["git"]["digest"] = json!("f".repeat(64));
    assert_eq!(
        row(&status_of(&request), "diff")["since"],
        "the snapshot taken at 2026-11-26T00:00:00Z"
    );
}

/// A corpus that says the combinations of the stylistic sets were not checked makes the diff row warn with what mends it, whatever its changes and verdicts, and leaves the page ready: with no change at all, the accept; with a verdict still owed, the accept after it; and where the build lacks the table, the build.
#[test]
fn the_diff_row_warns_while_the_combinations_were_not_checked() {
    let accept = "make review-accept ARGS=--apply";
    let build = "uv run python -m engine.pipeline.run_build";
    for (units, humans, mends, remedy) in [
        (0, &[][..], accept, accept.to_owned()),
        (
            7,
            &HUMAN[..],
            accept,
            format!("settle every verdict, then {accept}"),
        ),
        (7, &HUMAN[..], build, build.to_owned()),
    ] {
        let checkout = Checkout::new(&format!("unchecked-{units}-{}", mends.len()));
        let mut manifest = checkout.manifest(units, humans);
        let line = format!("NOT CHECKED: a reason; mend it with `{mends}`");
        manifest["font_changes"] =
            json!({"glyphs": {}, "kern": {}, "unshown": ["the gasp table is gone", line]});
        checkout.write_manifest(&manifest);
        checkout.write_store(STAMP, &[]);
        let status = checkout.status();
        let diff = row(&status, "diff");
        assert_eq!(diff["level"], "warn");
        assert_eq!(diff["remedy"], json!(remedy));
        assert_eq!(
            (&diff["unchecked"], &diff["unshown"]),
            (&json!(true), &json!(1))
        );
        let detail = diff["detail"].as_str().expect("a detail");
        assert!(
            detail.contains(&line)
                && detail.contains(" 1 difference between the fonts that no unit shows"),
            "{detail}"
        );
        assert_eq!(status["ready"], true);
    }
}

/// A corpus with no change counts none and stays ready.
#[test]
fn a_corpus_with_no_change_counts_none() {
    let checkout = Checkout::new("no-change");
    checkout.write_manifest(&checkout.manifest(0, &[]));
    checkout.write_store(STAMP, &[]);
    let status = checkout.status();
    assert_eq!(status["ready"], true);
    assert_eq!(row(&status, "diff")["count"], 0);
    assert_eq!(row(&status, "diff")["level"], "ok");
}

/// A request of any other shape is refused with exit 1 and a line saying why, and nothing on stdout.
#[test]
fn a_request_of_another_shape_is_refused() {
    let checkout = Checkout::new("refused");
    let mut extra = checkout.request();
    extra["autosave_document"] = json!({});
    let mut format = checkout.request();
    format["format"] = json!("ams-review-status-request/0");
    let mut human = checkout.request();
    human["human_ids"] = json!([1]);
    for (request, why) in [
        (b"{not json".to_vec(), "the request is not JSON"),
        (extra.to_string().into_bytes(), "the request's fields are"),
        (
            format.to_string().into_bytes(),
            "the request is not an ams-review-status-request/1 request",
        ),
        (
            human.to_string().into_bytes(),
            "`human_ids` holds an id that is not a string",
        ),
    ] {
        let (code, stdout, stderr) = run(&request);
        assert_eq!(code, 1, "{why}");
        assert!(stdout.is_empty(), "{why}");
        assert!(
            stderr.starts_with("ams-sweep: -: ") && stderr.contains(why),
            "{stderr}"
        );
    }
}
