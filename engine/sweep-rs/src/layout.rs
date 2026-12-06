//! The OpenType reader the pin checker reads a font's tables through: the glyph order of a CFF font ([`glyph_order`]), the feature tags of its GSUB or GPOS table ([`feature_tags`]) and the lookups a feature references ([`feature_lookups`]), and the junctions its GPOS `curs` feature defines ([`JunctionClassifier`]). It reads through `read-fonts` and holds nothing of the checker's, so another reader of a compiled font's layout can take it whole.
//!
//! [`JunctionClassifier`] restates `engine/validation/classify.py`: it follows the `curs` feature to its lookups, so no lookup index is hardcoded, and records each one's glyphs with an exit anchor and glyphs with an entry anchor. It refuses a font whose `curs` lookups are not cursive-attachment lookups (LookupType 3, in an extension lookup or not), whose lookup holds anchors at more than one Y or at a Y that is not a whole pixel ([`PIXEL_SIZE`] font units), whose two lookups share a height, or that has other than four such lookups, each refusal in `classify.py`'s words. A pair of adjacent glyphs is joined at each height whose lookup holds the left glyph's exit and the right glyph's entry, and is a `break` when no lookup pairs them. Which pairs are junctions is the caller's to say: two glyphs of one cluster are a ligature's inside, not a junction.

use std::collections::{BTreeMap, BTreeSet, HashSet};

use read_fonts::tables::gpos::{CursivePos, PositionSubtables};
use read_fonts::tables::layout::FeatureList;
use read_fonts::types::{GlyphId, Tag};
use read_fonts::{FontRef, ReadError, TableProvider};

/// Font units per pixel, which an anchor's Y is a whole multiple of.
pub const PIXEL_SIZE: i64 = 50;

/// A layout table.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LayoutTable {
    Gsub,
    Gpos,
}

impl LayoutTable {
    fn name(self) -> &'static str {
        match self {
            Self::Gsub => "GSUB",
            Self::Gpos => "GPOS",
        }
    }
}

fn read_error(what: &str, error: ReadError) -> String {
    format!("{what}: {error}")
}

/// A tag as fontTools names it: its four bytes, each a Latin-1 character.
pub fn tag_text(tag: Tag) -> String {
    tag.to_be_bytes()
        .iter()
        .map(|byte| char::from(*byte))
        .collect()
}

fn feature_list<'a>(font: &FontRef<'a>, table: LayoutTable) -> Result<FeatureList<'a>, String> {
    let missing = |error| read_error(&format!("the font's {} table", table.name()), error);
    match table {
        LayoutTable::Gsub => font.gsub().and_then(|gsub| gsub.feature_list()),
        LayoutTable::Gpos => font.gpos().and_then(|gpos| gpos.feature_list()),
    }
    .map_err(missing)
}

/// The feature tags of a layout table's FeatureList, one per feature record, in the list's order.
pub fn feature_tags(font: &FontRef<'_>, table: LayoutTable) -> Result<Vec<String>, String> {
    let list = feature_list(font, table)?;
    Ok(list
        .feature_records()
        .iter()
        .map(|record| tag_text(record.feature_tag()))
        .collect())
}

/// The lookup indices every feature record tagged `tag` references, in ascending order without repeats.
pub fn feature_lookups(
    font: &FontRef<'_>,
    table: LayoutTable,
    tag: &str,
) -> Result<Vec<u16>, String> {
    let list = feature_list(font, table)?;
    let mut indices = BTreeSet::new();
    for record in list.feature_records() {
        if tag_text(record.feature_tag()) != tag {
            continue;
        }
        let feature = record
            .feature(list.offset_data())
            .map_err(|error| read_error(&format!("the {} feature {tag}", table.name()), error))?;
        indices.extend(
            feature
                .lookup_list_indices()
                .iter()
                .map(|index| index.get()),
        );
    }
    Ok(indices.into_iter().collect())
}

/// The glyph order of a CFF font, as fontTools' `TTFont.getGlyphOrder` reads it: each glyph's name from the charset of the CFF table's first font, its bytes read as Latin-1, in full. A font without a CFF table is refused.
pub fn glyph_order(font: &FontRef<'_>) -> Result<Vec<String>, String> {
    let cff = font.cff().map_err(|error| {
        read_error(
            "the font's CFF table, the only glyph order this reader reads",
            error,
        )
    })?;
    let charset = cff
        .charset(0)
        .ok_or_else(|| "the font's CFF table has no charset this reader reads".to_owned())?;
    (0..charset.num_glyphs())
        .map(|id| {
            let name = charset
                .string_id(GlyphId::new(id))
                .and_then(|sid| cff.string(sid))
                .ok_or_else(|| format!("the font's CFF charset names no glyph {id}"))?;
            Ok(name.iter().map(|byte| char::from(*byte)).collect())
        })
        .collect()
}

