use std::path::PathBuf;

use super::*;

const LINE: &str = r#"{"config":"default","inputs":"stamp","identity_guard_rules":0,"cited_provenance":["c"],"cells":[["qsIt","sole",null,"baseline",[]],["qsIt","sole",null,"baseline",[]],["qsTea","full","baseline",null,["locked"]]],"deep_classes":[],"rules":[["qsIt",null,["a","b"],null,null,null,"out",["p","q"],false]],"certificates":[[]],"zwnj_before":["b","a","a"],"edge_after":[]}"#;
const JOINS: &str = "# join table, config default\nleft\tright\tjunction\textension\nqsIt.sole\tqsTea.full\tbreak\t0\n";

fn scratch(name: &str) -> PathBuf {
    let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target/test-scratch/tables")
        .join(name);
    let _ = std::fs::remove_dir_all(&directory);
    std::fs::create_dir_all(&directory).expect("makeable");
    directory
}

/// Writes a head file holding `line`, its windows head stamped `stamp`, and the join table, and returns their paths.
fn written(name: &str, line: &str, stamp: &str) -> TablePaths {
    let directory = scratch(name);
    let packed = gzip::pack(format!("{WINDOWS_MARKER}{line}\n").as_bytes());
    let head_file = directory.join("windows-default.head.json.gz");
    std::fs::write(&head_file, &packed).expect("writable");
    let digest: String = sha2::Sha256::digest(&packed)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let head = serde_json::json!({
        "format": HEAD_FORMAT,
        "output": "windows-default.tsv.gz",
        "generation": 2,
        "content": 0,
        "stamps": {"inputs": stamp, "head_file": {"name": "windows-default.head.json.gz", "size": packed.len(), "sha256": digest}},
        "base": {"name": "windows-default.tsv.gz.2.base", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0},
        "segments": [{"name": "windows-default.tsv.gz.2.1.delta", "size": 0, "sha256": "", "rows": 0, "rows_bytes": 0}],
        "merge": "key",
    });
    let head_path = directory.join("windows-default.tsv.gz.head");
    std::fs::write(&head_path, head.to_string()).expect("writable");
    let joins = directory.join("joins-default.tsv");
    std::fs::write(&joins, JOINS).expect("writable");
    let text = |path: &Path| path.to_str().expect("Unicode").to_owned();
    TablePaths {
        config: "default".to_owned(),
        head: text(&head_path),
        head_file: text(&head_file),
        joins: text(&joins),
    }
}

/// The cells come once each in the head's order, the beside lists sorted with no repeat and absent where the head lacks them, the cited provenance with every rule's, and the join rows.
#[test]
fn a_head_reads_as_the_glyph_chain_keeps_it() {
    let (table, joins, shipping) =
        read_table(&written("whole", LINE, "stamp"), "stamp", None).expect("reads");
    assert!(shipping.is_none());
    assert_eq!(table.cells.len(), 2);
    assert_eq!(table.cells[1].adjustments, ["locked"]);
    assert_eq!(table.beside[0], Some(vec!["a".to_owned(), "b".to_owned()]));
    assert_eq!(table.beside[1], None);
    assert_eq!(table.beside[3], Some(Vec::new()));
    let mut cited: Vec<&String> = table.cited.iter().collect();
    cited.sort();
    assert_eq!(cited, ["c", "p", "q"]);
    assert_eq!(table.rules, 1);
    assert_eq!(joins.rows.len(), 1);
}

