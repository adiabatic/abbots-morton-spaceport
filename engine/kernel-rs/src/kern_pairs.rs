//! The kern stage's facing pairs and its whole resolution: [`resolve`] splits the cells of the breaks [`crate::kern_breaks`] collects into sides ([`crate::kern_sides`]), resolves the records over the breaks ([`crate::kern_records`]), groups the breaks into facing pairs and raises the authoring errors, and `resolve-kern` answers the resolution to `kern.resolve` through `kernel_exec.resolve_kern`. `engine/pipeline/kern.py`'s module docstring says what a facing pair is (**Facing pairs.**).
//!
//! The breaks are walked in label order: sorted by the two cells' labels, compared as strings, ties keeping the merged order. The records match and the facing pairs group over that order, so a facing pair's members, the first break two records meet at, and the breaks an `E-KERN-NARROWER` message shows come in it. The sides read the breaks in their merged order instead. A narrowed spec's sides are split further once its records are resolved ([`crate::kern_sides::narrowed_sides`]).
//!
//! **Errors.** A record that matches no break is `E-KERN-UNMATCHED`, unless none of the runes its `right` can name is in the spec, or the spec is narrowed. A spec holding the whole store holds every family a record can name, so on it the first exemption covers only a record whose `class` has no member among its families, or no member at all when it names none. On a narrowed spec (`model.ResolvedSpec.narrowed`) the stage reports no record unmatched: a small alphabet can lack a cell a record names, or the letters that bring two named cells to one break, and the whole alphabet's build is the one that reports a stale record. `spec_load.load_spec` builds every spec with `narrowed` false, and a full-alphabet build runs on the spec it builds, so a full-alphabet build never takes that exemption. `E-KERN-UNMATCHED` and `E-KERN-INCOMPARABLE` are collected and raised together as one `kern.KernError`. A facing pair whose member cell pairs resolve to different values is `E-KERN-NARROWER`, raised as a `kern.KernError` of its own once those two are clear: a record that tells apart cells sharing one facing edge is narrower than a facing pair, which no record may be. A narrowed spec's sides can be coarser than the whole alphabet's, because the split reads the edges of only the cells its alphabet reaches: ·See's curled-over and normal stances share their left edge, so in an alphabet without the letters its straighter and straightest stances exit toward, ·See is one following side, and a record that names its curled-over stance, a side of the whole alphabet, gives that one side two values. So on a narrowed spec the stage first splits each side whose cells some facing pair's breaks take different values across one level further down the top-down split, as though their edges differed, and again until no facing pair's breaks differ ([`crate::kern_sides::narrowed_sides`]). Split down to its bound drawings, a side holds no two cells a record can tell apart, so on a narrowed spec no record is reported narrower, and the whole alphabet's build is the one that reports one. Nor does a narrowed spec report two records incomparable: its precedence ([`crate::kern_records`]' **Matching and precedence.**) decides every break, and the whole alphabet's build is the one that reports two records its breaks do not order. So the stage raises no `kern.KernError` on a narrowed spec, and every record error is the whole alphabet's build to report.
//!
//! **The errors' order and answer.** `E-KERN-NARROWER` comes once for each facing pair whose member breaks resolve to more than one value, in the order the pairs are first met. The errors come back as `{"configs":[…],"issues":[[code, message], …]}`: the collection's configurations, which `kern.resolve` checks against its own before it raises, and the errors, which it raises as one `kern.KernError`.
//!
//! **Pairs.** Each facing pair holds its value, its deciders (every record that decides one of its member breaks, each with whether a ligature inherits it, in the order their texts sort, the text `str(kern.Decider)` writes; two deciders whose texts are equal come by record position), its configurations (every configuration a member reaches, in the answer's configuration order) and its members. The pairs are sorted by [`rune_order_key`] and the side name of each face, leading face first.
//!
//! [`answer`] writes the resolution as one JSON line: the break collection's `configs`, `sets` and `breaks` as [`crate::kern_breaks`] lays them out, which the kern inventory reads the breaks from, then `sides`, each `[rune, facing, stance, state, bitmap, mixed]` with `null` for a key the side leaves unset; `leading` and `following`, each `[cell, side]` in `KernResolution.leading`'s and `following`'s order; and `pairs`, each `[leading side, following side, by, deciders, configs, members]`, the deciders as `[record, inherited]` with the record's position in `kern._all_records` order, the configurations as an index into `sets`, and the members as positions in `breaks`.

