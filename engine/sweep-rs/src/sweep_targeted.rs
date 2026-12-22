//! The targeted mode of `make conform-deep` (`deep_sweep.py --targeted`): its rules, texts and units, which the sweep driver cuts and runs as it runs the exhaustive sweep's ([`crate::sweep_run`]), and its plan's counts, which `deep_sweep.plan_targeted` holds to the rules it counts in the same heads (`deep_sweep.targeted_key`, whose `settle:bk1-la4` class is `deep_sweep.targeted_rule`'s). The driver reads the settlement tables' heads here as `table.read_windows_head` reads them ([`crate::windows`]) and spells each certificate as `witness._token_text` spells its tokens ([`crate::spelling::Spelling`]).
//!
//! **The rules.** A rule is in the `settle:bk1-la4` class when it reads one glyph before its input and four after it: its backtrack and its fourth lookahead are not null. Each configuration's head ([`crate::windows::read_head`], its head file checked against the head's stamps and its line read as it streams) gives every rule's nine fields and every rule's certificate; its `config` must be the configuration, its `inputs` the head's `inputs` stamp, and its certificates one a rule.
//!
//! **The texts.** For each such rule of each settlement configuration, its certificate is spelled under its own configuration, or a guard certificate ([`GUARD_MARKER`] and a configuration) under the configuration it names, and its contexts are every text whose six positions take a family from its backtrack class, its input and its four lookahead classes, a family being the letters of the rune a label names before its first `.` or `@`, or a boundary label's character ([`crate::spelling::Spelling`]). A configuration's bases are its contexts and the certificates shaped under it, ordered by length and then by rank over the alphabet, the order the exhaustive sweep walks texts in. Each base gives a group: itself, unless an earlier group already holds it, and when it is a context, itself after each alphabet symbol. The groups keep no record of the texts placed: a base is already placed exactly when its text less its first symbol is a context, since that context's group, earlier in the order, holds the base as one of its variants, and no variant is ever placed twice, since a variant is one symbol longer than its base and every base of that length comes later. So a configuration is held as its bases alone, a few hundred thousand on the live tables, where its texts number in the millions.
//!
//! **The units.** Each configuration's groups, in order, are cut into units of at least the request's unit size, its last unit holding the rest, so a context's variants share one walk; a unit is a run of bases ([`Slice`]), and its texts are spelled, in sweep order, only when the unit is about to start ([`texts_input`]), in the form a unit reads on its standard input ([`crate::sweep::TextList`]), the one `sweep_exec._texts_input` writes for `shape`.

use std::collections::{HashMap, HashSet};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

use ams_kernel::certificate::GUARD_MARKER;

use crate::spelling::Spelling;
use crate::windows;

/// One base: its text as alphabet positions, whether it is a context, and whether its group holds it.
#[derive(Clone, Debug)]
struct Base {
    symbols: Box<[u8]>,
    context: bool,
    fresh: bool,
}

/// One configuration's targeted texts: its bases in sweep order, its own `settle:bk1-la4` rules, those among them whose certificate is a guard's, and its texts in all.
#[derive(Clone, Debug)]
pub struct ConfigTexts {
    pub config: String,
    bases: Vec<Base>,
    pub rules: u64,
    pub guards: u64,
    pub texts: u64,
}

/// A unit's texts: a run of one configuration's bases, `start` to `end`, and the count of texts their groups hold.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Slice {
    pub config: usize,
    pub start: usize,
    pub end: usize,
    pub texts: u64,
}

/// The targeted mode's plan: each settlement configuration's texts, in the request's order, the alphabet, and the units.
#[derive(Clone, Debug)]
pub struct Plan {
    pub configs: Vec<ConfigTexts>,
    pub alphabet: Vec<u32>,
    pub slices: Vec<Slice>,
}

/// A rule of the `settle:bk1-la4` class: its six slots' labels, backtrack, input and four lookaheads, an empty slot holding none.
#[derive(Debug, Default)]
struct TargetedRule {
    slots: [Vec<String>; 6],
}

/// What the plan reads of one configuration's head line: each rule, kept only when it is in the class, and each rule's certificate.
#[derive(Debug, Default)]
struct HeadRules {
    rules: Vec<Option<TargetedRule>>,
    certificates: Vec<Vec<String>>,
}

