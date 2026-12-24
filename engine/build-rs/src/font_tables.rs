//! The compiled font's tables but the layout, and the font file around them: `CFF ` ([`crate::cff_write`]), and `head`, `hhea`, `hmtx`, `maxp`, `OS/2`, `name`, `post`, `cmap` and `gasp` as write-fonts' owned tables, with the values fontTools' `FontBuilder` computes as it saves a font and write-fonts does not; then the layout tables as given ([`Layout`]), and the table directory with its checksums and `head`'s checksum adjustment through write-fonts' `FontBuilder`, which lays the tables out in the order the OpenType specification recommends for a CFF font, as fontTools does.
//!
//! Each table holds what a fontTools build of the same font holds (`FontBuilder` and what fontTools computes at save), field for field, but where these say otherwise:
//!
//! - `head`: version 1.0, `fontRevision` the metadata's version as a 16.16 number rounded half up, `flags` 3 (baseline and left side bearing at x = 0), `created` and `modified` 0, the bounds the union of every glyph's outline bounds (the CFF's `FontBBox`), `macStyle` bold in Bold, `lowestRecPPEM` 3, `fontDirectionHint` 2.
//! - `hhea`: the metadata's ascender and descender, line gap 0, the widest advance, and over the glyphs that draw: the least left side bearing as `hmtx` gives it, the least right side bearing (advance less bearing less outline width) and the greatest extent (bearing plus outline width), all 0 when no glyph draws; caret slope 1 over 0; and the count of long metrics in `hmtx`.
//! - `hmtx`: each glyph's advance and left side bearing, the trailing run of glyphs whose advance is the last glyph's left to bearings alone, as fontTools trims it.
//! - `maxp`: version 0.5 and the glyph count.
//! - `OS/2`: **version 4 with `fsSelection` bit 7 (`USE_TYPO_METRICS`) set**, where fontTools writes version 3 with the bit clear, the owner's choice: the typographic, `hhea` and Windows metrics are equal in every font (the ascender, the descender and a 0 line gap), so line spacing does not change. Then `xAvgCharWidth` the mean advance of the glyphs that advance, rounded half up; weight 400 and width 5 (Bold too, as fontTools leaves them); `fsType` 0; the subscript and superscript fields 0; a strikeout line a pixel thick whose top is four pixels above the baseline (`yStrikeoutPosition` is the y of the line's top), so the line fills the fourth of the six rows of pixels under the x-height; the family class and the PANOSE bytes 0; `ulUnicodeRange1`–`4` the bits of the OS/2 specification v1.7's blocks (as fontTools' OS/2 module transcribes them) that hold a code point the cmap maps, and bit 57 for one past U+FFFF; the vendor `????`; `fsSelection` bit 5 (bold) in Bold and bit 6 (regular) otherwise; the first and last code point the cmap maps, each capped at U+FFFF; the metadata's ascender, descender, x-height and cap height; code page ranges 0; default character 0; break character U+0020; and `usMaxContext` from the layout ([`Layout::max_context`]).
//! - `name`: one Windows record (platform 3, encoding 1, language 0x409) for each name, and one Macintosh record (1, 0, 0) for each name Mac Roman can encode: the family (the metadata's `font_name` and the variant's suffix), the style, `FontBuilder:<family>.<style>` as the unique name, the full name, `Version <version>` with the version to three decimals (`Version 17.010`, the X.YYY form `engine/tools/bump_version.py` writes), the PostScript name (the family without spaces, `-`, the style), and the metadata's copyright, manufacturer, designer, description, vendor URL, license, license URL and sample text where given. The copyright takes the metadata's `copyright_year` after its first `© `. The names the layout's features refer to by ID ([`Layout::names`], in Mono the stylistic sets' labels Departure Mono gives) follow under their IDs, and one under an ID below 256 or of another name is refused. A name Mac Roman cannot encode, the sample text of Quikscript letters, has its Windows record alone: fontTools adds a Unicode record (0, 4) under an `ltag` table's language tag for it, which this leaves out with the `ltag` table, the libraries' default.
//! - `post`: version 3.0, italic angle 0, fixed pitch in Mono alone, and an underline a pixel thick whose top is two pixels below the baseline (`underlinePosition` is the y of the line's top), so the line fills the third row of pixels below the baseline, level with the feet of the Deep letters, and its bottom is at the font's descender, which Windows clips below (`usWinDescent`).
//! - `cmap`: write-fonts' default records for the mappings: format 4 at (0, 3) and (3, 1), and format 12 at (0, 4) and (3, 10) when a code point is past U+FFFF, where fontTools writes no (0, 4); and with any variation sequence, format 14 at (0, 5), each selector's sequences non-default, selectors and base code points ascending.
//! - `gasp`: version 0 and one range to 65535 ppem that grid-fits and does not smooth.

