//! The Latin features of a proportional font, as feature text: the `kern`, `ccmp` and `mark` features the glyph files' records give ([`kern_fea`], [`ccmp_fea`] and [`mark_fea`], joined by [`latin_fea`]), and the feature file a font compiles, those features and then the caller's Quikscript feature code ([`assemble`]), which the `.fea` sidecar beside a font holds; [`crate::layout`] compiles it.
//!
//! Every generator reads the font's records as the proportional fonts hold them ([`crate::assembly::proportional_records`]), in their order, and a pixel's size in font units.
//!
//! # `kern`
//!
//! Written when the font has a Latin kern rule: `feature kern {`, one lookup `kern_<rule>` for each rule in the rules' order, and `} kern;`. A rule kerns its left glyphs before its right glyphs by `value` pixels, each side a class of glyph names sorted by code point:
//!
//! - the left glyphs are those `left_family` names (every glyph whose name is a listed name or starts with one and a `.`), else those `left_stance` names the same way, else the glyphs `left` lists as written, else every glyph that does not carry the rule's name in its record's `kerning` list; less those `except_left` names by prefix;
//! - the right glyphs are those whose name ends in `.` and `right_group`, else those `right_family` names, else those `right_stance` names, else the glyphs `right` lists; less those `except_right` names, unless the rule has a `right_group`.
//!
//! A rule with no glyph on a side, because its list is empty or its exceptions take every glyph, writes no lookup. A rule that names no right side at all is refused, and one whose value in font units does not fit 16 bits, and so is a name that reaches nothing, which would leave a kern out of the font, or put one in, without a word:
//!
//! - a glyph a `left` or `right` list names that the font does not hold;
//! - a name in `left_family`, `right_family`, `left_stance` or `right_stance` that no glyph of the font has or starts with, and a `right_group` no glyph's name ends in;
//! - a name in `except_left` or `except_right` that no glyph of the font has or starts with, unless it starts with `qs`: which Quikscript glyphs a font holds depends on the font and on the alphabet it is built from, and a rule with no left selector kerns them all, so an exception may name one this font lacks;
//! - a name in a glyph record's `kerning` list that is no rule's.
//!
//! # `ccmp`
//!
//! Written when the font has a top combining mark (a record with `is_mark` whose `y_offset` is not negative) and a dotted letter with its dotless form (`i` with `dotlessi`, `j` with `dotlessj`): the class `@top_marks` and, for each such letter, a lookup that substitutes the dotless form before a top mark.
//!
//! # `mark`
//!
//! Written when the font has a combining mark and a base glyph with an anchor. A mark's anchor is at x = 0, since its ink is centered on the origin, and at the bottom of its bitmap for a top mark (`y_offset` pixels) or the top of it for a bottom mark (`y_offset` plus its rows). A base's anchor is at half its advance (its `advance_width`, or its bitmap's width plus two pixels; a record with neither has no anchor), moved by `top_mark_x` or `bottom_mark_x` pixels, at `top_mark_y` or `bottom_mark_y` pixels. A mark with adjustments (`base_x_adjust` and `base_y_adjust`, each overridden base by base by `mark_base_x_adjust` and `mark_base_y_adjust`) has a mark class and a lookup of its own, in which each base's anchor is moved by the mark's adjustment for it, truncated toward zero to a whole unit; the others share `@mark_top` and `@mark_bottom` and the lookups `mark_top` and `mark_bottom`.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt::Write as _;

use ams_spec::ordered::OrderedMap;

use crate::font_data::{GlyphDef, KernRule};

/// Whether `glyph` is `prefix` or a suffixed form of it (`a.alt` of `a`).
fn matches_prefix(glyph: &str, prefix: &str) -> bool {
    glyph
        .strip_prefix(prefix)
        .is_some_and(|rest| rest.is_empty() || rest.starts_with('.'))
}