/// Plans the targeted mode, as the module docstring says, over the heads in `build` for the settlement configurations `configs`, the alphabet `alphabet` and the spec dump at `spec`, cutting units of at least `unit_texts` texts. `stopped` is read between configurations, so a stop signal is not held up by the whole plan.
pub fn plan(
    build: &Path,
    configs: &[String],
    alphabet: &[u32],
    spec: &str,
    unit_texts: u64,
    stopped: &AtomicBool,
) -> Result<Plan, String> {
    if alphabet.len() > usize::from(u8::MAX) + 1 {
        return Err(format!(
            "the alphabet holds {} symbols, more than a targeted text spells",
            alphabet.len()
        ));
    }
    let positions: HashMap<u32, u8> = alphabet
        .iter()
        .zip(0u8..=u8::MAX)
        .map(|(codepoint, position)| (*codepoint, position))
        .collect();
    let text = crate::read_input(spec)?;
    let spelling = Spelling::of(
        &ams_kernel::parse::parse_spec(&text).map_err(|error| format!("{spec}: {error}"))?,
    );
    drop(text);
    let place = |codepoints: &[u32], what: &dyn Fn() -> String| -> Result<Box<[u8]>, String> {
        codepoints
            .iter()
            .map(|codepoint| {
                positions.get(codepoint).copied().ok_or_else(|| {
                    format!(
                        "{} holds U+{codepoint:04X}, which is not a symbol of the alphabet",
                        what()
                    )
                })
            })
            .collect()
    };
    let mut contexts: Vec<HashSet<Box<[u8]>>> = vec![HashSet::new(); configs.len()];
    let mut certificates: Vec<HashSet<Box<[u8]>>> = vec![HashSet::new(); configs.len()];
    let mut rules = vec![0u64; configs.len()];
    let mut guards = vec![0u64; configs.len()];
    let mut families: HashMap<String, Box<[u8]>> = HashMap::new();
    for (at, config) in configs.iter().enumerate() {
        if stopped.load(Ordering::SeqCst) {
            return Err("stopped while planning".to_owned());
        }
        let head = read_rules(build, config)?;
        for (rule, tokens) in head.rules.iter().zip(&head.certificates) {
            let Some(rule) = rule else {
                continue;
            };
            rules[at] += 1;
            let (source, tokens) = if tokens.first().map(String::as_str) == Some(GUARD_MARKER) {
                guards[at] += 1;
                let Some(named) = tokens.get(1) else {
                    return Err(format!(
                        "{config}: a guard certificate names no configuration"
                    ));
                };
                let Some(source) = configs.iter().position(|other| other == named) else {
                    return Err(format!(
                        "{config}: a guard certificate names {named}, which is no settlement configuration"
                    ));
                };
                (source, &tokens[2..])
            } else {
                (at, &tokens[..])
            };
            let spelled = spelling
                .spell(tokens)
                .map_err(|error| format!("{config}: a certificate does not spell: {error}"))?;
            certificates[source].insert(place(&spelled, &|| {
                format!("{config}'s certificate {}", hex(&spelled))
            })?);
            let mut spellings: Vec<Vec<Box<[u8]>>> = Vec::with_capacity(6);
            for slot in &rule.slots {
                let mut found: Vec<Box<[u8]>> = Vec::with_capacity(slot.len());
                for label in slot {
                    let family = label
                        .split('@')
                        .next()
                        .unwrap_or(label)
                        .split('.')
                        .next()
                        .unwrap_or(label);
                    let symbols = match families.get(family) {
                        Some(symbols) => symbols.clone(),
                        None => {
                            let spelled =
                                spelling.spell(&[family.to_owned()]).map_err(|error| {
                                    format!(
                                        "{config}: the class member {label} does not spell: {error}"
                                    )
                                })?;
                            let symbols =
                                place(&spelled, &|| format!("{config}'s class member {label}"))?;
                            families.insert(family.to_owned(), symbols.clone());
                            symbols
                        }
                    };
                    if !found.contains(&symbols) {
                        found.push(symbols);
                    }
                }
                spellings.push(found);
            }
            for_each_product(&spellings, &mut |text| {
                contexts[at].insert(text.into());
            });
        }
    }
    let mut planned = Vec::with_capacity(configs.len());
    let mut slices = Vec::new();
    let symbols = u64::try_from(alphabet.len()).unwrap_or(u64::MAX);
    for (at, config) in configs.iter().enumerate() {
        let own_contexts = std::mem::take(&mut contexts[at]);
        let own_certificates = std::mem::take(&mut certificates[at]);
        let mut texts: Vec<Box<[u8]>> = own_contexts
            .iter()
            .chain(own_certificates.difference(&own_contexts))
            .cloned()
            .collect();
        texts.sort_unstable_by(|left, right| sweep_order(left, right));
        let bases: Vec<Base> = texts
            .into_iter()
            .map(|symbols| {
                let context = own_contexts.contains(&symbols);
                let fresh = symbols.is_empty() || !own_contexts.contains(&symbols[1..]);
                Base {
                    symbols,
                    context,
                    fresh,
                }
            })
            .collect();
        drop(own_contexts);
        let mut total = 0u64;
        let mut pending = 0u64;
        let mut start = 0usize;
        for (index, base) in bases.iter().enumerate() {
            let group = u64::from(base.fresh) + if base.context { symbols } else { 0 };
            if group == 0 {
                continue;
            }
            total += group;
            pending += group;
            if pending >= unit_texts {
                slices.push(Slice {
                    config: at,
                    start,
                    end: index + 1,
                    texts: pending,
                });
                start = index + 1;
                pending = 0;
            }
        }
        if pending > 0 {
            slices.push(Slice {
                config: at,
                start,
                end: bases.len(),
                texts: pending,
            });
        }
        planned.push(ConfigTexts {
            config: config.clone(),
            bases,
            rules: rules[at],
            guards: guards[at],
            texts: total,
        });
    }
    Ok(Plan {
        configs: planned,
        alphabet: alphabet.to_vec(),
        slices,
    })
}

