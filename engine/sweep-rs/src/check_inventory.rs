//! `check-inventory`: the kern inventory's position check. The inventory (`kern-inventory.json`, which `ams-build kern-inventory` writes) gives each witness text's glyphs and their pen positions from the glyph records alone; this shapes every text with HarfBuzz over the compiled font with `kern` off and names each text whose glyphs or pen positions differ, so the kerning view never draws a text otherwise than the font sets it.
//!
//! `ams-sweep check-inventory <font> <inventory> [--copies=<path>] [--overlay=<configs>]` reads the font, the inventory, the letters' ss10 copies (`--copies=`, a JSON object from each letter's rune to its copy's glyph name, as the glyph chain names the copies; none when absent) and the overlay configurations (`--overlay=`, their tokens joined by commas, `kern.overlay_configs`; none when absent), each flag at most once and neither empty.
//!
//! **What it checks.** Each text is shaped as `Shaper.shape(text, features, kern=False)` shapes it ([`crate::hb`], at `MONOTONE_CHARACTERS`): its code points, with each feature its configuration names on (`default` names none, any other token its features joined by `+`) and `kern` off. Each slot's glyph name is the font's glyph order at its id ([`crate::layout::glyph_order`]), and its position is the pen before it, the advances of the slots before it summed, plus its x offset. The inventory expects, for each of the text's glyphs with its x, in order, the glyph's name, or under an overlay configuration the copy of its rune where `--copies=` names one, at x pixels; and after a glyph whose gap holds a ZWNJ, `uni200C` or `space`, since HarfBuzz draws a ZWNJ as the font's space glyph, at the next glyph's x. A text differs when the counts differ, or a slot's name is not one it expects there, its position is not the expected x times [`PIXEL`], or its y offset is not 0.
//!
//! **The answer** is one line of JSON, `{"format": ANSWER_FORMAT, "texts": <count>, "problems": [...]}` ([`ANSWER_FORMAT`]), every string with every character past ASCII escaped: one problem a text that differs, in text order, in these words: `texts[<number>] <notation> under <config>: HarfBuzz gives [(<name>, <x>), …], the inventory [([<name>, …], <x>), …]`, the names quoted as Python's `repr` quotes them ([`crate::pystr::repr`]), HarfBuzz's positions in pixels rounded down, and the inventory's names sorted. A problem is no error: the exit status is 0, and the build's gate (`run_build_gates.kern_inventory_check_failure`, through `engine/tools/check_inventory_exec.py`) reports the count, the font and the first three on a red check line.
//!
//! A usage mistake exits 2. A font that does not read or holds no CFF glyph order, an inventory or copies file that does not read or is not what these docs describe (a text whose glyphs, positions, ZWNJ gaps, configuration, code points or notation are not there, or that names a glyph, rune or configuration the inventory does not list), a tag HarfBuzz cannot read and a glyph id past the glyph order exit 1 with a one-line message on stderr.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::path::Path;

use ams_kernel::emit::json_string;
use serde_json::Value;

use crate::hb::{ClusterLevel, Features, Glyph, Shaper};
use crate::layout::{PIXEL_SIZE, glyph_order};
use crate::pystr::repr;

/// The value of every answer's `format` key.
pub const ANSWER_FORMAT: &str = "ams-inventory-check/1";
/// Font units per pixel, `geometry.PIXEL`.
pub const PIXEL: i64 = PIXEL_SIZE;
/// A shaped ZWNJ's names: its own glyph's label and the space glyph HarfBuzz draws it as.
pub const ZWNJ_SHAPED_NAMES: [&str; 2] = ["space", "uni200C"];
/// The configuration that names no feature.
const DEFAULT_CONFIG: &str = "default";

/// What `check-inventory` was asked for.
#[derive(Debug, PartialEq, Eq)]
pub struct Plan<'a> {
    pub font: &'a str,
    pub inventory: &'a str,
    pub copies: Option<&'a str>,
    pub overlay: Vec<&'a str>,
}

