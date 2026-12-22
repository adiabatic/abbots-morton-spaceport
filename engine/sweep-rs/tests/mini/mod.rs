//! The mini builds `tests/fixtures/make_sweep_mini.py` writes, which `sweep_font.rs` and `sweep_run.rs` run real units over: the store's files unpacked into a test's scratch directory, the manifest's texts, and the edits of the facts that stand for a perturbed build (a minted name the font lacks, every exit anchor a pixel off, the kern assignment zeroed, without leading sides or absent, the cosmetic renames misspelled). The writer's module doc says what each build and file is.

#![allow(dead_code)]

use std::collections::BTreeMap;
use std::io::{Read as _, Write as _};
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use serde_json::Value;

/// One pixel in font units: an anchor a pixel off moves by this much.
pub const PIXEL: i64 = 50;
/// The most a watched process may hold resident, and the longest it may run, before it is killed.
const WATCH_BYTES: u64 = 1_000_000_000;
const WATCH_SECONDS: u64 = 120;

fn crate_path(relative: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join(relative)
}

/// The manifest the writer wrote.
pub fn manifest() -> &'static Value {
    static MANIFEST: OnceLock<Value> = OnceLock::new();
    MANIFEST.get_or_init(|| {
        let path = crate_path("tests/fixtures/sweep-mini/manifest.json");
        let text = std::fs::read_to_string(&path)
            .unwrap_or_else(|error| panic!("{}: {error}", path.display()));
        serde_json::from_str(&text).expect("the manifest is JSON")
    })
}

