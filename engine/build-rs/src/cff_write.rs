//! The `CFF ` table writer: one name-keyed CFF 1 font (Adobe Technical Note #5176, "The Compact Font Format Specification") whose glyphs are rectilinear polygons, with Type 2 charstrings (Technical Note #5177) of six operators: `rmoveto`, `hmoveto`, `vmoveto`, `hlineto`, `vlineto` and `endchar`. No curves, hints, subroutines, CID keys, FDArray or custom encoding: what the font's rectilinear outlines need, and no more.
//!
//! # The table
//!
//! In file order, as TN #5176 lays a CFF out: the header (major 1, minor 0, a 4-byte header, and the size of the largest offset into the table); the Name INDEX of the PostScript name; the Top DICT INDEX of one Top DICT; the String INDEX; an empty Global Subr INDEX; the charset; the CharStrings INDEX. The Private DICT is empty, as the font has no non-default private value: TN #5176's "Private DICT Data" allows a Private DICT of length 0, and the Top DICT gives it size 0 at the table's end, where fontTools writes one.
//!
//! The Top DICT holds, in this order: `FullName` and `FamilyName` (SIDs), `FontMatrix` when the font's units per em are not 1000 (1/unitsPerEm on the diagonal, each written as a real number to eight significant digits, the precision fontTools and the AFDKO write it to, so a reader parses the same values from both), `FontBBox` (the union of the glyphs' bounds, left out when no glyph draws), `charset`, `Private` and `CharStrings`. The three offsets are always written as 5-byte integers (operator 29), so the DICT's size does not depend on them and the table is laid out in one pass. Every other entry takes its default (Table 9): `isFixedPitch` false, `ItalicAngle` 0, `UnderlinePosition` -100, `UnderlineThickness` 50, `PaintType` 0, `CharstringType` 2, `StrokeWidth` 0, the standard encoding; and the Private DICT's (Table 23), `defaultWidthX` and `nominalWidthX` 0 among them.
//!
//! Strings: a glyph name or a DICT string that is one of the 391 standard strings (Appendix A) takes its SID; every other takes the next SID from 391 up in the order first used (`FullName`, `FamilyName`, then the glyph names in glyph order) and goes into the String INDEX in that order. The charset is whichever of formats 0, 1 and 2 (TN #5176's "Charsets") is smallest, the lowest format on a tie. Each INDEX (TN #5176's "INDEX Data") uses the smallest offset size that holds its last offset, and an empty one is its count alone.
//!
//! # Charstrings
//!
//! A glyph's charstring is its advance width, written as the first operand of its first operator, as fontTools' `T2CharStringPen` writes it (with `nominalWidthX` 0, the width itself), then each contour, then `endchar`. A contour is a move to its first point relative to the current point (`hmoveto` when the move is horizontal or nothing, `vmoveto` when it is vertical, `rmoveto` otherwise), then its edges up to its last point as alternating `hlineto` and `vlineto` runs, each run starting with the operator of its first edge and holding at most [`RUN_OPERANDS`], one less than the Type 2 argument stack's limit; a longer run of alternating edges is split from its end, so its first operator takes the remainder, as fontTools' specializer, which merges a glyph's edges from its last one back, splits it. The edge from the last point back to the first is implicit, as the next moveto or `endchar` closes the path, and the current point is the contour's last point. A drawing pen records the same path, `moveTo` the first point, `lineTo` each other point in order and `closePath`, as fontTools records the font it builds from the same points. The writer refuses a contour with fewer than two points, an edge that is neither horizontal nor vertical or has no length, a number past the 16-bit range, and a glyph name or string past what the format holds.
//!
//! The numbers are written in the shortest form TN #5176's Table 3 (DICT) and TN #5177's "Charstring Number Encoding" (charstrings) give: one byte for -107 to 107, two for -1131 to 1131, three (operator 28) to the 16-bit range, and in a DICT five (operator 29) past that. A real number is the nibble form of TN #5176's Table 5.

use std::collections::HashMap;

use crate::assembly::Glyph;

