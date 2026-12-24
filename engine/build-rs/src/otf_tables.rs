//! The reader read-back ([`crate::readback_intent`]) takes the tables beside a font's layout and outlines from: `head`, `hhea`, `OS/2`, `post`, `name`, `gasp`, the cmap's encoding records and `hmtx`'s side bearings, over read-fonts as [`crate::otf`] is, and sharing nothing with the font compile.
//!
//! [`Tables::read`] reads a number field as `(table, field, value)` under the names the OpenType specification gives them, so a check states what it expects of a field by its name; a 16.16 number is its 32 bits, a field of flags all its 16, the reserved ones among them, and `hhea`'s four reserved words are one number, `reserved`. Every table is optional: the font may lack one, which the check that expects it reports. A table that is there and does not read is refused, with a message naming it.
//!
//! The reader leaves out what no check of read-back states: `head`'s times, `checksumAdjustment`, `lowestRecPPEM`, `fontDirectionHint` and `glyphDataFormat`; `OS/2`'s subscript and superscript fields, family class, PANOSE bytes, Unicode ranges, vendor and code page ranges; and `post`'s memory fields.

use read_fonts::tables::name::Encoding;
use read_fonts::{FontData, MinByteRange, ReadError, TableProvider};

use crate::otf::{COMPILED_TABLES, Sfnt};

/// A number field: its table, its name and its value.
pub type Field = (&'static str, &'static str, i64);

/// One name record: its platform, encoding, language and name ID, and its text.
pub type NameRecord = (u16, u16, u16, u16, String);

/// The tables as read-back reads them.
#[derive(Debug, Default)]
pub struct Tables {
    /// The tags of [`COMPILED_TABLES`] the font holds a table under.
    pub held: Vec<&'static [u8; 4]>,
    /// The number fields of `head`, `hhea`, `OS/2` and `post`.
    pub fields: Vec<Field>,
    /// The name records in the table's order, none when the font holds no `name`.
    pub names: Option<Vec<NameRecord>>,
    pub gasp: Option<Vec<u8>>,
    /// The cmap's encoding records in the table's order: platform, encoding and the subtable's format.
    pub encodings: Vec<(u16, u16, u16)>,
    /// Each glyph's left side bearing.
    pub bearings: Vec<i16>,
}

fn read(what: &str) -> impl Fn(ReadError) -> String + '_ {
    move |error| format!("its {what} table does not read: {error}")
}

/// `table`, refused when it lies past its data, where read-fonts reads a field as 0.
fn whole<'a, T: MinByteRange<'a>>(
    table: T,
    data: Option<FontData<'a>>,
    what: &str,
) -> Result<T, String> {
    let length = data.map_or(0, |data| data.len());
    if table.min_byte_range().end > length {
        return Err(format!(
            "its {what} table is {length} bytes, short of its fields"
        ));
    }
    Ok(table)
}

/// The 16 bits at byte `at` of the table `what`: a field of flags whole, of which read-fonts keeps the bits the specification defines.
fn word(data: Option<FontData<'_>>, at: usize, what: &str) -> Result<i64, String> {
    data.and_then(|data| data.read_at::<u16>(at).ok())
        .map(i64::from)
        .ok_or_else(|| format!("its {what} table is short of its fields"))
}

