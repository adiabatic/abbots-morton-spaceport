//! The CFF reader read-back ([`crate::readback`]) takes a compiled font's glyph order, outlines, charstring widths and top DICT values ([`TopDict`]) from: read-fonts reads the `CFF ` table (its header, its INDEXes, the top DICT, the charset and the CharStrings INDEX), and each glyph's Type 2 charstring is drawn through read-fonts' charstring evaluator into a sink that records the pen calls, as `engine/sweep-rs/src/review_outline.rs` draws one for the review corpus.
//!
//! The reader reads the CFF the font compile writes and refuses what else it meets: a CFF of another major version (CFF2), a name INDEX of other than one font, a top DICT INDEX of other than one DICT, a top DICT that does not read or that holds a CID-keyed or variable font's operator (`ROS`, `FDArray`, `FDSelect`, `vstore`), a predefined charset, which the compile never writes, a charset that names no string for a glyph, and a glyph name that is not printable ASCII. A glyph name the charset gives twice is refused with the glyph order ([`crate::otf::Glyphs::new`]).
//!
//! A drawing is the sequence of [`PathOp`]s a recording pen records: a `moveTo` at each moving operator, a `lineTo` or `curveTo` at each segment, a `moveTo` to the current point first when a segment comes before any `moveTo` of its contour, and a `closePath` before each later `moveTo` and at the end of the charstring, when a contour is open. The points are the running sums of the operands.
//!
//! Before a charstring is drawn it is walked once ([`walk`]), and it is refused when it holds what a charstring of integer operands, the move, line and curve operators and `endchar` does not hold (the compile's writer, [`crate::cff_write`], writes no curve): a fixed-point operand, a hint or hint-mask operator, a subroutine call or `return`, an operator escaped by 12 (the flex and arithmetic operators), an operator the format reserves, an `endchar` with operands past the width (`seac`), anything after `endchar`, more operands than the Type 2 stack holds, and an operator whose operands do not fill its arguments. The review corpus's reader accepts hints and subroutines, which its fixtures draw; read-back draws only the glyphs of a font the compile wrote, and no build's or published font holds either.

use read_fonts::model::Error;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::ps::cff::charset::CharsetKind;
use read_fonts::ps::cff::dict::{self, Entry};
use read_fonts::ps::cff::index::Index;
use read_fonts::ps::charstring::{CharstringContext, CharstringKind, CommandSink, evaluate};
use read_fonts::tables::cff::Cff as CffTable;
use read_fonts::types::Fixed;
use read_fonts::{FontData, FontRead};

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

/// What the `CFF ` table says of the font beside its glyphs: the Name INDEX's one name, and the top DICT's `FullName`, `FamilyName`, `FontMatrix` and `FontBBox`, each `None` where the DICT leaves it out. A matrix is its six elements, the scale taken out of them, as read-fonts reads one: `[a, b, c, d, e, f]` over a power of ten.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct TopDict {
    pub name: String,
    pub full_name: Option<String>,
    pub family_name: Option<String>,
    pub matrix: Option<([f64; 6], i32)>,
    pub bounds: Option<[f64; 4]>,
}

/// The `CFF ` table's font: its glyph names, the charstrings its outlines are drawn from, with the width a charstring that gives none takes and the one it adds to those that do, and its top DICT.
pub struct Cff<'a> {
    names: Vec<String>,
    charstrings: Index<'a>,
    default_width: Fixed,
    nominal_width: Fixed,
    top: TopDict,
}

