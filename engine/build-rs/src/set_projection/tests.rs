use super::*;
use crate::literals::Codepoint;
use crate::settle::{Modes, Outcome, Request, Settler};
use ams_kernel::index::fixtures::{condition, index_of, names, record, when};

/// The rune files' dump narrowed to ·It, ·May, ·No, ·Owe, ·Oy, ·Tea and ·Tea+Oy, and the derived spec of it. The derived one was written by the prototype of the design and not by the kernel, so it is a second author's reading of the same definition. Neither tracks the rune files: the check compares the two with each other.
const ORIGINAL: &str = include_str!("../../tests/fixtures/check-sets/original.json");
const DERIVED: &str = include_str!("../../tests/fixtures/check-sets/derived.json");

const TEAS: [&str; 4] = ["qsTea", "qsTea@ss03", "qsTea@ss05", "qsTea@ss03_ss05"];

fn specs() -> (Value, Value) {
    let read = |text| serde_json::from_str(text).expect("the fixture is JSON");
    (read(ORIGINAL), read(DERIVED))
}

fn outcome(original: &Value, derived: &Value) -> Result<String, String> {
    check(
        &index_of(&original.to_string()),
        &index_of(&derived.to_string()),
    )
    .map(|passed| passed.to_string())
    .map_err(|faults| faults.to_string())
}

/// The fault lines the check gives for the fixture's derived spec after `mutate`, each checked to name no copy by its name in the derived spec.
fn faults(mutate: impl FnOnce(&mut Value)) -> Vec<String> {
    let (original, mut derived) = specs();
    mutate(&mut derived);
    fault_lines(&original, &derived)
}

fn fault_lines(original: &Value, derived: &Value) -> Vec<String> {
    let message = outcome(original, derived).expect_err("the mutation is a fault");
    assert!(!message.contains('@'), "{message}");
    message
        .lines()
        .skip(1)
        .map(|line| line.trim_start().to_owned())
        .collect()
}

fn policy<'v>(spec: &'v mut Value, rune: &str, kind: &str) -> &'v mut Vec<Value> {
    spec["runes"][rune]["policy"][kind]
        .as_array_mut()
        .expect("a policy list")
}

/// A record in the dump's form, written at `made-up.yaml`'s `path`.
fn made(kind: &str, path: &str, fields: &[(&str, &str)]) -> Value {
    let kind = format!("\"{kind}\"");
    let provenance = names(&["made-up.yaml", path]);
    let mut all = vec![("kind", kind.as_str()), ("provenance", provenance.as_str())];
    all.extend_from_slice(fields);
    serde_json::from_str(&record(&all)).expect("a record is JSON")
}

fn family(letters: &[&str]) -> String {
    condition(&[("family", &names(letters))])
}

#[test]
fn the_prototypes_derived_spec_gives_back_the_original() {
    let (original, derived) = specs();
    assert_eq!(
        outcome(&original, &derived).expect("the fixture passes"),
        "all 16 combinations of ss03, ss04, ss05 and ss07 give back the original spec; the sets change ·It, ·Owe and ·Tea"
    );
}

/// A spec whose sets change no letter is its own derived spec.
#[test]
fn a_spec_without_sets_is_checked_against_itself() {
    let (mut original, _) = specs();
    for rune in ["qsIt", "qsOwe", "qsTea"] {
        for (_, stance) in original["runes"][rune]["stances"]
            .as_object_mut()
            .expect("stances")
        {
            stance["surface"]["unlocks"] = json!([]);
        }
    }
    for (rune, kind) in [("qsMay", "extend"), ("qsMay", "refuse")] {
        policy(&mut original, rune, kind).retain(|record| record["when"]["feature"].is_null());
    }
    let same = original.clone();
    assert_eq!(
        outcome(&original, &same).expect("nothing changes"),
        "no set changes a letter, and the derived spec is the original one"
    );
}

#[test]
fn a_dropped_unlock_is_named_with_the_sets_that_miss_it() {
    let lines = faults(|derived| {
        derived["runes"]["qsOwe@ss07"]["stances"]["sole"]["surface"]["unlocks"] = json!([]);
    });
    assert_eq!(
        lines,
        [
            "·Owe with ss07 on: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml does not apply, and by the rune file it does"
        ]
    );
}

/// The derived spec is settled with every set on, so an unlock left on a copy without its set applies whatever its `feature:` says.
#[test]
fn an_unlock_kept_on_the_copy_without_its_set_is_a_fault() {
    let lines = faults(|derived| {
        let kept = derived["runes"]["qsOwe@ss07"]["stances"]["sole"]["surface"]["unlocks"].clone();
        derived["runes"]["qsOwe"]["stances"]["sole"]["surface"]["unlocks"] = kept;
    });
    assert_eq!(
        lines,
        [
            "·Owe with ss07 off: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml applies, and the rune file turns it on only with ss07"
        ]
    );
}

/// ·May's `policy.refuse[2]` is turned on by ss03 and names ·Tea in its `right:`.
fn narrow(derived: &mut Value, copies: &[&str]) {
    let gated = policy(derived, "qsMay", "refuse")
        .iter_mut()
        .find(|record| record["provenance"][1] == "policy.refuse[2]")
        .expect("·May's set-gated refuse");
    assert_eq!(
        gated["when"]["right"]["family"],
        json!(["qsTea@ss03", "qsTea@ss03_ss05"])
    );
    gated["when"]["right"]["family"] = json!(copies);
}

#[test]
fn a_record_not_narrowed_applies_with_its_set_off() {
    assert_eq!(
        faults(|derived| narrow(derived, &TEAS)),
        [
            "·May with ss03 off: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml applies, and the rune file turns it on only with ss03"
        ]
    );
}

#[test]
fn a_record_narrowed_too_far_is_missing_where_it_should_apply() {
    assert_eq!(
        faults(|derived| narrow(derived, &["qsTea@ss03"])),
        [
            "·May: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml names ·Tea in `when.right.family` only with ss03 on and ss05 off, and must name exactly the copies of ·Tea with ss03 on",
            "·May with ss03 and ss05 on: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml does not apply, and by the rune file it does"
        ]
    );
}

/// A condition that names several letters loses one of them under the subsets whose copy it leaves out, and the message gives the field with the letters it has and should have.
#[test]
fn a_right_condition_that_leaves_out_a_copy_is_named_by_field() {
    let (mut original, mut derived) = specs();
    let refuse = |letters: &[&str]| {
        made(
            "refuse",
            "policy.refuse[9]",
            &[("when", &when(&[("right", &family(letters))]))],
        )
    };
    policy(&mut original, "qsNo", "refuse").push(refuse(&["qsTea", "qsMay"]));
    policy(&mut derived, "qsNo", "refuse").push(refuse(&[
        "qsTea",
        "qsTea@ss03",
        "qsTea@ss03_ss05",
        "qsMay",
    ]));
    assert_eq!(
        fault_lines(&original, &derived),
        [
            "·No: `policy.refuse[9]` in made-up.yaml names ·Tea in `when.right.family` only with ss03 and ss05 off, or with ss03 on and ss05 off, or with ss03 and ss05 on, and must name every copy of ·Tea or none",
            "·No with ss05 on and ss03 off: `policy.refuse[9]` in made-up.yaml has `when.right.family` wrong: it leaves out ·Tea"
        ]
    );
}

#[test]
fn a_missing_copy_is_named_by_its_sets() {
    assert_eq!(
        faults(|derived| {
            derived["runes"]
                .as_object_mut()
                .expect("runes")
                .shift_remove("qsTea@ss03_ss05");
        }),
        [
            "·Tea: the copy with ss03 and ss05 on is missing, so no text with those sets can be spelled"
        ]
    );
}

/// A copy for a set that does not change the letter, a copy of a letter no set changes, a letter the rune files do not have, and a copy whose sets are named out of order are each extra.
#[test]
fn an_extra_copy_is_named_by_its_sets() {
    for (from, name, line) in [
        (
            "qsTea@ss05",
            "qsTea@ss07",
            "·Tea: the copy with ss07 on is extra: ·Tea changes by ss03 and ss05 alone",
        ),
        (
            "qsMay",
            "qsMay@ss05",
            "·May: the copy with ss05 on is extra: no set changes ·May",
        ),
        (
            "qsMay",
            "qsFee",
            "·Fee: it is a letter the rune files do not have",
        ),
        (
            "qsTea@ss03_ss05",
            "qsTea@ss05_ss03",
            "·Tea: the copy with ss05 and ss03 on is a second copy for that state, or is not named by its sets in order",
        ),
    ] {
        let lines = faults(|derived| {
            let mut copy = derived["runes"][from].clone();
            copy["name"] = json!(name);
            copy["codepoint"] = json!(0xF_FFFF);
            derived["runes"][name] = copy;
        });
        assert_eq!(lines, [line], "{name}");
    }
}

