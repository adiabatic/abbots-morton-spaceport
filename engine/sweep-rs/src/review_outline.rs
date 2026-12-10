//! Each glyph's outline as fontTools' `DecomposingRecordingPen` records it from a CFF font's Type 2 charstring (`ink.OutlineCache.outline`, `fingerprint.glyph_facts`): every `moveTo`, `lineTo` and `curveTo` the charstring draws, with its points, and a `closePath` before each later `moveTo` and at the end of a drawing, nothing merged or dropped, so a contour closed by an explicit line back to its start, a lone `moveTo` and a line of no length are recorded as they are drawn. The commands come from read-fonts' charstring evaluator ([`read_fonts::ps::charstring::evaluate`], through [`CffFontRef::evaluate_charstring`]) into a sink that records them as given, without the clean-up skrifa's drawing applies, and without the font matrix, which `DecomposingRecordingPen` does not apply either.
//!
//! **What this refuses.** fontTools reads a charstring's operands as Python numbers, an integer as an `int` and a 16.16 fixed-point operand as a `float`, and the corpus hashes the `repr` of the points, so a point a fixed-point operand reaches is written `50.0` where an integer one is written `50`. The evaluator gives every point as a fixed-point value and cannot say which operands made it, so each charstring and the subroutines it calls are first walked ([`walk`]) and refused when they hold a fixed-point operand, or an operator fontTools' `T2CharStringPen`, the font compile's writer, does not write and whose points fontTools and the evaluator could reach differently: the flex operators, the arithmetic and storage operators, `seac` (an `endchar` with an accent's operands), and the CFF2 operators. A point that is not a whole number after that is refused too. A CFF2 or CID-keyed font is refused.
//!
//! This reader is the review corpus's own: the pin checker draws outlines through skrifa (`pin_check.rs`), whose clean-up it can take, and shares nothing with this module, since a shared reader would put the review corpus's code in the pin checker's files, which the build's `pipeline_code` stamp hashes (`fingerprint.PIN_CHECKER_FILES`).

use read_fonts::FontRef;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::ps::cff::index::Index;
use read_fonts::ps::charstring::CommandSink;
use read_fonts::types::{Fixed, GlyphId, Tag};

use crate::review_ink::{Op, Outline, Seg};

/// How deep subroutine calls nest before a charstring is refused (the Type 2 limit).
const NESTING_LIMIT: u32 = 10;

/// What a walked charstring holds that the corpus does not read.
fn refused(what: &str) -> String {
    format!(
        "its charstring holds {what}, which the font compile does not write and the review corpus does not read"
    )
}

/// The subroutine bias of an index of `count` subroutines, which the Type 2 charstring format adds to a call's index.
fn bias(count: u32) -> i32 {
    if count < 1240 {
        107
    } else if count < 33900 {
        1131
    } else {
        32768
    }
}

/// The state a walk keeps across a charstring and the subroutines it calls: the operands on the stack, the stem hints declared, which decide a hint mask's length, and the subroutine indexes.
struct Walk<'a> {
    globals: &'a Index<'a>,
    locals: &'a Index<'a>,
    stack: Vec<i32>,
    stems: usize,
}

