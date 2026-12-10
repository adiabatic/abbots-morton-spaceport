//! Glyph minting, the glyph chain's first stage, as `run_build.mint_cell_glyphs`, `run_build.mint_raw_glyphs`, `fixtures.mint_cosmetic_glyphs`, `fixtures.mint_variation_glyphs` and `run_build.namer_dot_glyphs` mint for the callers that mint in Python: every glyph record the chain mints from the spec, the tables and the inputs the spec dump leaves out, each keyed by a cell.
//!
//! - **Settled cells.** Every cell some configuration's windows head lists as reachable whose rune the spec models, once, in the order of its label (`settle.cell_label`, compared as text), realized ([`crate::geometry::realize`]) by its plan ([`crate::surface::resolve_cell`]) under its label, which must be at most 63 bytes (`geometry.MAX_GLYPH_NAME_BYTES`). Two cells with one label are an error.
//! - **Raw glyphs**, keyed under the synthetic stance `cmap` (`run_build.RAW_STANCE`), for each rune in the spec's order: the bare cmap glyph, the rune's isolated cell ([`crate::surface::isolated_cell`]) realized under the rune's name with its anchors, its coverage-only entry and its safety checks stripped, keyed `(rune, cmap)`; then, among the copies, which are the bare glyph under another name: for a letter (a rune with a code point and no sequence) the ss10 copy `<rune>.ss10`, keyed with the adjustment `ss10`; a marker copy for each non-empty subset of the rune's marker features (`emit_gsub.marker_states` over `model.relevant_marker_features`, in mask order), named and keyed `<rune>.<features>`, the subset's features sorted and joined by `_` (`qsTea.ss03_ss05`, `model.marker_glyph_name`); a rune's marker features are the sets its unlocks name and each set one of its own policy records is gated on that no rune's unlock names; and the locked copy `<name>.noentry` of the bare name and of each marker name, keyed with the adjustments `locked` and that name.
//! - **Cosmetic copies.** For each settled cell with no entry and no exit, the first `cosmetic:` record of its rune whose stance is the cell's and whose feature is a cosmetic set (`model.cosmetic_record`, a registry feature whose `overlay` is `cosmetic`) gives a copy named `<cell glyph>.<feature>`: the cell's record with the record's drawing as it is written and its `y_offset`. The copies come in name order, keyed `(rune, cmap)` with the cell's adjustments, the feature and the copy's name; each cosmetic set substitutes its cells' glyphs by their copies.
//! - **Variation glyphs.** For each variation selector in code point order whose fonts include `senior`, and each rune it names that the spec models with a code point: the unjoined cell of the named stance. A settled cell is named by its own glyph and minted nothing more (`settled cell`); otherwise the cell is drawn by [`crate::surface::variation_plan`] under its label, its anchors, coverage-only entry and safety checks stripped. Each sequence maps the selector and the rune's code point to the glyph, and its report records the selector as `U+XXXX`, the rune, the stance, the glyph and which drawing it is.
//! - **The namer dot's pair**, `periodcentered` and `periodcentered.lowered`, each its drawing in `glyph_data/punctuation.yaml` (the `.prop` record) with no anchor, keyed `(name, cmap)`.

use ams_kernel::hash::{HashMap, HashSet};
use ams_kernel::kern_input::GlyphRecord;

use crate::geometry::realize;
use crate::surface::{isolated_cell, resolve_cell, variation_plan};
use crate::view::{Cell, View, cell as make_cell, checked_cell};

/// `run_build.RAW_STANCE`, the stance every raw glyph is keyed under.
pub const RAW_STANCE: &str = "cmap";
/// `geometry.MAX_GLYPH_NAME_BYTES`.
pub const MAX_GLYPH_NAME_BYTES: usize = 63;
/// The font a variation selector must name for Senior to carry its sequences.
pub const SENIOR: &str = "senior";

/// One `cosmetic:` record of a rune: its set, its stance and its drawing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CosmeticRecord {
    pub feature: String,
    pub stance: String,
    pub bitmap: Vec<String>,
    pub y_offset: i64,
}

