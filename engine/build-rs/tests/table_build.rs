//! `ams-build build-tables` through its command line ([its module docs](../src/table_build.rs) specify the requests, the run, the lines, the answers and the errors), over a stand-in for the kernel (`tests/fixtures/table-build/kernel.sh`), which writes what the test gives it and goes wrong where the test says. `engine/test_run_build_exec.py` runs the real kernel through this driver. No stand-in ends by a signal that makes macOS write a crash report.

mod support;
#[allow(dead_code)]
#[path = "support/table_build.rs"]
mod table_build;

use std::collections::BTreeMap;
use std::io::{Read as _, Write as _};
use std::path::Path;
use std::process::{Child, Command, Output, Stdio};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use serde_json::{Value, json};
use table_build::{SPEC, Stand, ignored, sha256};

const BUILD: &str = env!("CARGO_BIN_EXE_ams-build");
const CONFIGS: [&str; 2] = ["default", "ss03"];
const ONE_ROW: &str = "other\t-\t-\t-\t-\t-\tother\n";

fn stand(name: &str) -> Stand {
    Stand::new(&support::scratch("table_build", name), &CONFIGS)
}

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).expect("the binary writes UTF-8")
}

/// The command that runs `request`, written beside the stand-in, with `flags`.
fn command(stand: &Stand, request: &Value, flags: &[&str]) -> Command {
    stand.write("request.json", &request.to_string());
    let mut command = Command::new(BUILD);
    command
        .arg("build-tables")
        .args(flags)
        .arg(stand.path("request.json"))
        .env_remove("AMS_CYCLE_RUN")
        .env_remove("AMS_OUTPUT_COUNTS")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    command
}

fn run(stand: &Stand, request: &Value, flags: &[&str]) -> Output {
    command(stand, request, flags).output().expect("runs")
}

/// Runs a build that must end well, and returns its answer and its stderr.
fn built(stand: &Stand, request: &Value) -> (Value, String) {
    let output = run(stand, request, &["--timings"]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(0), "{errors}");
    let answer = text(&output.stdout);
    assert!(
        answer.ends_with('\n') && answer.lines().count() == 1,
        "{answer}"
    );
    (serde_json::from_str(&answer).expect("JSON"), errors)
}

fn settle(stand: &Stand, pending: &Value, lines: &Value) -> (Value, String) {
    let request = json!({
        "format": "ams-table-settle-request/1",
        "directory": stand.tables.to_str().expect("Unicode"),
        "lines": lines,
        "pending": pending,
    });
    let output = run(stand, &request, &["--settle"]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(0), "{errors}");
    (
        serde_json::from_slice(&output.stdout).expect("JSON"),
        errors,
    )
}

/// Builds under `stamp` and settles the record.
fn green(stand: &Stand, stamp: &str) -> Value {
    let (answer, _) = built(stand, &stand.request(stamp));
    let (settled, errors) = settle(stand, &answer["pending"], &stand.lines());
    assert_eq!(
        settled,
        json!({"format": "ams-table-settle/1", "recorded": true, "why": null}),
        "{errors}"
    );
    answer
}

/// `errors`' lines with every figure of seconds and of memory left out.
fn masked(errors: &str) -> Vec<String> {
    errors
        .lines()
        .map(|line| {
            line.split(' ')
                .filter(|token| {
                    let seconds =
                        token.ends_with('s') && token[..token.len() - 1].parse::<f64>().is_ok();
                    !seconds && !token.starts_with("rss_gb=") && !token.starts_with("footprint_gb=")
                })
                .collect::<Vec<&str>>()
                .join(" ")
        })
        .collect()
}

fn signal(child: &Child, name: &str) {
    let sent = Command::new("kill")
        .args([&format!("-{name}"), &child.id().to_string()])
        .status()
        .expect("kill runs");
    assert!(sent.success());
}