/// The most operands the Type 2 argument stack holds.
const STACK_LIMIT: usize = 48;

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
    /// Reads the `CFF ` table and its glyph names, as the module docs say.
    pub fn parse(data: &'a [u8]) -> Result<Self, String> {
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
        let top = table
            .top_dicts()
            .get(0)
            .ok_or("its CFF top DICT lies past the table")?;
        let text = |bytes: Option<&[u8]>| -> Option<String> {
            bytes.map(|bytes| bytes.iter().map(|byte| char::from(*byte)).collect())
        };
        let mut held = TopDict {
            name: text(table.name(0)).ok_or("its CFF name INDEX lies past the table")?,
            ..TopDict::default()
        };
        for entry in dict::entries(top, None) {
            match entry.map_err(|error| format!("its CFF top DICT does not read: {error}"))? {
                Entry::Ros { .. }
                | Entry::FdArrayOffset(_)
                | Entry::FdSelectOffset(_)
                | Entry::VariationStoreOffset(_) => {
                    return Err(
                        "its CFF top DICT holds a CID-keyed or variable font's operator, which the font compile does not write"
                            .to_owned(),
                    );
                }
                Entry::FullName(sid) => held.full_name = text(table.string(sid)),
                Entry::FamilyName(sid) => held.family_name = text(table.string(sid)),
                Entry::FontBbox(bounds) => {
                    held.bounds = Some(bounds.map(|value| f64::from(value.to_bits()) / 65536.0));
                }
                Entry::FontMatrix(matrix) => {
                    held.matrix = Some((
                        matrix
                            .matrix
                            .elements()
                            .map(|value| f64::from(value.to_bits()) / 65536.0),
                        matrix.scale,
                    ));
                }
                _ => {}
            }
        }
        let font = CffFontRef::new_cff(data, 0, None)
            .map_err(|error| format!("its CFF table does not read: {error}"))?;
        if font.is_cid() {
            return Err(
                "its CFF table is CID-keyed, which the font compile does not write".to_owned(),
            );
        }
        let charset = font
            .charset()
            .ok_or("its CFF table has no charset that reads")?;
        if !matches!(charset.kind(), CharsetKind::Custom(_)) {
            return Err(
                "its CFF table names its glyphs by a predefined charset, which the font compile does not write"
                    .to_owned(),
            );
        }
        let count = font.num_glyphs();
        let mut names = Vec::new();
        for (gid, sid) in charset.iter() {
            let name = font.string(sid).ok_or_else(|| {
                format!("its CFF charset names no string for glyph {}", gid.to_u32())
            })?;
            if name.is_empty() || !name.iter().all(|byte| (0x21..=0x7E).contains(byte)) {
                return Err(format!(
                    "its CFF charset names glyph {} {:?}, which is not a glyph name of printable ASCII",
                    gid.to_u32(),
                    String::from_utf8_lossy(name)
                ));
            }
            names.push(name.iter().map(|byte| char::from(*byte)).collect());
        }
        if names.len() != usize::try_from(count).expect("u32 fits usize") {
            return Err(format!(
                "its CFF charset names {} glyphs for its {count} charstrings",
                names.len()
            ));
        }
        let private = font
            .subfont(0, &[])
            .map_err(|error| format!("its CFF Private DICT does not read: {error}"))?;
        Ok(Self {
            names,
            charstrings: font.charstrings().clone(),
            default_width: private.default_width().unwrap_or(Fixed::ZERO),
            nominal_width: private.nominal_width(),
            top: held,
        })
    }

    /// What the table says of the font beside its glyphs.
    pub fn top(&self) -> &TopDict {
        &self.top
    }

    /// The glyph order, as the charset names it.
    pub fn glyph_order(&self) -> &[String] {
        &self.names
    }

    /// The drawing of the glyph `gid`.
    pub fn outline(&self, gid: usize) -> Result<Vec<PathOp>, String> {
        self.drawing(gid).map(|(ops, _)| ops)
    }

    /// The drawing of the glyph `gid`, and the advance width its charstring gives: its own past `nominalWidthX`, or `defaultWidthX` when it gives none.
    pub fn drawing(&self, gid: usize) -> Result<(Vec<PathOp>, i64), String> {
        let name = &self.names[gid];
        let charstring = self
            .charstrings
            .get(gid)
            .ok_or_else(|| format!("the charstring of {name} lies past the end of its INDEX"))?;
        walk(charstring).map_err(|error| format!("the charstring of {name} holds {error}"))?;
        let mut recorder = Recorder::default();
        let width = evaluate(&Bare, None, charstring, &mut recorder)
            .map_err(|error| format!("the charstring of {name} does not draw: {error}"))?;
        if let Some(fault) = recorder.fault {
            return Err(format!("the charstring of {name} draws {fault}"));
        }
        let width = width.map_or(self.default_width, |width| width + self.nominal_width);
        let width = whole(width).map_err(|_| {
            format!("the charstring of {name} gives a width that is not a whole number")
        })?;
        Ok((recorder.ops, width))
    }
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
        let sids: Vec<u16> = (1..charstrings.len())
            .map(|sid| u16::try_from(sid).unwrap())
            .collect();
        table_of(&[b"T".to_vec()], &[], &sids, charstrings)
    }

    /// A CFF table of the fonts `names` name, its string INDEX holding `strings`, whose glyphs after `.notdef` the charset names by `sids` and draw `charstrings`.
    fn table_of(
        names: &[Vec<u8>],
        strings: &[Vec<u8>],
        sids: &[u16],
        charstrings: &[Vec<u8>],
    ) -> Vec<u8> {
        let names = index(names);
        let (strings, globals) = (index(strings), index(&[]));
        let mut charset = vec![0];
        for sid in sids {
            charset.extend(sid.to_be_bytes());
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

    /// A table of two fonts, a glyph the charset names by a string the table lacks, a glyph name that is not printable ASCII, a predefined charset, a top DICT holding a variable font's operator and a CFF2 table are refused; a custom string names a glyph.
    #[test]
    fn the_frame_reads_what_the_compile_writes_and_refuses_the_rest() {
        let charstrings = vec![program(&[14]), program(&[139, 139, 21, 14])];
        let custom = table_of(&[b"T".to_vec()], &[b"qsPea".to_vec()], &[391], &charstrings);
        assert_eq!(
            Cff::parse(&custom).unwrap().glyph_order(),
            [".notdef", "qsPea"]
        );
        for (data, phrase) in [
            (
                table_of(&[b"T".to_vec(), b"U".to_vec()], &[], &[1], &charstrings),
                "2 names",
            ),
            (
                table_of(&[b"T".to_vec()], &[], &[392], &charstrings),
                "no string for glyph 1",
            ),
            (
                table_of(
                    &[b"T".to_vec()],
                    &[b"qs\xc9".to_vec()],
                    &[391],
                    &charstrings,
                ),
                "printable ASCII",
            ),
        ] {
            let error = Cff::parse(&data).err().unwrap();
            assert!(error.contains(phrase), "{error}");
        }
        // The top DICT's first operand, the charset's offset, set to 0, the ISOAdobe charset.
        let mut predefined = table(&charstrings);
        let top = 4 + 2 + 1 + 2 * 2 + 1 + 2 + 1 + 2 * 2 + 1;
        predefined[top..top + 4].copy_from_slice(&[0, 0, 0, 0]);
        let error = Cff::parse(&predefined).err().unwrap();
        assert!(error.contains("predefined charset"), "{error}");
        // The top DICT's last operator, Private (18), at 19 + 23 - 1, made vstore (24).
        let mut vstore = table(&charstrings);
        assert_eq!(vstore[41], 18);
        vstore[41] = 24;
        let error = Cff::parse(&vstore).err().unwrap();
        assert!(error.contains("variable font's operator"), "{error}");
        let mut cff2 = table(&charstrings);
        cff2[0] = 2;
        assert!(Cff::parse(&cff2).err().unwrap().contains("major version 2"));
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
}
