//! The `probe` output: each window's settlement in every configuration [`CONFIGS`] names, or under the one combination of stylistic sets the command line gives, its settled cells and the junctions between them. This documentation is its specification; `engine/tools/probe.py` writes it through this binary.
//!
//! The output is one block per window, in argument order, and each block is what that window writes when probed alone, so the output of several windows is their blocks joined. A block is `=== window <window> ===`, the window's argument uppercased, and then for each configuration in order an empty line, `[<configuration>]`, a note where the configuration needs one, and two lines:
//!
//! - `  note : ` and a sentence, for a combination the build writes no table for and for one with a cosmetic set ([`note`]). Every probe settles from the rune files and reads no table, so the output is what the font built from those files does in the configurations the build has tables for, and the note says where it need not be.
//! - `  cells : ` and each position's cell joined by ` | `, a position being a token of the formed stream, or under the isolated overlay, where nothing forms, a raw token. A cell is `<rune>.<stance>/en=<entry>/ex=<exit>/<adjustments>`: the entry and exit heights by name or `None` where the side does not join, and the adjustment tokens joined by `+`, empty for none. A boundary is its kind with the stance `boundary` (`space.boundary/en=None/ex=None/`), and a letter under the isolated overlay its rune's default stance with neither side joined.
//! - `  junctions : ` and the junction after each position but the last, joined by commas: `y<value>` with the junction height's registry value, or `break` where the position commits none, as a boundary and an overlaid letter never do. A window of one position leaves `  junctions : ` with its trailing space.
//!
//! Every line ends in a newline.

use ams_kernel::index::SpecIndex;
use ams_kernel::types::{BOUNDARY_STANCE, adjustment_text};

use crate::settle::{Outcome, isolated_overlay_active};

/// The configurations a window is probed in when the command line names no sets, in output order, each named by its features joined by `+`, or `default` for none: the settlement configurations and the isolated overlay, as a set those of `conform.SETTLEMENT_CONFIGS` and `conform.OVERLAY_CONFIGS` together, which `engine/test_build_exec.py` holds equal.
pub const CONFIGS: [&str; 7] = [
    "default",
    "ss03",
    "ss05",
    "ss03+ss05",
    "ss04",
    "ss07",
    "ss10",
];

/// A configuration's features: none for `default`, and otherwise the names its `+` separates.
pub fn features_for_config(config: &str) -> Vec<String> {
    if config == "default" {
        return Vec::new();
    }
    config.split('+').map(str::to_owned).collect()
}

/// A combination of sets as its block names it: the features sorted and joined by `+`, or `default` for none.
pub fn config_of(features: &[String]) -> String {
    let mut features = features.to_vec();
    features.sort();
    features.dedup();
    if features.is_empty() {
        return "default".to_owned();
    }
    features.join("+")
}

/// What a reader must know about a configuration's block that its lines do not say, if anything. A cosmetic set redraws unjoined letters once joining has settled, which the cells do not show. A combination that joins letters and is none of [`CONFIGS`] has no table, so the built font, whose rules come from the tables, need not join its letters as the rune files say. Under an isolated overlay nothing joins, whatever other sets are on.
pub fn note(index: &SpecIndex, features: &[String]) -> Option<String> {
    let overlay = |feature: &String| {
        let known = index
            .registry()
            .features
            .iter()
            .find(|(name, _)| index.resolve(*name) == feature)?;
        known.1.overlay.map(|overlay| index.resolve(overlay))
    };
    if isolated_overlay_active(index, features) {
        return None;
    }
    let (cosmetic, joining): (Vec<String>, Vec<String>) = features
        .iter()
        .cloned()
        .partition(|feature| overlay(feature) == Some("cosmetic"));
    let mut sentences = Vec::new();
    let settled = config_of(&joining);
    if !CONFIGS.contains(&settled.as_str()) {
        sentences.push(format!("This is what the rune files say. The build writes no table for {settled}, so the built font may join these letters another way."));
    }
    if !cosmetic.is_empty() {
        sentences.push(format!(
            "{} only redraws unjoined letters, which is not shown here.",
            config_of(&cosmetic)
        ));
    }
    (!sentences.is_empty()).then(|| sentences.join(" "))
}

/// One position's cell as the `cells` line writes it.
fn cell(index: &SpecIndex, outcome: &Outcome) -> String {
    match outcome {
        Outcome::Boundary(kind) => format!("{}.{BOUNDARY_STANCE}/en=None/ex=None/", kind.as_str()),
        Outcome::Overlay { rune, stance } => format!(
            "{}.{}/en=None/ex=None/",
            index.resolve(*rune),
            index.resolve(*stance)
        ),
        Outcome::Settled(trace) => {
            let cell = &trace.settled.cell;
            let side = |height: Option<_>| height.map_or("None", |height| index.resolve(height));
            let adjustments: Vec<String> = cell
                .adjustments
                .iter()
                .map(|token| adjustment_text(index, *token))
                .collect();
            format!(
                "{}.{}/en={}/ex={}/{}",
                index.resolve(cell.rune),
                index.resolve(cell.stance),
                side(cell.entry),
                side(cell.exit),
                adjustments.join("+")
            )
        }
    }
}

