//! The glyph order of a font the compile reads, Departure Mono ([`crate::departure`]) or a font a kern recompile splices into ([`crate::kern_compile`]): each glyph's name from the `CFF ` table's charset, through read-fonts. Read-back reads a compiled font through its own reader ([`crate::cff`]) and shares nothing with this.

use read_fonts::FontRef;
use read_fonts::ps::cff::CffFontRef;
use read_fonts::types::{GlyphId, Tag};

/// The font's glyph names in glyph order, refused when the font has no `CFF ` table or no charset, a glyph has no name or a name that is not UTF-8, or two glyphs share a name.
pub fn glyph_names(font: &FontRef) -> Result<Vec<String>, String> {
    let data = font
        .table_data(Tag::new(b"CFF "))
        .ok_or("the font has no `CFF ` table")?;
    let cff =
        CffFontRef::new_cff(data.as_bytes(), 0, None).map_err(|error| format!("CFF: {error:?}"))?;
    let charset = cff.charset().ok_or("CFF: the font has no charset")?;
    let count = cff.num_glyphs();
    let mut names = Vec::with_capacity(count as usize);
    let mut seen = std::collections::HashSet::new();
    for gid in 0..count {
        let name = charset
            .string_id(GlyphId::new(gid))
            .and_then(|sid| cff.string(sid))
            .and_then(|bytes| std::str::from_utf8(bytes).ok())
            .ok_or_else(|| format!("CFF: glyph {gid} has no name"))?;
        if !seen.insert(name) {
            return Err(format!("CFF: two glyphs are named {name}"));
        }
        names.push(name.to_owned());
    }
    Ok(names)
}