impl Walk<'_> {
    /// Walks one charstring or subroutine, returning whether it ended the glyph (`endchar`).
    fn walk(&mut self, data: &[u8], depth: u32) -> Result<bool, String> {
        if depth > NESTING_LIMIT {
            return Err(refused("subroutine calls nested too deep"));
        }
        let truncated = || "its charstring ends inside an operand or a hint mask".to_owned();
        let mut at = 0;
        while at < data.len() {
            let b0 = data[at];
            at += 1;
            let byte = |at: usize| data.get(at).copied().map(i32::from).ok_or_else(truncated);
            match b0 {
                32..=246 => self.stack.push(i32::from(b0) - 139),
                247..=250 => {
                    self.stack
                        .push((i32::from(b0) - 247) * 256 + byte(at)? + 108);
                    at += 1;
                }
                251..=254 => {
                    self.stack
                        .push(-(i32::from(b0) - 251) * 256 - byte(at)? - 108);
                    at += 1;
                }
                28 => {
                    let value = i16::from_be_bytes([
                        u8::try_from(byte(at)?).expect("a byte"),
                        u8::try_from(byte(at + 1)?).expect("a byte"),
                    ]);
                    self.stack.push(i32::from(value));
                    at += 2;
                }
                255 => return Err(refused("a fixed-point operand")),
                1 | 3 | 18 | 23 => {
                    self.stems += self.stack.len() / 2;
                    self.stack.clear();
                }
                19 | 20 => {
                    self.stems += self.stack.len() / 2;
                    self.stack.clear();
                    at += self.stems.div_ceil(8);
                    if at > data.len() {
                        return Err(truncated());
                    }
                }
                4..=8 | 21 | 22 | 24..=27 | 30 | 31 => self.stack.clear(),
                10 | 29 => {
                    let index = self
                        .stack
                        .pop()
                        .ok_or_else(|| refused("a subroutine call with no index"))?;
                    let subrs = if b0 == 10 { self.locals } else { self.globals };
                    let subr = usize::try_from(index + bias(subrs.count()))
                        .ok()
                        .and_then(|at| subrs.get(at))
                        .ok_or_else(|| refused("a call of a subroutine the font lacks"))?;
                    if self.walk(subr, depth + 1)? {
                        return Ok(true);
                    }
                }
                11 => return Ok(false),
                14 => {
                    if self.stack.len() >= 4 {
                        return Err(refused("an accented character (`seac`)"));
                    }
                    return Ok(true);
                }
                12 => {
                    let b1 = byte(at)?;
                    at += 1;
                    if b1 != 0 {
                        return Err(refused(&format!("the operator 12 {b1}")));
                    }
                    self.stack.clear();
                }
                _ => return Err(refused(&format!("the operator {b0}"))),
            }
        }
        Ok(false)
    }
}

/// A point as fontTools records it from integer operands, refusing one that is not a whole number.
fn whole(value: Fixed) -> Result<i64, String> {
    let bits = value.to_bits();
    if bits & 0xFFFF != 0 {
        return Err(format!(
            "it draws the coordinate {}, which is not a whole number",
            f64::from(bits) / 65536.0
        ));
    }
    Ok(i64::from(bits >> 16))
}

/// The sink that records the evaluator's commands as given.
#[derive(Default)]
struct Recorder {
    segs: Outline,
    fault: Option<String>,
}

impl Recorder {
    fn push(&mut self, op: Op, points: &[(Fixed, Fixed)]) {
        let mut placed = Vec::with_capacity(points.len());
        for &(x, y) in points {
            match (whole(x), whole(y)) {
                (Ok(x), Ok(y)) => placed.push((x, y)),
                (Err(fault), _) | (_, Err(fault)) => {
                    self.fault.get_or_insert(fault);
                }
            }
        }
        self.segs.push(Seg { op, points: placed });
    }
}

impl CommandSink for Recorder {
    fn move_to(&mut self, x: Fixed, y: Fixed) {
        self.push(Op::MoveTo, &[(x, y)]);
    }

    fn line_to(&mut self, x: Fixed, y: Fixed) {
        self.push(Op::LineTo, &[(x, y)]);
    }

    fn curve_to(&mut self, cx0: Fixed, cy0: Fixed, cx1: Fixed, cy1: Fixed, x: Fixed, y: Fixed) {
        self.push(Op::CurveTo, &[(cx0, cy0), (cx1, cy1), (x, y)]);
    }

    fn close(&mut self) {
        self.push(Op::ClosePath, &[]);
    }
}