use std::collections::BTreeMap;

use read_fonts::tables::name::MacRomanMapping;
use write_fonts::FontBuilder;
use write_fonts::OffsetMarker;
use write_fonts::tables::cmap::{
    Cmap, CmapSubtable, EncodingRecord, NonDefaultUvs, PlatformId, UvsMapping, VariationSelector,
};
use write_fonts::tables::gasp::{Gasp, GaspRange, GaspRangeBehavior};
use write_fonts::tables::head::{Flags, Head, MacStyle};
use write_fonts::tables::hhea::Hhea;
use write_fonts::tables::hmtx::{Hmtx, LongMetric};
use write_fonts::tables::maxp::Maxp;
use write_fonts::tables::name::{Name, NameRecord};
use write_fonts::tables::os2::{Os2, SelectionFlags};
use write_fonts::tables::post::Post;
use write_fonts::types::{
    FWord, Fixed, GlyphId, LongDateTime, NameId, Tag, UfWord, Uint24, Version16Dot16,
};

use crate::assembly::{Assembled, Glyph, Variant};
use crate::cff_write::{self, CffFont};

/// The layout tables a font takes as they are, with the `usMaxContext` they give and the names their features' parameters refer to, by name ID ([`crate::departure::Departure::layout`] gives them; a copied or compiled layout gives none).
#[derive(Clone, Debug, Default)]
pub struct Layout {
    pub tables: Vec<(Tag, Vec<u8>)>,
    pub max_context: u16,
    pub names: Vec<(u16, String)>,
}

/// The layout tables' tags, the only tables [`Layout`] may hold.
pub const LAYOUT_TAGS: [Tag; 3] = [Tag::new(b"GDEF"), Tag::new(b"GSUB"), Tag::new(b"GPOS")];

/// The bytes of `font`'s table `tag`, `None` when its table directory names none, or an error when the directory places the table past the file's end, which read-fonts reads as no table.
pub fn declared<'a>(font: &read_fonts::FontRef<'a>, tag: Tag) -> Result<Option<&'a [u8]>, String> {
    match font.table_data(tag) {
        Some(data) => Ok(Some(data.as_bytes())),
        None if font
            .table_directory()
            .table_records()
            .iter()
            .any(|record| record.tag() == tag) =>
        {
            Err(format!(
                "its table directory names a {tag} table at bytes the file does not hold"
            ))
        }
        None => Ok(None),
    }
}

/// One font to write: its variant and style, its glyphs, its variation sequences (a selector to its base code points' glyphs), and its layout.
pub struct FontSpec<'a> {
    pub variant: Variant,
    pub bold: bool,
    pub assembled: &'a Assembled,
    pub variation_sequences: &'a [(u32, Vec<(u32, String)>)],
    pub layout: &'a Layout,
}

/// A written font: its bytes, and each table's tag and length in file order.
pub struct Written {
    pub bytes: Vec<u8>,
    pub tables: Vec<(Tag, usize)>,
}