/// The exhaustive sweep's order: by length, then by rank over the alphabet, which for texts of one length is their positions' order.
fn sweep_order(left: &[u8], right: &[u8]) -> std::cmp::Ordering {
    left.len().cmp(&right.len()).then_with(|| left.cmp(right))
}

/// Calls `each` with every concatenation that takes one item from each of `slots` in turn, as `itertools.product` gives them; none when a slot is empty.
fn for_each_product(slots: &[Vec<Box<[u8]>>], each: &mut dyn FnMut(Vec<u8>)) {
    fn walk(slots: &[Vec<Box<[u8]>>], prefix: &mut Vec<u8>, each: &mut dyn FnMut(Vec<u8>)) {
        let Some((first, rest)) = slots.split_first() else {
            each(prefix.clone());
            return;
        };
        for item in first {
            let mark = prefix.len();
            prefix.extend_from_slice(item);
            walk(rest, prefix, each);
            prefix.truncate(mark);
        }
    }
    if slots.iter().any(Vec::is_empty) {
        return;
    }
    walk(slots, &mut Vec::new(), each);
}

fn hex(codepoints: &[u32]) -> String {
    codepoints
        .iter()
        .map(|codepoint| format!("{codepoint:04X}"))
        .collect::<Vec<_>>()
        .join(":")
}

impl Plan {
    /// The texts of `slice` in sweep order, as alphabet positions.
    pub fn texts(&self, slice: &Slice) -> Vec<Box<[u8]>> {
        let symbols = u8::try_from(self.alphabet.len().saturating_sub(1)).unwrap_or(u8::MAX);
        let mut texts: Vec<Box<[u8]>> =
            Vec::with_capacity(usize::try_from(slice.texts).unwrap_or(0));
        for base in &self.configs[slice.config].bases[slice.start..slice.end] {
            if base.fresh {
                texts.push(base.symbols.clone());
            }
            if base.context {
                for symbol in 0..=symbols {
                    let mut variant = Vec::with_capacity(base.symbols.len() + 1);
                    variant.push(symbol);
                    variant.extend_from_slice(&base.symbols);
                    texts.push(variant.into());
                }
            }
        }
        texts.sort_unstable_by(|left, right| sweep_order(left, right));
        texts
    }

    /// The texts of `slice` as a unit reads them on its standard input, the form `sweep_exec._texts_input` writes for `shape`: one text a line, its code points in hexadecimal separated by spaces.
    pub fn texts_input(&self, slice: &Slice) -> Vec<u8> {
        let mut out = Vec::new();
        for text in self.texts(slice) {
            for (at, position) in text.iter().enumerate() {
                if at > 0 {
                    out.push(b' ');
                }
                out.extend_from_slice(
                    format!("{:X}", self.alphabet[usize::from(*position)]).as_bytes(),
                );
            }
            out.push(b'\n');
        }
        out
    }
}

