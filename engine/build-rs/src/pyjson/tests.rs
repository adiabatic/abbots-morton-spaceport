use super::*;

#[test]
fn strings_escape_as_python_writes_them() {
    assert_eq!(string("plain"), "\"plain\"");
    assert_eq!(
        string("q\"b\\n\nr\rt\tb\u{8}f\u{c}"),
        "\"q\\\"b\\\\n\\nr\\rt\\tb\\bf\\f\""
    );
    assert_eq!(string("\u{1}\u{7f}"), "\"\\u0001\\u007f\"");
    assert_eq!(string("\u{b7}Zoo"), "\"\\u00b7Zoo\"");
    assert_eq!(string("\u{1F600}"), "\"\\ud83d\\ude00\"");
    assert_eq!(string("a/b"), "\"a/b\"");
}

#[test]
fn a_document_indents_as_json_dumps_does() {
    let document = Json::Object(vec![
        ("format".to_owned(), Json::str("f")),
        ("empty".to_owned(), Json::List(Vec::new())),
        ("none".to_owned(), Json::Object(Vec::new())),
        (
            "values".to_owned(),
            Json::List(vec![Json::List(vec![
                Json::str("a"),
                Json::Int(-2),
                Json::Bool(true),
                Json::Null,
            ])]),
        ),
    ]);
    assert_eq!(
        indented(&document, 1),
        "{\n \"format\": \"f\",\n \"empty\": [],\n \"none\": {},\n \"values\": [\n  [\n   \"a\",\n   -2,\n   true,\n   null\n  ]\n ]\n}"
    );
    assert_eq!(
        compact(&document),
        "{\"format\":\"f\",\"empty\":[],\"none\":{},\"values\":[[\"a\",-2,true,null]]}"
    );
    assert_eq!(indented(&Json::Int(3), 2), "3");
}

#[test]
fn reprs_are_python_s() {
    assert_eq!(repr_optional(None), "None");
    assert_eq!(repr_optional(Some("x-height")), "'x-height'");
    assert_eq!(repr_tuple(&[]), "()");
    assert_eq!(repr_tuple(&["locked".to_owned()]), "('locked',)");
    assert_eq!(
        repr_tuple(&["en-ext-1".to_owned(), "locked".to_owned()]),
        "('en-ext-1', 'locked')"
    );
    assert_eq!(repr_pairs(&[]), "[]");
    assert_eq!(repr_pairs(&[(3, 5), (-1, 0)]), "[(3, 5), (-1, 0)]");
}

#[test]
fn texts_repr_as_python_writes_them() {
    assert_eq!(repr_text("qsTea"), "'qsTea'");
    assert_eq!(
        repr_text("    ignore sub qsTea' qsIt;"),
        "\"    ignore sub qsTea' qsIt;\""
    );
    assert_eq!(repr_text("both ' and \""), "'both \\' and \"'");
    assert_eq!(repr_text("a\\b\tc\u{1}"), "'a\\\\b\\tc\\x01'");
    // The edges of the range: DEL and the C1 controls, the no-break space and the soft hyphen are escaped, the rest of Latin-1 written as itself, and a text past U+00FF not quoted.
    assert_eq!(repr_text("~\u{7f}\u{80}\u{9f}"), "'~\\x7f\\x80\\x9f'");
    assert_eq!(
        repr_text("\u{a0}\u{a1}\u{ac}\u{ad}\u{ae}"),
        "'\\xa0\u{a1}\u{ac}\\xad\u{ae}'"
    );
    assert_eq!(
        repr_text("ignore sub \u{b7}Tea \"q\" x'"),
        "'ignore sub \u{b7}Tea \"q\" x\\''"
    );
    assert_eq!(repr_text("\u{ff}"), "'\u{ff}'");
    assert_eq!(repr_text("\u{100}"), UNQUOTED);
    assert_eq!(repr_list(&["a", "\u{2014}"]), format!("['a', {UNQUOTED}]"));
    assert_eq!(repr_list::<&str>(&[]), "[]");
    assert_eq!(repr_list(&["ss03", "ss05"]), "['ss03', 'ss05']");
    assert_eq!(repr_texts(&["qsTea"]), "('qsTea',)");
    assert_eq!(repr_texts(&["qsTea", "qsOy"]), "('qsTea', 'qsOy')");
}

#[test]
fn a_name_repr_would_escape_is_refused() {
    assert_eq!(checked_name("qsTea", "a rune"), Ok("qsTea"));
    assert!(checked_name("it's", "a rune").is_err());
    assert!(checked_name("back\\slash", "a rune").is_err());
    assert!(checked_name("\u{b7}Tea", "a rune").is_err());
    assert!(checked_name("tab\there", "a rune").is_err());
}