/// Two copies with one code point cannot be told apart in a text, and a copy without one is in no text.
#[test]
fn a_copy_has_a_code_point_of_its_own() {
    assert_eq!(
        faults(|derived| {
            derived["runes"]["qsTea@ss05"]["codepoint"] = json!(0xE652);
            derived["registry"]["families"]["qsTea@ss05"]["codepoint"] = json!(0xE652);
        }),
        [
            "·Tea: the code point of the copy with ss05 on and ss03 off is U+E652, which another letter has too"
        ]
    );
    assert_eq!(
        faults(|derived| {
            derived["runes"]["qsTea@ss05"]["codepoint"] = Value::Null;
            derived["registry"]["families"]["qsTea@ss05"]["codepoint"] = Value::Null;
        }),
        [
            "·Tea: the code point of the copy with ss05 on and ss03 off is missing, so no text can hold the copy"
        ]
    );
}

/// ·It's `policy.refuse[5]` names ·Owe in its `left:`. No subset shows the fault under every copy of ·It, because the projection takes a letter in a left slot for any of its copies.
#[test]
fn a_narrowed_left_slot_is_a_fault() {
    let lines = faults(|derived| {
        for it in ["qsIt", "qsIt@ss04"] {
            let refuse = policy(derived, it, "refuse")
                .iter_mut()
                .find(|record| record["provenance"][1] == "policy.refuse[5]")
                .expect("·It's refuse after ·Owe");
            assert_eq!(
                refuse["when"]["left"]["family"],
                json!(["qsOwe", "qsOwe@ss07"])
            );
            refuse["when"]["left"]["family"] = json!(["qsOwe@ss07"]);
        }
    });
    assert_eq!(
        lines,
        [
            "·It: `policy.refuse[5]` in glyph_data/runes/qsIt.yaml names ·Owe in `when.left.family` only with ss07 on, and must name every copy of ·Owe or none"
        ]
    );
}

/// ·It named only with ss04 off is found wherever a condition, a group or a class can name a letter, and naming both its copies there passes.
#[test]
fn a_letter_named_in_part_is_found_wherever_a_name_stands() {
    let read = |text: String| -> Value { serde_json::from_str(&text).expect("JSON") };
    let excepting =
        |letters: &[&str]| read(condition(&[("except_", &format!("[{}]", family(letters)))]));
    let chained = |letters: &[&str]| read(condition(&[("then", &family(letters))]));
    let plain = |letters: &[&str]| read(family(letters));
    type Place<'a> = (&'a str, &'a dyn Fn(&mut Value, &[&str]));
    let refuse = |spec: &mut Value, side: &str, condition: Value| {
        let mut record = made("refuse", "x", &[("when", &when(&[]))]);
        record["when"][side] = condition;
        policy(spec, "qsMay", "refuse").push(record);
    };
    let unlock = |spec: &mut Value, side: &str, condition: Value| {
        for owe in ["qsOwe", "qsOwe@ss07"] {
            let Some(rune) = spec["runes"].get_mut(owe) else {
                continue;
            };
            if let Some(unlock) = rune["stances"]["sole"]["surface"]["unlocks"].get_mut(0) {
                if unlock["when"].is_null() {
                    unlock["when"] = read(when(&[]));
                }
                unlock["when"][side] = condition.clone();
            }
        }
    };
    let scope = |spec: &mut Value, side: &str, condition: Value| {
        let row = &mut spec["runes"]["qsMay"]["stances"];
        let (_, stance) = row
            .as_object_mut()
            .expect("stances")
            .iter_mut()
            .next()
            .expect("a stance");
        let (_, row) = stance["surface"][side]
            .as_object_mut()
            .expect("rows")
            .iter_mut()
            .next()
            .expect("a row");
        row["scope"] = json!([condition]);
    };
    let unlocked = "·Owe: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml";
    let places: [Place<'_>; 13] = [
        (
            "·May: `x` in made-up.yaml names ·It in `when.left.family`",
            &|spec, its| refuse(spec, "left", plain(its)),
        ),
        (
            "·May: `x` in made-up.yaml names ·It in `when.left.except[0].family`",
            &|spec, its| refuse(spec, "left", excepting(its)),
        ),
        (
            "·May: `x` in made-up.yaml names ·It in `when.right.family`",
            &|spec, its| refuse(spec, "right", plain(its)),
        ),
        (
            "·May: `x` in made-up.yaml names ·It in `when.right.except[0].family`",
            &|spec, its| refuse(spec, "right", excepting(its)),
        ),
        (
            "·May: `x` in made-up.yaml names ·It in `when.right.then.family`",
            &|spec, its| refuse(spec, "right", chained(its)),
        ),
        (
            &format!("{unlocked} names ·It in `when.left.family`"),
            &|spec, its| unlock(spec, "left", plain(its)),
        ),
        (
            &format!("{unlocked} names ·It in `when.left.except[0].family`"),
            &|spec, its| unlock(spec, "left", excepting(its)),
        ),
        (
            &format!("{unlocked} names ·It in `when.right.family`"),
            &|spec, its| unlock(spec, "right", plain(its)),
        ),
        (".surface.entries.", &|spec, its| {
            scope(spec, "entries", plain(its))
        }),
        (".surface.exits.", &|spec, its| {
            scope(spec, "exits", plain(its))
        }),
        (".surface.exits.", &|spec, its| {
            scope(spec, "exits", chained(its))
        }),
        ("·May: `policy.groups.made-up` names ·It", &|spec, its| {
            spec["runes"]["qsMay"]["policy"]["groups"]["made-up"] = json!(its);
        }),
        (
            "the script registry: `predicate_classes.made-up` names ·It",
            &|spec, its| {
                spec["registry"]["predicate_classes"]["made-up"] = json!(its);
            },
        ),
    ];
    for (start, place) in places {
        let (mut original, right) = specs();
        place(&mut original, &["qsIt"]);
        let mut whole = right.clone();
        place(&mut whole, &["qsIt", "qsIt@ss04"]);
        assert!(outcome(&original, &whole).is_ok(), "{start}");
        let mut part = right.clone();
        place(&mut part, &["qsIt"]);
        let lines = fault_lines(&original, &part);
        assert!(
            lines.iter().any(|line| line.contains(start)
                && line.ends_with("only with ss04 off, and must name every copy of ·It or none")),
            "{start}: {lines:#?}"
        );
        let mut none = right;
        place(&mut none, &[]);
        assert!(outcome(&original, &none).is_err(), "{start}");
    }
}

/// ·Owe's own group names ·Owe, and each copy of ·Owe names only itself there. With ss07 on, the middle letter of ·Owe·Owe·Owe would lose the contraction the group gives it, and another letter's `class:` reads the same group.
#[test]
fn a_letters_own_group_names_every_copy() {
    let round = |spec: &mut Value, rune: &str, owes: &[&str]| {
        let mut members = vec!["qsNo"];
        members.extend_from_slice(owes);
        spec["runes"][rune]["policy"]["groups"]["round"] = json!(members);
    };
    let (mut original, derived) = specs();
    round(&mut original, "qsOwe", &["qsOwe"]);
    let copies = ["qsOwe", "qsOwe@ss07"];
    let (mut whole, mut own) = (derived.clone(), derived);
    for owe in copies {
        round(&mut whole, owe, &copies);
        round(&mut own, owe, &[owe]);
    }
    assert!(outcome(&original, &whole).is_ok());
    assert_eq!(
        fault_lines(&original, &own),
        [
            "·Owe: `policy.groups.round` names ·Owe only with ss07 off, and must name every copy of ·Owe or none",
            "·Owe: `policy.groups.round` names ·Owe only with ss07 on, and must name every copy of ·Owe or none",
        ]
    );
}