/// Refuses the first name in the selectors and exceptions of the rule `tag` that reaches no glyph of the font, as the module docs' first section says.
fn check_selectors(
    tag: &str,
    rule: &KernRule,
    glyphs: &OrderedMap<GlyphDef>,
) -> Result<(), String> {
    for (field, names) in [("left", &rule.left), ("right", &rule.right)] {
        if let Some(name) = names
            .iter()
            .flatten()
            .find(|name| !glyphs.contains_key(name))
        {
            return Err(format!(
                "the Latin kern rule {tag} names the glyph {name} in its `{field}`, and the font has no glyph of that name"
            ));
        }
    }
    let reached = |prefix: &str| glyphs.keys().any(|glyph| matches_prefix(glyph, prefix));
    for (field, names, runes_vary) in [
        ("left_family", &rule.left_family, false),
        ("right_family", &rule.right_family, false),
        ("left_stance", &rule.left_stance, false),
        ("right_stance", &rule.right_stance, false),
        ("except_left", &rule.except_left, true),
        ("except_right", &rule.except_right, true),
    ] {
        if let Some(name) = names
            .iter()
            .flatten()
            .find(|name| !(reached(name) || runes_vary && name.starts_with("qs")))
        {
            return Err(format!(
                "the Latin kern rule {tag} names {name} in its `{field}`, and the font has no glyph of that name, with a suffix or without"
            ));
        }
    }
    if let Some(group) = &rule.right_group
        && !glyphs
            .keys()
            .any(|glyph| glyph.ends_with(&format!(".{group}")))
    {
        return Err(format!(
            "the Latin kern rule {tag} names the `right_group` {group}, and no glyph of the font has a name that ends in .{group}"
        ));
    }
    Ok(())
}

/// Refuses the first name in a record's `kerning` list that no rule of `kerning` has.
fn check_carried(
    kerning: Option<&OrderedMap<KernRule>>,
    glyphs: &OrderedMap<GlyphDef>,
) -> Result<(), String> {
    for (glyph, record) in glyphs.iter() {
        if let Some(name) = record
            .kerning
            .iter()
            .find(|name| !kerning.is_some_and(|kerning| kerning.contains_key(name)))
        {
            return Err(format!(
                "the glyph {glyph} names {name} in its `kerning`, and there is no Latin kern rule of that name"
            ));
        }
    }
    Ok(())
}

/// The `kern` feature (the module docs' first section), or an error for a rule the docs say is refused.
pub fn kern_fea(
    kerning: &OrderedMap<KernRule>,
    glyphs: &OrderedMap<GlyphDef>,
    pixel: i64,
) -> Result<String, String> {
    let expand = |prefixes: &[String]| -> Vec<&str> {
        glyphs
            .keys()
            .filter(|glyph| prefixes.iter().any(|prefix| matches_prefix(glyph, prefix)))
            .collect()
    };
    let mut carriers: HashMap<&str, HashSet<&str>> = HashMap::new();
    for (name, glyph) in glyphs.iter() {
        for rule in &glyph.kerning {
            carriers.entry(rule.as_str()).or_default().insert(name);
        }
    }
    let mut lines = vec!["feature kern {".to_owned()];
    for (tag, rule) in kerning.iter() {
        check_selectors(tag, rule, glyphs)?;
        let mut left: Vec<&str> = if let Some(families) = &rule.left_family {
            expand(families)
        } else if let Some(stances) = &rule.left_stance {
            expand(stances)
        } else if let Some(names) = &rule.left {
            names.iter().map(String::as_str).collect()
        } else {
            let excluded = carriers.get(tag);
            glyphs
                .keys()
                .filter(|glyph| excluded.is_none_or(|excluded| !excluded.contains(glyph)))
                .collect()
        };
        if let Some(excepted) = &rule.except_left {
            left.retain(|glyph| !excepted.iter().any(|prefix| matches_prefix(glyph, prefix)));
        }
        if left.is_empty() {
            continue;
        }
        let mut right: Vec<&str> = if let Some(group) = &rule.right_group {
            let suffix = format!(".{group}");
            glyphs
                .keys()
                .filter(|glyph| glyph.ends_with(&suffix))
                .collect()
        } else if let Some(families) = &rule.right_family {
            expand(families)
        } else if let Some(stances) = &rule.right_stance {
            expand(stances)
        } else if let Some(names) = &rule.right {
            names.iter().map(String::as_str).collect()
        } else {
            return Err(format!(
                "the Latin kern rule {tag} names no right side: it holds none of `right_group`, `right_family`, `right_stance` and `right`"
            ));
        };
        if let (Some(excepted), None) = (&rule.except_right, &rule.right_group) {
            right.retain(|glyph| !excepted.iter().any(|prefix| matches_prefix(glyph, prefix)));
        }
        if right.is_empty() {
            continue;
        }
        left.sort_unstable();
        right.sort_unstable();
        let value = rule
            .value
            .checked_mul(pixel)
            .filter(|value| i16::try_from(*value).is_ok())
            .ok_or_else(|| {
                format!(
                    "the Latin kern rule {tag} kerns by {} pixels of {pixel} units, past the 16-bit field a kern value goes in",
                    rule.value
                )
            })?;
        lines.push(format!("    lookup kern_{tag} {{"));
        lines.push(format!(
            "        pos [{}] [{}] {};",
            left.join(" "),
            right.join(" "),
            value
        ));
        lines.push(format!("    }} kern_{tag};"));
    }
    lines.push("} kern;".to_owned());
    Ok(lines.join("\n"))
}

