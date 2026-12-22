//! The font half of the sweep facts ([`crate::sweep_facts`]), what fontTools reads of the font (the engine suite's `Shaper` in `engine/test_shaper.py`, which holds this module to it over every checked-in font): the glyph order (the `CFF ` table's charset), each glyph's `hmtx` advance, and an outline class that two glyphs share exactly when the pen calls fontTools records as it draws them are equal. The class ids count from 0 in glyph order, a glyph whose drawing no earlier glyph drew taking the next one, so glyphs that draw nothing share one class.
//!
//! Every font this reads is one the build crate's compile wrote ([`crate::cff_write`], [`crate::font_tables`]), and it reads that writer's frame and charstrings and refuses, one line naming what is wrong (and the glyph, for a charstring), whatever of them it finds otherwise. It is the facts' own reader: read-fonts reads the table directory, the `CFF ` table's header and INDEXes, the String INDEX a glyph's name is looked up in and the CharStrings INDEX, and this module reads the Top DICT, the charset, the charstrings and the metrics itself. Read-back's reader ([`crate::cff`]) holds the same fonts to the same frame, and the two share no code, so read-back stays independent of every other reader of the font.
//!
//! **The frame**, which is all of the font it checks:
//!
//! - the font has a `CFF ` table and no `CFF2` table, and the `CFF ` table is of major version 1, with one name in its Name INDEX, one DICT in its Top DICT INDEX and an empty Global Subr INDEX;
//! - the Top DICT holds only the operators the compile writes, `FullName`, `FamilyName`, `FontBBox`, `FontMatrix`, `charset`, `Private` and `CharStrings`, each at most once with its own count of operands (an offset an integer), and names a charset, a CharStrings INDEX and a Private DICT; any other operator (`ROS`, `FDArray`, `vstore`, `CharstringType` and the rest) is refused;
//! - the Private DICT is empty and lies at the table's end, as the compile writes it, so the font has no local subroutines and takes the default widths;
//! - the charset is the table's own, not a predefined one, of format 0, 1 or 2, and names exactly one glyph a charstring: a run of format 1 or 2 that would name more glyphs than the CharStrings INDEX holds is refused, where fontTools stops reading; each glyph's string exists and is a name of printable ASCII that no earlier glyph has;
//! - `maxp` is of version 0.5, a CFF font's, and counts the CharStrings INDEX's glyphs; `hhea` exists and counts between one and that many long metrics; `hmtx` holds at least their metrics, each glyph past the long metrics taking the last one's advance, and a longer `hmtx`'s tail is not read, as fontTools reads it.
//!
//! Nothing else is read, so nothing else is checked: the bytes of the `CFF ` table no offset the frame follows reaches (a string no glyph names, the DICT values of `FullName`, `FontBBox` and `FontMatrix`) and every other table of the font.
//!
//! **The charstrings.** The writer's six operators, `rmoveto`, `hmoveto`, `vmoveto`, `hlineto`, `vlineto` and `endchar`, and its integer operands in the one-byte, two-byte and three-byte (operator 28) forms. The first operator carries the glyph's width as its first operand, as the writer writes it (so `rmoveto` takes three operands there, `hmoveto` and `vmoveto` two and `endchar` one), and the width draws nothing. A move closes the open contour and starts the next at the current point moved by its operands; `hlineto` and `vlineto` draw one line an operand, alternating horizontal and vertical from their own direction; `endchar` closes the open contour and ends the charstring. A drawing is the pen calls fontTools records for that: `moveTo`, `lineTo`, `closePath`. Points are the running sums of the operands: an operand is a 16-bit integer and a charstring is shorter than 2^32 bytes, so no sum leaves an `i64`.
//!
//! **What it refuses in a charstring**: any other operator, among them the curves, `rlineto`, the hints and hint masks, the subroutine calls and `return`, every operator escaped by 12 and the reserved ones; a 16.16 fixed-point operand (255); an `endchar` with operands past the width (an accented character); a first operator without the width, a move or `endchar` with any other count of operands, a line before the first move and a line operator of no operand; more than the 48 operands the Type 2 stack holds; an operand cut short; anything after `endchar`; and a charstring that ends without it. One pass over each charstring, holding at most 48 operands and the drawing it records, reads the font in memory proportional to its size.

use ams_kernel::hash::{HashMap, HashSet};
use read_fonts::ps::Sid;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::tables::cff::Cff as CffTable;
use read_fonts::types::Tag;
use read_fonts::{FontData, FontRead, FontRef};

/// The most operands the Type 2 argument stack holds.
pub const STACK_LIMIT: usize = 48;

/// A point in font units.
pub type Point = (i64, i64);

/// One pen call of a drawing, as fontTools' `RecordingPen` records it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PenOp {
    MoveTo(Point),
    LineTo(Point),
    ClosePath,
}

/// The font half of the facts, by glyph id.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FontHalf {
    pub glyphs: Vec<String>,
    pub advances: Vec<u16>,
    pub outlines: Vec<u32>,
}

/// The `CFF ` table as this reads it: the glyph order and each glyph's drawing.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Outlines {
    pub glyphs: Vec<String>,
    pub drawings: Vec<Vec<PenOp>>,
}

/// Reads the font half of a font's bytes, as the module docs say.
pub fn read(data: &[u8]) -> Result<FontHalf, String> {
    let font =
        FontRef::new(data).map_err(|error| format!("it is not an OpenType font: {error}"))?;
    if font.table_data(Tag::new(b"CFF2")).is_some() {
        return Err("it holds a CFF2 table, which the font compile does not write".to_owned());
    }
    let cff = font
        .table_data(Tag::new(b"CFF "))
        .ok_or("it has no CFF table, which every font the compile writes holds")?;
    let outlines = read_cff(cff.as_bytes())?;
    let advances = advances(&font, outlines.glyphs.len())?;
    let outlines_classes = classes(&outlines.drawings);
    Ok(FontHalf {
        glyphs: outlines.glyphs,
        advances,
        outlines: outlines_classes,
    })
}