/// The 391 standard strings of TN #5176's Appendix A, in SID order.
pub const STANDARD_STRINGS: &str = ".notdef space exclam quotedbl numbersign dollar percent ampersand quoteright parenleft parenright asterisk \
plus comma hyphen period slash zero one two three four five six seven eight nine colon semicolon less equal \
greater question at A B C D E F G H I J K L M N O P Q R S T U V W X Y Z bracketleft backslash bracketright \
asciicircum underscore quoteleft a b c d e f g h i j k l m n o p q r s t u v w x y z braceleft bar braceright \
asciitilde exclamdown cent sterling fraction yen florin section currency quotesingle quotedblleft \
guillemotleft guilsinglleft guilsinglright fi fl endash dagger daggerdbl periodcentered paragraph bullet \
quotesinglbase quotedblbase quotedblright guillemotright ellipsis perthousand questiondown grave acute \
circumflex tilde macron breve dotaccent dieresis ring cedilla hungarumlaut ogonek caron emdash AE ordfeminine \
Lslash Oslash OE ordmasculine ae dotlessi lslash oslash oe germandbls onesuperior logicalnot mu trademark Eth \
onehalf plusminus Thorn onequarter divide brokenbar degree thorn threequarters twosuperior registered minus \
eth multiply threesuperior copyright Aacute Acircumflex Adieresis Agrave Aring Atilde Ccedilla Eacute \
Ecircumflex Edieresis Egrave Iacute Icircumflex Idieresis Igrave Ntilde Oacute Ocircumflex Odieresis Ograve \
Otilde Scaron Uacute Ucircumflex Udieresis Ugrave Yacute Ydieresis Zcaron aacute acircumflex adieresis agrave \
aring atilde ccedilla eacute ecircumflex edieresis egrave iacute icircumflex idieresis igrave ntilde oacute \
ocircumflex odieresis ograve otilde scaron uacute ucircumflex udieresis ugrave yacute ydieresis zcaron \
exclamsmall Hungarumlautsmall dollaroldstyle dollarsuperior ampersandsmall Acutesmall parenleftsuperior \
parenrightsuperior twodotenleader onedotenleader zerooldstyle oneoldstyle twooldstyle threeoldstyle \
fouroldstyle fiveoldstyle sixoldstyle sevenoldstyle eightoldstyle nineoldstyle commasuperior \
threequartersemdash periodsuperior questionsmall asuperior bsuperior centsuperior dsuperior esuperior \
isuperior lsuperior msuperior nsuperior osuperior rsuperior ssuperior tsuperior ff ffi ffl parenleftinferior \
parenrightinferior Circumflexsmall hyphensuperior Gravesmall Asmall Bsmall Csmall Dsmall Esmall Fsmall Gsmall \
Hsmall Ismall Jsmall Ksmall Lsmall Msmall Nsmall Osmall Psmall Qsmall Rsmall Ssmall Tsmall Usmall Vsmall \
Wsmall Xsmall Ysmall Zsmall colonmonetary onefitted rupiah Tildesmall exclamdownsmall centoldstyle Lslashsmall \
Scaronsmall Zcaronsmall Dieresissmall Brevesmall Caronsmall Dotaccentsmall Macronsmall figuredash \
hypheninferior Ogoneksmall Ringsmall Cedillasmall questiondownsmall oneeighth threeeighths fiveeighths \
seveneighths onethird twothirds zerosuperior foursuperior fivesuperior sixsuperior sevensuperior eightsuperior \
ninesuperior zeroinferior oneinferior twoinferior threeinferior fourinferior fiveinferior sixinferior \
seveninferior eightinferior nineinferior centinferior dollarinferior periodinferior commainferior Agravesmall \
Aacutesmall Acircumflexsmall Atildesmall Adieresissmall Aringsmall AEsmall Ccedillasmall Egravesmall \
Eacutesmall Ecircumflexsmall Edieresissmall Igravesmall Iacutesmall Icircumflexsmall Idieresissmall Ethsmall \
Ntildesmall Ogravesmall Oacutesmall Ocircumflexsmall Otildesmall Odieresissmall OEsmall Oslashsmall \
Ugravesmall Uacutesmall Ucircumflexsmall Udieresissmall Yacutesmall Thornsmall Ydieresissmall 001.000 001.001 \
001.002 001.003 Black Bold Book Light Medium Regular Roman Semibold";
/// How many standard strings there are, the first custom string's SID.
pub const STANDARD_COUNT: usize = 391;
/// The most operands one `hlineto` or `vlineto` run takes: one less than the Type 2 argument stack's 48 (TN #5177, Appendix B), as fontTools' specializer stops a run, so a subroutinizer can still put a subroutine call's operand on the stack. 48 would be legal, but no shipped font has a 48-operand operator, and this keeps every charstring's bytes fontTools' own.
pub const RUN_OPERANDS: usize = 47;
/// The default `FontMatrix` (Table 9), which a font of 1000 units per em keeps.
const DEFAULT_UNITS_PER_EM: u16 = 1000;
/// The characters a PostScript name may not hold beside whitespace and control characters (TN #5176's "Name INDEX").
const NAME_EXCLUDED: &str = "[](){}<>/%";

/// The Type 2 operators the charstrings use.
mod op {
    pub const VMOVETO: u8 = 4;
    pub const HLINETO: u8 = 6;
    pub const VLINETO: u8 = 7;
    pub const ENDCHAR: u8 = 14;
    pub const RMOVETO: u8 = 21;
    pub const HMOVETO: u8 = 22;
}

/// The Top DICT operators the writer uses (Table 9); a two-byte operator is `12` and the second byte.
mod top {
    pub const FULL_NAME: &[u8] = &[2];
    pub const FAMILY_NAME: &[u8] = &[3];
    pub const FONT_BBOX: &[u8] = &[5];
    pub const FONT_MATRIX: &[u8] = &[12, 7];
    pub const CHARSET: &[u8] = &[15];
    pub const CHAR_STRINGS: &[u8] = &[17];
    pub const PRIVATE: &[u8] = &[18];
}

/// What the table describes: the font's PostScript name, its full and family names, its units per em, and its glyphs in glyph order, the first `.notdef`.
pub struct CffFont<'a> {
    pub postscript_name: &'a str,
    pub full_name: &'a str,
    pub family_name: &'a str,
    pub units_per_em: u16,
    pub glyphs: &'a [Glyph],
}

