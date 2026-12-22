//! Whether a text holds a join row that only the table [`crate::markers::EVERY_SET`] has.
//!
//! That table is folded over an alphabet with a letter for each state of its sets, so its windows also mix letters with a set on and letters with it off, which no text does ([`ams_kernel::every_set`]). A join row does not keep the sets of its letters, so a row of it that no configuration's table has is either one a combination of the sets with no table of its own makes, or one that only such a mixed window makes. [`holders`] tells the two apart by settling texts: under each of those combinations, the fewest sets first, the row's two letters with nothing, a letter or a boundary before them and nothing, a letter or a boundary after them. A row whose cells need more letters around them than that is not found, so what a caller says of one says how far the search went.

use ams_kernel::engine::EngineModes;
use ams_kernel::every_set;
use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use ams_kernel::replay::alphabet;
use ams_kernel::types::{AdjustmentToken, CellId, RightToken, Side, cell_label};
use ams_kernel::walk::Walk;

/// A join row to look for: its two cells by label, the height they join at or none for a break, and the pixels the junction carries.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row {
    pub left: String,
    pub right: String,
    pub junction: Option<String>,
    pub extension: i64,
}

/// The tokens a rune is typed with: its own, or its components' for a ligature. `None` for a name that is no rune.
fn typed(index: &SpecIndex, rune: Sym) -> Option<Vec<RightToken>> {
    match &index.rune(rune)?.sequence {
        Some(parts) => parts.iter().map(|part| index.letter(*part)).collect(),
        None => Some(vec![index.letter(rune)?]),
    }
}

/// How far a cell's own adjustments move its entry, which a join row's extension counts with its left cell's.
fn entry_extension(cell: &CellId) -> i64 {
    cell.adjustments
        .iter()
        .map(|token| match *token {
            AdjustmentToken::Extend(Side::Entry, by) => by,
            AdjustmentToken::Contract(Side::Entry, by) => -by,
            _ => 0,
        })
        .sum()
}

/// For each of `rows`, the junctions of the runes `left` and `right`, a text that holds it with its sets, as `qsNo qsMay with ss04 on`, or none. `tabled` names the configurations with a table of their own, which hold none of the rows. A text the engine refuses holds nothing.
pub fn holders(
    index: &SpecIndex,
    tabled: &[&str],
    (left, right): (&str, &str),
    rows: &[Row],
) -> Result<Vec<Option<String>>, String> {
    let mut found: Vec<Option<String>> = vec![None; rows.len()];
    let runes = [left, right].map(|name| index.sym_of(name).and_then(|rune| typed(index, rune)));
    let [Some(left), Some(right)] = runes else {
        return Ok(found);
    };
    let around: Vec<Option<RightToken>> = std::iter::once(None)
        .chain(alphabet(index)?.into_iter().map(Some))
        .collect();
    let mut formed = Vec::new();
    for (token, sets) in every_set::combinations(index) {
        if tabled.contains(&token.as_str()) {
            continue;
        }
        let names: Vec<&str> = sets.iter().map(|set| index.resolve(*set)).collect();
        let mut walk = Walk::new(index, sets.clone(), EngineModes::default());
        for (before, after) in around
            .iter()
            .flat_map(|before| around.iter().map(move |after| (before, after)))
        {
            let text: Vec<RightToken> = before
                .iter()
                .chain(&left)
                .chain(&right)
                .chain(after)
                .copied()
                .collect();
            if walk.walk_text(&text, &mut formed).is_err() {
                continue;
            }
            for pair in walk.stream().windows(2) {
                let [Some(one), Some(two)] = *pair else {
                    continue;
                };
                let (one, two) = (walk.settled(one), walk.settled(two));
                let junction = one.junction.map(|height| index.resolve(height));
                let extension = match junction {
                    Some(_) => one.extension + entry_extension(&two.cell),
                    None => 0,
                };
                for (row, held) in rows.iter().zip(&mut found) {
                    if held.is_none()
                        && row.extension == extension
                        && row.junction.as_deref() == junction
                        && row.left == cell_label(index, &one.cell)
                        && row.right == cell_label(index, &two.cell)
                    {
                        let letters: Vec<&str> = text
                            .iter()
                            .map(|token| match token.rune() {
                                Some(rune) => index.resolve(rune),
                                None => token.kind().as_str(),
                            })
                            .collect();
                        *held = Some(format!(
                            "{} with {} on",
                            letters.join(" "),
                            names.join(" and ")
                        ));
                    }
                }
            }
            if found.iter().all(Option::is_some) {
                return Ok(found);
            }
        }
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fixture;

    fn row(left: &str, right: &str, junction: Option<&str>) -> Row {
        Row {
            left: left.to_owned(),
            right: right.to_owned(),
            junction: junction.map(str::to_owned),
            extension: 0,
        }
    }

    /// ·No exits at the x-height with `ss04` alone, so its join to ·May there is found under that set, unless the set has a table of its own; the same two cells carrying a pixel, or broken, are in no text.
    #[test]
    fn a_row_is_held_by_the_text_that_settles_to_it() {
        let index = fixture::index();
        let (left, right) = ("qsNo.bare.ex-y5", "qsMay.loop.en-y5");
        let joined = row(left, right, Some("x-height"));
        let longer = Row {
            extension: 1,
            ..joined.clone()
        };
        let rows = [joined, longer, row(left, right, None)];
        let search = |tabled: &[&str]| {
            holders(&index, tabled, ("qsNo", "qsMay"), &rows).expect("the texts settle")
        };
        assert_eq!(
            search(&["default"]),
            [Some("qsNo qsMay with ss04 on".to_owned()), None, None]
        );
        assert_eq!(search(&["default", "ss04"]), [None, None, None]);
    }
}
