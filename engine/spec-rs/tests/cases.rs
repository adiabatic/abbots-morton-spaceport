//! The loader's rules pinned case by case: each directory under `tests/cases/` holds a small rune store (`runes/`, `script.yaml`, and a `punctuation.yaml` and a `ligature-omissions.yaml` where the case reads them), `case.json` (the test that wrote the store, and whether the store is held to its ledger) and `expected.json` (the warnings, then either the error with each issue's file, path, line and message, or all three of the dump, kern payload and extras the load writes; a case without one of them fails). A case is named for the test that wrote its store (`case.json` names it), for a raise site of the loader (the `crafted_site_NNNN_…` cases, numbered by the site's line in `engine/pipeline/spec_load.py` at 6d86f180), or for characters a message quotes with an escape (the `crafted_quoting_…` cases); every expected text is the loader's answer for that store, with `{case}` standing for the case's directory. File labels are relative to the case's directory.
//!
//! A change that is meant to change an answer rewrites the expected texts from the crate's own answers: run `AMS_SPEC_BLESS=1 cargo test --manifest-path engine/spec-rs/Cargo.toml --test cases`, which writes every case's `expected.json` in the form it is checked in (`json.dumps(…, indent=1, ensure_ascii=False)`, then a newline) and passes, then read the diff of `tests/cases/` and keep only what the change means to move.

use std::path::PathBuf;

use std::fmt::Write as _;

use ams_spec::dump;
use ams_spec::load::{Inputs, SpecLoadError, load_spec};
use serde_json::{Map, Value as J};

/// The environment variable that makes every case write its answer as its `expected.json` instead of checking it.
const BLESS_ENV: &str = "AMS_SPEC_BLESS";

/// The crate's answer for one store, in the shape `expected.json` holds it.
fn answer(dir: &std::path::Path, case: &J) -> J {
    let dir_text = dir.display().to_string();
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let path = |file: &str| format!("{dir_text}/{file}");
    let loaded = load_spec(&Inputs {
        runes_dir: path("runes"),
        registry: path("script.yaml"),
        schema_dir: manifest.join("../schema").display().to_string(),
        glyphs: path("punctuation.yaml"),
        omissions: case["omissions"]
            .as_bool()
            .unwrap_or(false)
            .then(|| path("ligature-omissions.yaml")),
        whole: false,
        root: Some(dir_text.clone()),
    });
    let mut document = Map::new();
    document.insert(
        "warnings".to_string(),
        J::Array(loaded.warnings.into_iter().map(J::String).collect()),
    );
    let documents = loaded.result.and_then(|spec| {
        let spec_text = dump::spec_bytes(&spec).map_err(SpecLoadError::Py)?;
        let kern_text = dump::kern_payload_json(&spec).map_err(SpecLoadError::Py)?;
        Ok([spec_text, kern_text, dump::extras_json(&spec)])
    });
    match documents {
        Ok(texts) => {
            for (key, text) in ["spec", "kern", "extras"].into_iter().zip(texts) {
                document.insert(key.to_string(), J::String(text.trim_end().to_string()));
            }
        }
        Err(error) => {
            let issues = match &error {
                SpecLoadError::Spec(issues) => J::Array(
                    issues
                        .iter()
                        .map(|issue| {
                            let mut entry = Map::new();
                            entry.insert("file".to_string(), J::String(issue.file.clone()));
                            entry.insert("path".to_string(), J::String(issue.path.clone()));
                            entry.insert("line".to_string(), issue.line.map_or(J::Null, J::from));
                            entry.insert("message".to_string(), J::String(issue.message.clone()));
                            J::Object(entry)
                        })
                        .collect(),
                ),
                SpecLoadError::Py(_) => J::Null,
            };
            let mut refusal = Map::new();
            refusal.insert("kind".to_string(), J::String(error.kind().to_string()));
            refusal.insert("message".to_string(), J::String(error.to_string()));
            refusal.insert("issues".to_string(), issues);
            document.insert("error".to_string(), J::Object(refusal));
        }
    }
    J::Object(document)
}