/// The blocks of the OS/2 specification v1.7 as `(first, last, bit)`, ordered by first code point, as fontTools' OS/2 module transcribes them; a bit may have several blocks.
const UNICODE_RANGES: [(u32, u32, u8); 169] = [
    (0x0000, 0x007F, 0),
    (0x0080, 0x00FF, 1),
    (0x0100, 0x017F, 2),
    (0x0180, 0x024F, 3),
    (0x0250, 0x02AF, 4),
    (0x02B0, 0x02FF, 5),
    (0x0300, 0x036F, 6),
    (0x0370, 0x03FF, 7),
    (0x0400, 0x04FF, 9),
    (0x0500, 0x052F, 9),
    (0x0530, 0x058F, 10),
    (0x0590, 0x05FF, 11),
    (0x0600, 0x06FF, 13),
    (0x0700, 0x074F, 71),
    (0x0750, 0x077F, 13),
    (0x0780, 0x07BF, 72),
    (0x07C0, 0x07FF, 14),
    (0x0900, 0x097F, 15),
    (0x0980, 0x09FF, 16),
    (0x0A00, 0x0A7F, 17),
    (0x0A80, 0x0AFF, 18),
    (0x0B00, 0x0B7F, 19),
    (0x0B80, 0x0BFF, 20),
    (0x0C00, 0x0C7F, 21),
    (0x0C80, 0x0CFF, 22),
    (0x0D00, 0x0D7F, 23),
    (0x0D80, 0x0DFF, 73),
    (0x0E00, 0x0E7F, 24),
    (0x0E80, 0x0EFF, 25),
    (0x0F00, 0x0FFF, 70),
    (0x1000, 0x109F, 74),
    (0x10A0, 0x10FF, 26),
    (0x1100, 0x11FF, 28),
    (0x1200, 0x137F, 75),
    (0x1380, 0x139F, 75),
    (0x13A0, 0x13FF, 76),
    (0x1400, 0x167F, 77),
    (0x1680, 0x169F, 78),
    (0x16A0, 0x16FF, 79),
    (0x1700, 0x171F, 84),
    (0x1720, 0x173F, 84),
    (0x1740, 0x175F, 84),
    (0x1760, 0x177F, 84),
    (0x1780, 0x17FF, 80),
    (0x1800, 0x18AF, 81),
    (0x1900, 0x194F, 93),
    (0x1950, 0x197F, 94),
    (0x1980, 0x19DF, 95),
    (0x19E0, 0x19FF, 80),
    (0x1A00, 0x1A1F, 96),
    (0x1B00, 0x1B7F, 27),
    (0x1B80, 0x1BBF, 112),
    (0x1C00, 0x1C4F, 113),
    (0x1C50, 0x1C7F, 114),
    (0x1D00, 0x1D7F, 4),
    (0x1D80, 0x1DBF, 4),
    (0x1DC0, 0x1DFF, 6),
    (0x1E00, 0x1EFF, 29),
    (0x1F00, 0x1FFF, 30),
    (0x2000, 0x206F, 31),
    (0x2070, 0x209F, 32),
    (0x20A0, 0x20CF, 33),
    (0x20D0, 0x20FF, 34),
    (0x2100, 0x214F, 35),
    (0x2150, 0x218F, 36),
    (0x2190, 0x21FF, 37),
    (0x2200, 0x22FF, 38),
    (0x2300, 0x23FF, 39),
    (0x2400, 0x243F, 40),
    (0x2440, 0x245F, 41),
    (0x2460, 0x24FF, 42),
    (0x2500, 0x257F, 43),
    (0x2580, 0x259F, 44),
    (0x25A0, 0x25FF, 45),
    (0x2600, 0x26FF, 46),
    (0x2700, 0x27BF, 47),
    (0x27C0, 0x27EF, 38),
    (0x27F0, 0x27FF, 37),
    (0x2800, 0x28FF, 82),
    (0x2900, 0x297F, 37),
    (0x2980, 0x29FF, 38),
    (0x2A00, 0x2AFF, 38),
    (0x2B00, 0x2BFF, 37),
    (0x2C00, 0x2C5F, 97),
    (0x2C60, 0x2C7F, 29),
    (0x2C80, 0x2CFF, 8),
    (0x2D00, 0x2D2F, 26),
    (0x2D30, 0x2D7F, 98),
    (0x2D80, 0x2DDF, 75),
    (0x2DE0, 0x2DFF, 9),
    (0x2E00, 0x2E7F, 31),
    (0x2E80, 0x2EFF, 59),
    (0x2F00, 0x2FDF, 59),
    (0x2FF0, 0x2FFF, 59),
    (0x3000, 0x303F, 48),
    (0x3040, 0x309F, 49),
    (0x30A0, 0x30FF, 50),
    (0x3100, 0x312F, 51),
    (0x3130, 0x318F, 52),
    (0x3190, 0x319F, 59),
    (0x31A0, 0x31BF, 51),
    (0x31C0, 0x31EF, 61),
    (0x31F0, 0x31FF, 50),
    (0x3200, 0x32FF, 54),
    (0x3300, 0x33FF, 55),
    (0x3400, 0x4DBF, 59),
    (0x4DC0, 0x4DFF, 99),
    (0x4E00, 0x9FFF, 59),
    (0xA000, 0xA48F, 83),
    (0xA490, 0xA4CF, 83),
    (0xA500, 0xA63F, 12),
    (0xA640, 0xA69F, 9),
    (0xA700, 0xA71F, 5),
    (0xA720, 0xA7FF, 29),
    (0xA800, 0xA82F, 100),
    (0xA840, 0xA87F, 53),
    (0xA880, 0xA8DF, 115),
    (0xA900, 0xA92F, 116),
    (0xA930, 0xA95F, 117),
    (0xAA00, 0xAA5F, 118),
    (0xAC00, 0xD7AF, 56),
    (0xD800, 0xDFFF, 57),
    (0xE000, 0xF8FF, 60),
    (0xF900, 0xFAFF, 61),
    (0xFB00, 0xFB4F, 62),
    (0xFB50, 0xFDFF, 63),
    (0xFE00, 0xFE0F, 91),
    (0xFE10, 0xFE1F, 65),
    (0xFE20, 0xFE2F, 64),
    (0xFE30, 0xFE4F, 65),
    (0xFE50, 0xFE6F, 66),
    (0xFE70, 0xFEFF, 67),
    (0xFF00, 0xFFEF, 68),
    (0xFFF0, 0xFFFF, 69),
    (0x10000, 0x1007F, 101),
    (0x10080, 0x100FF, 101),
    (0x10100, 0x1013F, 101),
    (0x10140, 0x1018F, 102),
    (0x10190, 0x101CF, 119),
    (0x101D0, 0x101FF, 120),
    (0x10280, 0x1029F, 121),
    (0x102A0, 0x102DF, 121),
    (0x10300, 0x1032F, 85),
    (0x10330, 0x1034F, 86),
    (0x10380, 0x1039F, 103),
    (0x103A0, 0x103DF, 104),
    (0x10400, 0x1044F, 87),
    (0x10450, 0x1047F, 105),
    (0x10480, 0x104AF, 106),
    (0x10800, 0x1083F, 107),
    (0x10900, 0x1091F, 58),
    (0x10920, 0x1093F, 121),
    (0x10A00, 0x10A5F, 108),
    (0x12000, 0x123FF, 110),
    (0x12400, 0x1247F, 110),
    (0x1D000, 0x1D0FF, 88),
    (0x1D100, 0x1D1FF, 88),
    (0x1D200, 0x1D24F, 88),
    (0x1D300, 0x1D35F, 109),
    (0x1D360, 0x1D37F, 111),
    (0x1D400, 0x1D7FF, 89),
    (0x1F000, 0x1F02F, 122),
    (0x1F030, 0x1F09F, 122),
    (0x20000, 0x2A6DF, 59),
    (0x2F800, 0x2FA1F, 61),
    (0xE0000, 0xE007F, 92),
    (0xE0100, 0xE01EF, 91),
    (0xF0000, 0xFFFFD, 90),
    (0x100000, 0x10FFFD, 90),
];
/// The bit for "Non-Plane 0", which any code point past U+FFFF sets.
const NON_PLANE_0: u8 = 57;
/// `fsSelection` bits 5, 6 and 7 (`USE_TYPO_METRICS`).
const BOLD: u16 = 0x20;
const REGULAR: u16 = 0x40;
const USE_TYPO_METRICS: u16 = 0x80;
/// The Windows platform's English (United States) language and Unicode BMP encoding, and the Macintosh platform's Roman encoding and English language.
const WINDOWS: (u16, u16, u16) = (3, 1, 0x409);
const MACINTOSH: (u16, u16, u16) = (1, 0, 0);

