//! The windows writer's tests.
//!
//! **Against the recorded passes.** Each `tests/fixtures/windows-parts/<sequence>.json` is one tables directory taken through scripted passes over hand-made payloads. A pass has its `run`, the changes made to the directory `before` it, its `kind`, `build` or `restamp`, whether it is given up after its payloads are read (`abort`), each configuration's stamp, table digest and both payloads the kernel could write for it, `whole` for a base route and `delta` for a segment route, and `expect`, what a writer in Python left when the file was recorded. The files are kept as recorded, and a pass this writer is to take otherwise is edited by hand. [`sequence`] runs each script through this writer and holds every route, every byte count, every refusal, every deleted name, every head line, every file in the directory, the claim record and the counts lines to the record. What a fixture leaves out is what differs by design: the packed bytes of a part and a head file, so the `size` and `sha256` a head records for each ([`normalized`] replaces exactly those values), the figure of a part's `written` line, and the figure of a head's `changed` or `kept` line, since a head's length moves with the digits of the sizes it records. Those are held instead to the files themselves (every head's parts open under [`open_parts`] with their SHA-256, and every head file reads through [`read_head_line`]) and to this writer's own golden, `tests/golden/windows-parts/<sequence>.json`: each packed file's size and SHA-256 as this writer writes it, which `AMS_BLESS_GOLDEN=1` rewrites, so a change in the packed bytes, a `miniz_oxide` release's among them, shows as a diff.
//!
//! **Stopped writers.** [`hook`] is where the tests stop a writer at a [`Step`]: a stop panics out of the pass with no cleanup run, as a kill leaves the directory, and the tests then read the directory as a reader and as the next pass would.

use std::io::Cursor;
use std::panic::{AssertUnwindSafe, catch_unwind, resume_unwind};

use serde_json::json;

use super::*;

/// [`Route::restamped`] over the parts as they are found here.
fn restamped(config: &str, directory: &Path, prior: Head) -> Result<Route, Error> {
    let found = prior.parts().filter_map(|part| {
        let file = FileId::at(&directory.join(&part.name)).expect("reads")?;
        Some((part.name.clone(), file))
    });
    let found = found.collect();
    Route::restamped(config, directory, prior, &found)
}

pub mod hook {
    //! The call the tests make at each [`Step`] a writer on this thread reaches.

    use std::cell::RefCell;

    use super::Step;

    type Call = Box<dyn FnMut(Step)>;

    thread_local! {
        static HOOK: RefCell<Option<Call>> = const { RefCell::new(None) };
    }

    /// Runs the thread's call, if it has one, with the call taken out for as long as it runs, so a writer the call itself runs reaches its steps unobserved, and a call that panics is gone.
    pub fn reached(step: Step) {
        let taken = HOOK.with(|hook| hook.borrow_mut().take());
        if let Some(mut call) = taken {
            call(step);
            HOOK.with(|hook| {
                let mut slot = hook.borrow_mut();
                if slot.is_none() {
                    *slot = Some(call);
                }
            });
        }
    }

    pub fn set(call: impl FnMut(Step) + 'static) {
        HOOK.with(|hook| *hook.borrow_mut() = Some(Box::new(call)));
    }

    pub fn clear() {
        HOOK.with(|hook| *hook.borrow_mut() = None);
    }
}

/// What a stopped writer panics with.
struct Stopped;

/// A pass that reuses its tables, staged and committed.
fn restamp_config(
    route: &mut Route,
    line: &[u8],
    inputs: &str,
    table_digest: &str,
    counts: &Counts,
) -> Result<(Head, Vec<String>), Error> {
    stage_restamp(route, line)?;
    pack_config(route, inputs, table_digest, counts)
}

/// Keeps a stop out of the test output: the panic hook prints every panic but a [`Stopped`] one.
fn quiet_stops() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let earlier = std::panic::take_hook();
        std::panic::set_hook(Box::new(move |panic| {
            if !panic.payload().is::<Stopped>() {
                earlier(panic);
            }
        }));
    });
}

/// Runs `pass` with the writer stopped at the `at`-th step it reaches, counted from 0, and returns whether it was stopped.
fn stopped_at(at: usize, pass: impl FnOnce()) -> bool {
    quiet_stops();
    let mut reached = 0;
    hook::set(move |_step| {
        if reached == at {
            std::panic::panic_any(Stopped);
        }
        reached += 1;
    });
    let outcome = catch_unwind(AssertUnwindSafe(pass));
    hook::clear();
    match outcome {
        Ok(()) => false,
        Err(panic) if panic.is::<Stopped>() => true,
        Err(panic) => resume_unwind(panic),
    }
}

/// The steps `pass` reaches, in order.
fn steps_of(pass: impl FnOnce()) -> Vec<Step> {
    let steps = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
    let seen = steps.clone();
    hook::set(move |step| seen.borrow_mut().push(step));
    pass();
    hook::clear();
    steps.take()
}

fn crate_directory() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

fn scratch(name: &str) -> PathBuf {
    let directory = crate_directory()
        .join("target/test-scratch/windows-parts")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("makeable");
    directory
}

fn fixture(name: &str) -> Value {
    let path = crate_directory()
        .join("tests/fixtures/windows-parts")
        .join(name);
    let text = std::fs::read_to_string(&path)
        .unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    let document: Value = serde_json::from_str(&text).expect("a fixture is JSON");
    assert_eq!(document["format"], "ams-windows-parts-fixture/1");
    document
}

fn text_of(value: &Value) -> &str {
    value
        .as_str()
        .unwrap_or_else(|| panic!("{value} is no string"))
}

fn count_of(value: &Value) -> u64 {
    value
        .as_u64()
        .unwrap_or_else(|| panic!("{value} is no count"))
}

fn sha256(bytes: &[u8]) -> String {
    hex(&sha2::Sha256::digest(bytes))
}

fn base64(text: &str) -> Vec<u8> {
    let mut bytes = Vec::new();
    let (mut held, mut bits) = (0u32, 0);
    for letter in text.bytes().filter(|letter| *letter != b'=') {
        let value = match letter {
            b'A'..=b'Z' => letter - b'A',
            b'a'..=b'z' => letter - b'a' + 26,
            b'0'..=b'9' => letter - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            other => panic!("{other} is no base64 letter"),
        };
        held = (held << 6) | u32::from(value);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            bytes.push((held >> bits) as u8);
            held &= (1 << bits) - 1;
        }
    }
    bytes
}

/// `normalized` in the fixture writer: a head's text with every `size` and `sha256` value replaced, the values that are of packed bytes.
fn normalized(text: &str) -> String {
    let mut out = String::new();
    for line in text.split_inclusive('\n') {
        let body = line.strip_suffix('\n').unwrap_or(line);
        let opening = ["\"size\": ", "\"sha256\": "]
            .into_iter()
            .find(|key| body.trim_start_matches(' ').starts_with(key));
        match opening {
            Some(key) => {
                let indent = body.len() - body.trim_start_matches(' ').len();
                out.push_str(&body[..indent + key.len()]);
                out.push_str("<packed>");
                if body.ends_with(',') {
                    out.push(',');
                }
                if line.ends_with('\n') {
                    out.push('\n');
                }
            }
            None => out.push_str(line),
        }
    }
    out
}

fn gunzip(raw: &[u8]) -> std::io::Result<Vec<u8>> {
    let mut unpacked = Vec::new();
    GzReader::new(raw).read_to_end(&mut unpacked)?;
    Ok(unpacked)
}

/// The header of the gzip member `raw` opens with, through its name when it has one, as the fixtures record it.
fn gzip_header(raw: &[u8]) -> Option<&[u8]> {
    if raw.len() < 10 || raw[..3] != [0x1f, 0x8b, 8] {
        return None;
    }
    match raw[3] {
        0 => Some(&raw[..10]),
        8 => raw[10..]
            .iter()
            .position(|byte| *byte == 0)
            .map(|end| &raw[..10 + end + 1]),
        _ => None,
    }
}

/// `describe` in the fixture writer: what a fixture records of one file.
fn describe(path: &Path) -> Value {
    let raw = std::fs::read(path).expect("readable");
    let name = path
        .file_name()
        .and_then(|name| name.to_str())
        .expect("a name");
    if name.ends_with(".head") {
        return json!({"kind": "head", "text": normalized(&String::from_utf8_lossy(&raw))});
    }
    if let Some(header) = gzip_header(&raw)
        && let Ok(unpacked) = gunzip(&raw)
    {
        return json!({"kind": "gzip", "header": hex(header), "size": unpacked.len(), "sha256": sha256(&unpacked)});
    }
    json!({"kind": "other", "size": raw.len(), "sha256": sha256(&raw)})
}

fn names(directory: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(directory)
        .expect("listable")
        .map(|entry| {
            entry
                .expect("listable")
                .file_name()
                .into_string()
                .expect("a name")
        })
        .collect();
    names.sort();
    names
}

fn class_of(error: &Error) -> &'static str {
    match error {
        Error::Head(_) => "HeadError",
        Error::Value(_) => "ValueError",
        Error::Io { .. } => "OSError",
    }
}

/// Makes one `before` change of a fixture, as the fixture writer's `apply` makes it.
fn apply(change: &Value, tables: &Path, cycle: &Path, run: Option<&str>, counts: &Counts) {
    let at = |key: &str| tables.join(text_of(&change[key]));
    match text_of(&change["op"]) {
        "write" => {
            std::fs::write(at("name"), base64(text_of(&change["base64"]))).expect("writable");
        }
        "corrupt" => {
            let path = at("name");
            let mut raw = std::fs::read(&path).expect("readable");
            match text_of(&change["how"]) {
                "delete" => return std::fs::remove_file(&path).expect("removable"),
                "flip" => *raw.last_mut().expect("a byte") ^= 1,
                "truncate" => raw.truncate(raw.len() - 1),
                "append" => raw.push(0),
                "retime" => raw[4] ^= 1,
                other => panic!("no corruption {other}"),
            }
            std::fs::write(&path, raw).expect("writable");
        }
        "replace_part" => {
            let data = base64(text_of(&change["base64"]));
            std::fs::write(at("name"), &data).expect("writable");
            let path = windows_head_path(tables, text_of(&change["config"]));
            let mut document: Value =
                serde_json::from_slice(&std::fs::read(&path).expect("readable")).expect("a head");
            let name = &change["name"];
            let mut patched = 0;
            let mut patch = |part: &mut Value| {
                if part["name"] == *name {
                    part["size"] = json!(data.len());
                    part["sha256"] = json!(sha256(&data));
                    patched += 1;
                }
            };
            patch(&mut document["base"]);
            for part in document["segments"].as_array_mut().expect("segments") {
                patch(part);
            }
            assert_eq!(patched, 1, "{name} is one part of its head");
            std::fs::write(&path, document.to_string()).expect("writable");
        }
        "head_text" => {
            let path = windows_head_path(tables, text_of(&change["config"]));
            std::fs::write(path, text_of(&change["text"])).expect("writable");
        }
        "claim" => {
            let holds = FoldClaims::new(cycle, run)
                .claim(text_of(&change["output"]), counts)
                .expect("claimable");
            assert_eq!(json!(holds), change["holds"], "{change}");
        }
        other => panic!("no change {other}"),
    }
}

/// The counts file read a phase at a time, as the fixture writer's `_CountsReader` reads it: a line keeps its figure only where it is no packed size and no head's length.
struct CountsReader {
    path: PathBuf,
    at: usize,
    phases: Vec<Value>,
}

impl CountsReader {
    fn new(path: &Path) -> Self {
        Self {
            path: path.to_owned(),
            at: std::fs::read(path).expect("readable").len(),
            phases: Vec::new(),
        }
    }

    fn phase(&mut self, name: &str) {
        let raw = std::fs::read(&self.path).expect("readable");
        let lines: Vec<String> = String::from_utf8_lossy(&raw[self.at..])
            .lines()
            .map(|line| {
                let outcome = line.split('\t').next().unwrap_or(line);
                if outcome == "rewritten" || name == "plan" || name == "before" {
                    line.to_owned()
                } else {
                    outcome.to_owned()
                }
            })
            .collect();
        self.at = raw.len();
        if !lines.is_empty() {
            self.phases.push(json!({"phase": name, "lines": lines}));
        }
    }
}

/// Holds this writer's packed bytes to its own golden, or rewrites the golden under `AMS_BLESS_GOLDEN`.
fn hold_packed(name: &str, packed: &BTreeMap<String, Value>) {
    let path = crate_directory()
        .join("tests/golden/windows-parts")
        .join(format!("{name}.json"));
    let text = serde_json::to_string_pretty(packed).expect("JSON") + "\n";
    if std::env::var_os("AMS_BLESS_GOLDEN").is_some() {
        std::fs::create_dir_all(path.parent().expect("a parent")).expect("makeable");
        std::fs::write(&path, text).expect("writable");
        return;
    }
    let held = std::fs::read_to_string(&path).unwrap_or_else(|error| {
        panic!("{}: {error}; AMS_BLESS_GOLDEN=1 writes it", path.display())
    });
    assert_eq!(
        held, text,
        "{name}: the packed bytes are not the golden's; AMS_BLESS_GOLDEN=1 rewrites it"
    );
}