/// Reads `check-inventory`'s arguments, returning `None` on a usage error: two positionals, and `--copies=` with a path and `--overlay=` with configuration tokens, none empty, each at most once.
pub fn plan(rest: &[String]) -> Option<Plan<'_>> {
    let mut positionals: Vec<&str> = Vec::new();
    let mut copies: Option<&str> = None;
    let mut overlay: Option<Vec<&str>> = None;
    for argument in rest {
        if let Some(path) = argument.strip_prefix("--copies=") {
            if path.is_empty() || copies.replace(path).is_some() {
                return None;
            }
        } else if let Some(list) = argument.strip_prefix("--overlay=") {
            if list.is_empty() || list.split(',').any(str::is_empty) {
                return None;
            }
            if overlay.replace(list.split(',').collect()).is_some() {
                return None;
            }
        } else if argument.starts_with("--") {
            return None;
        } else {
            positionals.push(argument);
        }
    }
    let [font, inventory] = positionals[..] else {
        return None;
    };
    Some(Plan {
        font,
        inventory,
        copies,
        overlay: overlay.unwrap_or_default(),
    })
}

/// One expected slot: the names it may carry, sorted, and its x in pixels.
type Expected = (Vec<String>, i64);

/// One witness text as the check reads it.
struct Text {
    codepoints: Vec<u32>,
    config: String,
    notation: String,
    expected: Vec<Expected>,
}

fn field<'v>(value: &'v Value, key: &str, place: &str) -> Result<&'v Value, String> {
    value
        .as_object()
        .and_then(|map| map.get(key))
        .ok_or_else(|| format!("{place} holds no {key}"))
}

fn items<'v>(value: &'v Value, place: &str) -> Result<&'v [Value], String> {
    value
        .as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| format!("{place} is not a list"))
}

fn integer(value: &Value, place: &str) -> Result<i64, String> {
    value
        .as_i64()
        .ok_or_else(|| format!("{place} is not an integer"))
}

fn index(value: &Value, count: usize, place: &str) -> Result<usize, String> {
    value
        .as_u64()
        .and_then(|found| usize::try_from(found).ok())
        .filter(|found| *found < count)
        .ok_or_else(|| format!("{place} names none of the {count} it may"))
}

fn text_of<'v>(value: &'v Value, place: &str) -> Result<&'v str, String> {
    value
        .as_str()
        .ok_or_else(|| format!("{place} is not a string"))
}

/// Reads each witness text of the inventory with what it expects HarfBuzz to give, as the module docstring says.
fn texts(
    document: &Value,
    copies: &HashMap<String, String>,
    overlay: &HashSet<&str>,
) -> Result<Vec<Text>, String> {
    let glyphs = items(field(document, "glyphs", "the inventory")?, "glyphs")?;
    let runes = items(field(document, "runes", "the inventory")?, "runes")?;
    let configs = items(field(document, "configs", "the inventory")?, "configs")?;
    let mut read = Vec::new();
    for (number, text) in items(field(document, "texts", "the inventory")?, "texts")?
        .iter()
        .enumerate()
    {
        let place = format!("texts[{number}]");
        let config = &configs[index(
            field(text, "config", &place)?,
            configs.len(),
            &format!("{place}.config"),
        )?];
        let config = text_of(config, &format!("{place}'s configuration"))?.to_owned();
        let notation = text_of(
            field(text, "notation", &place)?,
            &format!("{place}.notation"),
        )?;
        let positions = items(field(text, "x", &place)?, &format!("{place}.x"))?;
        let across: HashSet<i64> = items(field(text, "zwnj", &place)?, &format!("{place}.zwnj"))?
            .iter()
            .enumerate()
            .map(|(at, gap)| integer(gap, &format!("{place}.zwnj[{at}]")))
            .collect::<Result<_, _>>()?;
        let mut expected: Vec<Expected> = Vec::new();
        for (position, (glyph, x)) in
            items(field(text, "glyphs", &place)?, &format!("{place}.glyphs"))?
                .iter()
                .zip(positions)
                .enumerate()
        {
            let at = format!("{place}.glyphs[{position}]");
            let glyph = &glyphs[index(glyph, glyphs.len(), &at)?];
            let mut name = text_of(field(glyph, "name", &at)?, &format!("{at}'s name"))?.to_owned();
            if overlay.contains(config.as_str()) {
                let rune = &runes[index(
                    field(glyph, "rune", &at)?,
                    runes.len(),
                    &format!("{at}'s rune"),
                )?];
                let rune = text_of(field(rune, "name", &at)?, &format!("{at}'s rune's name"))?;
                if let Some(copy) = copies.get(rune) {
                    name.clone_from(copy);
                }
            }
            expected.push((vec![name], integer(x, &format!("{place}.x[{position}]"))?));
            if i64::try_from(position).is_ok_and(|position| across.contains(&position)) {
                let next = positions
                    .get(position + 1)
                    .ok_or_else(|| format!("{place}.zwnj names the gap after its last glyph"))?;
                expected.push((
                    ZWNJ_SHAPED_NAMES
                        .iter()
                        .map(|name| (*name).to_owned())
                        .collect(),
                    integer(next, &format!("{place}.x[{}]", position + 1))?,
                ));
            }
        }
        let codepoints = items(field(text, "cp", &place)?, &format!("{place}.cp"))?
            .iter()
            .enumerate()
            .map(|(at, point)| {
                point
                    .as_u64()
                    .and_then(|point| u32::try_from(point).ok())
                    .filter(|point| char::from_u32(*point).is_some())
                    .ok_or_else(|| format!("{place}.cp[{at}] is not a code point"))
            })
            .collect::<Result<_, _>>()?;
        read.push(Text {
            codepoints,
            config,
            notation: notation.to_owned(),
            expected,
        });
    }
    Ok(read)
}