/// Each drawing's class: the drawings of one class are equal, and the classes count from 0 in the order each is first drawn.
pub fn classes(drawings: &[Vec<PenOp>]) -> Vec<u32> {
    let mut seen: HashMap<&[PenOp], u32> = HashMap::default();
    drawings
        .iter()
        .map(|drawing| {
            let next = u32::try_from(seen.len()).expect("fewer classes than 2^32");
            *seen.entry(drawing.as_slice()).or_insert(next)
        })
        .collect()
}

/// Reads a `CFF ` table's frame, glyph order and drawings, as the module docs say.
pub fn read_cff(data: &[u8]) -> Result<Outlines, String> {
    let major = *data.first().ok_or("its CFF table is empty")?;
    if major != 1 {
        return Err(format!(
            "its CFF table is of major version {major}, where the font compile writes CFF 1"
        ));
    }
    let table = CffTable::read(FontData::new(data))
        .map_err(|error| format!("its CFF table does not read: {error}"))?;
    for (index, what) in [(table.names(), "names"), (table.top_dicts(), "top DICTs")] {
        if index.count() != 1 {
            return Err(format!(
                "its CFF table holds {} {what}, where the font compile writes one",
                index.count()
            ));
        }
    }
    let top = top_dict(
        table
            .top_dicts()
            .get(0)
            .ok_or("its CFF top DICT lies past the table")?,
    )?;
    let (size, offset) = top.private;
    if size != 0 {
        return Err(
            "its CFF Private DICT is not empty, where the font compile writes it empty".to_owned(),
        );
    }
    if offset != data.len() {
        return Err(format!(
            "its CFF Private DICT lies at {offset}, where the font compile writes it at the table's end, {}",
            data.len()
        ));
    }
    if top.charset <= 2 {
        return Err(
            "its CFF table names its glyphs by a predefined charset, which the font compile does not write"
                .to_owned(),
        );
    }
    let font = CffFontRef::new_cff(data, 0, None)
        .map_err(|error| format!("its CFF table does not read: {error}"))?;
    if font.global_subrs().count() != 0 {
        return Err(
            "its CFF Global Subr INDEX is not empty, where the font compile writes it empty"
                .to_owned(),
        );
    }
    let count = usize::try_from(font.num_glyphs()).expect("u32 fits usize");
    let glyphs = glyph_order(&font, &charset_sids(data, top.charset, count)?)?;
    let mut drawings = Vec::with_capacity(glyphs.len());
    for (gid, name) in glyphs.iter().enumerate() {
        let charstring = font
            .charstrings()
            .get(gid)
            .ok_or_else(|| format!("the charstring of {name} lies past its INDEX"))?;
        drawings
            .push(draw(charstring).map_err(|error| format!("the charstring of {name} {error}"))?);
    }
    Ok(Outlines { glyphs, drawings })
}

/// What the Top DICT gives the reader beside the CharStrings INDEX, which read-fonts finds through it: the charset's offset and the Private DICT's size and offset.
#[derive(Debug, PartialEq, Eq)]
struct TopDict {
    charset: usize,
    private: (usize, usize),
}

/// One DICT operand: an integer, or a real number, whose value the reader never needs.
#[derive(Clone, Copy, Debug)]
enum DictOperand {
    Int(i64),
    Real,
}

/// Reads the Top DICT the compile writes, as the module docs say: each of its operators once, with its own count of operands, and nothing else.
fn top_dict(data: &[u8]) -> Result<TopDict, String> {
    let cut = || "its CFF top DICT holds an operand cut short".to_owned();
    let byte = |at: usize| data.get(at).copied().map(i64::from).ok_or_else(cut);
    let mut operands: Vec<DictOperand> = Vec::new();
    let mut seen: Vec<(u8, u8)> = Vec::new();
    let (mut charset, mut charstrings, mut private) = (None, None, None);
    let mut at = 0;
    while at < data.len() {
        let b0 = data[at];
        at += 1;
        let value = match b0 {
            32..=246 => Some(i64::from(b0) - 139),
            247..=250 => {
                at += 1;
                Some((i64::from(b0) - 247) * 256 + byte(at - 1)? + 108)
            }
            251..=254 => {
                at += 1;
                Some(-(i64::from(b0) - 251) * 256 - byte(at - 1)? - 108)
            }
            28 => {
                let bytes = data.get(at..at + 2).ok_or_else(cut)?;
                at += 2;
                Some(i64::from(i16::from_be_bytes([bytes[0], bytes[1]])))
            }
            29 => {
                let bytes = data.get(at..at + 4).ok_or_else(cut)?;
                at += 4;
                Some(i64::from(i32::from_be_bytes([
                    bytes[0], bytes[1], bytes[2], bytes[3],
                ])))
            }
            30 => {
                // A real number's nibbles, two a byte, end at the first nibble 0xf.
                loop {
                    let packed = byte(at)?;
                    at += 1;
                    if packed >> 4 == 0xF || packed & 0xF == 0xF {
                        break;
                    }
                }
                operands.push(DictOperand::Real);
                continue;
            }
            _ => None,
        };
        if let Some(value) = value {
            operands.push(DictOperand::Int(value));
            continue;
        }
        let code = if b0 == 12 {
            at += 1;
            (12, u8::try_from(byte(at - 1)?).expect("a byte"))
        } else {
            (b0, 0)
        };
        let shown = if b0 == 12 {
            format!("12 {}", code.1)
        } else {
            b0.to_string()
        };
        let (name, wanted) = match code {
            (2, _) => ("FullName", 1),
            (3, _) => ("FamilyName", 1),
            (5, _) => ("FontBBox", 4),
            (12, 7) => ("FontMatrix", 6),
            (15, _) => ("charset", 1),
            (17, _) => ("CharStrings", 1),
            (18, _) => ("Private", 2),
            _ => {
                return Err(format!(
                    "its CFF top DICT holds the operator {shown}, which the font compile does not write"
                ));
            }
        };
        if seen.contains(&code) {
            return Err(format!("its CFF top DICT gives {name} twice"));
        }
        seen.push(code);
        let given = std::mem::take(&mut operands);
        if given.len() != wanted {
            return Err(format!(
                "its CFF top DICT gives {name} {} operands, where the font compile writes {wanted}",
                given.len()
            ));
        }
        let offset = |operand: DictOperand| match operand {
            DictOperand::Int(value) => usize::try_from(value)
                .map_err(|_| format!("its CFF top DICT gives {name} the offset {value}")),
            DictOperand::Real => Err(format!(
                "its CFF top DICT gives {name} a real number, where the font compile writes an integer"
            )),
        };
        match code.0 {
            15 => charset = Some(offset(given[0])?),
            17 => charstrings = Some(offset(given[0])?),
            18 => private = Some((offset(given[0])?, offset(given[1])?)),
            _ => {}
        }
    }
    if !operands.is_empty() {
        return Err("its CFF top DICT ends with operands no operator takes".to_owned());
    }
    let named = |found: Option<usize>, name: &str| {
        found.ok_or_else(|| {
            format!("its CFF top DICT names no {name}, which the font compile writes")
        })
    };
    named(charstrings, "CharStrings INDEX")?;
    Ok(TopDict {
        charset: named(charset, "charset")?,
        private: private
            .ok_or("its CFF top DICT names no Private DICT, which the font compile writes")?,
    })
}