/// Every string of `value` with `from` replaced by `to`, as `{case}` stands for the case's directory.
fn replaced(value: &J, from: &str, to: &str) -> J {
    match value {
        J::String(text) => J::String(text.replace(from, to)),
        J::Array(items) => J::Array(items.iter().map(|item| replaced(item, from, to)).collect()),
        J::Object(map) => J::Object(
            map.iter()
                .map(|(key, item)| (key.clone(), replaced(item, from, to)))
                .collect(),
        ),
        other => other.clone(),
    }
}

/// `text` as a JSON string the way Python's `json.dumps(…, ensure_ascii=False)` writes one: the quote, the backslash and the control characters below U+0020 escaped, every other character as it is.
fn write_str(out: &mut String, text: &str) {
    out.push('"');
    for ch in text.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\u{0}'..='\u{1f}' => {
                let _ = write!(out, "\\u{:04x}", ch as u32);
            }
            _ => out.push(ch),
        }
    }
    out.push('"');
}

/// `value` as Python's `json.dumps(value, indent=1, ensure_ascii=False)` writes it.
fn pretty(out: &mut String, value: &J, depth: usize) {
    let indent = |out: &mut String, depth: usize| out.push_str(&" ".repeat(depth));
    match value {
        J::Null => out.push_str("null"),
        J::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        J::Number(number) => out.push_str(&number.to_string()),
        J::String(text) => write_str(out, text),
        J::Array(items) if items.is_empty() => out.push_str("[]"),
        J::Object(map) if map.is_empty() => out.push_str("{}"),
        J::Array(items) => {
            out.push_str("[\n");
            for (position, item) in items.iter().enumerate() {
                indent(out, depth + 1);
                pretty(out, item, depth + 1);
                out.push_str(if position + 1 < items.len() {
                    ",\n"
                } else {
                    "\n"
                });
            }
            indent(out, depth);
            out.push(']');
        }
        J::Object(map) => {
            out.push_str("{\n");
            for (position, (key, item)) in map.iter().enumerate() {
                indent(out, depth + 1);
                write_str(out, key);
                out.push_str(": ");
                pretty(out, item, depth + 1);
                out.push_str(if position + 1 < map.len() {
                    ",\n"
                } else {
                    "\n"
                });
            }
            indent(out, depth);
            out.push('}');
        }
    }
}

fn check(name: &str) {
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let dir = manifest.join("tests/cases").join(name);
    let dir_text = dir.display().to_string();
    let read = |file: &str| {
        std::fs::read_to_string(dir.join(file))
            .unwrap_or_else(|error| panic!("{name}/{file}: {error}"))
    };
    let case: J = serde_json::from_str(&read("case.json")).unwrap();
    let found = answer(&dir, &case);
    if std::env::var_os(BLESS_ENV).is_some() {
        let mut text = String::new();
        pretty(&mut text, &replaced(&found, &dir_text, "{case}"), 0);
        text.push('\n');
        std::fs::write(dir.join("expected.json"), text)
            .unwrap_or_else(|error| panic!("{name}/expected.json: {error}"));
        return;
    }
    let expected: J =
        serde_json::from_str(&read("expected.json").replace("{case}", &dir_text)).unwrap();
    assert_eq!(found["warnings"], expected["warnings"], "{name}: warnings");
    match (&expected["error"], &found["error"]) {
        (J::Null, J::Null) => {
            for key in ["spec", "kern", "extras"] {
                let wanted = expected[key]
                    .as_str()
                    .unwrap_or_else(|| panic!("{name}: expected.json holds no {key}"));
                assert_eq!(found[key].as_str(), Some(wanted), "{name}: {key}");
            }
        }
        (J::Null, error) => panic!("{name}: the store does not load:\n{}", error["message"]),
        (wanted, J::Null) => {
            panic!("{name}: the store loads, where it should be refused with {wanted}")
        }
        (wanted, error) => {
            assert_eq!(error["kind"], wanted["kind"], "{name}: kind");
            if wanted["issues"].is_array() {
                assert_eq!(error["issues"], wanted["issues"], "{name}: issues");
            } else {
                assert_eq!(error["message"], wanted["message"], "{name}: message");
            }
        }
    }
}