/// Runs one fixture's passes through this writer and holds each to what was recorded of it, as the module docstring says.
fn sequence(name: &str) {
    let document = fixture(&format!("{name}.json"));
    let directory = scratch(name);
    let (tables, cycle, counts_path) = (
        directory.join("tables"),
        directory.join("cycle"),
        directory.join("counts"),
    );
    std::fs::create_dir_all(&tables).expect("makeable");
    std::fs::write(&counts_path, b"").expect("writable");
    let counts = Counts::at(&counts_path);
    let cap = usize::try_from(count_of(&document["cap"])).expect("a cap");
    let configs: Vec<&str> = document["configs"]
        .as_array()
        .expect("configurations")
        .iter()
        .map(text_of)
        .collect();
    let mut packed: BTreeMap<String, Value> = BTreeMap::new();
    let mut packed_before: BTreeMap<String, Value> = BTreeMap::new();
    for (number, pass) in document["passes"]
        .as_array()
        .expect("passes")
        .iter()
        .enumerate()
    {
        let label = format!("{name}, pass {number} ({})", text_of(&pass["label"]));
        let run = pass["run"].as_str();
        let expect = &pass["expect"];
        let entries = pass["configs"].as_array().expect("entries");
        let mut reader = CountsReader::new(&counts_path);
        for change in pass["before"].as_array().expect("changes") {
            apply(change, &tables, &cycle, run, &counts);
        }
        reader.phase("before");
        let mut removed: BTreeMap<&str, Vec<String>> =
            configs.iter().map(|config| (*config, Vec::new())).collect();
        if text_of(&pass["kind"]) == "restamp" {
            for (entry, config) in entries.iter().zip(&configs) {
                let inputs = text_of(&entry["inputs"]);
                let (head, line) = read_head_line(&tables, config).expect("a head line");
                let stamped = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
                let digest = text_of(&head.stamps[TABLE_DIGEST_STAMP]).to_owned();
                assert_eq!(json!(digest), entry["digest"], "{label}");
                let line = restamped_head_line(&line, config, &stamped, inputs).expect("a line");
                let mut route = restamped(config, &tables, head).expect("a route");
                let (_, gone) =
                    restamp_config(&mut route, &line, inputs, &digest, &counts).expect("committed");
                removed.insert(config, gone);
                reader.phase(&format!("commit:{config}"));
            }
        } else {
            let mut claims = FoldClaims::new(&cycle, run);
            let mut routes: Vec<Route> = configs
                .iter()
                .map(|config| route_of(&tables, config).expect("a route"))
                .collect();
            claim_folds(&mut routes, &mut claims, cap, &counts).expect("claimed");
            reader.phase("plan");
            let found: Vec<Value> = routes
                .iter()
                .map(|route| {
                    json!({
                        "config": route.config,
                        "route": route.kind.name(),
                        "reason": route.reason.map_or("", BaseReason::name),
                        "forced": route.forced,
                    })
                })
                .collect();
            assert_eq!(json!(found), expect["routes"], "{label}");
            let mut taken = Vec::new();
            for (entry, route) in entries.iter().zip(&mut routes) {
                let config = route.config.clone();
                let payload = text_of(
                    &entry[if route.kind == RouteKind::Base {
                        "whole"
                    } else {
                        "delta"
                    }],
                );
                let outcome = take_windows(&mut Cursor::new(payload.as_bytes()), route, &counts);
                reader.phase(&format!("take:{config}"));
                match outcome {
                    Ok(kept) => {
                        assert_eq!(
                            kept.head,
                            payload
                                .split_inclusive('\n')
                                .next()
                                .unwrap_or("")
                                .as_bytes(),
                            "{label}"
                        );
                        taken.push(json!({"config": config, "received": kept.received}));
                    }
                    Err(error) => {
                        taken.push(json!({"config": config, "class": class_of(&error), "message": error.to_string()}));
                        break;
                    }
                }
            }
            assert_eq!(json!(taken), expect["taken"], "{label}");
            if pass["abort"] == json!(true) {
                for route in &mut routes {
                    route.discard().expect("discarded");
                }
            } else {
                for ((entry, route), config) in entries.iter().zip(&mut routes).zip(&configs) {
                    let (head, gone) = pack_config(
                        route,
                        text_of(&entry["inputs"]),
                        text_of(&entry["digest"]),
                        &counts,
                    )
                    .expect("committed");
                    assert_eq!(
                        read_head(&tables, &head.output).expect("a head"),
                        Some(head)
                    );
                    removed.insert(config, gone);
                    reader.phase(&format!("commit:{config}"));
                    route.close();
                }
            }
        }
        assert_eq!(json!(removed), expect["removed"], "{label}");
        let mut head_lines = BTreeMap::new();
        for config in &configs {
            if windows_head_path(&tables, config).exists() {
                let (head, line) = read_head_line(&tables, config).expect("a head line");
                head_lines.insert(*config, String::from_utf8(line).expect("text"));
                // What a fixture leaves out is true of the files: every part is the size and the SHA-256 its head records.
                open_parts(&tables, &head, true).expect("every part is the one its head records");
            }
        }
        assert_eq!(json!(head_lines), expect["head_lines"], "{label}");
        let found = names(&tables);
        let expected: Vec<&String> = expect["files"].as_object().expect("files").keys().collect();
        assert_eq!(found.iter().collect::<Vec<_>>(), expected, "{label}");
        let mut packed_now = BTreeMap::new();
        for file in &found {
            let described = describe(&tables.join(file));
            assert_eq!(described, expect["files"][file], "{label}: {file}");
            if described["kind"] == "gzip" {
                let raw = std::fs::read(tables.join(file)).expect("readable");
                packed_now.insert(
                    file.clone(),
                    json!({"size": raw.len(), "sha256": sha256(&raw)}),
                );
            }
        }
        for (file, record) in &packed_now {
            if packed_before.get(file) != Some(record) {
                packed.insert(format!("pass {number:02}: {file}"), record.clone());
            }
        }
        packed_before = packed_now;
        let claim = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).ok();
        assert_eq!(json!(claim), expect["claim"], "{label}");
        assert_eq!(json!(reader.phases), expect["counts"], "{label}");
    }
    hold_packed(name, &packed);
}

#[test]
fn a_first_build_and_a_head_alone_are_the_python_writer_s() {
    sequence("first-build");
}

#[test]
fn segments_are_the_python_writer_s() {
    sequence("segments");
}

#[test]
fn a_fold_when_due_is_the_python_writer_s() {
    sequence("fold-due");
}

#[test]
fn a_fold_at_its_overrun_is_the_python_writer_s() {
    sequence("overrun");
}

#[test]
fn a_part_or_a_head_that_does_not_read_routes_as_the_python_writer_routes_it() {
    sequence("unusable");
}

#[test]
fn what_a_failed_pass_left_is_removed_as_the_python_writer_removes_it() {
    sequence("leftovers");
}

#[test]
fn a_re_stamp_is_the_python_writer_s() {
    sequence("restamp");
}

#[test]
fn a_pass_given_up_leaves_what_the_python_writer_leaves() {
    sequence("given-up");
}

#[test]
fn the_configuration_with_the_most_segments_folds_as_the_python_writer_folds_it() {
    sequence("most-segments");
}

/// Every fixture the writer wrote is run by a test above, so a sequence added there cannot go unread here.
#[test]
fn every_sequence_has_its_test() {
    let mut found = names(&crate_directory().join("tests/fixtures/windows-parts"));
    found.sort();
    assert_eq!(
        found,
        [
            "first-build.json",
            "fold-due.json",
            "given-up.json",
            "leftovers.json",
            "most-segments.json",
            "overrun.json",
            "refusals.json",
            "restamp.json",
            "segments.json",
            "unusable.json",
        ]
    );
}

/// The constants, the names and the texts are the ones in `refusals.json`, recorded from Python modules that wrote these files. The Python readers hold the ones a reader needs; the others, the fold claim's name among them, are the writer's alone.
#[test]
fn the_constants_and_the_names_are_the_python_modules() {
    let document = fixture("refusals.json");
    let constants = &document["constants"];
    assert_eq!(
        *constants,
        json!({
            "HEAD_FORMAT": HEAD_FORMAT,
            "SEGMENT_FORMAT": SEGMENT_FORMAT,
            "MERGE_KEY": MERGE_KEY,
            "SEGMENT_CAP": SEGMENT_CAP,
            "FOLD_OVERRUN": FOLD_OVERRUN,
            "CYCLE_RUN_ENV": CYCLE_RUN_ENV,
            "OUTPUT_COUNTS_ENV": OUTPUT_COUNTS_ENV,
            "STAGING_SUFFIX": STAGING_SUFFIX,
            "FOLD_CLAIM_NAME": FOLD_CLAIM_NAME,
            "WINDOWS_FORMAT": WINDOWS_FORMAT,
            "WINDOWS_COLUMNS": WINDOWS_COLUMNS,
            "WINDOWS_COLUMN_LINE": String::from_utf8_lossy(WINDOWS_COLUMN_LINE),
            "WINDOWS_MARKER": String::from_utf8_lossy(WINDOWS_MARKER),
            "INPUTS_STAMP": INPUTS_STAMP,
            "TABLE_DIGEST_STAMP": TABLE_DIGEST_STAMP,
            "HEAD_FILE_STAMP": HEAD_FILE_STAMP,
            "HEAD_FILE_STAGING_SUFFIX": HEAD_FILE_STAGING_SUFFIX,
            "outcomes": [Outcome::Changed.name(), Outcome::Written.name(), Outcome::Kept.name(), "rewritten"],
            "routes": [RouteKind::Segment.name(), RouteKind::Base.name()],
        })
    );
    assert_eq!(
        WINDOWS_MARKER,
        format!("# {WINDOWS_FORMAT}\t").as_bytes(),
        "the marker is the format's"
    );
    assert_eq!(
        WINDOWS_COLUMN_LINE,
        (WINDOWS_COLUMNS.join("\t") + "\n").as_bytes(),
        "the column line is the columns'"
    );
    let directory = Path::new("tables");
    let name_of = |path: PathBuf| {
        path.file_name()
            .expect("a name")
            .to_str()
            .expect("text")
            .to_owned()
    };
    for case in document["names"].as_array().expect("names") {
        let config = text_of(&case["config"]);
        let generation = count_of(&case["generation"]);
        let number = usize::try_from(count_of(&case["number"])).expect("a number");
        let output = windows_output(config);
        assert_eq!(json!(output), case["output"]);
        assert_eq!(json!(head_name(&output)), case["head"]);
        assert_eq!(json!(name_of(head_path(directory, &output))), case["head"]);
        assert_eq!(
            json!(name_of(windows_head_path(directory, config))),
            case["head"]
        );
        assert_eq!(json!(base_name(&output, generation)), case["base"]);
        assert_eq!(
            json!(segment_name(&output, generation, number)),
            case["segment"]
        );
        assert_eq!(
            json!(name_of(windows_head_file(directory, config))),
            case["head_file"]
        );
        assert_eq!(
            json!(name_of(head_file_staging(directory, config))),
            case["head_file_staging"]
        );
        let header = segment_header(&output, generation, number, MERGE_KEY).expect("a header");
        assert_eq!(
            json!(String::from_utf8(header.clone()).expect("text")),
            case["segment_header"]
        );
        check_segment_header(&header, &output, generation, number, MERGE_KEY)
            .expect("a segment's own header passes its check");
        assert_eq!(
            json!(claim_text(text_of(&case["run"]), &output)),
            case["claim"]
        );
    }
}

/// What a case of the refusals fixture expects of `answer`: the value it records, or a refusal of its class with its message, whole or, where the message ends in a parser's own words, up to them.
fn hold_answer(case: &Value, answer: Result<Value, Error>) {
    let label = &case["label"];
    match answer {
        Ok(value) => assert_eq!(value, case["value"], "{label}"),
        Err(error) => {
            assert_eq!(json!(class_of(&error)), case["class"], "{label}: {error}");
            let message = text_of(&case["message"]);
            if case["prefix"] == json!(true) {
                assert!(error.to_string().starts_with(message), "{label}: {error}");
            } else {
                assert_eq!(error.to_string(), message, "{label}");
            }
        }
    }
}

/// The readers refuse what the Python readers refuse, in their words, and take what they take.
#[test]
fn the_refusals_are_the_python_readers() {
    let document = fixture("refusals.json");
    let cases = |key: &str| document[key].as_array().expect("cases").clone();
    for case in cases("parse_head") {
        let answer = parse_head(text_of(&case["raw"]).as_bytes(), text_of(&case["output"]))
            .and_then(|head| Ok(json!(normalized(&head.document()?))));
        hold_answer(&case, answer);
    }
    for case in cases("check_segment_header") {
        let answer = check_segment_header(
            text_of(&case["line"]).as_bytes(),
            text_of(&case["output"]),
            count_of(&case["generation"]),
            usize::try_from(count_of(&case["number"])).expect("a number"),
            text_of(&case["merge"]),
        )
        .map(|()| Value::Null);
        hold_answer(&case, answer);
    }
    for case in cases("restamped_head_line") {
        let answer = restamped_head_line(
            text_of(&case["line"]).as_bytes(),
            text_of(&case["config"]),
            text_of(&case["stamped"]),
            text_of(&case["inputs"]),
        )
        .map(|line| json!(String::from_utf8(line).expect("text")));
        hold_answer(&case, answer);
    }
    for case in cases("check_windows_header") {
        let text = match case["filler"].as_object() {
            Some(filler) => format!(
                "{}{}{}",
                text_of(&filler["before"]),
                text_of(&filler["letter"])
                    .repeat(usize::try_from(count_of(&filler["count"])).expect("a count")),
                text_of(&filler["after"])
            ),
            None => text_of(&case["text"]).to_owned(),
        };
        assert_eq!(
            json!(sha256(text.as_bytes())),
            case["sha256"],
            "{}",
            case["label"]
        );
        // A reader of a few bytes a read, so a line is skipped across many of them.
        let mut stream = BufReader::with_capacity(7, text.as_bytes());
        let answer = check_windows_header(&mut stream, text_of(&case["name"])).map(|()| {
            let mut rest = String::new();
            stream.read_to_string(&mut rest).expect("text");
            json!(rest)
        });
        hold_answer(&case, answer);
    }
    for case in cases("stricter") {
        let refusal = parse_head(text_of(&case["raw"]).as_bytes(), "rows.tsv.gz")
            .expect_err("this reader refuses it");
        assert!(matches!(refusal, Error::Head(_)), "{}", case["label"]);
        assert!(
            refusal.to_string().contains(text_of(&case["refusal"])),
            "{}: {refusal}",
            case["label"]
        );
    }
}

fn part(name: String, rows_bytes: u64) -> Part {
    Part {
        name,
        size: 1,
        sha256: String::new(),
        rows: 1,
        rows_bytes,
    }
}

/// The fold is due, and forced, where the recorded cases say it is.
#[test]
fn the_fold_is_due_where_the_python_says() {
    let document = fixture("refusals.json");
    let output = "rows.tsv.gz";
    for case in document["fold"].as_array().expect("cases") {
        let segments = usize::try_from(count_of(&case["segments"])).expect("a count");
        let head = Head {
            output: output.to_owned(),
            generation: 2,
            content: 5,
            stamps: Map::new(),
            base: part(base_name(output, 2), count_of(&case["base_rows_bytes"])),
            segments: (1..=segments)
                .map(|number| {
                    part(
                        segment_name(output, 2, number),
                        count_of(&case["segment_rows_bytes"]),
                    )
                })
                .collect(),
            merge: MERGE_KEY.to_owned(),
        };
        let cap = case["cap"]
            .as_u64()
            .map_or(SEGMENT_CAP, |cap| usize::try_from(cap).expect("a cap"));
        assert_eq!(json!(fold_due(&head, cap)), case["due"], "{case}");
        assert_eq!(json!(fold_forced(&head, cap)), case["forced"], "{case}");
        assert_eq!(
            head.segment_rows_bytes(),
            count_of(&case["segment_rows_bytes"]) * segments as u64
        );
    }
}

