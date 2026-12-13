//! The CFF reader read-back ([`crate::readback`]) takes a compiled font's glyph order and outlines from: the `CFF ` table's frame read by hand as fontTools reads it, and each glyph's Type 2 charstring drawn through read-fonts' charstring evaluator into a sink that records what fontTools' `RecordingPen` records, as `engine/sweep-rs/src/review_outline.rs` draws one for the review corpus.
//!
//! The frame is the header, the name, top DICT, string and global subroutine INDEXes, the top DICT, the charset, the CharStrings INDEX, the Private DICT and its local subroutine INDEX's header: what fontTools reads when read-back asks for the glyph order and the glyph set. It is kept by hand because fontTools fails on frames read-fonts reads without complaint (a real number Python's `float` does not parse, operands left on a DICT's stack, a string id past the string INDEX, a font name that is not ASCII, an INDEX item whose offsets run backwards or past the table), and read-back must not pass a font Python's read-back fails on. It reads as fontTools does where read-back's results can tell two readings apart: a DICT keeps an operator's last value, an operator fontTools does not know is skipped and its operands stay on the stack, a negative string id counts back from the end of the standard strings, an INDEX item of no bytes reads wherever its offset points, a glyph name the charset gives twice is renamed with the first free `.1`, `.2`, … suffix, and a predefined charset names as many glyphs as it holds, up to the CharStrings count.
//!
//! A drawing is the sequence of [`PathOp`]s the pen records: a `moveTo` at each moving operator, a `lineTo` or `curveTo` at each segment, a `moveTo` to the current point first when a segment comes before any `moveTo` of its contour, and a `closePath` before each later `moveTo` and at the end of the charstring, when a contour is open. The points are the running sums of the operands.
//!
//! Before a charstring is drawn it is walked once ([`walk`]), and it is refused when it holds what the font compile's writer (fontTools' `T2CharStringPen`, which writes integer operands, the move, line and curve operators and `endchar`) does not write: a fixed-point operand, a hint or hint-mask operator, a subroutine call or `return`, an operator escaped by 12 (the flex and arithmetic operators), an operator the format reserves, an `endchar` with operands past the width (`seac`), anything after `endchar`, more operands than the Type 2 stack holds, and an operator whose operands do not fill its arguments, which fontTools fails on. The review corpus's reader accepts hints and subroutines, which its fixtures draw; read-back draws only the boundary glyphs and, with Bold, the glyphs of a font the compile wrote, and no build's or published font holds either. The frame is refused where fontTools fails on it and where it holds what the font compile does not write: a CFF of another major version (CFF2), a name INDEX of other than one font, a top DICT INDEX of other than one DICT, a CID-keyed font (a top DICT with `ROS`), a top DICT with an `FDArray` or a `VarStore`, a reserved DICT operand byte (255), and an offset or size written as a real number or a negative number.

use read_fonts::FontData;
use read_fonts::model::Error;
use read_fonts::ps::Sid;
use read_fonts::ps::cff::charset::Charset;
use read_fonts::ps::charstring::{CharstringContext, CharstringKind, CommandSink, evaluate};
use read_fonts::types::{Fixed, GlyphId};

use ams_kernel::hash::{HashMap, HashSet};

/// A point of a drawing, in font units.
pub type Point = (i64, i64);

/// One pen call of a drawing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PathOp {
    MoveTo(Point),
    LineTo(Point),
    CurveTo(Point, Point, Point),
    ClosePath,
}

/// The `CFF ` table's font: its glyph names and the charstrings its outlines are drawn from.
pub struct Cff<'a> {
    names: Vec<String>,
    charstrings: Index<'a>,
}

/// The most operands the Type 2 argument stack holds.
const STACK_LIMIT: usize = 48;

/// How many standard strings a string id counts before the string INDEX's.
const STANDARD_STRINGS: i64 = 391;

/// An INDEX as fontTools reads one: its offsets read when it is met, an item read when it is asked for.
struct Index<'a> {
    data: &'a [u8],
    /// The position an offset counts from: one before the first item.
    base: usize,
    offsets: Vec<u32>,
    /// Where the next structure starts, as fontTools seeks past the INDEX.
    end: usize,
}