fn until(what: &str, mut met: impl FnMut() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(30);
    while !met() {
        assert!(Instant::now() < deadline, "waited 30 seconds for {what}");
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// Waits for `child` to exit, killing it past half a minute.
fn ended(mut child: Child) -> Output {
    let deadline = Instant::now() + Duration::from_secs(30);
    while child.try_wait().expect("waits").is_none() {
        if Instant::now() > deadline {
            let _ = child.kill();
            panic!("the driver did not end within 30 seconds");
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    child.wait_with_output().expect("read")
}

/// The heads, head files and parts of the last build, by name: what a build that fails before its kernel starts leaves as it was. The settlement and join tables are the kernel's to write in place.
fn heads(stand: &Stand) -> BTreeMap<String, Vec<u8>> {
    stand
        .files()
        .into_iter()
        .filter(|(name, _)| name.starts_with("windows-"))
        .collect()
}

/// What a build whose kernel started and that commits nothing leaves of the last build's: [`heads`] without the head files, so that no reader takes the tables on disk for the last build's.
fn withdrawn(stand: &Stand) -> BTreeMap<String, Vec<u8>> {
    let mut left = heads(stand);
    left.retain(|name, _| !name.ends_with(".head.json.gz"));
    left
}

/// Holds the sizes the `[t] pack_windows[…]` lines print to the files on disk, over as many of them as `packed` that name a part: the part just written, the head's last, and the head file.
fn printed_sizes_are_the_heads(stand: &Stand, lines: &[String], packed: usize) {
    let size = |line: &str, name: &str| {
        let token = line.split(' ').find_map(|token| token.strip_prefix(name));
        token.map(|size| size.parse::<u64>().expect("a count"))
    };
    let on_disk = |name: &str| {
        std::fs::metadata(stand.tables.join(name))
            .expect("there")
            .len()
    };
    let mut parts = 0;
    for config in &stand.configs {
        let label = format!("[t] pack_windows[{config}] ");
        let line = lines.iter().find(|line| line.starts_with(&label));
        let line = line.expect("a line a configuration");
        assert_eq!(
            size(line, "head_file_bytes="),
            Some(on_disk(&format!("windows-{config}.head.json.gz"))),
            "{line}"
        );
        if let Some(printed) = size(line, "packed_bytes=") {
            let head = stand.head(config);
            let segments = head["segments"].as_array().expect("a list");
            let last = segments.last().unwrap_or(&head["base"]);
            assert_eq!(
                printed,
                on_disk(last["name"].as_str().expect("a name")),
                "{line}"
            );
            parts += 1;
        }
    }
    assert_eq!(parts, packed);
}

/// A first build writes a base a configuration, an unchanged one a head alone, and one whose rows moved a segment, each prior part fed to the kernel without its header lines and each head recording what is on disk; the kernel gets the dump, its flags and its allocator's setting, and the lines, the answer and the counts say what was done.
#[test]
fn the_builds_write_a_base_then_a_head_then_a_segment() {
    let stand = stand("passes");
    // More rows than a segment holds, so no fold is due.
    let whole = "qsPea\t-\t-\t-\t-\t-\tqsPea\n".repeat(8);
    stand.serve("stamp-1", &[&whole], &[]);
    stand.write("counts", "");
    let counted = |request: &Value| {
        let output = command(&stand, request, &["--timings"])
            .env("AMS_OUTPUT_COUNTS", stand.path("counts"))
            .output()
            .expect("runs");
        assert_eq!(output.status.code(), Some(0), "{}", text(&output.stderr));
        let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
        (answer, masked(&text(&output.stderr)))
    };
    let mut request = stand.request("stamp-1");
    request["modes"] = json!(["--candidacy-prospect"]);
    request["reuse"]["lines"]["modes"] = json!("--candidacy-prospect");
    request["scratch_beside_default"] = json!(1);
    let (answer, lines) = counted(&request);
    let record = format!("structure={} code=c0de width=2 runes=7", "5".repeat(64));
    assert_eq!(
        lines[..6],
        [
            "kernel_build_tables: running the crate: no green build recorded the tables on disk",
            "[t] windows_plan segment_routes=0 base_routes=2",
            "[t] stand_in",
            &format!("[t] kernel_build_tables {record}"),
            "[progress] 1/2 configurations",
            "[progress] 2/2 configurations",
        ]
    );
    assert!(
        lines[6].starts_with(
            "[t] pack_windows[default] wrote=base reason=first rows_written=8 rows_bytes="
        ),
        "{}",
        lines[6]
    );
    assert!(lines[6].ends_with(" segments=0"));
    printed_sizes_are_the_heads(&stand, &lines, 2);
    assert_eq!(lines[7], "[progress] 1/2 packed configurations");
    assert_eq!(lines.last().expect("lines"), "[t] pack_windows_total");
    let first = &answer["configs"][0];
    assert_eq!(answer["format"], "ams-table-build/1");
    assert_eq!(answer["reused"], false);
    assert_eq!(
        (&first["route"], &first["reason"], &first["wrote"]),
        (&json!("base"), &json!("first"), &json!("base"))
    );
    assert_eq!(
        first["windows_bytes"],
        std::fs::read(stand.root.join("default.base"))
            .expect("there")
            .len()
    );
    assert_eq!(
        answer["lines"].as_array().expect("lines")[0],
        "[t] stand_in 0.0s"
    );
    assert!(answer["kernel"]["resident"].as_u64() > Some(0));
    assert!(answer["driver"]["resident"].as_u64() > Some(0));
    let read = |name: &str| std::fs::read_to_string(stand.root.join(name)).expect("there");
    assert_eq!(read("spec.seen"), SPEC);
    let arguments = read("arguments");
    let arguments: Vec<&str> = arguments.lines().collect();
    assert_eq!(arguments[0], "build-tables");
    assert_eq!(Path::new(arguments[2]), stand.tables);
    assert_eq!(
        arguments[3..7],
        [
            "--configs=default,ss03",
            "--inputs=stamp-1",
            "--threads=2",
            "--candidacy-prospect"
        ]
    );
    assert_eq!(arguments[9..], ["--scratch-beside-default=1", "--timings"]);
    if cfg!(target_os = "macos") {
        assert_eq!(read("environment"), "MallocLargeCache=0\n");
    }
    assert_eq!(
        stand.unpacked("windows-ss03.tsv.gz.0.base"),
        read("ss03.base")
    );
    assert_eq!(
        stand.unpacked("windows-ss03.head.json.gz"),
        stand.head_line("ss03", "stamp-1")
    );
    assert_eq!(
        read("counts")
            .lines()
            .filter(|line| line.starts_with("written\t"))
            .count(),
        2
    );

    // The same rows under another stamp: the head file and the head alone.
    stand.serve("stamp-2", &[&whole], &[]);
    let request = stand.request("stamp-2");
    let (answer, lines) = counted(&request);
    assert_eq!(lines[1], "[t] windows_plan segment_routes=2 base_routes=0");
    assert!(
        lines[6].starts_with("[t] pack_windows[default] wrote=head head_file_bytes="),
        "{}",
        lines[6]
    );
    assert_eq!(answer["configs"][1]["wrote"], "head");
    assert_eq!(read("previous.default"), whole);
    assert_eq!(
        stand.stamps(),
        [Some("stamp-2".to_owned()), Some("stamp-2".to_owned())]
    );

    // Rows that moved: a segment, and the next build is fed both parts.
    stand.serve("stamp-3", &[ONE_ROW], &[ONE_ROW]);
    let (answer, lines) = counted(&stand.request("stamp-3"));
    printed_sizes_are_the_heads(&stand, &lines, 2);
    assert_eq!(answer["configs"][0]["wrote"], "segment");
    assert!(
        stand
            .unpacked("windows-default.tsv.gz.0.1.delta")
            .ends_with(ONE_ROW)
    );
    assert_eq!(
        stand.head("default")["stamps"]["table_digest"],
        answer["configs"][0]["digest"]
    );
    counted(&stand.request("stamp-3"));
    assert_eq!(read("previous.default"), format!("{whole}{ONE_ROW}"));
    let previous = read("arguments")
        .lines()
        .find(|line| line.starts_with("--previous=default="))
        .expect("given")
        .to_owned();
    assert!(
        previous.contains(":8,/dev/fd/") && previous.ends_with(":1"),
        "{previous}"
    );

    // A part that does not read makes its configuration a base again, counted as rewritten whole.
    std::fs::write(stand.tables.join("windows-ss03.tsv.gz.0.base"), "torn").expect("writable");
    let (answer, _) = counted(&stand.request("stamp-3"));
    assert_eq!(answer["configs"][1]["reason"], "unusable");
    assert!(
        read("counts").ends_with('\n')
            && read("counts").contains("rewritten\twindows-ss03.tsv.gz\n")
    );
    assert!(!stand.alive());
}

/// A build with no stamp writes the settlement and join tables, reads every payload to its end, and commits no head, which leaves the last build's heads without their head files; a build with no key hands over no record, and either deletes the one that is there and the tables of a configuration there is not.
#[test]
fn a_build_with_no_stamp_commits_no_head() {
    let stand = stand("unstamped");
    green(&stand, "stamp-1");
    let before = withdrawn(&stand);
    std::fs::write(stand.tables.join("joins-ss99.tsv"), "").expect("writable");
    std::fs::write(stand.tables.join("windows-ss99.tsv.gz.3.base"), "").expect("writable");
    std::fs::write(stand.tables.join("kern.tsv"), "another's").expect("writable");
    stand.serve("unstamped", &[ONE_ROW], &[]);
    let mut request = stand.request("stamp-1");
    request["inputs"] = json!(null);
    request["reuse"] = json!(null);
    request["record"] = json!(null);
    let (answer, errors) = built(&stand, &request);
    assert_eq!(answer["pending"], json!(null));
    assert_eq!(answer["configs"][0]["wrote"], json!(null));
    assert_eq!(
        answer["configs"][0]["digest"],
        std::fs::read_to_string(stand.root.join("default.digest")).expect("there")
    );
    assert_eq!(heads(&stand), before);
    let files = stand.files();
    assert!(!files.contains_key("table-reuse.json") && !files.contains_key("joins-ss99.tsv"));
    assert!(files.contains_key("kern.tsv") && files.contains_key("joins-ss03.tsv"));
    assert!(
        errors.starts_with("[t] stand_in 0.0s\n[t] kernel_build_tables "),
        "{errors}"
    );
    let arguments = std::fs::read_to_string(stand.root.join("arguments")).expect("there");
    assert!(arguments.contains("\n--inputs=unstamped\n") && !arguments.contains("--previous="));
}

/// A build whose key and tables are the last green run's runs no kernel: it re-stamps each head file and head and changes no other byte, and hands over the same record, less what the re-stamp moved.
#[test]
fn a_build_with_nothing_moved_reuses_the_tables() {
    let stand = stand("reuse");
    let first = green(&stand, "stamp-1");
    std::fs::remove_file(stand.root.join("pid")).expect("the kernel ran");
    let before = stand.files();
    let (answer, errors) = built(&stand, &stand.request("stamp-2"));
    assert!(!stand.root.join("pid").exists(), "no kernel ran");
    assert_eq!(
        (&answer["reused"], &answer["why"], &answer["kernel"]),
        (&json!(true), &json!(null), &json!(null))
    );
    let lines = masked(&errors);
    assert_eq!(lines[0], "[t] kernel_build_tables reused=true");
    assert!(
        lines[3].starts_with("[t] pack_windows[default] wrote=head head_file_bytes="),
        "{}",
        lines[3]
    );
    for (name, bytes) in stand.files() {
        let restamped = name.ends_with(".head") || name.ends_with(".head.json.gz");
        assert_eq!(before.get(&name) == Some(&bytes), !restamped, "{name}");
    }
    assert!(
        !stand.files().contains_key("table-reuse.json"),
        "none until the run is green"
    );
    assert_eq!(
        stand.unpacked("windows-default.head.json.gz"),
        stand.head_line("default", "stamp-2")
    );
    let digests = |answer: &Value| answer["pending"]["digests"].clone();
    assert_eq!(digests(&answer), digests(&first));
    let (settled, _) = settle(&stand, &answer["pending"], &stand.lines());
    assert_eq!(settled["recorded"], true);
    let (again, _) = built(&stand, &stand.request("stamp-3"));
    assert_eq!(again["reused"], true);
}

/// Every reason the record or the tables give to run the kernel, with a miss for each line of the key; each run then ends as any other.
#[test]
fn every_miss_runs_the_kernel_and_says_why() {
    type Spoil = fn(&Stand, &mut Value);
    fn record(stand: &Stand, change: impl FnOnce(&mut Value)) {
        let path = stand.tables.join("table-reuse.json");
        let mut record =
            serde_json::from_slice(&std::fs::read(&path).expect("there")).expect("JSON");
        change(&mut record);
        std::fs::write(path, record.to_string()).expect("writable");
    }
    let cases: [(&str, Spoil); 21] = [
        ("no green build recorded the tables on disk", |stand, _| {
            std::fs::remove_file(stand.tables.join("table-reuse.json")).expect("there");
        }),
        ("table-reuse.json does not read", |stand, _| {
            std::fs::write(stand.tables.join("table-reuse.json"), "{").expect("writable");
        }),
        (
            "table-reuse.json is not an ams-table-reuse/1 record",
            |stand, _| {
                record(stand, |record| {
                    record["format"] = json!("ams-table-reuse/0")
                });
            },
        ),
        (
            "table-reuse.json does not hold a key, digests and files",
            |stand, _| {
                record(stand, |record| record["files"] = json!([]));
            },
        ),
        (
            "the key moved since the last green build: spec",
            |stand, request| {
                stand.write("spec.json", "another dump\n");
                request["reuse"]["lines"] = stand.lines();
            },
        ),
        (
            "the key moved since the last green build: binary",
            |stand, request| {
                let kernel = std::fs::read_to_string(stand.root.join("kernel.sh")).expect("there");
                stand.write("kernel.sh", &(kernel + "# built again\n"));
                request["reuse"]["lines"] = stand.lines();
            },
        ),
        (
            "the key moved since the last green build: driver, structure",
            |_, request| {
                request["reuse"]["lines"]["driver"] = json!("e".repeat(64));
                request["reuse"]["lines"]["structure"] = json!("6".repeat(64));
                request["record"]["structure"] = json!("6".repeat(64));
            },
        ),
        (
            "the key moved since the last green build: modes",
            |_, request| {
                request["reuse"]["lines"]["modes"] = json!("--deep-classes-off");
                request["modes"] = json!(["--deep-classes-off"]);
            },
        ),
        (
            "the key moved since the last green build: configs",
            |_, request| {
                request["reuse"]["lines"]["configs"] = json!("ss03");
                request["configs"] = json!(["ss03"]);
            },
        ),
        (
            "the key moved since the last green build: more",
            |stand, _| {
                record(stand, |record| record["lines"]["more"] = json!(7));
            },
        ),
        (
            "the key moved since the last green build: modes",
            |stand, _| {
                record(stand, |record| record["lines"]["modes"] = json!(null));
            },
        ),
        (
            "the key moved since the last green build: more",
            |stand, _| {
                record(stand, |record| record["lines"]["more"] = json!("x"));
            },
        ),
        (
            "table-reuse.json records the digests of other configurations",
            |stand, _| {
                record(stand, |record| {
                    record["digests"]
                        .as_object_mut()
                        .expect("an object")
                        .remove("ss03");
                });
            },
        ),
        (
            "table-reuse.json records the digests of other configurations",
            |stand, _| {
                record(stand, |record| {
                    record["digests"]["ss10"] = json!("0".repeat(64))
                });
            },
        ),
        (
            "the table files on disk are not the ones the last green build left",
            |stand, _| {
                std::fs::write(stand.tables.join("windows-ss03.tsv.gz.9.base"), "")
                    .expect("writable");
            },
        ),
        (
            "settlement-default.tsv is not the file the last green build left",
            |stand, _| {
                std::fs::write(stand.tables.join("settlement-default.tsv"), "").expect("writable");
            },
        ),
        (
            "windows-ss03.tsv.gz.0.base is not the file the last green build left",
            |stand, _| {
                std::fs::write(stand.tables.join("windows-ss03.tsv.gz.0.base"), "")
                    .expect("writable");
            },
        ),
        (
            "ss03's windows head records another table digest",
            |stand, _| {
                record(stand, |record| {
                    record["digests"]["ss03"] = json!("0".repeat(64))
                });
            },
        ),
        (
            "ss03's windows head records another windows-ss03.tsv.gz.0.base",
            |stand, _| {
                // The record and the disk agree on a part the head does not list by that digest.
                std::fs::write(stand.tables.join("windows-ss03.tsv.gz.0.base"), "torn")
                    .expect("writable");
                record(stand, |record| {
                    record["files"]["windows-ss03.tsv.gz.0.base"] = json!(sha256(b"torn"))
                });
            },
        ),
        ("a head line does not re-stamp: ", |stand, _| {
            std::fs::write(stand.tables.join("windows-ss03.head.json.gz"), "torn")
                .expect("writable");
            record(stand, |record| {
                record["files"]["windows-ss03.head.json.gz"] = json!(sha256(b"torn"))
            });
        }),
        ("--fresh-tables asks for it", |_, request| {
            request["reuse"]["force"] = json!(true);
        }),
    ];
    for (place, (why, spoil)) in cases.into_iter().enumerate() {
        let stand = stand(&format!("miss-{place}"));
        green(&stand, "stamp-1");
        stand.serve("stamp-2", &["qsPea\t-\t-\t-\t-\t-\tqsPea\n"], &[]);
        let mut request = stand.request("stamp-2");
        spoil(&stand, &mut request);
        std::fs::remove_file(stand.root.join("pid")).expect("the kernel ran");
        let (answer, errors) = built(&stand, &request);
        assert_eq!(answer["reused"], false, "{why}");
        let told = answer["why"].as_str().expect("a reason");
        assert!(
            told.starts_with(why) && (told == why || why.ends_with(": ")),
            "{why}: {told}"
        );
        assert!(
            errors.starts_with(&format!("kernel_build_tables: running the crate: {told}\n")),
            "{errors}"
        );
        assert!(stand.root.join("pid").exists(), "{why}: the kernel ran");
        if why.contains("fresh") || why.contains("does not") {
            assert_eq!(answer["pending"]["lines"], request["reuse"]["lines"]);
        }
    }
}

/// A settle writes no record over files or a key that are not the build's, says why, and ends well; a dump that moved is the next build's to find.
#[test]
fn a_settle_records_only_what_the_build_left() {
    let stand = stand("settle");
    let (answer, _) = built(&stand, &stand.request("stamp-1"));
    let pending = &answer["pending"];
    let record = stand.tables.join("table-reuse.json");
    let refused = |lines: &Value, why: &str| {
        let (settled, errors) = settle(&stand, pending, lines);
        assert_eq!(settled["recorded"], false, "{why}");
        assert!(
            errors.starts_with("[warn] run_build: green, but ") && errors.contains(why),
            "{errors}"
        );
        assert!(!record.exists());
        assert!(!stand.files().contains_key("table-reuse.json.partial"));
    };
    for (name, moved) in [
        ("driver", "e".repeat(64)),
        ("structure", "e".repeat(64)),
        ("binary", "e".repeat(64)),
        ("modes", "--deep-classes-off".to_owned()),
        ("configs", "default".to_owned()),
    ] {
        let mut lines = stand.lines();
        lines[name] = json!(moved);
        refused(
            &lines,
            "the table build's code moved while it ran — table-reuse record not written",
        );
    }
    let joins = stand.tables.join("joins-ss03.tsv");
    let held = std::fs::read(&joins).expect("there");
    std::fs::write(&joins, "other").expect("writable");
    refused(&stand.lines(), "joins-ss03.tsv holds other bytes");
    std::fs::remove_file(&joins).expect("there");
    refused(&stand.lines(), "joins-ss03.tsv is gone");
    // The same bytes through a link are not the build's file.
    let linked = stand.root.join("joins");
    std::fs::write(&linked, &held).expect("writable");
    std::os::unix::fs::symlink(&linked, &joins).expect("made");
    refused(&stand.lines(), "joins-ss03.tsv is not a regular file");
    std::fs::remove_file(&joins).expect("there");
    std::fs::write(&joins, held).expect("writable");
    let stray = stand.tables.join("windows-ss03.tsv.gz.4.base");
    std::fs::write(&stray, "").expect("writable");
    refused(&stand.lines(), "windows-ss03.tsv.gz.4.base is new");
    std::fs::remove_file(&stray).expect("there");
    let mut lines = stand.lines();
    lines["spec"] = json!("0".repeat(64));
    // A staging name that a stopped settle left as a link is not written through.
    stand.write("linked", "kept");
    std::os::unix::fs::symlink(
        stand.root.join("linked"),
        stand.tables.join("table-reuse.json.partial"),
    )
    .expect("made");
    let request = json!({
        "format": "ams-table-settle-request/1",
        "directory": stand.tables.to_str().expect("Unicode"),
        "lines": lines,
        "pending": pending,
    });
    let counted = |counts: &str| {
        command(&stand, &request, &["--settle"])
            .env("AMS_OUTPUT_COUNTS", stand.path(counts))
            .output()
            .expect("runs")
    };
    // What is wrong with a file of the run's own is the caller's mistake and fails the settle.
    for (counts, refusal) in [
        ("request.json", "are one file"),
        ("tables/joins-ss03.tsv", "a name the table build writes"),
    ] {
        let output = counted(counts);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{errors}");
        assert!(
            output.stdout.is_empty() && errors.contains(refusal),
            "{errors}"
        );
        assert!(!record.exists());
    }
    stand.write("counts", "");
    let output = counted("counts");
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(0), "{errors}");
    let settled: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(settled["recorded"], true, "{errors}");
    assert_eq!(
        std::fs::read_to_string(stand.root.join("counts")).expect("there"),
        format!(
            "written\t{}\n",
            std::fs::metadata(&record).expect("there").len()
        )
    );
    assert_eq!(
        std::fs::read_to_string(stand.root.join("linked")).expect("there"),
        "kept"
    );
    let written: Value =
        serde_json::from_slice(&std::fs::read(record).expect("there")).expect("JSON");
    assert_eq!(&written, pending);
}

/// A stand-in that serves `every-set` after the configurations', over a spec whose sets change letters and the one derived from it.
fn every_set_stand(name: &str) -> Stand {
    let root = support::scratch("table_build", name);
    let stand = Stand::new(&root, &["default", "ss03", "every-set"]);
    for (served, fixture) in [("spec.json", "original"), ("derived", "derived")] {
        let fixture = support::manifest(&format!("tests/fixtures/check-sets/{fixture}.json"));
        stand.write(served, &support::read(&fixture));
    }
    stand
}

/// A build asked for `every-set` checks the spec that table is built over first, has the kernel make it beside the configurations', and commits, answers, records and reuses it after them; one that does not ask for it deletes it, and neither takes the other's record.
#[test]
fn the_table_every_set_is_made_with_the_configurations() {
    let stand = every_set_stand("every-set");
    let answer = green(&stand, "stamp-1");
    let configs: Vec<&Value> = answer["configs"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|config| &config["config"])
        .collect();
    assert_eq!(configs, ["default", "ss03", "every-set"]);
    let read = |name: &str| std::fs::read_to_string(stand.root.join(name)).expect("there");
    assert_eq!(read("spec.derived"), read("spec.json"));
    let arguments = read("arguments");
    assert!(
        arguments.contains("\n--configs=default,ss03\n--every-set\n"),
        "{arguments}"
    );
    assert!(arguments.contains("\n--windows=every-set=/"), "{arguments}");
    let digests = answer["pending"]["digests"].as_object().expect("digests");
    assert_eq!(digests.len(), 3);
    assert!(digests.contains_key("every-set"));
    assert_eq!(stand.stamps(), vec![Some("stamp-1".to_owned()); 3]);

    // The spec is checked before tables are reused as well.
    let (answer, errors) = built(&stand, &stand.request("stamp-2"));
    assert_eq!(answer["reused"], true, "{errors}");
    let lines = masked(&errors);
    assert_eq!(lines[0], "[t] check_sets sets=4 letters=3");
    assert_eq!(stand.stamps(), vec![Some("stamp-2".to_owned()); 3]);

    // A build without `every-set` takes the table away, and what a killed kernel left of it.
    settle(&stand, &answer["pending"], &stand.lines());
    stand.serve("stamp-3", &[ONE_ROW], &[ONE_ROW]);
    let left = stand.tables.join("joins-every-set.tsv.partial");
    std::fs::write(left, "short").expect("writable");
    let mut request = stand.request("stamp-3");
    request
        .as_object_mut()
        .expect("an object")
        .remove("every_set");
    request["reuse"]["lines"]["configs"] = json!("default,ss03");
    let (answer, errors) = built(&stand, &request);
    assert_eq!(answer["reused"], false, "{errors}");
    assert!(
        errors.contains("the key moved since the last green build: configs"),
        "{errors}"
    );
    assert!(!errors.contains("check_sets"), "{errors}");
    let files = stand.files();
    let left: Vec<&String> = files
        .keys()
        .filter(|name| name.contains("every-set") || name.ends_with(".partial"))
        .collect();
    assert!(left.is_empty(), "{left:?}");
    assert!(!read("arguments").contains("--every-set"));
    settle(&stand, &answer["pending"], &request["reuse"]["lines"]);
    let (answer, errors) = built(&stand, &stand.request("stamp-3"));
    assert_eq!(answer["reused"], false, "{errors}");
}

/// A build whose kernel started and that then fails leaves no head file of the last build, `every-set`'s among them, so that no reader takes the tables the kernel put in place for the last build's.
#[test]
fn a_failed_build_leaves_no_head_file_of_the_table_every_set() {
    let stand = every_set_stand("every-set-withdrawn");
    green(&stand, "stamp-1");
    assert!(heads(&stand).contains_key("windows-every-set.head.json.gz"));
    let before = withdrawn(&stand);
    let mut request = stand.request("stamp-1");
    request["reuse"]["force"] = json!(true);
    stand.at("answer", "rm \"$out/joins-every-set.tsv\"");
    let output = run(&stand, &request, &["--timings"]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert!(
        errors.contains("joins-every-set.tsv: No such file"),
        "{errors}"
    );
    assert_eq!(heads(&stand), before);
}

/// A killed kernel can leave nothing of `every-set` but the staging file of one of its tables, which the next build deletes though no table of that name is beside it.
#[test]
fn an_unfinished_table_with_no_other_beside_it_is_deleted() {
    for unfinished in [
        "settlement-every-set.tsv.partial",
        "joins-every-set.tsv.partial",
    ] {
        let stand = stand("unfinished");
        std::fs::create_dir_all(&stand.tables).expect("makeable");
        let left = stand.tables.join(unfinished);
        std::fs::write(&left, "short").expect("writable");
        green(&stand, "stamp-1");
        assert!(!left.exists(), "{unfinished}");
    }
}

/// A derived spec that says something else than the dump, one the kernel refuses to derive, and one that is no spec each end the build before its kernel starts, whether or not there are tables to reuse, and leave the last build's files.
#[test]
fn a_derived_spec_that_does_not_hold_ends_the_build_first() {
    let stand = every_set_stand("every-set-derived");
    green(&stand, "stamp-1");
    let before = stand.files();
    std::fs::remove_file(stand.root.join("arguments")).expect("there");
    let failure = || {
        let output = run(&stand, &stand.request("stamp-2"), &["--timings"]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{errors}");
        assert!(output.stdout.is_empty());
        assert!(!stand.root.join("arguments").exists(), "a build started");
        assert_eq!(stand.files(), before);
        errors
    };
    let derived = std::fs::read_to_string(stand.root.join("derived")).expect("there");
    stand.write("derived", &support::read(&stand.root.join("spec.json")));
    let errors = failure();
    assert!(errors.contains("fault"), "{errors}");
    stand.write("derived", "{}");
    let errors = failure();
    assert!(
        errors.contains("the spec derived for every combination of the sets"),
        "{errors}"
    );
    stand.write("derived", &derived);
    stand.at(
        "derive",
        "echo 'ams-kernel: no table can say it' >&2; exit 1",
    );
    let errors = failure();
    assert!(errors.contains("no table can say it"), "{errors}");
}

/// `every-set` is asked for by its own field, true or false, and is refused among the configurations.
#[test]
fn the_table_every_set_is_no_configuration() {
    let stand = stand("every-set-named");
    for (field, value, said) in [
        (
            "configs",
            json!(["default", "every-set"]),
            "which is no configuration: ask for it with every_set",
        ),
        (
            "settlement_configs",
            json!(["default", "ss03", "Every-Set"]),
            "which is no configuration: ask for it with every_set",
        ),
        ("every_set", json!(1), "every_set is not true or false"),
        ("every_sets", json!(true), "every_sets"),
    ] {
        let mut request = stand.request("stamp-1");
        request[field] = value;
        let output = run(&stand, &request, &[]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{errors}");
        assert!(errors.contains(said), "{errors}");
        assert!(stand.files().is_empty());
    }
    let mut request = stand.request("stamp-1");
    request["every_set"] = json!(false);
    built(&stand, &request);
    assert!(!stand.files().keys().any(|name| name.contains("every-set")));
}

/// The key must be of the dump that was read and of the binary, and what is refused for that, for its form or for want of a file writes nothing.
#[test]
fn a_request_that_does_not_hold_is_refused_before_anything_is_written() {
    let stand = stand("refused");
    green(&stand, "stamp-1");
    let before = stand.files();
    let check = |request: &Value, code: i32, refusal: &str| {
        let output = run(&stand, request, &[]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(code), "{errors}");
        assert!(output.stdout.is_empty());
        assert!(
            errors.starts_with("ams-build: ") && errors.contains(refusal),
            "{refusal}: {errors}"
        );
        assert_eq!(stand.files(), before, "{refusal}");
    };
    let request = stand.request("stamp-2");
    let with = |name: &str, value: Value| {
        let mut request = request.clone();
        request[name] = value;
        request
    };
    let line = |name: &str| {
        let mut request = request.clone();
        request["reuse"]["lines"][name] = json!("0".repeat(64));
        request
    };
    check(&line("spec"), 1, "hashes to");
    check(
        &line("binary"),
        1,
        "it was built again since the key was taken",
    );
    check(&with("threads", json!("two")), 1, "threads is \"two\"");
    check(
        &with("spec", json!(stand.path("absent"))),
        1,
        "absent: No such file",
    );
    check(
        &with("kernel", json!(stand.path("absent"))),
        1,
        "no kernel binary at ",
    );
    let tables = |name: &str| json!(stand.tables.join(name).to_str().expect("Unicode"));
    check(
        &with("spec", tables("joins-ss03.tsv")),
        1,
        "a name the table build writes in that directory",
    );
    check(
        &with("relink_lock", tables("Table-Reuse.json")),
        1,
        "a name the table build writes in that directory",
    );
    std::os::unix::fs::symlink(
        stand.tables.join("windows-ss03.tsv.gz.0.base"),
        stand.root.join("link"),
    )
    .expect("made");
    check(
        &with("spec", json!(stand.path("link"))),
        1,
        "a name the table build writes in that directory",
    );
    std::fs::hard_link(stand.tables.join("joins-ss03.tsv"), stand.root.join("hard")).expect("made");
    check(
        &with("spec", json!(stand.path("hard"))),
        1,
        "joins-ss03.tsv and spec (",
    );
    let missing = Command::new(BUILD)
        .args(["build-tables", &stand.path("absent")])
        .output()
        .expect("runs");
    assert_eq!(missing.status.code(), Some(1));
    for line in [
        &["build-tables"][..],
        &["build-tables", "--settle"],
        &["build-tables", "a", "--nope"],
    ] {
        let usage = Command::new(BUILD).args(line).output().expect("runs");
        assert_eq!(usage.status.code(), Some(2), "{line:?}");
        assert!(text(&usage.stderr).contains("usage: ams-build "));
    }
}

/// A table file that is a link, a directory or another table file by a second name, and a stream or the counts file that is a file the run reads or writes, are each refused before anything is written.
#[test]
fn a_file_that_is_two_is_refused_before_anything_is_written() {
    let stand = stand("aliases");
    green(&stand, "stamp-1");
    let request = stand.request("stamp-2");
    let joins = stand.tables.join("joins-ss03.tsv");
    let held = std::fs::read(&joins).expect("there");
    let refused = |command: &mut Command, refusal: &str| {
        let output = command.output().expect("runs");
        assert_eq!(output.status.code(), Some(1), "{refusal}");
        let errors = text(&output.stderr);
        assert!(
            errors.is_empty() || errors.contains(refusal),
            "{refusal}: {errors}"
        );
        assert!(stand.files().contains_key("table-reuse.json"), "{refusal}");
    };
    std::fs::remove_file(&joins).expect("there");
    stand.write("outside", "kept");
    std::os::unix::fs::symlink(stand.root.join("outside"), &joins).expect("made");
    refused(
        &mut command(&stand, &request, &[]),
        "joins-ss03.tsv is not a regular file",
    );
    std::fs::remove_file(&joins).expect("there");
    std::fs::hard_link(stand.tables.join("settlement-ss03.tsv"), &joins).expect("made");
    refused(&mut command(&stand, &request, &[]), "are one file");
    std::fs::remove_file(&joins).expect("there");
    std::fs::create_dir(&joins).expect("made");
    refused(
        &mut command(&stand, &request, &[]),
        "joins-ss03.tsv is not a regular file",
    );
    std::fs::remove_dir(&joins).expect("there");
    std::fs::write(&joins, held).expect("writable");
    let appended = |path: &Path| {
        std::fs::OpenOptions::new()
            .append(true)
            .open(path)
            .expect("opens")
    };
    let mut to_table = command(&stand, &request, &[]);
    refused(
        to_table.stdout(appended(&joins)),
        "the run's own stdout are one file",
    );
    let mut to_spec = command(&stand, &request, &[]);
    refused(
        to_spec.stdout(appended(&stand.root.join("spec.json"))),
        "the run's own stdout and spec (",
    );
    let mut to_errors = command(&stand, &request, &[]);
    refused(to_errors.stderr(appended(&joins)), "");
    let mut claimed = request.clone();
    claimed["spec"] = json!(stand.path("claims/fold-claim.json"));
    std::fs::copy(
        stand.root.join("spec.json"),
        stand.root.join("claims/fold-claim.json"),
    )
    .expect("copied");
    refused(&mut command(&stand, &claimed, &[]), "the fold claim (");
    std::fs::remove_file(stand.root.join("claims/fold-claim.json")).expect("there");
    for counts in [
        "spec.json",
        "kernel.sh",
        "request.json",
        "tables/joins-ss03.tsv",
    ] {
        refused(
            command(&stand, &request, &[]).env("AMS_OUTPUT_COUNTS", stand.path(counts)),
            if counts.starts_with("tables") {
                "a name the table build writes"
            } else {
                "are one file"
            },
        );
    }
    assert_eq!(
        std::fs::read_to_string(stand.root.join("spec.json")).expect("there"),
        SPEC
    );
    assert_eq!(
        stand.stamps(),
        [Some("stamp-1".to_owned()), Some("stamp-1".to_owned())]
    );
}

/// A counts file that is a table file's name in a directory not made yet, however its case is spelled, or a link to one, is refused before anything is written: nothing is there to tell it by, and the count of the head's own write would go into the head.
#[test]
fn a_file_the_first_build_would_make_is_refused_as_any_other() {
    let stand = stand("aliases-to-come");
    let refused = |counts: &str, refusal: &str| {
        let output = command(&stand, &stand.request("stamp-1"), &[])
            .env("AMS_OUTPUT_COUNTS", stand.path(counts))
            .output()
            .expect("runs");
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{counts}: {errors}");
        assert!(errors.contains(refusal), "{counts}: {errors}");
        assert!(stand.files().is_empty(), "{counts}");
    };
    let head = "windows-default.tsv.gz.head";
    let named = "a name the table build writes in that directory";
    refused(&format!("tables/{head}"), named);
    refused(&format!("Tables/{head}"), named);
    assert!(!stand.tables.exists());
    std::fs::create_dir(&stand.tables).expect("made");
    std::os::unix::fs::symlink(stand.tables.join(head), stand.root.join("counts")).expect("made");
    refused("counts", "a link to nothing");
}

/// A stray file whose configuration is a live one's but for its case costs that configuration nothing, on a volume that takes the two for one name as on any other, while the files of a configuration there is not are deleted.
#[test]
fn a_stray_of_another_case_costs_the_live_configuration_nothing() {
    let stand = stand("cases");
    green(&stand, "stamp-1");
    let before = stand.files();
    for name in ["windows-Default.tsv.gz.99.base", "joins-ss99.tsv"] {
        std::fs::write(stand.tables.join(name), "stray").expect("writable");
    }
    let (answer, errors) = built(&stand, &stand.request("stamp-2"));
    assert_eq!(answer["reused"], true, "{errors}");
    let after = stand.files();
    assert!(!after.contains_key("joins-ss99.tsv"));
    assert!(after.contains_key("windows-Default.tsv.gz.99.base"));
    for name in before.keys().filter(|name| *name != "table-reuse.json") {
        assert!(after.contains_key(name), "{name}");
    }
}

/// Every way the kernel can go wrong, with the message that names it: each fails the build, leaves the previous heads and parts without their head files, no file of the pass, no record and no child, and the next build runs and writes a segment beside them.
#[test]
fn a_kernel_that_goes_wrong_leaves_the_previous_heads() {
    // A script at a point of the stand-in, and what the run's message holds.
    let answer = |edit: &str| {
        format!(
            "sed -e '{edit}' \"$here/answer.new\" >\"$here/edited\"; mv \"$here/edited\" \"$here/answer.new\""
        )
    };
    let cases: Vec<(&str, String, &str)> = vec![
        ("start", "echo no such flag >&2; exit 2".into(), "kernel does not support build-tables yet, or rejected the invocation as a usage error: no such flag ("),
        ("answer", "echo it broke >&2; exit 1".into(), "the kernel exited 1 on build-tables: it broke"),
        ("payloads", "echo out of memory >&2; for argument; do case $argument in --windows=default=*) echo torn >\"${argument#--windows=default=}\" ;; esac; done; kill -KILL $$".into(), "the kernel exited -9 on build-tables: out of memory"),
        ("end", "exit 3".into(), "the kernel exited 3 on build-tables: "),
        ("answer", "echo a stray line >&2".into(), "the kernel wrote 1 non-timing lines to stderr on a clean build-tables exit: a stray line"),
        ("answer", answer("1d"), "build-tables answered for [\"ss03\"] where [\"default\", \"ss03\"] were asked for"),
        ("answer", answer("1p"), "build-tables answered for [\"default\", \"default\", \"ss03\"]"),
        ("answer", answer("1{h;d;};2G"), "build-tables answered for [\"ss03\", \"default\"]"),
        ("answer", answer("1s/default/ss03/"), "build-tables answered for [\"ss03\", \"ss03\"]"),
        ("answer", answer("2s/^/x/"), "build-tables line 2 is not JSON"),
        ("answer", answer("2s/}/,\"config\":\"ss03\"}/"), "build-tables line 2 is not JSON: an object holds \"config\" twice"),
        ("answer", answer("2s/}/,\"more\":1}/"), "build-tables line 2 is not a {config, digest, windows_bytes} answer"),
        ("answer", answer("2s/bytes\":/bytes\":-/"), "build-tables line 2 is not a {config, digest, windows_bytes} answer"),
        ("answer", answer("2s/bytes\":[0-9]*/bytes\":1e2/"), "build-tables line 2 is not a {config, digest, windows_bytes} answer"),
        ("answer", answer("2s/bytes\":/bytes\":1/"), "ss03: the window payload's reader received "),
        ("answer", answer("1s/bytes\":[0-9]*/bytes\":1/"), "bytes where the crate wrote 1"),
        ("answer", answer("1s/bytes\":[0-9]*/bytes\":0/"), "and 0 payload bytes"),
        ("answer", answer("2s/digest\":\"./digest\":\"/"), "build-tables line 2 answers ss03 with the digest"),
        ("answer", ": >\"$here/answer.new\"".into(), "build-tables answered for [] where"),
        ("payloads", "sed -e 's/\"config\":\"ss03\"/\"config\":\"ss04\"/' \"$here/ss03.segment\" >\"$here/x\"; mv \"$here/x\" \"$here/ss03.segment\"".into(), "is ss04's, not ss03's"),
        ("payloads", "sed -e 's/stamp-2/stamp-9/' \"$here/ss03.segment\" >\"$here/x\"; mv \"$here/x\" \"$here/ss03.segment\"".into(), "is stamped \"stamp-9\" where"),
        ("payloads", "echo '# ams-windows/3 {}' >\"$here/ss03.segment\"".into(), "is not an ams-windows/3 head line"),
        ("answer", "echo one more >>\"$out/settlement-ss03.tsv\"".into(), "settlement-ss03.tsv: settlement row 2 has 1 tab-separated fields"),
        ("answer", "tail -1 \"$out/settlement-ss03.tsv\" >\"$here/x\"; cat \"$here/x\" >>\"$out/settlement-ss03.tsv\"".into(), "holds 2 rules where the payload's head line holds 1"),
        ("answer", "cp \"$out/settlement-default.tsv\" \"$out/settlement-ss03.tsv\"".into(), "not ss03's settlement table"),
        ("answer", "cp \"$out/joins-default.tsv\" \"$out/joins-ss03.tsv\"".into(), "is default's, not ss03's"),
        ("answer", "rm \"$out/joins-ss03.tsv\"".into(), "joins-ss03.tsv: No such file"),
    ];
    for (place, (point, script, refusal)) in cases.iter().enumerate() {
        let stand = stand(&format!("wrong-{place}"));
        green(&stand, "stamp-1");
        let before = withdrawn(&stand);
        stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(true);
        stand.at(point, script);
        let output = run(&stand, &request, &["--timings"]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{script}: {errors}");
        assert!(output.stdout.is_empty(), "{script}");
        assert!(
            errors.contains("ams-build: ") && errors.contains(refusal),
            "{script}: {errors}"
        );
        assert_eq!(heads(&stand), before, "{script}");
        assert!(!stand.files().contains_key("table-reuse.json"), "{script}");
        assert!(!stand.alive(), "{script}");
        std::fs::remove_file(stand.root.join(format!("at.{point}"))).expect("there");
        let _ = std::fs::remove_file(stand.root.join("answer.new"));
        stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
        let (answer, _) = built(&stand, &stand.request("stamp-2"));
        assert_eq!(answer["configs"][0]["wrote"], "segment", "{script}");
    }
}

/// A kernel that exits 0 with some of the dump still to go into its pipe did not build what it was asked to, whatever it answers. The dump is many times what a pipe holds; one that fits is in the pipe whole, read or not, and breaks none.
#[test]
fn a_kernel_that_exits_before_an_input_is_through_its_pipe_fails_the_run() {
    let stand = stand("unread");
    stand.write("spec.json", &SPEC.repeat(10_000));
    // It takes the first bytes of the dump alone.
    let kernel = std::fs::read_to_string(stand.root.join("kernel.sh")).expect("there");
    let whole = "cat \"$2\" >";
    assert!(kernel.contains(whole));
    stand.write("kernel.sh", &kernel.replace(whole, "head -c 9 \"$2\" >"));
    let output = run(&stand, &stand.request("stamp-1"), &[]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert!(
        errors.ends_with("the kernel exited 0 on build-tables without reading all of spec\n"),
        "{errors}"
    );
    assert_eq!(stand.stamps(), [None, None]);
}

/// A payload cut short is a whole gzip member and reads as a whole one, so the count the kernel answers is what refuses it, on both routes.
#[test]
fn a_payload_cut_short_is_told_by_its_count() {
    for first in [true, false] {
        let stand = stand(if first { "short-base" } else { "short-segment" });
        if !first {
            green(&stand, "stamp-1");
        }
        let before = withdrawn(&stand);
        stand.serve("stamp-2", &[ONE_ROW, ONE_ROW], &[ONE_ROW, ONE_ROW]);
        // The answer counts the whole payload, and the pipe is given one row less.
        stand.at("payloads", "cat() { case $1 in *.base | *.segment) sed '$d' \"$1\" ;; *) command cat \"$@\" ;; esac; }");
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(true);
        let output = run(&stand, &request, &[]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{errors}");
        assert!(
            errors.contains("ams-build: default: the window payload's reader received "),
            "{errors}"
        );
        assert_eq!(heads(&stand), before);
    }
}

/// A run that hands in what the driver cannot keep, a reader that stops because its part cannot be written, kills the kernel at once and does not wait for it.
#[test]
fn a_reader_that_stops_kills_the_kernel() {
    let stand = stand("reader");
    green(&stand, "stamp-1");
    let before = withdrawn(&stand);
    stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
    stand.at("payloads", "chmod a-w \"$out\"");
    stand.at("answer", "exec sleep 60");
    // The tables are written before the directory closes to the payload's reader.
    let kernel = std::fs::read_to_string(stand.root.join("kernel.sh")).expect("there");
    let kernel: String = kernel
        .lines()
        .filter(|line| !line.contains("cp \"$here/$config."))
        .map(|line| format!("{line}\n"))
        .collect();
    stand.write("kernel.sh", &kernel);
    let request = stand.request("stamp-2");
    let began = Instant::now();
    let output = run(&stand, &request, &[]);
    let took = began.elapsed();
    let mut mode = std::fs::metadata(&stand.tables)
        .expect("there")
        .permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut mode, 0o755);
    std::fs::set_permissions(&stand.tables, mode).expect("its owner's");
    let errors = text(&output.stderr);
    assert!(took < Duration::from_secs(15), "{took:?}");
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert!(errors.contains("Permission denied"), "{errors}");
    assert_eq!(heads(&stand), before);
    assert!(!stand.alive());
}

/// Every wait on the kernel has its limit: for its exit, for its exit once it has closed its output, and for its pipes once it has exited, whoever holds them.
#[test]
fn a_kernel_that_does_not_end_is_killed_at_its_limit() {
    for (name, point, script, kernel, grace, refusal) in [
        (
            "slow",
            "payloads",
            "exec sleep 60",
            0.6,
            20.0,
            "the kernel gave no answer within 0.6 seconds on build-tables (",
        ),
        (
            "closed",
            "end",
            "exec >&- 2>&-; exec sleep 60",
            60.0,
            0.6,
            "the kernel closed its output and did not exit within 0.6 seconds on build-tables (",
        ),
        (
            "held",
            "end",
            "sleep 20 &",
            60.0,
            0.6,
            "the kernel exited and something still holds its pipes open after 0.6 seconds",
        ),
    ] {
        let stand = stand(name);
        green(&stand, "stamp-1");
        let before = withdrawn(&stand);
        stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
        stand.at(point, script);
        let mut request = stand.request("stamp-2");
        request["reuse"]["force"] = json!(true);
        request["seconds"] = json!({"kernel": kernel, "relink": 10, "grace": grace});
        let began = Instant::now();
        let output = run(&stand, &request, &[]);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{name}: {errors}");
        assert!(errors.contains(refusal), "{name}: {errors}");
        assert!(began.elapsed() < Duration::from_secs(15), "{name}");
        assert_eq!(heads(&stand), before, "{name}");
        assert!(!stand.alive(), "{name}");
    }
}

/// A build of the kernel that holds the relink lock is waited for as long as the request says, and a stop ends the wait.
#[test]
fn a_held_relink_lock_is_waited_for_within_its_limit() {
    let stand = stand("relink");
    let lock = std::fs::File::create(stand.root.join("relink.lock")).expect("makeable");
    lock.lock().expect("locks");
    let mut request = stand.request("stamp-1");
    request["seconds"]["relink"] = json!(0.3);
    let output = run(&stand, &request, &[]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(1), "{errors}");
    assert!(
        errors.contains("a build of the kernel has held ") && errors.contains(" for 0.3 seconds"),
        "{errors}"
    );
    assert!(stand.files().is_empty());
    if ignored("TERM") {
        return;
    }
    let mut request = stand.request("stamp-1");
    let dump = "x".repeat(1 << 20);
    request["spec"] = json!("/dev/fd/0");
    request["reuse"]["lines"]["spec"] = json!(sha256(dump.as_bytes()));
    let mut child = command(&stand, &request, &[])
        .stdin(Stdio::piped())
        .spawn()
        .expect("starts");
    // More than a pipe holds, so the driver, whose signals are blocked before it reads anything, has read most of the dump once it is all taken; the wait for the lock is what comes after it.
    let mut input = child.stdin.take().expect("piped");
    input
        .write_all(dump.as_bytes())
        .expect("the driver takes it");
    drop(input);
    std::thread::sleep(Duration::from_millis(300));
    signal(&child, "TERM");
    let output = ended(child);
    assert_eq!(output.status.code(), Some(143), "{}", text(&output.stderr));
    drop(lock);
    built(&stand, &stand.request("stamp-1"));
}

/// A signal the run was started ignoring stays ignored: under `nohup`, a terminal that closes ends nothing.
#[test]
fn a_stop_the_run_was_started_ignoring_ends_nothing() {
    let stand = stand("ignored");
    stand.at(
        "payloads",
        ": >\"$here/reached\"; until [ -f \"$here/go\" ]; do sleep 0.05; done",
    );
    stand.write("request.json", &stand.request("stamp-1").to_string());
    let child = Command::new("sh")
        .args(["-c", "trap '' HUP; exec \"$0\" build-tables \"$1\"", BUILD])
        .arg(stand.path("request.json"))
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("starts");
    until("the kernel to be under way", || {
        stand.root.join("reached").exists()
    });
    signal(&child, "HUP");
    std::thread::sleep(Duration::from_millis(200));
    stand.write("go", "");
    let output = ended(child);
    assert_eq!(output.status.code(), Some(0), "{}", text(&output.stderr));
}

/// Each stop signal, while the kernel runs and in the middle of a payload, kills and reaps the kernel, leaves the previous heads without their head files and no file of the pass, and exits with 128 and its number.
#[test]
fn a_stop_mid_crate_leaves_the_previous_heads_and_no_child() {
    for (name, code) in [("TERM", 143), ("INT", 130), ("HUP", 129)] {
        if ignored(name) {
            continue;
        }
        for (point, script) in [
            ("start", ": >\"$here/reached\"; exec sleep 60"),
            (
                "payloads",
                "cat() { case $1 in *.segment) head -1 \"$1\"; echo half; : >\"$here/reached\"; exec sleep 60 ;; *) command cat \"$@\" ;; esac; }",
            ),
            ("end", ": >\"$here/reached\"; exec sleep 60"),
            // A process of the kernel's own holds its pipes past its death.
            ("answer", "sleep 15 & : >\"$here/reached\"; exec sleep 60"),
        ] {
            let stand = stand(&format!("stop-{name}-{point}"));
            green(&stand, "stamp-1");
            let before = withdrawn(&stand);
            stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
            stand.at(point, script);
            let mut request = stand.request("stamp-2");
            request["reuse"]["force"] = json!(true);
            let child = command(&stand, &request, &["--timings"])
                .spawn()
                .expect("starts");
            until("the kernel to be under way", || {
                stand.root.join("reached").exists()
            });
            std::thread::sleep(Duration::from_millis(50));
            signal(&child, name);
            let began = Instant::now();
            let output = ended(child);
            let errors = text(&output.stderr);
            assert!(began.elapsed() < Duration::from_secs(10), "{name} {point}");
            assert_eq!(output.status.code(), Some(code), "{name} {point}: {errors}");
            assert!(
                errors.ends_with(&format!("ams-build: stopped by SIG{name}\n")),
                "{errors}"
            );
            assert!(output.stdout.is_empty());
            assert_eq!(heads(&stand), before, "{name} {point}");
            assert!(!stand.alive(), "{name} {point}");
            assert!(!stand.files().contains_key("table-reuse.json"));
        }
    }
}

/// A terminal's interrupt reaches the kernel too, which may end of it by itself: the run still says it was stopped. The kernel's end is a second after the signal, more than the driver takes to see it; `kernel_run`'s own tests hold what the driver does with an exit that comes first.
#[test]
fn a_kernel_that_dies_of_the_same_stop_is_no_failure_of_its_own() {
    if ignored("TERM") {
        return;
    }
    let stand = stand("group");
    stand.at("payloads", "kill -TERM $PPID; sleep 1; exit 7");
    let output = run(&stand, &stand.request("stamp-1"), &[]);
    let errors = text(&output.stderr);
    assert_eq!(output.status.code(), Some(143), "{errors}");
    assert!(!errors.contains("exited 7"), "{errors}");
}

/// A stop while the request is still to come ends the run at once with nothing written, and so does a request that never ends once its limit passes for the dump.
#[test]
fn a_stop_while_the_request_is_read_ends_the_run() {
    if ignored("TERM") {
        return;
    }
    let stand = stand("startup");
    let mut held = Command::new(BUILD)
        .args(["build-tables", "/dev/fd/0"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("starts");
    let mut input = held.stdin.take().expect("piped");
    // More than a pipe holds, so the driver is reading once it is all taken.
    input
        .write_all(&[b' '; 1 << 20])
        .expect("the driver takes it");
    signal(&held, "TERM");
    let output = ended(held);
    assert_eq!(output.status.code(), Some(143), "{}", text(&output.stderr));
    drop(input);
    // The dump through a pipe that stays open.
    let mut request = stand.request("stamp-1");
    request["spec"] = json!("/dev/fd/0");
    request["seconds"]["grace"] = json!(0.4);
    let mut child = command(&stand, &request, &[])
        .stdin(Stdio::piped())
        .spawn()
        .expect("starts");
    let input = child.stdin.take().expect("piped");
    let output = ended(child);
    drop(input);
    assert_eq!(output.status.code(), Some(1));
    assert!(text(&output.stderr).contains("the spec dump did not end within 0.4 seconds"));
    assert!(stand.files().is_empty());
}

/// A pipe filled until its writer waits, and the reader that empties it: what comes after the filling is what another writer put in.
struct Full {
    reader: std::io::PipeReader,
    writer: std::io::PipeWriter,
    done: Arc<AtomicBool>,
}

impl Full {
    fn new() -> Self {
        let (reader, writer) = std::io::pipe().expect("a pipe");
        let done = Arc::new(AtomicBool::new(false));
        let filled = Arc::new(AtomicUsize::new(0));
        let (stop, count) = (Arc::clone(&done), Arc::clone(&filled));
        let mut filler = writer.try_clone().expect("another end");
        std::thread::spawn(move || {
            while !stop.load(Ordering::SeqCst) && filler.write_all(&[0; 512]).is_ok() {
                count.fetch_add(1, Ordering::SeqCst);
            }
        });
        let mut last = usize::MAX;
        until("the pipe to fill", || {
            std::thread::sleep(Duration::from_millis(100));
            let now = filled.load(Ordering::SeqCst);
            std::mem::replace(&mut last, now) == now
        });
        Self {
            reader,
            writer,
            done,
        }
    }

    fn drain(self) -> String {
        self.done.store(true, Ordering::SeqCst);
        drop(self.writer);
        let mut reader = self.reader;
        let mut bytes = Vec::new();
        reader.read_to_end(&mut bytes).expect("read");
        bytes.retain(|byte| *byte != 0);
        text(&bytes)
    }
}

/// A stop is what the run says it ended by, though what fails first is a line no reader takes.
#[test]
fn a_stop_while_a_line_waits_for_its_reader_is_told_as_the_stop() {
    if ignored("TERM") {
        return;
    }
    let stand = stand("full-stderr");
    let mut request = stand.request("stamp-1");
    // With no key the first line is the plan's, which comes once the directory is made.
    request["reuse"] = json!(null);
    request["seconds"]["grace"] = json!(1.0);
    let full = Full::new();
    let child = command(&stand, &request, &["--timings"])
        .stderr(full.writer.try_clone().expect("another end"))
        .spawn()
        .expect("starts");
    until("the directory", || stand.tables.exists());
    signal(&child, "TERM");
    let output = ended(child);
    assert_eq!(output.status.code(), Some(143));
    assert!(!stand.root.join("pid").exists(), "no kernel ran");
    drop(full);
}

/// Two stop signals at once end the run as one of them does, with the status and the name of the same one, though macOS may tell neither's number.
#[test]
fn two_stops_at_once_end_the_run_as_one() {
    if ignored("TERM") || ignored("INT") {
        return;
    }
    let stand = stand("both");
    stand.at("start", ": >\"$here/reached\"; exec sleep 60");
    for _ in 0..5 {
        let _ = std::fs::remove_file(stand.root.join("reached"));
        let child = command(&stand, &stand.request("stamp-1"), &[])
            .spawn()
            .expect("starts");
        until("the kernel to be under way", || {
            stand.root.join("reached").exists()
        });
        let both = format!("kill -TERM {0}; kill -INT {0}", child.id());
        let sent = Command::new("sh").args(["-c", &both]).status();
        assert!(sent.is_ok());
        let output = ended(child);
        let errors = text(&output.stderr);
        let told = match output.status.code() {
            Some(143) => "SIGTERM",
            Some(130) => "SIGINT",
            other => panic!("exited {other:?}: {errors}"),
        };
        assert!(
            errors.ends_with(&format!("ams-build: stopped by {told}\n")),
            "{errors}"
        );
        assert!(!stand.alive());
    }
}

/// A pipe where a file the run reads must be, which nobody writes, is refused and not waited on: a table the kernel leaves, with the previous heads kept, and the relink lock.
#[test]
fn a_pipe_in_place_of_a_file_is_refused() {
    let stand = stand("pipes");
    green(&stand, "stamp-1");
    let before = withdrawn(&stand);
    stand.serve("stamp-2", &[ONE_ROW], &[ONE_ROW]);
    let mut request = stand.request("stamp-2");
    request["reuse"]["force"] = json!(true);
    let refused = |request: &Value| {
        let child = command(&stand, request, &[]).spawn().expect("starts");
        let output = ended(child);
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(1), "{errors}");
        assert!(errors.contains(": not a regular file"), "{errors}");
        errors
    };
    let mut other = request.clone();
    other["relink_lock"] = json!(stand.path("lock-pipe"));
    let made = Command::new("mkfifo").arg(stand.path("lock-pipe")).status();
    assert!(made.expect("mkfifo runs").success());
    assert!(refused(&other).contains("lock-pipe"));
    for name in ["settlement-ss03.tsv", "joins-ss03.tsv"] {
        stand.at(
            "end",
            &format!("rm \"$out/{name}\"; mkfifo \"$out/{name}\""),
        );
        assert!(refused(&request).contains(name));
        std::fs::remove_file(stand.tables.join(name)).expect("the pipe");
        assert_eq!(heads(&stand), before);
    }
    std::fs::remove_file(stand.root.join("at.end")).expect("there");
    built(&stand, &stand.request("stamp-2"));
}

/// A stop after the last commit is too late: the run waits for its answer to be taken, writes it whole and exits 0. One whose answer is not taken says so once the grace has passed, its heads in place, with a stop and without.
#[test]
fn a_stop_after_the_last_commit_is_too_late() {
    for (stopped, taken, grace, code) in [
        (true, true, 20.0, 0),
        // The stop comes a second after the answer's wait begins, so that wait ends a second before the stop's own.
        (true, false, 3.0, 1),
        (false, false, 1.0, 1),
    ] {
        let stand = stand(&format!("late-{stopped}-{taken}"));
        green(&stand, "stamp-1");
        let mut request = stand.request("stamp-2");
        request["seconds"]["grace"] = json!(grace);
        let full = Full::new();
        let child = command(&stand, &request, &[])
            .stdout(full.writer.try_clone().expect("another end"))
            .spawn()
            .expect("starts");
        until("the last head", || {
            stand.stamps() == [Some("stamp-2".to_owned()), Some("stamp-2".to_owned())]
        });
        std::thread::sleep(Duration::from_millis(if taken { 200 } else { 1000 }));
        if stopped {
            signal(&child, "TERM");
            std::thread::sleep(Duration::from_millis(200));
        }
        if taken {
            let answer = full.drain();
            let output = ended(child);
            assert_eq!(output.status.code(), Some(code), "{}", text(&output.stderr));
            let answer: Value = serde_json::from_str(&answer).expect("a whole answer");
            assert_eq!(
                settle(&stand, &answer["pending"], &stand.lines()).0["recorded"],
                true
            );
        } else {
            let output = ended(child);
            let errors = text(&output.stderr);
            assert_eq!(output.status.code(), Some(code), "{errors}");
            assert!(
                errors.contains(&format!(
                    "stdout: the reader did not take it all within {grace} seconds"
                )),
                "{errors}"
            );
            full.done.store(true, Ordering::SeqCst);
        }
        assert_eq!(
            stand.stamps(),
            [Some("stamp-2".to_owned()), Some("stamp-2".to_owned())]
        );
    }
}

/// Six configurations at the longest chains there are, a base and twenty segments each, open 126 parts and as many pipes for the pass that adds the last segment, past the descriptors a shell starts a process with, which the run raises. The fold each chain is due is another output's for the whole cycle, so each waits until its overrun, and then folds without it.
#[test]
fn the_longest_chains_are_fed_past_the_descriptor_limit() {
    let configs = ["default", "ss03", "ss04", "ss05", "ss03+ss05", "ss07"];
    let stand = Stand::new(&support::scratch("table_build", "chains"), &configs);
    let run = "a-cycle";
    std::fs::write(
        stand.root.join("claims/fold-claim.json"),
        json!({"run": run, "output": "another"}).to_string(),
    )
    .expect("writable");
    let pass = |place: usize| {
        let stamp = format!("stamp-{place}");
        let row = format!("row{place}\t-\t-\t-\t-\t-\tother\n");
        stand.serve(&stamp, &[&row], &[&row]);
        let mut request = stand.request(&stamp);
        request["reuse"] = json!(null);
        stand.write("request.json", &request.to_string());
        let output = Command::new("sh")
            .args([
                "-c",
                "ulimit -S -n 48; exec \"$0\" build-tables --timings \"$1\"",
                BUILD,
                &stand.path("request.json"),
            ])
            .env("AMS_CYCLE_RUN", run)
            .env_remove("AMS_OUTPUT_COUNTS")
            .output()
            .expect("runs");
        let errors = text(&output.stderr);
        assert_eq!(output.status.code(), Some(0), "pass {place}: {errors}");
        errors
    };
    for place in 0..=21 {
        pass(place);
    }
    for config in configs {
        assert_eq!(
            stand.head(config)["segments"]
                .as_array()
                .expect("a list")
                .len(),
            21
        );
    }
    let errors = pass(22);
    assert!(
        errors.contains("segment_routes=0 base_routes=6"),
        "{errors}"
    );
    assert!(errors.contains("reason=fold overrun=true "), "{errors}");
}