/// One variation selector's sequences, `model.VariationSelector`: the fonts that carry them and, for each rune, the stance whose unjoined drawing it selects.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct VariationSelector {
    pub selector: i64,
    pub fonts: Vec<String>,
    pub runes: Vec<(String, String)>,
}

/// One of the namer dot's drawings.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Drawing {
    pub name: String,
    pub bitmap: Vec<String>,
    pub y_offset: i64,
}

/// What minting reads besides the spec and the tables: what the spec dump leaves out (each rune's `cosmetic:` records, the registry's variation sequences) and the namer dot's drawings.
#[derive(Clone, Debug, Default)]
pub struct Extras {
    pub cosmetic: Vec<(String, Vec<CosmeticRecord>)>,
    pub variation_sequences: Vec<VariationSelector>,
    pub namer_dots: Vec<Drawing>,
}

/// One variation sequence's record for `pipeline_summary.json`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct VariationReport {
    pub selector: i64,
    pub rune: String,
    pub stance: String,
    pub glyph: String,
    pub drawn: &'static str,
}

/// A cell keyed glyph record list, in minting order.
pub type Records = Vec<(Cell, GlyphRecord)>;

/// Every minted glyph, as the module docstring says.
#[derive(Clone, Debug, Default)]
pub struct Minted {
    pub cells: Records,
    pub bare: Records,
    pub copies: Records,
    /// Each letter's ss10 copy, `(rune, copy)`, in the spec's rune order.
    pub ss10_copies: Vec<(String, String)>,
    pub cosmetic: Records,
    /// Each cosmetic set's substitutions, `(feature, [(cell glyph, copy)])`, in the order the copies are minted.
    pub cosmetic_substitutions: Vec<(String, Vec<(String, String)>)>,
    /// Each cosmetic copy's name with the settled cell it copies, in the settled cells' order (`kern.KernResolution.cosmetic_sources`).
    pub cosmetic_sources: Vec<(String, Cell)>,
    pub variation: Records,
    /// Each selector's sequences, `(selector, [(code point, glyph)])`, in code point order of the selectors.
    pub sequences: Vec<(i64, Vec<(i64, String)>)>,
    pub report: Vec<VariationReport>,
    pub dots: Records,
}

fn raw_cell(rune: &str, adjustments: Vec<String>) -> Cell {
    Cell {
        rune: rune.to_owned(),
        stance: RAW_STANCE.to_owned(),
        entry: None,
        exit: None,
        adjustments,
    }
}

/// The record with its anchors, its coverage-only entry and its safety checks stripped.
fn stripped(mut record: GlyphRecord) -> GlyphRecord {
    record.entry = None;
    record.exit = None;
    record.entry_curs_only = None;
    record.safety_checks.clear();
    record
}

fn renamed(record: &GlyphRecord, name: &str) -> GlyphRecord {
    GlyphRecord {
        name: name.to_owned(),
        ..record.clone()
    }
}

/// The settled cells' records, as the module docstring says. `reachable` is each configuration's reachable cells, in table order.
pub fn mint_cells<'c>(
    view: View<'_>,
    reachable: impl IntoIterator<Item = &'c Cell>,
) -> Result<Records, String> {
    let mut seen: HashSet<&Cell> = HashSet::default();
    let mut labeled: Vec<(String, &Cell)> = Vec::new();
    for cell in reachable {
        if view.rune(&cell.rune).is_none() || !seen.insert(cell) {
            continue;
        }
        checked_cell(cell)?;
        labeled.push((view.label(cell)?, cell));
    }
    labeled.sort_by(|left, right| left.0.cmp(&right.0));
    let mut records = Vec::with_capacity(labeled.len());
    for (position, (label, cell)) in labeled.iter().enumerate() {
        if position > 0 && labeled[position - 1].0 == *label {
            return Err(format!("two settled cells share the label {label}"));
        }
        if label.len() > MAX_GLYPH_NAME_BYTES {
            return Err(format!(
                "cell label '{label}' exceeds {MAX_GLYPH_NAME_BYTES} bytes"
            ));
        }
        let plan = resolve_cell(view, cell)?;
        records.push(((*cell).clone(), realize(view, cell, &plan, label)?));
    }
    Ok(records)
}