impl Tables {
    /// Reads the font's tables, whose `hmtx` holds a bearing for each of its `glyphs` glyphs, as [`crate::otf::advances`] has checked.
    pub fn read(sfnt: &Sfnt<'_>, glyphs: usize) -> Result<Self, String> {
        let font = sfnt.font();
        let mut found = Tables {
            held: COMPILED_TABLES
                .into_iter()
                .filter(|tag| sfnt.table(tag).is_some())
                .collect(),
            gasp: sfnt.table(b"gasp").map(<[u8]>::to_vec),
            ..Tables::default()
        };
        let data = |tag: &[u8; 4]| sfnt.table(tag).map(FontData::new);
        let holds = |tag: &[u8; 4]| sfnt.table(tag).is_some();
        let mut fields: Vec<Field> = Vec::new();
        if holds(b"head") {
            let head = whole(font.head().map_err(read("head"))?, data(b"head"), "head")?;
            let bits = |value: [u8; 4]| i64::from(i32::from_be_bytes(value));
            let flags = |at: usize| word(data(b"head"), at, "head");
            fields.extend([
                ("head", "majorVersion", i64::from(head.version().major)),
                ("head", "minorVersion", i64::from(head.version().minor)),
                (
                    "head",
                    "fontRevision",
                    bits(head.font_revision().to_be_bytes()),
                ),
                ("head", "magicNumber", i64::from(head.magic_number())),
                ("head", "flags", flags(16)?),
                ("head", "unitsPerEm", i64::from(head.units_per_em())),
                ("head", "xMin", i64::from(head.x_min())),
                ("head", "yMin", i64::from(head.y_min())),
                ("head", "xMax", i64::from(head.x_max())),
                ("head", "yMax", i64::from(head.y_max())),
                ("head", "macStyle", flags(44)?),
            ]);
        }
        let metrics = if holds(b"hhea") {
            let hhea = whole(font.hhea().map_err(read("hhea"))?, data(b"hhea"), "hhea")?;
            fields.extend([
                ("hhea", "ascender", i64::from(hhea.ascender().to_i16())),
                ("hhea", "descender", i64::from(hhea.descender().to_i16())),
                ("hhea", "lineGap", i64::from(hhea.line_gap().to_i16())),
                (
                    "hhea",
                    "advanceWidthMax",
                    i64::from(hhea.advance_width_max().to_u16()),
                ),
                (
                    "hhea",
                    "minLeftSideBearing",
                    i64::from(hhea.min_left_side_bearing().to_i16()),
                ),
                (
                    "hhea",
                    "minRightSideBearing",
                    i64::from(hhea.min_right_side_bearing().to_i16()),
                ),
                (
                    "hhea",
                    "xMaxExtent",
                    i64::from(hhea.x_max_extent().to_i16()),
                ),
                ("hhea", "caretSlopeRise", i64::from(hhea.caret_slope_rise())),
                ("hhea", "caretSlopeRun", i64::from(hhea.caret_slope_run())),
                ("hhea", "caretOffset", i64::from(hhea.caret_offset())),
                (
                    "hhea",
                    "reserved",
                    data(b"hhea")
                        .and_then(|data| data.read_at::<i64>(24).ok())
                        .unwrap_or_default(),
                ),
                (
                    "hhea",
                    "metricDataFormat",
                    i64::from(hhea.metric_data_format()),
                ),
            ]);
            usize::from(hhea.number_of_h_metrics())
        } else {
            0
        };
        if holds(b"OS/2") {
            let os2 = whole(font.os2().map_err(read("OS/2"))?, data(b"OS/2"), "OS/2")?;
            fields.extend([
                ("OS/2", "version", i64::from(os2.version())),
                ("OS/2", "xAvgCharWidth", i64::from(os2.x_avg_char_width())),
                ("OS/2", "usWeightClass", i64::from(os2.us_weight_class())),
                ("OS/2", "usWidthClass", i64::from(os2.us_width_class())),
                ("OS/2", "fsType", i64::from(os2.fs_type())),
                ("OS/2", "yStrikeoutSize", i64::from(os2.y_strikeout_size())),
                (
                    "OS/2",
                    "yStrikeoutPosition",
                    i64::from(os2.y_strikeout_position()),
                ),
                ("OS/2", "fsSelection", word(data(b"OS/2"), 62, "OS/2")?),
                (
                    "OS/2",
                    "usFirstCharIndex",
                    i64::from(os2.us_first_char_index()),
                ),
                (
                    "OS/2",
                    "usLastCharIndex",
                    i64::from(os2.us_last_char_index()),
                ),
                ("OS/2", "sTypoAscender", i64::from(os2.s_typo_ascender())),
                ("OS/2", "sTypoDescender", i64::from(os2.s_typo_descender())),
                ("OS/2", "sTypoLineGap", i64::from(os2.s_typo_line_gap())),
                ("OS/2", "usWinAscent", i64::from(os2.us_win_ascent())),
                ("OS/2", "usWinDescent", i64::from(os2.us_win_descent())),
            ]);
            for (name, value) in [
                ("sxHeight", os2.sx_height().map(i64::from)),
                ("sCapHeight", os2.s_cap_height().map(i64::from)),
                ("usDefaultChar", os2.us_default_char().map(i64::from)),
                ("usBreakChar", os2.us_break_char().map(i64::from)),
                ("usMaxContext", os2.us_max_context().map(i64::from)),
            ] {
                fields.extend(value.map(|value| ("OS/2", name, value)));
            }
        }
        if holds(b"post") {
            let post = whole(font.post().map_err(read("post"))?, data(b"post"), "post")?;
            let version = u32::from_be_bytes(post.version().to_be_bytes());
            let angle = i32::from_be_bytes(post.italic_angle().to_be_bytes());
            fields.extend([
                ("post", "version", i64::from(version)),
                ("post", "italicAngle", i64::from(angle)),
                (
                    "post",
                    "underlinePosition",
                    i64::from(post.underline_position().to_i16()),
                ),
                (
                    "post",
                    "underlineThickness",
                    i64::from(post.underline_thickness().to_i16()),
                ),
                ("post", "isFixedPitch", i64::from(post.is_fixed_pitch())),
            ]);
        }
        found.fields = fields;
        if holds(b"name") {
            found.names = Some(names(sfnt)?);
        }
        if holds(b"cmap") {
            let cmap = font.cmap().map_err(read("cmap"))?;
            for record in cmap.encoding_records() {
                let subtable = record.subtable(cmap.offset_data()).map_err(read("cmap"))?;
                found.encodings.push((
                    record.platform_id() as u16,
                    record.encoding_id(),
                    subtable.format(),
                ));
            }
        }
        let hmtx = data(b"hmtx").ok_or("it has no hmtx table")?;
        for gid in 0..glyphs {
            let at = if gid < metrics {
                4 * gid + 2
            } else {
                4 * metrics + 2 * (gid - metrics)
            };
            let bearing = hmtx
                .read_at::<i16>(at)
                .map_err(|_| format!("its hmtx holds no left side bearing for glyph {gid}"))?;
            found.bearings.push(bearing);
        }
        Ok(found)
    }

    /// The value of a number field, or none when the font holds no such table or its version no such field.
    pub fn field(&self, table: &str, name: &str) -> Option<i64> {
        self.fields
            .iter()
            .find(|(held, field, _)| *held == table && *field == name)
            .map(|(_, _, value)| *value)
    }
}

/// The `name` table's records, each text as its platform and encoding write it.
fn names(sfnt: &Sfnt<'_>) -> Result<Vec<NameRecord>, String> {
    let table = sfnt.font().name().map_err(read("name"))?;
    let records = table.name_record();
    if records.len() != usize::from(table.count()) {
        return Err("its name table is short of its records".to_owned());
    }
    records
        .iter()
        .map(|record| {
            let (platform, encoding) = (record.platform_id(), record.encoding_id());
            let id = record.name_id().to_u16();
            if matches!(Encoding::new(platform, encoding), Encoding::Unknown) {
                return Err(format!(
                    "its name table holds name {id} for platform {platform} in the encoding {encoding}, which read-back does not read"
                ));
            }
            let text = record
                .string(table.string_data())
                .map_err(read("name"))?
                .chars()
                .collect();
            Ok((platform, encoding, record.language_id(), id, text))
        })
        .collect()
}