/// A table as the tests here write one: each key's outcome.
type Table = BTreeMap<u32, &'static str>;

fn table(keys: std::ops::Range<u32>, outcome: &'static str) -> Table {
    keys.map(|key| (key, outcome)).collect()
}

fn key(number: u32) -> String {
    format!("qs{number:03}\t#EDGE\tqsIt\t-\t-\t-")
}

fn head_line(config: &str, inputs: &str, rows: &Table) -> Vec<u8> {
    format!(
            "# ams-windows/3\t{{\"config\":\"{config}\",\"inputs\":\"{inputs}\",\"cells\":[],\"rows\":{}}}\n",
            rows.len()
        )
        .into_bytes()
}

/// The payload the kernel writes for a base: the head line, the column line and every row in key order.
fn whole(config: &str, inputs: &str, rows: &Table) -> Vec<u8> {
    let mut payload = head_line(config, inputs, rows);
    payload.extend_from_slice(WINDOWS_COLUMN_LINE);
    for (number, outcome) in rows {
        payload.extend_from_slice(format!("{}\tout.{outcome}\n", key(*number)).as_bytes());
    }
    payload
}

fn rows_of(rows: &Table) -> BTreeMap<String, String> {
    rows.iter()
        .map(|(number, outcome)| (key(*number), format!("out.{outcome}")))
        .collect()
}

/// What a reader finds of one configuration: the stamp its head carries, and its rows, the base's merged by key with every segment's, each part held to its head's size and SHA-256 and each segment to its header. `None` with no head. It panics where a reader would refuse: a head that does not parse, or a head that lists a part that is missing, cut short or another's.
fn observed(directory: &Path, config: &str) -> Option<(String, BTreeMap<String, String>)> {
    let output = windows_output(config);
    let head = read_head(directory, &output).expect("a head that parses")?;
    let opened = open_parts(directory, &head, true).expect("a head lists only whole parts");
    let mut rows = BTreeMap::new();
    for (number, handle) in opened.handles.iter().enumerate() {
        let mut text = String::new();
        GzReader::new(handle)
            .read_to_string(&mut text)
            .expect("a part unpacks");
        let mut lines = text.split_inclusive('\n');
        if number == 0 {
            assert!(
                lines
                    .next()
                    .expect("a head line")
                    .starts_with("# ams-windows/3\t")
            );
            assert_eq!(
                lines.next().expect("a column line").as_bytes(),
                WINDOWS_COLUMN_LINE
            );
            for line in lines {
                let (key, outcome) = line
                    .trim_end_matches('\n')
                    .rsplit_once('\t')
                    .expect("a row");
                rows.insert(key.to_owned(), outcome.to_owned());
            }
        } else {
            let header = lines.next().expect("a header line");
            check_segment_header(
                header.as_bytes(),
                &output,
                head.generation,
                number,
                MERGE_KEY,
            )
            .expect("a segment's header names its place");
            for line in lines {
                let line = line.trim_end_matches('\n');
                if let Some(key) = line.strip_prefix("-\t") {
                    rows.remove(key);
                } else {
                    let row = line.strip_prefix("+\t").expect("an upsert or a tombstone");
                    let (key, outcome) = row.rsplit_once('\t').expect("a row");
                    rows.insert(key.to_owned(), outcome.to_owned());
                }
            }
        }
    }
    let stamp = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
    Some((stamp, rows))
}

const CONFIG: &str = "default";

/// The cycle's run a pass is a process of, or none outside a cycle.
type Run = Option<&'static str>;

/// The payload the kernel writes for `route` toward `rows`: the whole table for a base, and for a segment the rows that differ from the ones on disk.
fn payload_for(route: &Route, directory: &Path, inputs: &str, rows: &Table) -> Vec<u8> {
    if route.kind == RouteKind::Base {
        return whole(CONFIG, inputs, rows);
    }
    let held = observed(directory, CONFIG).expect("a prior head").1;
    let mut payload = head_line(CONFIG, inputs, rows);
    let target = rows_of(rows);
    let keys: std::collections::BTreeSet<&String> = held.keys().chain(target.keys()).collect();
    for key in keys {
        match target.get(key) {
            None => payload.extend_from_slice(format!("-\t{key}\n").as_bytes()),
            Some(outcome) if held.get(key) != Some(outcome) => {
                payload.extend_from_slice(format!("+\t{key}\t{outcome}\n").as_bytes());
            }
            Some(_) => {}
        }
    }
    payload
}

/// One configuration's route for a pass under `run`, its fold claimed if it is due.
fn planned(directory: &Path, run: Run) -> Route {
    let mut routes = vec![route_of(directory, CONFIG).expect("a route")];
    let mut claims = FoldClaims::new(&directory.join("cycle"), run);
    claim_folds(&mut routes, &mut claims, SEGMENT_CAP, &Counts::default()).expect("claimed");
    routes.remove(0)
}

fn digest_of(rows: &Table) -> String {
    format!("digest of {}", rows.len())
}

/// One uninterrupted or stopped pass of one configuration toward `rows` under `inputs`, as a driver runs it: the route, the fold's claim, the payload the kernel writes for that route over the rows on disk, and the commit.
fn build_pass(directory: &Path, inputs: &str, rows: &Table, run: Run) {
    let counts = Counts::default();
    let mut route = planned(directory, run);
    let payload = payload_for(&route, directory, inputs, rows);
    take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
    pack_config(&mut route, inputs, &digest_of(rows), &counts).expect("committed");
}

/// One pass given up once its payload is read, as a driver gives up a pass whose kernel failed: the route, the payload, and the discard.
fn given_up_pass(directory: &Path, inputs: &str, rows: &Table, run: Run) {
    let mut route = planned(directory, run);
    let payload = payload_for(&route, directory, inputs, rows);
    take_windows(&mut Cursor::new(payload), &mut route, &Counts::default()).expect("taken");
    assert!(route.part.is_some() && route.staged.is_some());
    route.discard().expect("discarded");
}

/// One re-stamp of one configuration, as a pass that reuses its tables runs it; false when the head line does not read, where a driver runs the kernel instead.
fn restamp_pass(directory: &Path, inputs: &str) -> bool {
    let Ok((head, line)) = read_head_line(directory, CONFIG) else {
        return false;
    };
    let stamped = text_of(&head.stamps[INPUTS_STAMP]).to_owned();
    let digest = text_of(&head.stamps[TABLE_DIGEST_STAMP]).to_owned();
    let line = restamped_head_line(&line, CONFIG, &stamped, inputs).expect("a line");
    let mut route = restamped(CONFIG, directory, head).expect("a route");
    restamp_config(&mut route, &line, inputs, &digest, &Counts::default()).expect("committed");
    true
}

/// A pass the stop tests take a writer through: how the directory is prepared, the pass itself, the rows and the stamp it ends at, the run the stopped pass is a process of, and the runs the pass after it is tried under, each in a directory of its own.
struct Scenario {
    name: &'static str,
    prepare: fn(&Path),
    pass: fn(&Path, Run),
    rows: Table,
    inputs: &'static str,
    run: Run,
    next: &'static [Run],
}

fn grown() -> Table {
    let mut rows = table(0..9, "a");
    rows.insert(3, "c");
    rows.remove(&5);
    rows.insert(12, "c");
    rows
}

/// A segment of six rows over a base of three, so the fold is due.
fn fold_due_tables(directory: &Path) {
    build_pass(directory, "fp-0", &table(0..3, "a"), None);
    build_pass(directory, "fp-1", &table(0..9, "a"), None);
}

fn scenarios() -> Vec<Scenario> {
    vec![
        Scenario {
            name: "first",
            prepare: |_| {},
            pass: |directory, run| build_pass(directory, "fp-2", &table(0..9, "a"), run),
            rows: table(0..9, "a"),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            name: "segment",
            prepare: |directory| {
                build_pass(directory, "fp-1", &table(0..9, "a"), None);
                // What a killed pass leaves, which this one removes before it writes: two staging files and two parts no head lists.
                let output = windows_output(CONFIG);
                for stray in [
                    format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1)),
                    format!("{}{STAGING_SUFFIX}", head_name(&output)),
                    segment_name(&output, 0, 4),
                    base_name(&output, 3),
                ] {
                    std::fs::write(directory.join(stray), b"left by a killed pass")
                        .expect("writable");
                }
            },
            pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
            rows: grown(),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            name: "head-alone",
            prepare: |directory| build_pass(directory, "fp-1", &table(0..9, "a"), None),
            pass: |directory, run| build_pass(directory, "fp-2", &table(0..9, "a"), run),
            rows: table(0..9, "a"),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            name: "fold",
            prepare: fold_due_tables,
            pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
            rows: grown(),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            // The fold under a cycle's run, whose claim is files in the cycle's directory: the pass after a stop is a process of the same run, or of the next.
            name: "fold-under-a-run",
            prepare: fold_due_tables,
            pass: |directory, run| build_pass(directory, "fp-2", &grown(), run),
            rows: grown(),
            inputs: "fp-2",
            run: Some("run-1"),
            next: &[Some("run-1"), Some("run-2")],
        },
        Scenario {
            name: "unusable",
            prepare: |directory| {
                let mut rows = table(0..9, "a");
                build_pass(directory, "fp-0", &rows, None);
                rows.insert(3, "b");
                build_pass(directory, "fp-1", &rows, None);
            },
            pass: |directory, run| {
                // The segment is not the one its head records by the time the pass looks.
                let segment = directory.join(segment_name(&windows_output(CONFIG), 0, 1));
                if segment.exists() {
                    std::fs::write(&segment, b"damaged").expect("writable");
                }
                build_pass(directory, "fp-2", &grown(), run);
            },
            rows: grown(),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            name: "restamp",
            prepare: |directory| {
                build_pass(directory, "fp-0", &table(0..9, "a"), None);
                build_pass(directory, "fp-1", &grown(), None);
            },
            pass: |directory, run| {
                if !restamp_pass(directory, "fp-2") {
                    build_pass(directory, "fp-2", &grown(), run);
                }
            },
            rows: grown(),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
        Scenario {
            // A pass given up after its segment is written, whose discard deletes the staged head file and the segment, and then the pass again.
            name: "given-up",
            prepare: |directory| build_pass(directory, "fp-1", &table(0..9, "a"), None),
            pass: |directory, run| {
                given_up_pass(directory, "fp-x", &table(0..4, "z"), run);
                build_pass(directory, "fp-2", &grown(), run);
            },
            rows: grown(),
            inputs: "fp-2",
            run: None,
            next: &[None],
        },
    ]
}

/// A writer stopped between any two changes of a pass leaves a head that lists only whole parts, the previous one with its rows or the new one with its own, never a mixture; the head file reads as the one of the head in place but between its own rename and the head's, where it is refused as never committed; and the next pass, of the same run or of another, ends where an uninterrupted one does, leaves nothing else in the directory, and, where it folds under a run, leaves the claim record naming that run's holder.
#[test]
fn a_writer_stopped_at_any_step_leaves_the_previous_generation_or_the_new_one() {
    let mut stops = 0;
    for scenario in scenarios() {
        let name = scenario.name;
        let reference = scratch(&format!("stop-{name}-reference"));
        (scenario.prepare)(&reference);
        let previous = observed(&reference, CONFIG);
        let previous_line = read_head_line(&reference, CONFIG)
            .ok()
            .map(|(_, line)| line);
        let steps = steps_of(|| (scenario.pass)(&reference, scenario.run));
        let finished = observed(&reference, CONFIG).expect("a committed head");
        assert_eq!(
            finished,
            (scenario.inputs.to_owned(), rows_of(&scenario.rows)),
            "{name}"
        );
        let finished_line = read_head_line(&reference, CONFIG).expect("a head line").1;
        assert_eq!(
            finished_line,
            head_line(CONFIG, scenario.inputs, &scenario.rows),
            "{name}"
        );
        let left: Vec<String> = names(&reference)
            .into_iter()
            .filter(|file| file != "cycle")
            .collect();
        let committed = steps
            .iter()
            .position(|step| *step == Step::HeadRenamed)
            .unwrap_or_else(|| panic!("{name} reaches its commit point: {steps:?}"));
        let head_file_moved = steps
            .iter()
            .position(|step| *step == Step::HeadFileRenamed)
            .expect("the head file is renamed before the head");
        assert_eq!(
            head_file_moved + 1,
            committed,
            "{name}: the two renames follow each other: {steps:?}"
        );
        assert!(
            steps[..committed]
                .iter()
                .all(|step| *step != Step::SupersededRemoved),
            "{name}: nothing a head lists is deleted before the head that replaces it is in place"
        );
        for (at, step) in steps.iter().enumerate() {
            for (turn, next) in scenario.next.iter().enumerate() {
                let label =
                    format!("{name}, stopped at step {at} ({step:?}), then a pass of {next:?}");
                let directory = scratch(&format!("stop-{name}-{at}-{turn}"));
                (scenario.prepare)(&directory);
                assert!(
                    stopped_at(at, || (scenario.pass)(&directory, scenario.run)),
                    "{label}"
                );
                stops += 1;
                // A reader of the rows finds one generation whole.
                if at >= committed {
                    assert_eq!(
                        observed(&directory, CONFIG).as_ref(),
                        Some(&finished),
                        "{label}"
                    );
                } else if name == "unusable" {
                    // Before the commit the head in place is the previous one, which lists the segment the scenario damaged: a reader refuses that part, as it does with no writer at all, and the writer has changed nothing a head lists.
                    let head = windows_head(&directory, CONFIG).expect("the previous head");
                    assert_eq!(text_of(&head.stamps[INPUTS_STAMP]), "fp-1", "{label}");
                    let refused =
                        open_parts(&directory, &head, false).expect_err("a damaged segment");
                    assert!(matches!(refused, Error::Head(_)), "{label}: {refused}");
                    assert_eq!(
                        file_sha256(&directory.join(&head.base.name)).expect("a base"),
                        head.base.sha256,
                        "{label}"
                    );
                } else {
                    assert_eq!(observed(&directory, CONFIG), previous, "{label}");
                }
                // A reader of the head file finds the one its head records, or refuses it in the one window.
                let line = read_head_line(&directory, CONFIG);
                if at >= committed {
                    assert_eq!(line.expect("a head line").1, finished_line, "{label}");
                } else if at >= head_file_moved {
                    let refusal = line.expect_err("a head file its head does not record");
                    if previous.is_some() {
                        assert!(matches!(refusal, Error::Value(_)), "{label}: {refusal}");
                        assert!(
                            refusal.to_string().contains("never committed"),
                            "{label}: {refusal}"
                        );
                    } else {
                        assert!(refusal.is_missing(), "{label}: {refusal}");
                    }
                } else {
                    match (&previous_line, line) {
                        (Some(previous), Ok((_, line))) => {
                            assert_eq!(&line, previous, "{label}");
                        }
                        (None, Err(refusal)) => {
                            assert!(refusal.is_missing(), "{label}: {refusal}");
                        }
                        (_, other) => panic!("{label}: {:?}", other.map(|(_, line)| line)),
                    }
                }
                // The next pass ends where an uninterrupted one does.
                (scenario.pass)(&directory, *next);
                assert_eq!(
                    observed(&directory, CONFIG).as_ref(),
                    Some(&finished),
                    "{label}"
                );
                assert_eq!(
                    read_head_line(&directory, CONFIG).expect("a head line").1,
                    finished_line,
                    "{label}"
                );
                let listed: Vec<String> = names(&directory)
                    .into_iter()
                    .filter(|file| file != "cycle")
                    .collect();
                let head = windows_head(&directory, CONFIG).expect("a head");
                let mut expected: Vec<String> =
                    head.parts().map(|part| part.name.clone()).collect();
                expected.push(head_name(&head.output));
                expected.push(format!("windows-{CONFIG}.head.json.gz"));
                expected.sort();
                assert_eq!(
                    listed, expected,
                    "{label}: the next pass leaves nothing but the head, its head file and its parts"
                );
                if at < committed {
                    assert_eq!(listed, left, "{label}");
                }
                // Where the next pass folds under a run, the record names that run's holder, whoever made the run's claim and however far it got.
                if let Some(run) = next
                    && at < committed
                {
                    let cycle = directory.join("cycle");
                    assert_eq!(
                        std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).ok(),
                        Some(claim_text(run, &head.output)),
                        "{label}"
                    );
                    let claims: Vec<String> = names(&cycle)
                        .into_iter()
                        .filter(|file| *file == run_claim_name(run))
                        .collect();
                    assert_eq!(claims.len(), 1, "{label}: the run's claim is one file");
                }
            }
        }
    }
    assert!(stops >= 80, "the scenarios reach {stops} steps");
}