/// Each rune's marker features, `model.ResolvedSpec.marker_features`: the sets its unlocks name, and each set one of its own policy records is gated on that no rune's unlock names, sorted.
pub fn marker_features(view: View<'_>) -> HashMap<String, Vec<String>> {
    let mut unlocks: Vec<(&str, Vec<&str>)> = Vec::new();
    let mut every: HashSet<&str> = HashSet::default();
    for (name, rune) in view.runes() {
        let mut features = Vec::new();
        for (_, stance) in rune.stances.iter() {
            for unlock in &stance.surface.unlocks {
                let feature = view.text(unlock.feature);
                every.insert(feature);
                features.push(feature);
            }
        }
        unlocks.push((name, features));
    }
    let mut markers = HashMap::default();
    for ((name, rune), (_, own)) in view.runes().zip(&unlocks) {
        let mut features: Vec<String> = own.iter().map(|feature| (*feature).to_owned()).collect();
        let policy = &rune.policy;
        for record in policy
            .refuse
            .iter()
            .chain(&policy.prefer)
            .chain(&policy.extend)
            .chain(&policy.contract)
            .chain(&policy.resolve)
        {
            if let Some(feature) = record.when.feature.map(|feature| view.text(feature))
                && !every.contains(feature)
            {
                features.push(feature.to_owned());
            }
        }
        features.sort();
        features.dedup();
        if !features.is_empty() {
            markers.insert(name.to_owned(), features);
        }
    }
    markers
}

/// The marker copy names of a rune with `features`, one for each non-empty subset in mask order (bit `k` of the mask for the `k`th feature), each `<rune>.<the subset's features sorted, joined by _>`, as `qsTea.ss03_ss05`: `emit_gsub.marker_states` keyed by `model.marker_glyph_name`.
pub fn marker_names(rune: &str, features: &[String]) -> Vec<String> {
    let mut names = Vec::new();
    for mask in 1usize..(1 << features.len()) {
        let mut active: Vec<&str> = features
            .iter()
            .enumerate()
            .filter(|(position, _)| mask & (1 << position) != 0)
            .map(|(_, feature)| feature.as_str())
            .collect();
        active.sort_unstable();
        names.push(format!("{rune}.{}", active.join("_")));
    }
    names
}

/// What [`mint_raw`] mints: the bare cmap glyphs, the copies, and each letter's ss10 copy as `(rune, copy)`.
pub type Raw = (Records, Records, Vec<(String, String)>);

/// The raw glyphs, the copies and the letters' ss10 copies, as the module docstring says.
pub fn mint_raw(view: View<'_>) -> Result<Raw, String> {
    let markers = marker_features(view);
    let mut bare = Vec::new();
    let mut copies = Vec::new();
    let mut ss10 = Vec::new();
    for (name, rune) in view.runes() {
        let isolated = isolated_cell(view, name)?;
        let plan = resolve_cell(view, &isolated)?;
        let record = stripped(realize(view, &isolated, &plan, name)?);
        if rune.sequence.as_ref().is_none_or(Vec::is_empty) && rune.codepoint.is_some() {
            let copy = format!("{name}.ss10");
            copies.push((
                raw_cell(name, vec!["ss10".to_owned()]),
                renamed(&record, &copy),
            ));
            ss10.push((name.to_owned(), copy));
        }
        let mut live = vec![name.to_owned()];
        for marker in marker_names(name, markers.get(name).map_or(&[][..], Vec::as_slice)) {
            copies.push((raw_cell(&marker, Vec::new()), renamed(&record, &marker)));
            live.push(marker);
        }
        for raw in live {
            let locked = format!("{raw}.noentry");
            copies.push((
                raw_cell(name, vec!["locked".to_owned(), raw]),
                renamed(&record, &locked),
            ));
        }
        bare.push((raw_cell(name, Vec::new()), record));
    }
    Ok((bare, copies, ss10))
}