/// The `ccmp` feature (the module docs' second section), or `None` when the font has no top mark or no dotted letter with its dotless form.
pub fn ccmp_fea(glyphs: &OrderedMap<GlyphDef>) -> Option<String> {
    let top_marks: BTreeSet<&str> = glyphs
        .iter()
        .filter(|(_, glyph)| glyph.is_mark && glyph.y_offset.unwrap_or(0) >= 0)
        .map(|(name, _)| name)
        .collect();
    if top_marks.is_empty() {
        return None;
    }
    let substitutions: Vec<(&str, &str)> = [("i", "dotlessi"), ("j", "dotlessj")]
        .into_iter()
        .filter(|(base, dotless)| glyphs.contains_key(base) && glyphs.contains_key(dotless))
        .collect();
    if substitutions.is_empty() {
        return None;
    }
    let mut out = String::from("feature ccmp {\n");
    let marks: Vec<&str> = top_marks.into_iter().collect();
    let _ = writeln!(out, "    @top_marks = [{}];", marks.join(" "));
    for (base, dotless) in substitutions {
        let _ = write!(
            out,
            "\n    lookup ccmp_{base}_before_top_marks {{\n        sub {base}' @top_marks by {dotless};\n    }} ccmp_{base}_before_top_marks;\n"
        );
    }
    out.push_str("} ccmp;");
    Some(out)
}

/// A mark's adjustments by base glyph, in pixels: `base` overridden base by base by `overrides`, or `None` when neither holds an entry.
fn adjustments(
    base: Option<&Vec<(String, i64)>>,
    overrides: Option<&Vec<(String, f64)>>,
) -> Option<HashMap<String, f64>> {
    let base = base.filter(|entries| !entries.is_empty());
    let overrides = overrides.filter(|entries| !entries.is_empty());
    if base.is_none() && overrides.is_none() {
        return None;
    }
    let mut merged: HashMap<String, f64> = HashMap::new();
    for (name, pixels) in base.into_iter().flatten() {
        merged.insert(name.clone(), *pixels as f64);
    }
    for (name, pixels) in overrides.into_iter().flatten() {
        merged.insert(name.clone(), *pixels);
    }
    Some(merged)
}

/// A mark with adjustments: its anchor's y, whether it is a top mark, and its adjustments by base glyph on each axis.
struct AdjustedMark {
    anchor_y: i64,
    top: bool,
    x: HashMap<String, f64>,
    y: HashMap<String, f64>,
}