impl<'a> Index<'a> {
    /// The INDEX at `at`, refused where fontTools' `Index` fails: a count, offset size or offset past the table, or an offset size past 4.
    fn read(data: &'a [u8], at: usize, what: &str) -> Result<Self, String> {
        let past = || format!("its CFF {what} INDEX runs past the end of the table");
        let count = usize::from(word(data, at).ok_or_else(past)?);
        if count == 0 {
            return Ok(Self {
                data,
                base: at + 1,
                offsets: Vec::new(),
                end: at + 2,
            });
        }
        let size = usize::from(*data.get(at + 2).ok_or_else(past)?);
        if size > 4 {
            return Err(format!(
                "its CFF {what} INDEX has the offset size {size}, past 4"
            ));
        }
        let first = at + 3;
        let base = (first + (count + 1) * size)
            .checked_sub(1)
            .expect("an INDEX's header is three bytes");
        if base + 1 > data.len() {
            return Err(past());
        }
        let offsets: Vec<u32> = (0..=count)
            .map(|item| {
                data[first + item * size..first + (item + 1) * size]
                    .iter()
                    .fold(0u32, |value, byte| (value << 8) | u32::from(*byte))
            })
            .collect();
        let end = base + *offsets.last().expect("an INDEX of items has offsets") as usize;
        Ok(Self {
            data,
            base,
            offsets,
            end,
        })
    }

    fn count(&self) -> usize {
        self.offsets.len().saturating_sub(1)
    }

    /// The item `item`, refused where fontTools' `Index.__getitem__` fails: an item whose offsets run backwards or past the table.
    fn item(&self, item: usize, what: &str) -> Result<&'a [u8], String> {
        let (start, end) = (self.offsets[item] as usize, self.offsets[item + 1] as usize);
        if end < start {
            return Err(format!(
                "an item of its CFF {what} INDEX ends before it starts"
            ));
        }
        if start == end {
            return Ok(&[]);
        }
        self.data
            .get(self.base + start..self.base + end)
            .ok_or_else(|| {
                format!("an item of its CFF {what} INDEX runs past the end of the table")
            })
    }
}

/// A big-endian `u16` at `at`, none past the end.
fn word(data: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_be_bytes([*data.get(at)?, *data.get(at + 1)?]))
}

/// A DICT operand as fontTools reads one.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Operand {
    Int(i64),
    Real(f64),
}

/// What an operator takes from the stack, as `cffLib`'s operator tables say.
#[derive(Clone, Copy)]
enum Arg {
    /// The operand on top of the stack.
    Number,
    /// The operand on top of the stack, read as a string id.
    Sid,
    /// The whole stack.
    Array,
    /// `blend`, which only a CFF2 font can hold.
    Blend,
}

/// An escaped operator: `12` and its second byte.
const fn escaped(second: u8) -> u16 {
    0x0C00 | second as u16
}

const CHARSET: u16 = 15;
const CHARSTRINGS: u16 = 17;
const PRIVATE: u16 = 18;
const SUBRS: u16 = 19;
const VAR_STORE: u16 = 24;
const ROS: u16 = escaped(30);
const FD_ARRAY: u16 = escaped(36);

/// The arguments of a top DICT operator, as `cffLib.topDictOperators` lists them.
fn top_operator(operator: u16) -> Option<&'static [Arg]> {
    use Arg::{Array, Number, Sid};
    Some(match operator {
        0..=4 => &[Sid],
        ROS => &[Sid, Sid, Number],
        PRIVATE => &[Number, Number],
        5 | 14 => &[Array],
        // FontMatrix, and BaseFontBlend, a delta, which fontTools sums but read-back never reads.
        0x0C07 | 0x0C17 => &[Array],
        0x0C00 | 0x0C15 | 0x0C16 | 0x0C26 => &[Sid],
        13 | CHARSET | 16 | CHARSTRINGS | VAR_STORE | 25 => &[Number],
        0x0C01..=0x0C06 | 0x0C08 | 0x0C14 | 0x0C1F..=0x0C25 => &[Number],
        _ => return None,
    })
}

/// The arguments of a Private DICT operator, as `cffLib.privateDictOperators` lists them; the deltas fontTools sums are read whole, since read-back reads none of them.
fn private_operator(operator: u16) -> Option<&'static [Arg]> {
    use Arg::{Array, Blend, Number};
    Some(match operator {
        6..=9 | 0x0C0C | 0x0C0D => &[Array],
        23 => &[Blend],
        10 | 11 | SUBRS | 20 | 21 | 22 => &[Number],
        0x0C09..=0x0C0B | 0x0C0E..=0x0C13 => &[Number],
        _ => return None,
    })
}

