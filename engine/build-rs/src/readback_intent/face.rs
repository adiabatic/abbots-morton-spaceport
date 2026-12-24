//! What the build intends the tables beside the glyphs and the layout to say of Senior Regular and Bold, computed from the glyph data's metadata, the intent and the ink ([`face`]), and the checks that hold each font to it ([`check`]).
//!
//! - **The tables.** The font holds every table of [`REQUIRED`]; GSUB, GPOS and GDEF are the other checks'.
//! - **The metrics.** `unitsPerEm` is the metadata's. The ascender and the descender are the metadata's in `hhea` and in `OS/2`'s typographic and Windows metrics (the Windows descent counts downward), every line gap is 0, and the x-height, the cap height, and the position and thickness of the strikeout line and of the underline are the metadata's. `fontRevision` is the metadata's version, to the nearest 16.16 number.
//! - **What follows from the glyphs.** `head`'s bounds, and the CFF's `FontBBox`, are the bounds of all ink, 0 (and no `FontBBox`) for a font of none. `hhea` holds the widest advance and, over the glyphs with ink, the least left side bearing, the least right side bearing (the advance less the ink's right edge from the bearing) and the greatest extent (the bearing and the ink's width). `xAvgCharWidth` is the mean of the advances that are not 0, a half rounded up. The first and the last code point are the cmap's, each no more than U+FFFF. Bold's ink reaches half a pixel (a half unit rounded down) further right, and nothing else of its glyphs differs.
//! - **`usMaxContext`.** The most glyphs a lookup of GSUB or GPOS reads to decide one substitution or position, counted over the lookups as read-back decoded them ([`max_context`]).
//! - **The style.** Weight 400 and width 5 in both fonts, `macStyle` 1 and `fsSelection` bit 5 in Bold, `fsSelection` bit 6 in Regular and bit 7 in both. The font may be embedded without limit (`fsType` 0), is upright and is not of fixed pitch, and every reserved bit and word is 0. The character for a missing glyph is 0 and the one that breaks a line U+0020.
//! - **The names.** The family is the metadata's `font_name` and ` Sans Senior`, and the style `Regular` or `Bold`. The name records are the family (1), the style (2), `FontBuilder:<family>.<style>` (3), the family and the style (4), `Version ` and the version to three decimals (5), the family without its spaces, a hyphen and the style (6), and the metadata's copyright (0) with the `copyright_year` after its first `© `, manufacturer (8), designer (9), description (10), vendor URL (11), license (13), license URL (14) and sample text (19), each that the metadata gives; each once for Windows in English (3, 1, 0x409), and once for the Macintosh (1, 0, 0) when Mac Roman holds all its characters. The CFF is named by the names 6, 4 and 1.
//! - **The outlines' frame.** The CFF's `FontMatrix` scales a font unit to 1/`unitsPerEm` of an em, and is left out at the 1000 units a CFF takes without one. Each charstring gives its glyph the advance `hmtx` gives it.
//! - **The rest.** `gasp` has one range, of every size, that fits to the grid and does not smooth. The cmap holds a format 4 subtable for Unicode (0, 3) and for Windows (3, 1), a format 12 subtable for each, (0, 4) and (3, 10), when the font maps a code point past U+FFFF, and a format 14 subtable (0, 5) when it has a variation sequence, and no other.
//!
//! A font of runes alone, which has no metadata, takes [`runes_alone`]'s.
//!
//! What only the compile states is left out ([`crate::otf_tables`] lists those fields): a check of one would hold the compile to a copy of itself. `OS/2`'s Unicode ranges, which the specification's 169 blocks give, are left out too.

use std::collections::BTreeMap;

use read_fonts::tables::name::MacRomanMapping;

use super::ink::{Drawing, units};
use super::senior::Laid;
use super::sources::Metadata;
use crate::cff::Cff;
use crate::otf::{Chain, Layout, Subtable, tag_text};
use crate::otf_tables::{Field, Tables};
use crate::pyjson::Json;
use crate::readback::Ctx;

/// The tables every Senior holds, whatever its glyphs and its features.
pub const REQUIRED: [&[u8; 4]; 10] = [
    b"CFF ", b"OS/2", b"cmap", b"gasp", b"head", b"hhea", b"hmtx", b"maxp", b"name", b"post",
];
/// What the variant adds to the metadata's `font_name`.
const SUFFIX: &str = " Sans Senior";
/// `gasp` version 0, one range: up to 0xFFFF pixels per em, grid-fitted and not smoothed.
const GASP: [u8; 8] = [0, 0, 0, 1, 0xFF, 0xFF, 0, 1];
/// The units per em of a CFF that gives no `FontMatrix`.
const CFF_UNITS_PER_EM: i64 = 1000;
/// The last code point the first and the last character index can hold.
const LAST_INDEX: i64 = 0xFFFF;
const WINDOWS: (u16, u16, u16) = (3, 1, 0x409);
const MACINTOSH: (u16, u16, u16) = (1, 0, 0);