/// The charset's string ids, one a glyph, `.notdef`'s first: format 0 lists them, formats 1 and 2 give runs of consecutive ones. A charset whose runs name more glyphs than the CharStrings INDEX holds, of another format, or that lies past the table is refused.
fn charset_sids(data: &[u8], offset: usize, count: usize) -> Result<Vec<u16>, String> {
    if count == 0 {
        return Err(
            "its CFF CharStrings INDEX holds no glyph, where the font compile writes .notdef first"
                .to_owned(),
        );
    }
    let past = || "its CFF charset lies past the table".to_owned();
    let word = |at: usize| {
        data.get(at..at + 2)
            .map(|bytes| u16::from_be_bytes([bytes[0], bytes[1]]))
            .ok_or_else(past)
    };
    let format = *data.get(offset).ok_or_else(past)?;
    let mut sids: Vec<u16> = vec![0];
    let mut at = offset + 1;
    match format {
        0 => {
            while sids.len() < count {
                sids.push(word(at)?);
                at += 2;
            }
        }
        1 | 2 => {
            while sids.len() < count {
                let first = word(at)?;
                let left = if format == 1 {
                    u16::from(*data.get(at + 2).ok_or_else(past)?)
                } else {
                    word(at + 2)?
                };
                at += if format == 1 { 3 } else { 4 };
                let run = usize::from(left) + 1;
                if sids.len() + run > count {
                    return Err(format!(
                        "its CFF charset's runs name more glyphs than its {count} charstrings"
                    ));
                }
                for step in 0..=left {
                    sids.push(first.checked_add(step).ok_or_else(|| {
                        "its CFF charset runs past the last string id".to_owned()
                    })?);
                }
            }
        }
        _ => {
            return Err(format!(
                "its CFF charset is of format {format}, which the CFF format does not define"
            ));
        }
    }
    Ok(sids)
}

/// Each glyph's name, its string id's, refused when a glyph is named by no string, by a name that is not printable ASCII or by a name an earlier glyph has.
fn glyph_order(font: &CffFontRef<'_>, sids: &[u16]) -> Result<Vec<String>, String> {
    let mut names: Vec<String> = Vec::new();
    let mut seen: HashSet<String> = HashSet::default();
    for (gid, sid) in sids.iter().enumerate() {
        let bytes = font
            .string(Sid::new(*sid))
            .ok_or_else(|| format!("its CFF charset names no string for glyph {gid}"))?;
        if bytes.is_empty() || !bytes.iter().all(|byte| (0x21..=0x7E).contains(byte)) {
            return Err(format!(
                "its CFF charset names glyph {gid} {:?}, which is not a glyph name of printable ASCII",
                String::from_utf8_lossy(bytes)
            ));
        }
        let name: String = bytes.iter().map(|byte| char::from(*byte)).collect();
        if !seen.insert(name.clone()) {
            return Err(format!("its CFF charset names the glyph {name} twice"));
        }
        names.push(name);
    }
    Ok(names)
}

/// The big-endian 16-bit word at `offset` of the table `tag`, refused when the font has no such table or it is shorter.
fn word(font: &FontRef<'_>, tag: &[u8; 4], offset: usize) -> Result<u16, String> {
    let name: String = tag.iter().map(|byte| char::from(*byte)).collect();
    font.table_data(Tag::new(tag))
        .ok_or_else(|| format!("it has no {name} table, which the font compile writes"))?
        .read_at::<u16>(offset)
        .map_err(|_| format!("its {name} table is too short to read"))
}

/// Each glyph's advance as fontTools' `hmtx` gives it, as the module docs say.
fn advances(font: &FontRef<'_>, glyphs: usize) -> Result<Vec<u16>, String> {
    let version = font
        .table_data(Tag::new(b"maxp"))
        .ok_or("it has no maxp table, which the font compile writes")?
        .read_at::<u32>(0)
        .map_err(|_| "its maxp table is too short to read".to_owned())?;
    if version != 0x0000_5000 {
        return Err(format!(
            "its maxp is of version 0x{version:08X}, where the font compile writes 0x00005000, a CFF font's"
        ));
    }
    let count = usize::from(word(font, b"maxp", 4)?);
    if count != glyphs {
        return Err(format!(
            "its maxp counts {count} glyphs where its CFF charset names {glyphs}"
        ));
    }
    let metrics = usize::from(word(font, b"hhea", 34)?);
    if metrics == 0 || metrics > count {
        return Err(format!(
            "its hhea counts {metrics} long metrics for its {count} glyphs"
        ));
    }
    let hmtx: FontData<'_> = font
        .table_data(Tag::new(b"hmtx"))
        .ok_or("it has no hmtx table, which the font compile writes")?;
    if hmtx.len() < 4 * metrics + 2 * (count - metrics) {
        return Err(format!(
            "its hmtx is {} bytes, short of the metrics of its {count} glyphs",
            hmtx.len()
        ));
    }
    let mut found: Vec<u16> = (0..metrics)
        .map(|gid| {
            hmtx.read_at::<u16>(4 * gid)
                .expect("the length was checked")
        })
        .collect();
    let last = found[metrics - 1];
    found.resize(count, last);
    Ok(found)
}