/// A real number's nibbles as fontTools spells them, then read as Python's `float` reads the spelling, refused where it does not.
fn real(data: &[u8], at: &mut usize) -> Result<f64, String> {
    let mut spelled = String::new();
    'bytes: loop {
        let byte = *data
            .get(*at)
            .ok_or("a real number that runs past the end of its DICT")?;
        *at += 1;
        for nibble in [byte >> 4, byte & 0x0F] {
            match nibble {
                0..=9 => spelled.push(char::from(b'0' + nibble)),
                0xA => spelled.push('.'),
                0xB => spelled.push('E'),
                0xC => spelled.push_str("E-"),
                0xD => return Err("a real number with the reserved nibble 0xD".to_owned()),
                0xE => spelled.push('-'),
                _ => break 'bytes,
            }
        }
    }
    python_float(&spelled)
        .ok_or_else(|| format!("the real number {spelled:?}, which Python's float does not read"))
}

/// The value of a real number's spelling, where Python's `float` reads it: a sign, digits with a point among or around them, and an exponent of digits.
fn python_float(spelled: &str) -> Option<f64> {
    let bytes = spelled.as_bytes();
    let digits = |from: usize| {
        bytes[from..]
            .iter()
            .take_while(|byte| byte.is_ascii_digit())
            .count()
    };
    let mut at = usize::from(bytes.first() == Some(&b'-'));
    let whole = digits(at);
    at += whole;
    let mut fraction = 0;
    if bytes.get(at) == Some(&b'.') {
        fraction = digits(at + 1);
        at += 1 + fraction;
    }
    if whole + fraction == 0 {
        return None;
    }
    if bytes.get(at) == Some(&b'E') {
        at += 1 + usize::from(bytes.get(at + 1) == Some(&b'-'));
        let exponent = digits(at);
        if exponent == 0 {
            return None;
        }
        at += exponent;
    }
    if at != bytes.len() {
        return None;
    }
    spelled.parse().ok()
}

/// A DICT's entries, each operator's last values, read as fontTools' `DictDecompiler` reads them with the operator table `table`; string ids are checked against `strings`, the string INDEX's count.
fn dict(
    data: &[u8],
    table: fn(u16) -> Option<&'static [Arg]>,
    strings: usize,
    what: &str,
) -> Result<HashMap<u16, Vec<Operand>>, String> {
    let fail = |error: String| format!("its CFF {what} DICT holds {error}");
    let mut stack: Vec<Operand> = Vec::new();
    let mut entries: HashMap<u16, Vec<Operand>> = HashMap::default();
    let mut at = 0;
    let cut = || fail("an operand cut short".to_owned());
    while at < data.len() {
        let b0 = data[at];
        at += 1;
        let operand = match b0 {
            28 => {
                let value = word(data, at).ok_or_else(cut)?;
                at += 2;
                Operand::Int(i64::from(value as i16))
            }
            29 => {
                let bytes = data.get(at..at + 4).ok_or_else(cut)?;
                at += 4;
                Operand::Int(i64::from(i32::from_be_bytes([
                    bytes[0], bytes[1], bytes[2], bytes[3],
                ])))
            }
            30 => Operand::Real(real(data, &mut at).map_err(fail)?),
            32..=246 => Operand::Int(i64::from(b0) - 139),
            247..=254 => {
                let b1 = i64::from(*data.get(at).ok_or_else(cut)?);
                at += 1;
                Operand::Int(if b0 < 251 {
                    (i64::from(b0) - 247) * 256 + b1 + 108
                } else {
                    -(i64::from(b0) - 251) * 256 - b1 - 108
                })
            }
            255 => return Err(fail("the reserved operand byte 255".to_owned())),
            _ => {
                let operator = if b0 == 12 {
                    let b1 = *data.get(at).ok_or_else(cut)?;
                    at += 1;
                    escaped(b1)
                } else {
                    u16::from(b0)
                };
                let Some(args) = table(operator) else {
                    continue;
                };
                let mut values = vec![Operand::Int(0); args.len()];
                for (place, arg) in args.iter().enumerate().rev() {
                    match arg {
                        Arg::Number | Arg::Sid => {
                            let value = stack.pop().ok_or_else(|| {
                                fail(format!("the operator {operator} with no operand"))
                            })?;
                            if let Arg::Sid = arg {
                                sid(value, strings).map_err(fail)?;
                            }
                            values[place] = value;
                        }
                        Arg::Array => {
                            values = std::mem::take(&mut stack);
                        }
                        Arg::Blend => {
                            return Err(fail(
                                "a blend operator, which only a CFF2 font holds".to_owned(),
                            ));
                        }
                    }
                }
                entries.insert(operator, values);
                continue;
            }
        };
        stack.push(operand);
    }
    if !stack.is_empty() {
        return Err(fail("operands no operator takes".to_owned()));
    }
    Ok(entries)
}

