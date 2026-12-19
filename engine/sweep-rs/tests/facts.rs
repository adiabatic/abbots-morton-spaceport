//! The facts file `sweep-font` reads (`sweep::FACTS_FORMAT`) held to the build crate's writer of it, `ams-build sweep-facts`: a unit reads the facts that crate's goldens hold for its mini build (`engine/build-rs/tests/golden/sweep-facts/kerned.json`, over the spec dump and the font its fixtures hold under `engine/build-rs/tests/fixtures/sweep-facts/`) and sweeps the isolated overlay to length 2 with no divergence, and refuses the same facts under another format.

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

/// The binary Cargo built for this crate.
const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");

fn build_crate(path: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../build-rs/tests")
        .join(path)
}

fn overlay_unit(facts: &Path) -> Output {
    Command::new(SWEEP)
        .arg("sweep-font")
        .arg(build_crate("fixtures/sweep-facts/spec.json"))
        .arg(facts)
        .arg(build_crate("fixtures/sweep-facts/Senior.otf"))
        .args(["--max-length=2", "--config=ss10", "--features=ss10"])
        .output()
        .expect("the binary this crate just built runs")
}

#[test]
fn a_unit_reads_the_facts_the_build_crate_writes() {
    let output = overlay_unit(&build_crate("golden/sweep-facts/kerned.json"));
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(output.status.success(), "{stderr}");
    let result: serde_json::Value =
        serde_json::from_slice(&output.stdout).expect("one JSON document");
    let facts: serde_json::Value = serde_json::from_str(
        &std::fs::read_to_string(build_crate("golden/sweep-facts/kerned.json"))
            .expect("the golden"),
    )
    .expect("JSON");
    // Every text of one symbol of the facts' alphabet and of two.
    let symbols = facts["alphabet"].as_array().expect("a list").len();
    assert_eq!(result["sequences"], symbols + symbols * symbols);
    assert_eq!(result["divergences_by_kind"], serde_json::json!({}));
}

#[test]
fn facts_of_another_format_are_refused() {
    let text =
        std::fs::read_to_string(build_crate("golden/sweep-facts/kerned.json")).expect("the golden");
    let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-scratch/facts");
    std::fs::create_dir_all(&directory).expect("makeable");
    let other = directory.join("facts.json");
    std::fs::write(
        &other,
        text.replacen("ams-sweep-facts/2", "ams-sweep-facts/3", 1),
    )
    .expect("writable");
    let output = overlay_unit(&other);
    assert_eq!(output.status.code(), Some(1));
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("the facts are \"ams-sweep-facts/3\", not \"ams-sweep-facts/2\""),
        "{stderr}"
    );
}