/// Every glyph's outline in a font, by glyph id, as the module docstring says; `names` gives the glyph order, for messages.
pub fn outlines(data: &[u8], names: &[String]) -> Result<Vec<Outline>, String> {
    let font = FontRef::new(data).map_err(|error| format!("not a font: {error}"))?;
    let cff = font
        .table_data(Tag::new(b"CFF "))
        .ok_or("the font has no CFF table, the only outlines the review corpus reads")?;
    let cff = CffFontRef::new_cff(cff.as_bytes(), 0, None)
        .map_err(|error| format!("the CFF table: {error}"))?;
    let subfont = cff
        .subfont(0, &[])
        .map_err(|error| format!("the CFF private dictionary: {error}"))?;
    let locals = match subfont.subrs_offset() {
        0 => Index::Empty,
        offset => cff
            .data()
            .get(offset as usize..)
            .ok_or("the CFF local subroutines lie past the table")
            .and_then(|data| {
                Index::new(data, false).map_err(|_| "the CFF local subroutines do not read")
            })?,
    };
    if usize::try_from(cff.num_glyphs()).ok() != Some(names.len()) {
        return Err(format!(
            "the CFF table holds {} charstrings where the glyph order names {}",
            cff.num_glyphs(),
            names.len()
        ));
    }
    let mut found = Vec::with_capacity(names.len());
    for (at, name) in names.iter().enumerate() {
        let gid = GlyphId::new(u32::try_from(at).expect("an order of fewer than 2^32 glyphs"));
        let in_glyph = |error: String| format!("glyph {name}: {error}");
        if cff.subfont_index(gid) != Some(0) {
            return Err(in_glyph(
                "it lies in another font of a CID-keyed CFF table, which the review corpus does not read".to_owned(),
            ));
        }
        let charstring = cff
            .charstrings()
            .get(at)
            .ok_or_else(|| in_glyph("the font has no charstring for it".to_owned()))?;
        let mut walk = Walk {
            globals: cff.global_subrs(),
            locals: &locals,
            stack: Vec::new(),
            stems: 0,
        };
        walk.walk(charstring, 0).map_err(in_glyph)?;
        let mut recorder = Recorder::default();
        cff.evaluate_charstring(&subfont, gid, &[], &mut recorder)
            .map_err(|error| in_glyph(format!("it does not draw: {error}")))?;
        if let Some(fault) = recorder.fault {
            return Err(in_glyph(fault));
        }
        found.push(recorder.segs);
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::review_ink::outline_py;

    fn fixture(name: &str) -> Vec<u8> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("tests/fixtures/review-corpus/outlines")
            .join(name);
        std::fs::read(&path).unwrap_or_else(|error| panic!("{}: {error}", path.display()))
    }

    fn order(data: &[u8]) -> Vec<String> {
        let font = FontRef::new(data).expect("a fixture is a font");
        crate::layout::glyph_order(&font).expect("a CFF font")
    }

    /// Each glyph of the shapes font, a contour closed by an explicit line back to its start, a lone `moveTo`, a line of no length, a line with no `moveTo` before it, curves of each operator, a hinted glyph and one drawn through subroutines among them, records the `repr` `DecomposingRecordingPen` records, which `tests/fixtures/make_review_corpus.py` wrote beside it.
    #[test]
    fn every_shape_records_what_fonttools_records() {
        let data = fixture("shapes.otf");
        let names = order(&data);
        let found = outlines(&data, &names).expect("the shapes read");
        let expected: serde_json::Value =
            serde_json::from_slice(&fixture("shapes.json")).expect("the expected reprs are JSON");
        let expected = expected.as_object().expect("a mapping");
        assert_eq!(expected.len(), names.len());
        for (name, outline) in names.iter().zip(&found) {
            assert_eq!(
                outline_py(outline).repr().ok().as_deref(),
                expected[name].as_str(),
                "{name}"
            );
        }
    }

    /// A fixed-point operand is refused whether the point it reaches is whole or not, and so are the flex and arithmetic operators and `seac`.
    #[test]
    fn what_fonttools_reads_otherwise_is_refused() {
        for (font, phrase) in [
            ("fixed-whole.otf", "a fixed-point operand"),
            ("fixed-fraction.otf", "a fixed-point operand"),
            ("flex.otf", "the operator 12 35"),
            ("seac.otf", "an accented character"),
        ] {
            let data = fixture(font);
            let error = outlines(&data, &order(&data)).expect_err(font);
            assert!(error.contains(phrase), "{font}: {error}");
        }
    }

    /// By hand: writes the outline `repr` of every glyph of each font `AMS_OUTLINE_REPRS` names (`<font>=<output>` pairs joined by `;`), one glyph a line, for a comparison with fontTools' `DecomposingRecordingPen` over fonts outside the tree.
    #[test]
    #[ignore = "by hand, over fonts outside the tree"]
    fn write_outline_reprs() {
        let Ok(pairs) = std::env::var("AMS_OUTLINE_REPRS") else {
            return;
        };
        for pair in pairs.split(';').filter(|pair| !pair.is_empty()) {
            let (font, output) = pair.split_once('=').expect("<font>=<output>");
            let data = std::fs::read(font).expect("the font reads");
            let lines: Vec<String> = match outlines(&data, &order(&data)) {
                Ok(found) => found
                    .iter()
                    .map(|outline| outline_py(outline).repr().expect("a repr of integers"))
                    .collect(),
                Err(error) => vec![format!("REFUSED {error}")],
            };
            std::fs::write(output, lines.join("\n") + "\n").expect("the output writes");
        }
    }
}
