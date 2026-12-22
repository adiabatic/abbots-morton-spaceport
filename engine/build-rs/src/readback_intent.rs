//! Read-back of the font against the build's intent ([`crate::readback`], whose module docs say what each check establishes): the glyphs the font holds and each one's advance, the cmap's mapping of code points to glyphs, and GDEF's glyph classes, mark attachment classes and mark glyph sets, and past those the ink, the Latin features and the other tables, each held to the build's intent, which is computed from the glyph chain's records and the glyph files apart from the font and its compile. A build's intent is computed from its sources ([`sources`], a read-back request's `intent_sources`) by the compile's rules, stated apart from the compile ([`senior`], [`IntentSources::computed`]), and then read as one a request carries itself (`intent`) is, as the requests of the crate's own tests do ([`IntentSources::intent`]).
//!
//! Each check of the intent reports a divergence per glyph or code point, in glyph order or code point order, and a glyph the build makes that the font lacks after the font's own glyphs, in name order.
//!
//! The sources say more than an intent holds, and a request that carries them is checked for the rest too ([`Details`]): the ink ([`ink`]), what the Latin features do ([`latin`]), and the tables beside the glyphs and the layout ([`face`]), whose module docs give the rules and [`check_details`] the order. Each reads the glyph records as [`senior`] merges and names them.

mod face;
mod ink;
mod latin;
mod senior;
mod sources;

use serde_json::{Map, Value};

use crate::otf::{self, Glyphs, Sym};
use crate::pyjson::{Json, repr_list};
use crate::readback::{Ctx, Font, Plan, fields, glyph, integer, list, mapping};

pub use face::Style;
pub use sources::IntentSources;

/// The fields of the request's `intent`.
pub const INTENT_FIELDS: [&str; 3] = ["advances", "cmap", "glyph_classes"];
/// The highest Unicode code point.
const LAST_CODE_POINT: i64 = 0x10_FFFF;

/// The request's `intent` as it names glyphs: every glyph's advance in font units, the code points the cmap maps with their glyphs in code point order, and each glyph the build gives a GDEF glyph class with its class.
#[derive(Debug)]
pub struct RawIntent {
    pub advances: Vec<(String, u16)>,
    pub cmap: Vec<(u32, String)>,
    pub glyph_classes: Vec<(String, u16)>,
}

/// The intent with its glyphs interned: a glyph the font lacks lies past the glyph order.
#[derive(Debug)]
pub struct Intent {
    pub advances: Vec<(Sym, u16)>,
    pub cmap: Vec<(u32, Sym)>,
    pub glyph_classes: Vec<(Sym, u16)>,
}

/// A mapping's entries, each value an integer from `low` to `high`.
fn bounded(
    map: &Map<String, Value>,
    what: &str,
    low: i64,
    high: i64,
) -> Result<Vec<(String, u16)>, String> {
    map.iter()
        .map(|(name, value)| {
            let held = integer(value, &format!("{what}[{name:?}]"))?;
            if !(low..=high).contains(&held) {
                return Err(format!(
                    "{what}[{name:?}] is {held}, outside {low} to {high}"
                ));
            }
            Ok((name.clone(), u16::try_from(held).expect("bounded by u16")))
        })
        .collect()
}

impl RawIntent {
    /// Reads the request's `intent`, refusing one of another shape: an advance outside 0 to 65,535, a code point past U+10FFFF or listed out of ascending order or twice, and a glyph class outside 1 to 4.
    pub fn parse(value: &Value) -> Result<Self, String> {
        let top = fields(value, "intent", &INTENT_FIELDS)?;
        let advances = bounded(
            mapping(&top["advances"], "intent.advances")?,
            "intent.advances",
            0,
            i64::from(u16::MAX),
        )?;
        let glyph_classes = bounded(
            mapping(&top["glyph_classes"], "intent.glyph_classes")?,
            "intent.glyph_classes",
            1,
            4,
        )?;
        let mut cmap: Vec<(u32, String)> = Vec::new();
        for (at, entry) in list(&top["cmap"], "intent.cmap")?.iter().enumerate() {
            let what = format!("intent.cmap[{at}]");
            let [code, name] = list(entry, &what)? else {
                return Err(format!("{what} is not [code point, glyph]"));
            };
            let code = integer(code, &what)?;
            if !(0..=LAST_CODE_POINT).contains(&code) {
                return Err(format!("{what} names {code}, past U+10FFFF"));
            }
            let code = u32::try_from(code).expect("bounded by U+10FFFF");
            if cmap.last().is_some_and(|(last, _)| *last >= code) {
                return Err(format!(
                    "{what} names U+{code:04X} out of ascending order or twice"
                ));
            }
            let name = name
                .as_str()
                .ok_or_else(|| format!("{what}'s glyph is not a string"))?;
            cmap.push((code, name.to_owned()));
        }
        Ok(Self {
            advances,
            cmap,
            glyph_classes,
        })
    }

