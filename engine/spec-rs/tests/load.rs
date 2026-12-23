//! The loader's rules, one store per rule: each test writes a small rune store beside the checkout's schemas, loads it, and checks the issue's path, line and message, or what the loaded spec holds.

use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

use ams_spec::dump;
use ams_spec::load::{Inputs, SpecIssue, SpecLoadError, load_spec, narrowed};
use ams_spec::model::ResolvedSpec;

const MINIMAL_REGISTRY: &str = "heights: {baseline: 0, x-height: 5, y6: 6, top: 8}
boundary_tokens:
  space: {codepoint: 0x0020, splits_runs: true}
features:
  ss04: {kind: capability, description: \"test capability\"}
  ss06: {kind: taste, description: \"test cosmetic\", overlay: cosmetic}
predicate_classes:
  can-enter-at-baseline: {can_enter_at: baseline}
families:
  qsDay: {codepoint: 0xE653}
  qsMay: {codepoint: 0xE665}
  qsIt: {codepoint: 0xE670}
";

const MINIMAL_RUNE: &str = "rune: qsIt
codepoint: 0xE670
ductus:
  sole: |
    A vertical stroke.
stances:
  sole:
    motion: sole
    bitmap:
    - \"#\"
    - \"#\"
    - \"#\"
    - \"#\"
    - \"#\"
    - \"#\"
    surface:
      entries:
        baseline: {x: 0}
      exits:
        baseline: {x: 1, unjoined: safe}
";

const LIGATURE_REGISTRY_LINE: &str = "  qsDay_qsIt: {sequence: [qsDay, qsIt]}\n";

const LIGATURE: &str = "rune: qsDay_qsIt
sequence: [qsDay, qsIt]
ductus:
  sole: |
    A stroke.
stances:
  sole:
    motion: sole
    outgoing: {exception: The drawing keeps no trailing stroke.}
    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]
    surface:
      entries: {baseline: {x: 0}}
";

static NEXT: AtomicUsize = AtomicUsize::new(0);

/// A rune store written to its own directory under the system's temporary directory.
struct Store {
    root: PathBuf,
}

impl Store {
    fn new(runes: &[(&str, &str)], registry: &str) -> Store {
        let root = std::env::temp_dir().join(format!(
            "ams-spec-test-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::SeqCst)
        ));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(root.join("runes")).unwrap();
        for (name, text) in runes {
            std::fs::write(root.join("runes").join(format!("{name}.yaml")), text).unwrap();
        }
        std::fs::write(root.join("script.yaml"), registry).unwrap();
        Store { root }
    }

    fn with_ledger(self, ledger: &str) -> Store {
        std::fs::write(self.root.join("ligature-omissions.yaml"), ledger).unwrap();
        self
    }

    fn inputs(&self) -> Inputs {
        let schema = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../schema");
        let ledger = self.root.join("ligature-omissions.yaml");
        Inputs {
            runes_dir: self.root.join("runes").display().to_string(),
            registry: self.root.join("script.yaml").display().to_string(),
            schema_dir: schema.display().to_string(),
            glyphs: self.root.join("punctuation.yaml").display().to_string(),
            omissions: ledger.exists().then(|| ledger.display().to_string()),
            whole: false,
            root: None,
        }
    }

    fn load(&self) -> (Result<ResolvedSpec, SpecLoadError>, Vec<String>) {
        let loaded = load_spec(&self.inputs());
        (loaded.result, loaded.warnings)
    }

    fn spec(&self) -> ResolvedSpec {
        match self.load().0 {
            Ok(spec) => spec,
            Err(error) => panic!("the store does not load:\n{error}"),
        }
    }

    fn issues(&self) -> Vec<SpecIssue> {
        match self.load().0 {
            Ok(_) => panic!("the store loads"),
            Err(SpecLoadError::Spec(issues)) => issues,
            Err(SpecLoadError::Py(error)) => {
                panic!("not a SpecError: {}: {}", error.kind, error.message)
            }
        }
    }

    /// The one issue whose message holds `needle`.
    fn issue(&self, needle: &str) -> SpecIssue {
        let issues = self.issues();
        issues
            .iter()
            .find(|issue| issue.message.contains(needle))
            .cloned()
            .unwrap_or_else(|| panic!("no issue says {needle:?}: {issues:#?}"))
    }
}

impl Drop for Store {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn it(text: &str) -> Store {
    Store::new(&[("qsIt", text)], MINIMAL_REGISTRY)
}

fn with_policy(policy: &str) -> String {
    format!("{MINIMAL_RUNE}policy:\n{policy}")
}

fn line_of(text: &str, line: &str) -> usize {
    text.lines()
        .position(|candidate| candidate == line)
        .expect("the line is in the text")
        + 1
}

#[test]
fn a_minimal_rune_loads_and_dumps() {
    let spec = it(MINIMAL_RUNE).spec();
    let rune = spec.runes.get("qsIt").unwrap();
    assert_eq!(
        rune.ductus.get("sole").map(String::as_str),
        Some("A vertical stroke.\n")
    );
    let dumped = dump::spec_bytes(&spec).unwrap();
    assert!(dumped.starts_with(
        "{\"format\":\"ams-spec/1\",\"runes\":{\"qsIt\":{\"name\":\"qsIt\",\"codepoint\":58992,"
    ));
    assert!(dumped.ends_with("}\n"));
}

#[test]
fn a_forbidden_stance_id_is_refused() {
    let issue = it(&MINIMAL_RUNE.replace("sole", "before-day")).issue("pen motions");
    assert!(issue.path.starts_with("stances.before-day"), "{issue:?}");
}

#[test]
fn a_lone_stance_and_a_lone_motion_must_be_sole() {
    let stance = MINIMAL_RUNE.replacen("  sole:\n    motion", "  bar:\n    motion", 1);
    assert_eq!(
        it(&stance)
            .issue("single-stance rune must name its only stance 'sole'")
            .path,
        "stances.bar"
    );
    let motion = MINIMAL_RUNE
        .replace("  sole: |", "  bar: |")
        .replace("motion: sole", "motion: bar");
    assert_eq!(
        it(&motion)
            .issue("single-motion ductus must name its only motion 'sole'")
            .path,
        "ductus.bar"
    );
}

#[test]
fn sole_is_reserved_for_one_stance() {
    let text = "rune: qsIt\ncodepoint: 0xE670\nductus:\n  full: |\n    A.\n  grounded: |\n    B.\nstances:\n  full:\n    motion: full\n    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]\n  sole:\n    motion: grounded\n    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]\n";
    assert_eq!(
        it(text).issue("reserved for the only stance").path,
        "stances.sole"
    );
}

#[test]
fn ductus_parity_holds_both_ways() {
    assert!(
        it(&MINIMAL_RUNE.replace("motion: sole", "motion: pole"))
            .issue("not in the ductus")
            .message
            .contains("'pole'")
    );
    let extra = MINIMAL_RUNE.replace("ductus:\n", "ductus:\n  pole: |\n    Another stroke.\n");
    assert_eq!(it(&extra).issue("ductus parity").path, "ductus.pole");
}

#[test]
fn a_list_as_a_motion_is_reported_not_raised() {
    let text = MINIMAL_RUNE.replace("motion: sole", "motion: [sole]");
    let store = it(&text);
    assert_eq!(
        store.issue("expected string").message,
        "expected string, got list (['sole'])"
    );
    assert_eq!(
        store.issue("not in the ductus").message,
        "stance 'sole' names motion ['sole'], which is not in the ductus"
    );
}

#[test]
fn a_refusal_may_not_read_past_its_right_neighbor() {
    let text = with_policy(
        "  refuse:\n  - {exit: baseline, when: {right: {family: qsDay, then: {family: qsMay}}}}\n",
    );
    let issue = it(&text).issue("right.then is forbidden");
    assert!(issue.message.contains("decidable one position to the left"));
}

#[test]
fn a_right_chain_reaches_at_most_three_letters_past_the_neighbor() {
    let chain = |hops: usize| {
        let mut node = "{family: qsIt}".to_string();
        for _ in 0..hops {
            node = format!("{{family: qsDay, then: {node}}}");
        }
        with_policy(&format!(
            "  prefer:\n  - cell: {{exit: none}}\n    over: {{exit: baseline}}\n    when: {{right: {node}}}\n"
        ))
    };
    it(&chain(3)).spec();
    assert_eq!(
        it(&chain(4)).issue("at most three letters past").path,
        "policy.prefer[0].when.right"
    );
}

#[test]
fn every_reference_resolves_against_the_registry() {
    let family = with_policy("  refuse:\n  - {exit: baseline, when: {right: {family: qsBogus}}}\n");
    assert!(
        it(&family)
            .issue("unknown family 'qsBogus'")
            .path
            .ends_with(".family")
    );
    let class = with_policy("  refuse:\n  - {exit: baseline, when: {right: {class: nope}}}\n");
    assert!(
        it(&class)
            .issue("unknown class 'nope'")
            .message
            .contains("not a rune-local group")
    );
}

#[test]
fn a_family_list_out_of_code_point_order_is_refused_at_its_line() {
    let registry = format!("{MINIMAL_REGISTRY}{LIGATURE_REGISTRY_LINE}");
    let line = "  - {stance: sole, when: {right: {family: [qsMay, qsDay]}}}";
    let text = with_policy(&format!("  prefer:\n{line}\n"));
    let store = Store::new(&[("qsIt", &text)], &registry);
    let issue = store.issue("code-point order");
    assert_eq!(issue.path, "policy.prefer[0].when.right.family");
    assert!(
        issue
            .message
            .contains("qsDay belongs before qsMay; write [qsDay, qsMay]")
    );
    assert_eq!(issue.line, Some(line_of(&text, line)));
}

#[test]
fn a_word_condition_needs_the_user_s_why() {
    let text = with_policy("  prefer:\n  - {stance: sole, when: {word: initial}}\n");
    assert_eq!(
        it(&text)
            .issue("never by where a letter sits in its word")
            .path,
        "policy.prefer[0].when.word"
    );
    let with_why = with_policy(
        "  prefer:\n  - {stance: sole, when: {word: initial}, why: The Manual says so.}\n",
    );
    it(&with_why).spec();
}

#[test]
fn a_prefer_over_needs_a_cell() {
    let text = with_policy("  prefer:\n  - {over: {exit: baseline}, stance: sole}\n");
    assert_eq!(
        it(&text).issue("takes effect only beside a cell").path,
        "policy.prefer[0].over"
    );
}

#[test]
fn the_codepoint_must_match_the_registry() {
    let text = MINIMAL_RUNE.replace("codepoint: 0xE670", "codepoint: 0xE671");
    assert!(
        it(&text)
            .issue("disagrees with the registry's")
            .message
            .starts_with("codepoint 0xE671 disagrees with the registry's 0xE670")
    );
}

#[test]
fn every_drawing_has_a_height_class() {
    let short = MINIMAL_RUNE.replacen("    - \"#\"\n", "", 1);
    assert!(
        it(&short)
            .issue("has no height class")
            .message
            .starts_with("a drawing of 5 rows at y_offset 0")
    );
    let sibling = MINIMAL_RUNE.replace(
        "    surface:",
        "    bitmaps:\n      tall: {bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]}\n    surface:",
    );
    assert_eq!(
        it(&sibling).issue("a sibling drawing redraws").path,
        "stances.sole.bitmaps.tall.bitmap"
    );
}

/// A row holds `#` for ink and spaces, in every drawing the loader reads: a stance's, a `bitmaps:` sibling's, `mono`'s, a cosmetic set's and a kern glyph's. Any other character is refused at its row.
#[test]
fn a_pixel_is_ink_or_blank_in_every_drawing() {
    let sibling = MINIMAL_RUNE.replace(
        "    surface:\n",
        "    bitmaps:\n      cut: {bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"1\"]}\n    surface:\n",
    );
    for (text, path, row) in [
        (
            MINIMAL_RUNE.replacen(
                "    - \"#\"\n    - \"#\"\n",
                "    - \"#\"\n    - \"$\"\n",
                1,
            ),
            "stances.sole.bitmap[1]",
            "$",
        ),
        (sibling, "stances.sole.bitmaps.cut.bitmap[5]", "1"),
        (
            format!(
                "{MINIMAL_RUNE}mono:\n  bitmap: [\"#####\", \"#####\", \"##.##\", \"#####\", \"#####\", \"#####\"]\n"
            ),
            "mono.bitmap[2]",
            "##.##",
        ),
        (
            format!(
                "{MINIMAL_RUNE}cosmetic:\n- {{feature: ss06, stance: sole, bitmap: [\"X\", \"#\", \"#\", \"#\", \"#\", \"#\"]}}\n"
            ),
            "cosmetic[0].bitmap[0]",
            "X",
        ),
    ] {
        let issue = it(&text).issue("required pattern");
        assert_eq!(issue.path, path);
        assert_eq!(
            issue.message,
            format!("'{row}' does not match required pattern '^[# ]*$'")
        );
        assert!(issue.file.ends_with("qsIt.yaml") && issue.line.is_some());
    }

    let registry = format!("{MINIMAL_REGISTRY}kern_glyphs: [period]\n");
    let store = Store::new(&[("qsIt", MINIMAL_RUNE)], &registry);
    let glyphs = |last: &str| {
        let text = format!("glyphs:\n  period.prop:\n    bitmap:\n    - \"#\"\n    - \"{last}\"\n");
        std::fs::write(store.root.join("punctuation.yaml"), text).unwrap();
    };
    glyphs("#");
    store.spec();
    glyphs("$");
    let issue = store.issue("kern glyph");
    assert_eq!(
        (issue.path.as_str(), issue.line, issue.message.as_str()),
        (
            "glyphs.period.prop.bitmap[1]",
            Some(5),
            "the kern glyph 'period' has '$' in its row '$', where a pixel is `#` for ink or a space for blank"
        )
    );
}

#[test]
fn a_rune_keeps_one_extend_record_per_shape() {
    let repeat = with_policy(
        "  extend:\n  - {exit: baseline, by: 1, when: {right: {family: qsDay}}}\n  - {exit: baseline, by: 1, when: {right: {family: qsDay}}}\n",
    );
    assert_eq!(
        it(&repeat)
            .issue("repeats policy.extend[0]; delete it")
            .path,
        "policy.extend[1]"
    );
    let widen = with_policy(
        "  extend:\n  - {exit: baseline, by: 1, when: {right: {family: qsDay}}}\n  - {exit: baseline, by: 1, when: {right: {family: qsMay}}}\n",
    );
    let issue = it(&widen).issue("a rune keeps one record per shape");
    assert_eq!(issue.path, "policy.extend[1].when.right.family");
    assert!(
        issue
            .message
            .contains("so add qsMay to policy.extend[0].when.right.family")
    );
}

#[test]
fn an_extend_target_two_stances_offer_is_ambiguous() {
    let text = "rune: qsIt\ncodepoint: 0xE670\nductus:\n  full: |\n    A.\n  half: |\n    B.\nstances:\n  full:\n    motion: full\n    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]\n    surface: {exits: {baseline: {x: 1}}}\n  half:\n    motion: half\n    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]\n    surface: {exits: {baseline: {x: 1}}}\npolicy:\n  extend:\n  - {exit: baseline, by: 1, when: {right: {family: qsDay}}}\n";
    let issue = it(text).issue("extend target is ambiguous");
    assert!(
        issue
            .message
            .contains("stances ['full', 'half'] all offer exit 'baseline'")
    );
}

#[test]
fn errors_carry_lines_and_collect_across_files() {
    let bad = MINIMAL_RUNE.replace("    motion: sole\n", "    motion: sole\n    bogus: 1\n");
    let store = Store::new(
        &[("qsIt", &bad), ("qsMay", "rune: qsMay\n")],
        MINIMAL_REGISTRY,
    );
    let issues = store.issues();
    let unknown = issues
        .iter()
        .find(|issue| issue.path == "stances.sole.bogus")
        .expect("the unknown key");
    assert_eq!(unknown.line, Some(line_of(&bad, "    bogus: 1")));
    assert!(
        unknown
            .message
            .starts_with("unknown key 'bogus' (closed vocabulary; expected one of [")
    );
    assert!(issues.iter().any(|issue| issue.file.ends_with("qsMay.yaml")
        && issue.message == "missing required key 'ductus'"));
    let shown = SpecLoadError::Spec(issues).to_string();
    assert!(shown.contains(&format!(
        "qsIt.yaml:{} at stances.sole.bogus: unknown key 'bogus'",
        line_of(&bad, "    bogus: 1")
    )));
}

#[test]
fn keys_must_be_strings() {
    let scalar = MINIMAL_RUNE.replace("    motion: sole\n", "    motion: sole\n    17: x\n");
    let issue = it(&scalar).issue("keys must be strings");
    assert_eq!(
        (issue.path.as_str(), issue.message.as_str()),
        ("stances.sole.17", "keys must be strings, got 17")
    );
    let collection = MINIMAL_RUNE.replace(
        "    motion: sole\n",
        "    motion: sole\n    ? [a]\n    : x\n",
    );
    let issue = it(&collection).issue("collection key");
    assert_eq!(
        issue.message,
        "keys must be strings, got collection key '[a]'"
    );
}

#[test]
fn rune_local_groups_resolve_and_warn() {
    let text = with_policy(
        "  groups:\n    vetoes:\n      union: [{family: qsDay, trait: half}, family: qsMay]\n",
    );
    let (result, warnings) = it(&text).load();
    let spec = result.unwrap();
    let groups = &spec.runes.get("qsIt").unwrap().policy.groups;
    assert_eq!(
        groups.get("vetoes").unwrap().iter().collect::<Vec<_>>(),
        ["qsDay", "qsMay"]
    );
    assert!(warnings[0].ends_with("policy.groups.vetoes carries a trait/stance qualifier; the frozen model resolves groups at family grain, so the qualifier is widened away"));
}

#[test]
fn a_resolve_names_a_record_and_needs_its_why() {
    let tiebreak = with_policy(
        "  resolve:\n  - {at: {right: {family: qsDay}}, pick: {exit: none}, why: tie.}\n",
    );
    assert!(
        it(&tiebreak)
            .issue("resolve tiebreak form (at:)")
            .path
            .starts_with("policy.resolve[0]")
    );
    let unknown = with_policy(
        "  resolve:\n  - {against: {rune: qsMay, id: x}, pick: {exit: none}, why: tie.}\n",
    );
    let store = Store::new(&[("qsIt", &unknown)], MINIMAL_REGISTRY);
    assert!(
        store
            .issue("resolve names unknown rune 'qsMay' in against:")
            .path
            == "policy.resolve[0]"
    );
}

#[test]
fn the_rune_name_matches_its_file() {
    let store = Store::new(&[("qsMay", MINIMAL_RUNE)], MINIMAL_REGISTRY);
    assert_eq!(
        store.issue("does not match its file name").message,
        "rune 'qsIt' does not match its file name 'qsMay'"
    );
}

#[test]
fn a_left_bitmap_resolves_to_the_stance_whose_sole_drawing_it_is() {
    let day = "rune: qsDay\ncodepoint: 0xE653\nductus:\n  sole: |\n    A.\nstances:\n  sole:\n    motion: sole\n    bitmap: [\"#\", \"#\", \"#\", \"#\", \"#\", \"#\"]\n    surface: {exits: {baseline: {x: 1}}}\n";
    let text =
        with_policy("  prefer:\n  - {stance: sole, when: {left: {family: qsDay, bitmap: sole}}}\n");
    let spec = Store::new(&[("qsIt", &text), ("qsDay", day)], MINIMAL_REGISTRY).spec();
    let left = spec.runes.get("qsIt").unwrap().policy.prefer[0]
        .when
        .left
        .clone()
        .unwrap();
    assert_eq!(left.stance, ["sole"]);
    let both = with_policy(
        "  prefer:\n  - {stance: sole, when: {left: {family: qsDay, bitmap: sole, stance: sole}}}\n",
    );
    let store = Store::new(&[("qsIt", &both), ("qsDay", day)], MINIMAL_REGISTRY);
    assert_eq!(
        store.issue("name the same axis").path,
        "policy.prefer[0].when.left.bitmap"
    );
}

#[test]
fn pad_left_binds_a_padded_copy_on_the_stance_s_exit() {
    let text = with_policy("  pad_left:\n  - {by: 2, when: {right: {family: qsDay}}}\n");
    let spec = it(&text).spec();
    let rune = spec.runes.get("qsIt").unwrap();
    let padded = rune
        .stances
        .get("sole")
        .unwrap()
        .bitmaps
        .get("padded-left-2")
        .unwrap();
    assert_eq!(padded.rows[0], "  #");
    let record = rune.policy.contract.last().unwrap();
    assert_eq!(
        (record.bind.as_deref(), record.exit.as_deref()),
        (Some("padded-left-2"), Some("baseline"))
    );
    assert_eq!(
        record.provenance.as_ref().unwrap().path,
        "policy.pad_left[0]"
    );
}

#[test]
fn kern_is_the_last_key_and_names_what_the_runes_hold() {
    let last = MINIMAL_RUNE.replace("ductus:", "kern: []\nductus:");
    assert_eq!(it(&last).issue("kern: is the last key").path, "kern");
    let stance =
        format!("{MINIMAL_RUNE}kern:\n- {{stance: nope, right: {{family: qsIt}}, by: -1}}\n");
    assert_eq!(
        it(&stance)
            .issue("kern record names unknown stance 'nope' of qsIt")
            .path,
        "kern[0].stance"
    );
    let follower = format!("{MINIMAL_RUNE}kern:\n- {{right: {{family: qsMay}}, by: -1}}\n");
    assert_eq!(
        it(&follower).issue("has no rune file").path,
        "kern[0].right.family"
    );
    let outside = format!(
        "{}kern:\n- {{right: {{family: qsIt, class: others}}, by: -1}}\n- {{right: {{class: can-enter-at-baseline, except: [{{family: qsIt, class: others}}]}}, by: -2}}\n- {{right: {{family: qsIt, class: can-enter-at-baseline}}, by: -3}}\n",
        with_policy("  groups:\n    others: {union: [{family: qsMay}]}\n")
    );
    let paths: Vec<String> = it(&outside)
        .issues()
        .into_iter()
        .filter(|issue| {
            issue
                .message
                .contains("kern follower 'qsIt' is not in the class 'others' beside it")
        })
        .map(|issue| issue.path)
        .collect();
    assert_eq!(
        paths,
        ["kern[0].right.family", "kern[1].right.except[0].family"]
    );
    let kerned =
        format!("{MINIMAL_RUNE}kern:\n- {{right: {{family: qsIt}}, by: -1, why: tight.}}\n");
    let payload = dump::kern_payload_json(&it(&kerned).spec()).unwrap();
    assert!(payload.contains("\"by\":-1,\"stance\":null,\"entry\":null,\"bitmap\":null,\"why\":\"tight.\",\"provenance\":["));
}

#[test]
fn a_right_facing_list_that_leaves_out_a_ligature_is_held_to_the_ledger() {
    let registry = format!("{MINIMAL_REGISTRY}{LIGATURE_REGISTRY_LINE}");
    let text = with_policy(
        "  contract:\n  - {exit: baseline, by: 1, when: {right: {family: [qsDay, qsMay]}}}\n",
    );
    let line = "- {rune: qsIt, record: {kind: contract, exit: baseline, by: 1}, selector: when.right.family, lead: qsDay, ligature: qsDay_qsIt}";
    let store = Store::new(&[("qsIt", &text), ("qsDay_qsIt", LIGATURE)], &registry).with_ledger("");
    let issue = store.issue("names qsDay but leaves out qsDay_qsIt");
    assert_eq!(issue.path, "policy.contract[0].when.right.family");
    assert!(
        issue
            .message
            .ends_with(&format!("ligature-omissions.yaml:\n{line}"))
    );
    Store::new(&[("qsIt", &text), ("qsDay_qsIt", LIGATURE)], &registry)
        .with_ledger(&format!("{line}\n"))
        .spec();
    let stale = Store::new(
        &[("qsIt", MINIMAL_RUNE), ("qsDay_qsIt", LIGATURE)],
        &registry,
    )
    .with_ledger(&format!("{line}\n"));
    assert_eq!(stale.issue("this entry matches no omission").path, "[0]");
}

#[test]
fn a_ligature_takes_its_trailing_component_s_outgoing_stroke() {
    let registry = format!("{MINIMAL_REGISTRY}{LIGATURE_REGISTRY_LINE}");
    let inheriting = LIGATURE.replace(
        "    outgoing: {exception: The drawing keeps no trailing stroke.}\n",
        "",
    ) + "      exits: {baseline: {x: 1}}\n";
    let spec = Store::new(
        &[("qsIt", MINIMAL_RUNE), ("qsDay_qsIt", &inheriting)],
        &registry,
    )
    .spec();
    let ligature = spec.runes.get("qsDay_qsIt").unwrap();
    assert_eq!(
        ligature.kern.inherits.get("sole").map(String::as_str),
        Some("sole")
    );
    let lost = LIGATURE.replace(
        "    outgoing: {exception: The drawing keeps no trailing stroke.}\n",
        "",
    );
    let store = Store::new(&[("qsIt", MINIMAL_RUNE), ("qsDay_qsIt", &lost)], &registry);
    assert_eq!(
        store
            .issue("preserved outgoing join loses surface.exits.baseline")
            .path,
        "stances.sole.outgoing"
    );
}

#[test]
fn left_conditions_name_the_ligatures_that_end_in_their_families() {
    let registry = "heights: {baseline: 0, x-height: 5, y6: 6, top: 8}\nboundary_tokens: {}\nfeatures: {}\npredicate_classes: {}\nfamilies:\n  qsDay: {codepoint: 0xE653}\n  qsIt: {codepoint: 0xE670}\n  qsDay_qsIt: {sequence: [qsDay, qsIt]}\n";
    let text = with_policy("  prefer:\n  - {stance: sole, when: {left: {family: qsIt}}}\n");
    let spec = Store::new(&[("qsIt", &text), ("qsDay_qsIt", LIGATURE)], registry).spec();
    let left = spec.runes.get("qsIt").unwrap().policy.prefer[0]
        .when
        .left
        .clone()
        .unwrap();
    assert_eq!(left.family, ["qsIt", "qsDay_qsIt"]);
}

#[test]
fn a_cosmetic_record_redraws_a_stance_at_its_size() {
    let record = |feature: &str, rows: usize| {
        let bitmap = vec!["\"#\""; rows].join(", ");
        format!(
            "{MINIMAL_RUNE}cosmetic:\n- {{feature: {feature}, stance: sole, bitmap: [{bitmap}]}}\n"
        )
    };
    let spec = it(&record("ss06", 6)).spec();
    let extras = dump::extras_json(&spec);
    assert!(extras.contains(
        "\"cosmetic\":{\"qsIt\":[{\"rune\":\"qsIt\",\"feature\":\"ss06\",\"stance\":\"sole\""
    ));
    assert!(!dump::spec_bytes(&spec).unwrap().contains("ss06\",\"stance"));
    assert!(it(&record("ss04", 6)).issue("is not a cosmetic set").path == "cosmetic[0].feature");
    assert!(
        it(&record("ss06", 9))
            .issue("a cosmetic drawing keeps its stance's size")
            .path
            == "cosmetic[0].bitmap"
    );
}

#[test]
fn a_yaml_error_is_one_issue_at_the_parser_s_line() {
    let issues = it("rune: qsIt\n  bad: [\n").issues();
    assert_eq!(issues.len(), 1);
    assert_eq!((issues[0].path.as_str(), issues[0].line), ("", Some(2)));
    assert_eq!(
        issues[0].message,
        "mapping values are not allowed in this context"
    );
    assert!(issues[0].file.ends_with("runes/qsIt.yaml"));
}

#[test]
fn a_key_written_twice_is_refused_at_its_second_line() {
    let text = MINIMAL_RUNE.replace("    motion: sole\n", "    motion: sole\n    motion: sole\n");
    let issue = it(&text).issue("already in this mapping");
    assert_eq!(
        issue.message,
        "the key 'motion' is already in this mapping, at line 8"
    );
    assert_eq!(
        (issue.path.as_str(), issue.line, issue.reader),
        ("stances.sole", Some(9), true)
    );
}

#[test]
fn what_the_two_yaml_versions_read_differently_is_refused_at_its_line() {
    let refused = |old: &str, new: &str| {
        let issues = it(&MINIMAL_RUNE.replace(old, new)).issues();
        assert_eq!(issues.len(), 1, "{issues:#?}");
        let issue = issues[0].clone();
        assert!(issue.reader && issue.file.ends_with("runes/qsIt.yaml"));
        (issue.message, issue.line)
    };
    let exit = "baseline: {x: 1, unjoined: safe}";
    assert_eq!(
        refused(exit, "baseline: {x: 010, unjoined: safe}"),
        (
            "the integer 010 has a leading zero: write it without leading zeros, or quoted if a string is meant"
                .to_string(),
            Some(20)
        )
    );
    assert_eq!(
        refused(exit, "baseline: {x: 18446744073709551616, unjoined: safe}"),
        (
            "the integer 18446744073709551616 is outside the 64-bit range".to_string(),
            Some(20)
        )
    );
    assert_eq!(
        refused(exit, "baseline: {x: !!int 1, unjoined: safe}"),
        (
            "the tag !!int is not allowed: write the value without it".to_string(),
            Some(20)
        )
    );
    assert_eq!(
        refused("rune: qsIt\n", "%YAML 1.2\n---\nrune: qsIt\n"),
        (
            "the directive '%YAML 1.2' is not allowed: remove it".to_string(),
            Some(1)
        )
    );
}

#[test]
fn an_expansion_past_the_node_budget_is_one_issue() {
    let laughs = (1..9).fold(
        format!("{MINIMAL_RUNE}x0: &x0 [x, x, x, x, x, x, x, x, x, x]\n"),
        |text, level| {
            let refs = vec![format!("*x{}", level - 1); 10].join(", ");
            format!("{text}x{level}: &x{level} [{refs}]\n")
        },
    );
    let issues = it(&laughs).issues();
    assert_eq!(issues.len(), 1, "{issues:#?}");
    assert_eq!(
        issues[0].message,
        format!(
            "the document's aliases expand it past {} nodes",
            ams_spec::yaml::MAX_NODES
        )
    );
    assert!(issues[0].reader);
}

#[test]
fn a_ledger_the_reader_refuses_is_its_one_issue() {
    let registry = format!("{MINIMAL_REGISTRY}{LIGATURE_REGISTRY_LINE}");
    let text = with_policy(
        "  contract:\n  - {exit: baseline, by: 1, when: {right: {family: [qsDay, qsMay]}}}\n",
    );
    for ledger in ["- [\n", "- a\n- a: 1\n  a: 2\n"] {
        let issues = Store::new(&[("qsIt", &text), ("qsDay_qsIt", LIGATURE)], &registry)
            .with_ledger(ledger)
            .issues();
        assert_eq!(issues.len(), 1, "{issues:#?}");
        assert!(issues[0].reader && issues[0].file.ends_with("ligature-omissions.yaml"));
    }
}

#[test]
fn scalars_read_by_the_yaml_1_2_core_schema() {
    let yes = MINIMAL_RUNE.replace("baseline: {x: 0}", "baseline: {x: 0, selectable: yes}");
    let issue = it(&yes).issue("expected boolean");
    assert_eq!(
        (issue.path.as_str(), issue.message.as_str()),
        (
            "stances.sole.surface.entries.baseline.selectable",
            "expected boolean, got str ('yes')"
        )
    );
    let octal = MINIMAL_RUNE.replace(
        "baseline: {x: 1, unjoined: safe}",
        "baseline: {x: 0o12, unjoined: safe}",
    );
    let spec = it(&octal).spec();
    let row = spec
        .runes
        .get("qsIt")
        .unwrap()
        .stances
        .get("sole")
        .unwrap()
        .surface
        .exits
        .get("baseline")
        .unwrap()
        .clone();
    assert_eq!(row.x, 10);
    let underscored = MINIMAL_RUNE.replace(
        "baseline: {x: 1, unjoined: safe}",
        "baseline: {x: 1_0, unjoined: safe}",
    );
    assert_eq!(
        it(&underscored).issue("expected integer").message,
        "expected integer, got str ('1_0')"
    );
    let dated =
        with_policy("  prefer:\n  - {stance: sole, when: {word: initial}, why: 2001-12-14}\n");
    it(&dated).spec();
    let merged = MINIMAL_RUNE.replace(
        "baseline: {x: 1, unjoined: safe}",
        "baseline: {<<: {x: 1}, unjoined: safe}",
    );
    assert!(
        it(&merged)
            .issue("unknown key '<<'")
            .path
            .ends_with("exits.baseline.<<")
    );
}

#[test]
fn the_switch_narrows_to_exactly_the_named_runes() {
    let registry = format!("{MINIMAL_REGISTRY}{LIGATURE_REGISTRY_LINE}");
    let store = Store::new(
        &[("qsIt", MINIMAL_RUNE), ("qsDay_qsIt", LIGATURE)],
        &registry,
    );
    let refuse = |names: &[&str]| {
        let names: Vec<String> = names.iter().map(|name| name.to_string()).collect();
        narrowed(store.spec(), &names).unwrap_err().to_string()
    };
    assert_eq!(refuse(&[]), "AMS_RUNES: names no runes");
    assert_eq!(
        refuse(&["qsIt", "qsNope"]),
        "AMS_RUNES: names runes the store does not hold: qsNope"
    );
    assert_eq!(
        refuse(&["qsDay_qsIt"]),
        "AMS_RUNES: names ligatures without every component they name: qsDay_qsIt"
    );
    let small = narrowed(store.spec(), &["qsIt".to_string()]).unwrap();
    assert!(small.narrowed);
    assert_eq!(small.runes.keys().collect::<Vec<_>>(), ["qsIt"]);
    let alone = Store::new(&[("qsIt", MINIMAL_RUNE)], MINIMAL_REGISTRY);
    assert!(
        !narrowed(alone.spec(), &["qsIt".to_string()])
            .unwrap()
            .narrowed
    );
}

#[test]
fn a_file_the_reader_refuses_is_one_issue_and_the_others_still_load() {
    let dangling = MINIMAL_RUNE.replace("motion: sole", "motion: pole");
    let store = Store::new(
        &[("qsIt", &dangling), ("qsMay", "rune: qsMay\n  bad: [\n")],
        MINIMAL_REGISTRY,
    );
    let issues = store.issues();
    assert!(
        issues
            .iter()
            .any(|issue| issue.file.ends_with("qsMay.yaml") && issue.path.is_empty())
    );
    assert!(
        issues
            .iter()
            .any(|issue| issue.message.contains("not in the ductus"))
    );
    assert!(
        !issues
            .iter()
            .any(|issue| issue.message.contains("must be a YAML mapping"))
    );
}

/// A ligature of three letters is refused at its rune's `sequence`; the same store with a ligature of two loads.
#[test]
fn a_ligature_of_more_than_two_letters_is_refused() {
    let store = |sequence: &str| {
        let registry = format!("{MINIMAL_REGISTRY}  qsDay_qsIt: {{sequence: {sequence}}}\n");
        let ligature = LIGATURE.replace("[qsDay, qsIt]", sequence);
        Store::new(
            &[("qsIt", MINIMAL_RUNE), ("qsDay_qsIt", &ligature)],
            &registry,
        )
    };
    store("[qsDay, qsIt]").spec();
    let issue = store("[qsDay, qsIt, qsIt]").issue("do not support");
    assert_eq!(issue.path, "sequence");
    assert_eq!(issue.line, Some(2));
    assert_eq!(
        issue.message,
        "a ligature of 3 letters: the tables do not support one of more than two yet"
    );
    assert!(issue.file.ends_with("qsDay_qsIt.yaml"), "{}", issue.file);
}

/// ·It with one resolve, beside a ·May whose policy holds a prefer `low` and a contract `tight`.
fn resolving(against: &str, pick: &str) -> Store {
    let it = with_policy(&format!(
        "  resolve:\n  - against: {against}\n    pick: {pick}\n    why: tie.\n"
    ));
    let may = MINIMAL_RUNE
        .replace("qsIt", "qsMay")
        .replace("0xE670", "0xE665")
        + "policy:
  prefer:
  - {id: keep-low, cell: {exit: baseline}}
  contract:
  - {id: pull-back, exit: baseline, by: 1, when: {right: {family: qsDay}}}
";
    Store::new(&[("qsIt", &it), ("qsMay", &may)], MINIMAL_REGISTRY)
}

#[test]
fn a_resolve_s_pick_names_a_cell() {
    let low = "{rune: qsMay, id: keep-low}";
    let spec = resolving(low, "{stance: sole, entry: none, exit: baseline}").spec();
    assert_eq!(spec.runes.get("qsIt").unwrap().policy.resolve.len(), 1);
    for (pick, path, message) in [
        (
            "{exits: baseline}",
            "policy.resolve[0].pick.exits",
            "unknown key 'exits' (closed vocabulary; expected one of ['entry', 'exit', 'stance'])",
        ),
        ("{}", "policy.resolve[0].pick", "must have at least 1 keys"),
        (
            "{exit: }",
            "policy.resolve[0].pick.exit",
            "must be one of ['baseline', 'x-height', 'y6', 'top', 'none'], got None",
        ),
    ] {
        let issues = resolving(low, pick).issues();
        assert_eq!(issues.len(), 1, "{pick}: {issues:#?}");
        assert_eq!(
            (issues[0].path.as_str(), issues[0].message.as_str()),
            (path, message)
        );
        assert!(issues[0].file.ends_with("qsIt.yaml") && issues[0].line.is_some());
    }
}

/// ·May of the stances `loop` and `flat` and ·It of `sole`, each with a prefer and the other's resolve against it: ·May's where `held` says so, over a window whose first letter `when` reads the right of.
fn picking(held: &str, when: &str, stance: &str) -> Vec<(String, String)> {
    let resolve = |rune: &str| {
        format!(
            "  resolve:\n  - {{against: {{rune: {rune}, id: low}}, {when}pick: {{stance: {stance}}}, why: tie.}}\n"
        )
    };
    let prefer = "policy:\n  prefer:\n  - {id: low, cell: {exit: baseline}}\n";
    let may = MINIMAL_RUNE
        .replace("qsIt", "qsMay")
        .replace("0xE670", "0xE665")
        .replace("stances:\n  sole:", "stances:\n  loop:");
    let flat = may[may.find("  loop:").unwrap()..].replace("  loop:", "  flat:");
    let (mut it, mut may) = (
        format!("{MINIMAL_RUNE}{prefer}"),
        format!("{may}{flat}{prefer}  order: [loop, flat]\n"),
    );
    if held == "qsIt" {
        it += &resolve("qsMay");
    } else {
        may += &resolve("qsIt");
    }
    let store = Store::new(&[("qsIt", &it), ("qsMay", &may)], MINIMAL_REGISTRY);
    let Err(error) = load_spec(&store.inputs()).result else {
        return Vec::new();
    };
    let SpecLoadError::Spec(issues) = error else {
        panic!("{error:?}");
    };
    issues
        .into_iter()
        .map(|issue| (issue.path, issue.message))
        .collect()
}

#[test]
fn a_resolve_s_pick_is_a_stance_of_the_first_letter() {
    const OF_MAY: &str = "qsMay, whose stances are ['loop', 'flat']";
    const OF_IT: &str = "qsIt, whose stances are ['sole']";
    let before = |name: &str| format!("when: {{right: {{family: {name}}}}}, ");
    let except = |name: &str| format!("when: {{right: {{except: [{{family: {name}}}]}}}}, ");
    // The file that holds the resolve, its `when:`, and the letters its `pick:` may be a cell of.
    for (held, when, letters) in [
        ("qsMay", before("qsIt"), vec![OF_MAY]),
        ("qsMay", before("qsMay"), vec![OF_IT]),
        ("qsIt", before("qsMay"), vec![OF_IT]),
        ("qsIt", before("qsIt"), vec![OF_MAY]),
        ("qsIt", except("qsMay"), vec![OF_MAY]),
        ("qsIt", except("qsIt"), vec![OF_IT]),
        ("qsIt", before("[qsMay, qsIt]"), vec![OF_IT, OF_MAY]),
        ("qsIt", String::new(), vec![OF_IT, OF_MAY]),
        (
            "qsMay",
            "when: {right: {class: can-enter-at-baseline}}, ".to_string(),
            vec![OF_MAY, OF_IT],
        ),
    ] {
        for (stance, of) in [("flat", OF_MAY), ("sole", OF_IT), ("half", "")] {
            let issues = picking(held, &when, stance);
            if letters.contains(&of) {
                assert_eq!(issues, [], "{held} {when} {stance}");
                continue;
            }
            assert_eq!(
                issues,
                [(
                    "policy.resolve[0].pick.stance".to_string(),
                    format!(
                        "stance '{stance}' is no stance of {}: a pick: is the cell of the first of the two letters",
                        letters.join("; nor of ")
                    )
                )],
                "{held} {when}"
            );
        }
    }
}

#[test]
fn a_resolve_names_a_prefer_by_its_id() {
    let pick = "{exit: baseline}";
    assert_eq!(
        resolving("{rune: qsMay}", pick)
            .issue("missing required key 'id'")
            .path,
        "policy.resolve[0].against.id"
    );
    let contract = resolving("{rune: qsMay, id: pull-back}", pick).issue("names qsMay's contract");
    assert_eq!(contract.path, "policy.resolve[0].against.id");
    assert_eq!(
        contract.message,
        "resolve's against: names qsMay's contract record 'pull-back', and a resolve settles only a conflict between two prefers: name the prefer that conflicts"
    );
    assert_eq!(
        resolving("{rune: qsMay, id: keep-lower}", pick)
            .issue("has no record with id 'keep-lower'")
            .path,
        "policy.resolve[0]"
    );
}

#[test]
fn a_record_decided_by_two_letters_takes_one_then() {
    let when = |hops: usize, carried: bool| {
        let mut node = "{family: qsIt}".to_string();
        for _ in 0..hops {
            node = format!("{{family: qsDay, then: {node}}}");
        }
        if carried {
            node = format!("{{family: qsDay, except: [{node}]}}");
        }
        format!("when: {{right: {node}}}")
    };
    let policy = |record: &str| with_policy(&format!("  {record}, WHEN}}\n"));
    let unlock =
        format!("{MINIMAL_RUNE}      unlocks:\n      - {{feature: ss04, exit: x-height, WHEN}}\n");
    for (owner, path, text) in [
        (
            "an extend",
            "policy.extend[0].when.right",
            policy("extend:\n  - {exit: baseline, by: 1"),
        ),
        (
            "a contract",
            "policy.contract[0].when.right",
            policy("contract:\n  - {exit: baseline, by: 1"),
        ),
        (
            "a pad_left",
            "policy.pad_left[0].when.right",
            policy("pad_left:\n  - {by: 1"),
        ),
        (
            "an unlock",
            "stances.sole.surface.unlocks[0].when.right",
            unlock,
        ),
    ] {
        let text = |hops: usize, carried: bool| text.replace("WHEN", &when(hops, carried));
        it(&text(1, false)).spec();
        it(&text(1, true)).spec();
        for carried in [false, true] {
            let issue = it(&text(2, carried)).issue("only one letter past");
            let effect = match (owner, carried) {
                ("an unlock", false) => {
                    "the record already applies whatever letter comes next, so ending its chain there changes nothing"
                }
                ("an unlock", true) => {
                    "as written the exception never applies, and with its chain ended there it applies whatever letter comes next"
                }
                (_, false) => {
                    "as written the record never applies, and with its chain ended there it applies whatever letter comes next"
                }
                (_, true) => {
                    "the exception already applies whatever letter comes next, so ending its chain there changes nothing"
                }
            };
            assert_eq!(issue.path, path);
            assert_eq!(
                issue.message,
                format!(
                    "{owner} is decided by the two letters that follow, so its right-side then: chain may reach only one letter past the immediate right neighbor, counting hops carried by except: entries: end the chain there; {effect}"
                )
            );
        }
    }
}

/// The letter before offers its join after a check that sees one letter past this rune, so an unlock that check depends on reads no further.
#[test]
fn an_unlock_the_letter_before_depends_on_takes_no_then() {
    const HOP: &str = "{family: qsDay, then: {family: qsIt}}";
    const CARRIED: &str = "{family: qsDay, except: [{family: qsDay, then: {family: qsIt}}]}";
    const TWO_HOPS: &str = "{family: qsDay, then: {family: qsDay, then: {family: qsIt}}}";
    const PLAIN: &str = "{family: qsDay}";
    const PATH: &str = "stances.sole.surface.unlocks[0].when.right";
    const ENTRY: &str = "an entry unlock must be decidable one position to the left of the rune it opens, because the letter before offers the join and sees only one letter past this rune, so right.then is forbidden on it: name only the next letter here, and have the letter before stand down with a prefer, which may read further";
    const PAIRING: &str = "this pairing unlock is the stance's only way to take baseline without a further unlock or join, so it must be decidable one position to the left, and right.then is forbidden on it: allow baseline with exit: none, or name only the next letter here";
    const ENTRY_GRANT: &str = "entry: x-height";
    const EXIT_GRANT: &str = "exit: x-height";
    const BOTH_JOINED: &str = "pairing: {entry: baseline, exit: baseline}";
    const ENTRY_ALONE: &str = "pairing: {entry: baseline, exit: none}";
    const EXIT_ALONE: &str = "pairing: {entry: none, exit: baseline}";
    const NEVER_JOINED: &str = "{entry: baseline, exit: baseline}";
    const NEVER_ALONE: &str = "{entry: baseline, exit: none}";
    let never = |pairs: &[&str]| format!("      pairings: {{never: [{}]}}\n", pairs.join(", "));
    let only = |pairs: &[&str]| format!("      pairings: {{only: [{}]}}\n", pairs.join(", "));
    let unlock = |rows: &str, grant: &str, right: &str| {
        format!(
            "{MINIMAL_RUNE}{rows}      unlocks:\n      - {{feature: ss04, {grant}, when: {{right: {right}}}}}\n"
        )
    };
    let both_refused = never(&[NEVER_JOINED, NEVER_ALONE]);
    let alone_left_out = only(&["{entry: none, exit: none}"]);
    let exit_required = format!("{}      require: [exit]\n", never(&[NEVER_JOINED]));

    for right in [HOP, CARRIED, TWO_HOPS] {
        refused(&[
            (unlock("", ENTRY_GRANT, right), PATH, ENTRY),
            (unlock(&both_refused, BOTH_JOINED, right), PATH, PAIRING),
            (unlock(&both_refused, ENTRY_ALONE, right), PATH, PAIRING),
            (unlock(&alone_left_out, BOTH_JOINED, right), PATH, PAIRING),
            (unlock(&exit_required, BOTH_JOINED, right), PATH, PAIRING),
        ]);
    }
    for (rows, grant) in [
        ("", ENTRY_GRANT),
        (both_refused.as_str(), BOTH_JOINED),
        (both_refused.as_str(), ENTRY_ALONE),
        (alone_left_out.as_str(), BOTH_JOINED),
        (exit_required.as_str(), BOTH_JOINED),
    ] {
        it(&unlock(rows, grant, PLAIN)).spec();
    }

    let joined_refused = never(&[NEVER_JOINED]);
    let alone_listed = only(&[NEVER_ALONE, "{entry: none, exit: none}"]);
    let exit_alone_refused = never(&["{entry: none, exit: baseline}"]);
    for (rows, grant) in [
        ("", EXIT_GRANT),
        (joined_refused.as_str(), BOTH_JOINED),
        (alone_listed.as_str(), BOTH_JOINED),
        (exit_alone_refused.as_str(), EXIT_ALONE),
    ] {
        it(&unlock(rows, grant, HOP)).spec();
        it(&unlock(rows, grant, CARRIED)).spec();
        it(&unlock(rows, grant, TWO_HOPS)).issue("only one letter past");
    }
}

#[test]
fn each_chain_past_the_second_letter_has_its_own_sentence() {
    const LONG: &str = "then: {family: qsDay, then: {family: qsIt}}";
    let changes = |what: &str| {
        format!(
            "as written {what} never applies, and with its chain ended there it applies whatever letter comes next"
        )
    };
    let keeps = |what: &str| {
        format!(
            "{what} already applies whatever letter comes next, so ending its chain there changes nothing"
        )
    };
    let both = format!("{{family: qsDay, {LONG}, except: [{{family: qsDay, {LONG}}}]}}");
    let inner = format!(
        "{{family: qsDay, except: [{{family: qsDay, except: [{{family: qsDay, {LONG}}}]}}]}}"
    );
    for (right, extend, unlock) in [
        (
            &both,
            [changes("the record"), keeps("the exception")].join("; "),
            [keeps("the record"), changes("the exception")].join("; "),
        ),
        (
            &inner,
            changes("the exception to the exception"),
            keeps("the exception to the exception"),
        ),
    ] {
        let when = format!("when: {{right: {right}}}");
        let extended = with_policy(&format!(
            "  extend:\n  - {{exit: baseline, by: 1, {when}}}\n"
        ));
        let unlocked = format!(
            "{MINIMAL_RUNE}      unlocks:\n      - {{feature: ss04, exit: x-height, {when}}}\n"
        );
        for (text, effect) in [(extended, extend), (unlocked, unlock)] {
            let message = it(&text).issue("only one letter past").message;
            let (_, said) = message.split_once("end the chain there; ").unwrap();
            assert_eq!(said, effect, "{right}");
        }
    }
}

/// ·It with one contract that reads its left, beside a ·Day of two stances and a ·May of one.
fn after_the_left(left: &str) -> (String, Store) {
    let it = with_policy(&format!(
        "  contract:\n  - entry: baseline\n    by: 1\n    when:\n      left:\n{left}"
    ));
    let day = MINIMAL_RUNE
        .replace("qsIt", "qsDay")
        .replace("0xE670", "0xE653")
        .replace("stances:\n  sole:", "stances:\n  full:");
    let half = day[day.find("  full:").unwrap()..].replace("  full:", "  half:");
    let may = MINIMAL_RUNE
        .replace("qsIt", "qsMay")
        .replace("0xE670", "0xE665");
    let store = Store::new(
        &[
            ("qsIt", &it),
            ("qsDay", &format!("{day}{half}")),
            ("qsMay", &may),
        ],
        MINIMAL_REGISTRY,
    );
    (it, store)
}

#[test]
fn a_left_condition_s_stance_is_one_its_letters_have() {
    for left in [
        "        family: qsDay\n        stance: half\n",
        "        class: can-enter-at-baseline\n        stance: half\n",
        "        stance: half\n",
        "        family: [qsDay, qsMay]\n        except:\n        - {family: qsDay, stance: half}\n",
        "        family: qsDay\n        except:\n        - {stance: half}\n",
        "        family: [qsDay, qsMay]\n        except:\n        - {stance: half}\n",
    ] {
        after_the_left(left).1.spec();
    }
    for (left, at, line, message) in [
        (
            "        family: qsDay\n        stance: hlf\n",
            "stance",
            "        stance: hlf",
            "stance 'hlf' is no stance of qsDay, whose stances are ['full', 'half']",
        ),
        (
            "        family: [qsDay, qsMay, qsIt]\n        stance: half\n",
            "stance",
            "        stance: half",
            "stance 'half' is no stance of qsMay, whose stances are ['sole']; nor of qsIt, whose stances are ['sole']",
        ),
        (
            "        class: can-enter-at-baseline\n        stance: hlf\n",
            "stance",
            "        stance: hlf",
            "stance 'hlf' is no stance of any letter in can-enter-at-baseline",
        ),
        (
            "        stance: hlf\n",
            "stance",
            "        stance: hlf",
            "stance 'hlf' is no stance of any letter",
        ),
        (
            "        family: qsDay\n        except:\n        - {stance: sole}\n",
            "except[0].stance",
            "        - {stance: sole}",
            "stance 'sole' is no stance of qsDay, whose stances are ['full', 'half']",
        ),
        (
            "        family: [qsDay, qsMay]\n        except:\n        - {stance: hlf}\n",
            "except[0].stance",
            "        - {stance: hlf}",
            "stance 'hlf' is no stance of qsDay, whose stances are ['full', 'half']; nor of qsMay, whose stances are ['sole']",
        ),
    ] {
        let (text, store) = after_the_left(left);
        let issues = store.issues();
        assert_eq!(issues.len(), 1, "{left}: {issues:#?}");
        assert_eq!(issues[0].path, format!("policy.contract[0].when.left.{at}"));
        assert_eq!(issues[0].message, message);
        assert_eq!(issues[0].line, Some(line_of(&text, line)));
    }
}

#[test]
fn a_left_family_stands_for_the_ligatures_that_end_in_it() {
    let after = |left: &str| {
        with_policy(&format!(
            "  contract:\n  - {{entry: baseline, by: 1, when: {{left: {left}}}}}\n"
        ))
    };
    let day = MINIMAL_RUNE
        .replace("qsIt", "qsDay")
        .replace("0xE670", "0xE653");
    let utter = MINIMAL_RUNE
        .replace("qsIt", "qsUtter")
        .replace("0xE670", "0xE67A");
    let ligature = MINIMAL_RUNE
        .replace("rune: qsIt", "rune: qsDay_qsUtter")
        .replace("codepoint: 0xE670", "sequence: [qsDay, qsUtter]")
        .replace(
            "stances:\n  sole:",
            "stances:\n  full:\n    outgoing: {stance: sole}",
        );
    let half = ligature[ligature.find("  full:").unwrap()..].replace("  full:", "  half:");
    let ligature = format!("{ligature}{half}policy:\n  order: [full, half]\n");
    let registry = MINIMAL_REGISTRY.replace(
        "  qsMay:",
        "  qsUtter: {codepoint: 0xE67A}\n  qsDay_qsUtter: {sequence: [qsDay, qsUtter]}\n  qsMay:",
    );
    let store = |left: &str| {
        let it = after(left);
        Store::new(
            &[
                ("qsIt", it.as_str()),
                ("qsDay", &day),
                ("qsUtter", &utter),
                ("qsDay_qsUtter", &ligature),
            ],
            &registry,
        )
    };
    for left in [
        "{family: qsDay_qsUtter, stance: half}",
        "{family: qsUtter, stance: half}",
        "{family: qsUtter, except: [{stance: half}]}",
        "{family: qsUtter, except: [{family: qsDay_qsUtter, stance: half}]}",
    ] {
        store(left).spec();
    }
    let spec = store("{family: qsUtter, stance: half}").spec();
    let contract = &spec.runes.get("qsIt").unwrap().policy.contract[0];
    assert_eq!(
        contract.when.left.as_ref().unwrap().family,
        ["qsUtter", "qsDay_qsUtter"]
    );
    for (left, at, message) in [
        (
            "{family: qsUtter, except: [{family: qsUtter, stance: half}]}",
            "except[0].stance",
            "stance 'half' is no stance of qsUtter, whose stances are ['sole']; qsDay_qsUtter has it, and family: names a ligature only by its own name",
        ),
        (
            "{family: qsUtter, stance: hlf}",
            "stance",
            "stance 'hlf' is no stance of qsUtter, whose stances are ['sole']",
        ),
        (
            "{family: qsUtter, except: [{stance: hlf}]}",
            "except[0].stance",
            "stance 'hlf' is no stance of qsUtter, whose stances are ['sole']",
        ),
    ] {
        let issue = store(left).issue("is no stance of qsUtter");
        assert_eq!(issue.path, format!("policy.contract[0].when.left.{at}"));
        assert_eq!(issue.message, message);
    }
}

#[test]
fn every_place_a_left_condition_stands_has_its_stance_checked() {
    let from = MINIMAL_RUNE.replace(
        "baseline: {x: 0}",
        "baseline: {x: 0, from: [{family: qsIt, stance: half}]}",
    );
    assert_eq!(
        it(&from).issue("is no stance of qsIt").path,
        "stances.sole.surface.entries.baseline.from[0].stance"
    );
    let unlock = format!(
        "{MINIMAL_RUNE}      unlocks:\n      - {{feature: ss04, exit: x-height, when: {{left: {{family: qsIt, stance: half}}}}}}\n"
    );
    assert_eq!(
        it(&unlock).issue("is no stance of qsIt").path,
        "stances.sole.surface.unlocks[0].when.left.stance"
    );
    // A family the store holds no rune of is passed over, as in a store of a few runes.
    it(&unlock.replace("family: qsIt", "family: qsDay")).spec();
}

#[test]
fn an_except_on_the_right_names_letters_and_no_stance() {
    let refuse = |atom: &str| {
        with_policy(&format!(
            "  refuse:\n  - when:\n      right:\n        family: qsDay\n        except:\n        - {atom}\n"
        ))
    };
    let toward = |atom: &str| {
        MINIMAL_RUNE.replace(
            "unjoined: safe}",
            &format!("unjoined: safe, toward: [{{family: qsDay, except: [{atom}]}}]}}"),
        )
    };
    it(&refuse("{family: qsDay}")).spec();
    it(&toward("{class: can-enter-at-baseline}")).spec();
    for (text, path) in [
        (
            refuse("{family: qsDay, stance: half}"),
            "policy.refuse[0].when.right.except[0].stance",
        ),
        (
            toward("{family: qsDay, stance: half}"),
            "stances.sole.surface.exits.baseline.toward[0].except[0].stance",
        ),
    ] {
        let issues = it(&text).issues();
        assert_eq!(issues.len(), 1, "{issues:#?}");
        assert_eq!(issues[0].path, path);
        assert_eq!(
            issues[0].message,
            "unknown key 'stance' (closed vocabulary; expected one of ['class', 'family'])"
        );
        assert!(issues[0].line.is_some());
    }
}

#[test]
fn a_code_point_is_one_entry_s() {
    for (written, repeated, path, message) in [
        (
            "qsMay: {codepoint: 0xE665}",
            "qsMay: {codepoint: 0xE653}",
            "families.qsMay.codepoint",
            "code point 0xE653 is already qsDay's; give qsMay its own",
        ),
        (
            "qsMay: {codepoint: 0xE665}",
            "qsMay: {codepoint: 0x20}",
            "families.qsMay.codepoint",
            "code point 0x0020 is already space's; give qsMay its own",
        ),
    ] {
        let registry = MINIMAL_REGISTRY.replace(written, repeated);
        assert_ne!(registry, MINIMAL_REGISTRY);
        let issues = Store::new(&[("qsIt", MINIMAL_RUNE)], &registry).issues();
        assert_eq!(issues.len(), 1, "{issues:#?}");
        assert_eq!(
            (issues[0].path.as_str(), issues[0].message.as_str()),
            (path, message)
        );
        assert_eq!(
            issues[0].line,
            Some(line_of(&registry, &format!("  {repeated}")))
        );
    }
}

#[test]
fn a_whole_store_holds_a_file_for_every_family() {
    let day = MINIMAL_RUNE
        .replace("qsIt", "qsDay")
        .replace("0xE670", "0xE653");
    let store = Store::new(&[("qsIt", MINIMAL_RUNE), ("qsDay", &day)], MINIMAL_REGISTRY);
    // The name a rune file has to end in, `.yaml`, is what this one lacks.
    std::fs::write(store.root.join("runes/qsMay.yml"), "rune: qsMay\n").unwrap();
    let whole = || {
        load_spec(&Inputs {
            whole: true,
            ..store.inputs()
        })
        .result
    };
    let Err(SpecLoadError::Spec(issues)) = whole() else {
        panic!("a store without qsMay is not whole");
    };
    assert_eq!(issues.len(), 1, "{issues:#?}");
    assert_eq!(issues[0].path, "families.qsMay");
    assert!(issues[0].file.ends_with("script.yaml"));
    assert_eq!(
        issues[0].line,
        Some(line_of(MINIMAL_REGISTRY, "  qsMay: {codepoint: 0xE665}"))
    );
    assert!(
        issues[0].message.starts_with("qsMay has no rune file: ")
            && issues[0].message.ends_with(
                "/runes holds no qsMay.yaml. Add the file, or take qsMay out of the registry"
            ),
        "{}",
        issues[0].message
    );
    store.spec();
    let may = MINIMAL_RUNE
        .replace("qsIt", "qsMay")
        .replace("0xE670", "0xE665");
    std::fs::write(store.root.join("runes/qsMay.yaml"), may).unwrap();
    assert!(whole().is_ok());
}

/// Each text is refused with one issue, at `path` and saying `message`.
fn refused(cases: &[(String, &str, &str)]) {
    for (text, path, message) in cases {
        let issues = it(text).issues();
        assert_eq!(issues.len(), 1, "{text}\n{issues:#?}");
        assert_eq!(
            (issues[0].path.as_str(), issues[0].message.as_str()),
            (*path, *message)
        );
        assert!(issues[0].line.is_some());
    }
}

#[test]
fn a_prefer_names_what_it_favors() {
    refused(&[(
        with_policy("  prefer:\n  - {when: {right: {family: qsDay}}}\n"),
        "policy.prefer[0]",
        "a prefer favors a stance: or a cell:, and this one names neither, so it would favor nothing: say which it favors, or delete it",
    )]);
    it(&with_policy("  prefer:\n  - {stance: sole}\n")).spec();
}

#[test]
fn a_contract_s_by_stands_alone() {
    let sibling = MINIMAL_RUNE.replace(
        "    surface:",
        "    bitmaps:\n      short: {bitmap: [\" \", \"#\", \"#\", \"#\", \"#\", \"#\"]}\n    surface:",
    );
    let contract = |keys: &str| {
        format!(
            "{sibling}policy:\n  contract:\n  - {{exit: baseline, {keys}, when: {{right: {{family: qsDay}}}}}}\n"
        )
    };
    for keys in ["by: 1", "trim: 1", "bind: short", "bind: short, trim: 1"] {
        it(&contract(keys)).spec();
    }
    refused(&[
        (
            contract("by: 1, trim: 1"),
            "policy.contract[0].by",
            "a contract takes its shape from trim: when it has one, so this by: is ignored: delete it, or keep it alone",
        ),
        (
            contract("by: 1, trim: 1, bind: short"),
            "policy.contract[0].by",
            "a contract takes its shape from bind: and trim: when it has one, so this by: is ignored: delete it, or keep it alone",
        ),
    ]);
}

#[test]
fn an_extend_s_ok_holds_its_own_by() {
    let extend = |ok: &str| {
        with_policy(&format!(
            "  extend:\n  - {{exit: baseline, by: 2, ok: {ok}, when: {{right: {{family: qsDay}}}}}}\n"
        ))
    };
    it(&extend("[2, 2]")).spec();
    it(&extend("[0, 3]")).spec();
    refused(&[
        (
            extend("[3, 1]"),
            "policy.extend[0].ok",
            "ok: [3, 1] runs backwards and accepts no extension: write the smaller number first",
        ),
        (
            extend("[0, 1]"),
            "policy.extend[0].ok",
            "ok: [0, 1] leaves out this record's own by: 2, the extension it adds: widen the range or change the by:",
        ),
    ]);
}

#[test]
fn a_record_written_twice_is_refused() {
    let twice = |kind: &str, first: &str, second: &str| {
        with_policy(&format!("  {kind}:\n  - {first}\n  - {second}\n"))
    };
    let after = "when: {right: {family: qsDay}}";
    let refuse = format!("{{{after}}}");
    let noted = format!("{{id: no-day, {after}, why: It is ugly.}}");
    let prefer = format!("{{stance: sole, {after}}}");
    let unlocks = format!(
        "{MINIMAL_RUNE}      unlocks:\n      - {{feature: ss04, exit: x-height}}\n      - {{feature: ss04, exit: x-height, why: Both.}}\n"
    );
    refused(&[
        (
            twice("refuse", &refuse, &refuse),
            "policy.refuse[1]",
            "policy.refuse[1] repeats policy.refuse[0] and changes nothing; delete one of the two",
        ),
        (
            twice("refuse", &refuse, &noted),
            "policy.refuse[1]",
            "policy.refuse[1] repeats policy.refuse[0] and changes nothing; delete one of the two",
        ),
        (
            twice("prefer", &prefer, &prefer),
            "policy.prefer[1]",
            "policy.prefer[1] repeats policy.prefer[0] and changes nothing; delete one of the two",
        ),
        (
            twice(
                "extend",
                &format!("{{exit: baseline, by: 1, {after}}}"),
                &format!("{{exit: baseline, by: 1, {after}, why: Again.}}"),
            ),
            "policy.extend[1]",
            "policy.extend[1] repeats policy.extend[0] and changes nothing; delete one of the two",
        ),
        (
            format!(
                "{MINIMAL_RUNE}kern:\n- {{right: {{family: qsDay}}, by: -1}}\n- {{right: {{family: qsDay}}, by: -1}}\n"
            ),
            "kern[1]",
            "kern[1] repeats kern[0] and changes nothing; delete one of the two",
        ),
        (
            unlocks,
            "stances.sole.surface.unlocks[1]",
            "stances.sole.surface.unlocks[1] repeats stances.sole.surface.unlocks[0] and changes nothing; delete one of the two",
        ),
    ]);
    let listed = "when: {right: {family: [qsDay]}}";
    for (kind, first, second) in [
        ("refuse", refuse.clone(), format!("{{{listed}}}")),
        (
            "prefer",
            prefer.clone(),
            format!("{{stance: sole, mode: yields-to-joins, {after}}}"),
        ),
        (
            "extend",
            format!("{{exit: baseline, by: 1, {after}}}"),
            format!("{{exit: baseline, by: 1, ok: [1, 1], {listed}}}"),
        ),
        (
            "extend",
            format!("{{exit: baseline, by: 1, {after}}}"),
            format!("{{exit: baseline, by: 1, {listed}}}"),
        ),
        (
            "extend",
            "{exit: baseline, by: 1, when: {right: {except: [{family: qsDay}]}}}".to_string(),
            "{exit: baseline, by: 1, when: {right: {except: [{family: [qsDay]}]}}}".to_string(),
        ),
    ] {
        let issues = it(&twice(kind, &first, &second)).issues();
        assert_eq!(issues.len(), 1, "{first} {second}: {issues:#?}");
        assert_eq!(issues[0].path, format!("policy.{kind}[1]"));
        assert!(issues[0].message.contains("[1] repeats policy."));
    }
    it(&twice(
        "refuse",
        &refuse,
        &format!("{{exit: baseline, {after}}}"),
    ))
    .spec();
    it(&twice(
        "prefer",
        &prefer,
        &format!("{{stance: sole, mode: absolute, {after}, why: Always.}}"),
    ))
    .spec();
    // The kern editor checks a save that repeats a hand-written list, then drops the repeat.
    it(&format!(
        "{MINIMAL_RUNE}kern:\n- {{right: {{family: [qsIt]}}, by: -1}}\n- {{right: {{family: qsIt}}, by: -1}}\n"
    ))
    .spec();
}

#[test]
fn a_boundary_stands_beside_no_letter() {
    let refuse = |left: &str| with_policy(&format!("  refuse:\n  - when: {{left: {{{left}}}}}\n"));
    it(&refuse("is: boundary")).spec();
    refused(&[
        (
            refuse("is: boundary, family: qsDay"),
            "policy.refuse[0].when.left.family",
            "is: boundary matches a boundary and family: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two",
        ),
        (
            refuse("is: namer-dot, class: can-enter-at-baseline"),
            "policy.refuse[0].when.left.class",
            "is: namer-dot matches a boundary and class: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two",
        ),
        (
            refuse("is: boundary, joined_at: none"),
            "policy.refuse[0].when.left.joined_at",
            "is: boundary matches a boundary and joined_at: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two",
        ),
        (
            refuse("is: boundary, stroke: diagonal"),
            "policy.refuse[0].when.left.stroke",
            "is: boundary matches a boundary and stroke: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two",
        ),
        (
            refuse("is: boundary").replace(
                "left: {is: boundary}",
                "right: {is: boundary, stroke: diagonal}",
            ),
            "policy.refuse[0].when.right.stroke",
            "is: boundary matches a boundary and stroke: only a letter, and no neighbor is both, so this condition matches nothing: keep one of the two",
        ),
    ]);
}

/// Past a boundary every further hop reads as the end of the text, so a `then:` stands beside no `is:`, wherever in a right condition the two are; an `is:` at the end of a letter's chain stands.
#[test]
fn a_then_stands_beside_no_boundary() {
    const MESSAGE: &str = "a then: beside is: can never see a letter, because past a boundary every further hop reads as the end of the text, whatever letters follow: drop the then:, or the is:";
    let prefer = |right: &str| {
        with_policy(&format!(
            "  prefer:\n  - {{stance: sole, when: {{right: {{{right}}}}}}}\n"
        ))
    };
    for boundary in ["boundary", "namer-dot"] {
        let beside = format!("is: {boundary}, then: {{family: qsDay}}");
        let right = "policy.prefer[0].when.right";
        for (text, path) in [
            (prefer(&beside), format!("{right}.then")),
            (
                prefer(&format!("is: {boundary}, then: {{is: boundary}}")),
                format!("{right}.then"),
            ),
            (
                prefer(&format!("family: qsDay, then: {{{beside}}}")),
                format!("{right}.then.then"),
            ),
            (
                prefer(&format!("except: [{{family: qsDay}}, {{{beside}}}]")),
                format!("{right}.except[1].then"),
            ),
            (
                with_policy(&format!(
                    "  extend:\n  - {{exit: baseline, by: 1, when: {{right: {{{beside}}}}}}}\n"
                )),
                "policy.extend[0].when.right.then".to_string(),
            ),
            (
                format!(
                    "{MINIMAL_RUNE}      unlocks:\n      - {{feature: ss04, exit: x-height, when: {{right: {{{beside}}}}}}}\n"
                ),
                "stances.sole.surface.unlocks[0].when.right.then".to_string(),
            ),
        ] {
            refused(&[(text, &path, MESSAGE)]);
        }
        for right in [
            format!("is: {boundary}"),
            format!("family: qsDay, then: {{is: {boundary}}}"),
            format!("family: qsDay, then: {{family: qsDay, then: {{is: {boundary}}}}}"),
            format!("family: qsDay, except: [{{family: qsDay, then: {{is: {boundary}}}}}]"),
            format!("except: [{{is: {boundary}}}], then: {{family: qsDay}}"),
        ] {
            it(&prefer(&right)).spec();
        }
    }
}

#[test]
fn a_joined_x_needs_its_joined() {
    refused(&[(
        MINIMAL_RUNE.replace("baseline: {x: 0}", "baseline: {x: 0, joined_x: 1}"),
        "stances.sole.surface.entries.baseline.joined_x",
        "joined_x: is the anchor's column in the drawing joined: names, and this row has no joined:, so nothing reads it: add the joined: or delete this",
    )]);
}

#[test]
fn a_minus_takes_out_letters_the_union_has_and_leaves_some() {
    let group = |parts: &str| with_policy(&format!("  groups:\n    vetoes: {{{parts}}}\n"));
    let store = |parts: &str| {
        let day = MINIMAL_RUNE
            .replace("qsIt", "qsDay")
            .replace("0xE670", "0xE653");
        Store::new(
            &[("qsIt", &group(parts)), ("qsDay", &day)],
            MINIMAL_REGISTRY,
        )
    };
    let spec = store("union: [{class: can-enter-at-baseline}], minus: [{family: qsDay}]").spec();
    let members = &spec.runes.get("qsIt").unwrap().policy.groups.get("vetoes");
    assert_eq!(
        members.unwrap().iter().collect::<Vec<_>>(),
        ["qsIt"],
        "the class less ·Day"
    );
    for (parts, path, message) in [
        (
            "union: [{family: qsIt}], minus: [{family: qsDay}]",
            "policy.groups.vetoes.minus[0].family",
            "qsDay is not in this group's union:, so taking it out changes nothing: delete it here",
        ),
        (
            "union: [{family: qsMay}], minus: [{class: can-enter-at-baseline}]",
            "policy.groups.vetoes.minus[0].class",
            "no letter in can-enter-at-baseline is in this group's union:, so taking the class out changes nothing: delete it here",
        ),
        (
            "union: [{family: qsIt}], minus: [{class: can-enter-at-baseline}]",
            "policy.groups.vetoes.minus",
            "this minus: takes every letter out of vetoes, so a condition that names the group matches nothing",
        ),
        (
            "minus: [{family: qsDay}]",
            "policy.groups.vetoes.union",
            "missing required key 'union'",
        ),
    ] {
        let issues = store(parts).issues();
        assert_eq!(issues.len(), 1, "{parts}: {issues:#?}");
        assert_eq!(
            (issues[0].path.as_str(), issues[0].message.as_str()),
            (path, message)
        );
    }
    // ·May has no rune in the store, so whether a class holds it is unknown.
    store("union: [{class: can-enter-at-baseline}], minus: [{family: qsMay}]").spec();
}

#[test]
fn every_row_of_a_drawing_is_one_width() {
    let bowl = MINIMAL_RUNE.replace("    - \"#\"\n", "    - \"# \"\n");
    let ragged = bowl.replacen("    - \"# \"\n", "    - \"#\"\n", 1);
    let six = |first: &str| format!("[{first}, \"# \", \"# \", \"# \", \"# \", \"# \"]");
    let message = "row '#' is 1 wide, where most rows of this drawing are 2 wide: every row takes the drawing's whole width, blanks included";
    refused(&[
        (ragged, "stances.sole.bitmap[0]", message),
        (
            format!("{bowl}mono:\n  bitmap: {}\n", six("\"#\"")),
            "mono.bitmap[0]",
            message,
        ),
        (
            bowl.replace(
                "    surface:",
                &format!(
                    "    bitmaps:\n      short: {{bitmap: {}}}\n    surface:",
                    six("\"#\"")
                ),
            ),
            "stances.sole.bitmaps.short.bitmap[0]",
            message,
        ),
        (
            format!(
                "{bowl}cosmetic:\n- {{feature: ss06, stance: sole, bitmap: {}}}\n",
                six("\"#\"")
            ),
            "cosmetic[0].bitmap[0]",
            message,
        ),
    ]);
}