/// Every step a pass can reach is reached by some scenario, so none goes unstopped.
#[test]
fn the_scenarios_reach_every_step_of_a_pass() {
    let mut reached = Vec::new();
    for scenario in scenarios() {
        let directory = scratch(&format!("steps-{}", scenario.name));
        (scenario.prepare)(&directory);
        reached.extend(steps_of(|| (scenario.pass)(&directory, scenario.run)));
    }
    for step in [
        Step::StagingRemoved,
        Step::UnlistedRemoved,
        Step::ClaimRead,
        Step::ClaimOffered,
        Step::ClaimLinked,
        Step::ClaimRecordStaged,
        Step::ClaimRecorded,
        Step::HeadFileStaging,
        Step::HeadFileStaged,
        Step::PartStaging,
        Step::PartFilled,
        Step::PartRenamed,
        Step::HeadStaged,
        Step::HeadFileRenamed,
        Step::HeadRenamed,
        Step::SupersededRemoved,
        Step::Discarded,
    ] {
        assert!(reached.contains(&step), "{step:?}");
    }
}

/// A route whose head is in place discards nothing that head lists, whether its commit ended well or failed after the commit point: here a directory under an unlisted part's name, which the commit cannot delete once the head is renamed.
#[test]
fn a_committed_route_discards_nothing_its_head_lists() {
    let rows = grown();
    let expected = Some(("fp-2".to_owned(), rows_of(&rows)));
    let counts = Counts::default();
    let directory = scratch("discard-committed");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let mut route = planned(&directory, None);
    let payload = payload_for(&route, &directory, "fp-2", &rows);
    take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
    let (head, _) = pack_config(&mut route, "fp-2", &digest_of(&rows), &counts).expect("committed");
    assert_eq!(head.segments.len(), 1, "the pass committed a segment");
    assert_eq!(route.committed.as_ref(), Some(&head));
    let left = names(&directory);
    assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
    assert_eq!(names(&directory), left);
    assert_eq!(observed(&directory, CONFIG), expected);
    // A committed route writes no more: another payload would be renamed over the segment its head lists.
    let committed = "default: the pass has committed its head and writes no more";
    let payload = whole(CONFIG, "fp-3", &table(0..2, "z"));
    let refusal =
        take_windows(&mut Cursor::new(payload), &mut route, &counts).expect_err("refused");
    assert!(matches!(refusal, Error::Value(_)));
    assert_eq!(refusal.to_string(), committed);
    let line = head_line(CONFIG, "fp-3", &rows);
    assert_eq!(
        restamp_config(&mut route, &line, "fp-3", "a digest", &counts)
            .expect_err("refused")
            .to_string(),
        committed
    );
    assert_eq!(
        pack_config(&mut route, "fp-3", "a digest", &counts)
            .expect_err("refused")
            .to_string(),
        committed
    );
    assert_eq!(names(&directory), left);
    assert_eq!(observed(&directory, CONFIG), expected);

    let directory = scratch("discard-after-the-commit-point");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let mut route = planned(&directory, None);
    let payload = payload_for(&route, &directory, "fp-2", &rows);
    take_windows(&mut Cursor::new(payload), &mut route, &counts).expect("taken");
    let blocked = directory.join(base_name(&windows_output(CONFIG), 7));
    std::fs::create_dir(&blocked).expect("makeable");
    let refusal = pack_config(&mut route, "fp-2", &digest_of(&rows), &counts)
        .expect_err("a directory under a part's name is not deleted");
    assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
    assert!(
        route.committed.is_some(),
        "the head was in place before the removal failed"
    );
    route.discard().expect("discarded");
    assert_eq!(observed(&directory, CONFIG), expected);
    assert_eq!(
        read_head_line(&directory, CONFIG).expect("a head line").1,
        head_line(CONFIG, "fp-2", &rows)
    );
    std::fs::remove_dir(&blocked).expect("removable");
    build_pass(&directory, "fp-3", &rows, None);
    assert_eq!(
        observed(&directory, CONFIG),
        Some(("fp-3".to_owned(), rows_of(&rows)))
    );
}

/// Stops `pass` the first time it reaches `step`, and returns whether it was stopped.
fn stopped_on(step: Step, pass: impl FnOnce()) -> bool {
    quiet_stops();
    hook::set(move |reached| {
        if reached == step {
            std::panic::panic_any(Stopped);
        }
    });
    let outcome = catch_unwind(AssertUnwindSafe(pass));
    hook::clear();
    match outcome {
        Ok(()) => false,
        Err(panic) if panic.is::<Stopped>() => true,
        Err(panic) => resume_unwind(panic),
    }
}

const HOLDER: &str = "windows-default.tsv.gz";

/// What a reader of the claim record finds at a step of run-1's claims over run-0's record: the record whole, run-0's or naming run-1's holder, never empty and never missing.
fn whole_record(cycle: &Path) {
    let text = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME))
        .expect("the record is there at every step");
    let record: Value = serde_json::from_str(&text).expect("the record is whole at every step");
    if record["run"] != "run-0" {
        assert_eq!(text, claim_text("run-1", HOLDER));
    }
}

/// Claims run-1's fold for `output` in `cycle`, and when the claim has staged the record, runs `then` before it renames it; a reader looks at the record at every step either reaches.
fn claim_with(cycle: &Path, output: &str, mut then: impl FnMut() + 'static) -> bool {
    let observed = cycle.to_owned();
    hook::set(move |step| {
        whole_record(&observed);
        if step == Step::ClaimRecordStaged {
            let inner = observed.clone();
            hook::set(move |_| whole_record(&inner));
            then();
            hook::clear();
            whole_record(&observed);
        }
    });
    let holds = FoldClaims::new(cycle, Some("run-1"))
        .claim(output, &Counts::default())
        .expect("a writer's own staged record is there for it to rename");
    hook::clear();
    holds
}

/// The holder of a run's fold and the writers that write the record for it each stage the record under a name of their own, so one's rename takes no other's file. A second writer runs its whole claim while the holder has staged the record and not renamed it, and again while another writer that writes the record for a stopped holder has: the holder holds the fold, the others do not, the record names the holder, and a reader at every step finds it whole. What a stopped writer leaves, the file it offered or staged, the next run's holder deletes.
#[test]
fn the_holder_and_the_writers_of_its_record_share_no_staging_file() {
    let earlier = |cycle: &Path| {
        assert!(
            FoldClaims::new(cycle, Some("run-0"))
                .claim("windows-ss07.tsv.gz", &Counts::default())
                .expect("claimed")
        );
    };
    let second = |cycle: &Path, output: &'static str| {
        let (cycle, held) = (
            cycle.to_owned(),
            std::rc::Rc::new(std::cell::Cell::new(None)),
        );
        let seen = held.clone();
        let claim = move || {
            let holds = FoldClaims::new(&cycle, Some("run-1"))
                .claim(output, &Counts::default())
                .expect("claimed");
            seen.set(Some(holds));
        };
        (claim, held)
    };
    // The holder has staged its record, and a second writer writes the record for it.
    let cycle = scratch("claim-staging-holder");
    earlier(&cycle);
    let (claim, held) = second(&cycle, "windows-ss03.tsv.gz");
    assert!(
        claim_with(&cycle, HOLDER, claim),
        "the holder holds the fold"
    );
    assert_eq!(held.get(), Some(false));
    assert_eq!(
        std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
        claim_text("run-1", HOLDER)
    );
    assert_eq!(
        names(&cycle),
        [FOLD_CLAIM_NAME.to_owned(), run_claim_name("run-1")]
    );
    // The holder is stopped once its claim is made, and a writer that writes the record for it is stopped once it has staged it; then of two more writers, one stages the record and the other writes it whole before the first renames its own.
    let cycle = scratch("claim-staging-writers");
    earlier(&cycle);
    let holder = cycle.clone();
    assert!(stopped_on(Step::ClaimLinked, move || {
        let _ = FoldClaims::new(&holder, Some("run-1")).claim(HOLDER, &Counts::default());
    }));
    let writer = cycle.clone();
    assert!(stopped_on(Step::ClaimRecordStaged, move || {
        let _ = FoldClaims::new(&writer, Some("run-1"))
            .claim("windows-ss04.tsv.gz", &Counts::default());
    }));
    whole_record(&cycle);
    let (claim, held) = second(&cycle, "windows-ss05.tsv.gz");
    assert!(!claim_with(&cycle, "windows-ss03.tsv.gz", claim));
    assert_eq!(held.get(), Some(false));
    assert_eq!(
        std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
        claim_text("run-1", HOLDER)
    );
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim(HOLDER, &Counts::default())
            .expect("claimed")
    );
    let left = names(&cycle);
    assert_eq!(
        left.len(),
        5,
        "the record, both runs' claims, and the two files the stopped writers left: {left:?}"
    );
    assert!(
        FoldClaims::new(&cycle, Some("run-2"))
            .claim("windows-ss05.tsv.gz", &Counts::default())
            .expect("claimed")
    );
    assert_eq!(
        names(&cycle),
        [FOLD_CLAIM_NAME.to_owned(), run_claim_name("run-2")]
    );
}

/// Rewrites the head on disk at another generation and content, its base renamed for the generation.
fn relabel(directory: &Path, generation: u64, content: u64) {
    let mut head = windows_head(directory, CONFIG).expect("a head");
    assert!(
        head.segments.is_empty(),
        "a segment's header names its generation"
    );
    let name = base_name(&head.output, generation);
    std::fs::rename(directory.join(&head.base.name), directory.join(&name)).expect("renamable");
    (head.base.name, head.generation, head.content) = (name, generation, content);
    std::fs::write(
        windows_head_path(directory, CONFIG),
        head.document().expect("a document"),
    )
    .expect("writable");
}

/// The writer writes no head its reader refuses: a head whose content, or whose generation, is the last count is read, and a pass that would move it is refused by the field's name before anything is staged, while a pass over the count before it commits the last count and reads back. A pass that writes the head alone moves neither and commits at the last count.
#[test]
fn the_writer_writes_no_head_its_reader_refuses() {
    let counts = Counts::default();
    let base = table(0..9, "a");
    for (count, follows) in [(LAST_COUNT - 1, true), (LAST_COUNT, false)] {
        // The content moves with a segment.
        let directory = scratch(&format!("last-content-{follows}"));
        build_pass(&directory, "fp-1", &base, None);
        relabel(&directory, 0, count);
        let left = names(&directory);
        let mut route = planned(&directory, None);
        assert_eq!(route.kind, RouteKind::Segment);
        let payload = payload_for(&route, &directory, "fp-2", &grown());
        let taken = take_windows(&mut Cursor::new(payload), &mut route, &counts);
        if follows {
            taken.expect("taken");
            let (head, _) =
                pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
            assert_eq!((head.content, head.segments.len()), (LAST_COUNT, 1));
            assert_eq!(
                windows_head(&directory, CONFIG).expect("the reader reads it"),
                head
            );
        } else {
            let refusal = taken.expect_err("no content to move to");
            assert!(matches!(refusal, Error::Value(_)));
            assert_eq!(
                refusal.to_string(),
                format!("no content follows {count} in a head")
            );
            assert!(route.staged.is_none() && route.part.is_none());
            assert_eq!(names(&directory), left, "nothing is staged");
            drop(route);
            build_pass(&directory, "fp-2", &base, None);
            let head = windows_head(&directory, CONFIG).expect("the reader reads it");
            assert_eq!(
                (head.content, text_of(&head.stamps[INPUTS_STAMP])),
                (LAST_COUNT, "fp-2")
            );
        }
        // The generation moves with a base, here one over a prior head whose base does not read.
        let directory = scratch(&format!("last-generation-{follows}"));
        build_pass(&directory, "fp-1", &base, None);
        relabel(&directory, count, 3);
        std::fs::write(
            directory.join(base_name(&windows_output(CONFIG), count)),
            b"damaged",
        )
        .expect("writable");
        let left = names(&directory);
        let mut route = planned(&directory, None);
        assert_eq!(
            (route.kind, route.reason, route.prior.is_some()),
            (RouteKind::Base, Some(BaseReason::Unusable), true)
        );
        let payload = payload_for(&route, &directory, "fp-2", &grown());
        let taken = take_windows(&mut Cursor::new(payload), &mut route, &counts);
        if follows {
            taken.expect("taken");
            let (head, _) =
                pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
            assert_eq!((head.generation, head.content), (LAST_COUNT, 4));
            assert_eq!(
                windows_head(&directory, CONFIG).expect("the reader reads it"),
                head
            );
            assert_eq!(
                observed(&directory, CONFIG),
                Some(("fp-2".to_owned(), rows_of(&grown())))
            );
        } else {
            let refusal = taken.expect_err("no generation to open");
            assert_eq!(
                refusal.to_string(),
                format!("no generation follows {count} in a head")
            );
            assert!(route.staged.is_none() && route.part.is_none());
            assert_eq!(names(&directory), left, "nothing is staged");
        }
    }
}