/// What the tables beside the glyphs and the layout say: the metadata, a pixel's size, and what follows from the glyphs of Regular. The four measures of the ink are none for a font of no ink.
#[derive(Clone, Debug, PartialEq)]
pub struct Face {
    metadata: Metadata,
    pixel: i64,
    bounds: Option<(i64, i64, i64, i64)>,
    /// The least left side bearing, the least right side bearing and the greatest extent.
    bearings: Option<(i64, i64, i64)>,
    widest: i64,
    average: i64,
    first: i64,
    last: i64,
    past_the_bmp: bool,
}

/// The metadata of a font of runes alone.
fn runes_alone() -> Metadata {
    Metadata {
        font_name: Some("AbbotsMortonSpaceportSenior".to_owned()),
        version: Some(1.0),
        units_per_em: Some(550),
        ascender: Some(550),
        descender: Some(-150),
        cap_height: Some(400),
        x_height: Some(300),
        strikeout_position: Some(200),
        strikeout_thickness: Some(50),
        underline_position: Some(-100),
        underline_thickness: Some(50),
        ..Metadata::default()
    }
}

/// What the tables say of the font of `laid`'s records whose ink is `drawings`, as the module docs give it, by the glyph files' `metadata`, or a font of runes alone's.
pub fn face(laid: &Laid<'_>, drawings: &[Drawing], metadata: Option<&Metadata>) -> Face {
    let advances: BTreeMap<&str, i64> = laid
        .computed
        .advances
        .iter()
        .map(|(name, advance)| (name.as_str(), units(*advance)))
        .collect();
    let mut bounds: Option<(i64, i64, i64, i64)> = None;
    let mut bearings: Option<(i64, i64, i64)> = None;
    for drawing in drawings {
        let (Some((left, bottom, right, top)), Some(advance)) =
            (drawing.bounds(), advances.get(drawing.name.as_str()))
        else {
            continue;
        };
        bounds = Some(bounds.map_or((left, bottom, right, top), |(a, b, c, d)| {
            (a.min(left), b.min(bottom), c.max(right), d.max(top))
        }));
        let extent = drawing.bearing + (right - left);
        let (one, two) = (drawing.bearing, advance - extent);
        bearings = Some(bearings.map_or((one, two, extent), |(a, b, c)| {
            (a.min(one), b.min(two), c.max(extent))
        }));
    }
    let wide: Vec<i64> = advances
        .values()
        .copied()
        .filter(|width| *width > 0)
        .collect();
    let (sum, count) = (
        wide.iter().map(|width| i128::from(*width)).sum::<i128>(),
        wide.len() as i128,
    );
    let codes = &laid.computed.cmap;
    let index = |code: Option<&i64>| code.copied().unwrap_or(0).min(LAST_INDEX);
    Face {
        metadata: metadata.cloned().unwrap_or_else(runes_alone),
        pixel: units(laid.pixel),
        bounds,
        bearings,
        widest: advances.values().copied().max().unwrap_or(0),
        average: if count == 0 {
            0
        } else {
            units((2 * sum + count).div_euclid(2 * count))
        },
        first: index(codes.keys().next()),
        last: index(codes.keys().next_back()),
        past_the_bmp: codes.keys().next_back().is_some_and(|code| *code > 0xFFFF),
    }
}

/// The most glyphs a lookup reads to decide one substitution or position, over both tables: a ligature's components, a contextual rule's input and lookahead, the two glyphs of a pair, one for any other substitution or adjustment, and none for an attachment.
pub fn max_context(tables: &[Option<&Layout>]) -> i64 {
    let longest = |subtable: &Subtable| -> usize {
        match subtable {
            Subtable::SingleSubst(_)
            | Subtable::MultipleSubst(_)
            | Subtable::AlternateSubst(_)
            | Subtable::SinglePos { .. } => 1,
            Subtable::LigatureSubst(sets) => sets
                .iter()
                .flat_map(|(_, ligatures)| ligatures)
                .map(|ligature| 1 + ligature.components.len())
                .max()
                .unwrap_or(0),
            Subtable::PairPos(_) => 2,
            Subtable::CursivePos { .. } | Subtable::MarkPos { .. } => 0,
            Subtable::ContextSubst(chain)
            | Subtable::ChainSubst(chain)
            | Subtable::ContextPos(chain)
            | Subtable::ChainPos(chain) => match chain {
                Chain::Coverages {
                    input, lookahead, ..
                } => input.len() + lookahead.len(),
                Chain::Glyphs { sets, .. } => sets
                    .iter()
                    .flatten()
                    .flatten()
                    .map(|rule| 1 + rule.input.len() + rule.lookahead.len())
                    .max()
                    .unwrap_or(0),
                Chain::Classes { sets, .. } => sets
                    .iter()
                    .flatten()
                    .flatten()
                    .map(|rule| 1 + rule.input.len() + rule.lookahead.len())
                    .max()
                    .unwrap_or(0),
            },
        }
    };
    let context = tables
        .iter()
        .flatten()
        .flat_map(|table| &table.lookups)
        .flat_map(|lookup| &lookup.subtables)
        .map(longest)
        .max()
        .unwrap_or(0);
    i64::try_from(context).expect("a rule's length fits i64")
}