/// Refuses a string id fontTools' `IndexedStrings` does not find: a real number, or an integer before the standard strings' start counted back from their end or past the string INDEX.
fn sid(value: Operand, strings: usize) -> Result<(), String> {
    match value {
        Operand::Int(id) if id >= -STANDARD_STRINGS && id < STANDARD_STRINGS + strings as i64 => {
            Ok(())
        }
        Operand::Int(id) => Err(format!("the string id {id}, past its strings")),
        Operand::Real(id) => Err(format!("the string id {id}, a real number")),
    }
}

/// An offset or size a DICT gives: a whole number, not negative.
fn place(
    entries: &HashMap<u16, Vec<Operand>>,
    operator: u16,
    at: usize,
    what: &str,
) -> Result<Option<usize>, String> {
    match entries.get(&operator).map(|values| values[at]) {
        None => Ok(None),
        Some(Operand::Int(value)) if value >= 0 => Ok(Some(value as usize)),
        Some(value) => Err(format!(
            "its CFF {what} is {value:?}, which is not an offset or size"
        )),
    }
}

/// The context read-back draws a charstring in: no subroutine and no accented character, which [`walk`] refuses before the charstring is drawn.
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

impl<'a> Cff<'a> {
    /// Reads the `CFF ` table's frame and its glyph names, as the module docs say.
    pub fn parse(data: &'a [u8]) -> Result<Self, String> {
        if data.len() < 4 {
            return Err("its CFF table ends inside its header".to_owned());
        }
        if data[0] != 1 {
            return Err(format!(
                "its CFF table is of major version {}, where the font compile writes CFF 1",
                data[0]
            ));
        }
        let names = Index::read(data, usize::from(data[2]), "name")?;
        if names.count() != 1 {
            return Err(format!(
                "its CFF table names {} fonts, where fontTools reads one",
                names.count()
            ));
        }
        if !names.item(0, "name")?.is_ascii() {
            return Err("its CFF font's name is not ASCII".to_owned());
        }
        let tops = Index::read(data, names.end, "top DICT")?;
        let strings = Index::read(data, tops.end, "string")?;
        let strings_held = (0..strings.count())
            .map(|item| strings.item(item, "string"))
            .collect::<Result<Vec<_>, _>>()?;
        Index::read(data, strings.end, "global subroutine")?;
        if tops.count() != 1 {
            return Err(format!(
                "its CFF table holds {} top DICTs, where the font compile writes one",
                tops.count()
            ));
        }
        let top = dict(
            tops.item(0, "top DICT")?,
            top_operator,
            strings_held.len(),
            "top",
        )?;
        for (operator, what) in [
            (ROS, "ROS (a CID-keyed font)"),
            (FD_ARRAY, "FDArray"),
            (VAR_STORE, "VarStore"),
        ] {
            if top.contains_key(&operator) {
                return Err(format!(
                    "its CFF top DICT holds {what}, which the font compile does not write"
                ));
            }
        }
        let charstrings_at = place(&top, CHARSTRINGS, 0, "CharStrings offset")?
            .ok_or("its CFF top DICT has no CharStrings")?;
        let count = word(data, charstrings_at)
            .ok_or("its CFF CharStrings INDEX runs past the end of the table")?;
        let name = |id: u16| -> Result<String, String> {
            let bytes = match Sid::new(id).resolve_standard() {
                Ok(bytes) => bytes,
                Err(at) => strings_held.get(at).ok_or_else(|| {
                    format!("its CFF charset names the string {id}, past its strings")
                })?,
            };
            Ok(bytes.iter().map(|byte| char::from(*byte)).collect())
        };
        let charset = place(&top, CHARSET, 0, "charset offset")?
            .ok_or("its CFF top DICT has no charset, which fontTools then fails on")?;
        let order = if charset > 2 {
            custom_charset(data, charset, count, name)?
        } else {
            let predefined = Charset::new(FontData::default(), charset, u32::from(count))
                .expect("a predefined charset");
            let mut order = Vec::new();
            for gid in 0..u32::from(count) {
                let Some(id) = predefined.string_id(GlyphId::new(gid)) else {
                    break;
                };
                order.push(name(id.to_u16())?);
            }
            order
        };
        let private_size = place(&top, PRIVATE, 0, "Private DICT's size")?;
        let private_at = place(&top, PRIVATE, 1, "Private DICT's offset")?;
        let (Some(size), Some(at)) = (private_size, private_at) else {
            return Err("its CFF top DICT has no Private DICT".to_owned());
        };
        let private: &[u8] = if size == 0 {
            &[]
        } else {
            data.get(at..at + size)
                .ok_or("its CFF Private DICT runs past the end of the table")?
        };
        let private = dict(private, private_operator, strings_held.len(), "Private")?;
        let charstrings = Index::read(data, charstrings_at, "CharStrings")?;
        if let Some(subrs) = place(&private, SUBRS, 0, "local subroutines' offset")? {
            Index::read(data, at + subrs, "local subroutine")?;
        }
        Ok(Self {
            names: unique(order),
            charstrings,
        })
    }

