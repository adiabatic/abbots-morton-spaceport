//! What the command-line tests share: the crate's paths, a scratch directory under the gitignored `target/`, a stored fixture's bytes, the intent fixtures and a case of theirs written as a checkout, and one configuration's tables written as a build leaves them, its head file gzipped around its head line and its windows head stamped over it.

#![allow(dead_code)]

use std::path::{Path, PathBuf};

use serde_json::json;
use sha2::Digest as _;

pub fn manifest(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join(path)
}

pub fn read(path: &Path) -> String {
    std::fs::read_to_string(path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
}

/// The scratch directory `name` under `target/test-scratch/<suite>`, cleared first.
pub fn scratch(suite: &str, name: &str) -> PathBuf {
    let directory = manifest("target/test-scratch").join(suite).join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
    directory
}

/// The bytes a gzip member of no optional field holds, the file at `path`: how the read-back fixtures' store keeps a font, a plan or a sidecar.
pub fn unpacked(path: &Path) -> Vec<u8> {
    let member = std::fs::read(path).unwrap_or_else(|error| panic!("{}: {error}", path.display()));
    assert_eq!(
        member[..4],
        [0x1f, 0x8b, 8, 0],
        "{}: a gzip member of no optional field",
        path.display()
    );
    miniz_oxide::inflate::decompress_to_vec(&member[10..member.len() - 8])
        .unwrap_or_else(|error| panic!("{}: {error:?}", path.display()))
}

/// The intent fixtures, `tests/fixtures/intent/cases.json`, which `tests/fixtures/make_intent_fixtures.py` writes.
pub fn intent_fixtures() -> serde_json::Value {
    serde_json::from_str(&read(&manifest("tests/fixtures/intent/cases.json")))
        .expect("the cases are JSON")
}

/// One of the intent fixtures' cases written as a checkout under `root`, its glyph file beside the fixtures' metadata, or neither for a font of runes alone, and its glyph-name map: the read-back request's `intent_sources` over it.
pub fn intent_checkout(
    fixtures: &serde_json::Value,
    case: &serde_json::Value,
    root: &Path,
) -> serde_json::Value {
    let write = |file: &str, held: &serde_json::Value| -> String {
        let path = root.join(file);
        std::fs::create_dir_all(path.parent().expect("a parent")).expect("makeable");
        std::fs::write(&path, held.as_str().expect("a text")).expect("writable");
        path.to_str().expect("Unicode").to_owned()
    };
    let listed: Vec<&str> = fixtures["glyph_files"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|file| file.as_str().expect("a path"))
        .collect();
    let glyph_files = match &case["store"] {
        serde_json::Value::Null => serde_json::Value::Null,
        store => json!([
            write(listed[0], &fixtures["metadata"]),
            write(listed[1], store)
        ]),
    };
    let names = match &case["names"] {
        serde_json::Value::Null => &fixtures["glyph_names"],
        names => names,
    };
    json!({
        "glyphs": case["glyphs"],
        "rune_codepoints": case["rune_codepoints"],
        "glyph_files": glyph_files,
        "glyph_names": write("postscript_glyph_names.yaml", names),
        "root": root,
    })
}

/// The CRC-32 gzip's trailer records, a bit at a time.
fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    for byte in bytes {
        crc ^= u32::from(*byte);
        for _ in 0..8 {
            crc = if crc & 1 == 1 {
                0xEDB8_8320 ^ (crc >> 1)
            } else {
                crc >> 1
            };
        }
    }
    !crc
}

/// `bytes` as one gzip member with no flag, its deflate stream stored blocks.
pub fn gzipped(bytes: &[u8]) -> Vec<u8> {
    let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    let chunks: Vec<&[u8]> = if bytes.is_empty() {
        vec![&[]]
    } else {
        bytes.chunks(0xFFFF).collect()
    };
    for (position, chunk) in chunks.iter().enumerate() {
        member.push(u8::from(position + 1 == chunks.len()));
        let length = u16::try_from(chunk.len()).expect("a stored block holds at most 65535 bytes");
        member.extend_from_slice(&length.to_le_bytes());
        member.extend_from_slice(&(!length).to_le_bytes());
        member.extend_from_slice(chunk);
    }
    member.extend_from_slice(&crc32(bytes).to_le_bytes());
    member.extend_from_slice(&u32::try_from(bytes.len()).expect("small").to_le_bytes());
    member
}

pub fn sha256(bytes: &[u8]) -> String {
    sha2::Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// Writes configuration `config`'s head file around `line`, its windows head stamped `stamp`, and its join table, under `directory`.
pub fn write_tables(directory: &Path, config: &str, line: &str, joins: &str, stamp: &str) {
    let packed = gzipped(line.as_bytes());
    let head_file = format!("windows-{config}.head.json.gz");
    std::fs::write(directory.join(&head_file), &packed).expect("writable");
    let output = format!("windows-{config}.tsv.gz");
    let head = json!({
        "format": "ams-row-delta-head/1",
        "output": output,
        "generation": 1,
        "content": 0,
        "stamps": {
            "inputs": stamp,
            "table_digest": "unread",
            "head_file": {
                "name": head_file,
                "size": packed.len(),
                "sha256": sha256(&packed),
            },
        },
        "base": {"name": format!("{output}.1.base"), "size": 0, "sha256": "unread", "rows": 0, "rows_bytes": 0},
        "segments": [],
        "merge": "key",
    });
    std::fs::write(directory.join(format!("{output}.head")), head.to_string()).expect("writable");
    std::fs::write(directory.join(format!("joins-{config}.tsv")), joins).expect("writable");
}

/// The request's entry for configuration `config`'s tables under `directory`.
pub fn table_entry(directory: &Path, config: &str) -> serde_json::Value {
    let path = |name: String| directory.join(name).to_str().expect("Unicode").to_owned();
    json!({
        "config": config,
        "head": path(format!("windows-{config}.tsv.gz.head")),
        "head_file": path(format!("windows-{config}.head.json.gz")),
        "joins": path(format!("joins-{config}.tsv")),
    })
}