/// The table's bytes.
pub fn write(font: &CffFont<'_>) -> Result<Vec<u8>, String> {
    check_name(font.postscript_name)?;
    let Some(first) = font.glyphs.first() else {
        return Err("a CFF font holds at least `.notdef`".to_owned());
    };
    if first.name != ".notdef" {
        return Err(format!("the first glyph is {:?}, not .notdef", first.name));
    }
    let mut strings = Strings::new();
    let full_name = strings.sid(font.full_name)?;
    let family_name = strings.sid(font.family_name)?;
    let mut sids: Vec<u16> = Vec::with_capacity(font.glyphs.len());
    let mut seen: HashMap<&str, usize> = HashMap::with_capacity(font.glyphs.len());
    for (index, glyph) in font.glyphs.iter().enumerate() {
        if let Some(earlier) = seen.insert(glyph.name.as_str(), index) {
            return Err(format!(
                "glyphs {earlier} and {index} are both named {:?}",
                glyph.name
            ));
        }
        if index > 0 {
            if !glyph.name.bytes().all(|byte| (33..=126).contains(&byte)) {
                return Err(format!(
                    "the glyph name {:?} holds a character outside printable ASCII",
                    glyph.name
                ));
            }
            sids.push(strings.sid(&glyph.name)?);
        }
    }
    let charstrings: Vec<Vec<u8>> = font
        .glyphs
        .iter()
        .map(|glyph| charstring(glyph).map_err(|error| format!("glyph {:?}: {error}", glyph.name)))
        .collect::<Result<_, _>>()?;
    let bbox = font
        .glyphs
        .iter()
        .filter_map(Glyph::bounds)
        .reduce(|(a, b, c, d), (x0, y0, x1, y1)| (a.min(x0), b.min(y0), c.max(x1), d.max(y1)));

    let name_index = index(&[font.postscript_name.as_bytes()])?;
    let string_index = index(
        &strings
            .custom
            .iter()
            .map(String::as_bytes)
            .collect::<Vec<_>>(),
    )?;
    let global_subrs = index(&[])?;
    let charset = charset(&sids);
    let charstrings_index = index(&charstrings.iter().map(Vec::as_slice).collect::<Vec<_>>())?;

    let top_dict = |charset_at: usize, charstrings_at: usize, private_at: usize| {
        let mut dict = Vec::new();
        push_dict_int(&mut dict, i64::from(full_name));
        dict.extend_from_slice(top::FULL_NAME);
        push_dict_int(&mut dict, i64::from(family_name));
        dict.extend_from_slice(top::FAMILY_NAME);
        if font.units_per_em != DEFAULT_UNITS_PER_EM {
            let scale = 1.0 / f64::from(font.units_per_em);
            push_real(&mut dict, scale);
            push_dict_int(&mut dict, 0);
            push_dict_int(&mut dict, 0);
            push_real(&mut dict, scale);
            push_dict_int(&mut dict, 0);
            push_dict_int(&mut dict, 0);
            dict.extend_from_slice(top::FONT_MATRIX);
        }
        if let Some((x0, y0, x1, y1)) = bbox.filter(|bbox| *bbox != (0, 0, 0, 0)) {
            for value in [x0, y0, x1, y1] {
                push_dict_int(&mut dict, value);
            }
            dict.extend_from_slice(top::FONT_BBOX);
        }
        push_offset(&mut dict, charset_at);
        dict.extend_from_slice(top::CHARSET);
        push_dict_int(&mut dict, 0);
        push_offset(&mut dict, private_at);
        dict.extend_from_slice(top::PRIVATE);
        push_offset(&mut dict, charstrings_at);
        dict.extend_from_slice(top::CHAR_STRINGS);
        dict
    };

    const HEADER_SIZE: usize = 4;
    let top_size = index(&[&top_dict(0, 0, 0)])?.len();
    let charset_at =
        HEADER_SIZE + name_index.len() + top_size + string_index.len() + global_subrs.len();
    let charstrings_at = charset_at + charset.len();
    let end = charstrings_at + charstrings_index.len();
    let top_index = index(&[&top_dict(charset_at, charstrings_at, end)])?;
    debug_assert_eq!(top_index.len(), top_size);
    if u32::try_from(end).is_err() {
        return Err(format!(
            "the table would be {end} bytes, past 32-bit offsets"
        ));
    }

    let mut table = Vec::with_capacity(end);
    table.extend_from_slice(&[1, 0, HEADER_SIZE as u8, offset_size(end)]);
    for part in [
        &name_index,
        &top_index,
        &string_index,
        &global_subrs,
        &charset,
        &charstrings_index,
    ] {
        table.extend_from_slice(part);
    }
    debug_assert_eq!(table.len(), end);
    Ok(table)
}

/// Refuses a PostScript name TN #5176's "Name INDEX" does not allow: empty, past 127 bytes, or holding a byte outside printable ASCII or one of `[](){}<>/%`.
fn check_name(name: &str) -> Result<(), String> {
    let allowed =
        |byte: u8| (33..=126).contains(&byte) && !NAME_EXCLUDED.as_bytes().contains(&byte);
    if name.is_empty() || name.len() > 127 || !name.bytes().all(allowed) {
        return Err(format!(
            "the PostScript name {name:?} is not 1 to 127 printable ASCII characters outside {NAME_EXCLUDED}"
        ));
    }
    Ok(())
}

/// The SIDs of the strings a table uses: the standard strings', and the custom strings in the order first used.
struct Strings {
    standard: HashMap<&'static str, u16>,
    custom: Vec<String>,
    custom_sids: HashMap<String, u16>,
}

impl Strings {
    fn new() -> Self {
        Strings {
            standard: STANDARD_STRINGS
                .split_ascii_whitespace()
                .enumerate()
                .map(|(sid, name)| (name, sid as u16))
                .collect(),
            custom: Vec::new(),
            custom_sids: HashMap::new(),
        }
    }