/// One position's junction as the `junctions` line writes it.
fn junction(index: &SpecIndex, outcome: &Outcome) -> String {
    let Outcome::Settled(trace) = outcome else {
        return "break".to_owned();
    };
    match trace.settled.junction {
        Some(height) => format!(
            "y{}",
            index
                .y_of(height)
                .expect("every junction height is registry-declared")
        ),
        None => "break".to_owned(),
    }
}

/// One window's block, as the module documentation specifies it: `reports` holds its outcomes in each of `configs`, each configuration given by its features.
pub fn render_window(
    index: &SpecIndex,
    window: &str,
    configs: &[Vec<String>],
    reports: &[Vec<Outcome>],
) -> String {
    let mut out = format!("=== window {window} ===\n");
    for (features, outcomes) in configs.iter().zip(reports) {
        let cells: Vec<String> = outcomes
            .iter()
            .map(|outcome| cell(index, outcome))
            .collect();
        let junctions: Vec<String> = outcomes
            .iter()
            .take(outcomes.len().saturating_sub(1))
            .map(|outcome| junction(index, outcome))
            .collect();
        out.push_str(&format!("\n[{}]\n", config_of(features)));
        if let Some(note) = note(index, features) {
            out.push_str(&format!("  note : {note}\n"));
        }
        out.push_str(&format!("  cells : {}\n", cells.join(" | ")));
        out.push_str(&format!("  junctions : {}\n", junctions.join(",")));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::literals::Codepoint;
    use crate::settle::{Modes, Request, Settler};
    use ams_kernel::index::fixtures;
    use ams_kernel::types::TokenKind;

    /// A configuration token reads as its features.
    #[test]
    fn a_configuration_reads_as_its_features() {
        assert!(features_for_config("default").is_empty());
        assert_eq!(features_for_config("ss03+ss05"), ["ss03", "ss05"]);
    }

    /// A combination is named by its sets in order, however they were given, and none of the configurations probed by default carries a note.
    #[test]
    fn a_combination_is_named_by_its_sets_in_order() {
        let sets = |names: &[&str]| -> Vec<String> {
            names.iter().map(|name| (*name).to_owned()).collect()
        };
        assert_eq!(config_of(&[]), "default");
        assert_eq!(config_of(&sets(&["ss07", "ss03", "ss07"])), "ss03+ss07");
        let index = fixtures::mini();
        for config in CONFIGS {
            let features = features_for_config(config);
            assert_eq!(config_of(&features), config);
            assert_eq!(note(&index, &features), None, "{config}");
        }
        assert!(
            note(&index, &sets(&["ss07", "ss03"]))
                .is_some_and(|note| note.contains("no table for ss03+ss07,"))
        );
    }

    /// A block names the window and gives each configuration's cells and junctions: a settled letter with its heights, a boundary as its kind with no junction after it, and an overlaid letter with neither side joined.
    #[test]
    fn a_block_lists_each_configurations_cells_and_junctions() {
        let index = fixtures::mini();
        let mut settler = Settler::new(&index, "spec.json", Modes::default());
        let codepoints: Vec<Codepoint> = [0xE650, 0xE652].into_iter().map(Codepoint::of).collect();
        let settled = settler
            .settle(&[Request::new(codepoints, &[])])
            .expect("the fixture settles")
            .remove(0);
        let boundary = vec![Outcome::Boundary(TokenKind::Space)];
        let overlay = vec![
            Outcome::Overlay {
                rune: fixtures::sym(&index, "qsTea"),
                stance: fixtures::sym(&index, "full"),
            },
            Outcome::Boundary(TokenKind::Zwnj),
        ];
        let configs = ["default", "ss03", "ss05"].map(features_for_config);
        let block = render_window(&index, "E650:E652", &configs, &[settled, boundary, overlay]);
        let cells = block
            .lines()
            .filter(|line| line.starts_with("  cells : "))
            .collect::<Vec<_>>();
        assert!(block.starts_with("=== window E650:E652 ===\n\n[default]\n"));
        assert_eq!(cells[1], "  cells : space.boundary/en=None/ex=None/");
        assert_eq!(
            cells[2],
            "  cells : qsTea.full/en=None/ex=None/ | zwnj.boundary/en=None/ex=None/"
        );
        assert!(
            block.contains("\n[ss03]\n  cells : space.boundary/en=None/ex=None/\n  junctions : \n")
        );
        assert!(block.contains("\n[ss05]\n  cells : qsTea.full/en=None/ex=None/ | zwnj.boundary/en=None/ex=None/\n  junctions : break\n"));
        assert_eq!(block.matches("\n[").count(), 3);
    }
}