fn head_text(generation: &str, content: &str, size: &str) -> String {
    format!(
        "{{\"format\": \"{HEAD_FORMAT}\", \"output\": \"rows\", \"generation\": {generation}, \"content\": {content}, \"stamps\": {{}}, \"base\": {{\"name\": \"rows.{generation}.base\", \"size\": {size}, \"sha256\": \"\", \"rows\": 1, \"rows_bytes\": 1}}, \"segments\": [], \"merge\": \"key\"}}"
    )
}

/// A count past the last a head records is refused where it is read, so a head that holds one routes to a new base, and a head that cannot be made or written out fails its pass before the head file moves.
#[test]
fn a_count_past_the_last_a_head_records_is_refused_before_anything_moves() {
    const LAST: &str = "9223372036854775807";
    const PAST: &str = "9223372036854775808";
    const MOST: &str = "18446744073709551615";
    let read = parse_head(head_text(LAST, LAST, LAST).as_bytes(), "rows")
        .expect("the last count a head records");
    assert_eq!(
        (read.generation, read.content, read.base.size),
        (LAST_COUNT, LAST_COUNT, LAST_COUNT)
    );
    for (generation, content) in [(PAST, "0"), (MOST, "0"), ("0", PAST), ("0", MOST)] {
        let refusal = parse_head(head_text(generation, content, "1").as_bytes(), "rows")
            .expect_err("a count no head could follow");
        let (field, count) = if content == "0" {
            ("generation", generation)
        } else {
            ("content", content)
        };
        assert_eq!(
            refusal.to_string(),
            format!("rows.head names the {field} {count}, past the last a head records"),
        );
    }
    for size in [PAST, MOST] {
        let refusal = parse_head(head_text("0", "0", size).as_bytes(), "rows")
            .expect_err("a size past the last count");
        assert_eq!(
            refusal.to_string(),
            format!("a head lists a part whose size is {size}")
        );
    }
    // A head on disk whose generation is past every count: the route is a new base at generation 0, and the pass ends well.
    let directory = scratch("count-limits");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let path = windows_head_path(&directory, CONFIG);
    let text = std::fs::read_to_string(&path).expect("a head");
    assert!(text.contains("\"generation\": 0,"));
    std::fs::write(
        &path,
        text.replace("\"generation\": 0,", &format!("\"generation\": {MOST},")),
    )
    .expect("writable");
    let route = planned(&directory, None);
    assert_eq!(
        (route.kind, route.reason, route.prior.is_some()),
        (RouteKind::Base, Some(BaseReason::Unusable), false)
    );
    drop(route);
    build_pass(&directory, "fp-2", &grown(), None);
    assert_eq!(
        observed(&directory, CONFIG),
        Some(("fp-2".to_owned(), rows_of(&grown())))
    );
    let (committed, line) = read_head_line(&directory, CONFIG).expect("a head line");
    assert_eq!((committed.generation, committed.content), (0, 0));
    // A head made here at the last count has no head after it: the part's name, the head and the segment are each refused.
    let mut last = committed.clone();
    (last.generation, last.content) = (LAST_COUNT, LAST_COUNT);
    let mut route = restamped(CONFIG, &directory, last.clone()).expect("a route");
    route.kind = RouteKind::Base;
    route.part = Some(committed.base.clone());
    assert_eq!(
        route.part_name().expect_err("refused").to_string(),
        format!("no generation follows {LAST} in a head")
    );
    assert_eq!(
        route.head(Map::new()).expect_err("refused").to_string(),
        format!("no generation follows {LAST} in a head")
    );
    assert_eq!(
        with_segment(&last, committed.base.clone(), Map::new())
            .expect_err("refused")
            .to_string(),
        format!("no content follows {LAST} in a head")
    );
    let payload = whole(CONFIG, "fp-3", &grown());
    let refusal = take_windows(&mut Cursor::new(payload), &mut route, &Counts::default())
        .expect_err("no part to name");
    assert!(matches!(refusal, Error::Value(_)), "{refusal}");
    assert!(
        route.staged.is_none(),
        "nothing is staged for a part that cannot be named"
    );
    route.discard().expect("discarded");
    // A head that cannot be written out, here one whose base records a size past the last count, fails the pass with the head file in place still the one its head records.
    let left = names(&directory);
    let mut unwritable = committed.clone();
    unwritable.base.size = u64::MAX;
    let mut route = restamped(CONFIG, &directory, unwritable).expect("a route");
    let restamped = restamped_head_line(&line, CONFIG, "fp-2", "fp-3").expect("a line");
    let refusal = restamp_config(
        &mut route,
        &restamped,
        "fp-3",
        "a digest",
        &Counts::default(),
    )
    .expect_err("a head that cannot be written");
    assert_eq!(
        refusal.to_string(),
        format!("{MOST} is past what a head records")
    );
    assert!(route.committed.is_none());
    assert_eq!(
        read_head_line(&directory, CONFIG)
            .expect("the head file its head records")
            .1,
        line
    );
    assert!(
        route.staged.is_some(),
        "the staged head file is still the route's"
    );
    route.discard().expect("discarded");
    assert_eq!(names(&directory), left);
    // The sums and the overrun's bound do not wrap.
    let mut wide = committed;
    wide.segments = vec![
        part("a".to_owned(), u64::MAX),
        part("b".to_owned(), u64::MAX),
    ];
    assert_eq!(wide.segment_rows_bytes(), u64::MAX);
    assert!(fold_due(&wide, usize::MAX) && !fold_forced(&wide, usize::MAX));
}

/// A payload's stream whose every other read is interrupted, the first among them, so every read a reader makes is interrupted once before it gives its bytes.
struct Interrupted<R> {
    inner: R,
    interrupt: bool,
    interrupts: usize,
}

impl<R: BufRead> Read for Interrupted<R> {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        let held = self.fill_buf()?;
        let count = held.len().min(out.len());
        out[..count].copy_from_slice(&held[..count]);
        self.consume(count);
        Ok(count)
    }
}

impl<R: BufRead> BufRead for Interrupted<R> {
    fn fill_buf(&mut self) -> std::io::Result<&[u8]> {
        self.interrupt = !self.interrupt;
        if self.interrupt {
            self.interrupts += 1;
            return Err(std::io::ErrorKind::Interrupted.into());
        }
        self.inner.fill_buf()
    }

    fn consume(&mut self, count: usize) {
        self.inner.consume(count);
    }
}

/// A read that is interrupted is tried again wherever the payload's reader reads, the head line, the look for a first row, and the copy, so a base, a segment and a head alone come out as they do over a stream that is never interrupted, with no row lost.
#[test]
fn a_payload_read_that_is_interrupted_loses_no_row() {
    let directory = scratch("interrupted");
    let counts = Counts::default();
    let mut rows = table(0..40, "a");
    for (inputs, change) in [("fp-1", None), ("fp-2", Some(7)), ("fp-3", None)] {
        if let Some(key) = change {
            rows.insert(key, "b");
            rows.remove(&(key + 1));
        }
        let mut route = planned(&directory, None);
        let payload = payload_for(&route, &directory, inputs, &rows);
        let mut stream = Interrupted {
            inner: BufReader::with_capacity(16, payload.as_slice()),
            interrupt: false,
            interrupts: 0,
        };
        let taken = take_windows(&mut stream, &mut route, &counts).expect("taken");
        assert!(
            stream.interrupts > 2,
            "{inputs}: {} reads were interrupted",
            stream.interrupts
        );
        assert_eq!(taken.received, payload.len() as u64, "{inputs}");
        assert_eq!(taken.head, head_line(CONFIG, inputs, &rows), "{inputs}");
        let lines = payload.iter().filter(|byte| **byte == b'\n').count() as u64;
        match (&route.part, route.kind) {
            (Some(base), RouteKind::Base) => {
                assert_eq!(inputs, "fp-1");
                assert_eq!(base.rows, lines - 2);
                let unpacked = gunzip(&std::fs::read(directory.join(&base.name)).expect("a base"))
                    .expect("gzip");
                assert_eq!(unpacked, payload);
            }
            (Some(segment), RouteKind::Segment) => {
                assert_eq!(inputs, "fp-2");
                assert_eq!(segment.rows, 2);
                assert_eq!(
                    segment.rows_bytes,
                    (payload.len() - taken.head.len()) as u64
                );
                let unpacked =
                    gunzip(&std::fs::read(directory.join(&segment.name)).expect("a segment"))
                        .expect("gzip");
                let mut expected =
                    segment_header(&windows_output(CONFIG), 0, 1, MERGE_KEY).expect("a header");
                expected.extend_from_slice(&payload[taken.head.len()..]);
                assert_eq!(unpacked, expected);
            }
            (None, RouteKind::Segment) => assert_eq!((inputs, lines), ("fp-3", 1)),
            other => panic!("{inputs}: {other:?}"),
        }
        pack_config(&mut route, inputs, &digest_of(&rows), &counts).expect("committed");
        assert_eq!(
            observed(&directory, CONFIG),
            Some((inputs.to_owned(), rows_of(&rows)))
        );
    }
}

/// A route with nothing to commit is refused by name, and nothing is written: no staged head file, a base route with no base, and a segment route with no prior head.
#[test]
fn a_route_with_nothing_to_commit_is_refused() {
    let directory = scratch("route-refusals");
    let mut route = route_of(&directory, CONFIG).expect("a route");
    assert_eq!(
        (route.kind, route.reason),
        (RouteKind::Base, Some(BaseReason::First))
    );
    let refusal =
        pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect_err("refused");
    assert!(matches!(refusal, Error::Value(_)));
    assert_eq!(
        refusal.to_string(),
        "default: the pass is planned and has taken no payload to commit"
    );
    assert_eq!(route.state(), RouteState::Planned);
    assert_eq!(
        route.head(Map::new()).expect_err("refused").to_string(),
        "default: the pass has no base to commit a head over"
    );
    route.kind = RouteKind::Segment;
    assert_eq!(
        route.head(Map::new()).expect_err("refused").to_string(),
        "default: the pass has no prior head to commit a head over"
    );
    // An empty payload stages nothing, and there is nothing to commit.
    let mut empty = route_of(&directory, CONFIG).expect("a route");
    take_windows(&mut Cursor::new(b""), &mut empty, &Counts::default()).expect("taken");
    assert_eq!(empty.state(), RouteState::Taken);
    let refusal =
        pack_config(&mut empty, "fp-1", "a digest", &Counts::default()).expect_err("refused");
    assert_eq!(
        refusal.to_string(),
        "default: the pass staged no head file to commit"
    );
    // A staged head file and no base: the commit is refused before the head file moves, and the discard deletes it.
    route.kind = RouteKind::Base;
    route.state = RouteState::Taken;
    route.staged = Some(stage_head_file(&directory, CONFIG, b"a head line\n").expect("staged"));
    let refusal =
        pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect_err("refused");
    assert_eq!(
        refusal.to_string(),
        "default: the pass has no base to commit a head over"
    );
    assert_eq!(names(&directory), ["windows-default.head.json.gz.tmp"]);
    route.discard().expect("discarded");
    assert_eq!(names(&directory), Vec::<String>::new());
}

/// A head's path that holds something other than a regular file, here a link to the null device, is written over with no compare and counted `written`, as `output_sink._compare` has it, and the next commit of the same head keeps the file it left.
#[cfg(unix)]
#[test]
fn a_head_over_what_is_no_regular_file_is_written_with_no_compare() {
    let directory = scratch("irregular-head");
    let counts_path = directory.join("counts");
    std::fs::write(&counts_path, b"").expect("writable");
    let counts = Counts::at(&counts_path);
    let head = Head {
        output: "rows".to_owned(),
        generation: 0,
        content: 0,
        stamps: Map::new(),
        base: part("rows.0.base".to_owned(), 1),
        segments: Vec::new(),
        merge: MERGE_KEY.to_owned(),
    };
    let path = head_path(&directory, "rows");
    std::os::unix::fs::symlink("/dev/null", &path).expect("linkable");
    commit(&directory, &head, &counts).expect("committed");
    assert!(std::fs::symlink_metadata(&path).expect("a head").is_file());
    let text = head.document().expect("a document");
    assert_eq!(std::fs::read_to_string(&path).expect("a head"), text);
    commit(&directory, &head, &counts).expect("committed");
    assert_eq!(
        std::fs::read_to_string(&counts_path).expect("counts"),
        format!("written\t{0}\nkept\t{0}\n", text.len())
    );
}

/// A part whose `fill` refuses, or whose rows stop a writer, leaves no part under its name, and a refusal leaves no staging file either.
#[test]
fn a_part_that_fails_leaves_no_part() {
    let directory = scratch("part-fails");
    let refusal = write_part(
        &directory,
        "rows.0.base",
        None,
        &Counts::default(),
        |stream| {
            stream.write(b"half a row")?;
            Err(Error::Value("the rows end here".to_owned()))
        },
    )
    .expect_err("refused");
    assert_eq!(refusal.to_string(), "the rows end here");
    assert_eq!(names(&directory), Vec::<String>::new());
    let fill = |stream: &mut PartStream| {
        stream.write(b"a row\n")?;
        Ok((1, 6))
    };
    assert!(stopped_at(0, || {
        write_part(&directory, "rows.0.base", None, &Counts::default(), fill).expect("written");
    }));
    assert_eq!(names(&directory), ["rows.0.base.partial"]);
    assert_eq!(
        remove_staging(&directory, "rows").expect("removed"),
        ["rows.0.base.partial"]
    );
    let part =
        write_part(&directory, "rows.0.base", None, &Counts::default(), fill).expect("written");
    assert_eq!((part.rows, part.rows_bytes), (1, 6));
    assert_eq!(
        part.sha256,
        file_sha256(&directory.join("rows.0.base")).expect("hashed")
    );
    assert_eq!(
        part.size,
        std::fs::metadata(directory.join("rows.0.base"))
            .expect("a file")
            .len()
    );
    assert_eq!(names(&directory), ["rows.0.base"]);
}

