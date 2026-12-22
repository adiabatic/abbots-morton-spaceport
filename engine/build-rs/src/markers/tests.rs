use super::*;

#[test]
fn marker_names_and_states_follow_the_model() {
    assert_eq!(marker_glyph_name("qsTea", &[]), "qsTea");
    assert_eq!(
        marker_glyph_name("qsTea", &["ss03", "ss02"]),
        "qsTea.ss02_ss03"
    );
    let features = vec!["ss03".to_owned(), "ss05".to_owned()];
    assert_eq!(
        marker_states("qsTea", &features),
        [
            ("qsTea.ss03".to_owned(), vec!["ss03".to_owned()]),
            ("qsTea.ss05".to_owned(), vec!["ss05".to_owned()]),
            (
                "qsTea.ss03_ss05".to_owned(),
                vec!["ss03".to_owned(), "ss05".to_owned()]
            ),
        ]
    );
    assert!(marker_states("qsTea", &[]).is_empty());
    assert_eq!(locked("qsTea.ss03"), "qsTea.ss03.noentry");
}

/// Over the pipeline's mini fixture, ·Tea's sets compose in name order: a set's lookup takes the bare rune and every state over the sets before it to that state plus the set.
#[test]
fn the_marker_lookups_compose_the_sets_in_order() {
    let text = std::fs::read_to_string(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/mini-spec.json"
    ))
    .expect("readable");
    let index =
        ams_kernel::index::SpecIndex::new(ams_kernel::parse::parse_spec(&text).expect("parses"));
    let markers = Markers::new(View::new(&index));
    assert_eq!(markers.of("qsTea"), ["ss02", "ss03", "ss05"]);
    assert_eq!(markers.of("qsIt"), ["ss04"]);
    assert!(markers.of("qsMay").is_empty());
    let lookups = markers.lookups();
    let ss05 = &lookups
        .lines
        .iter()
        .find(|(set, _)| set == "ss05")
        .expect("ss05")
        .1;
    assert_eq!(
        ss05,
        &[
            "    sub qsTea by qsTea.ss05;",
            "    sub qsTea.ss02 by qsTea.ss02_ss05;",
            "    sub qsTea.ss03 by qsTea.ss03_ss05;",
            "    sub qsTea.ss02_ss03 by qsTea.ss02_ss03_ss05;",
        ]
    );
    assert_eq!(
        markers.renames(&["ss03", "ss04"]),
        [
            ("qsTea".to_owned(), "qsTea.ss03".to_owned()),
            ("qsTea.noentry".to_owned(), "qsTea.ss03.noentry".to_owned()),
            ("qsIt".to_owned(), "qsIt.ss04".to_owned()),
            ("qsIt.noentry".to_owned(), "qsIt.ss04.noentry".to_owned()),
        ]
    );
    let every_set = markers.every_set_renames();
    assert_eq!(every_set.len(), 2 * (7 + 1));
    for (label, glyph) in [
        ("qsTea@ss03", "qsTea.ss03"),
        ("qsTea@ss02_ss05", "qsTea.ss02_ss05"),
        (
            "qsTea@ss02_ss03_ss05.noentry",
            "qsTea.ss02_ss03_ss05.noentry",
        ),
        ("qsIt@ss04", "qsIt.ss04"),
    ] {
        assert!(
            every_set.contains(&(label.to_owned(), glyph.to_owned())),
            "{label}"
        );
    }
}