use std::fmt::Write as _;

use crate::emit::{escape_into, json_string};
use crate::hash::{HashMap, HashSet};
use crate::index::SpecIndex;
use crate::kern_breaks::{Collected, Pair, Sets, break_rows, open_answer};
use crate::kern_input::{KernPayload, KernRequest};
use crate::kern_records::Records;
use crate::kern_sides::{Facing, KernCells, Side, Sides, Split, narrowed_sides, sides};

/// The code of a facing pair whose member breaks resolve to different values.
pub const NARROWER: &str = "E-KERN-NARROWER";
/// The first code point past Unicode's, which [`rune_order_key`] gives a component with none and every kern glyph.
pub const PAST_UNICODE: i64 = 0x11_0000;

/// The merged breaks by position: each break's two cells and its configurations (indexes into `names`) in the order they first reach it.
pub struct BreakList<'a> {
    pub pairs: Vec<Pair>,
    pub configs: Vec<&'a [usize]>,
    names: &'a [String],
}

impl<'a> BreakList<'a> {
    /// The breaks of a collection, in its merged order.
    pub fn new(collected: &'a Collected, names: &'a [String]) -> Self {
        let (pairs, configs) = collected.merged.iter().unzip();
        Self {
            pairs,
            configs,
            names,
        }
    }

    /// A break list from its parts, as a test builds one.
    pub fn of(pairs: Vec<Pair>, configs: Vec<&'a [usize]>, names: &'a [String]) -> Self {
        Self {
            pairs,
            configs,
            names,
        }
    }

    /// A break as the stage's errors write it: the two cells' labels and the configurations that reach it.
    pub fn text(&self, cells: &KernCells<'_>, position: usize) -> String {
        let (left, right) = self.pairs[position];
        let configs: Vec<&str> = self.configs[position]
            .iter()
            .map(|config| self.names[*config].as_str())
            .collect();
        format!(
            "{} | {} ({})",
            cells.get(left).label,
            cells.get(right).label,
            configs.join(", ")
        )
    }

    /// The breaks' positions in label order, as the module docstring says.
    pub fn ordered(&self, cells: &KernCells<'_>) -> Vec<usize> {
        let mut ordered: Vec<usize> = (0..self.pairs.len()).collect();
        ordered.sort_by(|a, b| {
            let (left_a, right_a) = self.pairs[*a];
            let (left_b, right_b) = self.pairs[*b];
            cells
                .get(left_a)
                .label
                .cmp(&cells.get(left_b).label)
                .then_with(|| cells.get(right_a).label.cmp(&cells.get(right_b).label))
        });
        ordered
    }
}

/// The breaks grouped into facing pairs: each leading side and following side, as side indexes, with the positions of the breaks between their cells, in `ordered`'s order and in the order the pairs are first met.
pub fn members(
    ordered: &[usize],
    found: &Sides,
    pairs: &[Pair],
) -> Vec<((usize, usize), Vec<usize>)> {
    let mut grouped: Vec<((usize, usize), Vec<usize>)> = Vec::new();
    let mut slot: HashMap<(usize, usize), usize> = HashMap::default();
    for position in ordered {
        let (left, right) = pairs[*position];
        let key = (
            found.of(Facing::Leading, left),
            found.of(Facing::Following, right),
        );
        match slot.get(&key) {
            Some(at) => grouped[*at].1.push(*position),
            None => {
                slot.insert(key, grouped.len());
                grouped.push((key, vec![*position]));
            }
        }
    }
    grouped
}