    /// The intent with its glyphs interned into `glyphs`, refusing a name past U+00FF as the plan's are.
    pub fn intern(&self, glyphs: &mut Glyphs) -> Result<Intent, String> {
        let mut name =
            |text: &str, what: &str| glyph(&Value::String(text.to_owned()), what, glyphs);
        Ok(Intent {
            advances: self
                .advances
                .iter()
                .map(|(text, advance)| Ok((name(text, "intent.advances")?, *advance)))
                .collect::<Result<_, String>>()?,
            cmap: self
                .cmap
                .iter()
                .map(|(code, text)| Ok((*code, name(text, "intent.cmap")?)))
                .collect::<Result<_, String>>()?,
            glyph_classes: self
                .glyph_classes
                .iter()
                .map(|(text, class)| Ok((name(text, "intent.glyph_classes")?, *class)))
                .collect::<Result<_, String>>()?,
        })
    }
}

/// What a build's sources say of its fonts beyond the intent a request carries: each glyph's ink and left side bearing ([`ink`]), what the Latin features do ([`latin`]), and what the tables beside the glyphs and the layout hold ([`face`]).
#[derive(Debug)]
pub struct Details {
    drawings: Vec<ink::Drawing>,
    latin: latin::Latin,
    face: face::Face,
}

/// What the sources give: the intent in the form a request's `intent` carries one, not yet read as one is, and the details.
#[derive(Debug)]
pub struct Computed {
    pub document: Value,
    pub details: Details,
}

impl IntentSources {
    /// The intent and the details computed from these sources: the glyph-name map and, for the whole Senior, the glyph files are read ([`sources`]) and the rules applied ([`senior::senior`], [`ink::drawings`], [`latin::latin`], [`face::face`]). An error is the message `readback.FontSourceError` carries.
    pub fn computed(&self) -> Result<Computed, String> {
        let glyph_files = self
            .glyph_files
            .as_deref()
            .map(sources::read_sources)
            .transpose()?;
        let names = sources::read_glyph_names(&self.glyph_names)?;
        let files = glyph_files.as_ref();
        let (computed, details) = senior::senior_with(
            &self.glyphs,
            files,
            &names,
            &self.rune_codepoints,
            &self.root,
            |laid| {
                let drawings = ink::drawings(laid);
                Details {
                    latin: latin::latin(
                        laid,
                        files.into_iter().flat_map(|files| files.kerning.iter()),
                    ),
                    face: face::face(laid, &drawings, files.map(|files| &files.metadata)),
                    drawings,
                }
            },
        )?;
        Ok(Computed {
            document: computed.document(),
            details,
        })
    }
}

impl Computed {
    /// The intent read as a given intent is ([`RawIntent::parse`]), so what a given intent is refused for, this one is.
    pub fn intent(&self) -> Result<RawIntent, String> {
        RawIntent::parse(&self.document)
    }
}

/// Holds the font, `regular`, and Bold, when the build writes one, to the details of the build's intent, `sequences` whether the build has a variation sequence; returns what was checked, by the names the report's `checked` gives them.
pub fn check_details(
    ctx: &mut Ctx,
    font: &Font<'_>,
    plan: &Plan,
    regular: &Style<'_, '_>,
    bold: Option<&Style<'_, '_>>,
    details: &Details,
    sequences: bool,
) -> Result<Vec<(String, Json)>, String> {
    let ink = ink::check(ctx, font, &details.drawings)?;
    let latin = latin::check(ctx, font, plan, &details.latin)?;
    let max_context = face::max_context(&[font.gsub.as_ref(), font.gpos.as_ref()]);
    let mut tables = Vec::new();
    for style in [Some(regular), bold].into_iter().flatten() {
        ink::check_bearings(ctx, style.name, &style.tables.bearings, &details.drawings);
        let compared = face::check(ctx, style, &details.face, max_context, sequences)?;
        tables.push((style.name.to_lowercase(), compared));
    }
    Ok(vec![
        ("ink".to_owned(), ink),
        ("latin".to_owned(), latin),
        ("table_values".to_owned(), Json::Object(tables)),
    ])
}