/// `ulUnicodeRange1`–`4` of a font that maps `codepoints`: each a block's bit when some code point lies in it (the last block that starts at or before it), and bit 57 when one is past U+FFFF.
pub fn unicode_ranges(codepoints: impl IntoIterator<Item = u32>) -> [u32; 4] {
    let mut words = [0u32; 4];
    let mut set = |bit: u8| words[usize::from(bit / 32)] |= 1 << (bit % 32);
    for codepoint in codepoints {
        let after = UNICODE_RANGES.partition_point(|&(first, _, _)| first <= codepoint);
        if let Some(&(_, last, bit)) = after.checked_sub(1).map(|at| &UNICODE_RANGES[at])
            && codepoint <= last
        {
            set(bit);
        }
        if (0x1_0000..0x11_0000).contains(&codepoint) {
            set(NON_PLANE_0);
        }
    }
    words
}

/// The mean of the advances past 0, rounded half up, or 0 when none is (`OS/2.recalcAvgCharWidth`).
pub fn average_width(glyphs: &[Glyph]) -> i64 {
    let widths: Vec<i64> = glyphs
        .iter()
        .map(|glyph| i64::from(glyph.advance))
        .filter(|width| *width > 0)
        .collect();
    if widths.is_empty() {
        return 0;
    }
    let (sum, count) = (widths.iter().sum::<i64>(), widths.len() as i64);
    (2 * sum + count).div_euclid(2 * count)
}

/// How many glyphs `hmtx` gives a long metric: all but the trailing run whose advance is the last glyph's, which keeps its first, and at least one.
pub fn long_metric_count(glyphs: &[Glyph]) -> usize {
    let Some(last) = glyphs.last() else {
        return 0;
    };
    let mut count = glyphs.len();
    while count > 1 && glyphs[count - 2].advance == last.advance {
        count -= 1;
    }
    count
}