/// The code points of a rune's components, `kern.rune_order_key`, so the runes sort in code-point order with each ligature after the bare letter it leads. A component's code point is its registry family's, or its rune's when the family has none; one with neither is [`PAST_UNICODE`]. A kern glyph is `[PAST_UNICODE, its position in the registry's kern glyphs]`. The keys compare item by item, a key that is a prefix of another first, as `kern.rune_order_key`'s tuples do.
pub fn rune_order_key(index: &SpecIndex, payload: &KernPayload, rune: &str) -> Vec<i64> {
    if let Some(position) = payload
        .kern_glyphs
        .iter()
        .position(|(name, _)| name == rune)
    {
        return vec![PAST_UNICODE, position as i64];
    }
    let modeled = |name: &str| index.sym_of(name).and_then(|symbol| index.rune(symbol));
    let sequence: Vec<&str> = modeled(rune)
        .and_then(|found| found.sequence.as_ref())
        .filter(|sequence| !sequence.is_empty())
        .map_or_else(
            || vec![rune],
            |sequence| sequence.iter().map(|name| index.resolve(*name)).collect(),
        );
    sequence
        .into_iter()
        .map(|name| {
            let family = index.sym_of(name).and_then(|symbol| {
                index
                    .registry()
                    .families
                    .iter()
                    .find(|(family, _)| *family == symbol)
                    .and_then(|(_, info)| info.codepoint)
            });
            family
                .or_else(|| modeled(name).and_then(|found| found.codepoint))
                .unwrap_or(PAST_UNICODE)
        })
        .collect()
}

/// One facing pair, `kern.FacingPair`, its sides as indexes into [`Sides::sides`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct FacingPair {
    pub leading: usize,
    pub following: usize,
    pub by: i64,
    /// Each decider's record class and whether a ligature inherits it.
    pub deciders: Vec<(usize, bool)>,
    /// The configurations its members reach, ascending.
    pub configs: Vec<usize>,
    /// Its member breaks' positions, in label order.
    pub members: Vec<usize>,
}

/// A whole resolution: the sides, and the facing pairs in `kern.tsv` order.
#[derive(Clone, Debug)]
pub struct Resolution {
    pub sides: Sides,
    pub pairs: Vec<FacingPair>,
}

/// What [`resolve`] comes to: a resolution, or the authoring errors, which `kern.resolve` raises as one `kern.KernError`.
#[derive(Clone, Debug)]
pub enum Outcome {
    Resolved(Resolution),
    Issues(Vec<(String, String)>),
}

/// Resolves a request's kern records over its collected breaks, as the module docstring says. `configs` are the collection's configurations, which a break's configurations index. Fails on a cell it cannot label ([`KernCells::new`]) and on a break no record is left to decide ([`Records::resolve`]), which `resolve-kern` exits 1 on.
pub fn resolve(
    index: &SpecIndex,
    request: &KernRequest,
    configs: &[String],
    collected: &Collected,
) -> Result<Outcome, String> {
    let cells = KernCells::new(index, request)?;
    let records = Records::new(index, &request.kern);
    let breaks = BreakList::new(collected, configs);
    let first = sides(&cells, &breaks.pairs, &Split::default());
    let ordered = breaks.ordered(&cells);
    let resolved = records.resolve(&cells, &breaks, &ordered)?;
    if !resolved.issues.is_empty() {
        return Ok(Outcome::Issues(resolved.issues));
    }
    let by: Vec<i64> = resolved.values.iter().map(|value| value.by).collect();
    let found = if request.kern.narrowed {
        narrowed_sides(&cells, &breaks.pairs, &ordered, &by, first)
    } else {
        first
    };
    let mut pairs = Vec::new();
    let mut narrower = Vec::new();
    for ((lead, follow), members) in members(&ordered, &found, &breaks.pairs) {
        let values: Vec<&crate::kern_records::Value> = members
            .iter()
            .map(|member| &resolved.values[*member])
            .collect();
        if values.iter().any(|value| value.by != values[0].by) {
            let shown: Vec<String> = members
                .iter()
                .zip(&values)
                .filter(|(member, value)| value.by != values[0].by || **member == members[0])
                .map(|(member, value)| {
                    let deciders: Vec<String> = value
                        .deciders
                        .iter()
                        .map(|class| records.decider_text(*class, value.inherited))
                        .collect();
                    let named = if deciders.is_empty() {
                        "no record".to_owned()
                    } else {
                        deciders.join(", ")
                    };
                    format!("{} = {} by {named}", breaks.text(&cells, *member), value.by)
                })
                .collect();
            narrower.push((
                NARROWER.to_owned(),
                format!(
                    "the facing pair {} | {} resolves to different values across its member breaks ({}): a kern record tells apart cells that share one facing edge, and a record may be broader than a facing pair but never narrower; drop the key that tells them apart",
                    found.sides[lead].name(),
                    found.sides[follow].name(),
                    shown.join("; ")
                ),
            ));
            continue;
        }
        let mut deciders: Vec<(usize, bool)> = values
            .iter()
            .flat_map(|value| value.deciders.iter().map(|class| (*class, value.inherited)))
            .collect::<HashSet<(usize, bool)>>()
            .into_iter()
            .collect();
        deciders.sort_by_cached_key(|(class, inherited)| {
            (
                records.decider_text(*class, *inherited),
                records.position(*class),
                *inherited,
            )
        });
        let mut reached: Vec<usize> = members
            .iter()
            .flat_map(|member| breaks.configs[*member].iter().copied())
            .collect();
        reached.sort_unstable();
        reached.dedup();
        pairs.push(FacingPair {
            leading: lead,
            following: follow,
            by: values[0].by,
            deciders,
            configs: reached,
            members,
        });
    }
    if !narrower.is_empty() {
        return Ok(Outcome::Issues(narrower));
    }
    let keys: Vec<(Vec<i64>, String, Vec<i64>, String)> = pairs
        .iter()
        .map(|pair| {
            let (lead, follow) = (&found.sides[pair.leading], &found.sides[pair.following]);
            (
                rune_order_key(index, &request.kern, &lead.rune),
                lead.name(),
                rune_order_key(index, &request.kern, &follow.rune),
                follow.name(),
            )
        })
        .collect();
    let mut order: Vec<usize> = (0..pairs.len()).collect();
    order.sort_by(|a, b| keys[*a].cmp(&keys[*b]));
    let mut sorted: Vec<Option<FacingPair>> = pairs.into_iter().map(Some).collect();
    let pairs = order
        .into_iter()
        .map(|at| sorted[at].take().expect("each pair is taken once"))
        .collect();
    Ok(Outcome::Resolved(Resolution {
        sides: found,
        pairs,
    }))
}