    /// The glyph order, as `TTFont.getGlyphOrder` reads it from the charset.
    pub fn glyph_order(&self) -> &[String] {
        &self.names
    }

    /// The drawing of the glyph `gid`.
    pub fn outline(&self, gid: usize) -> Result<Vec<PathOp>, String> {
        let name = &self.names[gid];
        let charstring = self.charstrings.item(gid, "CharStrings")?;
        walk(charstring).map_err(|error| format!("the charstring of {name} holds {error}"))?;
        let mut recorder = Recorder::default();
        evaluate(&Bare, None, charstring, &mut recorder)
            .map_err(|error| format!("the charstring of {name} does not draw: {error}"))?;
        if let Some(fault) = recorder.fault {
            return Err(format!("the charstring of {name} draws {fault}"));
        }
        Ok(recorder.ops)
    }
}

/// A charset of format 0, 1 or 2 at `at`, as fontTools' `parseCharset0` and `parseCharset` read one for `count` glyphs.
fn custom_charset(
    data: &[u8],
    at: usize,
    count: u16,
    name: impl Fn(u16) -> Result<String, String>,
) -> Result<Vec<String>, String> {
    let past = || "its CFF charset runs past the end of the table".to_owned();
    let count = usize::from(count);
    let format = *data.get(at).ok_or_else(past)?;
    let mut order = vec![".notdef".to_owned()];
    match format {
        0 => {
            for glyph in 1..count {
                order.push(name(
                    word(data, at + 1 + 2 * (glyph - 1)).ok_or_else(past)?,
                )?);
            }
        }
        1 | 2 => {
            let mut next = at + 1;
            while order.len() < count {
                let first = word(data, next).ok_or_else(past)?;
                let left = if format == 1 {
                    data.get(next + 2).copied().map(u16::from)
                } else {
                    word(data, next + 2)
                }
                .ok_or_else(past)?;
                next += if format == 1 { 3 } else { 4 };
                for id in u32::from(first)..=u32::from(first) + u32::from(left) {
                    let id = u16::try_from(id).map_err(|_| {
                        format!("its CFF charset names the string {id}, past its strings")
                    })?;
                    order.push(name(id)?);
                }
            }
        }
        _ => {
            return Err(format!(
                "its CFF charset is of format {format}, which fontTools does not read"
            ));
        }
    }
    if order.len() != count {
        return Err(format!(
            "its CFF charset names {} glyphs for its {count} charstrings",
            order.len()
        ));
    }
    Ok(order)
}

/// The glyph order with each name the charset gives twice renamed, as fontTools' `CharsetConverter` renames it: the first `.n` suffix, counting from the times the name has been given, that no name of the charset or renaming holds.
fn unique(order: Vec<String>) -> Vec<String> {
    let mut taken: HashSet<String> = order.iter().cloned().collect();
    let mut given: HashMap<String, usize> = HashMap::default();
    let mut renamed = Vec::with_capacity(order.len());
    for name in order {
        let name = match given.get(&name).copied() {
            Some(mut suffix) => {
                while taken.contains(&format!("{name}.{suffix}")) {
                    suffix += 1;
                }
                given.insert(name.clone(), suffix + 1);
                let fresh = format!("{name}.{suffix}");
                taken.insert(fresh.clone());
                fresh
            }
            None => name,
        };
        given.insert(name.clone(), 1);
        renamed.push(name);
    }
    renamed
}

fn unfilled(operator: &str) -> String {
    format!("a {operator} whose operands do not fill its arguments")
}