/// What [`mint_cosmetic`] mints: the copies, each set's substitutions and each copy's source cell.
pub type Cosmetic = (
    Records,
    Vec<(String, Vec<(String, String)>)>,
    Vec<(String, Cell)>,
);

/// The cosmetic copies, each set's substitutions and each copy's source cell, as the module docstring says.
pub fn mint_cosmetic(view: View<'_>, extras: &Extras, cells: &Records) -> Cosmetic {
    let cosmetic = view.overlay_features("cosmetic");
    let mut copies: Vec<(String, &Cell, &GlyphRecord, &CosmeticRecord)> = Vec::new();
    for (cell, record) in cells {
        if let Some(drawing) = cosmetic_record(extras, cell, &cosmetic) {
            copies.push((
                format!("{}.{}", record.name, drawing.feature),
                cell,
                record,
                drawing,
            ));
        }
    }
    let sources: Vec<(String, Cell)> = copies
        .iter()
        .map(|(name, cell, _, _)| (name.clone(), (*cell).clone()))
        .collect();
    copies.sort_by(|left, right| left.0.cmp(&right.0));
    let mut minted = Vec::with_capacity(copies.len());
    let mut substitutions: Vec<(String, Vec<(String, String)>)> = Vec::new();
    for (name, cell, source, drawing) in copies {
        let mut adjustments = cell.adjustments.clone();
        adjustments.push(drawing.feature.clone());
        adjustments.push(name.clone());
        minted.push((
            raw_cell(&cell.rune, adjustments),
            GlyphRecord {
                name: name.clone(),
                bitmap: drawing.bitmap.clone(),
                y_offset: drawing.y_offset,
                ..source.clone()
            },
        ));
        let slot = match substitutions
            .iter()
            .position(|(feature, _)| *feature == drawing.feature)
        {
            Some(slot) => slot,
            None => {
                substitutions.push((drawing.feature.clone(), Vec::new()));
                substitutions.len() - 1
            }
        };
        substitutions[slot].1.push((source.name.clone(), name));
    }
    (minted, substitutions, sources)
}

/// The `cosmetic:` record that redraws `cell` under one of `features`, `model.cosmetic_record`: none for a cell with an entry or an exit.
pub fn cosmetic_record<'e>(
    extras: &'e Extras,
    cell: &Cell,
    features: &[&str],
) -> Option<&'e CosmeticRecord> {
    if cell.entry.is_some() || cell.exit.is_some() {
        return None;
    }
    extras
        .cosmetic
        .iter()
        .find(|(rune, _)| *rune == cell.rune)?
        .1
        .iter()
        .find(|record| record.stance == cell.stance && features.contains(&record.feature.as_str()))
}

/// What [`mint_variation`] mints: the variation glyphs, each selector's sequences and their report.
pub type Variation = (
    Records,
    Vec<(i64, Vec<(i64, String)>)>,
    Vec<VariationReport>,
);

/// The variation glyphs, the sequences and their report, as the module docstring says.
pub fn mint_variation(
    view: View<'_>,
    extras: &Extras,
    cells: &Records,
) -> Result<Variation, String> {
    let settled: HashMap<&Cell, &GlyphRecord> =
        cells.iter().map(|(cell, record)| (cell, record)).collect();
    let mut selectors: Vec<&VariationSelector> = extras.variation_sequences.iter().collect();
    selectors.sort_by_key(|entry| entry.selector);
    let mut glyphs: Records = Vec::new();
    let mut sequences: Vec<(i64, Vec<(i64, String)>)> = Vec::new();
    let mut report = Vec::new();
    for entry in selectors {
        if !entry.fonts.iter().any(|font| font == SENIOR) {
            continue;
        }
        for (rune_name, stance) in &entry.runes {
            let Some(codepoint) = view.rune(rune_name).and_then(|rune| rune.codepoint) else {
                continue;
            };
            let cell = make_cell(rune_name, stance, None, None);
            checked_cell(&cell)?;
            let (name, drawn) = match settled.get(&cell) {
                Some(record) => (record.name.clone(), "settled cell"),
                None => {
                    let name = view.label(&cell)?;
                    let (plan, drawn) = variation_plan(view, &cell);
                    let record = stripped(realize(view, &cell, &plan, &name)?);
                    match glyphs.iter_mut().find(|(held, _)| *held == cell) {
                        Some(slot) => slot.1 = record,
                        None => glyphs.push((cell.clone(), record)),
                    }
                    (name, drawn)
                }
            };
            let slot = match sequences
                .iter()
                .position(|(selector, _)| *selector == entry.selector)
            {
                Some(slot) => slot,
                None => {
                    sequences.push((entry.selector, Vec::new()));
                    sequences.len() - 1
                }
            };
            let mapped = &mut sequences[slot].1;
            match mapped.iter_mut().find(|(held, _)| *held == codepoint) {
                Some(found) => found.1 = name.clone(),
                None => mapped.push((codepoint, name.clone())),
            }
            report.push(VariationReport {
                selector: entry.selector,
                rune: rune_name.clone(),
                stance: stance.clone(),
                glyph: name,
                drawn,
            });
        }
    }
    Ok((glyphs, sequences, report))
}