/// `hhea`'s side-bearing fields over the glyphs that draw: the least left side bearing, the least right side bearing and the greatest extent, each 0 when none draws.
pub fn side_bearings(glyphs: &[Glyph]) -> (i64, i64, i64) {
    let mut found: Option<(i64, i64, i64)> = None;
    for glyph in glyphs {
        let Some((x_min, _, x_max, _)) = glyph.bounds() else {
            continue;
        };
        let (lsb, width) = (i64::from(glyph.lsb), x_max - x_min);
        let rsb = i64::from(glyph.advance) - lsb - width;
        let extent = lsb + width;
        found = Some(match found {
            None => (lsb, rsb, extent),
            Some((a, b, c)) => (a.min(lsb), b.min(rsb), c.max(extent)),
        });
    }
    found.unwrap_or((0, 0, 0))
}

/// The family name, style name and PostScript name of a font.
pub fn font_names(spec: &FontSpec<'_>) -> (String, &'static str, String) {
    let family = format!(
        "{}{}",
        spec.assembled.metadata.font_name,
        spec.variant.suffix()
    );
    let style = if spec.bold { "Bold" } else { "Regular" };
    let postscript = format!("{}-{style}", family.replace(' ', ""));
    (family, style, postscript)
}

/// The name records' strings by name ID, in ID order, or an error for a name of the layout's under an ID the font writes itself or OpenType reserves (one below 256).
pub fn name_strings(spec: &FontSpec<'_>) -> Result<Vec<(u16, String)>, String> {
    let metadata = &spec.assembled.metadata;
    let (family, style, postscript) = font_names(spec);
    let mut names: BTreeMap<u16, String> = BTreeMap::new();
    names.insert(1, family.clone());
    names.insert(2, style.to_owned());
    names.insert(3, format!("FontBuilder:{family}.{style}"));
    names.insert(4, format!("{family} {style}"));
    names.insert(5, format!("Version {:.3}", metadata.version));
    names.insert(6, postscript);
    if let Some(copyright) = &metadata.copyright {
        let text = match metadata.copyright_year {
            Some(year) => copyright.replacen("© ", &format!("© {year} "), 1),
            None => copyright.clone(),
        };
        names.insert(0, text);
    }
    for (id, value) in [
        (8, &metadata.manufacturer),
        (9, &metadata.designer),
        (10, &metadata.description),
        (11, &metadata.vendor_url),
        (13, &metadata.license),
        (14, &metadata.license_url),
        (19, &metadata.sample_text),
    ] {
        if let Some(value) = value {
            names.insert(id, value.clone());
        }
    }
    for (id, value) in &spec.layout.names {
        if *id < 256 || names.contains_key(id) {
            return Err(format!(
                "a feature of the layout is labeled by the name ID {id} (\"{value}\"), which is one of the font's own names or reserved for one"
            ));
        }
        names.insert(*id, value.clone());
    }
    Ok(names.into_iter().collect())
}

fn field<T: TryFrom<i64>>(value: i64, what: &str) -> Result<T, String> {
    T::try_from(value).map_err(|_| format!("{what} {value} does not fit its table field"))
}

/// The `head` table (the module docs' list gives its fields).
fn head(spec: &FontSpec<'_>) -> Result<Head, String> {
    let metadata = &spec.assembled.metadata;
    let (x_min, y_min, x_max, y_max) = spec
        .assembled
        .glyphs
        .iter()
        .filter_map(Glyph::bounds)
        .reduce(|(a, b, c, d), (x0, y0, x1, y1)| (a.min(x0), b.min(y0), c.max(x1), d.max(y1)))
        .unwrap_or((0, 0, 0, 0));
    let revision = (metadata.version * 65536.0 + 0.5).floor();
    if !(f64::from(i32::MIN)..=f64::from(i32::MAX)).contains(&revision) {
        return Err(format!(
            "the version {} does not fit a 16.16 number",
            metadata.version
        ));
    }
    let mac_style = if spec.bold {
        MacStyle::BOLD
    } else {
        MacStyle::empty()
    };
    Ok(Head::new(
        Fixed::from_bits(revision as i32),
        0,
        Flags::from_bits_truncate(0x0003),
        field(metadata.units_per_em, "the units per em")?,
        LongDateTime::new(0),
        LongDateTime::new(0),
        field(x_min, "the font's least x")?,
        field(y_min, "the font's least y")?,
        field(x_max, "the font's greatest x")?,
        field(y_max, "the font's greatest y")?,
        mac_style,
        3,
        0,
    ))
}