/// The problem a text that differs is named by, or `None` for a text HarfBuzz sets as the inventory says.
fn problem(number: usize, text: &Text, shaped: &[(String, i64, i64)]) -> Option<String> {
    let differs = shaped.len() != text.expected.len()
        || shaped
            .iter()
            .zip(&text.expected)
            .any(|((name, x, y), (names, want))| {
                !names.contains(name)
                    || i128::from(*x) != i128::from(*want) * i128::from(PIXEL)
                    || *y != 0
            });
    if !differs {
        return None;
    }
    let gives: Vec<String> = shaped
        .iter()
        .map(|(name, x, _)| format!("({}, {})", repr(name), x.div_euclid(PIXEL)))
        .collect();
    let wants: Vec<String> = text
        .expected
        .iter()
        .map(|(names, want)| {
            let quoted: Vec<String> = names.iter().map(|name| repr(name)).collect();
            format!("([{}], {want})", quoted.join(", "))
        })
        .collect();
    Some(format!(
        "texts[{number}] {} under {}: HarfBuzz gives [{}], the inventory [{}]",
        text.notation,
        text.config,
        gives.join(", "),
        wants.join(", ")
    ))
}

/// The features a configuration token turns on.
fn features_of(config: &str) -> Vec<&str> {
    if config == DEFAULT_CONFIG {
        Vec::new()
    } else {
        config.split('+').collect()
    }
}

/// Shapes every text over the font at `font` as the module docstring says and returns each problem, in text order.
fn check(font: &Path, texts: &[Text]) -> Result<Vec<String>, String> {
    let shown = font.display();
    let data = std::fs::read(font).map_err(|error| format!("{shown}: {error}"))?;
    let order = read_fonts::FontRef::new(&data)
        .map_err(|error| format!("{shown}: {error}"))
        .and_then(|reference| {
            glyph_order(&reference).map_err(|error| format!("{shown}: {error}"))
        })?;
    let mut shaper = Shaper::open(font, ClusterLevel::MonotoneCharacters)?;
    let mut features: HashMap<&str, Features> = HashMap::new();
    let mut slots: Vec<Glyph> = Vec::new();
    let mut problems = Vec::new();
    for (number, text) in texts.iter().enumerate() {
        if !features.contains_key(text.config.as_str()) {
            let on: Vec<&str> = features_of(&text.config)
                .into_iter()
                .collect::<BTreeSet<&str>>()
                .into_iter()
                .collect();
            features.insert(&text.config, Features::new(&on, &["kern"])?);
        }
        shaper.shape(
            &text.codepoints,
            &features[text.config.as_str()],
            &mut slots,
        )?;
        let mut pen: i64 = 0;
        let mut shaped = Vec::with_capacity(slots.len());
        for slot in &slots {
            let name = order.get(slot.id as usize).ok_or_else(|| {
                format!(
                    "{shown}: HarfBuzz gives glyph {} past the font's {} glyphs",
                    slot.id,
                    order.len()
                )
            })?;
            shaped.push((
                name.clone(),
                pen + i64::from(slot.x_offset),
                i64::from(slot.y_offset),
            ));
            pen += i64::from(slot.x_advance);
        }
        if let Some(found) = problem(number, text, &shaped) {
            problems.push(found);
        }
    }
    Ok(problems)
}