impl Face {
    /// Each number field the build states, with its value in Regular, or in Bold when `bold`.
    fn fields(&self, bold: bool, max_context: i64) -> Vec<Field> {
        let grown = if bold { self.pixel.div_euclid(2) } else { 0 };
        let (x_min, y_min, x_max, y_max) = self.bounds.map_or((0, 0, 0, 0), |(a, b, c, d)| {
            (a, b, c.saturating_add(grown), d)
        });
        let (left, right, extent) = self.bearings.map_or((0, 0, 0), |(left, right, extent)| {
            (
                left,
                right.saturating_sub(grown),
                extent.saturating_add(grown),
            )
        });
        let metadata = &self.metadata;
        let mut found = vec![
            ("head", "majorVersion", 1),
            ("head", "minorVersion", 0),
            ("head", "magicNumber", 0x5F0F_3CF5),
            ("head", "flags", 3),
            ("head", "xMin", x_min),
            ("head", "yMin", y_min),
            ("head", "xMax", x_max),
            ("head", "yMax", y_max),
            ("head", "macStyle", i64::from(bold)),
            ("hhea", "lineGap", 0),
            ("hhea", "advanceWidthMax", self.widest),
            ("hhea", "minLeftSideBearing", left),
            ("hhea", "minRightSideBearing", right),
            ("hhea", "xMaxExtent", extent),
            ("hhea", "caretSlopeRise", 1),
            ("hhea", "caretSlopeRun", 0),
            ("hhea", "caretOffset", 0),
            ("hhea", "reserved", 0),
            ("hhea", "metricDataFormat", 0),
            ("OS/2", "version", 4),
            ("OS/2", "xAvgCharWidth", self.average),
            ("OS/2", "usWeightClass", 400),
            ("OS/2", "usWidthClass", 5),
            ("OS/2", "fsType", 0),
            ("OS/2", "fsSelection", if bold { 0xA0 } else { 0xC0 }),
            ("OS/2", "usFirstCharIndex", self.first),
            ("OS/2", "usLastCharIndex", self.last),
            ("OS/2", "sTypoLineGap", 0),
            ("OS/2", "usDefaultChar", 0),
            ("OS/2", "usBreakChar", 0x20),
            ("OS/2", "usMaxContext", max_context),
            ("post", "version", 0x0003_0000),
            ("post", "italicAngle", 0),
            ("post", "isFixedPitch", 0),
        ];
        let mut given = |table, name, value: Option<i64>| {
            found.extend(value.map(|value| (table, name, value)));
        };
        given("head", "unitsPerEm", metadata.units_per_em);
        given(
            "head",
            "fontRevision",
            metadata
                .version
                .map(|version| (version * 65536.0 + 0.5).floor() as i64),
        );
        for (table, name) in [
            ("hhea", "ascender"),
            ("OS/2", "sTypoAscender"),
            ("OS/2", "usWinAscent"),
        ] {
            given(table, name, metadata.ascender);
        }
        for (table, name) in [("hhea", "descender"), ("OS/2", "sTypoDescender")] {
            given(table, name, metadata.descender);
        }
        given(
            "OS/2",
            "usWinDescent",
            metadata.descender.map(|depth| -depth),
        );
        given("OS/2", "sxHeight", metadata.x_height);
        given("OS/2", "sCapHeight", metadata.cap_height);
        given("OS/2", "yStrikeoutPosition", metadata.strikeout_position);
        given("OS/2", "yStrikeoutSize", metadata.strikeout_thickness);
        given("post", "underlinePosition", metadata.underline_position);
        given("post", "underlineThickness", metadata.underline_thickness);
        found
    }