fn os2(spec: &FontSpec<'_>) -> Result<Os2, String> {
    let metadata = &spec.assembled.metadata;
    let codepoints: Vec<u32> = spec.assembled.cmap.keys().copied().collect();
    let ranges = unicode_ranges(codepoints.iter().copied());
    let first = codepoints.first().copied().unwrap_or(0).min(0xFFFF) as u16;
    let last = codepoints.last().copied().unwrap_or(0).min(0xFFFF) as u16;
    let selection = (if spec.bold { BOLD } else { REGULAR }) | USE_TYPO_METRICS;
    Ok(Os2 {
        x_avg_char_width: field(average_width(&spec.assembled.glyphs), "the average width")?,
        us_weight_class: 400,
        us_width_class: 5,
        fs_type: 0,
        y_strikeout_size: field(metadata.pixel_size, "the strikeout's thickness")?,
        y_strikeout_position: field(
            metadata.pixel_size.saturating_mul(4),
            "the strikeout's position",
        )?,
        ul_unicode_range_1: ranges[0],
        ul_unicode_range_2: ranges[1],
        ul_unicode_range_3: ranges[2],
        ul_unicode_range_4: ranges[3],
        ach_vend_id: Tag::new(b"????"),
        fs_selection: SelectionFlags::from_bits_truncate(selection),
        us_first_char_index: first,
        us_last_char_index: last,
        s_typo_ascender: field(metadata.ascender, "the ascender")?,
        s_typo_descender: field(metadata.descender, "the descender")?,
        s_typo_line_gap: 0,
        us_win_ascent: field(metadata.ascender, "the ascender")?,
        us_win_descent: field(metadata.descender.abs(), "the descender")?,
        ul_code_page_range_1: Some(0),
        ul_code_page_range_2: Some(0),
        sx_height: Some(field(metadata.x_height, "the x-height")?),
        s_cap_height: Some(field(metadata.cap_height, "the cap height")?),
        us_default_char: Some(0),
        us_break_char: Some(0x20),
        us_max_context: Some(spec.layout.max_context),
        ..Os2::default()
    })
}

fn name(spec: &FontSpec<'_>) -> Result<Name, String> {
    let mut records: Vec<NameRecord> = Vec::new();
    for (id, text) in name_strings(spec)? {
        let mut platforms = vec![WINDOWS];
        if text.chars().all(|ch| MacRomanMapping.encode(ch).is_some()) {
            platforms.push(MACINTOSH);
        }
        for (platform, encoding, language) in platforms {
            records.push(NameRecord::new(
                platform,
                encoding,
                language,
                NameId::new(id),
                OffsetMarker::new(text.clone()),
            ));
        }
    }
    records.sort_by_key(|record| {
        (
            record.platform_id,
            record.encoding_id,
            record.language_id,
            record.name_id,
        )
    });
    Ok(Name::new(records))
}

fn cmap(spec: &FontSpec<'_>) -> Result<Cmap, String> {
    let ids = spec.assembled.glyph_ids();
    let mappings: Vec<(char, GlyphId)> = spec
        .assembled
        .cmap
        .iter()
        .map(|(&codepoint, &glyph)| {
            char::from_u32(codepoint)
                .map(|ch| (ch, GlyphId::new(u32::from(glyph))))
                .ok_or_else(|| format!("U+{codepoint:04X} is no Unicode scalar value"))
        })
        .collect::<Result<_, _>>()?;
    let mut table = Cmap::from_mappings(mappings).map_err(|error| error.to_string())?;
    let mut selectors: Vec<VariationSelector> = Vec::new();
    let mut sequences: Vec<&(u32, Vec<(u32, String)>)> = spec.variation_sequences.iter().collect();
    sequences.sort_by_key(|(selector, _)| *selector);
    for (selector, bases) in sequences {
        if bases.is_empty() {
            continue;
        }
        let mut mappings: Vec<UvsMapping> = Vec::with_capacity(bases.len());
        let mut bases: Vec<&(u32, String)> = bases.iter().collect();
        bases.sort_by_key(|(base, _)| *base);
        for (base, glyph) in bases {
            let id = ids.get(glyph.as_str()).ok_or_else(|| {
                format!(
                    "U+{base:04X} U+{selector:04X} selects {glyph:?}, which the font does not hold"
                )
            })?;
            mappings.push(UvsMapping::new(Uint24::new(*base), *id));
        }
        selectors.push(VariationSelector::new(
            Uint24::new(*selector),
            None,
            Some(NonDefaultUvs::new(mappings.len() as u32, mappings)),
        ));
    }
    if !selectors.is_empty() {
        let record =
            EncodingRecord::new(PlatformId::Unicode, 5, CmapSubtable::format_14(selectors));
        let at = table
            .encoding_records
            .iter()
            .position(|record| (record.platform_id as u16, record.encoding_id) > (0, 5))
            .unwrap_or(table.encoding_records.len());
        table.encoding_records.insert(at, record);
    }
    Ok(table)
}