/// One configuration's head and head file in `build`, read and checked as the module docstring says.
fn read_rules(build: &Path, config: &str) -> Result<HeadRules, String> {
    let head_path = build.join(windows::head_name(config));
    let head_path = head_path.to_string_lossy();
    let head = windows::read_head(&head_path)?;
    let name = windows::head_file_name(config);
    let raw = windows::head_file(build, config, &head)?;
    let line = windows::head_line(&name, &raw)?;
    drop(raw);
    let payload = std::str::from_utf8(&line[windows::WINDOWS_MARKER.len()..line.len() - 1])
        .map_err(|error| format!("{name}: {error}"))?;
    let at = |error: String| format!("{name}: the head line {error}");
    let mut reader = serde_json::Deserializer::from_str(payload);
    let read = serde::Deserializer::deserialize_map(&mut reader, head_line::LineVisitor)
        .and_then(|read| reader.end().map(|()| read))
        .map_err(|error| at(format!("does not read: {error}")))?;
    if let Some(missing) = crate::windows::HEAD_LINE_KEYS
        .iter()
        .find(|key| !read.keys.iter().any(|seen| seen == *key))
    {
        return Err(at(format!("has no {missing:?}")));
    }
    let (Some(found), Some(stamped), Some(rules), Some(certificates)) =
        (read.config, read.inputs, read.rules, read.certificates)
    else {
        unreachable!("every key the head line must hold was read")
    };
    if found != config {
        return Err(at(format!("is {found}'s, not {config}'s")));
    }
    if stamped != head.inputs {
        return Err(at(format!(
            "is stamped {stamped:?} where its head records {:?}",
            head.inputs
        )));
    }
    if certificates.len() != rules.len() {
        return Err(format!(
            "{config}: the table carries {} certificate(s) for {} rule(s)",
            certificates.len(),
            rules.len()
        ));
    }
    Ok(HeadRules {
        rules,
        certificates,
    })
}

/// The head line read as it streams, keeping only what the plan reads: a configuration's line is megabytes of JSON, mostly rules whose slots list every member.
mod head_line {
    use std::fmt;

    use serde::de::{self, Deserialize, Deserializer, IgnoredAny, MapAccess, SeqAccess, Visitor};

    use super::TargetedRule;

    /// The keys the line held, in order, and the values of the four the plan reads.
    #[derive(Default)]
    pub struct Line {
        pub keys: Vec<String>,
        pub config: Option<String>,
        pub inputs: Option<String>,
        pub rules: Option<Vec<Option<TargetedRule>>>,
        pub certificates: Option<Vec<Vec<String>>>,
    }

    /// Reads the line's object, refusing a key it holds twice and skipping the values of the keys the plan does not read.
    pub struct LineVisitor;

    impl<'de> Visitor<'de> for LineVisitor {
        type Value = Line;

        fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
            formatter.write_str("an object")
        }

        fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Line, A::Error> {
            let mut line = Line::default();
            while let Some(key) = map.next_key::<String>()? {
                if line.keys.contains(&key) {
                    return Err(de::Error::custom(format!("holds {key:?} twice")));
                }
                match key.as_str() {
                    "config" => line.config = Some(map.next_value()?),
                    "inputs" => line.inputs = Some(map.next_value()?),
                    "rules" => line.rules = Some(map.next_value::<Rules>()?.0),
                    "certificates" => line.certificates = Some(map.next_value()?),
                    _ => {
                        map.next_value::<IgnoredAny>()?;
                    }
                }
                line.keys.push(key);
            }
            Ok(line)
        }
    }

    /// Each rule, checked to be the nine fields `artifacts::write_windows` writes, `[input, five slots, outcome, provenance, joint]`, and kept when its backtrack and its fourth lookahead are not null.
    struct Rules(Vec<Option<TargetedRule>>);

    impl<'de> Deserialize<'de> for Rules {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RulesVisitor;
            impl<'de> Visitor<'de> for RulesVisitor {
                type Value = Rules;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a list of rules")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rules, A::Error> {
                    let mut rules = Vec::new();
                    while let Some(rule) = seq.next_element::<Rule>()? {
                        rules.push(rule.0);
                    }
                    Ok(Rules(rules))
                }
            }
            deserializer.deserialize_seq(RulesVisitor)
        }
    }

    struct Rule(Option<TargetedRule>);

    impl<'de> Deserialize<'de> for Rule {
        fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct RuleVisitor;
            impl<'de> Visitor<'de> for RuleVisitor {
                type Value = Rule;

                fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                    formatter.write_str("a rule's nine fields")
                }

                fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<Rule, A::Error> {
                    let short = |read: usize| de::Error::invalid_length(read, &RuleVisitor);
                    let input: String = seq.next_element()?.ok_or_else(|| short(0))?;
                    let mut slots: Vec<Option<Vec<String>>> = Vec::with_capacity(5);
                    for read in 1..6 {
                        slots.push(seq.next_element()?.ok_or_else(|| short(read))?);
                    }
                    seq.next_element::<String>()?.ok_or_else(|| short(6))?;
                    seq.next_element::<Vec<String>>()?.ok_or_else(|| short(7))?;
                    seq.next_element::<bool>()?.ok_or_else(|| short(8))?;
                    if seq.next_element::<IgnoredAny>()?.is_some() {
                        return Err(de::Error::invalid_length(10, &RuleVisitor));
                    }
                    if slots[0].is_none() || slots[4].is_none() {
                        return Ok(Rule(None));
                    }
                    let mut slots = slots.into_iter().map(Option::unwrap_or_default);
                    let backtrack = slots.next().unwrap_or_default();
                    let mut kept = TargetedRule::default();
                    kept.slots[0] = backtrack;
                    kept.slots[1] = vec![input];
                    for (at, slot) in slots.enumerate() {
                        kept.slots[2 + at] = slot;
                    }
                    Ok(Rule(Some(kept)))
                }
            }
            deserializer.deserialize_seq(RuleVisitor)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn base(symbols: &[u8], context: bool, fresh: bool) -> Base {
        Base {
            symbols: symbols.into(),
            context,
            fresh,
        }
    }

    /// A product takes one item from each slot in turn, the first slot slowest, and an empty slot gives none.
    #[test]
    fn a_product_concatenates_one_item_of_each_slot() {
        let slots: Vec<Vec<Box<[u8]>>> = vec![
            vec![[0u8].into(), [1u8, 2].into()],
            vec![[3u8].into()],
            vec![[4u8].into(), [5u8].into()],
        ];
        let mut found = Vec::new();
        for_each_product(&slots, &mut |text| found.push(text));
        assert_eq!(
            found,
            [
                vec![0, 3, 4],
                vec![0, 3, 5],
                vec![1, 2, 3, 4],
                vec![1, 2, 3, 5]
            ]
        );
        let mut none = 0;
        for_each_product(&[vec![[0u8].into()], Vec::new()], &mut |_| none += 1);
        assert_eq!(none, 0);
    }

    /// A unit's texts are its bases, each unless an earlier group holds it, and each context after every symbol, in sweep order; the group of a base that is a context's variant holds only its own variants.
    #[test]
    fn a_units_texts_are_its_groups_in_sweep_order() {
        let plan = Plan {
            configs: vec![ConfigTexts {
                config: "default".to_owned(),
                bases: vec![
                    base(&[1], true, true),
                    base(&[2, 0], false, true),
                    base(&[0, 1], true, false),
                ],
                rules: 1,
                guards: 0,
                texts: 1 + 3 + 1 + 3,
            }],
            alphabet: vec![0xE650, 0x20, 0x200C],
            slices: Vec::new(),
        };
        let slice = Slice {
            config: 0,
            start: 0,
            end: 3,
            texts: 8,
        };
        let texts: Vec<Vec<u8>> = plan.texts(&slice).into_iter().map(Vec::from).collect();
        assert_eq!(
            texts,
            [
                vec![1],
                vec![0, 1],
                vec![1, 1],
                vec![2, 0],
                vec![2, 1],
                vec![0, 0, 1],
                vec![1, 0, 1],
                vec![2, 0, 1]
            ]
        );
        assert_eq!(
            String::from_utf8(plan.texts_input(&Slice {
                end: 1,
                texts: 4,
                ..slice
            }))
            .expect("text"),
            "20\nE650 20\n20 20\n200C 20\n"
        );
    }
}