fn optional_into(out: &mut String, value: Option<&str>) {
    match value {
        Some(text) => escape_into(out, text),
        None => out.push_str("null"),
    }
}

fn side_into(out: &mut String, side: &Side) {
    out.push('[');
    escape_into(out, &side.rune);
    out.push(',');
    escape_into(out, side.facing.word());
    out.push(',');
    optional_into(out, side.stance.as_deref());
    out.push(',');
    optional_into(out, side.state.as_deref());
    out.push(',');
    optional_into(out, side.bitmap.as_deref());
    out.push(',');
    out.push_str(if side.mixed { "true" } else { "false" });
    out.push(']');
}

fn cell_sides_into(out: &mut String, key: &str, list: &[(usize, usize)]) {
    let _ = write!(out, ",\"{key}\":[");
    for (position, (cell, side)) in list.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        let _ = write!(out, "[{cell},{side}]");
    }
    out.push(']');
}

/// The answer line for a resolution, as the module docstring lays it out. `records` gives each decider's record position.
pub fn answer(
    configs: &[String],
    collected: &Collected,
    resolution: &Resolution,
    records: &Records<'_>,
) -> String {
    let mut sets = Sets::new();
    let rows = break_rows(collected, &mut sets);
    let reached: Vec<usize> = resolution
        .pairs
        .iter()
        .map(|pair| sets.of(Some(&pair.configs)))
        .collect();
    let mut out = open_answer(configs, &sets, &rows);
    out.push_str(",\"sides\":[");
    for (position, side) in resolution.sides.sides.iter().enumerate() {
        if position > 0 {
            out.push(',');
        }
        side_into(&mut out, side);
    }
    out.push(']');
    cell_sides_into(&mut out, "leading", &resolution.sides.leading);
    cell_sides_into(&mut out, "following", &resolution.sides.following);
    out.push_str(",\"pairs\":[");
    for (position, (pair, configs)) in resolution.pairs.iter().zip(reached).enumerate() {
        if position > 0 {
            out.push(',');
        }
        let _ = write!(out, "[{},{},{},[", pair.leading, pair.following, pair.by);
        for (at, (class, inherited)) in pair.deciders.iter().enumerate() {
            if at > 0 {
                out.push(',');
            }
            let _ = write!(out, "[{},{inherited}]", records.position(*class));
        }
        let _ = write!(out, "],{configs},[");
        for (at, member) in pair.members.iter().enumerate() {
            if at > 0 {
                out.push(',');
            }
            let _ = write!(out, "{member}");
        }
        out.push_str("]]");
    }
    out.push_str("]}");
    out
}

