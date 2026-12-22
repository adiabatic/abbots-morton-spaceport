//! The spec as the glyph chain reads it: the kernel's interned model ([`ams_kernel::model`]) looked up by name, a cell as the strings the windows heads and the kern request spell it ([`Cell`], the kernel's `KernCell`), and the cell's two texts, its label (`settle.cell_label`) and its `repr` (`model.CellId`'s, which a defect's signature and messages quote).

use ams_kernel::index::SpecIndex;
use ams_kernel::kern_input::KernCell;
use ams_kernel::model::{Bitmap, Rune, Stance, Sym};

use crate::pyjson::{checked_name, repr, repr_optional, repr_tuple};

/// A cell: rune, stance, entry and exit heights and adjustment tokens, `model.CellId`.
pub type Cell = KernCell;

/// The spec, looked up by name.
#[derive(Clone, Copy)]
pub struct View<'s> {
    pub index: &'s SpecIndex,
}

impl<'s> View<'s> {
    pub fn new(index: &'s SpecIndex) -> Self {
        Self { index }
    }

    /// The text a symbol stands for.
    pub fn text(&self, symbol: Sym) -> &'s str {
        self.index.resolve(symbol)
    }

    /// The modeled rune `name`, `spec.runes.get(name)`.
    pub fn rune(&self, name: &str) -> Option<&'s Rune> {
        self.index
            .sym_of(name)
            .and_then(|symbol| self.index.rune(symbol))
    }

    /// The modeled runes in declaration order, by name.
    pub fn runes(&self) -> impl Iterator<Item = (&'s str, &'s Rune)> + 's {
        let index = self.index;
        index
            .runes()
            .iter()
            .map(move |(name, rune)| (index.resolve(*name), rune))
    }

    /// The stance `name` of `rune`, `rune.stances.get(name)`.
    pub fn stance(&self, rune: &'s Rune, name: &str) -> Option<&'s Stance> {
        rune.stances
            .iter()
            .find(|(stance, _)| self.text(*stance) == name)
            .map(|(_, stance)| stance)
    }

    /// The named sibling drawing `name` of `stance`, `stance.bitmaps.get(name)`.
    pub fn sibling(&self, stance: &'s Stance, name: &str) -> Option<&'s Bitmap> {
        stance
            .bitmaps
            .iter()
            .find(|(bitmap, _)| self.text(*bitmap) == name)
            .map(|(_, bitmap)| bitmap)
    }

    /// A drawing's rows as text, top to bottom.
    pub fn rows(&self, bitmap: &'s Bitmap) -> Vec<&'s str> {
        bitmap.rows.iter().map(|row| self.text(*row)).collect()
    }

    /// The rune's default stance, `model.Rune.default_stance`: the first name of its `policy.order`, whether or not a stance has that name, or its first declared stance.
    pub fn default_stance(&self, rune: &'s Rune) -> Option<&'s str> {
        rune.policy
            .order
            .first()
            .or_else(|| rune.stances.iter().next().map(|(name, _)| name))
            .map(|symbol| self.text(*symbol))
    }

    /// A height's glyph-space y, `registry.heights[height]`.
    pub fn height_y(&self, height: &str) -> Option<i64> {
        self.index
            .registry()
            .heights
            .iter()
            .find(|(name, _)| self.text(*name) == height)
            .map(|(_, y)| *y)
    }

    /// Each height's name and glyph-space y, `registry.heights`, in its order.
    pub fn heights(&self) -> Vec<(&'s str, i64)> {
        self.index
            .registry()
            .heights
            .iter()
            .map(|(name, y)| (self.text(*name), *y))
            .collect()
    }

    /// Every registered feature's name, `registry.features`, in its order.
    pub fn features(&self) -> Vec<&'s str> {
        self.index
            .registry()
            .features
            .iter()
            .map(|(name, _)| self.text(*name))
            .collect()
    }

    /// The registered features whose `overlay` is `overlay`, in the registry's order.
    pub fn overlay_features(&self, overlay: &str) -> Vec<&'s str> {
        self.index
            .registry()
            .features
            .iter()
            .filter(|(_, info)| {
                info.overlay
                    .is_some_and(|value| self.text(value) == overlay)
            })
            .map(|(name, _)| self.text(*name))
            .collect()
    }

    /// `settle.cell_label`: the rune, the stance, the anchor heights as y values and the adjustments, joined by dots. Fails on a height the registry does not declare, where Python raises `KeyError`.
    pub fn label(&self, cell: &Cell) -> Result<String, String> {
        let mut label = format!("{}.{}", cell.rune, cell.stance);
        for (prefix, height) in [("en", &cell.entry), ("ex", &cell.exit)] {
            if let Some(height) = height {
                let y = self.height_y(height).ok_or_else(|| {
                    format!("{}: no height {height:?} in the registry", repr_cell(cell))
                })?;
                label.push_str(&format!(".{prefix}-y{y}"));
            }
        }
        for token in &cell.adjustments {
            label.push('.');
            label.push_str(token);
        }
        Ok(label)
    }
}

/// `repr(cell)`, `CellId(rune='qsTea', stance='full', entry=None, exit='baseline', adjustments=())`.
pub fn repr_cell(cell: &Cell) -> String {
    format!(
        "CellId(rune={}, stance={}, entry={}, exit={}, adjustments={})",
        repr(&cell.rune),
        repr(&cell.stance),
        repr_optional(cell.entry.as_deref()),
        repr_optional(cell.exit.as_deref()),
        repr_tuple(&cell.adjustments)
    )
}

/// The cell, every field of which [`checked_name`] admits, so its `repr` is Python's.
pub fn checked_cell(cell: &Cell) -> Result<(), String> {
    checked_name(&cell.rune, "a cell's rune")?;
    checked_name(&cell.stance, "a cell's stance")?;
    for height in [&cell.entry, &cell.exit].into_iter().flatten() {
        checked_name(height, "a cell's height")?;
    }
    for token in &cell.adjustments {
        checked_name(token, "a cell's adjustment")?;
    }
    Ok(())
}

/// A cell of `rune` and `stance` with the given heights and no adjustment.
pub fn cell(rune: &str, stance: &str, entry: Option<&str>, exit: Option<&str>) -> Cell {
    Cell {
        rune: rune.to_owned(),
        stance: stance.to_owned(),
        entry: entry.map(str::to_owned),
        exit: exit.map(str::to_owned),
        adjustments: Vec::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_cell_reprs_as_its_dataclass_does() {
        let mut one = cell("qsTea", "full", None, Some("baseline"));
        assert_eq!(
            repr_cell(&one),
            "CellId(rune='qsTea', stance='full', entry=None, exit='baseline', adjustments=())"
        );
        one.adjustments = vec!["ex-ext-1".to_owned()];
        assert!(repr_cell(&one).ends_with("adjustments=('ex-ext-1',))"));
        assert!(checked_cell(&one).is_ok());
        one.adjustments.push("it's".to_owned());
        assert!(checked_cell(&one).is_err());
    }
}