macro_rules! cases {
    ($($name:ident),* $(,)?) => {
        $(
            #[test]
            fn $name() {
                check(stringify!($name));
            }
        )*

        /// Every directory under `tests/cases/` is a case this file runs; a dotfile (`.DS_Store`) is not a case.
        #[test]
        fn every_case_directory_is_run() {
            let mut listed: Vec<&str> = vec![$(stringify!($name)),*];
            listed.sort();
            let mut found: Vec<String> = std::fs::read_dir(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/cases"))
                .unwrap()
                .map(|entry| entry.unwrap().file_name().into_string().unwrap())
                .filter(|name| !name.starts_with('.'))
                .collect();
            found.sort();
            assert_eq!(found, listed);
        }
    };
}

cases!(
    cosmetic_testtheloader_test_a_condition_cannot_name_a_cosmetic_set,
    cosmetic_testtheloader_test_a_cosmetic_record_loads_with_its_drawing_and_provenance,
    cosmetic_testtheloader_test_an_unlock_cannot_name_a_cosmetic_set,
    cosmetic_testtheloader_test_only_a_cosmetic_set_can_redraw,
    cosmetic_testtheloader_test_the_drawing_keeps_its_stance_size,
    cosmetic_testtheloader_test_the_drawing_keeps_its_stance_size_2,
    cosmetic_testtheloader_test_the_spec_dump_leaves_the_block_out,
    cosmetic_testtheloader_test_the_stance_must_exist,
    crafted_quoting_a_no_break_space_in_an_order,
    crafted_quoting_a_quikscript_letter_in_a_key,
    crafted_quoting_a_soft_hyphen_in_a_stance_id,
    crafted_quoting_a_zero_width_space_in_a_key,
    crafted_site_0646_a_resolve_reads_no_self,
    crafted_site_0936_an_unlock_s_right_chain_is_capped,
    crafted_site_0948_a_cosmetic_feature_is_registered,
    crafted_site_0960_a_stance_is_redrawn_once,
    crafted_site_0974_a_cosmetic_drawing_keeps_its_y_offset,
    crafted_site_1011_a_rune_is_in_the_registry,
    crafted_site_1021_a_sequence_matches_the_registry,
    crafted_site_1062_a_when_feature_is_registered,
    crafted_site_1076_a_joined_binding_names_a_sibling,
    crafted_site_1084_an_unjoined_binding_names_a_sibling,
    crafted_site_1096_a_vacuous_pairing_warns,
    crafted_site_1104_a_cell_binding_names_a_sibling,
    crafted_site_1112_a_cell_binding_names_declared_rows,
    crafted_site_1120_an_unlock_feature_is_registered,
    crafted_site_1132_an_unlock_pairing_names_declared_rows,
    crafted_site_1146_an_order_names_a_stance,
    crafted_site_1160_a_resolve_needs_its_why,
    crafted_site_1168_a_group_does_not_shadow_a_class,
    crafted_site_1176_a_group_atom_class_is_a_predicate_class,
    crafted_site_1225_a_record_s_stance_declares_its_row,
    crafted_site_1230_some_stance_declares_a_record_s_row,
    crafted_site_1244_a_bind_names_a_sibling,
    crafted_site_1251_a_pad_left_names_its_stance_among_several,
    crafted_site_1275_a_pad_left_stance_sets_no_anchor_keys,
    crafted_site_1564_a_listed_mark_s_glyph_file_exists,
    crafted_site_1572_the_glyph_file_holds_glyphs,
    crafted_site_1721_a_group_holds_a_mark,
    crafted_site_2136_outgoing_inheritance_is_not_cyclic,
    crafted_site_2150_outgoing_is_for_a_ligature_stance,
    crafted_site_2329_a_qualified_minus_atom_warns,
    crafted_site_2467_a_variation_sequence_names_a_font_once,
    crafted_site_2542_the_registry_is_a_mapping,
    crafted_site_2581_an_interaction_names_registered_features,
    crafted_site_2587_a_ligature_sequence_names_families,
    crafted_site_2639_a_resolve_names_a_loaded_rune,
    defects_testanchorconvention_test_unselectable_entry_row_is_checked_against_the_base_drawi,
    defects_testanchorconvention_test_unselectable_entry_row_is_checked_against_the_base_drawi_2,
    defects_testanchorconvention_test_x_off_convention_exempts_only_its_own_side,
    defects_testanchorconvention_test_x_off_convention_exempts_only_its_own_side_2,
    kern_glyphs_testthegroups_test_a_group_loads_with_its_marks_in_the_registry_s_order_and_it,
    kern_glyphs_testthegroups_test_a_group_s_record_no_member_meets_is_unmatched,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio_2,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio_3,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio_4,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio_5,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_glyphs_perio_6,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_both_n_kern_n_right,
    kern_glyphs_testthegroups_test_a_group_the_stage_cannot_use_is_refused_period_n_glyphs_per,
    kern_glyphs_testthegroups_test_a_mark_s_own_record_outranks_its_group_s_however_narrow,
    kern_glyphs_testthegroups_test_a_narrower_group_s_record_outranks_a_broader_group_s,
    kern_glyphs_testthegroups_test_every_mark_of_a_group_takes_its_records,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_2,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_3,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_4,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_5,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_6,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_7,
    kern_glyphs_testtheloader_test_a_glyph_file_the_stage_cannot_use_is_refused_glyphs_n_space_8,
    kern_glyphs_testtheloader_test_a_list_the_stage_cannot_use_is_refused_marks0_lists_period_,
    kern_glyphs_testtheloader_test_a_list_the_stage_cannot_use_is_refused_marks1_is_a_rune,
    kern_glyphs_testtheloader_test_a_list_the_stage_cannot_use_is_refused_marks2_is_no_glyph_o,
    kern_glyphs_testtheloader_test_a_list_the_stage_cannot_use_is_refused_marks3_needs_a_drawi,
    kern_glyphs_testtheloader_test_a_list_the_stage_cannot_use_is_refused_marks4_the_two_are_k,
    kern_glyphs_testtheloader_test_a_listed_mark_loads_with_its_drawing_and_the_advance_the_fo,
    kern_glyphs_testtheloader_test_a_mark_s_kern_list_loads_as_its_records,
    kern_glyphs_testtheloader_test_a_mark_s_record_names_another_mark_with_glyph,
    kern_glyphs_testtheloader_test_a_registry_that_lists_no_mark_never_opens_the_glyph_file,
    kern_glyphs_testtheloader_test_a_rune_s_glyph_follower_names_listed_marks_and_stands_alone,
    kern_glyphs_testtheloader_test_a_rune_s_glyph_follower_names_listed_marks_and_stands_alone_2,
    kern_glyphs_testtheloader_test_a_rune_s_glyph_follower_names_listed_marks_and_stands_alone_3,
    kern_glyphs_testtheloader_test_a_rune_s_record_names_a_mark_with_glyph,
    kern_testkerningstaysoutofthekernel_test_a_kern_block_leaves_the_spec_dump_byte_for_byte,
    kern_testkerningstaysoutofthekernel_test_the_stage_writes_kern_tsv_alone_under_its_directo,
    kern_testrecordsbuiltbyhand_test_deciders_sort_by_their_text,
    ligature_outgoing_test_a_declared_replacement_may_wait_for_a_letter,
    ligature_outgoing_test_a_kind_alone_names_no_replacement,
    ligature_outgoing_test_a_local_record_that_moves_an_inherited_join_only_after_a_letter_is_refused,
    ligature_outgoing_test_a_local_record_that_moves_an_inherited_join_only_after_a_letter_is_refused_2,
    ligature_outgoing_test_a_local_record_the_check_sees_or_that_moves_no_exit_loads,
    ligature_outgoing_test_a_non_ascii_index_in_a_replacement_is_refused_at_load,
    ligature_outgoing_test_a_record_added_above_a_named_one_moves_no_exception_or_replacement,
    ligature_outgoing_test_a_record_is_not_held_to_a_stance_that_lacks_its_entry,
    ligature_outgoing_test_a_record_is_not_held_to_a_stance_that_lacks_its_entry_2,
    ligature_outgoing_test_a_refusal_naming_neither_side_inherits_as_an_outgoing_veto,
    ligature_outgoing_test_a_refusal_naming_neither_side_inherits_as_an_outgoing_veto_2,
    ligature_outgoing_test_a_replacement_that_names_a_record_by_its_place_is_refused,
    ligature_outgoing_test_a_resolve_for_the_letter_before_the_ligature_loads,
    ligature_outgoing_test_a_resolve_for_the_letter_before_the_ligature_loads_2,
    ligature_outgoing_test_an_absent_trailing_component_requires_a_full_stance_exception,
    ligature_outgoing_test_an_absent_trailing_component_requires_a_full_stance_exception_2,
    ligature_outgoing_test_an_exception_that_names_a_record_by_its_place_is_refused,
    ligature_outgoing_test_bitmap_policy_requires_exception_and_local_binding,
    ligature_outgoing_test_bitmap_policy_requires_exception_and_local_binding_2,
    ligature_outgoing_test_bitmap_policy_requires_exception_and_local_binding_3,
    ligature_outgoing_test_every_ligature_stance_inherits_the_exit_yield_scoped_to_itself,
    ligature_outgoing_test_exception_cannot_name_a_policy_that_does_not_apply_to_the_outgoing_,
    ligature_outgoing_test_exit_policy_keeps_feature_and_adjustment_terms_contract,
    ligature_outgoing_test_exit_policy_keeps_feature_and_adjustment_terms_extend,
    ligature_outgoing_test_exit_policy_keeps_feature_and_adjustment_terms_refuse,
    ligature_outgoing_test_exit_yield_inherits_its_right_chain_and_mode,
    ligature_outgoing_test_explicit_policy_replacement_can_change_the_follower_condition,
    ligature_outgoing_test_full_stance_exception_keeps_local_policy_and_scope,
    ligature_outgoing_test_implicit_single_stance_inherits_scope_and_tracks_component_edits,
    ligature_outgoing_test_implicit_single_stance_inherits_scope_and_tracks_component_edits_2,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_extend_record7,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_prefer_record4,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_prefer_record5,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_prefer_record6,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_refuse_record0,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_refuse_record1,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_refuse_record2,
    ligature_outgoing_test_incoming_and_placement_policy_does_not_inherit_refuse_record3,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration0,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration1,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration2,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration3,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration4,
    ligature_outgoing_test_invalid_or_stale_outgoing_declaration_is_rejected_declaration5,
    ligature_outgoing_test_mapping_inherits_only_the_selected_stances_policy,
    ligature_outgoing_test_missing_exit_or_changed_scope_needs_a_named_exception_false,
    ligature_outgoing_test_missing_exit_or_changed_scope_needs_a_named_exception_false_2,
    ligature_outgoing_test_missing_exit_or_changed_scope_needs_a_named_exception_true,
    ligature_outgoing_test_missing_exit_or_changed_scope_needs_a_named_exception_true_2,
    ligature_outgoing_test_multiple_component_stances_require_an_explicit_mapping,
    ligature_outgoing_test_named_unlock_exception_drops_only_that_grant,
    ligature_outgoing_test_only_exit_unlocks_without_incoming_context_inherit,
    ligature_outgoing_test_outgoing_inheritance_preserves_ligature_geometry_and_incoming_state,
    ligature_outgoing_test_policy_replacement_must_name_an_existing_local_record_of_the_same_k,
    ligature_outgoing_test_policy_replacement_must_name_an_existing_local_record_of_the_same_k_2,
    ligature_outgoing_test_policy_replacement_requires_a_source_exception,
    ligature_outgoing_test_source_groups_keep_membership_despite_a_local_name_collision,
    ligature_outgoing_test_the_refusal_says_what_an_exception_drops,
    ligature_outgoing_test_trailing_dependencies_are_transitive,
    spec_load_test_a_changed_record_is_reported_under_its_new_line,
    spec_load_test_a_drawing_outside_the_height_classes_is_refused_12_3,
    spec_load_test_a_drawing_outside_the_height_classes_is_refused_5_0,
    spec_load_test_a_drawing_outside_the_height_classes_is_refused_6_3,
    spec_load_test_a_drawing_outside_the_height_classes_is_refused_7_0,
    spec_load_test_a_drawing_outside_the_height_classes_is_refused_9_2,
    spec_load_test_a_family_list_out_of_code_point_order_is_refused_family_qsday_qsit_qsday_po,
    spec_load_test_a_family_list_out_of_code_point_order_is_refused_family_qsit_except_family_,
    spec_load_test_a_family_list_out_of_code_point_order_is_refused_family_qsit_qsday_qsit_pol,
    spec_load_test_a_family_list_out_of_code_point_order_is_refused_family_qsit_then_family_qs,
    spec_load_test_a_family_list_out_of_code_point_order_is_refused_family_qsmay_qsday_policy_,
    spec_load_test_a_kern_record_may_name_a_padded_copy_a_pad_left_record_makes,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_bitmap_wide_right_family_qsit_b,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_right_class_never_defined_by_1_,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_right_family_qsit_bitmap_wide_b,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_right_family_qsit_except_stance,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_right_family_qsit_stance_half_b,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_right_family_qsmay_by_1_kern_0_,
    spec_load_test_a_kern_record_must_name_what_the_runes_hold_stance_loop_right_family_qsit_b,
    spec_load_test_a_ledger_entry_that_matches_no_omission_is_refused_rune_qsit_lead_qsday_lig,
    spec_load_test_a_ledger_entry_that_matches_no_omission_is_refused_rune_qsit_n_is_a_yaml_li,
    spec_load_test_a_ledger_entry_that_matches_no_omission_is_refused_rune_qsit_record_kind_co,
    spec_load_test_a_ligature_any_alternative_reaches_is_not_left_out_family_qsday_class_can_e,
    spec_load_test_a_ligature_any_alternative_reaches_is_not_left_out_family_qsday_family_qsda,
    spec_load_test_a_ligature_sequence_keeps_its_letters_order,
    spec_load_test_a_mono_drawing_outside_the_height_classes_is_refused,
    spec_load_test_a_record_that_repeats_another_but_for_one_family_list_is_refused_contract_e,
    spec_load_test_a_record_that_repeats_another_but_for_one_family_list_is_refused_extend_ent,
    spec_load_test_a_record_that_repeats_another_but_for_one_family_list_is_refused_extend_exi,
    spec_load_test_a_record_that_repeats_another_is_refused,
    spec_load_test_a_repeated_ledger_entry_is_refused,
    spec_load_test_a_right_facing_list_that_leaves_out_a_ligature_of_its_letter_is_refused,
    spec_load_test_a_right_facing_list_that_leaves_out_a_ligature_of_its_letter_is_refused_2,
    spec_load_test_a_right_facing_list_that_leaves_out_a_ligature_of_its_letter_is_refused_3,
    spec_load_test_a_sibling_drawing_keeps_its_stances_rows_and_y_offset,
    spec_load_test_a_word_position_record_with_a_why_loads_policy_contract_0_policy_n_contract,
    spec_load_test_a_word_position_record_with_a_why_loads_policy_prefer_0_policy_n_prefer_n_s,
    spec_load_test_a_word_position_record_with_a_why_loads_policy_refuse_0_policy_n_refuse_n_e,
    spec_load_test_a_word_position_record_with_a_why_loads_stances_sole_surface_unlocks_0_unlo,
    spec_load_test_a_word_position_record_without_the_users_why_is_refused_policy_contract_0_p,
    spec_load_test_a_word_position_record_without_the_users_why_is_refused_policy_prefer_0_pol,
    spec_load_test_a_word_position_record_without_the_users_why_is_refused_policy_refuse_0_pol,
    spec_load_test_a_word_position_record_without_the_users_why_is_refused_stances_sole_surfac,
    spec_load_test_absolute_prefer_requires_why,
    spec_load_test_ambiguous_extend_target,
    spec_load_test_an_except_that_drops_a_letter_but_not_its_ligature_is_refused,
    spec_load_test_an_except_that_drops_a_letter_but_not_its_ligature_is_refused_2,
    spec_load_test_an_extend_split_is_not_in_the_grammar,
    spec_load_test_closed_when_vocabulary,
    spec_load_test_codepoint_must_match_registry,
    spec_load_test_complex_yaml_keys_collect_source_locations_across_malformed_files,
    spec_load_test_complex_yaml_keys_collect_source_locations_across_malformed_files_2,
    spec_load_test_dangling_motion,
    spec_load_test_ductus_prose_survives_loading,
    spec_load_test_duplicate_groups_flagged_across_files,
    spec_load_test_each_height_class_loads_6_0,
    spec_load_test_each_height_class_loads_9_0,
    spec_load_test_each_height_class_loads_9_3,
    spec_load_test_entry_scopes_and_groups_keep_families_in_code_point_order,
    spec_load_test_errors_carry_lines_and_collect,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_2,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_3,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_4,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_5,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_6,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_7,
    spec_load_test_every_right_facing_selector_is_held_to_the_ledger_rune_qsit_ncodepoint_0xe6_8,
    spec_load_test_family_lists_in_code_point_order_load_family_qsday_qsday_qsit_qsmay_qsit,
    spec_load_test_family_lists_in_code_point_order_load_family_qsday_qsit_then_family_qsmay_q,
    spec_load_test_family_lists_in_code_point_order_load_family_qsmay_except_family_qsday_fami,
    spec_load_test_forbidden_stance_id,
    spec_load_test_group_qualifier_warning,
    spec_load_test_kern_is_the_last_key_of_a_rune_file,
    spec_load_test_kern_records_load_with_their_rune_and_provenance,
    spec_load_test_left_bitmap_refuses_a_stance_with_sibling_drawings,
    spec_load_test_left_bitmap_refuses_what_the_settled_left_cannot_carry_class_can_enter_at_b,
    spec_load_test_left_bitmap_refuses_what_the_settled_left_cannot_carry_family_qsit_bitmap_s,
    spec_load_test_left_bitmap_refuses_what_the_settled_left_cannot_carry_family_qsit_stance_l,
    spec_load_test_left_bitmap_refuses_what_the_settled_left_cannot_carry_family_qsmay_bitmap_,
    spec_load_test_left_bitmap_resolves_to_the_stance_whose_sole_drawing_it_is,
    spec_load_test_left_bitmap_resolves_to_the_stance_whose_sole_drawing_it_is_2,
    spec_load_test_lone_motion_must_be_sole,
    spec_load_test_lone_stance_must_be_sole,
    spec_load_test_non_string_yaml_keys_are_structured_errors_at_the_source_line_1,
    spec_load_test_non_string_yaml_keys_are_structured_errors_at_the_source_line_17,
    spec_load_test_non_string_yaml_keys_are_structured_errors_at_the_source_line_1_5,
    spec_load_test_non_string_yaml_keys_are_structured_errors_at_the_source_line_true,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_ductus_17,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_ductus_true,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_root_17,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_root_true,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_stances_17,
    spec_load_test_non_string_yaml_keys_do_not_reach_the_shallow_linter_stances_true,
    spec_load_test_only_a_ligature_that_can_join_into_that_place_counts_contract_n_exit_baseli,
    spec_load_test_only_a_ligature_that_can_join_into_that_place_counts_prefer_n_stance_sole_w,
    spec_load_test_only_a_ligature_that_can_join_into_that_place_counts_refuse_n_entry_baselin,
    spec_load_test_only_a_ligature_that_can_join_into_that_place_counts_refuse_n_entry_baselin_2,
    spec_load_test_only_the_checkouts_own_store_is_held_to_a_ledger_by_default,
    spec_load_test_pad_left_binds_a_padded_copy_of_the_stance_bitmap_on_its_exit,
    spec_load_test_pad_left_refuses_a_stance_it_cannot_shift_exactly_baseline_x_1_unjoined_saf,
    spec_load_test_pad_left_refuses_a_stance_it_cannot_shift_exactly_surface_n_bitmaps_n_wide_,
    spec_load_test_prefer_over_requires_a_cell_over_exit_baseline,
    spec_load_test_prefer_over_requires_a_cell_stance_sole_over,
    spec_load_test_prefer_over_requires_a_cell_stance_sole_over_exit_baseline,
    spec_load_test_realized_motion_without_stance,
    spec_load_test_records_that_differ_beyond_one_family_list_load_contract_exit_baseline_by_1,
    spec_load_test_records_that_differ_beyond_one_family_list_load_contract_exit_baseline_by_1_2,
    spec_load_test_records_that_differ_beyond_one_family_list_load_contract_exit_baseline_by_1_3,
    spec_load_test_records_that_differ_beyond_one_family_list_load_contract_exit_baseline_by_1_4,
    spec_load_test_records_that_differ_beyond_one_family_list_load_contract_exit_baseline_by_1_5,
    spec_load_test_records_that_differ_beyond_one_family_list_load_extend_exit_baseline_by_1_w,
    spec_load_test_records_that_differ_beyond_one_family_list_load_extend_exit_baseline_by_1_w_2,
    spec_load_test_refuse_right_then_rejected,
    spec_load_test_resolve_record_slice_validation,
    spec_load_test_resolve_record_slice_validation_2,
    spec_load_test_resolve_record_slice_validation_3,
    spec_load_test_resolve_tiebreak_form_still_rejected,
    spec_load_test_resolve_when_references_are_checked,
    spec_load_test_right_chain_cap_tracks_the_window_constant,
    spec_load_test_right_chain_cap_tracks_the_window_constant_2,
    spec_load_test_right_chain_four_hops_rejected,
    spec_load_test_right_chain_hops_carried_by_except_count_toward_the_cap,
    spec_load_test_right_chain_hops_carried_by_except_count_toward_the_cap_2,
    spec_load_test_right_chain_three_hops_accepted,
    spec_load_test_right_chain_two_hops_accepted,
    spec_load_test_run_splitting_boundaries_not_addressable_in_when,
    spec_load_test_run_splitting_boundaries_not_addressable_in_when_2,
    spec_load_test_rune_name_must_match_file_stem,
    spec_load_test_schema_errors_collect_registry_and_rune_locations,
    spec_load_test_schema_missing_required_key_names_the_child,
    spec_load_test_schema_property_name_error_names_the_child_and_its_line,
    spec_load_test_sole_motion_reserved_for_single_motion_ductus,
    spec_load_test_sole_stance_reserved_for_single_stance_rune,
    spec_load_test_trait_qualified_except_atom_rejected,
    spec_load_test_unknown_class,
    spec_load_test_unknown_family,
    spec_load_test_unlock_requires_exactly_one_grant,
    spec_load_test_yaml_value_tag_key_reports_a_closed_vocabulary_error,
    spec_load_testvariationsequences_test_a_selector_is_a_variation_selector_with_one_record,
    spec_load_testvariationsequences_test_a_selector_is_a_variation_selector_with_one_record_2,
    spec_load_testvariationsequences_test_a_sequence_names_a_stance_its_rune_declares,
    spec_load_testvariationsequences_test_a_sequence_starts_from_a_letter_with_a_code_point,
    spec_load_testvariationsequences_test_the_records_load_into_the_registry_and_stay_out_of_t,
    surface_test_cell_binding_watchdog_warns_on_dead_rows,
    surface_test_explicit_cells_row_settles_the_disagreement,
    surface_test_side_binding_disagreement_is_a_build_error,
);