/// Of two writers of one run racing for its fold, each for another output, one holds it. Writer A reads a claim record another run left and, before it makes this run's claim, writer B makes its own whole; A's claim then finds the run's name taken and answers from B's. The record names the holder, and the run's claim is one file, the earlier run's gone.
#[test]
fn of_two_writers_racing_for_a_run_s_fold_one_holds_it() {
    let directory = scratch("claim-race");
    let cycle = directory.join("cycle");
    let counts_path = directory.join("counts");
    std::fs::write(&counts_path, b"").expect("writable");
    let counts = Counts::at(&counts_path);
    assert!(
        FoldClaims::new(&cycle, Some("run-0"))
            .claim("windows-ss04.tsv.gz", &counts)
            .expect("claimed")
    );
    let earlier = names(&cycle);
    assert_eq!(
        earlier.len(),
        2,
        "the record and the run's claim: {earlier:?}"
    );
    let raced = std::rc::Rc::new(std::cell::Cell::new(None));
    let (seen, other) = (raced.clone(), cycle.clone());
    hook::set(move |step| {
        if step == Step::ClaimRead {
            let holds = FoldClaims::new(&other, Some("run-1"))
                .claim("windows-ss03.tsv.gz", &Counts::default())
                .expect("claimed");
            seen.set(Some(holds));
        }
    });
    let first = FoldClaims::new(&cycle, Some("run-1"))
        .claim("windows-default.tsv.gz", &counts)
        .expect("claimed");
    hook::clear();
    assert_eq!(
        raced.get(),
        Some(true),
        "the writer that makes the run's claim first holds the fold"
    );
    assert!(
        !first,
        "the writer that finds the run's claim made does not"
    );
    let record = std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record");
    assert_eq!(
        record,
        "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n"
    );
    for (output, holds) in [
        ("windows-default.tsv.gz", false),
        ("windows-ss03.tsv.gz", true),
        ("windows-ss05.tsv.gz", false),
    ] {
        assert_eq!(
            FoldClaims::new(&cycle, Some("run-1"))
                .claim(output, &counts)
                .expect("claimed"),
            holds
        );
    }
    let left = names(&cycle);
    assert_eq!(left.len(), 2, "{left:?}");
    assert!(
        left.iter()
            .all(|name| !earlier.contains(name) || name == FOLD_CLAIM_NAME),
        "{left:?}"
    );
    // The losing writer wrote no record and counted nothing: the lines are the first run's and the racing winner's, which counted on no file.
    assert_eq!(
        std::fs::read_to_string(&counts_path).expect("counts"),
        "written\t50\n"
    );
    // Two writers racing for one output both hold the fold, since the run's claim names it.
    let raced = std::rc::Rc::new(std::cell::Cell::new(None));
    let (seen, other) = (raced.clone(), cycle.clone());
    hook::set(move |step| {
        if step == Step::ClaimRead {
            let holds = FoldClaims::new(&other, Some("run-2"))
                .claim("windows-ss07.tsv.gz", &Counts::default())
                .expect("claimed");
            seen.set(Some(holds));
        }
    });
    assert!(
        FoldClaims::new(&cycle, Some("run-2"))
            .claim("windows-ss07.tsv.gz", &counts)
            .expect("claimed")
    );
    hook::clear();
    assert_eq!(raced.get(), Some(true));
}

/// A claim record of the run decides the claim, and no claim of this writer's is made beside it; a record that does not parse, or that another run left, counts as none. A writer stopped once it has made the run's claim and before it writes the record still holds the fold against the writers here.
#[test]
fn a_claim_record_of_the_run_decides_the_claim() {
    let cycle = scratch("claim-record");
    let record = cycle.join(FOLD_CLAIM_NAME);
    let counts = Counts::default();
    std::fs::write(
        &record,
        "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n",
    )
    .expect("writable");
    assert!(
        !FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed")
    );
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-ss03.tsv.gz", &counts)
            .expect("claimed")
    );
    assert_eq!(names(&cycle), [FOLD_CLAIM_NAME]);
    std::fs::write(&record, "{\"run\": \"run-1\"}\n").expect("writable");
    assert!(
        !FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed")
    );
    std::fs::write(&record, "not a claim").expect("writable");
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed")
    );
    assert_eq!(
        std::fs::read_to_string(&record).expect("a record"),
        "{\"run\": \"run-1\", \"output\": \"windows-default.tsv.gz\"}\n"
    );
    assert!(
        FoldClaims::new(&cycle, Some("run-2"))
            .claim("windows-ss05.tsv.gz", &counts)
            .expect("claimed")
    );
    assert!(
        !FoldClaims::new(&cycle, Some("run-2"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed")
    );
    // The run's claim is made and the record still names the earlier run: the fold is held all the same.
    let cycle = scratch("claim-record-stopped");
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-ss03.tsv.gz", &counts)
            .expect("claimed")
    );
    let record = cycle.join(FOLD_CLAIM_NAME);
    std::fs::write(
        &record,
        "{\"run\": \"run-0\", \"output\": \"windows-ss07.tsv.gz\"}\n",
    )
    .expect("writable");
    assert!(
        !FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-default.tsv.gz", &counts)
            .expect("claimed")
    );
    // The writer that read the holder's claim wrote the record the holder did not.
    assert_eq!(
        std::fs::read_to_string(&record).expect("a record"),
        "{\"run\": \"run-1\", \"output\": \"windows-ss03.tsv.gz\"}\n"
    );
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim("windows-ss03.tsv.gz", &counts)
            .expect("claimed")
    );
}

/// Outside a cycle the process holds the pass's fold: the first output to claim holds it for the life of the claims, and nothing is written.
#[test]
fn outside_a_cycle_the_first_claimant_holds_the_fold() {
    let cycle = scratch("claim-process").join("cycle");
    for run in [None, Some("")] {
        let mut claims = FoldClaims::new(&cycle, run);
        let counts = Counts::default();
        assert!(
            claims
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            claims
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            !claims
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            FoldClaims::new(&cycle, run)
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
    }
    assert!(!cycle.exists());
}

/// The counts file is appended to and never made, and a write counts what `output_sink` counts: a write with no compare `written`, a head `changed` when it moves and `kept` with its own length when it does not.
#[test]
fn a_write_counts_as_output_sink_counts_it() {
    let directory = scratch("counts");
    let counts_path = directory.join("counts");
    let counts = Counts::at(&counts_path);
    let part = write_part(&directory, "rows.0.base", Some(""), &counts, |stream| {
        stream.write(b"a row\n")?;
        Ok((1, 6))
    })
    .expect("written");
    assert!(
        !counts_path.exists(),
        "a counts file that is not there is not made"
    );
    std::fs::write(&counts_path, b"").expect("writable");
    let head = Head {
        output: "rows".to_owned(),
        generation: 0,
        content: 0,
        stamps: Map::new(),
        base: part.clone(),
        segments: Vec::new(),
        merge: MERGE_KEY.to_owned(),
    };
    let length = head.document().expect("a document").len();
    assert_eq!(
        commit(&directory, &head, &counts).expect("committed"),
        Vec::<String>::new()
    );
    assert_eq!(
        commit(&directory, &head, &counts).expect("committed"),
        Vec::<String>::new()
    );
    let moved = with_segment(
        &head,
        self::part("rows.0.1.delta".to_owned(), 6),
        Map::new(),
    )
    .expect("a head");
    assert_eq!((moved.content, moved.segments.len()), (1, 1));
    let refusal = open_parts(&directory, &moved, false).expect_err("a segment that is not there");
    assert_eq!(refusal.to_string(), "rows.0.1.delta is missing");
    counts.note_rewritten("rows");
    let rewritten = write_part(&directory, "rows.0.base", None, &counts, |stream| {
        stream.write(b"a row\n")?;
        Ok((1, 6))
    })
    .expect("written");
    assert_eq!(
        std::fs::read_to_string(&counts_path).expect("counts"),
        format!(
            "changed\t{length}\nkept\t{length}\nrewritten\trows\nwritten\t{}\n",
            rewritten.size
        )
    );
    // The part named in its header is longer than the one that names no file by its name and a zero byte, and unpacks to the same bytes.
    assert_eq!(rewritten.size, part.size + "rows.0.base".len() as u64 + 1);
    assert_eq!(
        gunzip(&std::fs::read(directory.join("rows.0.base")).expect("readable")).expect("gzip"),
        b"a row\n"
    );
}

/// What a head's stamps hold that `json.dumps` would write its own way is refused, so every head is the text `json.dumps` gives.
#[test]
fn a_head_whose_stamps_hold_a_fraction_is_not_written() {
    let mut stamps = Map::new();
    stamps.insert("ratio".to_owned(), json!(0.5));
    let head = Head {
        output: "rows".to_owned(),
        generation: 0,
        content: 0,
        stamps,
        base: part("rows.0.base".to_owned(), 1),
        segments: Vec::new(),
        merge: MERGE_KEY.to_owned(),
    };
    let refusal = head.document().expect_err("refused");
    assert!(matches!(refusal, Error::Value(_)));
    assert_eq!(
        refusal.to_string(),
        "a head's stamps hold the number 0.5, which no writer writes"
    );
}

/// `Counts::from_env` and `FoldClaims::from_env` read the two variables a pass's processes inherit. The test runs itself as a child with them set, which is the half below, and with them empty, which names no counts file and no run.
#[test]
fn the_environment_names_the_counts_file_and_the_run() {
    const CHILD: &str = "AMS_WINDOWS_PARTS_CHILD";
    if let Some(directory) = std::env::var_os(CHILD) {
        let directory = PathBuf::from(directory);
        let counts = Counts::from_env();
        let mut claims = FoldClaims::from_env(&directory.join("cycle"));
        assert!(
            claims
                .claim("windows-default.tsv.gz", &counts)
                .expect("claimed")
        );
        assert!(
            !claims
                .claim("windows-ss03.tsv.gz", &counts)
                .expect("claimed")
        );
        counts.note_rewritten("windows-default.tsv.gz");
        std::fs::write(directory.join("done"), b"").expect("writable");
        return;
    }
    let child = |name: &str, counts: &str, run: &str| {
        let directory = scratch(name);
        let counts_path = directory.join("counts");
        std::fs::write(&counts_path, b"").expect("writable");
        let status = std::process::Command::new(std::env::current_exe().expect("this test binary"))
            .args([
                "--exact",
                "windows_parts::tests::the_environment_names_the_counts_file_and_the_run",
            ])
            .env(CHILD, &directory)
            .env(
                OUTPUT_COUNTS_ENV,
                if counts.is_empty() {
                    std::ffi::OsString::new()
                } else {
                    counts_path.clone().into_os_string()
                },
            )
            .env(CYCLE_RUN_ENV, run)
            .stdout(std::process::Stdio::null())
            .status()
            .expect("the child runs");
        assert!(status.success(), "{name}");
        assert!(
            directory.join("done").exists(),
            "{name}: the child ran its half"
        );
        (
            directory.clone(),
            std::fs::read_to_string(counts_path).expect("counts"),
        )
    };
    let (directory, counts) = child("environment-set", "named", "run-env");
    assert_eq!(counts, "written\t55\nrewritten\twindows-default.tsv.gz\n");
    assert_eq!(
        std::fs::read_to_string(directory.join("cycle").join(FOLD_CLAIM_NAME)).expect("a record"),
        "{\"run\": \"run-env\", \"output\": \"windows-default.tsv.gz\"}\n"
    );
    let (directory, counts) = child("environment-empty", "", "");
    assert_eq!(counts, "");
    assert!(!directory.join("cycle").exists());
}

/// Every file under `directory` with its bytes, a directory with none.
fn contents(directory: &Path) -> BTreeMap<String, Vec<u8>> {
    names(directory)
        .into_iter()
        .map(|name| {
            let bytes = std::fs::read(directory.join(&name)).unwrap_or_default();
            (name, bytes)
        })
        .collect()
}

/// Takes `route`'s payload toward `rows` under `inputs`.
fn take_rows(route: &mut Route, directory: &Path, inputs: &str, rows: &Table) {
    let payload = payload_for(route, directory, inputs, rows);
    take_windows(&mut Cursor::new(payload), route, &Counts::default()).expect("taken");
}

/// Puts another file of `bytes` at `path`, as a writer that renames its own over it does.
fn swap(path: &Path, bytes: &[u8]) {
    let beside = path.with_file_name("another writer's");
    std::fs::write(&beside, bytes).expect("writable");
    std::fs::rename(&beside, path).expect("renamable");
}

fn staged_head_file_name() -> String {
    format!("windows-{CONFIG}.head.json.gz{HEAD_FILE_STAGING_SUFFIX}")
}

/// Whatever has a staging file's name, a hard or a symbolic link to a part the head lists or to a file outside the directory among them, is unlinked and never written through: the pass commits as it would without it, and what the link named keeps its bytes. The links stand at each staging name in turn, made once the route is planned, since the plan deletes the parts' and the head's.
#[test]
fn a_link_under_a_staging_name_is_unlinked_and_not_written_through() {
    type Link = fn(&Path, &Path) -> std::io::Result<()>;
    let hard: Link = |to, at| std::fs::hard_link(to, at);
    let symbolic: Link = |to, at| std::os::unix::fs::symlink(to, at);
    let output = windows_output(CONFIG);
    let head_file = staged_head_file_name();
    let segment = format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1));
    let head = format!("{}{STAGING_SUFFIX}", head_name(&output));
    let directory = scratch("staging-links");
    let outside = directory.join("outside");
    std::fs::write(&outside, b"nobody's staging file").expect("writable");
    for (kind, link) in [("hard", hard), ("symbolic", symbolic)] {
        for (staging, restamp) in [
            (&head_file, false),
            (&segment, false),
            (&head, false),
            (&head_file, true),
            (&head, true),
        ] {
            for to_base in [true, false] {
                let label =
                    format!("a {kind} link at {staging}, to the base {to_base}, restamp {restamp}");
                let tables = scratch("staging-links/tables");
                let base = tables.join(base_name(&output, 0));
                let target = if to_base { &base } else { &outside };
                build_pass(&tables, "fp-1", &table(0..9, "a"), None);
                let held = std::fs::read(target).expect("readable");
                let rows = if restamp { table(0..9, "a") } else { grown() };
                if restamp {
                    link(target, &tables.join(staging)).expect("linkable");
                    assert!(restamp_pass(&tables, "fp-2"), "{label}");
                } else {
                    let mut route = planned(&tables, None);
                    link(target, &tables.join(staging)).expect("linkable");
                    take_rows(&mut route, &tables, "fp-2", &rows);
                    pack_config(&mut route, "fp-2", "a digest", &Counts::default())
                        .expect("committed");
                }
                assert!(
                    std::fs::read(target).expect("readable") == held,
                    "{label}: the link was written through"
                );
                assert_eq!(
                    observed(&tables, CONFIG),
                    Some(("fp-2".to_owned(), rows_of(&rows))),
                    "{label}"
                );
                read_head_line(&tables, CONFIG).expect("a head line");
            }
        }
    }
}