/// The name of an operator this reader refuses, for its message.
fn refused_operator(code: u8, escaped: Option<u8>) -> String {
    let name = match (code, escaped) {
        (12, Some(second)) => return format!("the operator 12 {second}"),
        (1, _) => "hstem",
        (3, _) => "vstem",
        (5, _) => "rlineto",
        (8, _) => "rrcurveto",
        (10, _) => "callsubr",
        (11, _) => "return",
        (18, _) => "hstemhm",
        (19, _) => "hintmask",
        (20, _) => "cntrmask",
        (23, _) => "vstemhm",
        (24, _) => "rcurveline",
        (25, _) => "rlinecurve",
        (26, _) => "vvcurveto",
        (27, _) => "hhcurveto",
        (29, _) => "callgsubr",
        (30, _) => "vhcurveto",
        (31, _) => "hvcurveto",
        _ => return format!("the operator {code}"),
    };
    format!("the operator {name}")
}

/// The drawing of one charstring, as the module docs say, or what it holds that they refuse, as a phrase that follows "the charstring of <glyph>".
pub fn draw(data: &[u8]) -> Result<Vec<PenOp>, String> {
    let mut stack: Vec<i64> = Vec::new();
    let mut ops: Vec<PenOp> = Vec::new();
    let mut current: Point = (0, 0);
    let mut open = false;
    let mut first = true;
    let mut at = 0;
    while at < data.len() {
        let b0 = data[at];
        at += 1;
        let operand = match b0 {
            32..=246 => Some(i64::from(b0) - 139),
            247..=254 => {
                let b1 = i64::from(*data.get(at).ok_or("holds an operand cut short")?);
                at += 1;
                Some(if b0 <= 250 {
                    (i64::from(b0) - 247) * 256 + b1 + 108
                } else {
                    -(i64::from(b0) - 251) * 256 - b1 - 108
                })
            }
            28 => {
                let bytes = data.get(at..at + 2).ok_or("holds an operand cut short")?;
                at += 2;
                Some(i64::from(i16::from_be_bytes([bytes[0], bytes[1]])))
            }
            255 => {
                return Err(
                    "holds a fixed-point operand, which the font compile does not write".to_owned(),
                );
            }
            _ => None,
        };
        if let Some(value) = operand {
            if stack.len() == STACK_LIMIT {
                return Err(format!(
                    "holds more than the {STACK_LIMIT} operands the Type 2 stack holds"
                ));
            }
            stack.push(value);
            continue;
        }
        let (name, own) = match b0 {
            21 => ("rmoveto", 2),
            22 => ("hmoveto", 1),
            4 => ("vmoveto", 1),
            14 => ("endchar", 0),
            6 => ("hlineto", 0),
            7 => ("vlineto", 0),
            12 => {
                let second = data.get(at).copied();
                return Err(format!(
                    "holds {}, which the font compile does not write",
                    refused_operator(12, Some(second.unwrap_or_default()))
                ));
            }
            _ => {
                return Err(format!(
                    "holds {}, which the font compile does not write",
                    refused_operator(b0, None)
                ));
            }
        };
        let mut operands = std::mem::take(&mut stack);
        let line = matches!(b0, 6 | 7);
        if first {
            if line {
                return Err(format!(
                    "starts with {name}, a line before any move, where the font compile starts every glyph with a move or endchar"
                ));
            }
            if operands.len() != own + 1 {
                return Err(format!(
                    "holds a first operator, {name}, of {} operands, where the font compile writes the width and its {own}",
                    operands.len()
                ));
            }
            operands.remove(0);
            first = false;
        } else if !line && operands.len() != own {
            return Err(format!(
                "holds {name} with {} operands, where the font compile writes {own}",
                operands.len()
            ));
        }
        match b0 {
            21 | 22 | 4 => {
                if open {
                    ops.push(PenOp::ClosePath);
                }
                current = match b0 {
                    21 => (current.0 + operands[0], current.1 + operands[1]),
                    22 => (current.0 + operands[0], current.1),
                    _ => (current.0, current.1 + operands[0]),
                };
                ops.push(PenOp::MoveTo(current));
                open = true;
            }
            6 | 7 => {
                if operands.is_empty() {
                    return Err(format!(
                        "holds {name} with no operand, which the font compile does not write"
                    ));
                }
                let mut horizontal = b0 == 6;
                for operand in operands {
                    current = if horizontal {
                        (current.0 + operand, current.1)
                    } else {
                        (current.0, current.1 + operand)
                    };
                    ops.push(PenOp::LineTo(current));
                    horizontal = !horizontal;
                }
            }
            _ => {
                if open {
                    ops.push(PenOp::ClosePath);
                }
                if at < data.len() {
                    return Err("holds bytes after its endchar".to_owned());
                }
                return Ok(ops);
            }
        }
    }
    Err("ends without endchar, which the font compile writes at the end of every glyph".to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::assembly::Glyph;
    use crate::cff_write::{CffFont, charstring, write};

    use PenOp::{ClosePath, LineTo, MoveTo};

    /// A charstring in fontTools' program form: integers and operator names.
    fn program(text: &str) -> Vec<u8> {
        let mut out = Vec::new();
        for token in text.split_whitespace() {
            let code: Option<&[u8]> = match token {
                "rmoveto" => Some(&[21]),
                "hmoveto" => Some(&[22]),
                "vmoveto" => Some(&[4]),
                "hlineto" => Some(&[6]),
                "vlineto" => Some(&[7]),
                "endchar" => Some(&[14]),
                "rlineto" => Some(&[5]),
                "rrcurveto" => Some(&[8]),
                "hstem" => Some(&[1]),
                "hintmask" => Some(&[19]),
                "callsubr" => Some(&[10]),
                "callgsubr" => Some(&[29]),
                "return" => Some(&[11]),
                "flex" => Some(&[12, 35]),
                "fixed" => Some(&[255, 0, 50, 0, 0]),
                _ => None,
            };
            match (code, token.strip_prefix('x')) {
                (Some(bytes), _) => out.extend(bytes),
                (None, Some(hex)) => out.push(u8::from_str_radix(hex, 16).unwrap()),
                (None, None) => {
                    crate::cff_write::push_number(&mut out, token.parse().unwrap()).unwrap();
                }
            }
        }
        out
    }

    fn drawn(text: &str) -> Result<Vec<PenOp>, String> {
        draw(&program(text))
    }

    fn glyph(name: &str, advance: u16, contours: Vec<Vec<(i64, i64)>>) -> Glyph {
        Glyph {
            name: name.to_owned(),
            advance,
            lsb: 0,
            contours,
        }
    }

    /// The drawing a pen records for a glyph's contours: `moveTo` the first point, `lineTo` each other point, `closePath`.
    fn pen(contours: &[Vec<(i64, i64)>]) -> Vec<PenOp> {
        let mut ops = Vec::new();
        for contour in contours {
            ops.push(MoveTo(contour[0]));
            ops.extend(contour[1..].iter().map(|point| LineTo(*point)));
            ops.push(ClosePath);
        }
        ops
    }

    // Every expected drawing below is what fontTools' `T2OutlineExtractor` records into a `RecordingPen` for the same charstring.

    #[test]
    fn the_first_operator_carries_the_width_and_the_width_draws_nothing() {
        assert_eq!(
            drawn("500 10 20 rmoveto endchar").unwrap(),
            vec![MoveTo((10, 20)), ClosePath]
        );
        assert_eq!(
            drawn("500 10 hmoveto 5 hmoveto endchar").unwrap(),
            vec![MoveTo((10, 0)), ClosePath, MoveTo((15, 0)), ClosePath]
        );
        assert_eq!(
            drawn("500 -7 vmoveto endchar").unwrap(),
            vec![MoveTo((0, -7)), ClosePath]
        );
        assert_eq!(drawn("500 endchar").unwrap(), vec![]);
    }

    #[test]
    fn a_move_closes_the_open_contour_and_moves_from_the_current_point() {
        assert_eq!(
            drawn("350 50 hmoveto 200 250 -200 hlineto 30 40 rmoveto 10 hlineto endchar").unwrap(),
            vec![
                MoveTo((50, 0)),
                LineTo((250, 0)),
                LineTo((250, 250)),
                LineTo((50, 250)),
                ClosePath,
                MoveTo((80, 290)),
                LineTo((90, 290)),
                ClosePath
            ]
        );
    }

    #[test]
    fn line_runs_alternate_from_their_own_direction_and_endchar_closes() {
        assert_eq!(
            drawn("600 0 hmoveto 5 6 7 hlineto 8 9 vlineto endchar").unwrap(),
            vec![
                MoveTo((0, 0)),
                LineTo((5, 0)),
                LineTo((5, 6)),
                LineTo((12, 6)),
                LineTo((12, 14)),
                LineTo((21, 14)),
                ClosePath
            ]
        );
    }

    #[test]
    fn notdef_draws_as_any_glyph() {
        // `.notdef`'s box as the writer writes it (`cff_write`'s own test of it).
        let notdef = [
            0xF7, 0xF2, 0xBD, 22, 0xF7, 0x5C, 0xF7, 0x8E, 0xFB, 0x5C, 6, 14,
        ];
        assert_eq!(
            draw(&notdef).unwrap(),
            vec![
                MoveTo((50, 0)),
                LineTo((250, 0)),
                LineTo((250, 250)),
                LineTo((50, 250)),
                ClosePath
            ]
        );
    }

    #[test]
    fn classes_count_from_zero_in_the_order_each_drawing_is_first_seen() {
        let square = vec![MoveTo((0, 0)), LineTo((5, 0)), ClosePath];
        let other = vec![MoveTo((1, 0)), LineTo((5, 0)), ClosePath];
        assert_eq!(
            classes(&[vec![], square.clone(), other.clone(), square, vec![], other]),
            vec![0, 1, 2, 1, 0, 2]
        );
    }

    /// Every glyph the font compile writes draws its contours: the charstring `cff_write::charstring` writes for each, and the table `cff_write::write` writes around them, read back to the glyph order and each glyph's pen calls, a contour of more than the 47 operands one run holds among them.
    #[test]
    fn what_the_font_compile_writes_draws_its_contours() {
        let long: Vec<(i64, i64)> = (0..60)
            .flat_map(|step| [(step * 10, step * 10), ((step + 1) * 10, step * 10)])
            .collect();
        // A square of each side at both ends of each operand form's range, so every two-byte lead byte (247 to 254) and the three-byte form draw both signs: a side `v` is the edges `v`, `v` and `-v`.
        let mut squares = Vec::new();
        let mut x = 0;
        for side in [
            107, 108, 363, 364, 400, 619, 620, 875, 876, 1000, 1131, 1132,
        ] {
            squares.push(vec![(x, 0), (x + side, 0), (x + side, side), (x, side)]);
            x += side + 10;
        }
        let glyphs = vec![
            glyph(
                ".notdef",
                350,
                vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]],
            ),
            glyph("space", 200, vec![]),
            glyph(
                "qsPea",
                600,
                vec![
                    vec![(0, 0), (0, 300), (100, 300), (100, 0)],
                    vec![(200, 50), (300, 50), (300, 2000), (200, 2000)],
                    vec![(-40, -200), (-40, 30000), (-5, 30000), (-5, -200)],
                ],
            ),
            glyph("qsTea", 450, vec![long]),
            glyph("squares", 9000, squares),
            // A first move that is vertical alone, which the writer writes as `vmoveto`.
            glyph(
                "vertical",
                300,
                vec![vec![(0, 250), (100, 250), (100, 300), (0, 300)]],
            ),
            // Collinear edges, which the writer writes as two line operators of one direction in a row, each run starting from its own direction.
            glyph(
                "collinear",
                300,
                vec![
                    vec![(0, 0), (10, 0), (20, 0), (20, 10)],
                    vec![(50, 0), (50, 10), (50, 20), (60, 20)],
                ],
            ),
        ];
        for one in &glyphs {
            assert_eq!(
                draw(&charstring(one).unwrap()).unwrap(),
                pen(&one.contours),
                "{}",
                one.name
            );
        }
        let table = write(&CffFont {
            postscript_name: "T",
            full_name: "T",
            family_name: "T",
            units_per_em: 1000,
            glyphs: &glyphs,
        })
        .unwrap();
        let read = read_cff(&table).unwrap();
        assert_eq!(
            read.glyphs,
            [
                ".notdef",
                "space",
                "qsPea",
                "qsTea",
                "squares",
                "vertical",
                "collinear"
            ]
        );
        let expected: Vec<Vec<PenOp>> = glyphs.iter().map(|one| pen(&one.contours)).collect();
        assert_eq!(read.drawings, expected);
    }

    #[test]
    fn what_the_font_compile_does_not_write_is_refused_by_name() {
        for (text, message) in [
            (
                "500 0 0 rmoveto 5 5 rlineto endchar",
                "holds the operator rlineto, which the font compile does not write",
            ),
            (
                "500 0 0 rmoveto 1 2 3 4 5 6 rrcurveto endchar",
                "holds the operator rrcurveto, which the font compile does not write",
            ),
            (
                "500 0 10 hstem endchar",
                "holds the operator hstem, which the font compile does not write",
            ),
            (
                "500 hintmask x00 endchar",
                "holds the operator hintmask, which the font compile does not write",
            ),
            (
                "500 -107 callsubr endchar",
                "holds the operator callsubr, which the font compile does not write",
            ),
            (
                "500 -107 callgsubr endchar",
                "holds the operator callgsubr, which the font compile does not write",
            ),
            (
                "500 return",
                "holds the operator return, which the font compile does not write",
            ),
            (
                "500 0 0 rmoveto 1 1 1 1 1 1 1 1 1 1 1 1 50 flex endchar",
                "holds the operator 12 35, which the font compile does not write",
            ),
            (
                "500 x02",
                "holds the operator 2, which the font compile does not write",
            ),
            (
                "500 0 0 rmoveto fixed 0 hlineto endchar",
                "holds a fixed-point operand, which the font compile does not write",
            ),
            (
                "500 0 0 65 66 endchar",
                "holds a first operator, endchar, of 5 operands, where the font compile writes the width and its 0",
            ),
            (
                "500 10 hmoveto 0 0 65 66 endchar",
                "holds endchar with 4 operands, where the font compile writes 0",
            ),
            (
                "10 20 rmoveto endchar",
                "holds a first operator, rmoveto, of 2 operands, where the font compile writes the width and its 2",
            ),
            (
                "500 10 hmoveto 5 6 hmoveto endchar",
                "holds hmoveto with 2 operands, where the font compile writes 1",
            ),
            (
                "500 hlineto endchar",
                "starts with hlineto, a line before any move, where the font compile starts every glyph with a move or endchar",
            ),
            (
                "500 10 hmoveto vlineto endchar",
                "holds vlineto with no operand, which the font compile does not write",
            ),
            ("500 endchar 1", "holds bytes after its endchar"),
            (
                "500 10 hmoveto 5 hlineto",
                "ends without endchar, which the font compile writes at the end of every glyph",
            ),
            ("500 x1c x01", "holds an operand cut short"),
            ("500 xf7", "holds an operand cut short"),
        ] {
            assert_eq!(drawn(text).unwrap_err(), message, "{text}");
        }
        assert_eq!(
            drawn(&["0"; 49].join(" ")).unwrap_err(),
            "holds more than the 48 operands the Type 2 stack holds"
        );
    }

    /// An INDEX of `items`, with two-byte offsets.
    fn index(items: &[Vec<u8>]) -> Vec<u8> {
        let mut out = u16::try_from(items.len()).unwrap().to_be_bytes().to_vec();
        if items.is_empty() {
            return out;
        }
        out.push(2);
        let mut offset = 1u16;
        out.extend(offset.to_be_bytes());
        for item in items {
            offset += u16::try_from(item.len()).unwrap();
            out.extend(offset.to_be_bytes());
        }
        for item in items {
            out.extend(item);
        }
        out
    }

    /// A DICT integer operand in its five-byte form.
    fn int(value: usize) -> Vec<u8> {
        let mut out = vec![29];
        out.extend(i32::try_from(value).unwrap().to_be_bytes());
        out
    }

    /// A CFF table of the fonts `names` name, its string INDEX `strings`, its Global Subr INDEX `globals`, the top DICT's operators after the charset's, CharStrings' and Private's `extra`, whose glyphs after `.notdef` the charset names by `sids` and draw `charstrings`; `locals`, when not empty, is a Local Subr INDEX the Private DICT names.
    fn table_of(
        names: &[Vec<u8>],
        strings: &[Vec<u8>],
        globals: &[Vec<u8>],
        locals: &[Vec<u8>],
        extra: &[u8],
        sids: &[u16],
        charstrings: &[Vec<u8>],
    ) -> Vec<u8> {
        let (names, strings, globals) = (index(names), index(strings), index(globals));
        let mut charset = vec![0];
        for sid in sids {
            charset.extend(sid.to_be_bytes());
        }
        let charstring_index = index(charstrings);
        let local_index = index(locals);
        // The Private DICT names the local subroutines just past itself, an offset of its own size (6 bytes).
        let private = if locals.is_empty() {
            Vec::new()
        } else {
            let mut private = int(6);
            private.push(19);
            private
        };
        let top_len = 4 * 5 + 3 + extra.len();
        let top_index_len = 2 + 1 + 2 * 2 + top_len;
        let charset_at = 4 + names.len() + top_index_len + strings.len() + globals.len();
        let charstrings_at = charset_at + charset.len();
        let private_at = charstrings_at + charstring_index.len();
        let mut top = int(charset_at);
        top.push(15);
        top.extend(int(charstrings_at));
        top.push(17);
        top.extend(int(private.len()));
        top.extend(int(private_at));
        top.push(18);
        top.extend(extra);
        let mut out = vec![1, 0, 4, 2];
        for part in [
            names,
            index(&[top]),
            strings,
            globals,
            charset,
            charstring_index,
            private,
        ] {
            out.extend(part);
        }
        if !locals.is_empty() {
            out.extend(local_index);
        }
        out
    }

    fn table(sids: &[u16], charstrings: &[Vec<u8>]) -> Vec<u8> {
        table_of(&[b"T".to_vec()], &[], &[], &[], &[], sids, charstrings)
    }

    /// The frame the compile writes reads; a Name INDEX of two names, a global or local subroutine, a predefined charset, a CID-keyed or variable font's operator, a charstring type other than 2, a glyph named by no string, by a name of no printable ASCII or by a name given twice, and a CFF2 table are refused.
    #[test]
    fn the_frame_is_the_one_the_compile_writes() {
        let charstrings = vec![
            program("500 endchar"),
            program("600 10 hmoveto 5 hlineto endchar"),
        ];
        assert_eq!(
            read_cff(&table(&[1], &charstrings)).unwrap().glyphs,
            [".notdef", "space"]
        );
        let refusal = |data: Vec<u8>| read_cff(&data).unwrap_err();
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec(), b"U".to_vec()],
                &[],
                &[],
                &[],
                &[],
                &[1],
                &charstrings
            )),
            "its CFF table holds 2 names, where the font compile writes one"
        );
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec()],
                &[],
                &[program("return")],
                &[],
                &[],
                &[1],
                &charstrings
            )),
            "its CFF Global Subr INDEX is not empty, where the font compile writes it empty"
        );
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec()],
                &[],
                &[],
                &[program("return")],
                &[],
                &[1],
                &charstrings
            )),
            "its CFF Private DICT is not empty, where the font compile writes it empty"
        );
        // `ROS` (12 30) with three operands, and `CharstringType` (12 6) of 1.
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec()],
                &[],
                &[],
                &[],
                &[140, 140, 139, 12, 30],
                &[1],
                &charstrings
            )),
            "its CFF top DICT holds the operator 12 30, which the font compile does not write"
        );
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec()],
                &[],
                &[],
                &[],
                &[140, 12, 6],
                &[1],
                &charstrings
            )),
            "its CFF top DICT holds the operator 12 6, which the font compile does not write"
        );
        assert_eq!(
            refusal(table(&[392], &charstrings)),
            "its CFF charset names no string for glyph 1"
        );
        assert_eq!(
            refusal(table_of(
                &[b"T".to_vec()],
                &[b"qs\xc9".to_vec()],
                &[],
                &[],
                &[],
                &[391],
                &charstrings
            )),
            "its CFF charset names glyph 1 \"qs\u{fffd}\", which is not a glyph name of printable ASCII"
        );
        let three = vec![
            charstrings[0].clone(),
            charstrings[1].clone(),
            charstrings[1].clone(),
        ];
        assert_eq!(
            refusal(table(&[1, 1], &three)),
            "its CFF charset names the glyph space twice"
        );
        // The top DICT's first operand, the charset's offset, set to 0, the ISOAdobe charset.
        let mut predefined = table(&[1], &charstrings);
        let top = 4 + 2 + 1 + 2 * 2 + 1 + 2 + 1 + 2 * 2 + 1;
        predefined[top..top + 4].copy_from_slice(&[0, 0, 0, 0]);
        assert_eq!(
            refusal(predefined),
            "its CFF table names its glyphs by a predefined charset, which the font compile does not write"
        );
        let mut cff2 = table(&[1], &charstrings);
        cff2[0] = 2;
        assert_eq!(
            refusal(cff2),
            "its CFF table is of major version 2, where the font compile writes CFF 1"
        );
        let bad = table(
            &[1],
            &[program("500 endchar"), program("600 5 5 rlineto endchar")],
        );
        assert_eq!(
            refusal(bad),
            "the charstring of space holds the operator rlineto, which the font compile does not write"
        );
    }

    /// A five-byte DICT integer.
    fn dict_int(value: i32) -> Vec<u8> {
        let mut out = vec![29];
        out.extend(value.to_be_bytes());
        out
    }

    fn dict(parts: &[&[u8]]) -> Vec<u8> {
        parts.concat()
    }

    /// The Top DICT the compile writes reads; an operator it does not write, an operator given twice or with another count of operands, a real number for an offset, operands no operator takes, and a DICT that names no charset, CharStrings INDEX or Private DICT are refused.
    #[test]
    fn the_top_dict_is_the_one_the_compile_writes() {
        let (charset, charstrings, private) = (dict_int(40), dict_int(60), dict_int(90));
        let zero = dict_int(0);
        // `FontMatrix` (12 7), its six operands real numbers (`30`, nibbles ending in 0xf).
        let matrix: Vec<u8> = [[30u8, 0x1f]; 6].concat();
        let written = dict(&[
            &matrix,
            &[12, 7],
            &charset,
            &[15],
            &zero,
            &private,
            &[18],
            &charstrings,
            &[17],
        ]);
        assert_eq!(
            top_dict(&written).unwrap(),
            TopDict {
                charset: 40,
                private: (0, 90)
            }
        );
        for (data, message) in [
            (
                dict(&[&charset, &[15], &private, &[18], &charstrings, &[17]]),
                "its CFF top DICT gives Private 1 operands, where the font compile writes 2",
            ),
            (
                dict(&[&charset, &[15], &zero, &private, &[19], &charstrings, &[17]]),
                "its CFF top DICT holds the operator 19, which the font compile does not write",
            ),
            (
                dict(&[&charset, &[15], &charstrings, &[17]]),
                "its CFF top DICT names no Private DICT, which the font compile writes",
            ),
            (
                dict(&[&zero, &private, &[18], &charstrings, &[17]]),
                "its CFF top DICT names no charset, which the font compile writes",
            ),
            (
                dict(&[&charset, &[15], &zero, &private, &[18]]),
                "its CFF top DICT names no CharStrings INDEX, which the font compile writes",
            ),
            (
                dict(&[
                    &charset,
                    &[15],
                    &charset,
                    &[15],
                    &zero,
                    &private,
                    &[18],
                    &charstrings,
                    &[17],
                ]),
                "its CFF top DICT gives charset twice",
            ),
            (
                dict(&[
                    &charset,
                    &[15],
                    &zero,
                    &[30, 0x1f],
                    &[18],
                    &charstrings,
                    &[17],
                ]),
                "its CFF top DICT gives Private a real number, where the font compile writes an integer",
            ),
            (
                dict(&[
                    &charset,
                    &[15],
                    &zero,
                    &private,
                    &[18],
                    &charstrings,
                    &[17],
                    &zero,
                ]),
                "its CFF top DICT ends with operands no operator takes",
            ),
            (
                dict(&[&[29, 0, 0]]),
                "its CFF top DICT holds an operand cut short",
            ),
        ] {
            assert_eq!(top_dict(&data).unwrap_err(), message);
        }
    }

    /// Each charset format reads to one string id a glyph, `.notdef`'s first; runs that name more glyphs than the CharStrings INDEX holds, another format and a charset past the table are refused.
    #[test]
    fn the_charset_names_exactly_the_charstrings() {
        let at = |bytes: &[u8]| -> Vec<u8> { [&[0xAA][..], bytes].concat() };
        assert_eq!(
            charset_sids(&at(&[0, 0, 5, 0, 9]), 1, 3).unwrap(),
            [0, 5, 9]
        );
        assert_eq!(charset_sids(&at(&[1, 0, 5, 1]), 1, 3).unwrap(), [0, 5, 6]);
        assert_eq!(
            charset_sids(&at(&[2, 0, 5, 0, 1]), 1, 3).unwrap(),
            [0, 5, 6]
        );
        assert_eq!(
            charset_sids(&at(&[1, 0, 5, 2]), 1, 3).unwrap_err(),
            "its CFF charset's runs name more glyphs than its 3 charstrings"
        );
        assert_eq!(
            charset_sids(&at(&[2, 0, 5, 0x80, 0]), 1, 3).unwrap_err(),
            "its CFF charset's runs name more glyphs than its 3 charstrings"
        );
        assert_eq!(
            charset_sids(&at(&[3, 0, 5]), 1, 3).unwrap_err(),
            "its CFF charset is of format 3, which the CFF format does not define"
        );
        assert_eq!(
            charset_sids(&at(&[0, 0, 5]), 1, 3).unwrap_err(),
            "its CFF charset lies past the table"
        );
        // A written table with a byte past its Private DICT, which the compile writes at the table's end.
        let mut longer = write(&CffFont {
            postscript_name: "T",
            full_name: "T",
            family_name: "T",
            units_per_em: 1000,
            glyphs: &[glyph(".notdef", 350, vec![])],
        })
        .unwrap();
        let end = longer.len();
        longer.push(0);
        assert_eq!(
            read_cff(&longer).unwrap_err(),
            format!(
                "its CFF Private DICT lies at {end}, where the font compile writes it at the table's end, {}",
                end + 1
            )
        );
    }

    /// A font the compile wrote, `tests/golden/compile/junior-Regular.otf`, with one of its tables patched: `patch` takes the table's directory record's offset and the font's bytes.
    fn patched(tag: &[u8; 4], patch: impl Fn(usize, &mut Vec<u8>)) -> Vec<u8> {
        let mut data = std::fs::read(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/tests/golden/compile/junior-Regular.otf"
        ))
        .unwrap();
        let tables = usize::from(u16::from_be_bytes([data[4], data[5]]));
        let record = (0..tables)
            .map(|at| 12 + 16 * at)
            .find(|record| &data[*record..*record + 4] == tag)
            .unwrap();
        patch(record, &mut data);
        data
    }

    /// The compile's font reads; one whose `maxp` is of another version, or that has no `hhea`, is refused.
    #[test]
    fn the_metrics_tables_are_the_ones_the_compile_writes() {
        assert!(read(&patched(b"maxp", |_, _| {})).is_ok());
        let maxp = patched(b"maxp", |record, data| {
            let offset = usize::try_from(u32::from_be_bytes(
                data[record + 8..record + 12].try_into().unwrap(),
            ))
            .unwrap();
            data[offset..offset + 4].copy_from_slice(&[0, 1, 0, 0]);
        });
        assert_eq!(
            read(&maxp).unwrap_err(),
            "its maxp is of version 0x00010000, where the font compile writes 0x00005000, a CFF font's"
        );
        // `hhea` renamed `hhez`, which keeps the directory's tags in order.
        let no_hhea = patched(b"hhea", |record, data| data[record + 3] = b'z');
        assert_eq!(
            read(&no_hhea).unwrap_err(),
            "it has no hhea table, which the font compile writes"
        );
    }
}