    fn sid(&mut self, text: &str) -> Result<u16, String> {
        if let Some(&sid) = self.standard.get(text) {
            return Ok(sid);
        }
        if let Some(&sid) = self.custom_sids.get(text) {
            return Ok(sid);
        }
        let sid = u16::try_from(STANDARD_COUNT + self.custom.len())
            .map_err(|_| "the font holds more strings than SIDs can name".to_owned())?;
        self.custom.push(text.to_owned());
        self.custom_sids.insert(text.to_owned(), sid);
        Ok(sid)
    }
}

/// The smallest offset size, in bytes, that holds `value`.
fn offset_size(value: usize) -> u8 {
    match value {
        0..=0xFF => 1,
        0x100..=0xFFFF => 2,
        0x1_0000..=0xFF_FFFF => 3,
        _ => 4,
    }
}

/// An INDEX of `items` (TN #5176's "INDEX Data"): its count, and for a count past 0 the offset size, the 1-based offsets and the data.
pub fn index(items: &[&[u8]]) -> Result<Vec<u8>, String> {
    let count = u16::try_from(items.len())
        .map_err(|_| format!("an INDEX of {} items, past 65,535", items.len()))?;
    let mut out = count.to_be_bytes().to_vec();
    if items.is_empty() {
        return Ok(out);
    }
    let data_size: usize = items.iter().map(|item| item.len()).sum();
    if u32::try_from(data_size + 1).is_err() {
        return Err("an INDEX past 32-bit offsets".to_owned());
    }
    let size = offset_size(data_size + 1);
    out.push(size);
    let mut offset = 1usize;
    for item in std::iter::once(&[][..]).chain(items.iter().copied()) {
        offset += item.len();
        let bytes = (offset as u32).to_be_bytes();
        out.extend_from_slice(&bytes[4 - usize::from(size)..]);
    }
    for item in items {
        out.extend_from_slice(item);
    }
    Ok(out)
}

/// A charset of `sids`, the SIDs of glyphs 1 on (TN #5176's "Charsets"), in whichever of formats 0, 1 and 2 is smallest.
pub fn charset(sids: &[u16]) -> Vec<u8> {
    let mut format0 = vec![0u8];
    for sid in sids {
        format0.extend_from_slice(&sid.to_be_bytes());
    }
    // Each run of consecutive SIDs, as its first SID and how many follow it.
    let mut runs: Vec<(u16, usize)> = Vec::new();
    for &sid in sids {
        match runs.last_mut() {
            Some((first, left)) if usize::from(*first) + *left + 1 == usize::from(sid) => {
                *left += 1
            }
            _ => runs.push((sid, 0)),
        }
    }
    let ranges = |most: usize, wide: bool| -> Vec<u8> {
        let mut out = vec![if wide { 2 } else { 1 }];
        for &(first, left) in &runs {
            let mut start = first;
            let mut remaining = left + 1;
            while remaining > 0 {
                let taken = remaining.min(most + 1);
                out.extend_from_slice(&start.to_be_bytes());
                let n_left = taken - 1;
                if wide {
                    out.extend_from_slice(&(n_left as u16).to_be_bytes());
                } else {
                    out.push(n_left as u8);
                }
                start = start.wrapping_add(taken as u16);
                remaining -= taken;
            }
        }
        out
    };
    let format1 = ranges(usize::from(u8::MAX), false);
    let format2 = ranges(usize::from(u16::MAX), true);
    [format0, format1, format2]
        .into_iter()
        .min_by_key(Vec::len)
        .expect("three formats")
}

/// A DICT integer operand (TN #5176's Table 3).
pub fn push_dict_int(out: &mut Vec<u8>, value: i64) {
    match value {
        -107..=107 => out.push((value + 139) as u8),
        108..=1131 => {
            let w = value - 108;
            out.extend_from_slice(&[(w / 256 + 247) as u8, (w % 256) as u8]);
        }
        -1131..=-108 => {
            let w = -value - 108;
            out.extend_from_slice(&[(w / 256 + 251) as u8, (w % 256) as u8]);
        }
        -32768..=32767 => {
            out.push(28);
            out.extend_from_slice(&(value as i16).to_be_bytes());
        }
        _ => {
            out.push(29);
            out.extend_from_slice(&(value as i32).to_be_bytes());
        }
    }
}

/// An offset in a DICT, always five bytes (operator 29), so a DICT's size does not depend on where its offsets point.
fn push_offset(out: &mut Vec<u8>, offset: usize) {
    out.push(29);
    out.extend_from_slice(&(offset as u32).to_be_bytes());
}

/// A real number operand (TN #5176's Table 5) to eight significant digits: the digits as an integer and a power of ten, `18181818E-10` for 1/550.
pub fn push_real(out: &mut Vec<u8>, value: f64) {
    let mut nibbles: Vec<u8> = Vec::new();
    if value != 0.0 {
        let scientific = format!("{:.7e}", value.abs());
        let (mantissa, exponent) = scientific.split_once('e').expect("an exponent");
        let mut digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
        let mut power: i32 = exponent.parse::<i32>().expect("an integer exponent") - 7;
        while digits.len() > 1 && digits.ends_with('0') {
            digits.pop();
            power += 1;
        }
        if value < 0.0 {
            nibbles.push(0xE);
        }
        nibbles.extend(digits.bytes().map(|digit| digit - b'0'));
        if power != 0 {
            nibbles.push(if power < 0 { 0xC } else { 0xB });
            nibbles.extend(
                power
                    .unsigned_abs()
                    .to_string()
                    .bytes()
                    .map(|digit| digit - b'0'),
            );
        }
    } else {
        nibbles.push(0);
    }
    nibbles.push(0xF);
    if nibbles.len() % 2 == 1 {
        nibbles.push(0xF);
    }
    out.push(30);
    out.extend(nibbles.chunks(2).map(|pair| (pair[0] << 4) | pair[1]));
}

