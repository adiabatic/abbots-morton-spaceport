//! `ams-sweep check-inventory` through its command line, over the mini font `tests/fixtures/make_sweep_run.py` writes (`tests/fixtures/sweep-run/Senior.otf`): an inventory whose text names a glyph the font does not set there gets one problem, in the answer's words, naming what HarfBuzz gives; the same text naming that glyph, or under the overlay its letter's copy, gets none; a position moved a pixel is a problem again; and a file or a flag the subcommand cannot read is refused. Over the mini build ([`mini`]), whose letters kern and join, a text's positions are the ones without the kern lookup and with each join's attachment.

mod mini;

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use serde_json::{Value, json};

const SWEEP: &str = env!("CARGO_BIN_EXE_ams-sweep");
/// ·Pea, which the mini font maps.
const PEA: u32 = 0xE650;

fn font() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/sweep-run/Senior.otf")
}

fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/check-inventory")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("makeable");
    directory
}

/// An inventory of one text, ·Pea alone under `config`, its glyph named `name` at `x`.
fn inventory(name: &str, config: &str, x: i64) -> Value {
    json!({
        "configs": [config],
        "runes": [{"name": "qsPea"}],
        "glyphs": [{"name": name, "rune": 0}],
        "texts": [{"cp": [PEA], "config": 0, "glyphs": [0], "x": [x], "zwnj": [], "notation": "·Pea"}],
    })
}

fn check(directory: &Path, document: &Value, flags: &[String]) -> Output {
    check_over(&font(), directory, document, flags)
}

fn check_over(font: &Path, directory: &Path, document: &Value, flags: &[String]) -> Output {
    let path = directory.join("kern-inventory.json");
    std::fs::write(&path, document.to_string()).expect("writable");
    let mut line = vec![
        "check-inventory".to_owned(),
        font.to_str().expect("Unicode").to_owned(),
        path.to_str().expect("Unicode").to_owned(),
    ];
    line.extend(flags.iter().cloned());
    Command::new(SWEEP).args(&line).output().expect("runs")
}

fn problems(output: &Output) -> Vec<String> {
    assert_eq!(String::from_utf8_lossy(&output.stderr), "");
    assert!(output.status.success());
    let answer: Value = serde_json::from_slice(&output.stdout).expect("JSON");
    assert_eq!(answer["format"], "ams-inventory-check/1");
    assert_eq!(answer["texts"], 1);
    answer["problems"]
        .as_array()
        .expect("a list")
        .iter()
        .map(|problem| problem.as_str().expect("a string").to_owned())
        .collect()
}

/// The glyph HarfBuzz gives where the inventory names another is named in the problem, and naming it instead passes; a moved position is a problem.
#[test]
fn a_text_harfbuzz_sets_otherwise_is_named_and_one_it_sets_alike_passes() {
    let directory = scratch("names");
    let found = problems(&check(
        &directory,
        &inventory("nonesuch", "default", 0),
        &[],
    ));
    let [problem] = found.as_slice() else {
        panic!("one problem: {found:?}");
    };
    let prefix = "texts[0] ·Pea under default: HarfBuzz gives [('";
    assert!(problem.starts_with(prefix), "{problem}");
    let given =
        &problem[prefix.len()..problem[prefix.len()..].find('\'').expect("quoted") + prefix.len()];
    assert_eq!(
        problem,
        &format!("{prefix}{given}', 0)], the inventory [(['nonesuch'], 0)]")
    );
    assert_eq!(
        problems(&check(&directory, &inventory(given, "default", 0), &[])),
        Vec::<String>::new()
    );
    assert_eq!(
        problems(&check(&directory, &inventory(given, "default", 1), &[])),
        [format!(
            "texts[0] ·Pea under default: HarfBuzz gives [('{given}', 0)], the inventory [(['{given}'], 1)]"
        )]
    );
}

/// The inventory's positions are the ink's, before any kern: ·It ends 2 pixels before ·Pea though the font's kern draws the two a pixel closer, and a joined ·Pea sits where its entry meets the exit before it, a pixel left of the advance there.
#[test]
fn a_text_s_positions_leave_the_kern_out_and_the_joins_in() {
    let directory = scratch("positions");
    let build = mini::build("mini", &directory);
    let pair = |points: [u32; 2], names: [&str; 2], x: i64| {
        json!({
            "configs": ["default"],
            "runes": [{"name": "qsPea"}],
            "glyphs": [{"name": names[0], "rune": 0}, {"name": names[1], "rune": 0}],
            "texts": [{"cp": points, "config": 0, "glyphs": [0, 1], "x": [0, x], "zwnj": [], "notation": "the pair"}],
        })
    };
    for (points, names, x) in [
        ([0xE670, PEA], ["qsIt.sole", "qsPea.full"], 2),
        ([PEA, PEA], ["qsPea.half.ex-y6", "qsPea.full.en-y6"], 4),
    ] {
        let found = |x: i64| {
            problems(&check_over(
                build.font("built"),
                &directory,
                &pair(points, names, x),
                &[],
            ))
        };
        assert_eq!(found(x), Vec::<String>::new());
        assert_eq!(
            found(x - 1),
            [format!(
                "texts[0] the pair under default: HarfBuzz gives [('{0}', 0), ('{1}', {x})], the inventory [(['{0}'], 0), (['{1}'], {2})]",
                names[0],
                names[1],
                x - 1
            )]
        );
    }
}

/// Under an overlay configuration the inventory expects each letter's copy, which `--copies=` names, and the font draws ·Pea's copy under ss10.
#[test]
fn an_overlay_text_expects_the_letter_s_copy() {
    let directory = scratch("overlay");
    let copies = directory.join("copies.json");
    std::fs::write(&copies, r#"{"qsPea": "qsPea.ss10"}"#).expect("writable");
    let flags = [
        format!("--copies={}", copies.to_str().expect("Unicode")),
        "--overlay=ss10".to_owned(),
    ];
    assert_eq!(
        problems(&check(
            &directory,
            &inventory("anything", "ss10", 0),
            &flags
        )),
        Vec::<String>::new()
    );
    let found = problems(&check(
        &directory,
        &inventory("anything", "ss10", 0),
        &flags[..1],
    ));
    assert_eq!(
        found,
        [
            "texts[0] ·Pea under ss10: HarfBuzz gives [('qsPea.ss10', 0)], the inventory [(['anything'], 0)]"
        ]
    );
}

/// An inventory that is not JSON or names a glyph it does not list exits 1 with one line; a flag the subcommand does not spell exits 2.
#[test]
fn what_the_check_cannot_read_it_refuses() {
    let directory = scratch("refused");
    let mut broken = inventory("x", "default", 0);
    broken["texts"][0]["glyphs"][0] = json!(3);
    let output = check(&directory, &broken, &[]);
    assert_eq!(output.status.code(), Some(1));
    let error = String::from_utf8_lossy(&output.stderr).into_owned();
    assert!(
        error.starts_with("ams-sweep: ")
            && error
                .ends_with("kern-inventory.json: texts[0].glyphs[0] names none of the 1 it may\n"),
        "{error}"
    );
    let output = check(
        &directory,
        &inventory("x", "default", 0),
        &["--overlay=".to_owned()],
    );
    assert_eq!(output.status.code(), Some(2));
}