impl RawIntent {
    /// The intent as a request's `intent` carries one, its mappings in this intent's order.
    pub fn document(&self) -> Json {
        let counted = |held: &[(String, u16)]| {
            Json::Object(
                held.iter()
                    .map(|(name, value)| (name.clone(), Json::Int(i64::from(*value))))
                    .collect(),
            )
        };
        Json::Object(vec![
            ("advances".to_owned(), counted(&self.advances)),
            (
                "cmap".to_owned(),
                Json::List(
                    self.cmap
                        .iter()
                        .map(|(code, name)| {
                            Json::List(vec![Json::Int(i64::from(*code)), Json::str(name)])
                        })
                        .collect(),
                ),
            ),
            ("glyph_classes".to_owned(), counted(&self.glyph_classes)),
        ])
    }
}

/// The font holds exactly the glyphs the build makes, each with the advance it intends, read from `hmtx` through `hhea`'s count of long metrics as a shaper reads it; returns how many glyphs the build makes.
pub fn check_glyphs(ctx: &mut Ctx, advances: &[u16], intent: &Intent) -> Json {
    let order = ctx.glyphs.order_len();
    let mut wanted: Vec<Option<u16>> = vec![None; order];
    let mut lacking: Vec<Sym> = Vec::new();
    for (glyph, advance) in &intent.advances {
        match wanted.get_mut(*glyph as usize) {
            Some(slot) => *slot = Some(*advance),
            None => lacking.push(*glyph),
        }
    }
    for (gid, want) in wanted.iter().enumerate() {
        let glyph = Sym::try_from(gid).expect("a glyph id fits u32");
        let name = ctx.name(glyph).to_owned();
        match want {
            None => ctx.diverge(format!(
                "glyphs: the font holds {name}, which the build does not make"
            )),
            Some(want) if advances[gid] != *want => ctx.diverge(format!(
                "advance: {name} advances {} in hmtx, where the build intends {want}",
                advances[gid]
            )),
            Some(_) => {}
        }
    }
    for glyph in ctx.sorted(lacking) {
        let name = ctx.name(glyph).to_owned();
        ctx.diverge(format!(
            "glyphs: the font lacks {name}, which the build makes"
        ));
    }
    Json::count(intent.advances.len())
}

/// The cmap maps exactly the code points the build maps, each to the glyph it intends; returns how many code points the build maps. The reader holds every subtable a shaper may choose to the one read here (the full Windows subtable, or the BMP one when the font holds none), so this holds them all; a character mapped to glyph 0 is mapped to no glyph, as a shaper takes it.
pub fn check_cmap(ctx: &mut Ctx, cmap: &otf::CmapRead, intent: &Intent) -> Json {
    let stage = "cmap";
    let Some(mapped) = &cmap.mapping else {
        if !intent.cmap.is_empty() {
            ctx.diverge(format!(
                "{stage}: the font holds no Unicode subtable, where the build maps {} code point(s)",
                intent.cmap.len()
            ));
        }
        return Json::count(intent.cmap.len());
    };
    let have: Vec<(u32, Sym)> = mapped
        .iter()
        .copied()
        .filter(|(_, glyph)| *glyph != 0)
        .collect();
    let want = &intent.cmap;
    let (mut one, mut other) = (0, 0);
    while one < have.len() || other < want.len() {
        let held = have.get(one).copied();
        let meant = want.get(other).copied();
        match (held, meant) {
            (Some((code, glyph)), Some((wanted_code, wanted))) if code == wanted_code => {
                if glyph != wanted {
                    let (name, wanted) = (ctx.name(glyph), ctx.name(wanted));
                    let line = format!(
                        "{stage}: U+{code:04X} maps to {name}, where the build maps it to {wanted}"
                    );
                    ctx.diverge(line);
                }
                one += 1;
                other += 1;
            }
            (Some((code, glyph)), meant)
                if meant.is_none_or(|(wanted_code, _)| code < wanted_code) =>
            {
                let line = format!(
                    "{stage}: U+{code:04X} maps to {}, where the build maps it to no glyph",
                    ctx.name(glyph)
                );
                ctx.diverge(line);
                one += 1;
            }
            (_, Some((code, wanted))) => {
                let line = format!(
                    "{stage}: U+{code:04X} maps to no glyph, where the build maps it to {}",
                    ctx.name(wanted)
                );
                ctx.diverge(line);
                other += 1;
            }
            (_, None) => unreachable!("the loop runs while either list has an entry"),
        }
    }
    Json::count(want.len())
}

/// A GDEF glyph class's name.
fn class_name(class: u16) -> &'static str {
    match class {
        1 => "base",
        2 => "ligature",
        3 => "mark",
        4 => "component",
        _ => "undefined",
    }
}

