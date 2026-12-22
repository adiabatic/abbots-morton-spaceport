//! Which texts a build's string replay walks: the last replay's record ([`read_record`]), the hash of the windows the fold imports across configurations ([`imports_digest`], `run_build.imports_digest`), how many texts a walk takes and leaves out ([`Symbols::split`]), which runes a rune's records read ([`rune_closure`], `spec_load.rune_closure`), and the families whose texts are walked ([`families`]). A narrowed walk is sound by induction only: it needs a passing full replay as its base and an unchanged structure stamp and imported windows at every step since, so whatever does not read or agree widens the walk to every text.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use ams_kernel::index::SpecIndex;
use ams_kernel::model::Sym;
use serde_json::{Map, Value};
use sha2::Digest as _;

use crate::pyjson::{Json, compact};
use crate::table_build::request::{Lines, unique_json};
use crate::tables::Import;

/// The form of the replay's record, which a record of another form is not read as.
pub const REPLAY_FORMAT: &str = "ams-replay/1";

/// The record's key for the combinations of the stylistic sets the replay covered, each with its counts, or with none when no text was walked. Only the record of a build that makes the table `every-set` holds it.
pub const COMBINATIONS: &str = "combinations";

/// Each rune by name, with itself and every rune its records read, however far.
pub type Closure = BTreeMap<String, BTreeSet<String>>;

/// The SHA-256 of every configuration's imported windows, the configurations in the order of their names: of `json.dumps({config: [[field, …], …]}, separators=(",", ":"))`.
pub fn imports_digest<'t>(tables: impl IntoIterator<Item = (&'t str, &'t [Import])>) -> String {
    let sorted: BTreeMap<&str, &[Import]> = tables.into_iter().collect();
    let members = sorted
        .into_iter()
        .map(|(config, imports)| {
            let rows = imports
                .iter()
                .map(|fields| Json::strs(fields.iter().map(String::as_str)));
            (config.to_owned(), Json::List(rows.collect()))
        })
        .collect();
    sha2::Sha256::digest(compact(&Json::Object(members)).as_bytes())
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// For each rune, itself, its trailing component and the runes its records name in `against`, followed through theirs.
pub fn rune_closure(index: &SpecIndex) -> Closure {
    let mut reads: BTreeMap<Sym, Vec<Sym>> = BTreeMap::new();
    for (name, rune) in index.runes() {
        let policy = &rune.policy;
        let records = [
            &policy.refuse,
            &policy.prefer,
            &policy.extend,
            &policy.contract,
            &policy.resolve,
        ];
        let against = records
            .into_iter()
            .flatten()
            .filter_map(|record| record.against.map(|(rune, _)| rune));
        let trailing = rune
            .sequence
            .as_ref()
            .and_then(|parts| parts.last().copied());
        let targets = trailing.into_iter().chain(against);
        reads.insert(
            *name,
            targets.filter(|target| index.is_modeled(*target)).collect(),
        );
    }
    let text = |symbol: Sym| index.resolve(symbol).to_owned();
    reads
        .keys()
        .map(|name| {
            let mut seen = BTreeSet::from([*name]);
            let mut frontier = vec![*name];
            while let Some(rune) = frontier.pop() {
                for target in reads.get(&rune).into_iter().flatten() {
                    if seen.insert(*target) {
                        frontier.push(*target);
                    }
                }
            }
            (text(*name), seen.into_iter().map(text).collect())
        })
        .collect()
}

/// The symbols a replay's texts are made of (`ams_kernel::replay::alphabet`), and which of them name each rune.
pub struct Symbols {
    count: usize,
    /// For each rune, the places of the symbols a text must hold one of to name it: its own, and those of its components for a ligature.
    naming: BTreeMap<String, BTreeSet<usize>>,
}

impl Symbols {
    pub fn of(index: &SpecIndex) -> Result<Self, String> {
        let alphabet = ams_kernel::replay::alphabet(index)?;
        let place = |rune: Sym| alphabet.iter().position(|token| token.rune() == Some(rune));
        let naming = index
            .runes()
            .iter()
            .map(|(name, rune)| {
                let parts = rune.sequence.iter().flatten().copied();
                let places = std::iter::once(*name).chain(parts).filter_map(place);
                (index.resolve(*name).to_owned(), places.collect())
            })
            .collect();
        Ok(Self {
            count: alphabet.len(),
            naming,
        })
    }