/// A head file whose gzip write fails leaves no staging file: the test runs itself as a child whose files may not pass a few kilobytes, with the signal that limit raises ignored, so the write past it is refused.
#[test]
fn a_head_file_that_cannot_be_written_leaves_no_staging_file() {
    const CHILD: &str = "AMS_WINDOWS_PARTS_SHORT_FILES";
    if let Some(directory) = std::env::var_os(CHILD) {
        let directory = PathBuf::from(directory);
        // Digits that no compressor packs below the limit.
        let line: String = (0..4096u32)
            .map(|number| sha256(&number.to_le_bytes()))
            .collect();
        let refusal = stage_head_file(&directory, CONFIG, line.as_bytes())
            .expect_err("a file past the limit");
        assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
        std::fs::write(directory.join("done"), b"").expect("writable");
        return;
    }
    let directory = scratch("head-file-write-fails");
    let status = std::process::Command::new("/bin/sh")
        .args(["-c", "trap '' XFSZ; ulimit -f 8; exec \"$@\"", "sh"])
        .arg(std::env::current_exe().expect("this test binary"))
        .args([
            "--exact",
            "windows_parts::tests::a_head_file_that_cannot_be_written_leaves_no_staging_file",
        ])
        .env(CHILD, &directory)
        .stdout(std::process::Stdio::null())
        .status()
        .expect("the child runs");
    assert!(status.success());
    assert_eq!(names(&directory), ["done"]);
}

/// A commit whose parts or staged head file are not the ones the pass wrote, or found when its route was made, publishes nothing and deletes nothing: each file in turn is removed, replaced by a file of other bytes, replaced by a copy with the same bytes and time, or rewritten in place.
#[test]
fn a_commit_over_a_file_that_is_not_the_pass_s_publishes_nothing() {
    let output = windows_output(CONFIG);
    let (first, segment, folded) = (
        base_name(&output, 0),
        segment_name(&output, 0, 1),
        base_name(&output, 1),
    );
    let staged = staged_head_file_name();
    let flipped = |path: &Path| {
        let mut bytes = std::fs::read(path).expect("readable");
        *bytes.last_mut().expect("a byte") ^= 1;
        bytes
    };
    let time_of = |path: &Path| {
        std::fs::metadata(path)
            .and_then(|found| found.modified())
            .expect("a time")
    };
    let set_time = |path: &Path, time: std::time::SystemTime| {
        File::options()
            .write(true)
            .open(path)
            .and_then(|file| file.set_modified(time))
            .expect("settable");
    };
    let make = |change: &str, path: &Path| match change {
        "removed" => std::fs::remove_file(path).expect("removable"),
        "replaced" => swap(path, &flipped(path)),
        "copied" => {
            let time = time_of(path);
            swap(path, &std::fs::read(path).expect("readable"));
            set_time(path, time);
        }
        _ => {
            // A second later, whatever the file system's clock resolves.
            let later = time_of(path) + std::time::Duration::from_secs(1);
            std::fs::write(path, flipped(path)).expect("writable");
            set_time(path, later);
        }
    };
    let mut missed = Vec::new();
    for (fold, name) in [
        (true, &folded),
        (true, &staged),
        (false, &segment),
        (false, &first),
        (false, &staged),
    ] {
        for change in ["removed", "replaced", "copied", "rewritten"] {
            let label = format!("{name} {change}, fold {fold}");
            let directory = scratch(&format!("swapped-{fold}-{name}-{change}"));
            if fold {
                fold_due_tables(&directory);
            } else {
                build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            }
            let mut route = planned(&directory, None);
            assert_eq!(route.kind == RouteKind::Base, fold, "{label}");
            take_rows(&mut route, &directory, "fp-2", &grown());
            route.close();
            make(change, &directory.join(name));
            let left = contents(&directory);
            match pack_config(&mut route, "fp-2", "a digest", &Counts::default()) {
                Ok(_) => missed.push(label),
                Err(refusal) => {
                    assert!(
                        refusal.to_string().contains(name.as_str()),
                        "{label}: {refusal}"
                    );
                    assert!(route.committed.is_none(), "{label}");
                    assert!(contents(&directory) == left, "{label}");
                }
            }
        }
    }
    // A re-stamp lists the parts its route was made over.
    for change in ["removed", "replaced", "copied", "rewritten"] {
        let label = format!("{first} {change}, a re-stamp");
        let directory = scratch(&format!("swapped-restamp-{change}"));
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let (head, line) = read_head_line(&directory, CONFIG).expect("a head line");
        let mut route = restamped(CONFIG, &directory, head).expect("a route");
        make(change, &directory.join(&first));
        let left = contents(&directory);
        match restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default()) {
            Ok(_) => missed.push(label),
            Err(refusal) => {
                assert!(refusal.to_string().contains(&first), "{label}: {refusal}");
                route.discard().expect("discarded");
                assert!(contents(&directory) == left, "{label}");
            }
        }
    }
    assert_eq!(missed, Vec::<String>::new(), "these were published");
}

/// A pass planned over a head that another pass has replaced since writes nothing and commits nothing, so it neither takes the other's part name nor deletes the other's parts.
#[test]
fn a_pass_over_a_head_replaced_since_its_plan_is_refused() {
    let rows = grown();
    let refused = "windows-default.tsv.gz.head is not the head this pass was planned over";
    for prior in [true, false] {
        let directory = scratch(&format!("head-replaced-{prior}"));
        if prior {
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        }
        // One route has nothing written yet; the other has its head file staged, and a base where there is no prior head.
        let mut unwritten = planned(&directory, None);
        let mut staged = planned(&directory, None);
        let payload = payload_for(&unwritten, &directory, "fp-3", &table(0..4, "z"));
        take_rows(&mut staged, &directory, "fp-3", &table(0..9, "a"));
        build_pass(&directory, "fp-2", &rows, None);
        let left = contents(&directory);
        let refusal = take_windows(
            &mut Cursor::new(payload),
            &mut unwritten,
            &Counts::default(),
        )
        .expect_err("refused");
        assert!(matches!(refusal, Error::Head(_)));
        assert_eq!(refusal.to_string(), refused);
        assert!(contents(&directory) == left);
        let refusal =
            pack_config(&mut staged, "fp-3", "a digest", &Counts::default()).expect_err("refused");
        assert_eq!(refusal.to_string(), refused);
        for route in [&mut unwritten, &mut staged] {
            route.discard().expect("discarded");
        }
        assert!(contents(&directory) == left);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&rows)))
        );
    }
}

/// A route that is given up deletes the files its own pass created and no others, once: a second discard, one of a route that wrote nothing, and one whose files' names another pass's files have taken delete nothing, and every later use of the route is refused.
#[test]
fn a_discarded_route_deletes_its_own_files_once_and_writes_no_more() {
    let counts = Counts::default();
    let directory = scratch("discard-owns-nothing");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let mut idle = planned(&directory, None);
    let mut replaced = planned(&directory, None);
    take_rows(&mut replaced, &directory, "fp-2", &table(0..4, "z"));
    for name in [
        replaced.part_name().expect("a name"),
        staged_head_file_name(),
    ] {
        swap(&directory.join(name), b"another pass's");
    }
    let left = contents(&directory);
    idle.discard().expect("discarded");
    assert!(contents(&directory) == left, "a route that wrote nothing");
    replaced.discard().expect("discarded");
    assert!(contents(&directory) == left, "a route whose files are gone");

    let directory = scratch("discard-terminal");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let left = contents(&directory);
    let mut route = planned(&directory, None);
    take_rows(&mut route, &directory, "fp-2", &table(0..4, "z"));
    route.discard().expect("discarded");
    assert!(route.staged.is_none() && route.part.is_none());
    assert!(contents(&directory) == left);
    let refused = "default: the pass is given up and writes no more";
    let alone = head_line(CONFIG, "fp-4", &grown());
    for refusal in [
        take_windows(&mut Cursor::new(alone.clone()), &mut route, &counts).expect_err("refused"),
        pack_config(&mut route, "fp-4", "a digest", &counts).expect_err("refused"),
        restamp_config(&mut route, &alone, "fp-4", "a digest", &counts).expect_err("refused"),
    ] {
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(refusal.to_string(), refused);
    }
    assert!(contents(&directory) == left);
    // Another pass commits a segment under the name the first one's had.
    build_pass(&directory, "fp-3", &grown(), None);
    let left = contents(&directory);
    assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
    assert!(contents(&directory) == left);
    assert_eq!(
        observed(&directory, CONFIG),
        Some(("fp-3".to_owned(), rows_of(&grown())))
    );
}

/// A prior head of another configuration's output is refused where the route is made, before anything is staged: the head file would be one configuration's and the head another's.
#[test]
fn a_re_stamp_over_another_configuration_s_head_is_refused() {
    let directory = scratch("restamp-foreign");
    for config in [CONFIG, "ss03"] {
        let mut route = route_of(&directory, config).expect("a route");
        let payload = whole(config, "fp-1", &table(0..3, "a"));
        take_windows(&mut Cursor::new(payload), &mut route, &Counts::default()).expect("taken");
        pack_config(&mut route, "fp-1", "a digest", &Counts::default()).expect("committed");
    }
    let left = contents(&directory);
    let foreign = windows_head(&directory, "ss03").expect("a head");
    let refusal = restamped(CONFIG, &directory, foreign).expect_err("refused");
    assert!(matches!(refusal, Error::Value(_)));
    assert_eq!(
        refusal.to_string(),
        "default: a re-stamp of windows-default.tsv.gz was given the head of windows-ss03.tsv.gz"
    );
    assert!(contents(&directory) == left);
}

/// A file a killed writer offered as the run's claim, still linked to it, keeps its bytes when a later writer has the killed one's process number and count: the later writer offers under another name, and the claim names its holder at every step.
#[test]
fn an_offer_under_a_name_already_taken_rewrites_no_claim() {
    let cycle = scratch("claim-offer-taken");
    let holder = cycle.clone();
    assert!(stopped_on(Step::ClaimLinked, move || {
        let _ = FoldClaims::new(&holder, Some("run-1")).claim(HOLDER, &Counts::default());
    }));
    let own = cycle.join(run_claim_name("run-1"));
    // The count is the process's, which the tests beside this one move too, so every name the claim below may come to is taken.
    let next = OFFERS.load(Ordering::Relaxed);
    let offers: Vec<PathBuf> = (next..next + 2048)
        .map(|count| {
            cycle.join(format!(
                "{}.{}.{count}{STAGING_SUFFIX}",
                run_claim_name("run-1"),
                std::process::id()
            ))
        })
        .collect();
    for name in &offers {
        std::fs::hard_link(&own, name).expect("linkable");
    }
    let (claim, text) = (own.clone(), claim_text("run-1", HOLDER));
    let expected = text.clone();
    hook::set(move |step| {
        assert_eq!(
            std::fs::read_to_string(&claim).expect("a claim"),
            expected,
            "{step:?}"
        );
    });
    let holds = FoldClaims::new(&cycle, Some("run-1"))
        .claim("windows-ss03.tsv.gz", &Counts::default())
        .expect("claimed");
    hook::clear();
    assert!(!holds);
    assert_eq!(std::fs::read_to_string(&own).expect("a claim"), text);
    assert_eq!(
        std::fs::read_to_string(cycle.join(FOLD_CLAIM_NAME)).expect("a record"),
        text
    );
    for name in &offers {
        assert_eq!(std::fs::read_to_string(name).expect("an offer"), text);
    }
}

/// The holder of a run's fold deletes other runs' claims and what their writers offered or staged, by the names the writer gives them and no others.
#[test]
fn a_claim_deletes_only_what_a_writer_names() {
    let cycle = scratch("claim-cleanup");
    let earlier = run_claim_name("run-0");
    let own = run_claim_name("run-1");
    let removed = [earlier.clone(), format!("{earlier}.71.4.partial")];
    let mut kept = vec![
        format!("{earlier}.backup"),
        format!("{earlier}."),
        format!("{earlier}.71.partial"),
        format!("{earlier}.71.4.5.partial"),
        format!("{earlier}.71.x.partial"),
        format!("{earlier}..4.partial"),
        format!("{earlier}.71.4.partial.backup"),
        format!("{earlier}0"),
        format!("{own}.71.4.partial"),
        format!("{FOLD_CLAIM_NAME}.partial"),
    ];
    for name in removed.iter().chain(&kept) {
        std::fs::write(cycle.join(name), b"left").expect("writable");
    }
    assert!(
        FoldClaims::new(&cycle, Some("run-1"))
            .claim(HOLDER, &Counts::default())
            .expect("claimed")
    );
    kept.extend([FOLD_CLAIM_NAME.to_owned(), own]);
    kept.sort();
    assert_eq!(names(&cycle), kept);
}

/// A head that cannot be staged, here for a directory under its staging name, fails the pass with the previous head file still in place, the one the previous head records.
#[test]
fn a_head_that_cannot_be_staged_leaves_the_previous_head_file() {
    let directory = scratch("head-staging-fails");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let left = contents(&directory);
    let mut route = planned(&directory, None);
    take_rows(&mut route, &directory, "fp-2", &grown());
    let blocked = directory.join(format!(
        "{}{STAGING_SUFFIX}",
        head_name(&windows_output(CONFIG))
    ));
    std::fs::create_dir(&blocked).expect("makeable");
    let refusal = pack_config(&mut route, "fp-2", "a digest", &Counts::default())
        .expect_err("a head that cannot be staged");
    assert!(matches!(refusal, Error::Io { .. }), "{refusal}");
    assert_eq!(
        read_head_line(&directory, CONFIG)
            .expect("the head file its head records")
            .1,
        head_line(CONFIG, "fp-1", &table(0..9, "a"))
    );
    std::fs::remove_dir(&blocked).expect("removable");
    route.discard().expect("discarded");
    assert!(contents(&directory) == left);
}

/// A payload's stream that breaks once its bytes are read, as a kernel's pipe does.
struct Broken<'b>(&'b [u8]);

impl Read for Broken<'_> {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        if self.0.is_empty() {
            return Err(std::io::ErrorKind::BrokenPipe.into());
        }
        self.0.read(out)
    }
}

const FAILED: &str = "default: the pass has failed and can only be discarded";