/// A head line the writers never write, a stamp other than the build's, and a head file other than the one the head records are refused by name.
#[test]
fn a_table_the_build_never_left_is_refused() {
    let refusal = |name: &str, line: &str, stamp: &str| {
        read_table(&written(name, line, stamp), "stamp", None).expect_err("refused")
    };
    assert!(
        refusal("stamp", LINE, "other")
            .contains("the head is stamped \"other\" where the build is stamped \"stamp\"")
    );
    assert!(
        refusal("config", &LINE.replace("\"default\"", "\"ss03\""), "stamp")
            .contains("is ss03's, not default's")
    );
    assert!(
        refusal(
            "twice",
            &LINE.replace(
                "\"edge_after\":[]",
                "\"edge_after\":[],\"config\":\"default\""
            ),
            "stamp"
        )
        .contains("holds \"config\" twice")
    );
    assert!(
        refusal(
            "missing",
            &LINE.replace("\"deep_classes\":[],", ""),
            "stamp"
        )
        .contains("has no \"deep_classes\"")
    );
    assert!(refusal("rule", &LINE.replace(",false]]", "]]"), "stamp").contains("does not read"));
    assert!(
        refusal(
            "inputs",
            &LINE.replace("\"inputs\":\"stamp\"", "\"inputs\":\"other\""),
            "stamp"
        )
        .contains("is stamped \"other\" where its head records \"stamp\"")
    );
    let paths = written("digest", LINE, "stamp");
    std::fs::write(&paths.head_file, gzip::pack(b"other\n")).expect("writable");
    assert!(
        read_table(&paths, "stamp", None)
            .expect_err("refused")
            .ends_with(
                "is not the head file its head records: the build that wrote it never committed"
            )
    );
}