/// A Type 2 charstring number operand (TN #5177's "Charstring Number Encoding") in the 16-bit range.
pub fn push_number(out: &mut Vec<u8>, value: i64) -> Result<(), String> {
    match value {
        -107..=107 => out.push((value + 139) as u8),
        108..=1131 => {
            let w = value - 108;
            out.extend_from_slice(&[(w / 256 + 247) as u8, (w % 256) as u8]);
        }
        -1131..=-108 => {
            let w = -value - 108;
            out.extend_from_slice(&[(w / 256 + 251) as u8, (w % 256) as u8]);
        }
        -32768..=32767 => {
            out.push(28);
            out.extend_from_slice(&(value as i16).to_be_bytes());
        }
        _ => return Err(format!("the number {value} is past the 16-bit range")),
    }
    Ok(())
}

/// A glyph's charstring (the module docs' second section).
pub fn charstring(glyph: &Glyph) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    // The width goes before the first operator's own operands.
    let mut width = Some(i64::from(glyph.advance));
    let mut operator = |out: &mut Vec<u8>, operands: &[i64], code: u8| -> Result<(), String> {
        for value in width.take().iter().chain(operands) {
            push_number(out, *value)?;
        }
        out.push(code);
        Ok(())
    };
    let mut current = (0i64, 0i64);
    for contour in &glyph.contours {
        if contour.len() < 2 {
            return Err(format!("a contour of {} points", contour.len()));
        }
        let (x, y) = contour[0];
        let (dx, dy) = (x - current.0, y - current.1);
        if dy == 0 {
            operator(&mut out, &[dx], op::HMOVETO)?;
        } else if dx == 0 {
            operator(&mut out, &[dy], op::VMOVETO)?;
        } else {
            operator(&mut out, &[dx, dy], op::RMOVETO)?;
        }
        // The contour's edges as maximal runs that alternate horizontal and vertical edges, each `(starts horizontal, operands)`.
        let mut runs: Vec<(bool, Vec<i64>)> = Vec::new();
        for pair in contour.windows(2) {
            let (dx, dy) = (pair[1].0 - pair[0].0, pair[1].1 - pair[0].1);
            let edge_horizontal = match (dx, dy) {
                (0, 0) => return Err(format!("an edge of no length at {:?}", pair[0])),
                (_, 0) => true,
                (0, _) => false,
                _ => {
                    return Err(format!(
                        "the edge from {:?} to {:?} is neither horizontal nor vertical",
                        pair[0], pair[1]
                    ));
                }
            };
            let operand = if edge_horizontal { dx } else { dy };
            match runs.last_mut() {
                // A run's next edge is horizontal when it started horizontal and holds an even number of edges.
                Some((starts, operands))
                    if (*starts == (operands.len() % 2 == 0)) == edge_horizontal =>
                {
                    operands.push(operand)
                }
                _ => runs.push((edge_horizontal, vec![operand])),
            }
        }
        for (starts_horizontal, operands) in runs {
            // Split from the end, as fontTools' specializer merges from the end: the first operator takes the remainder.
            let first = operands.len() - (operands.len() - 1) / RUN_OPERANDS * RUN_OPERANDS;
            let mut horizontal = starts_horizontal;
            let mut at = 0;
            for size in std::iter::once(first).chain(std::iter::repeat_n(
                RUN_OPERANDS,
                (operands.len() - first) / RUN_OPERANDS,
            )) {
                let code = if horizontal { op::HLINETO } else { op::VLINETO };
                operator(&mut out, &operands[at..at + size], code)?;
                horizontal ^= size % 2 == 1;
                at += size;
            }
        }
        current = contour[contour.len() - 1];
    }
    operator(&mut out, &[], op::ENDCHAR)?;
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn glyph(name: &str, advance: u16, contours: Vec<Vec<(i64, i64)>>) -> Glyph {
        Glyph {
            name: name.to_owned(),
            advance,
            lsb: 0,
            contours,
        }
    }

    /// The 391 standard strings are the ones read-fonts resolves the standard SIDs to.
    #[test]
    fn the_standard_strings_are_appendix_a() {
        let strings: Vec<&str> = STANDARD_STRINGS.split_ascii_whitespace().collect();
        assert_eq!(strings.len(), STANDARD_COUNT);
        for (sid, name) in strings.iter().enumerate() {
            let resolved = read_fonts::ps::Sid::new(sid as u16).resolve_standard();
            assert_eq!(resolved, Ok(name.as_bytes()), "SID {sid}");
        }
    }

    /// Table 3's integer forms, at each one's ends.
    #[test]
    fn dict_integers_take_their_shortest_form() {
        let encoded = |value: i64| {
            let mut out = Vec::new();
            push_dict_int(&mut out, value);
            out
        };
        assert_eq!(encoded(0), [0x8B]);
        assert_eq!(encoded(107), [0xF6]);
        assert_eq!(encoded(-107), [0x20]);
        assert_eq!(encoded(108), [0xF7, 0x00]);
        assert_eq!(encoded(1131), [0xFA, 0xFF]);
        assert_eq!(encoded(-108), [0xFB, 0x00]);
        assert_eq!(encoded(-1131), [0xFE, 0xFF]);
        assert_eq!(encoded(-125), [0xFB, 0x11]);
        assert_eq!(encoded(650), [0xF9, 0x1E]);
        assert_eq!(encoded(1132), [0x1C, 0x04, 0x6C]);
        assert_eq!(encoded(-32768), [0x1C, 0x80, 0x00]);
        assert_eq!(encoded(70863), [0x1D, 0x00, 0x01, 0x14, 0xCF]);
    }

    /// Table 5's nibbles: 1/550 as fontTools writes it (`18181818E-10`), and a sign, an exponent, a zero and an odd count padded.
    #[test]
    fn reals_are_eight_significant_digits_in_nibbles() {
        let encoded = |value: f64| {
            let mut out = Vec::new();
            push_real(&mut out, value);
            out
        };
        assert_eq!(
            encoded(1.0 / 550.0),
            [0x1E, 0x18, 0x18, 0x18, 0x18, 0xC1, 0x0F]
        );
        assert_eq!(encoded(0.001), [0x1E, 0x1C, 0x3F]);
        assert_eq!(encoded(-2.5), [0x1E, 0xE2, 0x5C, 0x1F]);
        assert_eq!(encoded(1500.0), [0x1E, 0x15, 0xB2, 0xFF]);
        assert_eq!(encoded(0.0), [0x1E, 0x0F]);
    }

    #[test]
    fn charstring_numbers_take_their_shortest_form() {
        let encoded = |value: i64| {
            let mut out = Vec::new();
            push_number(&mut out, value).unwrap();
            out
        };
        assert_eq!(encoded(350), [0xF7, 0xF2]);
        assert_eq!(encoded(-200), [0xFB, 0x5C]);
        assert_eq!(encoded(-50), [0x59]);
        assert_eq!(encoded(-1132), [0x1C, 0xFB, 0x94]);
        assert!(push_number(&mut Vec::new(), 32768).is_err());
    }

    /// The `.notdef` box, an empty `space`, and a glyph of two contours, each as fontTools' pen writes it: `[350, 50, 'hmoveto', 200, 250, -200, 'hlineto', 'endchar']`, `[350, 'endchar']`, and a move from the first contour's last point.
    #[test]
    fn charstrings_are_moves_and_alternating_line_runs() {
        let notdef = glyph(
            ".notdef",
            350,
            vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]],
        );
        assert_eq!(
            charstring(&notdef).unwrap(),
            [
                0xF7, 0xF2, 0xBD, 22, 0xF7, 0x5C, 0xF7, 0x8E, 0xFB, 0x5C, 6, 14
            ]
        );
        assert_eq!(
            charstring(&glyph("space", 350, vec![])).unwrap(),
            [0xF7, 0xF2, 14]
        );
        let two = glyph(
            "x",
            0,
            vec![
                vec![(-50, 350), (0, 350), (0, 400), (-50, 400)],
                vec![(0, 400), (50, 400), (50, 450), (0, 450)],
            ],
        );
        // 0 width, -50 350 rmoveto, 50 50 -50 hlineto, 50 hmoveto, 50 50 -50 hlineto: uni0301 in the live font.
        assert_eq!(
            charstring(&two).unwrap(),
            [
                0x8B, 0x59, 0xF7, 0xF2, 21, 0xBD, 0xBD, 0x59, 6, 0xBD, 22, 0xBD, 0xBD, 0x59, 6, 14
            ]
        );
        let vertical = glyph("v", 100, vec![vec![(0, 0), (0, -50), (50, -50), (50, 0)]]);
        assert_eq!(
            charstring(&vertical).unwrap(),
            [0xEF, 0x8B, 22, 0x59, 0xBD, 0xBD, 7, 14]
        );
    }

    /// A run past [`RUN_OPERANDS`] is split from its end, as fontTools splits it: the first operator takes the remainder, and the second, of the orientation of its first edge, the last 47 edges.
    #[test]
    fn a_long_run_splits_one_short_of_the_stack_limit() {
        let mut points = vec![(0, 0)];
        for step in 1..=60i64 {
            let (x, y) = points[points.len() - 1];
            points.push(if step % 2 == 1 {
                (x + 10, y)
            } else {
                (x, y + 10)
            });
        }
        let program = charstring(&glyph("stairs", 10, vec![points])).unwrap();
        // The width and the move, 13 edges in an hlineto, the last 47 in a vlineto (the 14th edge is vertical), and endchar.
        let operators: Vec<u8> = program
            .iter()
            .copied()
            .filter(|byte| [6u8, 7, 14, 22].contains(byte))
            .collect();
        assert_eq!(operators, [22, 6, 7, 14]);
        assert_eq!(program.len(), 3 + 13 + 1 + 47 + 1 + 1);
        assert_eq!(program[3 + 13], 6);
        // 47 edges fill one operator, and 48 split 1 and 47.
        for (edges, sizes) in [
            (47usize, vec![47usize]),
            (48, vec![1, 47]),
            (95, vec![1, 47, 47]),
        ] {
            let mut points = vec![(0, 0)];
            for step in 1..=edges as i64 {
                let (x, y) = points[points.len() - 1];
                points.push(if step % 2 == 1 {
                    (x + 10, y)
                } else {
                    (x, y + 10)
                });
            }
            let program = charstring(&glyph("run", 10, vec![points])).unwrap();
            let mut found = Vec::new();
            let mut operands = 0;
            for byte in &program[3..] {
                match byte {
                    6 | 7 => {
                        found.push(operands);
                        operands = 0;
                    }
                    14 => {}
                    _ => operands += 1,
                }
            }
            assert_eq!(found, sizes, "{edges} edges");
        }
        assert!(charstring(&glyph("bad", 0, vec![vec![(0, 0), (10, 10)]])).is_err());
        assert!(charstring(&glyph("bad", 0, vec![vec![(0, 0), (0, 0)]])).is_err());
    }

    #[test]
    fn indexes_carry_counts_offset_sizes_and_one_based_offsets() {
        assert_eq!(index(&[]).unwrap(), [0, 0]);
        assert_eq!(
            index(&[b"ab", b"c"]).unwrap(),
            [0, 2, 1, 1, 3, 4, b'a', b'b', b'c']
        );
        let big = vec![7u8; 300];
        let encoded = index(&[&big]).unwrap();
        assert_eq!(&encoded[..7], [0, 1, 2, 0, 1, 1, 45]);
        assert_eq!(encoded.len(), 7 + 300);
    }

    /// Format 0 lists every SID; a run of consecutive SIDs makes format 1 or 2 smaller, and a run past 256 glyphs takes two format-1 ranges or one format-2 range.
    #[test]
    fn the_charset_takes_its_smallest_format() {
        assert_eq!(charset(&[1, 5]), [0, 0, 1, 0, 5]);
        assert_eq!(charset(&[391, 392, 393, 394]), [1, 1, 0x87, 3]);
        let long: Vec<u16> = (391..391 + 600).collect();
        assert_eq!(charset(&long), [2, 1, 0x87, 0x02, 0x57]);
        assert_eq!(
            charset(&[391, 392, 393, 500, 501]),
            [1, 1, 0x87, 2, 1, 0xF4, 1]
        );
    }

    /// A whole table, laid out byte by byte: the header, the Name, Top DICT, String and Global Subr INDEXes, a format-0 charset, the CharStrings INDEX, and the empty Private DICT at the end.
    #[test]
    fn a_table_is_laid_out_in_one_pass() {
        let glyphs = vec![
            glyph(
                ".notdef",
                350,
                vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]],
            ),
            glyph("space", 100, vec![]),
        ];
        let table = write(&CffFont {
            postscript_name: "F-R",
            full_name: "Fa R",
            family_name: "Fa",
            units_per_em: 1000,
            glyphs: &glyphs,
        })
        .unwrap();
        let top: Vec<u8> = [
            &[0xF8, 0x1B, 2][..],                     // FullName, SID 391
            &[0xF8, 0x1C, 3],                         // FamilyName, SID 392
            &[0xBD, 0x8B, 0xF7, 0x8E, 0xF7, 0x8E, 5], // FontBBox 50 0 250 250
            &[0x1D, 0, 0, 0, 63, 15],                 // charset at 63
            &[0x8B, 0x1D, 0, 0, 0, 86, 18],           // Private: size 0 at the end, 86
            &[0x1D, 0, 0, 0, 66, 17],                 // CharStrings at 66
        ]
        .concat();
        assert_eq!(top.len(), 32);
        let mut expected = vec![1, 0, 4, 1];
        expected.extend([0, 1, 1, 1, 4, b'F', b'-', b'R']);
        expected.extend([0, 1, 1, 1, 33]);
        expected.extend(&top);
        expected.extend([0, 2, 1, 1, 5, 7, b'F', b'a', b' ', b'R', b'F', b'a']);
        expected.extend([0, 0]);
        assert_eq!(expected.len(), 63);
        // `space` is standard string 1.
        expected.extend([0, 0, 1]);
        expected.extend([0, 2, 1, 1, 13, 15]);
        expected.extend([
            0xF7, 0xF2, 0xBD, 22, 0xF7, 0x5C, 0xF7, 0x8E, 0xFB, 0x5C, 6, 14,
        ]);
        expected.extend([0xEF, 14]);
        assert_eq!(table, expected);
        let scaled = write(&CffFont {
            postscript_name: "F-R",
            full_name: "Fa R",
            family_name: "Fa",
            units_per_em: 550,
            glyphs: &glyphs,
        })
        .unwrap();
        let matrix = [0x1E, 0x18, 0x18, 0x18, 0x18, 0xC1, 0x0F, 0x8B, 0x8B];
        assert!(scaled.windows(matrix.len()).any(|window| window == matrix));
        assert!(scaled.windows(2).any(|window| window == [12, 7]));
    }

    #[test]
    fn what_the_format_cannot_hold_is_refused() {
        let notdef = glyph(".notdef", 0, vec![]);
        let font = |name: &'static str, glyphs: &[Glyph]| {
            write(&CffFont {
                postscript_name: name,
                full_name: "F",
                family_name: "F",
                units_per_em: 1000,
                glyphs,
            })
        };
        assert!(font("A B", std::slice::from_ref(&notdef)).is_err());
        assert!(font("A(B)", std::slice::from_ref(&notdef)).is_err());
        assert!(font("AB", &[glyph("a", 0, vec![])]).is_err());
        assert!(font("AB", &[notdef.clone(), glyph("é", 0, vec![])]).is_err());
        assert!(
            font(
                "AB",
                &[notdef.clone(), glyph("a", 0, vec![]), glyph("a", 0, vec![])]
            )
            .is_err()
        );
        assert!(font("AB", &[notdef]).is_ok());
    }

    /// read-fonts, a reader that shares nothing with this writer, reads each charset format back to the glyph names and each charstring to its width and contours: standard names scattered over the SIDs take format 0, a few runs of custom names format 1, and one run of more than 256 custom names format 2.
    #[test]
    fn read_fonts_reads_every_charset_format_and_charstring_back() {
        use read_fonts::model::Error;
        use read_fonts::ps::cff::CffFontRef;
        use read_fonts::ps::charstring::{
            CharstringContext, CharstringKind, CommandSink, evaluate,
        };
        use read_fonts::types::Fixed;

        struct Bare;
        impl CharstringContext for Bare {
            fn kind(&self) -> CharstringKind {
                CharstringKind::Type2
            }
            fn seac_components(&self, _: i32, _: i32) -> Result<[&[u8]; 2], Error> {
                Err(Error::InvalidOperation)
            }
            fn global_subr(&self, _: i32) -> Result<&[u8], Error> {
                Err(Error::MissingResource)
            }
            fn subr(&self, _: i32) -> Result<&[u8], Error> {
                Err(Error::MissingResource)
            }
        }
        #[derive(Default)]
        struct Points(Vec<Vec<(i32, i32)>>);
        impl CommandSink for Points {
            fn move_to(&mut self, x: Fixed, y: Fixed) {
                self.0.push(vec![(x.to_i32(), y.to_i32())]);
            }
            fn line_to(&mut self, x: Fixed, y: Fixed) {
                self.0.last_mut().unwrap().push((x.to_i32(), y.to_i32()));
            }
            fn curve_to(&mut self, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed, _: Fixed) {
                panic!("no curve");
            }
            fn close(&mut self) {}
        }

        let square = vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]];
        let scattered: Vec<Glyph> = [".notdef", "space", "A", "zero"]
            .iter()
            .map(|name| glyph(name, 300, square.clone()))
            .collect();
        let runs: Vec<Glyph> = [".notdef", "qsPea", "qsTea", "space", "qsOy", "qsDay"]
            .iter()
            .map(|name| glyph(name, 300, square.clone()))
            .collect();
        let long: Vec<Glyph> = std::iter::once(glyph(".notdef", 300, square.clone()))
            .chain((0..300).map(|n| glyph(&format!("g{n}"), 100 + n, vec![])))
            .collect();
        // The widths as Type 2 charstrings write them, by the specification's encodings of an integer: 100 in one byte, and the ends of the two-byte and the first three-byte forms.
        let widths: [(u16, &[u8]); 8] = [
            (100, &[0xEF]),
            (107, &[0xF6]),
            (108, &[0xF7, 0x00]),
            (300, &[0xF7, 0xC0]),
            (363, &[0xF7, 0xFF]),
            (364, &[0xF8, 0x00]),
            (398, &[0xF8, 0x22]),
            (399, &[0xF8, 0x23]),
        ];
        let mut written = std::collections::BTreeSet::new();
        for (glyphs, format) in [(scattered, 0u8), (runs, 1), (long, 2)] {
            let table = write(&CffFont {
                postscript_name: "F-R",
                full_name: "F R",
                family_name: "F",
                units_per_em: 550,
                glyphs: &glyphs,
            })
            .unwrap();
            let font = CffFontRef::new_cff(&table, 0, None).unwrap();
            let charset = font.charset().unwrap();
            let names: Vec<String> = charset
                .iter()
                .map(|(_, sid)| String::from_utf8(font.string(sid).unwrap().to_vec()).unwrap())
                .collect();
            let expected: Vec<&str> = glyphs.iter().map(|glyph| glyph.name.as_str()).collect();
            assert_eq!(names, expected, "format {format}");
            let at = charset_offset(&table);
            assert_eq!(table[at], format);
            for (gid, glyph) in glyphs.iter().enumerate() {
                let mut points = Points::default();
                let charstring = font.charstrings().get(gid).unwrap();
                evaluate(&Bare, None, charstring, &mut points).unwrap();
                let drawn: Vec<Vec<(i64, i64)>> = points
                    .0
                    .iter()
                    .map(|contour| {
                        contour
                            .iter()
                            .map(|&(x, y)| (i64::from(x), i64::from(y)))
                            .collect()
                    })
                    .collect();
                assert_eq!(drawn, glyph.contours, "{}", glyph.name);
                // The width is the first operand of the first operator, as nominalWidthX 0 leaves it.
                if let Some((advance, bytes)) =
                    widths.iter().find(|(advance, _)| *advance == glyph.advance)
                {
                    assert!(charstring.starts_with(bytes), "{}", glyph.name);
                    written.insert(*advance);
                }
            }
        }
        assert_eq!(written.len(), widths.len());
    }

    /// The charset's offset, read from the Top DICT's `charset` operand, the five-byte integer before operator 15.
    fn charset_offset(table: &[u8]) -> usize {
        let at = table
            .windows(6)
            .position(|window| window[0] == 29 && window[5] == 15)
            .unwrap();
        u32::from_be_bytes(table[at + 1..at + 5].try_into().unwrap()) as usize
    }
}