/// Holds `route`, whose take, commit or re-stamp has failed, to the one call left to it: every other is refused by the state and changes nothing, and once it is discarded `directory` holds `before` and the pass after it commits.
fn hold_failed(route: &mut Route, directory: &Path, before: &BTreeMap<String, Vec<u8>>) {
    let counts = Counts::default();
    assert_eq!(route.state(), RouteState::Failed);
    let left = contents(directory);
    let alone = head_line(CONFIG, "fp-2", &grown());
    for refusal in [
        pack_config(route, "fp-2", "a digest", &counts).expect_err("a failed pass commits"),
        take_windows(&mut Cursor::new(alone.clone()), route, &counts).expect_err("refused"),
        restamp_config(route, &alone, "fp-2", "a digest", &counts).expect_err("refused"),
    ] {
        assert_eq!(refusal.to_string(), FAILED);
    }
    assert!(contents(directory) == left);
    route.discard().expect("discarded");
    assert_eq!(route.state(), RouteState::Discarded);
    assert!(contents(directory) == *before);
    build_pass(directory, "fp-3", &grown(), None);
    assert_eq!(
        observed(directory, CONFIG),
        Some(("fp-3".to_owned(), rows_of(&grown())))
    );
}

/// A take that fails partway through the rows, on a segment route and on a base route, or while it looks for a first row, or by a panic, cannot be committed: the head line it staged is that of rows the pass never wrote. The previous generation still reads, its head file with it.
#[test]
fn a_take_that_fails_partway_cannot_be_committed() {
    for (name, fold, rows, panics) in [
        ("segment", false, true, false),
        ("base", true, true, false),
        ("head-alone", false, false, false),
        ("panic", false, true, true),
    ] {
        let directory = scratch(&format!("take-fails-{name}"));
        if fold {
            fold_due_tables(&directory);
        } else {
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        }
        let before = contents(&directory);
        let (previous, line) = (
            observed(&directory, CONFIG),
            read_head_line(&directory, CONFIG).expect("a head line"),
        );
        let mut route = planned(&directory, None);
        assert_eq!(route.kind == RouteKind::Base, fold, "{name}");
        let mut payload = payload_for(&route, &directory, "fp-2", &grown());
        if !rows {
            payload = head_line(CONFIG, "fp-2", &grown());
        }
        if panics {
            assert!(stopped_on(Step::PartStaging, || {
                let _ = take_windows(&mut Cursor::new(&payload), &mut route, &Counts::default());
            }));
            // The staging file is what a killed writer leaves, for the next plan to delete.
            let output = windows_output(CONFIG);
            assert_eq!(
                remove_staging(&directory, &output).expect("removed"),
                [format!("{}{STAGING_SUFFIX}", segment_name(&output, 0, 1))]
            );
        } else {
            let refusal = take_windows(
                &mut BufReader::with_capacity(16, Broken(&payload)),
                &mut route,
                &Counts::default(),
            )
            .expect_err("a payload that breaks");
            assert!(matches!(refusal, Error::Io { .. }), "{name}: {refusal}");
        }
        let refusal = pack_config(&mut route, "fp-2", "a digest", &Counts::default())
            .expect_err("a failed take commits");
        assert_eq!(refusal.to_string(), FAILED, "{name}");
        assert_eq!(observed(&directory, CONFIG), previous, "{name}");
        assert_eq!(
            read_head_line(&directory, CONFIG).expect("a head line"),
            line,
            "{name}"
        );
        hold_failed(&mut route, &directory, &before);
    }
}

/// A route takes one payload: a second take, a re-stamp and a fold over one that has taken its own are refused and change nothing, and the first payload still commits.
#[test]
fn a_route_takes_one_payload() {
    let directory = scratch("take-twice");
    fold_due_tables(&directory);
    let counts = Counts::default();
    // The fold is due and not claimed, so the route writes a segment.
    let mut route = route_of(&directory, CONFIG).expect("a route");
    assert_eq!(route.state(), RouteState::Planned);
    take_rows(&mut route, &directory, "fp-2", &grown());
    assert_eq!(route.state(), RouteState::Taken);
    let left = contents(&directory);
    let alone = head_line(CONFIG, "fp-3", &table(0..2, "z"));
    let mut routes = vec![route];
    let folded = claim_folds(
        &mut routes,
        &mut FoldClaims::new(&directory, None),
        SEGMENT_CAP,
        &counts,
    );
    let mut route = routes.remove(0);
    for refusal in [
        folded.expect_err("a fold over a written segment"),
        take_windows(&mut Cursor::new(alone.clone()), &mut route, &counts)
            .expect_err("a second payload"),
        restamp_config(&mut route, &alone, "fp-3", "a digest", &counts)
            .expect_err("a second head line"),
    ] {
        assert!(matches!(refusal, Error::Value(_)));
        assert_eq!(
            refusal.to_string(),
            "default: the pass has taken its payload and can only be committed or discarded"
        );
    }
    assert!(contents(&directory) == left);
    assert_eq!(
        (route.kind, route.state()),
        (RouteKind::Segment, RouteState::Taken)
    );
    pack_config(&mut route, "fp-2", "a digest", &counts).expect("committed");
    assert_eq!(route.state(), RouteState::Committed);
    assert_eq!(
        observed(&directory, CONFIG),
        Some(("fp-2".to_owned(), rows_of(&grown())))
    );
    assert_eq!(
        read_head_line(&directory, CONFIG).expect("a head line").1,
        head_line(CONFIG, "fp-2", &grown())
    );
}

/// A commit that fails, and a re-stamp that fails as it stages its head file or as it commits, leave the route to be discarded, though what stood in the way is gone: the pass is planned again, not tried again.
#[test]
fn a_commit_or_a_re_stamp_that_fails_is_not_tried_again() {
    let head = format!("{}{STAGING_SUFFIX}", head_name(&windows_output(CONFIG)));
    for (name, blocked, restamp) in [
        ("commit", &head, false),
        ("restamp-commit", &head, true),
        ("restamp-staging", &staged_head_file_name(), true),
    ] {
        let directory = scratch(&format!("not-again-{name}"));
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let before = contents(&directory);
        let blocked = directory.join(blocked);
        let mut route = if restamp {
            let head = windows_head(&directory, CONFIG).expect("a head");
            restamped(CONFIG, &directory, head).expect("a route")
        } else {
            let mut route = planned(&directory, None);
            take_rows(&mut route, &directory, "fp-2", &grown());
            route
        };
        std::fs::create_dir(&blocked).expect("makeable");
        let failed = if restamp {
            let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
            restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default())
        } else {
            pack_config(&mut route, "fp-2", "a digest", &Counts::default())
        };
        let refusal = failed.expect_err("a directory under a staging name");
        assert!(matches!(refusal, Error::Io { .. }), "{name}: {refusal}");
        std::fs::remove_dir(&blocked).expect("removable");
        hold_failed(&mut route, &directory, &before);
    }
}

/// A writer stopped as its head is renamed into place leaves its route committed, so a discard afterward deletes nothing that head lists.
#[test]
fn a_route_stopped_at_its_commit_point_is_committed() {
    for restamp in [false, true] {
        let directory = scratch(&format!("stopped-at-commit-{restamp}"));
        build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        let rows = if restamp { table(0..9, "a") } else { grown() };
        let line = head_line(CONFIG, "fp-2", &rows);
        let mut route = if restamp {
            let head = windows_head(&directory, CONFIG).expect("a head");
            restamped(CONFIG, &directory, head).expect("a route")
        } else {
            let mut route = planned(&directory, None);
            take_rows(&mut route, &directory, "fp-2", &rows);
            route
        };
        assert!(stopped_on(Step::HeadRenamed, || {
            let counts = Counts::default();
            let _ = if restamp {
                restamp_config(&mut route, &line, "fp-2", "a digest", &counts)
            } else {
                pack_config(&mut route, "fp-2", "a digest", &counts)
            };
        }));
        assert_eq!(route.state(), RouteState::Committed);
        assert!(route.committed.is_some());
        let left = contents(&directory);
        route.discard().expect("discarded");
        assert!(contents(&directory) == left);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&rows)))
        );
    }
}

/// A re-stamp over a part that is not the size its head records, whole before its route is made, is refused.
#[test]
fn a_re_stamp_over_a_part_of_another_size_is_refused() {
    let directory = scratch("restamp-size");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let name = base_name(&windows_output(CONFIG), 0);
    let mut bytes = std::fs::read(directory.join(&name)).expect("readable");
    bytes.push(0);
    std::fs::write(directory.join(&name), bytes).expect("writable");
    let left = contents(&directory);
    let head = windows_head(&directory, CONFIG).expect("a head");
    let mut route = restamped(CONFIG, &directory, head).expect("a route");
    let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
    let refusal = restamp_config(&mut route, &line, "fp-2", "a digest", &Counts::default())
        .expect_err("a part of another size");
    assert_eq!(
        refusal.to_string(),
        format!("{name} is not the file this pass wrote or was planned over")
    );
    route.discard().expect("discarded");
    assert!(contents(&directory) == left);
}

/// A head that does not parse is the one a pass was planned over only when the plan found it so: a pass planned over no head, over a head that read, or over one whose part did not is refused once a head that does not parse is in its place.
#[test]
fn a_pass_whose_head_stops_parsing_is_refused() {
    let refused = "windows-default.tsv.gz.head is not the head this pass was planned over";
    for (name, reason) in [
        ("no-head", Some(BaseReason::First)),
        ("a-head", None),
        ("a-damaged-part", Some(BaseReason::Unusable)),
        ("unparsed", Some(BaseReason::Unusable)),
    ] {
        for taken in [false, true] {
            let directory = scratch(&format!("head-unparsed-{name}-{taken}"));
            let path = windows_head_path(&directory, CONFIG);
            let damage = || std::fs::write(&path, b"no head").expect("writable");
            if name != "no-head" {
                build_pass(&directory, "fp-1", &table(0..9, "a"), None);
            }
            match name {
                "a-damaged-part" => std::fs::write(
                    directory.join(base_name(&windows_output(CONFIG), 0)),
                    b"damaged",
                )
                .expect("writable"),
                "unparsed" => damage(),
                _ => {}
            }
            let mut route = planned(&directory, None);
            assert_eq!(route.reason, reason, "{name}");
            let payload = payload_for(&route, &directory, "fp-2", &grown());
            let take = |route: &mut Route| {
                take_windows(&mut Cursor::new(&payload), route, &Counts::default())
            };
            if taken {
                take(&mut route).expect("taken");
            }
            damage();
            let outcome = if taken {
                pack_config(&mut route, "fp-2", "a digest", &Counts::default()).map(|_| ())
            } else {
                take(&mut route).map(|_| ())
            };
            if name == "unparsed" {
                outcome.expect("the head it was planned over");
            } else {
                let refusal = outcome.expect_err("another head");
                assert_eq!(refusal.to_string(), refused, "{name}, taken {taken}");
            }
        }
    }
}

/// A discard deletes the pass's files and not a link that has taken a name of theirs, though the link leads to the very file the pass wrote.
#[test]
fn a_discard_leaves_a_link_to_the_file_the_pass_wrote() {
    let directory = scratch("discard-link");
    build_pass(&directory, "fp-1", &table(0..9, "a"), None);
    let mut route = planned(&directory, None);
    take_rows(&mut route, &directory, "fp-2", &grown());
    for name in [route.part_name().expect("a name"), staged_head_file_name()] {
        let moved = directory.join(format!("moved {name}"));
        std::fs::rename(directory.join(&name), &moved).expect("renamable");
        std::os::unix::fs::symlink(&moved, directory.join(&name)).expect("linkable");
    }
    let left = contents(&directory);
    assert_eq!(steps_of(|| route.discard().expect("discarded")), []);
    assert!(contents(&directory) == left);
}

/// A re-stamp's route folds nothing, however due its head's fold is: it is refused beside a route whose fold is due, before either claims the run's fold, and it still re-stamps.
#[test]
fn a_re_stamp_claims_no_fold() {
    let directory = scratch("restamp-fold");
    let (tables, cycle) = (directory.join("tables"), directory.join("cycle"));
    std::fs::create_dir(&tables).expect("makeable");
    fold_due_tables(&tables);
    let (head, _) = read_head_line(&tables, CONFIG).expect("a head line");
    assert!(fold_due(&head, SEGMENT_CAP));
    let mut routes = vec![
        planned_segment(&tables),
        restamped(CONFIG, &tables, head).expect("a route"),
    ];
    let refusal = claim_folds(
        &mut routes,
        &mut FoldClaims::new(&cycle, Some("run-1")),
        SEGMENT_CAP,
        &Counts::default(),
    )
    .expect_err("a re-stamp's fold");
    assert!(matches!(refusal, Error::Value(_)));
    assert_eq!(
        refusal.to_string(),
        "default: the pass re-stamps its tables and folds nothing"
    );
    assert!(!cycle.exists(), "no fold is claimed");
    for route in &routes {
        assert_eq!(
            (route.kind, route.state()),
            (RouteKind::Segment, RouteState::Planned)
        );
    }
    let line = head_line(CONFIG, "fp-2", &table(0..9, "a"));
    restamp_config(
        &mut routes[1],
        &line,
        "fp-2",
        "a digest",
        &Counts::default(),
    )
    .expect("committed");
    assert_eq!(
        observed(&tables, CONFIG),
        Some(("fp-2".to_owned(), rows_of(&table(0..9, "a"))))
    );
}

/// One configuration's route with no fold claimed.
fn planned_segment(directory: &Path) -> Route {
    let route = route_of(directory, CONFIG).expect("a route");
    assert_eq!(route.kind, RouteKind::Segment);
    route
}

/// A pass whose head is replaced while it reads its rows is refused before its part takes its name, on a segment route and on a base route, and what the other pass committed is untouched.
#[test]
fn a_head_replaced_during_the_take_is_seen_before_the_part_is_named() {
    for prior in [true, false] {
        let directory = scratch(&format!("head-replaced-in-take-{prior}"));
        if prior {
            build_pass(&directory, "fp-1", &table(0..9, "a"), None);
        }
        let mut route = planned(&directory, None);
        let payload = payload_for(&route, &directory, "fp-3", &table(0..4, "z"));
        let other = directory.clone();
        hook::set(move |step| {
            if step == Step::PartStaging {
                build_pass(&other, "fp-2", &grown(), None);
            }
            assert_ne!(step, Step::PartRenamed, "the part took its name");
        });
        let taken = take_windows(&mut Cursor::new(payload), &mut route, &Counts::default());
        hook::clear();
        assert_eq!(
            taken.expect_err("another head").to_string(),
            "windows-default.tsv.gz.head is not the head this pass was planned over"
        );
        let left = contents(&directory);
        route.discard().expect("discarded");
        assert!(contents(&directory) == left);
        assert_eq!(
            observed(&directory, CONFIG),
            Some(("fp-2".to_owned(), rows_of(&grown())))
        );
    }
}