/// The gates' reading keeps the certificates and the imports, each empty where the line lacks it, and refuses an import of another length, a certificate that is no list of strings and either key held twice; the join table is not read.
#[test]
fn a_head_read_for_the_gates_keeps_its_certificates_and_its_imports() {
    let imported = r#"["a","b","c","d","e","f","g","default"]"#;
    let line = LINE.replace(
        "\"certificates\":[[]]",
        &format!("\"certificates\":[[\"qsIt\",\"space\"]],\"imports\":[{imported}]"),
    );
    let paths = written("gates", &line, "stamp");
    std::fs::remove_file(&paths.joins).expect("there");
    let table = read_gate_table(&paths, "stamp").expect("reads");
    assert_eq!(table.rules, 1);
    assert_eq!(table.certificates, [["qsIt", "space"]]);
    assert_eq!(
        table.imports,
        [["a", "b", "c", "d", "e", "f", "g", "default"]]
    );
    let plain = LINE.replace("\"certificates\":[[]],", "");
    let table = read_gate_table(&written("gates-bare", &plain, "stamp"), "stamp").expect("reads");
    assert_eq!(
        (table.rules, table.certificates.len(), table.imports.len()),
        (1, 0, 0)
    );
    for (name, from, to, said) in [
        (
            "seven",
            imported,
            r#"["a","b","c","d","e","f","g"]"#,
            "does not read",
        ),
        (
            "nine",
            imported,
            r#"["a","b","c","d","e","f","g","h","i"]"#,
            "does not read",
        ),
        ("number", r#"["qsIt","space"]"#, "[1]", "does not read"),
        (
            "certificates-twice",
            "\"imports\"",
            "\"certificates\":[],\"imports\"",
            "holds \"certificates\" twice",
        ),
        (
            "imports-twice",
            "\"imports\"",
            "\"imports\":[],\"imports\"",
            "holds \"imports\" twice",
        ),
    ] {
        let paths = written(&format!("gates-{name}"), &line.replace(from, to), "stamp");
        let refused = read_gate_table(&paths, "stamp").expect_err(name);
        assert!(refused.contains(said), "{refused}");
    }
}

/// The gates' reading hashes the rules as the settlement table that holds them, a joint rule and a repeated or empty provenance pointer included, and refuses a rule no row of one could hold.
#[test]
fn a_head_read_for_the_gates_names_the_settlement_table_it_goes_with() {
    let sha256 = |text: &str| -> String {
        let digest = sha2::Sha256::digest(text.as_bytes());
        digest.iter().map(|byte| format!("{byte:02x}")).collect()
    };
    let rule = r#"["qsIt",null,["a","b"],null,null,null,"out",["p","q"],false]"#;
    let two = LINE.replace(
        rule,
        &format!(r#"{rule},["b",["a"],null,null,null,["a","b","out"],"b",["q","","q","p"],true]"#),
    );
    let table = read_gate_table(&written("gates-rows", &two, "stamp"), "stamp").expect("reads");
    assert_eq!(table.rules, 2);
    assert_eq!(
        table.settlement,
        sha256(
            "# settlement table, config default\ninput\tbacktrack\tlookahead1\tlookahead2\tlookahead3\tlookahead4\toutcome\tjoint\tprovenance\nqsIt\t-\ta b\t-\t-\t-\tout\t-\tp; q\nb\ta\t-\t-\t-\ta b out\tb\tjoint\tq; p\n"
        )
    );
    for (name, slot, said) in [
        ("spaced", r#"["a b"]"#, "names the label \"a b\""),
        ("empty", "[]", "whose slot is an empty list"),
    ] {
        let line = LINE.replace(r#"["a","b"],null"#, &format!("{slot},null"));
        let paths = written(&format!("gates-{name}"), &line, "stamp");
        let refused = read_gate_table(&paths, "stamp").expect_err(name);
        assert!(refused.contains(said), "{refused}");
    }
}

/// With a label pool, each rule is kept whole with its labels interned once across tables, the fold order, the buckets and the deep classes beside them, each empty where the head lacks it; the glyph chain's own reading is the same.
#[test]
fn a_head_read_for_the_emission_keeps_every_rule_whole() {
    let line = LINE.replace(
            "\"deep_classes\":[]",
            "\"deep_classes\":[[\"#C1\",[\"a\",\"b\"]]],\"fold_order\":[\"default\",\"ss03\"],\"buckets\":[2]",
        );
    let mut labels = Labels::default();
    let (table, _joins, shipping) =
        read_table(&written("kept", &line, "stamp"), "stamp", Some(&mut labels)).expect("reads");
    let shipping = shipping.expect("kept");
    assert_eq!(table.rules, 1);
    let mut cited: Vec<&String> = table.cited.iter().collect();
    cited.sort();
    assert_eq!(cited, ["c", "p", "q"]);
    let rule = &shipping.rules[0];
    assert_eq!(labels.name(rule.input), "qsIt");
    assert_eq!(rule.slots[0], None);
    let look1: Vec<&str> = rule.slots[1]
        .as_deref()
        .expect("a slot")
        .iter()
        .map(|id| labels.name(*id))
        .collect();
    assert_eq!(look1, ["a", "b"]);
    assert_eq!((labels.name(rule.outcome), rule.joint), ("out", false));
    assert_eq!(rule.provenance.len(), 2);
    assert_eq!(shipping.fold_order, ["default", "ss03"]);
    assert_eq!(shipping.buckets, [2]);
    let (_, _, context) =
        read_context_table(&written("context", &line, "stamp"), "stamp").expect("reads");
    assert_eq!(context.deep_classes, shipping.deep_classes);
    assert!(context.rules.is_empty() && context.buckets.is_empty());
    assert_eq!(
        shipping.deep_classes,
        [("#C1".to_owned(), vec!["a".to_owned(), "b".to_owned()])]
    );
    let (_, _, bare) =
        read_table(&written("bare", LINE, "stamp"), "stamp", Some(&mut labels)).expect("reads");
    let bare = bare.expect("kept");
    assert!(bare.fold_order.is_empty() && bare.buckets.is_empty());
    assert_eq!(bare.rules[0].input, rule.input);
}

/// A slot that is an empty list and a glyph label the feature text could not carry are refused by name.
#[test]
fn a_rule_the_kernel_never_writes_is_refused_for_the_emission() {
    let mut labels = Labels::default();
    let mut refusal = |name: &str, line: &str| {
        read_table(&written(name, line, "stamp"), "stamp", Some(&mut labels)).expect_err("refused")
    };
    assert!(
        refusal("empty", &LINE.replace("[\"a\",\"b\"],null", "[],null"))
            .contains("holds a rule whose slot is an empty list")
    );
    assert!(
        refusal("spaced", &LINE.replace("\"out\"", "\"o t\""))
            .contains("names the label \"o t\", which is not printable ASCII")
    );
    // A glyph label that a rule's provenance spelled first is checked all the same.
    let first_as_provenance = LINE.replace(
            "[\"qsIt\",null,[\"a\",\"b\"],null,null,null,\"out\",[\"p\",\"q\"],false]",
            "[\"qsIt\",null,[\"a\"],null,null,null,\"out\",[\"\u{b7}x\"],false],[\"qsIt\",null,[\"\u{b7}x\"],null,null,null,\"out\",[],false]",
        );
    assert!(
        refusal("provenance-first", &first_as_provenance)
            .contains("names the label \"\u{b7}x\", which is not printable ASCII")
    );
}