/// Each height's glyphs with an exit anchor and glyphs with an entry anchor, read from the GPOS `curs` lookups.
pub struct JunctionClassifier {
    heights: Vec<i64>,
    exits: Vec<HashSet<u32>>,
    entries: Vec<HashSet<u32>>,
}

/// The LookupType a lookup's subtables have, as fontTools reads it: an extension lookup's is its first subtable's.
fn subtables_type(subtables: &PositionSubtables<'_>) -> Option<u16> {
    Some(match subtables {
        PositionSubtables::Single(_) => 1,
        PositionSubtables::Pair(_) => 2,
        PositionSubtables::Cursive(_) => 3,
        PositionSubtables::MarkToBase(_) => 4,
        PositionSubtables::MarkToLig(_) => 5,
        PositionSubtables::MarkToMark(_) => 6,
        PositionSubtables::Contextual(_) => 7,
        PositionSubtables::ChainContextual(_) => 8,
        PositionSubtables::EmptyExtension => return None,
    })
}

impl JunctionClassifier {
    /// Reads the font's `curs` lookups, refusing a font as the module docstring says.
    pub fn new(font: &FontRef<'_>) -> Result<Self, String> {
        let indices = feature_lookups(font, LayoutTable::Gpos, "curs")?;
        if indices.is_empty() {
            return Err("font has no GPOS 'curs' feature".to_owned());
        }
        let gpos = font
            .gpos()
            .map_err(|error| read_error("the font's GPOS table", error))?;
        let lookups = gpos
            .lookup_list()
            .map_err(|error| read_error("the GPOS lookup list", error))?
            .lookups();
        let mut by_height: BTreeMap<i64, (HashSet<u32>, HashSet<u32>)> = BTreeMap::new();
        for index in indices {
            let lookup_error = |error| read_error(&format!("'curs' lookup {index}"), error);
            let lookup = lookups.get(usize::from(index)).map_err(lookup_error)?;
            let subtables = lookup.subtables().map_err(lookup_error)?;
            let PositionSubtables::Cursive(subtables) = subtables else {
                let kind = subtables_type(&subtables).map_or_else(
                    || "an extension lookup with no subtables".to_owned(),
                    |kind| format!("LookupType {kind}"),
                );
                return Err(format!(
                    "'curs' lookup {index} is {kind}, expected 3 (cursive)"
                ));
            };
            let mut anchor_ys: BTreeSet<i64> = BTreeSet::new();
            let mut exits = HashSet::new();
            let mut entries = HashSet::new();
            for subtable in subtables.iter() {
                let subtable = subtable.map_err(lookup_error)?;
                let CursivePos::Format1(subtable) = subtable else {
                    return Err(format!(
                        "'curs' lookup {index} has a format 2 subtable, which this reader does not read"
                    ));
                };
                let coverage = subtable.coverage().map_err(lookup_error)?;
                let data = subtable.offset_data();
                for (glyph, record) in coverage.iter().zip(subtable.entry_exit_record()) {
                    if let Some(anchor) = record.entry_anchor(data) {
                        anchor_ys.insert(i64::from(anchor.map_err(lookup_error)?.y_coordinate()));
                        entries.insert(glyph.to_u32());
                    }
                    if let Some(anchor) = record.exit_anchor(data) {
                        anchor_ys.insert(i64::from(anchor.map_err(lookup_error)?.y_coordinate()));
                        exits.insert(glyph.to_u32());
                    }
                }
            }
            let [y_units] = anchor_ys.iter().copied().collect::<Vec<i64>>()[..] else {
                let listed: Vec<String> = anchor_ys.iter().map(ToString::to_string).collect();
                return Err(format!(
                    "'curs' lookup {index} anchors are not uniform in Y: [{}]",
                    listed.join(", ")
                ));
            };
            if y_units % PIXEL_SIZE != 0 {
                return Err(format!(
                    "'curs' lookup {index} anchor Y {y_units} is not a whole pixel"
                ));
            }
            let height = y_units.div_euclid(PIXEL_SIZE);
            if by_height.contains_key(&height) {
                return Err(format!("two 'curs' lookups share height {height}"));
            }
            by_height.insert(height, (exits, entries));
        }
        if by_height.len() != 4 {
            return Err(format!(
                "expected exactly four 'curs' lookups, found {}",
                by_height.len()
            ));
        }
        let mut classifier = Self {
            heights: Vec::new(),
            exits: Vec::new(),
            entries: Vec::new(),
        };
        for (height, (exits, entries)) in by_height {
            classifier.heights.push(height);
            classifier.exits.push(exits);
            classifier.entries.push(entries);
        }
        Ok(classifier)
    }