/// The `mark` feature (the module docs' third section), or `None` when the font has no combining mark or no base with an anchor.
pub fn mark_fea(glyphs: &OrderedMap<GlyphDef>, pixel: i64) -> Option<String> {
    let mut top_marks: BTreeMap<&str, i64> = BTreeMap::new();
    let mut bottom_marks: BTreeMap<&str, i64> = BTreeMap::new();
    let mut adjusted: BTreeMap<&str, AdjustedMark> = BTreeMap::new();
    for (name, glyph) in glyphs.iter().filter(|(_, glyph)| glyph.is_mark) {
        let y_offset = glyph.y_offset.unwrap_or(0);
        let x = adjustments(
            glyph.base_x_adjust.as_ref(),
            glyph.mark_base_x_adjust.as_ref(),
        );
        let y = adjustments(
            glyph.base_y_adjust.as_ref(),
            glyph.mark_base_y_adjust.as_ref(),
        );
        let top = y_offset >= 0;
        let anchor_y = if top {
            y_offset * pixel
        } else {
            (y_offset + glyph.rows().len() as i64) * pixel
        };
        if x.is_some() || y.is_some() {
            adjusted.insert(
                name,
                AdjustedMark {
                    anchor_y,
                    top,
                    x: x.unwrap_or_default(),
                    y: y.unwrap_or_default(),
                },
            );
        } else if top {
            top_marks.insert(name, anchor_y);
        } else {
            bottom_marks.insert(name, anchor_y);
        }
    }
    if top_marks.is_empty() && bottom_marks.is_empty() && adjusted.is_empty() {
        return None;
    }

    let mut top_bases: BTreeMap<&str, (i64, i64)> = BTreeMap::new();
    let mut bottom_bases: BTreeMap<&str, (i64, i64)> = BTreeMap::new();
    for (name, glyph) in glyphs.iter().filter(|(_, glyph)| !glyph.is_mark) {
        let advance = match glyph.advance_width {
            Some(width) => width * pixel,
            None => {
                let rows = glyph.rows();
                if rows.is_empty() {
                    continue;
                }
                let columns = rows
                    .iter()
                    .map(|row| row.chars().count())
                    .max()
                    .unwrap_or(0);
                (columns as i64 + 2) * pixel
            }
        };
        let center = advance.div_euclid(2);
        if let Some(y) = glyph.top_mark_y {
            let x = center + glyph.top_mark_x.unwrap_or(0) * pixel;
            top_bases.insert(name, (x, y * pixel));
        }
        if let Some(y) = glyph.bottom_mark_y {
            let x = center + glyph.bottom_mark_x.unwrap_or(0) * pixel;
            bottom_bases.insert(name, (x, y * pixel));
        }
    }
    if top_bases.is_empty() && bottom_bases.is_empty() {
        return None;
    }

    let mut lines = vec!["feature mark {".to_owned()];
    for (name, y) in &top_marks {
        lines.push(format!("    markClass {name} <anchor 0 {y}> @mark_top;"));
    }
    for (name, y) in &bottom_marks {
        lines.push(format!("    markClass {name} <anchor 0 {y}> @mark_bottom;"));
    }
    for (name, mark) in &adjusted {
        lines.push(format!(
            "    markClass {name} <anchor 0 {}> @mark_{name};",
            mark.anchor_y
        ));
    }
    for (marks, bases, lookup) in [
        (&top_marks, &top_bases, "mark_top"),
        (&bottom_marks, &bottom_bases, "mark_bottom"),
    ] {
        if marks.is_empty() || bases.is_empty() {
            continue;
        }
        lines.push(String::new());
        lines.push(format!("    lookup {lookup} {{"));
        for (name, (x, y)) in bases {
            lines.push(format!(
                "        pos base {name} <anchor {x} {y}> mark @{lookup};"
            ));
        }
        lines.push(format!("    }} {lookup};"));
    }
    for (mark_name, mark) in &adjusted {
        let bases = if mark.top { &top_bases } else { &bottom_bases };
        if bases.is_empty() {
            continue;
        }
        lines.push(String::new());
        lines.push(format!("    lookup mark_{mark_name} {{"));
        for (name, (x, y)) in bases {
            let moved = |at: i64, by: &HashMap<String, f64>| -> i64 {
                let pixels = by.get(*name).copied().unwrap_or(0.0);
                (at as f64 + pixels * pixel as f64).trunc() as i64
            };
            lines.push(format!(
                "        pos base {name} <anchor {} {}> mark @mark_{mark_name};",
                moved(*x, &mark.x),
                moved(*y, &mark.y)
            ));
        }
        lines.push(format!("    }} mark_{mark_name};"));
    }
    lines.push("} mark;".to_owned());
    Some(lines.join("\n"))
}