    /// The names by name ID, in Regular, or in Bold when `bold`; those the metadata's `font_name` or `version` give left out when it gives none.
    fn names(&self, bold: bool) -> BTreeMap<u16, String> {
        let metadata = &self.metadata;
        let style = if bold { "Bold" } else { "Regular" };
        let mut names: BTreeMap<u16, String> = BTreeMap::from([(2, style.to_owned())]);
        if let Some(name) = &metadata.font_name {
            let family = format!("{name}{SUFFIX}");
            names.insert(3, format!("FontBuilder:{family}.{style}"));
            names.insert(4, format!("{family} {style}"));
            names.insert(6, format!("{}-{style}", family.replace(' ', "")));
            names.insert(1, family);
        }
        if let Some(version) = metadata.version {
            names.insert(5, format!("Version {version:.3}"));
        }
        let copyright = metadata.copyright.as_ref().map(|notice| {
            match (notice.split_once("© "), metadata.copyright_year) {
                (Some((before, after)), Some(year)) => format!("{before}© {year} {after}"),
                _ => notice.clone(),
            }
        });
        for (id, text) in [
            (0, &copyright),
            (8, &metadata.manufacturer),
            (9, &metadata.designer),
            (10, &metadata.description),
            (11, &metadata.vendor_url),
            (13, &metadata.license),
            (14, &metadata.license_url),
            (19, &metadata.sample_text),
        ] {
            if let Some(text) = text {
                names.insert(id, text.clone());
            }
        }
        names
    }
}

/// The metadata fields a build needs that `metadata` leaves out.
fn missing(metadata: &Metadata) -> Vec<&'static str> {
    [
        ("font_name", metadata.font_name.is_none()),
        ("version", metadata.version.is_none()),
        ("units_per_em", metadata.units_per_em.is_none()),
        ("ascender", metadata.ascender.is_none()),
        ("descender", metadata.descender.is_none()),
        ("cap_height", metadata.cap_height.is_none()),
        ("x_height", metadata.x_height.is_none()),
        ("strikeout_position", metadata.strikeout_position.is_none()),
        (
            "strikeout_thickness",
            metadata.strikeout_thickness.is_none(),
        ),
        ("underline_position", metadata.underline_position.is_none()),
        (
            "underline_thickness",
            metadata.underline_thickness.is_none(),
        ),
    ]
    .into_iter()
    .filter_map(|(name, missing)| missing.then_some(name))
    .collect()
}

/// One font as the checks here read it: `Regular` or `Bold`, its tables, its advances and its outlines.
pub struct Style<'f, 'a> {
    pub name: &'static str,
    pub tables: &'f Tables,
    pub advances: &'f [u16],
    pub cff: &'f Cff<'a>,
}

/// Holds one font to `face`, as the module docs give it, `max_context` the context [`max_context`] counts and `sequences` whether the font has a variation sequence; returns how many number fields and name records were compared.
pub fn check(
    ctx: &mut Ctx,
    font: &Style<'_, '_>,
    face: &Face,
    max_context: i64,
    sequences: bool,
) -> Result<Json, String> {
    let (style, tables) = (font.name, font.tables);
    let bold = style == "Bold";
    for tag in REQUIRED {
        if !tables.held.contains(&tag) {
            ctx.diverge(format!(
                "tables: {style} holds no {} table, which every font of the build does",
                tag_text(*tag)
            ));
        }
    }
    let missing = missing(&face.metadata);
    if !missing.is_empty() && !bold {
        ctx.diverge(format!(
            "tables: the metadata gives no {}, which the font's tables are written from",
            missing.join(", ")
        ));
    }
    let mut compared = 0;
    for (table, name, want) in face.fields(bold, max_context) {
        if !tables.held.iter().any(|tag| tag_text(**tag) == table) {
            continue;
        }
        compared += 1;
        let have = tables.field(table, name);
        if have != Some(want) {
            let have = have.map_or_else(|| "missing".to_owned(), |value| value.to_string());
            ctx.diverge(format!(
                "tables: {style}'s {table} {name} is {have}, where the build intends {want}"
            ));
        }
    }
    compared += check_names(ctx, font, face, bold);
    if let Some(gasp) = &tables.gasp
        && *gasp != GASP
    {
        ctx.diverge(format!(
            "tables: {style}'s gasp is {gasp:02X?}, where the build intends one range of every size, fitted to the grid and not smoothed"
        ));
    }
    if tables.held.contains(&b"cmap") {
        let mut want = vec![(0, 3, 4), (3, 1, 4)];
        if face.past_the_bmp {
            want.extend([(0, 4, 12), (3, 10, 12)]);
        }
        if sequences {
            want.push((0, 5, 14));
        }
        want.sort_unstable();
        if tables.encodings != want {
            ctx.diverge(format!(
                "tables: {style}'s cmap holds the (platform, encoding, format) records {:?}, where the build intends {want:?}",
                tables.encodings
            ));
        }
    }
    check_cff(ctx, font, face, bold)?;
    Ok(Json::count(compared))
}