/// Walks a charstring for what the module docs refuse, counting operands as fontTools' `T2OutlineExtractor` takes them: the first moving operator or `endchar` may carry the width before its own operands.
pub fn walk(data: &[u8]) -> Result<(), String> {
    let mut operands = 0usize;
    let mut got_width = false;
    let mut ended = false;
    let mut at = 0;
    while at < data.len() {
        if ended {
            return Err("operators after its endchar".to_owned());
        }
        let b0 = data[at];
        at += 1;
        let operand_bytes = match b0 {
            32..=246 => Some(0),
            247..=254 => Some(1),
            28 => Some(2),
            255 => return Err("a fixed-point operand".to_owned()),
            _ => None,
        };
        if let Some(skip) = operand_bytes {
            at += skip;
            if at > data.len() {
                return Err("an operand cut short".to_owned());
            }
            operands += 1;
            if operands > STACK_LIMIT {
                return Err("more operands than the Type 2 stack holds".to_owned());
            }
            continue;
        }
        // The operands an operator takes, past any width it carries.
        let mut width = |odd_without_width: bool| -> usize {
            if got_width {
                return operands;
            }
            got_width = true;
            if operands > 0 && (operands % 2 == 1) != odd_without_width {
                operands - 1
            } else {
                operands
            }
        };
        let fits = match b0 {
            21 => width(false) == 2,
            22 | 4 => width(true) == 1,
            14 => {
                if width(false) != 0 {
                    return Err("an endchar with an accent's operands (seac)".to_owned());
                }
                ended = true;
                true
            }
            5 => operands >= 2 && operands.is_multiple_of(2),
            6 | 7 => operands >= 1,
            8 => operands >= 6 && operands.is_multiple_of(6),
            24 => operands >= 8 && (operands - 2).is_multiple_of(6),
            25 => operands >= 8 && (operands - 6).is_multiple_of(2),
            26 | 27 => operands >= 4 && (operands - operands % 2).is_multiple_of(4),
            30 | 31 => operands >= 4 && operands % 4 <= 1,
            1 | 3 | 18 | 19 | 20 | 23 => {
                return Err("a hint operator, which the font compile does not write".to_owned());
            }
            10 | 29 | 11 => {
                return Err(
                    "a subroutine call or return, which the font compile does not write".to_owned(),
                );
            }
            12 => {
                let second = data.get(at).copied().unwrap_or_default();
                return Err(format!("the operator 12 {second}"));
            }
            _ => {
                return Err(format!(
                    "the operator {b0}, which the Type 2 format reserves"
                ));
            }
        };
        if !fits {
            let name = match b0 {
                21 => "rmoveto",
                22 => "hmoveto",
                4 => "vmoveto",
                5 => "rlineto",
                6 => "hlineto",
                7 => "vlineto",
                8 => "rrcurveto",
                24 => "rcurveline",
                25 => "rlinecurve",
                26 => "vvcurveto",
                27 => "hhcurveto",
                30 => "vhcurveto",
                _ => "hvcurveto",
            };
            return Err(unfilled(name));
        }
        operands = 0;
    }
    Ok(())
}

/// A point as fontTools records it from integer operands.
fn whole(value: Fixed) -> Result<i64, String> {
    let bits = value.to_bits();
    if bits & 0xFFFF != 0 {
        return Err(format!(
            "the coordinate {}, which is not a whole number",
            f64::from(bits) / 65536.0
        ));
    }
    Ok(i64::from(bits >> 16))
}

/// The sink that records the evaluator's commands as given.
#[derive(Default)]
struct Recorder {
    ops: Vec<PathOp>,
    fault: Option<String>,
}

impl Recorder {
    fn point(&mut self, x: Fixed, y: Fixed) -> Point {
        match (whole(x), whole(y)) {
            (Ok(x), Ok(y)) => (x, y),
            (Err(fault), _) | (_, Err(fault)) => {
                self.fault.get_or_insert(fault);
                (0, 0)
            }
        }
    }
}

impl CommandSink for Recorder {
    fn move_to(&mut self, x: Fixed, y: Fixed) {
        let point = self.point(x, y);
        self.ops.push(PathOp::MoveTo(point));
    }

    fn line_to(&mut self, x: Fixed, y: Fixed) {
        let point = self.point(x, y);
        self.ops.push(PathOp::LineTo(point));
    }

    fn curve_to(&mut self, cx0: Fixed, cy0: Fixed, cx1: Fixed, cy1: Fixed, x: Fixed, y: Fixed) {
        let (one, two, three) = (self.point(cx0, cy0), self.point(cx1, cy1), self.point(x, y));
        self.ops.push(PathOp::CurveTo(one, two, three));
    }