/// The namer dot's two glyphs, keyed `(name, cmap)`, in the order the request lists them.
pub fn mint_dots(extras: &Extras) -> Records {
    extras
        .namer_dots
        .iter()
        .map(|drawing| {
            (
                raw_cell(&drawing.name, Vec::new()),
                GlyphRecord {
                    name: drawing.name.clone(),
                    bitmap: drawing.bitmap.clone(),
                    y_offset: drawing.y_offset,
                    entry: None,
                    exit: None,
                    entry_curs_only: None,
                    advance_width: None,
                    exit_ink_y: None,
                    convention_exempt: Vec::new(),
                    safety_checks: Vec::new(),
                    provenance: String::new(),
                },
            )
        })
        .collect()
}

/// Every minted glyph over the tables' reachable cells.
pub fn mint<'c>(
    view: View<'_>,
    extras: &Extras,
    reachable: impl IntoIterator<Item = &'c Cell>,
) -> Result<Minted, String> {
    let cells = mint_cells(view, reachable)?;
    let (bare, copies, ss10_copies) = mint_raw(view)?;
    let (cosmetic, cosmetic_substitutions, cosmetic_sources) = mint_cosmetic(view, extras, &cells);
    let (variation, sequences, report) = mint_variation(view, extras, &cells)?;
    let dots = mint_dots(extras);
    Ok(Minted {
        cells,
        bare,
        copies,
        ss10_copies,
        cosmetic,
        cosmetic_substitutions,
        cosmetic_sources,
        variation,
        sequences,
        report,
        dots,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn marker_copies_name_every_subset_in_mask_order() {
        let features = vec!["ss03".to_owned(), "ss05".to_owned()];
        assert_eq!(
            marker_names("qsTea", &features),
            ["qsTea.ss03", "qsTea.ss05", "qsTea.ss03_ss05"]
        );
        assert!(marker_names("qsTea", &[]).is_empty());
    }

    fn plain(name: &str, rows: &[&str]) -> GlyphRecord {
        GlyphRecord {
            name: name.to_owned(),
            bitmap: rows.iter().map(|row| (*row).to_owned()).collect(),
            y_offset: 0,
            entry: None,
            exit: None,
            entry_curs_only: None,
            advance_width: None,
            exit_ink_y: None,
            convention_exempt: Vec::new(),
            safety_checks: Vec::new(),
            provenance: String::new(),
        }
    }

    /// A settled cell whose label passes 63 bytes is refused before it is drawn.
    #[test]
    fn a_label_past_63_bytes_is_refused() {
        let index = crate::fixture::index();
        let mut long = make_cell("qsMay", "loop", None, None);
        long.adjustments = vec!["ex-bind-cut".to_owned(); 5];
        assert_eq!(
            mint_cells(View::new(&index), [&long]).expect_err("refused"),
            "cell label 'qsMay.loop.ex-bind-cut.ex-bind-cut.ex-bind-cut.ex-bind-cut.ex-bind-cut' exceeds 63 bytes"
        );
    }

    /// Of two cosmetic sets that redraw one stance, the rune's first record makes the copy; a cell with a live side has none.
    #[test]
    fn the_first_cosmetic_record_of_a_stance_redraws_it() {
        let index = crate::fixture::index();
        let drawn = |feature: &str| CosmeticRecord {
            feature: feature.to_owned(),
            stance: "loop".to_owned(),
            bitmap: vec!["#".to_owned()],
            y_offset: 1,
        };
        let extras = Extras {
            cosmetic: vec![("qsMay".to_owned(), vec![drawn("ss09"), drawn("ss06")])],
            ..Extras::default()
        };
        let cells: Records = vec![
            (
                make_cell("qsMay", "loop", None, None),
                plain("qsMay.loop", &["###"]),
            ),
            (
                make_cell("qsMay", "loop", Some("baseline"), None),
                plain("qsMay.loop.en-y0", &["###"]),
            ),
        ];
        let (copies, substitutions, sources) = mint_cosmetic(View::new(&index), &extras, &cells);
        assert_eq!(copies.len(), 1);
        let (cell, record) = &copies[0];
        assert_eq!(cell.stance, RAW_STANCE);
        assert_eq!(cell.adjustments, ["ss09", "qsMay.loop.ss09"]);
        assert_eq!(
            (record.name.as_str(), &record.bitmap[..], record.y_offset),
            ("qsMay.loop.ss09", &["#".to_owned()][..], 1)
        );
        assert_eq!(
            substitutions,
            [(
                "ss09".to_owned(),
                vec![("qsMay.loop".to_owned(), "qsMay.loop.ss09".to_owned())]
            )]
        );
        assert_eq!(
            sources,
            [("qsMay.loop.ss09".to_owned(), cells[0].0.clone())]
        );
    }

    /// A variation sequence names a settled cell's own glyph, and draws a stance with no unjoined cell by its base drawing, under the cell's label with no anchor; a selector for another font and a rune the spec does not model mint nothing.
    #[test]
    fn a_variation_sequence_names_a_settled_cell_or_draws_its_base() {
        let index = crate::fixture::index();
        let extras = Extras {
            variation_sequences: vec![
                VariationSelector {
                    selector: 0xFE01,
                    fonts: vec!["senior".to_owned()],
                    runes: vec![
                        ("qsMay".to_owned(), "loop".to_owned()),
                        ("qsNo".to_owned(), "bare".to_owned()),
                        ("qsZoo".to_owned(), "sole".to_owned()),
                    ],
                },
                VariationSelector {
                    selector: 0xFE00,
                    fonts: vec!["junior".to_owned()],
                    runes: vec![("qsMay".to_owned(), "flat".to_owned())],
                },
            ],
            ..Extras::default()
        };
        let cells: Records = vec![(
            make_cell("qsMay", "loop", None, None),
            plain("qsMay.loop", &["###"]),
        )];
        let (glyphs, sequences, report) =
            mint_variation(View::new(&index), &extras, &cells).expect("minted");
        assert_eq!(
            report
                .iter()
                .map(|entry| (entry.rune.as_str(), entry.glyph.as_str(), entry.drawn))
                .collect::<Vec<_>>(),
            [
                ("qsMay", "qsMay.loop", "settled cell"),
                ("qsNo", "qsNo.bare", "base drawing")
            ]
        );
        assert_eq!(
            sequences,
            [(
                0xFE01,
                vec![
                    (58981, "qsMay.loop".to_owned()),
                    (58982, "qsNo.bare".to_owned())
                ]
            )]
        );
        assert_eq!(glyphs.len(), 1);
        let (cell, record) = &glyphs[0];
        assert_eq!(cell, &make_cell("qsNo", "bare", None, None));
        assert_eq!(record.bitmap, ["   ", "   ", "   ", "   ", "   ", "###"]);
        assert_eq!(
            (record.entry, record.exit, record.entry_curs_only),
            (None, None, None)
        );
        assert!(record.safety_checks.is_empty());
    }
}