/// The font's name records are the build's, no more and no fewer; returns how many the build intends.
fn check_names(ctx: &mut Ctx, font: &Style<'_, '_>, face: &Face, bold: bool) -> usize {
    let style = font.name;
    let Some(have) = &font.tables.names else {
        return 0;
    };
    let mut want: BTreeMap<(u16, u16, u16, u16), String> = BTreeMap::new();
    for (id, text) in face.names(bold) {
        let mac = text.chars().all(|ch| MacRomanMapping.encode(ch).is_some());
        for (platform, encoding, language) in [Some(WINDOWS), mac.then_some(MACINTOSH)]
            .into_iter()
            .flatten()
        {
            want.insert((platform, encoding, language, id), text.clone());
        }
    }
    let count = want.len();
    for (platform, encoding, language, id, text) in have {
        let place = format!("name {id} for platform {platform}");
        match want.remove(&(*platform, *encoding, *language, *id)) {
            Some(meant) if meant == *text => {}
            Some(meant) => ctx.diverge(format!(
                "tables: {style}'s {place} is {text:?}, where the build intends {meant:?}"
            )),
            None => ctx.diverge(format!(
                "tables: {style} holds {place} in the encoding {encoding} and the language {language}, {text:?}, which the build does not write or writes once"
            )),
        }
    }
    for ((platform, _, _, id), text) in want {
        ctx.diverge(format!(
            "tables: {style} holds no name {id} for platform {platform}, where the build intends {text:?}"
        ));
    }
    count
}

/// The CFF table names the font as `name` does, scales its units as `head` does, bounds its ink, and gives each glyph the advance `hmtx` gives it.
fn check_cff(ctx: &mut Ctx, font: &Style<'_, '_>, face: &Face, bold: bool) -> Result<(), String> {
    let style = font.name;
    let top = font.cff.top();
    let names = face.names(bold);
    for (what, have, id) in [
        ("name", Some(&top.name), 6),
        ("FullName", top.full_name.as_ref(), 4),
        ("FamilyName", top.family_name.as_ref(), 1),
    ] {
        if let Some(want) = names.get(&id)
            && have != Some(want)
        {
            ctx.diverge(format!(
                "tables: {style}'s CFF {what} is {have:?}, where the build intends {want:?}"
            ));
        }
    }
    if let Some(em) = face.metadata.units_per_em {
        // A number of the matrix is read to 16 binary places at the scale the matrix is written at, which tells one count of units per em from the next.
        let scaled = |[a, b, c, d, e, f]: [f64; 6], scale: i32| {
            let unit = |value: f64| (value * em as f64 / f64::from(scale) - 1.0).abs() < 2e-5;
            unit(a) && unit(d) && [b, c, e, f] == [0.0; 4]
        };
        let right = match top.matrix {
            Some((matrix, scale)) => scaled(matrix, scale),
            None => em == CFF_UNITS_PER_EM,
        };
        if !right {
            let have = top.matrix.map_or_else(
                || "left out, which scales by 1/1000".to_owned(),
                |(matrix, scale)| format!("{matrix:?} over {scale}"),
            );
            ctx.diverge(format!(
                "tables: {style}'s CFF FontMatrix is {have}, where the font has {em} units per em"
            ));
        }
    }
    let grown = if bold { face.pixel.div_euclid(2) } else { 0 };
    let want = face
        .bounds
        .map(|(a, b, c, d)| [a, b, c.saturating_add(grown), d].map(|value| value as f64));
    if top.bounds != want {
        ctx.diverge(format!(
            "tables: {style}'s CFF FontBBox is {:?}, where its glyphs' ink fills {want:?}",
            top.bounds
        ));
    }
    let mut parted: Vec<String> = Vec::new();
    for (gid, advance) in font.advances.iter().enumerate() {
        let (_, width) = font.cff.drawing(gid)?;
        if width != i64::from(*advance) {
            parted.push(format!(
                "{} ({width} for {advance})",
                font.cff.glyph_order()[gid]
            ));
        }
    }
    if !parted.is_empty() {
        ctx.diverge(format!(
            "tables: {style}'s charstrings give {} glyph(s) another advance than hmtx, such as {}",
            parted.len(),
            parted[..parted.len().min(5)].join(", ")
        ));
    }
    Ok(())
}