/// The answer line for authoring errors: `{"configs":[…],"issues":[[code, message], …]}`, the collection's configurations, which `kern.resolve` checks against its own before it raises the errors, and the errors in the order `kern.KernError.issues` holds them.
pub fn issues_answer(configs: &[String], issues: &[(String, String)]) -> String {
    let names: Vec<String> = configs.iter().map(|config| json_string(config)).collect();
    let items: Vec<String> = issues
        .iter()
        .map(|(code, message)| format!("[{},{}]", json_string(code), json_string(message)))
        .collect();
    format!(
        "{{\"configs\":[{}],\"issues\":[{}]}}",
        names.join(","),
        items.join(",")
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fold::{JoinRow, JoinTable};
    use crate::index::fixtures as spec_fixtures;
    use crate::kern_breaks::Collection;
    use crate::kern_input::fixtures::{cell, request, table};
    use crate::kern_input::parse_request;
    use crate::kern_records::fixtures::{BARE, payload, record};

    /// The minted cells: ·It (0) and entered at the baseline (1), ·No looped (2) and flipped (3), and ·Tea full (4); the period is the kern glyph after them (5).
    fn minted() -> Vec<String> {
        vec![
            cell("qsIt", "sole", None, None, "qsIt.sole"),
            cell("qsIt", "sole", Some("baseline"), None, "qsIt.sole.en-y0"),
            cell("qsNo", "loop", None, None, "qsNo.loop"),
            cell("qsNo", "flipped", None, None, "qsNo.flipped"),
            cell("qsTea", "full", None, None, "qsTea.full"),
        ]
    }

    struct World {
        index: SpecIndex,
        request: KernRequest,
        joins: Vec<JoinTable>,
    }

    impl World {
        /// The kern spec with ·It's and ·No's blocks as given, the period as a kern glyph, and one `default` table handed alone whose join rows break between the labels given. The period then meets itself under the two overlay configurations alone.
        fn new(narrowed: bool, it: &[String], no: &[String], rows: &[(&str, &str)]) -> Self {
            let index = spec_fixtures::index_of(&spec_fixtures::kern_dump(true));
            let text = request(
                &payload(
                    narrowed,
                    &[("qsIt", it, "{}"), ("qsNo", no, "{}"), ("qsTea", &[], "{}")],
                    &[("period", &[])],
                    &[],
                ),
                &minted(),
                &[],
                &[table("default", "joins-default.tsv", "null")],
                &[],
            );
            let joins = JoinTable {
                config: "default".to_owned(),
                rows: rows
                    .iter()
                    .map(|(left, right)| JoinRow {
                        left: std::rc::Rc::from(*left),
                        right: std::rc::Rc::from(*right),
                        junction: "break".to_owned(),
                        extension: 0,
                    })
                    .collect(),
            };
            Self {
                index,
                request: parse_request(&text).expect("the test's request parses"),
                joins: vec![joins],
            }
        }

        fn outcome(&self) -> (Outcome, Vec<String>, Collected) {
            let collection =
                Collection::new(&self.index, &self.request, &self.joins).expect("the request fits");
            let collected = collection.collect().expect("every invariant holds");
            let configs = collection.configs().to_vec();
            let outcome = resolve(&self.index, &self.request, &configs, &collected)
                .expect("every cell labels and every break is decided");
            (outcome, configs, collected)
        }

        fn resolution(&self) -> Resolution {
            match self.outcome().0 {
                Outcome::Resolved(resolution) => resolution,
                Outcome::Issues(issues) => panic!("the records resolve: {issues:?}"),
            }
        }

        fn issues(&self) -> Vec<(String, String)> {
            match self.outcome().0 {
                Outcome::Issues(issues) => issues,
                Outcome::Resolved(_) => panic!("the records do not resolve"),
            }
        }
    }

    fn named(resolution: &Resolution) -> Vec<(String, String, i64)> {
        resolution
            .pairs
            .iter()
            .map(|pair| {
                (
                    resolution.sides.sides[pair.leading].name(),
                    resolution.sides.sides[pair.following].name(),
                    pair.by,
                )
            })
            .collect()
    }

    /// A rune's order key is its components' code points, each its registry family's or else its rune's, so a ligature sorts after its lead; a component with neither sorts past every one with one, and a kern glyph past every rune, by its registry position.
    #[test]
    fn the_order_key_is_the_components_code_points() {
        let stances = spec_fixtures::map(&[("sole", &spec_fixtures::stance("sole", &[]))]);
        let runes = spec_fixtures::map(&[
            (
                "qsPea",
                &spec_fixtures::rune("qsPea", &[("codepoint", "58960"), ("stances", &stances)]),
            ),
            (
                "qsTea",
                &spec_fixtures::rune("qsTea", &[("codepoint", "58962"), ("stances", &stances)]),
            ),
            (
                "qsPea_qsTea",
                &spec_fixtures::rune(
                    "qsPea_qsTea",
                    &[
                        ("sequence", &spec_fixtures::names(&["qsPea", "qsTea"])),
                        ("stances", &stances),
                    ],
                ),
            ),
            (
                "qsZed",
                &spec_fixtures::rune("qsZed", &[("codepoint", "60000"), ("stances", &stances)]),
            ),
        ]);
        let index = spec_fixtures::index_of(&spec_fixtures::dump(
            &runes,
            &spec_fixtures::ligature_family_registry(),
        ));
        let text = payload(
            false,
            &[
                ("qsPea", &[], "{}"),
                ("qsTea", &[], "{}"),
                ("qsPea_qsTea", &[], "{}"),
                ("qsZed", &[], "{}"),
            ],
            &[("period", &[]), ("comma", &[])],
            &[],
        );
        let payload = parse_request(&request(&text, &[], &[], &[], &[]))
            .expect("it parses")
            .kern;
        let key = |rune: &str| rune_order_key(&index, &payload, rune);
        assert_eq!(key("qsPea"), [58960]);
        assert_eq!(key("qsPea_qsTea"), [58960, 58962]);
        assert_eq!(
            key("qsZed"),
            [60000],
            "no registry family, so the rune's own code point"
        );
        assert_eq!(key("qsNowhere"), [PAST_UNICODE]);
        assert_eq!(key("comma"), [PAST_UNICODE, 1]);
        let mut keys = [
            key("period"),
            key("qsNowhere"),
            key("qsZed"),
            key("qsPea_qsTea"),
            key("qsPea"),
        ];
        keys.sort();
        assert_eq!(
            keys,
            [
                vec![58960],
                vec![58960, 58962],
                vec![60000],
                vec![PAST_UNICODE],
                vec![PAST_UNICODE, 0]
            ]
        );
    }

    /// The breaks are walked by their labels, so a pair's members come in label order; the pairs come out sorted by the leading rune's order key, a kern glyph last, each with its value, its configurations and its deciders.
    #[test]
    fn the_pairs_come_in_kern_tsv_order() {
        let world = World::new(
            false,
            &[record(
                "qsIt",
                r#""family":["qsNo"]"#,
                -1,
                BARE,
                Some("kern[0]"),
            )],
            &[record(
                "qsNo",
                r#""family":["qsTea"]"#,
                -2,
                BARE,
                Some("kern[0]"),
            )],
            &[
                ("qsNo.loop", "qsTea.full"),
                ("qsIt.sole.en-y0", "qsNo.flipped"),
                ("qsIt.sole", "qsNo.loop"),
                ("qsNo.flipped", "qsTea.full"),
            ],
        );
        let resolution = world.resolution();
        assert_eq!(
            named(&resolution),
            [
                ("qsNo".to_owned(), "qsTea".to_owned(), -2),
                ("qsIt".to_owned(), "qsNo".to_owned(), -1),
                ("period".to_owned(), "period".to_owned(), 0),
            ]
        );
        let (no_tea, it_no, marks) = (
            &resolution.pairs[0],
            &resolution.pairs[1],
            &resolution.pairs[2],
        );
        assert_eq!(
            it_no.members,
            [2, 1],
            "qsIt.sole sorts before qsIt.sole.en-y0"
        );
        assert_eq!(
            no_tea.members,
            [3, 0],
            "qsNo.flipped sorts before qsNo.loop"
        );
        assert_eq!(
            (it_no.configs.as_slice(), marks.configs.as_slice()),
            (&[0][..], &[1, 2][..])
        );
        assert_eq!(
            (no_tea.deciders.as_slice(), it_no.deciders.as_slice()),
            (&[(1, false)][..], &[(0, false)][..])
        );
        assert!(marks.deciders.is_empty());
    }

    /// A facing pair whose member breaks resolve to two values is `E-KERN-NARROWER`, showing its first member and every member of another value with its deciders, or `no record`; a narrowed spec splits the side down until its breaks agree instead.
    #[test]
    fn a_record_narrower_than_a_facing_pair_is_refused_and_split_on_a_narrowed_spec() {
        let it = [record(
            "qsIt",
            r#""family":["qsTea"]"#,
            -1,
            r#""stance":null,"entry":"baseline","bitmap":null"#,
            Some("kern[0]"),
        )];
        let rows = [
            ("qsIt.sole", "qsTea.full"),
            ("qsIt.sole.en-y0", "qsTea.full"),
        ];
        assert_eq!(
            World::new(false, &it, &[], &rows).issues(),
            [(
                NARROWER.to_owned(),
                "the facing pair qsIt | qsTea resolves to different values across its member breaks (qsIt.sole | qsTea.full (default) = 0 by no record; qsIt.sole.en-y0 | qsTea.full (default) = -1 by glyph_data/runes/qsIt.yaml:kern[0]): a kern record tells apart cells that share one facing edge, and a record may be broader than a facing pair but never narrower; drop the key that tells them apart".to_owned()
            )]
        );
        let narrowed = World::new(true, &it, &[], &rows).resolution();
        assert_eq!(
            &named(&narrowed)[..2],
            [
                (
                    "qsIt[sole entry=baseline]".to_owned(),
                    "qsTea".to_owned(),
                    -1
                ),
                ("qsIt[sole entry=none]".to_owned(), "qsTea".to_owned(), 0),
            ]
        );
    }

    /// The answer opens with the break collection's configurations, lists and breaks, then carries every side, each cell's sides in the answer's order, and each pair with its deciders by record position, its configurations as a list in `sets` and its members by break position; authoring errors are an answer of their own.
    #[test]
    fn the_answer_carries_the_breaks_and_the_resolution() {
        let world = World::new(
            false,
            &[record(
                "qsIt",
                r#""family":["qsTea"]"#,
                -1,
                BARE,
                Some("kern[0]"),
            )],
            &[],
            &[("qsIt.sole", "qsTea.full")],
        );
        let (outcome, configs, collected) = world.outcome();
        let Outcome::Resolved(resolution) = outcome else {
            panic!("it resolves");
        };
        let records = Records::new(&world.index, &world.request.kern);
        let line = answer(&configs, &collected, &resolution, &records);
        let head = &line[..line.find(",\"sides\"").expect("the answer has sides")];
        let mut sets = Sets::new();
        let rows = break_rows(&collected, &mut sets);
        assert_eq!(head, open_answer(&configs, &sets, &rows));
        let value: serde_json::Value = serde_json::from_str(&line).expect("the answer is JSON");
        let keys: Vec<&str> = value
            .as_object()
            .expect("an object")
            .keys()
            .map(String::as_str)
            .collect();
        assert_eq!(
            keys,
            [
                "configs",
                "sets",
                "breaks",
                "sides",
                "leading",
                "following",
                "pairs"
            ]
        );
        assert_eq!(
            value["sides"],
            serde_json::json!([
                ["qsIt", "leading", null, null, null, false],
                ["period", "leading", null, null, null, false],
                ["qsTea", "following", null, null, null, false],
                ["period", "following", null, null, null, false]
            ])
        );
        assert_eq!(value["leading"], serde_json::json!([[0, 0], [5, 1]]));
        assert_eq!(value["following"], serde_json::json!([[4, 2], [5, 3]]));
        assert_eq!(
            value["pairs"],
            serde_json::json!([[0, 2, -1, [[0, false]], 1, [0]], [1, 3, 0, [], 2, [1]]])
        );
        assert_eq!(
            issues_answer(
                &configs,
                &[("E-KERN-UNMATCHED".to_owned(), "a \"b\"\tc".to_owned())]
            ),
            r#"{"configs":["default","ss10","ss12"],"issues":[["E-KERN-UNMATCHED","a \"b\"\tc"]]}"#
        );
    }
}