/// The Latin features of a font: `kern` when the font has a Latin kern rule, then `ccmp`, then `mark`, a blank line between two, and an empty text when the records give none; or an error for a rule or a name the module docs say is refused.
pub fn latin_fea(
    glyphs: &OrderedMap<GlyphDef>,
    kerning: Option<&OrderedMap<KernRule>>,
    pixel: i64,
) -> Result<String, String> {
    check_carried(kerning, glyphs)?;
    let mut parts: Vec<String> = Vec::new();
    if let Some(kerning) = kerning.filter(|kerning| !kerning.is_empty()) {
        parts.push(kern_fea(kerning, glyphs, pixel)?);
    }
    parts.extend(ccmp_fea(glyphs));
    parts.extend(mark_fea(glyphs, pixel));
    Ok(parts.join("\n\n"))
}

/// The feature file a font compiles: the Latin features, a blank line, and the Quikscript feature code, a part that is empty left out, or `None` when both are.
pub fn assemble(latin: &str, quikscript: Option<&str>) -> Option<String> {
    let parts: Vec<&str> = [Some(latin), quikscript]
        .into_iter()
        .flatten()
        .filter(|part| !part.is_empty())
        .collect();
    (!parts.is_empty()).then(|| parts.join("\n\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::font_data::parse_glyph_file;

    /// The records of one glyph file's text, as the proportional fonts hold them, and its kern rules.
    fn store(text: &str) -> (OrderedMap<GlyphDef>, OrderedMap<KernRule>) {
        let file = parse_glyph_file(text, 0).unwrap();
        (
            crate::assembly::proportional_records(&file.glyphs),
            file.kerning,
        )
    }

    const LETTERS: &str = "glyphs:\n  a:\n    bitmap: [\"###\"]\n    top_mark_y: 6\n    bottom_mark_y: -1\n  f:\n    bitmap: [\"##\"]\n  f.alt:\n    bitmap: [\"##\"]\n  i:\n    bitmap: [\"#\"]\n    top_mark_y: 7\n    top_mark_x: 1\n  j:\n    kerning: [space-for-j]\n    bitmap: [\"##\"]\n  j.sc:\n    bitmap: [\"##\"]\n  dotlessi:\n    bitmap: [\"#\"]\n  o.sc:\n    advance_width: 5\n    bottom_mark_y: -2\n    bottom_mark_x: -1\n  uni0300:\n    is_mark: true\n    y_offset: 7\n    bitmap: [\"#\", \"#\"]\n  uni0301:\n    is_mark: true\n    y_offset: 7\n    bitmap: [\"#\"]\n    base_y_adjust:\n      a: 1\n    mark_base_x_adjust:\n      i: -0.5\n      a: 0.25\n  uni0323:\n    is_mark: true\n    y_offset: -3\n    bitmap: [\"#\", \"#\"]\n";

    #[test]
    fn a_kern_rule_writes_one_lookup_of_two_sorted_classes() {
        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  space-for-j:\n    right: [j]\n    value: -1\n  f-family:\n    left_family: [f]\n    right_group: sc\n    except_right: [j]\n    value: 2\n  stance:\n    left_stance: [j, a]\n    except_left: [j.sc]\n    right_family: [j, f]\n    except_right: [f.alt]\n    value: -3\n  none-left:\n    left: []\n    right: [a]\n    value: 1\n  none-right:\n    left: [a]\n    right_family: [f]\n    except_right: [f]\n    value: 1\n"
        ));
        assert_eq!(
            kern_fea(&kerning, &glyphs, 50).unwrap(),
            "feature kern {\n    lookup kern_space-for-j {\n        pos [a dotlessi f f.alt i j.sc o.sc uni0300 uni0301 uni0323] [j] -50;\n    } kern_space-for-j;\n    lookup kern_f-family {\n        pos [f f.alt] [j.sc o.sc] 100;\n    } kern_f-family;\n    lookup kern_stance {\n        pos [a j] [f j j.sc] -150;\n    } kern_stance;\n} kern;"
        );
    }

    #[test]
    fn a_kern_rule_no_compile_could_take_is_refused() {
        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  k:\n    left: [a, zed]\n    right: [j]\n    value: 1\n"
        ));
        assert_eq!(
            kern_fea(&kerning, &glyphs, 50).unwrap_err(),
            "the Latin kern rule k names the glyph zed in its `left`, and the font has no glyph of that name"
        );
        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  k:\n    left: [a]\n    right: [j, why]\n    value: 1\n"
        ));
        assert_eq!(
            kern_fea(&kerning, &glyphs, 50).unwrap_err(),
            "the Latin kern rule k names the glyph why in its `right`, and the font has no glyph of that name"
        );
        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  k:\n    left: [a]\n    value: 1\n"
        ));
        assert_eq!(
            kern_fea(&kerning, &glyphs, 50).unwrap_err(),
            "the Latin kern rule k names no right side: it holds none of `right_group`, `right_family`, `right_stance` and `right`"
        );
    }

    /// A value past 16 bits in font units is refused by its rule, one past what an `i64` multiplies to among them; the last that fits is written.
    #[test]
    fn a_kern_value_past_its_field_is_refused() {
        let latin = |value: i64| {
            let (glyphs, kerning) = store(&format!(
                "glyphs:\n  a.prop: {{bitmap: ['#']}}\nkerning:\n  wide:\n    left: [a]\n    right: [a]\n    value: {value}\n"
            ));
            latin_fea(&glyphs, Some(&kerning), 50)
        };
        for value in [656, -656, i64::MAX] {
            assert_eq!(
                latin(value).unwrap_err(),
                format!(
                    "the Latin kern rule wide kerns by {value} pixels of 50 units, past the 16-bit field a kern value goes in"
                )
            );
        }
        assert!(latin(655).unwrap().contains("pos [a] [a] 32750;"));
    }

    /// A name that reaches nothing is refused in every selector and exception and in a glyph's `kerning` list, by the rule or the glyph that holds it; a Quikscript glyph the font lacks may stand in an exception.
    #[test]
    fn a_kern_name_that_reaches_nothing_is_refused() {
        let latin = |rule: &str| {
            let (glyphs, kerning) = store(&format!(
                "{LETTERS}kerning:\n  space-for-j:\n    right: [j]\n    value: -1\n{rule}"
            ));
            latin_fea(&glyphs, Some(&kerning), 50)
        };
        for (field, sides) in [
            ("left_family", "left_family: [f, zed]\n    right: [j]"),
            ("right_family", "left: [a]\n    right_family: [zed, j]"),
            ("left_stance", "left_stance: [zed]\n    right: [j]"),
            ("right_stance", "left: [a]\n    right_stance: [j, zed]"),
            ("except_left", "except_left: [a, zed]\n    right: [j]"),
            (
                "except_right",
                "left: [a]\n    right: [j]\n    except_right: [zed]",
            ),
        ] {
            assert_eq!(
                latin(&format!("  k:\n    {sides}\n    value: 1\n")).unwrap_err(),
                format!(
                    "the Latin kern rule k names zed in its `{field}`, and the font has no glyph of that name, with a suffix or without"
                )
            );
        }
        // `f.al` is no name of `f.alt`'s: a name reaches a glyph whole or up to a dot.
        assert!(latin("  k:\n    left_stance: [f.al]\n    right: [j]\n    value: 1\n").is_err());
        assert_eq!(
            latin("  k:\n    left: [a]\n    right_group: cs\n    value: 1\n").unwrap_err(),
            "the Latin kern rule k names the `right_group` cs, and no glyph of the font has a name that ends in .cs"
        );
        let excepted = latin(
            "  k:\n    except_left: [qsPea.half]\n    right: [j]\n    except_right: [qsTea]\n    value: 1\n",
        )
        .unwrap();
        assert!(excepted.contains("lookup kern_k {"), "{excepted}");

        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  space-for-jj:\n    right: [j]\n    value: -1\n"
        ));
        let message = "the glyph j names space-for-j in its `kerning`, and there is no Latin kern rule of that name";
        assert_eq!(latin_fea(&glyphs, Some(&kerning), 50).unwrap_err(), message);
        assert_eq!(latin_fea(&glyphs, None, 50).unwrap_err(), message);
    }

    #[test]
    fn ccmp_takes_the_dot_off_a_letter_that_has_a_dotless_form() {
        let (glyphs, _) = store(LETTERS);
        assert_eq!(
            ccmp_fea(&glyphs).unwrap(),
            "feature ccmp {\n    @top_marks = [uni0300 uni0301];\n\n    lookup ccmp_i_before_top_marks {\n        sub i' @top_marks by dotlessi;\n    } ccmp_i_before_top_marks;\n} ccmp;"
        );
        let (no_marks, _) =
            store("glyphs:\n  i:\n    bitmap: [\"#\"]\n  dotlessi:\n    bitmap: [\"#\"]\n");
        assert_eq!(ccmp_fea(&no_marks), None);
        let (no_dotless, _) =
            store("glyphs:\n  i:\n    bitmap: [\"#\"]\n  uni0300:\n    is_mark: true\n");
        assert_eq!(ccmp_fea(&no_dotless), None);
    }

    #[test]
    fn marks_attach_at_their_bases_anchors() {
        let (glyphs, _) = store(LETTERS);
        assert_eq!(
            mark_fea(&glyphs, 50).unwrap(),
            "feature mark {\n    markClass uni0300 <anchor 0 350> @mark_top;\n    markClass uni0323 <anchor 0 -50> @mark_bottom;\n    markClass uni0301 <anchor 0 350> @mark_uni0301;\n\n    lookup mark_top {\n        pos base a <anchor 125 300> mark @mark_top;\n        pos base i <anchor 125 350> mark @mark_top;\n    } mark_top;\n\n    lookup mark_bottom {\n        pos base a <anchor 125 -50> mark @mark_bottom;\n        pos base o.sc <anchor 75 -100> mark @mark_bottom;\n    } mark_bottom;\n\n    lookup mark_uni0301 {\n        pos base a <anchor 137 350> mark @mark_uni0301;\n        pos base i <anchor 100 350> mark @mark_uni0301;\n    } mark_uni0301;\n} mark;"
        );
        let (no_bases, _) =
            store("glyphs:\n  a:\n    bitmap: [\"#\"]\n  uni0300:\n    is_mark: true\n");
        assert_eq!(mark_fea(&no_bases, 50), None);
        let (no_marks, _) = store("glyphs:\n  a:\n    bitmap: [\"#\"]\n    top_mark_y: 6\n");
        assert_eq!(mark_fea(&no_marks, 50), None);
    }

    #[test]
    fn the_feature_file_is_the_latin_features_then_the_quikscript_code() {
        let (glyphs, kerning) = store(&format!(
            "{LETTERS}kerning:\n  space-for-j:\n    right: [j]\n    value: -1\n"
        ));
        let latin = latin_fea(&glyphs, Some(&kerning), 50).unwrap();
        let parts: Vec<&str> = latin.split("\n\nfeature ").collect();
        assert_eq!(parts.len(), 3);
        assert!(parts[0].starts_with("feature kern {") && parts[0].ends_with("} kern;"));
        assert!(parts[1].starts_with("ccmp {") && parts[2].starts_with("mark {"));
        let (uncarried, _) = store(&LETTERS.replace("    kerning: [space-for-j]\n", ""));
        assert!(
            latin_fea(&uncarried, None, 50)
                .unwrap()
                .starts_with("feature ccmp {")
        );
        assert_eq!(latin_fea(&OrderedMap::new(), None, 50).unwrap(), "");
        assert_eq!(assemble("a", Some("b")).as_deref(), Some("a\n\nb"));
        assert_eq!(assemble("", Some("b")).as_deref(), Some("b"));
        assert_eq!(assemble("a", Some("")).as_deref(), Some("a"));
        assert_eq!(assemble("a", None).as_deref(), Some("a"));
        assert_eq!(assemble("", None), None);
    }
}