/// Runs `check-inventory` as the module docstring says and returns its answer line.
pub fn run(plan: &Plan<'_>) -> Result<String, String> {
    let read =
        |path: &str| std::fs::read_to_string(path).map_err(|error| format!("{path}: {error}"));
    let document: Value = serde_json::from_str(&read(plan.inventory)?)
        .map_err(|error| format!("{}: not JSON: {error}", plan.inventory))?;
    let copies: HashMap<String, String> = match plan.copies {
        None => HashMap::new(),
        Some(path) => {
            let value: Value = serde_json::from_str(&read(path)?)
                .map_err(|error| format!("{path}: not JSON: {error}"))?;
            let map = value
                .as_object()
                .ok_or_else(|| format!("{path}: the copies are not a JSON object"))?;
            map.iter()
                .map(|(rune, copy)| {
                    copy.as_str()
                        .map(|copy| (rune.clone(), copy.to_owned()))
                        .ok_or_else(|| format!("{path}: the copy of {rune} is not a string"))
                })
                .collect::<Result<_, _>>()?
        }
    };
    let overlay: HashSet<&str> = plan.overlay.iter().copied().collect();
    let read_texts = texts(&document, &copies, &overlay)
        .map_err(|error| format!("{}: {error}", plan.inventory))?;
    drop(document);
    let problems = check(Path::new(plan.font), &read_texts)?;
    let quoted: Vec<String> = problems
        .iter()
        .map(|problem| json_string(problem))
        .collect();
    Ok(format!(
        "{{\"format\":{},\"texts\":{},\"problems\":[{}]}}\n",
        json_string(ANSWER_FORMAT),
        read_texts.len(),
        quoted.join(",")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn words(line: &[&str]) -> Vec<String> {
        line.iter().map(|word| (*word).to_owned()).collect()
    }

    #[test]
    fn a_line_names_its_font_its_inventory_and_its_overlay() {
        let line = words(&[
            "Senior.otf",
            "kern-inventory.json",
            "--copies=copies.json",
            "--overlay=ss10,ss11",
        ]);
        assert_eq!(
            plan(&line),
            Some(Plan {
                font: "Senior.otf",
                inventory: "kern-inventory.json",
                copies: Some("copies.json"),
                overlay: vec!["ss10", "ss11"],
            })
        );
        assert_eq!(
            plan(&words(&["a", "b"])),
            Some(Plan {
                font: "a",
                inventory: "b",
                copies: None,
                overlay: Vec::new(),
            })
        );
        for stray in [
            &["--copies="][..],
            &["--overlay="],
            &["--overlay=ss10,"],
            &["--copies=a", "--copies=b"],
            &["--overlay=a", "--overlay=b"],
            &["--help"],
            &["c"],
        ] {
            let mut line = words(&["a", "b"]);
            line.extend(words(stray));
            assert_eq!(plan(&line), None, "{stray:?}");
        }
    }

    fn text(expected: Vec<(Vec<&str>, i64)>) -> Text {
        Text {
            codepoints: Vec::new(),
            config: "default".to_owned(),
            notation: "·Tea | ◊ZWNJ | ·It".to_owned(),
            expected: expected
                .into_iter()
                .map(|(names, x)| (names.into_iter().map(str::to_owned).collect(), x))
                .collect(),
        }
    }

    /// A text HarfBuzz sets as expected is no problem, a ZWNJ as either name; a moved position, another glyph, a y offset or another count is, in the answer's words, with Python's `repr` and floor division, and so is a position whose pixels times the pixel's font units would overflow 64 bits, which is compared without wrapping.
    #[test]
    fn a_text_that_differs_is_named_in_pythons_words() {
        let expected = text(vec![
            (vec!["qsTea.full"], 0),
            (vec!["space", "uni200C"], 2),
            (vec!["qsIt"], 2),
        ]);
        let shaped = |entries: &[(&str, i64, i64)]| -> Vec<(String, i64, i64)> {
            entries
                .iter()
                .map(|(name, x, y)| ((*name).to_owned(), *x, *y))
                .collect()
        };
        assert_eq!(
            problem(
                0,
                &expected,
                &shaped(&[("qsTea.full", 0, 0), ("space", 100, 0), ("qsIt", 100, 0)])
            ),
            None
        );
        assert_eq!(
            problem(
                0,
                &expected,
                &shaped(&[("qsTea.full", 0, 0), ("uni200C", 100, 0), ("qsIt", 100, 0)])
            ),
            None
        );
        assert_eq!(
            problem(
                3,
                &expected,
                &shaped(&[("qsTea.full", 0, 0), ("space", 100, 0), ("qsIt", 149, 0)])
            ),
            Some("texts[3] ·Tea | ◊ZWNJ | ·It under default: HarfBuzz gives [('qsTea.full', 0), ('space', 2), ('qsIt', 2)], the inventory [(['qsTea.full'], 0), (['space', 'uni200C'], 2), (['qsIt'], 2)]".to_owned())
        );
        assert!(
            problem(
                0,
                &expected,
                &shaped(&[("qsTea.full", -1, 0), ("space", 100, 0), ("qsIt", 100, 0)])
            )
            .expect("moved")
            .contains("HarfBuzz gives [('qsTea.full', -1), ")
        );
        for shaped in [
            shaped(&[("qsTea.full", 0, 0), ("space", 100, 0), ("qsNo", 100, 0)]),
            shaped(&[("qsTea.full", 0, 0), ("space", 100, 50), ("qsIt", 100, 0)]),
            shaped(&[("qsTea.full", 0, 0), ("qsIt", 100, 0)]),
            shaped(&[
                ("qsTea.full", 0, 0),
                ("space", 100, 0),
                ("qsIt", 100, 0),
                ("qsIt", 150, 0),
            ]),
        ] {
            assert!(problem(0, &expected, &shaped).is_some(), "{shaped:?}");
        }
        for far in [i64::MIN, i64::MAX] {
            let named = problem(
                1,
                &text(vec![(vec!["qsTea.full"], far)]),
                &shaped(&[("qsTea.full", 0, 0)]),
            )
            .expect(
                "a position no pixel count reaches is a problem, never a product that wraps to 0",
            );
            assert!(
                named.ends_with(&format!("the inventory [(['qsTea.full'], {far})]")),
                "{named}"
            );
        }
    }

    /// The expected glyphs of a text: each glyph's name, under an overlay configuration its rune's copy, and a ZWNJ after the glyph whose gap holds one, at the next glyph's x.
    #[test]
    fn the_inventory_s_texts_expect_their_glyphs_copies_and_zwnjs() {
        let document: Value = serde_json::from_str(
            r#"{"configs":["default","ss10"],"runes":[{"name":"qsTea"},{"name":"qsIt"}],
            "glyphs":[{"name":"qsTea.full","rune":0},{"name":"qsIt","rune":1}],
            "texts":[{"cp":[58962,8204,58992],"config":0,"glyphs":[0,1],"x":[0,2],"zwnj":[0],"notation":"n"},
                     {"cp":[58962,58992],"config":1,"glyphs":[0,1],"x":[0,3],"zwnj":[],"notation":"m"}]}"#,
        )
        .expect("JSON");
        let copies: HashMap<String, String> = [("qsTea".to_owned(), "qsTea.ss10".to_owned())]
            .into_iter()
            .collect();
        let overlay: HashSet<&str> = ["ss10"].into_iter().collect();
        let read = texts(&document, &copies, &overlay).expect("reads");
        assert_eq!(
            read[0].expected,
            vec![
                (vec!["qsTea.full".to_owned()], 0),
                (vec!["space".to_owned(), "uni200C".to_owned()], 2),
                (vec!["qsIt".to_owned()], 2),
            ]
        );
        assert_eq!(read[0].codepoints, vec![0xE652, 0x200C, 0xE670]);
        assert_eq!(
            read[1].expected,
            vec![
                (vec!["qsTea.ss10".to_owned()], 0),
                (vec!["qsIt".to_owned()], 3)
            ]
        );
        let mut broken = document.clone();
        broken["texts"][0]["glyphs"][1] = Value::from(7);
        assert_eq!(
            texts(&broken, &copies, &overlay).err(),
            Some("texts[0].glyphs[1] names none of the 2 it may".to_owned())
        );
    }
}