    pub fn count(&self) -> usize {
        self.count
    }

    /// The places of the symbols that name one of `runes`, or `None` for a name that is no rune.
    fn places(&self, runes: &[String]) -> Option<BTreeSet<usize>> {
        let mut named = BTreeSet::new();
        for rune in runes {
            named.extend(self.naming.get(rune)?);
        }
        Some(named)
    }

    /// What a replay narrowed to `groups` answers `--answer-groups` with: how many symbols there are, and each group with the places of the symbols that name one of its runes.
    pub fn read(&self, groups: &[&[String]]) -> Option<(Value, Value)> {
        let read = groups.iter().map(|runes| {
            let places = self.places(runes)?;
            Some(serde_json::json!({"families": runes, "positions": places}))
        });
        Some((
            self.count.into(),
            read.collect::<Option<Vec<Value>>>()?.into(),
        ))
    }

    /// How many texts of one symbol up to `longest` a replay walks and how many it skips: each text that names no rune of one of `groups`, the families it is narrowed to and a combination of the stylistic sets' own ([`ams_kernel::every_set::text_groups`]), and none when there are none. The texts that name a rune of every group are all of them less those that miss any, counted by inclusion and exclusion. `None` for a name that is no rune, or for more texts than can be counted.
    pub fn split(&self, longest: u32, groups: &[&[String]]) -> Option<(u64, u64)> {
        let texts = |symbols: usize| {
            (1..=longest).try_fold(0u64, |sum, length| {
                sum.checked_add(u64::try_from(symbols).ok()?.checked_pow(length)?)
            })
        };
        let places = groups.iter().map(|runes| self.places(runes));
        let wanted: Vec<BTreeSet<usize>> = places.collect::<Option<_>>()?;
        let mut walked = 0i128;
        for missed in 0..1usize.checked_shl(u32::try_from(wanted.len()).ok()?)? {
            let of = |place: usize| missed & (1 << place) != 0;
            let named: BTreeSet<&usize> = wanted
                .iter()
                .enumerate()
                .filter(|(place, _)| of(*place))
                .flat_map(|(_, named)| named)
                .collect();
            let without = i128::from(texts(self.count - named.len())?);
            walked += if missed.count_ones() % 2 == 0 {
                without
            } else {
                -without
            };
        }
        let walked = u64::try_from(walked).ok()?;
        Some((walked, texts(self.count)? - walked))
    }
}

/// The last replay's record at `path`, or `None` when there is none, or it is no regular file or not a JSON object that holds every key once, which walks every text.
pub fn read_record(path: &Path) -> Option<Map<String, Value>> {
    if !std::fs::metadata(path).ok()?.is_file() {
        return None;
    }
    match unique_json(&std::fs::read(path).ok()?) {
        Ok(Value::Object(record)) => Some(record),
        _ => None,
    }
}