/// Writes one font: every table above, the layout's tables, and the file around them.
pub fn write_font(spec: &FontSpec<'_>) -> Result<Written, String> {
    let glyphs = &spec.assembled.glyphs;
    let metadata = &spec.assembled.metadata;
    let (family, style, postscript) = font_names(spec);
    let full_name = format!("{family} {style}");
    let cff = cff_write::write(&CffFont {
        postscript_name: &postscript,
        full_name: &full_name,
        family_name: &family,
        units_per_em: field(metadata.units_per_em, "the units per em")?,
        glyphs,
    })?;
    let long = long_metric_count(glyphs);
    let hmtx = Hmtx::new(
        glyphs[..long]
            .iter()
            .map(|glyph| LongMetric::new(glyph.advance, glyph.lsb))
            .collect(),
        glyphs[long..].iter().map(|glyph| glyph.lsb).collect(),
    );
    let (min_lsb, min_rsb, extent) = side_bearings(glyphs);
    let widest = glyphs.iter().map(|glyph| glyph.advance).max().unwrap_or(0);
    let hhea = Hhea::new(
        FWord::new(field(metadata.ascender, "the ascender")?),
        FWord::new(field(metadata.descender, "the descender")?),
        FWord::new(0),
        UfWord::new(widest),
        FWord::new(field(min_lsb, "the least left side bearing")?),
        FWord::new(field(min_rsb, "the least right side bearing")?),
        FWord::new(field(extent, "the greatest extent")?),
        1,
        0,
        0,
        field(long as i64, "the count of long metrics")?,
    );
    let maxp = Maxp::new(field(glyphs.len() as i64, "the glyph count")?);
    let fixed_pitch = u32::from(spec.variant == Variant::Mono);
    let mut post = Post::new(
        Fixed::ZERO,
        FWord::new(field(
            metadata.pixel_size.saturating_mul(-2),
            "the underline's position",
        )?),
        FWord::new(field(metadata.pixel_size, "the underline's thickness")?),
        fixed_pitch,
        0,
        0,
        0,
        0,
    );
    post.version = Version16Dot16::VERSION_3_0;
    let gasp = Gasp::new(
        0,
        1,
        vec![GaspRange::new(0xFFFF, GaspRangeBehavior::GASP_GRIDFIT)],
    );

    let error = |error: write_fonts::error::BuilderError| error.to_string();
    let mut builder = FontBuilder::new();
    builder.add_table(&head(spec)?).map_err(error)?;
    builder.add_table(&hhea).map_err(error)?;
    builder.add_table(&maxp).map_err(error)?;
    builder.add_table(&os2(spec)?).map_err(error)?;
    builder.add_table(&hmtx).map_err(error)?;
    builder.add_table(&name(spec)?).map_err(error)?;
    builder.add_table(&cmap(spec)?).map_err(error)?;
    builder.add_table(&post).map_err(error)?;
    builder.add_table(&gasp).map_err(error)?;
    builder.add_raw(Tag::new(b"CFF "), cff);
    for (tag, data) in &spec.layout.tables {
        if !LAYOUT_TAGS.contains(tag) {
            return Err(format!("the layout holds {tag}, which is no layout table"));
        }
        builder.add_raw(*tag, data.clone());
    }
    let order = builder.ordered_tags();
    let bytes = builder.build();
    let font = read_fonts::FontRef::new(&bytes).map_err(|error| error.to_string())?;
    let tables = order
        .into_iter()
        .map(|tag| (tag, font.table_data(tag).map_or(0, |data| data.len())))
        .collect();
    Ok(Written { bytes, tables })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn glyph(name: &str, advance: u16, lsb: i16, contours: Vec<Vec<(i64, i64)>>) -> Glyph {
        Glyph {
            name: name.to_owned(),
            advance,
            lsb,
            contours,
        }
    }

    /// The live Senior Regular's range bits (`ulUnicodeRange1` 0xA00000EF, `2` 0x1200E1FB, `4` 0x200) come from its blocks; one code point past U+FFFF sets bit 57 beside its own block's, and a code point no block holds sets nothing.
    #[test]
    fn unicode_range_bits_follow_the_blocks() {
        assert_eq!(unicode_ranges([0x41]), [1, 0, 0, 0]);
        assert_eq!(
            unicode_ranges([0x0410, 0x1F000]),
            [1 << 9, 1 << (57 - 32), 0, 1 << (122 - 96)]
        );
        assert_eq!(
            unicode_ranges([0x10450]),
            [0, 1 << (57 - 32), 0, 1 << (105 - 96)]
        );
        assert_eq!(unicode_ranges([0x0860]), [0, 0, 0, 0]);
        assert_eq!(
            unicode_ranges([0xE650, 0x2010, 0x300]),
            [(1 << 31) | (1 << 6), 1 << (60 - 32), 0, 0]
        );
    }

    #[test]
    fn the_average_width_rounds_half_up_over_the_glyphs_that_advance() {
        let glyphs = [
            glyph("a", 0, 0, vec![]),
            glyph("b", 100, 0, vec![]),
            glyph("c", 201, 0, vec![]),
        ];
        assert_eq!(average_width(&glyphs), 151);
        assert_eq!(average_width(&glyphs[..1]), 0);
    }

    /// The version string is the version to three decimals, so `17.010`, `17.100` and `18.000` read as written and not as their floats' shortest forms.
    #[test]
    fn the_version_string_has_three_decimals() {
        let layout = Layout::default();
        for (version, written) in [
            (17.009, "Version 17.009"),
            (17.01, "Version 17.010"),
            (17.1, "Version 17.100"),
            (18.0, "Version 18.000"),
        ] {
            let assembled = Assembled {
                metadata: crate::font_data::Metadata {
                    version,
                    ..crate::font_data::Metadata::senior_default()
                },
                glyphs: Vec::new(),
                cmap: BTreeMap::new(),
            };
            let spec = FontSpec {
                variant: Variant::Senior,
                bold: false,
                assembled: &assembled,
                variation_sequences: &[],
                layout: &layout,
            };
            let names = name_strings(&spec).unwrap();
            assert_eq!(
                names
                    .iter()
                    .find(|(id, _)| *id == 5)
                    .map(|(_, text)| text.as_str()),
                Some(written)
            );
        }
    }

    /// The layout's names are written beside the font's own, each under both platforms, and one under an ID the font writes or that OpenType reserves is refused.
    #[test]
    fn the_layout_s_names_take_no_id_of_the_font_s() {
        let assembled = Assembled {
            metadata: crate::font_data::Metadata::senior_default(),
            glyphs: Vec::new(),
            cmap: BTreeMap::new(),
        };
        let written = |id: u16| {
            let layout = Layout {
                names: vec![(256, "One".to_owned()), (id, "Two".to_owned())],
                ..Layout::default()
            };
            let spec = FontSpec {
                variant: Variant::Mono,
                bold: false,
                assembled: &assembled,
                variation_sequences: &[],
                layout: &layout,
            };
            name(&spec).map(|table| {
                table
                    .name_record
                    .iter()
                    .filter(|record| record.name_id.to_u16() > 255)
                    .map(|record| {
                        (
                            record.platform_id,
                            record.name_id.to_u16(),
                            record.string.to_string(),
                        )
                    })
                    .collect::<Vec<_>>()
            })
        };
        assert_eq!(
            written(300).unwrap(),
            [
                (1, 256, "One".to_owned()),
                (1, 300, "Two".to_owned()),
                (3, 256, "One".to_owned()),
                (3, 300, "Two".to_owned())
            ]
        );
        for id in [1, 16, 255, 256] {
            assert_eq!(
                written(id).unwrap_err(),
                format!(
                    "a feature of the layout is labeled by the name ID {id} (\"Two\"), which is one of the font's own names or reserved for one"
                )
            );
        }
    }

    /// The trailing run of the last glyph's advance keeps its first glyph's long metric, and a font of one advance keeps one.
    #[test]
    fn hmtx_trims_the_trailing_run_of_equal_advances() {
        let glyphs = [
            glyph("a", 100, 0, vec![]),
            glyph("b", 200, 0, vec![]),
            glyph("c", 200, 0, vec![]),
            glyph("d", 200, 0, vec![]),
        ];
        assert_eq!(long_metric_count(&glyphs), 2);
        assert_eq!(long_metric_count(&glyphs[2..]), 1);
        assert_eq!(long_metric_count(&glyphs[..2]), 2);
        assert_eq!(long_metric_count(&[]), 0);
    }

    /// `hmtx`'s bearing, not the outline's, as fontTools reads it: a combining mark whose ink starts left of the origin keeps a bearing of 0 and so a negative right side bearing.
    #[test]
    fn side_bearings_take_hmtx_bearings_and_outline_widths() {
        let glyphs = [
            glyph("space", 350, 0, vec![]),
            glyph(
                "a",
                300,
                50,
                vec![vec![(50, 0), (250, 0), (250, 50), (50, 50)]],
            ),
            glyph(
                "mark",
                0,
                0,
                vec![vec![(-50, 350), (50, 350), (50, 400), (-50, 400)]],
            ),
        ];
        assert_eq!(side_bearings(&glyphs), (0, -100, 250));
        assert_eq!(side_bearings(&glyphs[..1]), (0, 0, 0));
    }
}