    /// The junction between two adjacent glyphs: the heights they join at, ascending, as `y0+y5`, or `break`.
    pub fn classify(&self, left: u32, right: u32) -> String {
        let joined: Vec<String> = (0..self.heights.len())
            .filter(|&at| self.exits[at].contains(&left) && self.entries[at].contains(&right))
            .map(|at| format!("y{}", self.heights[at]))
            .collect();
        if joined.is_empty() {
            "break".to_owned()
        } else {
            joined.join("+")
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A fixture font of `tests/fixtures`, which `tests/fixtures/make_fonts.py` writes and says the cases of.
    fn fixture(name: &str) -> Vec<u8> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures")
            .join(name);
        std::fs::read(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
    }

    fn classifier(name: &str) -> Result<JunctionClassifier, String> {
        let data = fixture(name);
        let font = FontRef::new(&data).expect("a fixture is a font");
        JunctionClassifier::new(&font)
    }

    /// The glyph order, the feature tags and a feature's lookups, as fontTools reads them from the fixture.
    #[test]
    fn the_reader_gives_the_glyph_order_features_and_lookups() {
        let data = fixture("curs-four.otf");
        let font = FontRef::new(&data).expect("a fixture is a font");
        assert_eq!(
            glyph_order(&font).expect("a CFF font"),
            [
                ".notdef", "qsA", "qsB", "qsC", "qsD", "qsZ", "qsB.alt", "qsC.alt", "qsD.alt"
            ]
        );
        assert_eq!(
            feature_tags(&font, LayoutTable::Gsub).expect("a GSUB table"),
            ["ss01"]
        );
        assert_eq!(
            feature_tags(&font, LayoutTable::Gpos).expect("a GPOS table"),
            ["curs"]
        );
        assert_eq!(
            feature_lookups(&font, LayoutTable::Gpos, "curs").expect("a GPOS table"),
            [0, 1, 2, 3]
        );
        assert_eq!(
            feature_lookups(&font, LayoutTable::Gpos, "kern").expect("a GPOS table"),
            [] as [u16; 0]
        );
    }

    /// Four cursive lookups, one inside an extension lookup, classify each pair at every height whose lookup holds the left glyph's exit and the right glyph's entry, as `classify.py` classifies the same font.
    #[test]
    fn four_cursive_lookups_classify_each_pair() {
        let classifier = classifier("curs-four.otf").expect("four cursive lookups");
        let (a, b, c, z) = (1, 2, 3, 5);
        assert_eq!(classifier.classify(a, z), "y0");
        assert_eq!(classifier.classify(b, z), "y5");
        assert_eq!(classifier.classify(c, z), "y6");
        assert_eq!(classifier.classify(z, z), "y0+y5+y6+y8");
        assert_eq!(classifier.classify(a, b), "break");
        assert_eq!(classifier.classify(a, a), "y0");
    }

    /// Each refusal in `classify.py`'s words, and a font with no GPOS table, which fontTools refuses with a `KeyError`.
    #[test]
    fn every_refusal_says_what_classify_says() {
        for (name, message) in [
            ("curs-none.otf", "font has no GPOS 'curs' feature"),
            (
                "curs-pair.otf",
                "'curs' lookup 4 is LookupType 2, expected 3 (cursive)",
            ),
            (
                "curs-pair-extension.otf",
                "'curs' lookup 4 is LookupType 2, expected 3 (cursive)",
            ),
            (
                "curs-mixed.otf",
                "'curs' lookup 4 anchors are not uniform in Y: [250, 300]",
            ),
            (
                "curs-no-anchors.otf",
                "'curs' lookup 4 anchors are not uniform in Y: []",
            ),
            (
                "curs-between-pixels.otf",
                "'curs' lookup 3 anchor Y 410 is not a whole pixel",
            ),
            (
                "curs-shared-height.otf",
                "two 'curs' lookups share height 5",
            ),
            (
                "curs-three.otf",
                "expected exactly four 'curs' lookups, found 3",
            ),
        ] {
            assert_eq!(classifier(name).err().as_deref(), Some(message), "{name}");
        }
        let error = classifier("curs-no-gpos.otf").err().expect("no GPOS table");
        assert!(error.starts_with("the font's GPOS table: "), "{error}");
    }
}