    fn close(&mut self) {
        self.ops.push(PathOp::ClosePath);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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

    /// A CFF table of one font whose glyphs draw `charstrings`, named by the standard strings in order.
    fn table(charstrings: &[Vec<u8>]) -> Vec<u8> {
        let names = index(&[b"T".to_vec()]);
        let (strings, globals) = (index(&[]), index(&[]));
        let mut charset = vec![0];
        for sid in 1..charstrings.len() {
            charset.extend(u16::try_from(sid).unwrap().to_be_bytes());
        }
        let charstring_index = index(charstrings);
        let private = vec![139, 20];
        let top_index_len = 2 + 1 + 2 * 2 + 23;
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
        out
    }

    /// A charstring of its bytes: small integers written as `n + 139`, and operators.
    fn program(bytes: &[i32]) -> Vec<u8> {
        bytes
            .iter()
            .map(|byte| u8::try_from(*byte).unwrap())
            .collect()
    }

    /// Every curve operator, a line before any move and two contours draw what fontTools' `RecordingPen` records for them, which it was checked against; the glyph order is the charset's names.
    #[test]
    fn each_operator_draws_what_the_pen_records() {
        const N: i32 = 139;
        let (rmoveto, endchar) = (21, 14);
        let charstrings = [
            program(&[
                10 + N,
                20 + N,
                rmoveto,
                1 + N,
                2 + N,
                3 + N,
                4 + N,
                5 + N,
                6 + N,
                8,
                endchar,
            ]),
            program(&[
                N,
                N,
                rmoveto,
                5 + N,
                10 + N,
                20 + N,
                30 + N,
                40 + N,
                27,
                endchar,
            ]),
            program(&[N, N, rmoveto, 10 + N, 20 + N, 30 + N, 40 + N, 26, endchar]),
            program(&[
                N,
                N,
                rmoveto,
                10 + N,
                20 + N,
                30 + N,
                40 + N,
                50 + N,
                31,
                endchar,
            ]),
            program(&[
                N,
                N,
                rmoveto,
                1 + N,
                2 + N,
                3 + N,
                4 + N,
                5 + N,
                6 + N,
                7 + N,
                8 + N,
                30,
                endchar,
            ]),
            program(&[
                N,
                N,
                rmoveto,
                1 + N,
                2 + N,
                3 + N,
                4 + N,
                5 + N,
                6 + N,
                7 + N,
                8 + N,
                24,
                endchar,
            ]),
            program(&[
                N,
                N,
                rmoveto,
                1 + N,
                2 + N,
                3 + N,
                4 + N,
                5 + N,
                6 + N,
                7 + N,
                8 + N,
                25,
                endchar,
            ]),
            program(&[
                5 + N,
                6,
                10 + N,
                20 + N,
                rmoveto,
                5 + N,
                6,
                30 + N,
                40 + N,
                rmoveto,
                6 + N,
                7,
                endchar,
            ]),
        ];
        let data = table(&charstrings);
        let cff = Cff::parse(&data).unwrap();
        assert_eq!(&cff.glyph_order()[..3], [".notdef", "space", "exclam"]);
        use PathOp::{ClosePath as Z, CurveTo as C, LineTo as L, MoveTo as M};
        let expected = [
            vec![M((10, 20)), C((11, 22), (14, 26), (19, 32)), Z],
            vec![M((0, 0)), C((10, 5), (30, 35), (70, 35)), Z],
            vec![M((0, 0)), C((0, 10), (20, 40), (20, 80)), Z],
            vec![M((0, 0)), C((10, 0), (30, 30), (80, 70)), Z],
            vec![
                M((0, 0)),
                C((0, 1), (2, 4), (6, 4)),
                C((11, 4), (17, 11), (17, 19)),
                Z,
            ],
            vec![M((0, 0)), C((1, 2), (4, 6), (9, 12)), L((16, 20)), Z],
            vec![M((0, 0)), L((1, 2)), C((4, 6), (9, 12), (16, 20)), Z],
            vec![
                M((0, 0)),
                L((5, 0)),
                Z,
                M((15, 20)),
                L((20, 20)),
                Z,
                M((50, 60)),
                L((50, 66)),
                Z,
            ],
        ];
        for (gid, want) in expected.iter().enumerate() {
            assert_eq!(&cff.outline(gid).unwrap(), want, "glyph {gid}");
        }
    }

    /// The walk takes a width off the first moving operator or `endchar`, and refuses a fixed-point operand, a hint, a subroutine call, a flex, `seac`, an operator past `endchar` and operands that do not fill their operator.
    #[test]
    fn the_walk_refuses_what_the_compile_does_not_write() {
        // 100 (width) 10 20 rmoveto 30 hlineto 40 vlineto endchar.
        assert_eq!(walk(&[239, 149, 159, 21, 169, 6, 179, 7, 14]), Ok(()));
        // 10 hmoveto with a width: 100 10 hmoveto.
        assert_eq!(walk(&[239, 149, 22, 14]), Ok(()));
        // Each curve operator with its operands: rrcurveto, hhcurveto (odd), vvcurveto, hvcurveto (4+1), vhcurveto, rcurveline, rlinecurve.
        let six = [140u8; 6];
        for (operands, operator) in [
            (6, 8u8),
            (5, 27),
            (4, 26),
            (5, 31),
            (4, 30),
            (8, 24),
            (8, 25),
        ] {
            let mut charstring = vec![139, 139, 21];
            charstring.extend(&six.repeat(2)[..operands]);
            charstring.extend([operator, 14]);
            assert_eq!(walk(&charstring), Ok(()), "{operator}");
        }
        let cases: [(&[u8], &str); 9] = [
            (&[255, 0, 1, 0, 0, 14], "a fixed-point operand"),
            (&[139, 139, 1, 14], "a hint operator"),
            (&[139, 10], "a subroutine call"),
            (&[12, 35], "the operator 12 35"),
            (&[139, 139, 139, 139, 14], "seac"),
            (&[14, 139], "after its endchar"),
            (&[139, 139, 139, 5], "rlineto whose operands"),
            (&[139, 139, 139, 139, 139, 8], "rrcurveto whose operands"),
            (&[139, 2], "reserves"),
        ];
        for (charstring, phrase) in cases {
            let error = walk(charstring).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        assert!(walk(&[139u8; 49]).unwrap_err().contains("stack"));
    }

    /// A DICT keeps an operator's last value and skips an operator fontTools does not know, its operands left for the next; operands no operator takes, a string id past the strings, a real number Python's float does not read, the reserved nibble and `blend` are refused.
    #[test]
    fn a_dict_reads_as_fonttools_reads_it() {
        let top = |bytes: &[u8]| dict(bytes, top_operator, 2, "top");
        assert_eq!(
            top(&[239, 15, 189, 15]).unwrap()[&CHARSET],
            [Operand::Int(50)]
        );
        assert_eq!(
            top(&[140, 189, 31, 18]).unwrap()[&PRIVATE],
            [Operand::Int(1), Operand::Int(50)]
        );
        assert_eq!(
            top(&[30, 0x1A, 0xB5, 0xFF, 15]).unwrap()[&CHARSET],
            [Operand::Real(100_000.0)]
        );
        assert!(top(&[248, 28, 0]).is_ok());
        assert!(top(&[28, 0xFE, 0x79, 0]).is_ok());
        for (bytes, phrase) in [
            (vec![140, 31, 189, 15], "operands no operator takes"),
            (vec![248, 29, 0], "string id 393"),
            (vec![28, 0xFE, 0x78, 0], "string id -392"),
            (vec![30, 0x1B, 0xFF, 15], "Python's float"),
            (vec![30, 0x1D, 0xFF, 15], "reserved nibble"),
            (vec![255, 15], "reserved operand byte"),
            (vec![15], "no operand"),
        ] {
            let error = top(&bytes).unwrap_err();
            assert!(error.contains(phrase), "{error}");
        }
        let error = dict(&[140, 23], private_operator, 0, "Private").unwrap_err();
        assert!(error.contains("blend"), "{error}");
    }

    /// A glyph name the charset gives twice is renamed as fontTools renames it, and a font name that is not ASCII and an INDEX item whose offsets run backwards are refused.
    #[test]
    fn the_frame_reads_as_fonttools_reads_it() {
        let names = |given: &[&str]| unique(given.iter().map(|name| (*name).to_owned()).collect());
        assert_eq!(names(&["a", "a", "a.1", "a"]), ["a", "a.2", "a.1", "a.3"]);
        let (rmoveto, endchar) = (21, 14);
        let charstrings = vec![program(&[endchar]), program(&[139, 139, rmoveto, endchar])];
        let data = table(&charstrings);
        assert_eq!(
            Cff::parse(&data).unwrap().glyph_order(),
            [".notdef", "space"]
        );
        // The name INDEX starts at 4: count 1, offset size 2, offsets 1 and 2, then "T".
        let mut not_ascii = data.clone();
        not_ascii[11] = 0xC9;
        assert!(Cff::parse(&not_ascii).err().unwrap().contains("not ASCII"));
        let mut backwards = data.clone();
        backwards[10] = 0;
        assert!(
            Cff::parse(&backwards)
                .err()
                .unwrap()
                .contains("ends before it starts")
        );
    }
}