/// A record of ·It that its own set turns on, before ·It: the copy with the set off holds it too, with a `right:` that only the copies with the set on answer. Every subset gives the rune file back, and the engine counts the prefer as met while the slot is unknown.
#[test]
fn a_letters_own_gated_prefer_is_not_kept_on_the_copy_without_its_set() {
    let prefer = |its: &[&str]| {
        let when = when(&[("right", &family(its)), ("feature", "\"ss04\"")]);
        made(
            "prefer",
            "x",
            &[
                ("when", &when),
                ("mode", "\"absolute\""),
                ("cell", r#"{"entry":"none"}"#),
            ],
        )
    };
    let (mut original, mut derived) = specs();
    policy(&mut original, "qsIt", "prefer").push(prefer(&["qsIt"]));
    policy(&mut derived, "qsIt@ss04", "prefer").push(prefer(&["qsIt", "qsIt@ss04"]));
    assert!(outcome(&original, &derived).is_ok());
    policy(&mut derived, "qsIt", "prefer").push(prefer(&["qsIt@ss04"]));
    let lines = fault_lines(&original, &derived);
    assert_eq!(
        lines[0],
        "·It: `x` in made-up.yaml names ·It in `when.right.family` only with ss04 on, and must name every copy of ·It or none"
    );
}

/// A derived record that departs from the rune file's in one field has that fault alone: the copies its `right:` names are still those the rune file's set asks for.
#[test]
fn a_wrong_field_of_a_gated_record_is_its_only_fault() {
    assert_eq!(
        faults(|derived| {
            let gated = policy(derived, "qsMay", "refuse")
                .iter_mut()
                .find(|record| record["provenance"][1] == "policy.refuse[2]")
                .expect("·May's set-gated refuse");
            gated["when"]["word"] = json!("final");
        }),
        [
            "·May with ss03 on: `policy.refuse[2]` in glyph_data/runes/qsMay.yaml has `when.word` wrong: it is `final`, and should be nothing"
        ]
    );
}

/// A record of ·Tea that ss05 turns on, before ·Tea, is on the copies with ss05 on. Next to any of them in a text someone can type stands another, so the `right:` of a record that is ranked may name every copy or those, and nothing between. A refuse or a resolve names every copy.
#[test]
fn a_letters_own_gated_record_names_every_copy_or_those_with_its_set_on() {
    let prefer = json!({"mode": "absolute", "cell": {"exit": "none"}});
    let extend = json!({"exit": "baseline", "by": 1});
    let with = |kind: &str, fields: &Value, teas: &[&str]| {
        let own = |teas: &[&str]| {
            ranked(
                kind,
                "own",
                [Value::Null, named(teas)],
                Some("ss05"),
                fields,
            )
        };
        let held: Vec<(&str, Value)> = SS05_TEAS.iter().map(|tea| (*tea, own(teas))).collect();
        with_records(&[("qsTea", own(&["qsTea"]), &held)])
    };
    assert!(with("prefer", &prefer, &TEAS).is_ok());
    assert!(with("prefer", &prefer, &SS05_TEAS).is_ok());
    assert!(with("extend", &extend, &TEAS).is_ok());
    assert!(with("extend", &extend, &SS05_TEAS).is_ok());
    let refuse = json!({"exit": "baseline"});
    assert!(with("refuse", &refuse, &TEAS).is_ok());
    assert_eq!(
        with("prefer", &prefer, &["qsTea@ss05"]).expect_err("one is missing")[0],
        "·Tea: `own` in made-up.yaml names ·Tea in `when.right.family` only with ss05 on and ss03 off, and must name exactly the copies of ·Tea with ss05 on"
    );
    assert_eq!(
        with("refuse", &refuse, &SS05_TEAS).expect_err("two are missing"),
        [
            "·Tea: `own` in made-up.yaml names ·Tea in `when.right.family` only with ss05 on and ss03 off, or with ss03 and ss05 on, and must name every copy of ·Tea or none"
        ]
    );
}

/// What the rest of a `when:` asks does not spare a record its `right:`. ·May's says by an `except:` of every letter that nothing stands before it, and with ss04 off it is no more on than any other.
#[test]
fn a_record_at_the_start_of_a_word_names_the_copies_with_its_set_on() {
    let nothing = |class: &str| -> Value {
        let every = condition(&[("klass", &names(&[class]))]);
        let excepted = format!("[{every}]");
        serde_json::from_str(&condition(&[("except_", &excepted)])).expect("JSON")
    };
    let with = |its: &[&str]| {
        let fields = json!({"exit": "baseline", "by": 1});
        let own = |set, its: &[&str]| {
            ranked(
                "extend",
                "own",
                [nothing("runes"), named(its)],
                set,
                &fields,
            )
        };
        with_records(&[(
            "qsMay",
            own(Some("ss04"), &["qsIt"]),
            &[("qsMay", own(None, its))],
        )])
    };
    assert!(with(&["qsIt@ss04"]).is_ok());
    assert!(
        with(&["qsIt", "qsIt@ss04"])
            .expect_err("it applies with ss04 off")
            .contains(&"·May with ss04 off: `own` in made-up.yaml applies, and the rune file turns it on only with ss04".to_owned())
    );
}

fn extend(letters: &[&str], set: &str) -> Value {
    let when = when(&[("right", &family(letters)), ("feature", set)]);
    made(
        "extend",
        "x",
        &[("when", &when), ("exit", "\"baseline\""), ("by", "1")],
    )
}

/// A record no set turns on names fewer copies than the rune file means, and every subset gives the rune file back: each copy of ·Owe names only itself, or one record of ·No is written as two that share ·Tea's copies. Either makes the record more specific than it is.
#[test]
fn a_record_no_set_turns_on_names_every_copy() {
    let (mut original, mut derived) = specs();
    policy(&mut original, "qsOwe", "extend").push(extend(&["qsOwe"], "null"));
    for owe in ["qsOwe", "qsOwe@ss07"] {
        policy(&mut derived, owe, "extend").push(extend(&[owe], "null"));
    }
    assert_eq!(
        fault_lines(&original, &derived),
        [
            "·Owe: `x` in made-up.yaml names ·Owe in `when.right.family` only with ss07 off, and must name every copy of ·Owe or none",
            "·Owe: `x` in made-up.yaml names ·Owe in `when.right.family` only with ss07 on, and must name every copy of ·Owe or none",
        ]
    );
    let (mut original, mut derived) = specs();
    policy(&mut original, "qsNo", "extend").push(extend(&["qsTea"], "null"));
    for teas in [&TEAS[..2], &TEAS[2..]] {
        policy(&mut derived, "qsNo", "extend").push(extend(teas, "null"));
    }
    let lines = fault_lines(&original, &derived);
    assert_eq!(lines.len(), 2, "{lines:#?}");
    assert!(
        lines[0].contains("names ·Tea in `when.right.family` only with ss03 and ss05 off, or"),
        "{lines:#?}"
    );
}

/// A `feature:` that no rune file wrote holds in the derived spec, whose sets are all on, and still counts in the specificity order.
#[test]
fn a_feature_the_rune_file_does_not_have_is_a_fault() {
    for (rune, copies) in [("qsNo", &["qsNo"][..]), ("qsTea", &TEAS)] {
        let (mut original, mut derived) = specs();
        policy(&mut original, rune, "extend").push(extend(&["qsTea"], "null"));
        for copy in copies {
            policy(&mut derived, copy, "extend").push(extend(&TEAS, "\"ss05\""));
        }
        assert_eq!(
            fault_lines(&original, &derived),
            [format!(
                "{} whatever sets are on: `x` in made-up.yaml has `when.feature` wrong: it is `ss05`, and should be nothing",
                rune_label(rune)
            )]
        );
    }
}

/// A gated resolve of a letter its set does not change is carried by its right slot, like a gated refuse.
#[test]
fn a_gated_resolve_names_the_copies_with_its_set_on() {
    let resolve = |teas: &[&str], against: &str, set: &str| {
        let when = when(&[("right", &family(teas)), ("feature", set)]);
        made(
            "resolve",
            "x",
            &[
                ("when", &when),
                ("against", &names(&[against, "theirs"])),
                ("pick", r#"{"exit":"baseline"}"#),
            ],
        )
    };
    let (mut original, derived) = specs();
    policy(&mut original, "qsMay", "resolve").push(resolve(&["qsTea"], "qsTea", "\"ss05\""));
    let with = |right: &[&str]| {
        let mut derived = derived.clone();
        for tea in TEAS {
            policy(&mut derived, "qsMay", "resolve").push(resolve(right, tea, "null"));
        }
        derived
    };
    let narrowed = with(&["qsTea@ss05", "qsTea@ss03_ss05"]);
    assert!(outcome(&original, &narrowed).is_ok());
    assert_eq!(
        fault_lines(&original, &with(&TEAS)),
        [
            "·May with ss05 off: `x` in made-up.yaml applies, and the rune file turns it on only with ss05"
        ]
    );
}

/// The order of the letters decides whose group a class name reads, and the order of a letter's stances is the engine's order of candidates.
#[test]
fn letters_and_stances_come_in_the_rune_files_order() {
    let last = |object: &mut Value, key: &str| {
        let object = object.as_object_mut().expect("an object");
        let moved = object.shift_remove(key).expect("the key");
        object.insert(key.to_owned(), moved);
    };
    let (original, _) = specs();
    assert_ne!(
        object(&original["runes"])
            .keys()
            .next_back()
            .expect("a letter"),
        "qsMay"
    );
    assert_eq!(
        faults(|derived| last(&mut derived["runes"], "qsMay")),
        [
            "the alphabet whatever sets are on: the order of the letters is not the rune files', and it decides whose `groups:` a class name reads"
        ]
    );
    let first = object(&original["runes"]["qsTea"]["stances"])
        .keys()
        .next()
        .expect("a stance")
        .clone();
    let lines = faults(|derived| last(&mut derived["runes"]["qsTea@ss05"]["stances"], &first));
    assert_eq!(lines.len(), 1, "{lines:#?}");
    assert!(
        lines[0].starts_with("·Tea with ss05 on and ss03 off: `stances` lists `")
            && lines[0].contains("and should list `"),
        "{lines:#?}"
    );
}

/// The engine takes a letter's identity from its rune's `name`, and the specificity order takes its alphabet from the registry's families.
#[test]
fn a_copy_is_named_as_itself_and_listed_as_a_family() {
    let lines = faults(|derived| derived["runes"]["qsTea@ss05"]["name"] = json!("qsTea"));
    assert_eq!(lines.len(), 1, "{lines:#?}");
    assert!(
        lines[0].starts_with("·Tea: the name of the copy with ss05 on and ss03 off "),
        "{lines:#?}"
    );
    assert_eq!(
        faults(|derived| {
            derived["registry"]["families"]
                .as_object_mut()
                .expect("families")
                .shift_remove("qsTea@ss05");
        }),
        [
            "·Tea: the registry entry of the copy with ss05 on and ss03 off is missing from the families"
        ]
    );
}

/// A `resolve:` of ·Tea against ·Tea is written once for each copy of ·Tea on each copy of ·Tea. One that names only the copy it stands on projects back exactly, and is a fault of its own.
#[test]
fn a_self_resolve_names_every_copy() {
    let resolve = |target: &str| {
        made(
            "resolve",
            "policy.resolve[0]",
            &[
                ("against", &names(&[target, "theirs"])),
                ("pick", r#"{"exit":"baseline"}"#),
            ],
        )
    };
    let (mut original, derived) = specs();
    policy(&mut original, "qsTea", "resolve").push(resolve("qsTea"));
    let with = |targets: &dyn Fn(&str) -> Vec<String>| {
        let mut derived = derived.clone();
        for tea in TEAS {
            for target in targets(tea) {
                policy(&mut derived, tea, "resolve").push(resolve(&target));
            }
        }
        derived
    };
    let every = with(&|_| TEAS.iter().map(|tea| (*tea).to_owned()).collect());
    assert!(outcome(&original, &every).is_ok());
    let own = with(&|tea| vec![tea.to_owned()]);
    assert_eq!(
        fault_lines(&original, &own),
        [
            "·Tea: `policy.resolve[0]` in made-up.yaml has an `against:` that names 1 of the 4 copies of ·Tea. It must name every copy, because the kernel also settles texts in which two letters stand side by side in different states."
        ]
    );
}

#[test]
fn a_changed_drawing_or_anchor_on_one_copy_is_named_by_field() {
    let lines = faults(|derived| {
        derived["runes"]["qsTea@ss05"]["stances"]["half"]["bitmap"]["y_offset"] = json!(-7);
    });
    assert_eq!(lines.len(), 1, "{lines:#?}");
    assert!(
            lines[0].starts_with(
                "·Tea with ss05 on and ss03 off: `stances.half.bitmap.y_offset` is `-7`, and should be `"
            ),
            "{lines:#?}"
        );
    let lines = faults(|derived| {
        derived["runes"]["qsIt@ss04"]["stances"]["sole"]["surface"]["exits"]["baseline"]["x"] =
            json!(40);
    });
    assert_eq!(lines.len(), 1, "{lines:#?}");
    assert!(
        lines[0].starts_with(
            "·It with ss04 on: `stances.sole.surface.exits.baseline.x` is `40`, and should be `"
        ),
        "{lines:#?}"
    );
}

/// A letter's own record keeps its `feature:` on the copies that have the set on, because the specificity order counts it.
#[test]
fn a_letters_own_record_keeps_its_gate() {
    let refuse = |set: &str| {
        made(
            "refuse",
            "policy.refuse[9]",
            &[("when", &when(&[("feature", set)]))],
        )
    };
    let (mut original, derived) = specs();
    policy(&mut original, "qsOwe", "refuse").push(refuse("\"ss07\""));
    let mut kept = derived.clone();
    policy(&mut kept, "qsOwe@ss07", "refuse").push(refuse("\"ss07\""));
    assert!(outcome(&original, &kept).is_ok());
    let mut dropped = derived;
    policy(&mut dropped, "qsOwe@ss07", "refuse").push(refuse("null"));
    assert_eq!(
        fault_lines(&original, &dropped),
        [
            "·Owe with ss07 on: `policy.refuse[9]` in made-up.yaml has `when.feature` wrong: it is nothing, and should be `ss07`"
        ]
    );
}

/// The order of a list, the letters of a group or class, and the registry are compared too.
#[test]
fn a_moved_record_a_class_member_and_the_registry_are_compared() {
    let lines = faults(|derived| {
        policy(derived, "qsMay", "refuse").swap(0, 1);
        derived["registry"]["heights"]["x-height"] = json!(6);
        derived["registry"]["predicate_classes"]["can-enter-at-baseline"]
            .as_array_mut()
            .expect("a class")
            .retain(|member| member != "qsTea@ss05");
        for group in derived["runes"]["qsMay"]["policy"]["groups"]
            .as_object_mut()
            .expect("groups")
            .values_mut()
        {
            *group = json!([]);
        }
    });
    assert_eq!(lines.len(), 4, "{lines:#?}");
    let found = |start: &str| lines.iter().any(|line| line.starts_with(start));
    assert!(
        found("the script registry: `heights.x-height` is `6`, and should be `5`"),
        "{lines:#?}"
    );
    assert!(
        found(
            "the script registry: `predicate_classes.can-enter-at-baseline` names ·Tea only with ss03 and ss05 off, or"
        ),
        "{lines:#?}"
    );
    assert!(
        found("·May whatever sets are on: `policy.groups."),
        "{lines:#?}"
    );
    assert!(
        lines.iter().any(
            |line| line.starts_with("·May whatever sets are on: `policy.refuse[")
                && line.contains("comes in another place in its list")
        ),
        "{lines:#?}"
    );
}

/// What the confinement rule says of one record added to `rune`, with the original spec given as its own derived one, since the rule reads only the original.
fn refusal(rune: &str, record: Value) -> Option<String> {
    let (mut original, _) = specs();
    let kind = record["kind"].as_str().expect("a kind").to_owned();
    policy(&mut original, rune, &kind).push(record);
    let same = original.clone();
    let message =
        outcome(&original, &same).expect_err("a spec with sets is not its own derived spec");
    message
        .starts_with("the rune files hold set-gated records")
        .then(|| {
            let lines: Vec<&str> = message.lines().skip(1).collect();
            assert_eq!(lines.len(), 1, "{message}");
            lines[0].trim_start().to_owned()
        })
}

/// A set-gated record of a letter its set does not change passes only when its `right:` lists letters the set changes, and each refusal says why. What a prefer needs besides has tests of its own.
#[test]
fn a_gated_record_is_confined_by_its_right_slot() {
    let gated = |kind: &str, left: &[&str], right: &[&str]| {
        let side = |letters: &[&str]| {
            if letters.is_empty() {
                "null".to_owned()
            } else {
                family(letters)
            }
        };
        let when = when(&[
            ("left", &side(left)),
            ("right", &side(right)),
            ("feature", "\"ss05\""),
        ]);
        made(kind, "x", &[("when", &when)])
    };
    for kind in ["refuse", "extend", "contract", "resolve"] {
        assert_eq!(refusal("qsMay", gated(kind, &[], &["qsTea"])), None);
        assert_eq!(refusal("qsMay", gated(kind, &["qsTea"], &["qsTea"])), None);
    }
    assert_eq!(refusal("qsTea", gated("prefer", &["qsMay"], &[])), None);
    let refused = |record| refusal("qsMay", record).expect("the record is refused");
    assert_eq!(
        refused(gated("extend", &["qsTea"], &[])),
        "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and only its `left:` names ·Tea. A settled letter on the left does not show which sets it had, so the record would not follow ss05"
    );
    assert_eq!(
        refused(gated("extend", &[], &["qsTea", "qsIt"])),
        "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` names ·It, which ss05 does not change either, so there it would apply with ss05 off"
    );
    for kind in ["resolve", "prefer"] {
        assert_eq!(
            refused(gated(kind, &[], &[])),
            "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` lists no letters, so it would apply with ss05 off"
        );
    }
    assert_eq!(
        refused(gated("prefer", &[], &["qsTea"])),
        "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and a prefer is also read where the letter in `right:` is out of sight and counts as a match, so ss05 can turn it on only when it is about how ·May exits and nothing else, and it has no `cell:` that names an exit"
    );
    let mut classed = gated("extend", &[], &["qsTea"]);
    classed["when"]["right"] =
        serde_json::from_str(&condition(&[("klass", &names(&["round"]))])).expect("JSON");
    assert_eq!(
        refused(classed),
        "·May: `x` in made-up.yaml is turned on by ss05, which does not change ·May, and its `right:` lists no letters in a `family:`, only `class:` `round`, so it would apply with ss05 off"
    );
}

/// An unlock that also asks for a set of another letter is refused.
#[test]
fn an_unlock_that_asks_for_another_letters_set_is_refused() {
    let (mut original, derived) = specs();
    original["runes"]["qsOwe"]["stances"]["sole"]["surface"]["unlocks"][0]["when"]["feature"] =
        json!("ss04");
    assert_eq!(
        fault_lines(&original, &derived),
        [
            "·Owe: `stances.sole.surface.unlocks[0]` in glyph_data/runes/qsOwe.yaml asks for ss04 beside its own set, and ss04 does not change ·Owe, so no copy of ·Owe shows whether ss04 is on"
        ]
    );
}

/// A fault under subsets that no one state of the sets describes lists the first of them.
#[test]
fn subsets_are_described_by_the_sets_that_decide_them() {
    let sets = ["ss03", "ss04", "ss05"].map(str::to_owned);
    let on = |names: &[&str]| {
        names
            .iter()
            .map(|name| (*name).to_owned())
            .collect::<Sets>()
    };
    assert_eq!(subset_words(&subsets(&sets), &sets), "whatever sets are on");
    assert_eq!(
        subset_words(&[on(&["ss03"]), on(&["ss03", "ss04"])], &sets),
        "with ss03 on and ss05 off"
    );
    assert_eq!(
        subset_words(&[on(&[]), on(&["ss03", "ss04"])], &sets),
        "with no set and ss03+ss04 on"
    );
    assert_eq!(
        subset_words(&subsets(&sets)[..5], &sets),
        "with no set, ss03, ss04, ss03+ss04 and ss05 on"
    );
    assert_eq!(
        subset_words(&subsets(&sets)[..6], &sets),
        "with no set, ss03, ss04, ss03+ss04 and 2 other combinations on"
    );
}

/// A prefer that ss05 turns on before ·Tea. `ours` are the names of ·Tea's copies in its `right:`, `fields` and `asks` what it and its `when:` hold besides.
fn gated_prefer(ours: &[&str], fields: &Value, asks: &Value) -> Value {
    let when = when(&[("right", &family(ours)), ("feature", "\"ss05\"")]);
    let mut prefer = made("prefer", "x", &[("when", &when), ("mode", "\"absolute\"")]);
    for (field, value) in object(fields) {
        prefer[field] = value.clone();
    }
    for (field, value) in object(asks) {
        prefer["when"][field] = value.clone();
    }
    prefer
}

/// The copies of ·Tea with ss05 on.
const SS05_TEAS: [&str; 2] = ["qsTea@ss05", "qsTea@ss03_ss05"];

/// The two specs with a prefer that ss05 turns on in the rune file of `owner`, written in the derived spec as a derivation has to: the copies of ·Tea with ss05 on, and the same `feature:`.
fn with_gated_prefer(
    (mut original, mut derived): (Value, Value),
    owner: &str,
    fields: &Value,
    asks: &Value,
) -> (Value, Value) {
    policy(&mut original, owner, "prefer").push(gated_prefer(&["qsTea"], fields, asks));
    policy(&mut derived, owner, "prefer").push(gated_prefer(&SS05_TEAS, fields, asks));
    (original, derived)
}

/// A left condition with these fields, and its other ones empty.
fn left(fields: &[(&str, &str)]) -> Value {
    json!({"left": serde_json::from_str::<Value>(&condition(fields)).expect("JSON")})
}

const IT: i64 = 0xE670;
const NO: i64 = 0xE666;
const MAY: i64 = 0xE665;
const OY: i64 = 0xE679;

/// How each letter of `text` exits by a spec with these sets on.
fn exits(spec: &Value, sets: &[&str], text: &[i64]) -> Vec<Option<String>> {
    let index = index_of(&spec.to_string());
    let sets: Vec<String> = sets.iter().map(|set| (*set).to_owned()).collect();
    let text = text.iter().map(|point| Codepoint::of(*point)).collect();
    let settled = Settler::new(&index, "spec.json", Modes::default())
        .settle(&[Request::new(text, &sets)])
        .expect("the text settles");
    settled[0]
        .iter()
        .map(|outcome| {
            let Outcome::Settled(trace) = outcome else {
                panic!("the text holds letters alone");
            };
            let exit = trace.settled.cell.exit;
            exit.map(|height| index.resolve(height).to_owned())
        })
        .collect()
}

/// How the first letter of `text` exits by the original spec with no set on, and by the derived one. No text here holds a letter a set changes but ·It, whose copy with ss04 off has ·It's own code point.
fn first_exits((original, derived): &(Value, Value), text: [i64; 5]) -> [Option<String>; 2] {
    let every = ["ss03", "ss04", "ss05", "ss07"];
    [(original, &[][..]), (derived, &every[..])]
        .map(|(spec, sets)| exits(spec, sets, &text).swap_remove(0))
}

/// Why a gated prefer has to be about its letter's exit and ask nothing else. With no set on, no text here holds a ·Tea with ss05 on, so the prefer is off, and yet the derived spec settles the first ·It another way: four letters ahead, what follows the last letter is unknown, and the prefer counts its `right:` as met. It then drops the candidates of the letter before that it does not hold for.
#[test]
fn a_gated_prefer_that_asks_about_more_than_the_exit_applies_with_its_set_off() {
    let may = ("qsMay", [IT, NO, NO, IT, MAY]);
    let oy = ("qsOy", [IT, NO, NO, NO, OY]);
    let none = json!({"cell": {"exit": "none"}});
    let nothing = json!({});
    let except =
        |fields: &[(&str, &str)]| left(&[("except_", &format!("[{}]", condition(fields)))]);
    let cases = [
        (
            may,
            json!({"cell": {"entry": "none"}}),
            nothing.clone(),
            "it has no `cell:` that names an exit",
        ),
        (
            may,
            json!({"stance": "grounded-loop"}),
            nothing.clone(),
            "it has no `cell:` that names an exit",
        ),
        (
            may,
            json!({"cell": {"entry": "none", "exit": "none"}}),
            nothing.clone(),
            "its `cell:` names more than an exit",
        ),
        (
            may,
            none.clone(),
            json!({"self_entry": "none"}),
            "its `when:` names `self_entry:`",
        ),
        (
            may,
            none.clone(),
            left(&[("joined_at", "\"none\"")]),
            "its `left:` names `joined_at:`",
        ),
        (
            oy,
            none.clone(),
            left(&[("stance", &names(&["flipped"]))]),
            "its `left:` names `stance:`",
        ),
        (
            may,
            none.clone(),
            except(&[("joined_at", "\"baseline\"")]),
            "its `left:` names `joined_at:`",
        ),
        (
            may,
            none.clone(),
            except(&[("stroke", "\"vertical\"")]),
            "its `left:` names `stroke:`",
        ),
        (
            oy,
            none.clone(),
            except(&[("stance", &names(&["loop"]))]),
            "its `left:` names `stance:`",
        ),
    ];
    for ((owner, text), fields, asks, problem) in cases {
        let specs = with_gated_prefer(specs(), owner, &fields, &asks);
        let [should, does] = first_exits(&specs, text);
        assert_ne!(should, does, "{fields} {asks}");
        let lines = fault_lines(&specs.0, &specs.1);
        assert!(
            lines.len() == 1 && lines[0].ends_with(problem),
            "{lines:#?}"
        );
    }
    for (owner, text) in [may, oy] {
        let specs = with_gated_prefer(specs(), owner, &none, &nothing);
        let [should, does] = first_exits(&specs, text);
        assert_eq!(should, does, "{owner}");
        assert!(outcome(&specs.0, &specs.1).is_ok(), "{owner}");
    }
}

/// A change to a stance of a rune, by its name.
type Change<'a> = &'a dyn Fn(&str, &mut Value);

/// Why a gated prefer's letter needs a stance that stands unjoined. ·It prefers not to join a ·May with ·No after it. Where ·May cannot stand unjoined, ·May's own prefer favors only the candidates of ·It that join, though the ·Tea it asks for is not there.
#[test]
fn a_gated_prefer_needs_a_stance_that_stands_unjoined() {
    let fields = json!({"cell": {"exit": "none"}});
    let standing = |change: Change<'_>| {
        let (mut original, mut derived) = specs();
        for (spec, its) in [
            (&mut original, &["qsIt"][..]),
            (&mut derived, &["qsIt", "qsIt@ss04"]),
        ] {
            let may = &mut spec["runes"]["qsMay"];
            for stance in ["loop", "grounded-loop"] {
                change(stance, may);
            }
            let right = condition(&[("family", &names(&["qsMay"])), ("then", &family(&["qsNo"]))]);
            let prefer = made(
                "prefer",
                "y",
                &[
                    ("when", &when(&[("right", &right)])),
                    ("mode", "\"absolute\""),
                    ("cell", r#"{"exit":"none"}"#),
                ],
            );
            for it in its {
                policy(spec, it, "prefer").push(prefer.clone());
            }
        }
        with_gated_prefer((original, derived), "qsMay", &fields, &json!({}))
    };
    let text = [IT, NO, NO, IT, MAY];
    let refuse = |stance: &str, fields: &[(&str, &str)]| {
        let stance = format!("\"{stance}\"");
        let when = when(&[("self_entry", "\"none\"")]);
        let mut all = vec![("when", when.as_str()), ("stance", stance.as_str())];
        all.extend_from_slice(fields);
        made("refuse", "z", &all)
    };
    let push = |list: &mut Value, item: Value| list.as_array_mut().expect("a list").push(item);
    let unjoined = json!({"entry": "none", "exit": "none"});
    let pairs = |with_unjoined: bool| -> Vec<Value> {
        let states = ["none", "baseline", "x-height"];
        states
            .iter()
            .flat_map(|entry| states.map(|exit| json!({"entry": entry, "exit": exit})))
            .filter(|pair| with_unjoined || *pair != unjoined)
            .collect()
    };
    let kept: [Change<'_>; 6] = [
        &|_, _| {},
        &|stance, may| {
            may["stances"][stance]["surface"]["pairings"]["only"] = json!(pairs(true));
        },
        &|stance, may| {
            if stance == "loop" {
                push(&mut may["policy"]["refuse"], refuse(stance, &[]));
            }
        },
        &|stance, may| {
            if stance == "loop" {
                may["stances"][stance]["surface"]["require"] = json!(["entry"]);
            }
        },
        &|stance, may| {
            push(
                &mut may["policy"]["refuse"],
                refuse(stance, &[("exit", "\"top\"")]),
            )
        },
        &|stance, may| {
            push(
                &mut may["policy"]["refuse"],
                refuse(stance, &[("entry", "\"top\"")]),
            )
        },
    ];
    for (at, change) in kept.into_iter().enumerate() {
        let specs = standing(change);
        let [should, does] = first_exits(&specs, text);
        assert_eq!(should, does, "{at}");
        assert!(outcome(&specs.0, &specs.1).is_ok(), "{at}");
    }
    let lost: [Change<'_>; 4] = [
        &|stance, may| may["stances"][stance]["surface"]["require"] = json!(["entry"]),
        &|stance, may| {
            push(
                &mut may["stances"][stance]["surface"]["pairings"]["never"],
                unjoined.clone(),
            );
        },
        &|stance, may| may["stances"][stance]["surface"]["pairings"]["only"] = json!(pairs(false)),
        &|stance, may| push(&mut may["policy"]["refuse"], refuse(stance, &[])),
    ];
    for (at, change) in lost.into_iter().enumerate() {
        let specs = standing(change);
        let [should, does] = first_exits(&specs, text);
        assert_ne!(should, does, "{at}");
        let lines = fault_lines(&specs.0, &specs.1);
        assert!(
            lines.len() == 1
                && lines[0]
                    .ends_with("no stance of the letter can stand unjoined whatever is beside it"),
            "{at}: {lines:#?}"
        );
    }
}

/// The rule is stricter than settlement needs for these: the derived spec settles the text as the rune files do, and the prefer is refused all the same.
#[test]
fn a_gated_prefer_is_refused_for_some_fields_that_change_nothing() {
    let none = json!({"exit": "none"});
    for (fields, asks, problem) in [
        (
            json!({"cell": none}),
            json!({"self_exit": "none"}),
            "its `when:` names `self_exit:`",
        ),
        (
            json!({"cell": none, "stance": "loop"}),
            json!({}),
            "it names a `stance:`",
        ),
        (
            json!({"cell": none, "over": {"entry": "x-height"}}),
            json!({}),
            "its `over:` names more than an exit",
        ),
        (
            json!({"cell": {"exit": "baseline"}}),
            json!({"self_entry": "none"}),
            "its `when:` names `self_entry:`",
        ),
    ] {
        let specs = with_gated_prefer(specs(), "qsMay", &fields, &asks);
        let [should, does] = first_exits(&specs, [IT, NO, NO, IT, MAY]);
        assert_eq!(should, does, "{fields} {asks}");
        let lines = fault_lines(&specs.0, &specs.1);
        assert!(
            lines.len() == 1 && lines[0].ends_with(problem),
            "{lines:#?}"
        );
    }
}

/// The forms of a gated prefer that pass: any height, either mode, an `over:` with an exit, a `word:`, and a `left:` that asks only which letter is there.
#[test]
fn a_gated_prefer_about_the_exit_passes() {
    let none = json!({"cell": {"exit": "none"}});
    let but_no = format!("[{}]", family(&["qsNo"]));
    for (fields, asks) in [
        (
            json!({"cell": {"exit": "baseline"}, "mode": null}),
            json!({}),
        ),
        (
            json!({"cell": {"exit": "none"}, "over": {"exit": "baseline"}}),
            json!({}),
        ),
        (none.clone(), json!({"word": "initial"})),
        (none.clone(), left(&[("family", &names(&["qsOy", "qsNo"]))])),
        (none, left(&[("except_", &but_no)])),
    ] {
        let (original, derived) = with_gated_prefer(specs(), "qsMay", &fields, &asks);
        assert!(outcome(&original, &derived).is_ok(), "{fields} {asks}");
    }
}

/// The derived prefer names the copies with its set on and keeps its `feature:`, which the narrowed kinds of record drop. Prefers are ranked by what their conditions name, and the set is one of the things.
#[test]
fn a_gated_prefer_keeps_its_gate_and_names_the_copies_with_its_set_on() {
    let fields = json!({"cell": {"exit": "none"}});
    let (original, right) = with_gated_prefer(specs(), "qsMay", &fields, &json!({}));
    let with = |change: &dyn Fn(&mut Value)| {
        let mut derived = right.clone();
        let prefer = policy(&mut derived, "qsMay", "prefer").last_mut();
        change(prefer.expect("the gated prefer"));
        fault_lines(&original, &derived)
    };
    assert_eq!(
        with(&|prefer| prefer["when"]["feature"] = Value::Null),
        [
            "·May with ss05 on: `x` in made-up.yaml has `when.feature` wrong: it is nothing, and should be `ss05`"
        ]
    );
    assert_eq!(
        with(&|prefer| prefer["when"]["right"]["family"] = json!(TEAS)),
        [
            "·May with ss05 off: `x` in made-up.yaml applies, and the rune file turns it on only with ss05"
        ]
    );
    assert_eq!(
        with(&|prefer| prefer["when"]["right"]["family"] = json!(["qsTea@ss05"]))[0],
        "·May: `x` in made-up.yaml names ·Tea in `when.right.family` only with ss05 on and ss03 off, and must name exactly the copies of ·Tea with ss05 on"
    );
}

/// Only the letters next to a gated record show its set. A `then:` in its `right:` names every copy, of the letters the set changes too.
#[test]
fn a_then_under_a_gated_record_names_every_copy() {
    let chained = |kind: &str, teas: &[&str], then: &[&str], set: &str| {
        let right = condition(&[("family", &names(teas)), ("then", &family(then))]);
        let when = when(&[("right", &right), ("feature", set)]);
        made(
            kind,
            "x",
            &[("when", &when), ("cell", r#"{"exit":"none"}"#)],
        )
    };
    for (kind, set) in [("refuse", "null"), ("prefer", "\"ss05\"")] {
        let (mut original, derived) = specs();
        policy(&mut original, "qsMay", kind).push(chained(
            kind,
            &["qsTea"],
            &["qsTea"],
            "\"ss05\"",
        ));
        let with = |then: &[&str]| {
            let mut derived = derived.clone();
            policy(&mut derived, "qsMay", kind).push(chained(kind, &SS05_TEAS, then, set));
            derived
        };
        assert!(outcome(&original, &with(&TEAS)).is_ok(), "{kind}");
        assert_eq!(
            fault_lines(&original, &with(&SS05_TEAS)),
            [
                "·May: `x` in made-up.yaml names ·Tea in `when.right.then.family` only with ss05 on and ss03 off, or with ss03 and ss05 on, and must name every copy of ·Tea or none"
            ],
            "{kind}"
        );
    }
}

/// Two records that say the same and that two sets turn on: a derived record like them may name the copies with either set on.
#[test]
fn alike_records_of_two_sets_are_narrowed_by_either() {
    let (mut original, derived) = specs();
    for set in ["\"ss03\"", "\"ss05\""] {
        policy(&mut original, "qsNo", "extend").push(extend(&["qsTea"], set));
    }
    let with = |second: &[&str]| {
        let mut derived = derived.clone();
        for teas in [&["qsTea@ss03", "qsTea@ss03_ss05"][..], second] {
            policy(&mut derived, "qsNo", "extend").push(extend(teas, "null"));
        }
        derived
    };
    assert!(outcome(&original, &with(&SS05_TEAS)).is_ok());
    let lines = fault_lines(&original, &with(&["qsTea@ss05"]));
    assert_eq!(
        lines[0],
        "·No: `x` in made-up.yaml names ·Tea in `when.right.family` only with ss05 on and ss03 off, and must name exactly the copies of ·Tea with ss03 or ss05 on"
    );
    let lines = fault_lines(&original, &with(&TEAS));
    assert_eq!(
        lines[0],
        "·No with ss05 off: `x` in made-up.yaml applies, and the rune file turns it on only with ss03 or ss05"
    );
}

/// Specs in which ·Pea and ·It each have two prefers that ss04 turns on, and two resolves settle where they conflict. In the derived ones ·It's own prefers name both copies of ·It in their `right:`. Each comes with some sets, and a text in the derived one's copies, whose joins hang on the order those prefers apply in. In the last one ·Pea joins at the x-height only with ss03 on, so no set alone shows it.
const RANKED: [([&str; 2], &[&str], &[&str]); 3] = [
    (
        [
            include_str!("../../tests/fixtures/check-sets/ranked-original.json"),
            include_str!("../../tests/fixtures/check-sets/ranked-derived.json"),
        ],
        &["ss04"],
        &["qsPea", "qsIt@ss04", "qsIt@ss04"],
    ),
    (
        [
            include_str!("../../tests/fixtures/check-sets/ranked-three-original.json"),
            include_str!("../../tests/fixtures/check-sets/ranked-three-derived.json"),
        ],
        &["ss04"],
        &["qsPea", "qsIt@ss04", "qsIt@ss04", "qsNo"],
    ),
    (
        [
            include_str!("../../tests/fixtures/check-sets/ranked-two-sets-original.json"),
            include_str!("../../tests/fixtures/check-sets/ranked-two-sets-derived.json"),
        ],
        &["ss03", "ss04"],
        &["qsNo", "qsPea@ss03", "qsIt@ss04", "qsIt@ss04", "qsNo"],
    ),
];

/// With ss04 on, ·It's prefers outrank ·Pea's `r1`, because they ask besides for a ·Pea before ·It. Where they name both copies of ·It and `r1` names one, neither outranks the other, and the prefers can apply in another order. Each record by itself says what the rune files say.
#[test]
fn records_rank_as_in_the_rune_files() {
    let point = |spec: &Value, name: &str| {
        spec["runes"][name]["codepoint"]
            .as_i64()
            .expect("a code point")
    };
    for (specs, sets, text) in RANKED {
        let [original, wide] =
            specs.map(|text| serde_json::from_str::<Value>(text).expect("the fixture is JSON"));
        let joins = |derived: &Value| {
            let text: Vec<i64> = text.iter().map(|copy| point(derived, copy)).collect();
            exits(derived, &["ss03", "ss04", "ss05"], &text)
        };
        let bare: Vec<i64> = text
            .iter()
            .filter_map(|copy| copy.split('@').next())
            .map(|name| point(&original, name))
            .collect();
        let should = exits(&original, sets, &bare);
        assert_eq!(
            fault_lines(&original, &wide),
            [
                "·It with ss04 on: `prefer[0]` in qsIt.yaml (id `b`) neither outranks nor is outranked by `prefer[0]` in qsPea.yaml (id `r1`) of ·Pea, and by the rune files it outranks that one",
                "·It with ss04 on: `prefer[1]` in qsIt.yaml (id `a`) neither outranks nor is outranked by `prefer[0]` in qsPea.yaml (id `r1`) of ·Pea, and by the rune files it outranks that one",
            ]
        );
        let mut narrow = wide;
        for prefer in policy(&mut narrow, "qsIt@ss04", "prefer") {
            prefer["when"]["right"]["family"] = json!(["qsIt@ss04"]);
        }
        assert_eq!(joins(&narrow), should, "{text:?}");
        assert!(outcome(&original, &narrow).is_ok());
    }
}

/// A record made at `path`, with its `when:` given as conditions and its other fields as JSON.
fn ranked(kind: &str, path: &str, sides: [Value; 2], set: Option<&str>, fields: &Value) -> Value {
    let [left, right] = sides;
    let mut record = made(kind, path, &[("when", &when(&[]))]);
    record["when"]["left"] = left;
    record["when"]["right"] = right;
    record["when"]["feature"] = json!(set);
    for (field, value) in object(fields) {
        record[field] = value.clone();
    }
    record
}

/// A letter with a record of it, and the copies in the derived spec that hold the record, each with the form it has there.
type Added<'a> = (&'a str, Value, &'a [(&'a str, Value)]);

/// What the check says of the fixture's two specs with these records added.
fn with_records(records: &[Added<'_>]) -> Result<String, Vec<String>> {
    let (mut original, mut derived) = specs();
    let kind = |record: &Value| record["kind"].as_str().expect("a kind").to_owned();
    for (letter, record, copies) in records {
        policy(&mut original, letter, &kind(record)).push(record.clone());
        for (copy, record) in *copies {
            policy(&mut derived, copy, &kind(record)).push(record.clone());
        }
    }
    match outcome(&original, &derived) {
        Ok(passed) => Ok(passed),
        Err(_) => Err(fault_lines(&original, &derived)),
    }
}

fn named(letters: &[&str]) -> Value {
    serde_json::from_str(&family(letters)).expect("JSON")
}

/// ·May before a letter that `set` changes, and that letter after `left` and before itself, both with the set on. The letter's own prefer names every copy of it, and ·May's those with the set on.
fn wide_prefer(
    (letter, copies, on): (&str, &[&str], &[&str]),
    set: &str,
    left: &Value,
    mode: &Value,
) -> Result<String, Vec<String>> {
    let exit = json!({"mode": "absolute", "cell": {"exit": "none"}});
    let entry = json!({"mode": mode, "cell": {"entry": "none"}});
    let may = |names: &[&str]| {
        ranked(
            "prefer",
            "may",
            [Value::Null, named(names)],
            Some(set),
            &exit,
        )
    };
    let own = |names: &[&str]| {
        ranked(
            "prefer",
            "own",
            [left.clone(), named(names)],
            Some(set),
            &entry,
        )
    };
    let held: Vec<(&str, Value)> = on.iter().map(|copy| (*copy, own(copies))).collect();
    with_records(&[
        ("qsMay", may(&[letter]), &[("qsMay", may(on))]),
        (letter, own(&[letter]), &held),
    ])
}

/// Prefers of two letters are ranked when the letters can stand side by side, and prefers of one mode.
#[test]
fn prefers_that_can_apply_together_are_ranked() {
    let absolute = json!("absolute");
    let it = ("qsIt", &["qsIt", "qsIt@ss04"][..], &["qsIt@ss04"][..]);
    let prefers = |left: &Value, mode: &Value| wide_prefer(it, "ss04", left, mode);
    let but_unjoined = |family: &[&str], unjoined: &str| -> Value {
        let excepted = condition(&[("family", &names(&[unjoined])), ("joined_at", "\"none\"")]);
        let all = [
            ("family", names(family)),
            ("except_", format!("[{excepted}]")),
        ];
        let all: Vec<(&str, &str)> = all
            .iter()
            .map(|(key, value)| (*key, value.as_str()))
            .collect();
        serde_json::from_str(&condition(&all)).expect("JSON")
    };
    for left in [
        named(&["qsMay"]),
        but_unjoined(&["qsMay"], "qsMay"),
        but_unjoined(&[], "qsNo"),
    ] {
        assert_eq!(
            prefers(&left, &absolute).expect_err("they rank otherwise"),
            [
                "·It with ss04 on: `own` in made-up.yaml neither outranks nor is outranked by `may` in made-up.yaml of ·May, and by the rune files it outranks that one"
            ],
            "{left}"
        );
    }
    for left in [named(&["qsNo"]), but_unjoined(&["qsNo"], "qsNo")] {
        assert!(
            prefers(&left, &absolute).is_ok(),
            "·It is not after ·May: {left}"
        );
    }
    assert!(
        prefers(&named(&["qsMay"]), &Value::Null).is_ok(),
        "the modes differ"
    );
    assert_eq!(
        wide_prefer(
            ("qsTea", &TEAS, &SS05_TEAS),
            "ss05",
            &named(&["qsMay"]),
            &absolute
        )
        .expect_err("they rank otherwise"),
        [
            "·May with ss05 on: `may` in made-up.yaml neither outranks nor is outranked by `own` in made-up.yaml of ·Tea, and by the rune files that one outranks it"
        ]
    );
}

/// Extends of a letter are ranked, and contracts of it, when they are for one side at one height and no two stances.
#[test]
fn adjustments_that_can_apply_together_are_ranked() {
    // Two records of ·It before ·It. The one after ·May names every copy, and the other the copy with ss04 on.
    let pair = |kinds: [&str; 2], fields: [Value; 2]| {
        let one = |its: &[&str]| {
            ranked(
                kinds[0],
                "one",
                [Value::Null, named(its)],
                Some("ss04"),
                &fields[0],
            )
        };
        let two = |its: &[&str]| {
            ranked(
                kinds[1],
                "two",
                [named(&["qsMay"]), named(its)],
                Some("ss04"),
                &fields[1],
            )
        };
        with_records(&[
            (
                "qsIt",
                one(&["qsIt"]),
                &[("qsIt@ss04", one(&["qsIt@ss04"]))],
            ),
            (
                "qsIt",
                two(&["qsIt"]),
                &[("qsIt@ss04", two(&["qsIt", "qsIt@ss04"]))],
            ),
        ])
    };
    let (exit, entry) = (json!({"exit": "baseline"}), json!({"entry": "baseline"}));
    let stance = |stance: &str| json!({"exit": "baseline", "stance": stance});
    for (kind, fields) in [
        ("extend", [exit.clone(), exit.clone()]),
        ("contract", [exit.clone(), exit.clone()]),
        ("extend", [entry.clone(), entry.clone()]),
        ("extend", [exit.clone(), stance("sole")]),
        ("extend", [stance("sole"), stance("sole")]),
    ] {
        assert_eq!(
            pair([kind; 2], fields.clone()).expect_err("they rank otherwise"),
            [
                "·It with ss04 on: `one` in made-up.yaml neither outranks nor is outranked by `two` in made-up.yaml, and by the rune files that one outranks it"
            ],
            "{kind} {fields:?}"
        );
    }
    for (kinds, fields) in [
        (["extend"; 2], [exit.clone(), json!({"exit": "x-height"})]),
        (["extend"; 2], [entry.clone(), json!({"entry": "x-height"})]),
        (["extend"; 2], [exit.clone(), entry]),
        (["extend"; 2], [stance("sole"), stance("other")]),
        (["extend", "contract"], [exit.clone(), exit]),
    ] {
        assert!(pair(kinds, fields.clone()).is_ok(), "{kinds:?} {fields:?}");
    }
}

/// Under a subset that leaves a record off, the ones after it are ranked by themselves.
#[test]
fn a_record_that_is_off_is_not_ranked() {
    let mode = json!({"mode": "absolute", "cell": {"exit": "none"}});
    let its = ["qsIt", "qsIt@ss04"];
    let prefer = |path: &str, right: Value, set: Option<&str>| {
        ranked("prefer", path, [Value::Null, right], set, &mode)
    };
    let any = prefer("any", Value::Null, None);
    let held = |record: &Value| its.map(|it| (it, record.clone()));
    let passed = with_records(&[
        (
            "qsIt",
            prefer("gated", named(&["qsIt"]), Some("ss04")),
            &[("qsIt@ss04", prefer("gated", named(&its), Some("ss04")))],
        ),
        ("qsIt", any.clone(), &held(&any)),
        (
            "qsIt",
            prefer("it", named(&["qsIt"]), None),
            &held(&prefer("it", named(&its), None)),
        ),
    ]);
    assert!(passed.is_ok(), "{passed:?}");
}

/// A `right:` that asks for ·It by a class of ·It alone names both copies, so one that names the copy with ss04 on outranks it, where by the rune files the two say the same.
#[test]
fn a_class_of_one_letter_ranks_with_the_letter() {
    let (mut original, mut derived) = specs();
    let only = |spec: &mut Value, its: &[&str]| {
        spec["registry"]["predicate_classes"]["made-up"] = json!(its);
    };
    only(&mut original, &["qsIt"]);
    only(&mut derived, &["qsIt", "qsIt@ss04"]);
    let class: Value =
        serde_json::from_str(&condition(&[("klass", &names(&["made-up"]))])).expect("JSON");
    let mode = json!({"mode": "absolute", "cell": {"exit": "none"}});
    let prefer = |path: &str, right: Value| {
        ranked("prefer", path, [Value::Null, right], Some("ss04"), &mode)
    };
    policy(&mut original, "qsIt", "prefer").push(prefer("letter", named(&["qsIt"])));
    policy(&mut original, "qsIt", "prefer").push(prefer("class", class.clone()));
    let with = |its: &[&str]| {
        let mut derived = derived.clone();
        policy(&mut derived, "qsIt@ss04", "prefer").push(prefer("letter", named(its)));
        policy(&mut derived, "qsIt@ss04", "prefer").push(prefer("class", class.clone()));
        derived
    };
    assert!(outcome(&original, &with(&["qsIt", "qsIt@ss04"])).is_ok());
    assert_eq!(
        fault_lines(&original, &with(&["qsIt@ss04"])),
        [
            "·It with ss04 on: `letter` in made-up.yaml outranks `class` in made-up.yaml, and by the rune files neither outranks the other"
        ]
    );
    // An `except:` of the copy with ss04 off makes the class as narrow.
    let sparing = |spared: Value| {
        let mut derived = with(&["qsIt@ss04"]);
        for prefer in policy(&mut derived, "qsIt@ss04", "prefer") {
            if prefer["when"]["right"]["klass"] == json!(["made-up"]) {
                prefer["when"]["right"]["except_"] = json!([spared]);
            }
        }
        derived
    };
    assert!(outcome(&original, &sparing(named(&["qsIt"]))).is_ok());
}

/// The `except:` that keeps a copy's own record from the copies with its set off names all of those, and nothing else, and stands beside something the `right:` asks for.
#[test]
fn an_except_of_the_copies_with_the_set_off_is_exact() {
    let mode = json!({"mode": "absolute", "cell": {"exit": "none"}});
    let beside = |class: &str, spared: Option<Value>| -> Value {
        let class = names(&[class]);
        let asked: &[(&str, &str)] = &[("klass", &class)];
        let mut right: Value = serde_json::from_str(&condition(asked)).expect("JSON");
        right["except_"] = spared.into_iter().collect();
        right
    };
    let class = "can-enter-at-baseline";
    let prefer = |right: Value| ranked("prefer", "own", [Value::Null, right], Some("ss05"), &mode);
    let with = |right: Value, set_on: &[&str]| {
        let held: Vec<(&str, Value)> = set_on
            .iter()
            .map(|tea| (*tea, prefer(right.clone())))
            .collect();
        with_records(&[("qsTea", prefer(beside(class, None)), &held)])
    };
    let off = ["qsTea", "qsTea@ss03"];
    assert!(with(beside(class, None), &SS05_TEAS).is_ok());
    assert!(with(beside(class, Some(named(&off))), &SS05_TEAS).is_ok());
    let mut deeper = named(&off);
    deeper["then"] = named(&["qsNo"]);
    for spared in [
        named(&["qsTea"]),
        named(&TEAS),
        named(&SS05_TEAS),
        named(&["qsTea", "qsTea@ss03", "qsIt"]),
        named(&["qsTea", "qsTea@ss03", "qsNo"]),
        deeper,
    ] {
        assert!(
            with(beside(class, Some(spared.clone())), &SS05_TEAS).is_err(),
            "{spared}"
        );
    }
    // An `except:` that asks for nothing excepts everything.
    let nothing: Value = serde_json::from_str(&condition(&[])).expect("JSON");
    let faults = with(beside(class, Some(nothing)), &SS05_TEAS).expect_err("it never applies");
    assert!(
        faults[0].contains("has `when.right.except` wrong"),
        "{faults:?}"
    );
    // An extend may have it as well, since extends are ranked.
    let extend = |right: Value| {
        let fields = json!({"exit": "baseline", "by": 1});
        ranked("extend", "own", [Value::Null, right], Some("ss05"), &fields)
    };
    let held: Vec<(&str, Value)> = SS05_TEAS
        .iter()
        .map(|tea| (*tea, extend(beside(class, Some(named(&off))))))
        .collect();
    assert!(with_records(&[("qsTea", extend(beside(class, None)), &held)]).is_ok());
    // With nothing else asked, a record that applies where the slot is out of sight becomes one that may not.
    let alone = |right: Value| {
        let held: Vec<(&str, Value)> = SS05_TEAS
            .iter()
            .map(|tea| (*tea, prefer(right.clone())))
            .collect();
        let anything: Value = serde_json::from_str(&condition(&[])).expect("JSON");
        with_records(&[("qsTea", prefer(anything), &held)])
    };
    let mut spared: Value = serde_json::from_str(&condition(&[])).expect("JSON");
    assert!(alone(spared.clone()).is_ok());
    spared["except_"] = json!([named(&off)]);
    assert!(alone(spared).is_err());
    // The form is for the letter's own set. A prefer of ·May says by its `family:` that ss05 is on.
    let foreign = |spared: Vec<Value>| {
        let mut right = named(&SS05_TEAS);
        right["except_"] = json!(spared);
        let may = |right: Value| ranked("prefer", "may", [Value::Null, right], Some("ss05"), &mode);
        with_records(&[("qsMay", may(named(&["qsTea"])), &[("qsMay", may(right))])])
    };
    assert!(foreign(Vec::new()).is_ok());
    assert!(foreign(vec![named(&off)]).is_err());
}
