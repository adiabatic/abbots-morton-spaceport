//! What the tests of the glyph chain's run share: the sources beside the kern inventory's `mini-kernable` fixture, and the `ams-build after-tables` request a build makes over them.

use std::path::Path;

use serde_json::{Value, json};

use crate::support::{manifest, read};

pub const FIXTURE: &str = "tests/fixtures/kern-inventory/mini-kernable";
pub const PAGES: [&str; 2] = ["site/the-manual.html", "site/index.html"];
pub const LEFTOVER: &str = "Senior-Regular.layout-base.json";

pub fn path_text(path: &Path) -> String {
    path.to_str().expect("Unicode").to_owned()
}

/// Writes under `input` a glyph store of two letters and the glyph-name map.
pub fn sources(input: &Path) {
    let fixture = manifest(FIXTURE);
    std::fs::create_dir_all(input.join("store")).expect("makeable");
    std::fs::copy(
        manifest("tests/fixtures/compile/glyph_data/metadata.yaml"),
        input.join("store/metadata.yaml"),
    )
    .expect("copyable");
    std::fs::write(
        input.join("store/letters.yaml"),
        "glyphs:\n  A.prop:\n    bitmap: [\" # \", \"# #\", \"###\", \"# #\"]\n  a.prop:\n    bitmap: [\"## \", \"###\"]\n",
    )
    .expect("writable");
    std::fs::write(
        input.join("names.yaml"),
        glyph_names(&read(&fixture.join("spec.json"))),
    )
    .expect("writable");
}

/// The request a build's run makes over the sources [`sources`] writes under `input` and the tables `entries` names, which are stamped `stamp`: everything written under `out`, the shipped order to a file there, and the inventory built from the fixture's page and glyph-name map.
pub fn request(input: &Path, out: &Path, stamp: &str, entries: &[Value]) -> Value {
    let fixture = manifest(FIXTURE);
    let at = |name: &str| path_text(&out.join(name));
    let mut chain = json!({
        "format": "ams-glyph-chain-request/1",
        "inputs": stamp,
        "tables": entries,
        "outputs": {"kern_tsv": null, "kern_classes": null, "glyph_facts": null, "summary": null},
        "answered": [],
        "emit": {
            "midword": null,
            "outputs": {
                "substitution": null,
                "cursive": null,
                "kern": null,
                "behavior_classes": at("behavior_classes.json"),
                "emitted_order": null,
                "plan": null,
            },
            "answered": ["emitted_order", "plan"],
            "contexts": true,
        },
        "compile": {
            "glyph_files": [
                path_text(&input.join("store/letters.yaml")),
                path_text(&input.join("store/metadata.yaml")),
            ],
            "glyph_names": path_text(&input.join("names.yaml")),
            "outputs": {"regular": at("Senior-Regular.otf"), "bold": at("Senior-Bold.otf")},
            "fea": at("Senior.fea"),
        },
    });
    let extras: Value =
        serde_json::from_str(&read(&fixture.join("extras.json"))).expect("extras.json");
    for (key, value) in extras.as_object().expect("an object") {
        chain[key] = value.clone();
    }
    json!({
        "format": "ams-after-tables-request/1",
        "chain": chain,
        "outputs": {
            "kern_tsv": at("kern.tsv"),
            "readback_summary": at("readback_summary.json"),
            "kern_classes": at("kern-classes.json"),
            "glyph_facts": at("Senior.glyph-facts.json"),
            "pipeline_summary": at("pipeline_summary.json"),
        },
        "leftover": at(LEFTOVER),
        "ship": at("shipped-order.bin"),
        "commit": "95521363",
        "root": path_text(input),
        "inventory": {
            "pages": PAGES.iter().map(|name| json!({"name": name, "path": path_text(&fixture.join(name))})).collect::<Vec<_>>(),
            "glyph_names": path_text(&fixture.join("glyph-names.yaml")),
            "target": at("kern-inventory.json"),
        },
    })
}

/// A glyph-name map that gives each rune of the dump `spec` with a code point that code point, as `postscript_glyph_names.yaml` names the letters, so the compile maps each where its rune file does.
fn glyph_names(spec: &str) -> String {
    let spec: Value = serde_json::from_str(spec).expect("JSON");
    let mut names = String::new();
    for (name, rune) in spec["runes"].as_object().expect("the dump's runes") {
        if let Some(codepoint) = rune["codepoint"].as_u64() {
            names.push_str(&format!("{name}: {codepoint}\n"));
        }
    }
    names
}