/// A stored file's bytes, from its gzip member of no optional field.
pub fn unpack(digest: &str, kind: &str) -> Vec<u8> {
    let path = crate_path(&format!(
        "tests/fixtures/sweep-mini/store/{digest}.{kind}.gz"
    ));
    let member = std::fs::read(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    assert_eq!(
        member[..4],
        [0x1f, 0x8b, 8, 0],
        "{}: a gzip member of no optional field",
        path.display()
    );
    miniz_oxide::inflate::decompress_to_vec(&member[10..member.len() - 8])
        .unwrap_or_else(|error| panic!("{}: {error:?}", path.display()))
}

/// A scratch directory of the crate's own under `target/`, cleared first.
pub fn scratch(group: &str, name: &str) -> PathBuf {
    let directory = crate_path("target/test-scratch").join(group).join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// The settlement mode flags every unit takes.
pub fn settlement_flags() -> Vec<String> {
    manifest()["settlement_flags"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|flag| flag.as_str().expect("a flag").to_owned())
        .collect()
}

/// One build of the manifest, unpacked: its spec's dump, its fonts and their facts by the manifest's names, its alphabet, its listed texts and its ligatures' letters.
pub struct Build {
    pub directory: PathBuf,
    pub spec: PathBuf,
    pub fonts: BTreeMap<String, PathBuf>,
    pub facts: BTreeMap<String, Value>,
    pub alphabet: Vec<char>,
    pub listed: Vec<String>,
    pub ligatures: Vec<String>,
}

fn texts(value: &Value) -> Vec<String> {
    value
        .as_array()
        .expect("a list")
        .iter()
        .map(|text| text.as_str().expect("a text").to_owned())
        .collect()
}

/// The build `name` (`mini` or `leaky`) unpacked into `directory`.
pub fn build(name: &str, directory: &Path) -> Build {
    let entry = &manifest()[name];
    std::fs::create_dir_all(directory).expect("the build's directory is makeable");
    let spec = directory.join("spec.json");
    std::fs::write(
        &spec,
        unpack(entry["spec"].as_str().expect("a hash"), "json"),
    )
    .expect("writable");
    let mut fonts = BTreeMap::new();
    let mut facts: BTreeMap<String, Value> = BTreeMap::new();
    for (variant, digest) in entry["fonts"].as_object().expect("fonts") {
        let path = directory.join(format!("{variant}.otf"));
        std::fs::write(&path, unpack(digest.as_str().expect("a hash"), "otf")).expect("writable");
        fonts.insert(variant.clone(), path);
        let written = unpack(entry["facts"][variant].as_str().expect("a hash"), "json");
        facts.insert(
            variant.clone(),
            serde_json::from_slice(&written).expect("the facts are JSON"),
        );
    }
    let alphabet = facts["built"]["alphabet"]
        .as_array()
        .expect("an alphabet")
        .iter()
        .map(|point| {
            char::from_u32(u32::try_from(point.as_u64().expect("a code point")).expect("small"))
                .expect("a char")
        })
        .collect();
    Build {
        directory: directory.to_path_buf(),
        spec,
        fonts,
        facts,
        alphabet,
        listed: texts(&entry["listed"]),
        ligatures: texts(&entry["ligatures"]),
    }
}

impl Build {
    pub fn font(&self, variant: &str) -> &Path {
        &self.fonts[variant]
    }

    /// `facts` written as `<name>.json` in the build's directory, as the facts binary writes a file.
    pub fn write_facts(&self, name: &str, facts: &Value) -> PathBuf {
        let path = self.directory.join(format!("{name}.json"));
        std::fs::write(
            &path,
            format!("{}\n", serde_json::to_string(facts).expect("JSON")),
        )
        .expect("writable");
        path
    }

    /// The position of `symbol` in the alphabet.
    pub fn rank(&self, symbol: char) -> usize {
        self.alphabet
            .iter()
            .position(|&one| one == symbol)
            .expect("a symbol of the alphabet")
    }

    /// `texts` in sweep order: by length, then by rank over the alphabet symbol by symbol.
    pub fn sweep_order(&self, texts: &mut [String]) {
        texts.sort_by_key(|text| {
            (
                text.chars().count(),
                text.chars()
                    .map(|symbol| self.rank(symbol))
                    .collect::<Vec<_>>(),
            )
        });
    }
}

/// The facts with the first `qsTea` cell by label minted as `qsTea.misnamed`, a name the font does not hold, so its old glyph is no minted cell's and has no anchor.
pub fn misnamed(facts: &Value) -> Value {
    let mut edited = facts.clone();
    let cells = edited["cells"].as_array_mut().expect("cells");
    let at = cells
        .iter()
        .position(|cell| cell[0].as_str().expect("a label").split('.').next() == Some("qsTea"))
        .expect("a qsTea cell");
    let old = cells[at][1].as_str().expect("a name").to_owned();
    cells[at][1] = Value::from("qsTea.misnamed");
    let still_named = cells
        .iter()
        .any(|cell| cell[1].as_str() == Some(old.as_str()));
    if !still_named && !edited["anchors"].is_null() {
        let glyph = edited["glyphs"]
            .as_array()
            .expect("glyphs")
            .iter()
            .position(|name| name.as_str() == Some(old.as_str()))
            .expect("the cell's glyph");
        edited["anchors"][glyph] = serde_json::json!([null, null]);
    }
    edited
}

/// The facts with every exit anchor a pixel to the right.
pub fn shifted(facts: &Value) -> Value {
    let mut edited = facts.clone();
    for anchors in edited["anchors"].as_array_mut().expect("anchors") {
        if let Some(exit) = anchors[1].as_array_mut() {
            exit[0] = Value::from(exit[0].as_i64().expect("an x") + PIXEL);
        }
    }
    edited
}

/// The facts with every kern value zero.
pub fn zeroed(facts: &Value) -> Value {
    let mut edited = facts.clone();
    for value in edited["kern"]["values"].as_array_mut().expect("values") {
        value[2] = Value::from(0);
    }
    edited
}

/// The facts with no leading side.
pub fn unled(facts: &Value) -> Value {
    let mut edited = facts.clone();
    edited["kern"]["leading"] = serde_json::json!({});
    edited
}

/// The facts with no kern assignment, so no kerned advance is checked.
pub fn unkerned(facts: &Value) -> Value {
    let mut edited = facts.clone();
    edited["kern"] = Value::Null;
    edited
}

/// The facts with every cosmetic copy's name spelled wrong in each cosmetic configuration's renames.
pub fn renamed(facts: &Value) -> Value {
    let mut edited = facts.clone();
    for entry in edited["cosmetic"].as_array_mut().expect("cosmetic") {
        for pair in entry[1].as_array_mut().expect("renames") {
            let copy = pair[1].as_str().expect("a copy").to_owned();
            pair[1] = Value::from(format!("{copy}.wrong"));
        }
    }
    edited
}

/// The facts edit `name` names, or the facts as they are for `built`.
pub fn perturbed(facts: &Value, name: &str) -> Value {
    match name {
        "built" | "doubled" | "swapped" => facts.clone(),
        "misnamed" => misnamed(facts),
        "shifted" => shifted(facts),
        "zeroed" => zeroed(facts),
        "unled" => unled(facts),
        "unkerned" => unkerned(facts),
        "renamed" => renamed(facts),
        other => panic!("no perturbation {other}"),
    }
}

/// The font a perturbation sweeps: its own for `doubled` and `swapped`, the built one otherwise.
pub fn perturbed_font(name: &str) -> &'static str {
    match name {
        "doubled" => "doubled",
        "swapped" => "swapped",
        _ => "built",
    }
}

/// The resident bytes of `pid`, or 0 once it is gone.
fn resident(pid: u32) -> u64 {
    Command::new("ps")
        .args(["-o", "rss=", "-p", &pid.to_string()])
        .output()
        .ok()
        .and_then(|output| String::from_utf8(output.stdout).ok())
        .and_then(|text| text.trim().parse::<u64>().ok())
        .map_or(0, |kib| kib * 1024)
}

/// Runs `command` with `stdin` on its standard input, killing it once it holds more than 1 GB resident or has run 120 seconds, which fails the test.
pub fn watched(mut command: Command, stdin: &[u8]) -> Output {
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("the binary runs");
    let mut input = child.stdin.take().expect("stdin");
    let data = stdin.to_vec();
    let writer = std::thread::spawn(move || {
        let _ = input.write_all(&data);
    });
    let mut stdout = child.stdout.take().expect("stdout");
    let mut stderr = child.stderr.take().expect("stderr");
    let out = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = stdout.read_to_end(&mut bytes);
        bytes
    });
    let err = std::thread::spawn(move || {
        let mut bytes = Vec::new();
        let _ = stderr.read_to_end(&mut bytes);
        bytes
    });
    let started = Instant::now();
    let mut killed = None;
    let status = loop {
        if let Some(status) = child.try_wait().expect("waitable") {
            break status;
        }
        if killed.is_none() {
            let held = resident(child.id());
            if held > WATCH_BYTES || started.elapsed() > Duration::from_secs(WATCH_SECONDS) {
                let _ = child.kill();
                killed = Some(format!("held {held} bytes after {:?}", started.elapsed()));
            }
        }
        std::thread::sleep(Duration::from_millis(50));
    };
    let _ = writer.join();
    let output = Output {
        status,
        stdout: out.join().expect("read"),
        stderr: err.join().expect("read"),
    };
    if let Some(why) = killed {
        panic!("the watchdog killed the binary: it {why}");
    }
    output
}