/// The runes whose texts the replay walks, sorted: `None` for every text and an empty list when nothing moved since `previous`, the last record. `combinations` are the combinations of the stylistic sets this build replays against the table `every-set`, none for a build that has no such table: a record of a replay that covered any others, or none, is no base to narrow them from. `closure` is the spec's ([`rune_closure`]), `structure` and `runes` the stamp and the digests of this build and `imports` its [`imports_digest`].
pub fn families(
    closure: &Closure,
    previous: Option<&Map<String, Value>>,
    structure: &str,
    runes: &Lines,
    imports: &str,
    combinations: &[String],
) -> Option<Vec<String>> {
    let previous = previous?;
    let holds = |key: &str, text: &str| previous.get(key).and_then(Value::as_str) == Some(text);
    if !holds("format", REPLAY_FORMAT)
        || previous.get("pass") != Some(&Value::Bool(true))
        || !holds("structure", structure)
        || !holds("imports", imports)
    {
        return None;
    }
    if !combinations.is_empty() {
        let covered = previous.get(COMBINATIONS)?.as_object()?;
        if !covered.keys().eq(combinations) {
            return None;
        }
    }
    let recorded = previous.get("runes")?.as_object()?;
    if recorded
        .keys()
        .any(|name| !runes.iter().any(|(held, _)| held == name))
    {
        return None;
    }
    let moved: BTreeSet<&str> = runes
        .iter()
        .filter(|(name, digest)| recorded.get(name).and_then(Value::as_str) != Some(digest))
        .map(|(name, _)| name.as_str())
        .collect();
    Some(
        closure
            .iter()
            .filter(|(_, reads)| reads.iter().any(|name| moved.contains(name.as_str())))
            .map(|(name, _)| name.clone())
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    const MINI: &str = include_str!("../../tests/fixtures/mini-spec.json");

    fn closure_of(edit: impl FnOnce(&mut Value)) -> Closure {
        let mut dump: Value = serde_json::from_str(MINI).expect("JSON");
        edit(&mut dump);
        let spec = ams_kernel::parse::parse_spec(&dump.to_string()).expect("a dump");
        rune_closure(&SpecIndex::new(spec))
    }

    fn names(names: &[&str]) -> BTreeSet<String> {
        names.iter().map(|name| (*name).to_owned()).collect()
    }

    /// Adds to `rune` a record of `kind` that names `other` in `against`.
    fn name(dump: &mut Value, rune: &str, kind: &str, other: &str) {
        let mut record = dump["runes"]["qsPea"]["policy"]["extend"][0].clone();
        record["kind"] = kind.into();
        record["against"] = serde_json::json!([other, null]);
        let records = dump["runes"][rune]["policy"][kind].as_array_mut();
        records.expect("records").push(record);
    }

    /// A narrowed walk takes the texts that hold a named letter, or any component of a named ligature, and leaves out the rest of the mini fixture's twelve symbols' texts.
    #[test]
    fn a_walk_s_texts_are_counted_from_the_families() {
        let spec = ams_kernel::parse::parse_spec(MINI).expect("a dump");
        let symbols = Symbols::of(&SpecIndex::new(spec)).expect("an alphabet");
        assert_eq!(symbols.count(), 12);
        let split = |longest: u32, families: &[&str]| {
            let families: Vec<String> = families.iter().map(|name| (*name).to_owned()).collect();
            symbols.split(longest, &[&families])
        };
        assert_eq!(symbols.split(2, &[]), Some((156, 0)));
        assert_eq!(split(2, &[]), Some((0, 156)));
        // 11 texts of one symbol and 121 of two leave ·It out.
        assert_eq!(split(2, &["qsIt"]), Some((24, 132)));
        assert_eq!(split(1, &["qsIt"]), Some((1, 11)));
        // ·Tea+Oy is named by ·Tea and by ·Oy: 10 and 100 texts hold neither.
        assert_eq!(split(2, &["qsTea_qsOy"]), Some((46, 110)));
        assert_eq!(split(2, &["qsOy", "qsTea_qsOy"]), Some((46, 110)));
        assert_eq!(split(3, &["qsIt", "qsTea_qsOy"]), Some((1065, 819)));
        assert_eq!(split(2, &["qsZoo"]), None);
        assert_eq!(symbols.split(18, &[]), None);
    }

    /// A combination's walk takes the texts that hold a letter of each group, narrowed to the families too when there are any: of the twelve symbols' texts, those that are left once each that misses one is taken out.
    #[test]
    fn a_combination_s_texts_are_counted_from_its_groups() {
        let spec = ams_kernel::parse::parse_spec(MINI).expect("a dump");
        let symbols = Symbols::of(&SpecIndex::new(spec)).expect("an alphabet");
        let split = |longest: u32, families: Option<&[&str]>, groups: &[&[&str]]| {
            let owned = |names: &[&str]| names.iter().map(|name| (*name).to_owned()).collect();
            let families: Option<Vec<String>> = families.map(owned);
            let groups: Vec<Vec<String>> = groups.iter().map(|group| owned(group)).collect();
            let groups: Vec<&[String]> = families
                .as_deref()
                .into_iter()
                .chain(groups.iter().map(Vec::as_slice))
                .collect();
            symbols.split(longest, &groups)
        };
        assert_eq!(split(2, None, &[&["qsIt"]]), Some((24, 132)));
        // ·It·Pea and ·Pea·It.
        assert_eq!(split(2, None, &[&["qsIt"], &["qsPea"]]), Some((2, 154)));
        // ·It alone and doubled hold a letter of both groups; the others pair ·It or ·May with ·Pea, ·It or ·May.
        let shared: &[&[&str]] = &[&["qsIt", "qsPea"], &["qsIt", "qsMay"]];
        assert_eq!(split(1, None, shared), Some((1, 11)));
        assert_eq!(split(2, None, shared), Some((1 + 23 + 2, 130)));
        assert_eq!(split(2, Some(&["qsPea"]), shared), Some((4, 152)));
        assert_eq!(split(1, None, &[&["qsIt"], &["qsPea"]]), Some((0, 12)));
        assert_eq!(split(2, None, &[&["qsZoo"]]), None);
    }

    /// Every rune closes over itself, and a ligature over its trailing component and not its leading one.
    #[test]
    fn every_rune_closes_over_itself_and_a_ligature_over_its_trailing_component() {
        let closure = closure_of(|_| {});
        let letters = [
            "qsPea", "qsTea", "qsDay", "qsSee", "qsMay", "qsLow", "qsIt", "qsOy", "qsUtter",
        ];
        assert_eq!(closure.len(), letters.len() + 2);
        for letter in letters {
            assert_eq!(closure[letter], names(&[letter]));
        }
        assert_eq!(closure["qsTea_qsOy"], names(&["qsOy", "qsTea_qsOy"]));
        assert_eq!(
            closure["qsDay_qsUtter"],
            names(&["qsDay_qsUtter", "qsUtter"])
        );
    }

    /// A record of any kind that names a rune in `against` brings it and all it reads, however far and round a loop, and a rune the spec does not model brings nothing.
    #[test]
    fn a_record_against_a_rune_joins_the_closure_with_all_it_reads() {
        for kind in ["refuse", "prefer", "extend", "contract", "resolve"] {
            let closure = closure_of(|dump| name(dump, "qsMay", kind, "qsDay_qsUtter"));
            let read = names(&["qsDay_qsUtter", "qsMay", "qsUtter"]);
            assert_eq!(closure["qsMay"], read, "{kind}");
        }
        let closure = closure_of(|dump| {
            name(dump, "qsMay", "resolve", "qsPea");
            name(dump, "qsPea", "resolve", "qsIt");
            name(dump, "qsIt", "resolve", "qsMay");
            name(dump, "qsLow", "resolve", "qsZoo");
        });
        for rune in ["qsMay", "qsPea", "qsIt"] {
            assert_eq!(closure[rune], names(&["qsIt", "qsMay", "qsPea"]));
        }
        assert_eq!(closure["qsLow"], names(&["qsLow"]));
    }

    fn lines(runes: &[(&str, &str)]) -> Lines {
        runes
            .iter()
            .map(|(name, digest)| ((*name).to_owned(), (*digest).to_owned()))
            .collect()
    }

    /// The hash of the imports is of the configurations in the order of their names, whatever order they come in: the expected one is `run_build.imports_digest`'s of the same tables.
    #[test]
    fn the_imports_digest_is_the_pythons_and_is_of_no_order() {
        let window: Import = [
            "qsPea",
            "qsTea.full",
            "qsMay@",
            "#NA",
            "#NA",
            "#NA",
            "qsPea.half",
            "default",
        ]
        .map(str::to_owned);
        let held = std::slice::from_ref(&window);
        let digest = "86e90adaeda9e68d82d0e8268c5faebaab8bb57eeae8a3ca2aed5b38e2847b0d";
        assert_eq!(imports_digest([("ss03", held), ("default", &[])]), digest);
        assert_eq!(
            imports_digest([("default", &[][..]), ("ss03", held)]),
            digest
        );
        assert_ne!(
            imports_digest([("ss03", &[][..]), ("default", &[])]),
            digest
        );
        assert_ne!(
            imports_digest([("ss03", &[][..]), ("default", held)]),
            digest
        );
    }

    fn record(runes: &[(&str, &str)]) -> Value {
        let runes: Map<String, Value> = runes
            .iter()
            .map(|(name, digest)| ((*name).to_owned(), Value::from(*digest)))
            .collect();
        serde_json::json!({
            "format": "ams-replay/1", "max_length": 4, "families": null, "walked": true, "configs": {}, "structure": "s1", "runes": runes, "imports": "i1", "pass": true, "error": null,
        })
    }

    const RUNES: &[(&str, &str)] = &[("a", "1"), ("b", "2"), ("c", "3")];

    /// `b` reads `a`, and `c` nothing.
    fn small() -> Closure {
        [("a", &["a"][..]), ("b", &["a", "b"]), ("c", &["c"])]
            .into_iter()
            .map(|(rune, reads)| (rune.to_owned(), names(reads)))
            .collect()
    }

    fn walked(record: &Value, runes: &[(&str, &str)]) -> Option<Vec<String>> {
        families(&small(), record.as_object(), "s1", &lines(runes), "i1", &[])
    }

    #[test]
    fn only_what_moved_and_what_reads_it_is_walked() {
        assert_eq!(walked(&record(RUNES), RUNES), Some(Vec::new()));
        let moved = |runes: &[(&str, &str)]| walked(&record(RUNES), runes).expect("narrowed");
        assert_eq!(moved(&[("a", "9"), ("b", "2"), ("c", "3")]), ["a", "b"]);
        assert_eq!(moved(&[("c", "9"), ("b", "2"), ("a", "1")]), ["c"]);
        // A digest of no rune of the spec moves nothing, and a rune the record lacks is one that moved.
        assert!(moved(&[("a", "1"), ("b", "2"), ("c", "3"), ("new", "4")]).is_empty());
        assert_eq!(
            walked(&record(&[("a", "1"), ("b", "2")]), RUNES),
            Some(vec!["c".to_owned()])
        );
    }

    /// Combinations are narrowed only from a record of a replay that covered the same ones, in a build that makes their table; one that has no such table reads past them.
    #[test]
    fn combinations_the_last_replay_did_not_cover_are_walked_whole() {
        let combinations = ["ss03+ss05".to_owned(), "ss05+ss07".to_owned()];
        let walked = |record: &Value, combinations: &[String]| {
            let record = record.as_object();
            families(&small(), record, "s1", &lines(RUNES), "i1", combinations)
        };
        assert_eq!(walked(&record(RUNES), &combinations), None);
        let mut covered = record(RUNES);
        covered[COMBINATIONS] = serde_json::json!({"ss03+ss05": {}, "ss05+ss07": {}});
        assert_eq!(walked(&covered, &combinations), Some(Vec::new()));
        assert_eq!(walked(&covered, &combinations[..1]), None);
        assert_eq!(walked(&covered, &[]), Some(Vec::new()));
    }

    /// Whatever is no green base of this build's structure and imports walks every text.
    #[test]
    fn a_record_that_is_no_base_walks_every_text() {
        let digests = lines(RUNES);
        assert_eq!(families(&small(), None, "s1", &digests, "i1", &[]), None);
        for (key, value) in [
            ("format", Value::from("ams-replay/0")),
            ("pass", Value::from(false)),
            ("pass", Value::from("true")),
            ("structure", Value::from("s0")),
            ("imports", Value::from("i2")),
            ("runes", Value::Null),
            ("runes", serde_json::json!(["a"])),
            (
                "runes",
                serde_json::json!({"a": "1", "b": "2", "c": "3", "gone": "4"}),
            ),
        ] {
            let mut other = record(RUNES);
            other[key] = value;
            assert_eq!(walked(&other, RUNES), None, "{key}");
            other.as_object_mut().expect("an object").remove(key);
            assert_eq!(walked(&other, RUNES), None, "no {key}");
        }
    }

    /// A record that is not there, does not read, or holds a key twice is no record.
    #[test]
    fn a_record_that_does_not_read_is_none() {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR")).join("target/test-scratch/narrow");
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("makeable");
        let path = directory.join("replay_summary.json");
        assert!(read_record(&path).is_none());
        for (text, reads) in [
            ("{\"pass\": true}", true),
            ("{\"pass\": true, \"pass\": true}", false),
            ("{\"pass\": true", false),
            ("[]", false),
            ("", false),
        ] {
            std::fs::write(&path, text).expect("writable");
            assert_eq!(read_record(&path).is_some(), reads, "{text}");
        }
    }
}