/// GDEF gives every glyph of the font the glyph class the build intends, the font lacks no glyph the build classes, and GDEF holds no mark attachment class and no mark glyph set, which the build declares none of (every lookup's flag is 0, which the lookup-flag checks hold); returns how many glyphs the build classes.
pub fn check_gdef(ctx: &mut Ctx, gdef: Option<&otf::Gdef>, intent: &Intent) -> Json {
    let stage = "GDEF";
    let order = ctx.glyphs.order_len();
    let classed = intent.glyph_classes.len();
    let mut wanted = vec![0u16; order];
    let mut lacking: Vec<(Sym, u16)> = Vec::new();
    for (glyph, class) in &intent.glyph_classes {
        match wanted.get_mut(*glyph as usize) {
            Some(slot) => *slot = *class,
            None => lacking.push((*glyph, *class)),
        }
    }
    match gdef.map(|table| table.glyph_classes.as_ref()) {
        None if classed > 0 => ctx.diverge(format!(
            "{stage}: the font carries no GDEF table, where the build classes {classed} glyph(s)"
        )),
        Some(None) if classed > 0 => ctx.diverge(format!(
            "{stage}: the font's GDEF carries no glyph class definition, where the build classes {classed} glyph(s)"
        )),
        None | Some(None) => {}
        Some(Some(definition)) => {
            let mut held = vec![0u16; order];
            for (glyph, class) in &definition.0 {
                held[*glyph as usize] = *class;
            }
            for (gid, (have, want)) in held.iter().zip(&wanted).enumerate() {
                if have == want {
                    continue;
                }
                let name = ctx.name(Sym::try_from(gid).expect("a glyph id fits u32"));
                let have = match have {
                    0 => "no glyph class".to_owned(),
                    class => format!("glyph class {class} ({})", class_name(*class)),
                };
                let want = match want {
                    0 => "no class".to_owned(),
                    class => format!("class {class} ({})", class_name(*class)),
                };
                let line = format!("{stage}: {name} has {have}, where the build gives it {want}");
                ctx.diverge(line);
            }
        }
    }
    lacking.sort_by_key(|(glyph, _)| ctx.name(*glyph).to_owned());
    for (glyph, class) in lacking {
        let line = format!(
            "{stage}: the font lacks {}, which the build gives class {class} ({})",
            ctx.name(glyph),
            class_name(class)
        );
        ctx.diverge(line);
    }
    if let Some(table) = gdef {
        for (glyph, class) in &table.mark_attachment.0 {
            let line = format!(
                "{stage}: {} has mark attachment class {class}, where the build declares no mark attachment class",
                ctx.name(*glyph)
            );
            ctx.diverge(line);
        }
        for (index, set) in table.mark_sets.iter().enumerate() {
            let names: Vec<&str> = ctx
                .sorted(set.iter().copied())
                .into_iter()
                .take(5)
                .map(|glyph| ctx.name(glyph))
                .collect();
            let line = format!(
                "{stage}: mark glyph set {index} holds {} glyph(s), {}, where the build declares no mark glyph set",
                set.len(),
                repr_list(&names)
            );
            ctx.diverge(line);
        }
    }
    Json::count(classed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::readback::Sets;

    fn ctx(order: &[&str]) -> Ctx {
        let glyphs = Glyphs::new(order.iter().map(|name| (*name).to_owned()).collect()).unwrap();
        let mut sets = Sets::default();
        let all = sets.intern((0..u32::try_from(order.len()).unwrap()).collect());
        Ctx::new(glyphs, sets, all)
    }

    fn intent(ctx: &mut Ctx, value: Value) -> Intent {
        RawIntent::parse(&value)
            .unwrap()
            .intern(&mut ctx.glyphs)
            .unwrap()
    }

    /// The intent is read strictly: a missing field, an advance past 16 bits, a class outside 1 to 4, and a code point out of order are refused.
    #[test]
    fn the_intent_reads_strictly() {
        let good = serde_json::json!({"advances": {"a": 350}, "cmap": [[97, "a"], [98, "b"]], "glyph_classes": {"a": 3}});
        let raw = RawIntent::parse(&good).unwrap();
        assert_eq!(raw.cmap, [(97, "a".to_owned()), (98, "b".to_owned())]);
        for (field, value, phrase) in [
            (
                "advances",
                serde_json::json!({"a": 70_000}),
                "outside 0 to 65535",
            ),
            (
                "glyph_classes",
                serde_json::json!({"a": 5}),
                "outside 1 to 4",
            ),
            (
                "cmap",
                serde_json::json!([[98, "b"], [97, "a"]]),
                "names U+0061 out of ascending order or twice",
            ),
            (
                "cmap",
                serde_json::json!([[0x11_0000, "a"]]),
                "past U+10FFFF",
            ),
        ] {
            let mut bad = good.clone();
            bad[field] = value;
            let error = RawIntent::parse(&bad).unwrap_err();
            assert!(error.contains(phrase), "{field}: {error}");
        }
        let mut short = good;
        short.as_object_mut().unwrap().remove("cmap");
        assert!(
            RawIntent::parse(&short)
                .unwrap_err()
                .contains("holds the fields")
        );
    }

    /// The cmap check walks both mappings in code point order: a remapped, an extra and a missing code point each give their line, and glyph 0 counts as no glyph.
    #[test]
    fn the_cmap_reports_each_code_point_that_differs() {
        let mut ctx = ctx(&[".notdef", "space", "a", "b", "c"]);
        let intent = intent(
            &mut ctx,
            serde_json::json!({"advances": {}, "cmap": [[32, "space"], [97, "a"], [98, "b"], [100, "d"]], "glyph_classes": {}}),
        );
        let font_cmap = otf::CmapRead {
            mapping: Some(vec![(32, 1), (97, 3), (99, 4), (101, 0)]),
            ..otf::CmapRead::default()
        };
        check_cmap(&mut ctx, &font_cmap, &intent);
        assert_eq!(
            ctx.divergences,
            [
                "cmap: U+0061 maps to b, where the build maps it to a",
                "cmap: U+0062 maps to no glyph, where the build maps it to b",
                "cmap: U+0063 maps to c, where the build maps it to no glyph",
                "cmap: U+0064 maps to no glyph, where the build maps it to d",
            ]
        );
        ctx.divergences.clear();
        check_cmap(&mut ctx, &otf::CmapRead::default(), &intent);
        assert_eq!(
            ctx.divergences,
            ["cmap: the font holds no Unicode subtable, where the build maps 4 code point(s)"]
        );
    }

    /// An advance that differs, a glyph the font holds that the build does not make, and one the build makes that the font lacks each give their line.
    #[test]
    fn the_glyphs_and_advances_are_the_build_s() {
        let mut ctx = ctx(&[".notdef", "space", "a", "extra"]);
        let intent = intent(
            &mut ctx,
            serde_json::json!({"advances": {".notdef": 350, "space": 350, "a": 300, "lost": 200}, "cmap": [], "glyph_classes": {}}),
        );
        check_glyphs(&mut ctx, &[350, 350, 350, 100], &intent);
        assert_eq!(
            ctx.divergences,
            [
                "advance: a advances 350 in hmtx, where the build intends 300",
                "glyphs: the font holds extra, which the build does not make",
                "glyphs: the font lacks lost, which the build makes",
            ]
        );
    }

    /// A glyph class changed in each direction, a missing GDEF, a mark attachment class and a mark glyph set each give their line.
    #[test]
    fn gdef_gives_each_glyph_the_build_s_class() {
        let mut ctx = ctx(&[".notdef", "a", "acute", "qsPea"]);
        let intent = intent(
            &mut ctx,
            serde_json::json!({"advances": {}, "cmap": [], "glyph_classes": {"a": 1, "acute": 3, "grave": 3}}),
        );
        let table = otf::Gdef {
            glyph_classes: Some(otf::ClassDef(vec![(2, 1), (3, 3)])),
            mark_attachment: otf::ClassDef(vec![(2, 1)]),
            mark_sets: vec![vec![2]],
        };
        check_gdef(&mut ctx, Some(&table), &intent);
        assert_eq!(
            ctx.divergences,
            [
                "GDEF: a has no glyph class, where the build gives it class 1 (base)",
                "GDEF: acute has glyph class 1 (base), where the build gives it class 3 (mark)",
                "GDEF: qsPea has glyph class 3 (mark), where the build gives it no class",
                "GDEF: the font lacks grave, which the build gives class 3 (mark)",
                "GDEF: acute has mark attachment class 1, where the build declares no mark attachment class",
                "GDEF: mark glyph set 0 holds 1 glyph(s), ['acute'], where the build declares no mark glyph set",
            ]
        );
        ctx.divergences.clear();
        check_gdef(&mut ctx, None, &intent);
        let no_classes = otf::Gdef::default();
        check_gdef(&mut ctx, Some(&no_classes), &intent);
        assert_eq!(
            ctx.divergences,
            [
                "GDEF: the font carries no GDEF table, where the build classes 3 glyph(s)",
                "GDEF: the font lacks grave, which the build gives class 3 (mark)",
                "GDEF: the font's GDEF carries no glyph class definition, where the build classes 3 glyph(s)",
                "GDEF: the font lacks grave, which the build gives class 3 (mark)",
            ]
        );
    }
}
