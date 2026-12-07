//! The spec the glyph chain's unit tests read: two letters drawn three pixels wide and six tall, with the registry's baseline at y=0 and x-height at y=5, as `glyph_data/script.yaml` places them.
//!
//! - ·May (`qsMay`, the default stance `loop`) draws a box, `###` over four rows of `# #` over `###`. It enters at the baseline (x=0) and at the x-height (x=0, redrawn as its `open` sibling with the anchor at x=1), and exits at the x-height (x=3, whose ink the base drawing carries: declined, the `cut` sibling draws it) and at the baseline (x=3, `unjoined: safe`). Its pairings refuse entering and exiting at one height, and `ss04` grants the x-height pair back. Its `flat` stance draws `## ` over four blank rows over `###`, enters at the baseline (x=0), and exits there (x=4) through a stub at column 3 that is inked when the exit joins; its `ss04` unlock adds an entry and an exit at the x-height, whose anchors the drawing's ink there places (x=0 and x=2).
//! - ·No (`qsNo`) has one stance, `bare`, which draws five blank rows over `###`: its `ss04` unlock adds an exit at the x-height, where its drawing has no ink, and its baseline entry, at x=1, is coverage-only (`selectable: false`).
//!
//! The registry registers `ss04`, a capability set, and `ss06` and `ss09`, two cosmetic sets. [`spec_dump_with`] gives ·May's loop extend records, and can move ·No's coverage-only entry to another height.
//!
//! The values the tests expect over it are the ones `surface.py`, `geometry.py` and `defects.py` give over the same dump (`kernel_io.spec_of`), whose `geometry.HEIGHT_Y` places the two heights where this registry does.

use ams_kernel::index::SpecIndex;
use ams_kernel::index::fixtures::{
    dump, index_of, map, names, policy, registry, row, rune, stance, surface,
};

/// A drawing in the dump's form.
fn bitmap(rows: &[&str]) -> String {
    format!(r#"{{"rows":{},"y_offset":0}}"#, names(rows))
}

/// An unlock in the dump's form.
fn unlock(feature: &str, entry: &str, exit: &str, pairing: &str) -> String {
    format!(
        r#"{{"feature":"{feature}","entry":{entry},"exit":{exit},"pairing":{pairing},"when":null,"why":null,"provenance":["unit-fixture.yaml","unlocks[0]"]}}"#
    )
}

/// The fixture's dump.
pub fn spec_dump() -> String {
    spec_dump_with("[]", "baseline")
}

/// The fixture's dump with `extend` as ·May's extend records and ·No's coverage-only entry at `coverage_height`.
pub fn spec_dump_with(extend: &str, coverage_height: &str) -> String {
    let loop_stance = stance(
        "loop",
        &[
            (
                "bitmap",
                &bitmap(&["###", "# #", "# #", "# #", "# #", "###"]),
            ),
            (
                "bitmaps",
                &map(&[
                    ("open", &bitmap(&[" ##", "# #", "# #", "# #", "# #", "###"])),
                    ("cut", &bitmap(&["## ", "# #", "# #", "# #", "# #", "###"])),
                ]),
            ),
            (
                "surface",
                &surface(&[
                    (
                        "entries",
                        &map(&[
                            ("baseline", &row("baseline", &[])),
                            (
                                "x-height",
                                &row("x-height", &[("joined", "\"open\""), ("joined_x", "1")]),
                            ),
                        ]),
                    ),
                    (
                        "exits",
                        &map(&[
                            (
                                "x-height",
                                &row("x-height", &[("x", "3"), ("unjoined", "\"cut\"")]),
                            ),
                            (
                                "baseline",
                                &row("baseline", &[("x", "3"), ("unjoined", "\"safe\"")]),
                            ),
                        ]),
                    ),
                    (
                        "pairings",
                        r#"{"never":[{"entry":"x-height","exit":"x-height"},{"entry":"baseline","exit":"baseline"}],"only":null}"#,
                    ),
                    (
                        "unlocks",
                        &format!(
                            "[{}]",
                            unlock(
                                "ss04",
                                "null",
                                "null",
                                r#"{"entry":"x-height","exit":"x-height"}"#
                            )
                        ),
                    ),
                ]),
            ),
        ],
    );
    let flat = stance(
        "flat",
        &[
            (
                "bitmap",
                &bitmap(&["## ", "   ", "   ", "   ", "   ", "###"]),
            ),
            (
                "surface",
                &surface(&[
                    ("entries", &map(&[("baseline", &row("baseline", &[]))])),
                    (
                        "unlocks",
                        &format!(
                            "[{}]",
                            unlock("ss04", "\"x-height\"", "\"x-height\"", "null")
                        ),
                    ),
                    (
                        "exits",
                        &map(&[(
                            "baseline",
                            &row(
                                "baseline",
                                &[("x", "4"), ("stub", r#"{"cols":[3],"inks_when":"joined"}"#)],
                            ),
                        )]),
                    ),
                ]),
            ),
        ],
    );
    let bare = stance(
        "bare",
        &[
            (
                "bitmap",
                &bitmap(&["   ", "   ", "   ", "   ", "   ", "###"]),
            ),
            (
                "surface",
                &surface(&[
                    (
                        "entries",
                        &map(&[(
                            coverage_height,
                            &row(coverage_height, &[("x", "1"), ("selectable", "false")]),
                        )]),
                    ),
                    (
                        "unlocks",
                        &format!("[{}]", unlock("ss04", "null", "\"x-height\"", "null")),
                    ),
                ]),
            ),
        ],
    );
    let runes = map(&[
        (
            "qsMay",
            &rune(
                "qsMay",
                &[
                    ("codepoint", "58981"),
                    ("stances", &map(&[("loop", &loop_stance), ("flat", &flat)])),
                    (
                        "policy",
                        &policy(&[("order", &names(&["loop", "flat"])), ("extend", extend)]),
                    ),
                ],
            ),
        ),
        (
            "qsNo",
            &rune(
                "qsNo",
                &[
                    ("codepoint", "58982"),
                    ("stances", &map(&[("bare", &bare)])),
                ],
            ),
        ),
    ]);
    let registry = registry(&[
        ("heights", &map(&[("baseline", "0"), ("x-height", "5")])),
        (
            "features",
            &map(&[
                (
                    "ss04",
                    r#"{"kind":"capability","description":"","overlay":null}"#,
                ),
                (
                    "ss06",
                    r#"{"kind":"taste","description":"","overlay":"cosmetic"}"#,
                ),
                (
                    "ss09",
                    r#"{"kind":"taste","description":"","overlay":"cosmetic"}"#,
                ),
            ]),
        ),
        (
            "families",
            &map(&[
                ("qsMay", r#"{"codepoint":58981,"sequence":null}"#),
                ("qsNo", r#"{"codepoint":58982,"sequence":null}"#),
            ]),
        ),
    ]);
    dump(&runes, &registry)
}

/// The fixture's index.
pub fn index() -> SpecIndex {
    index_of(&spec_dump())
}

/// ·May's loop's two extend records the band test reads: its x-height exit in `[2, 3]` and its x-height entry in `[3, 4]`.
pub const BANDS: &str = r#"[{"kind":"extend","when":{"left":null,"right":null,"self_entry":null,"self_exit":null,"word":null,"feature":null},"id":null,"stance":null,"entry":null,"exit":"x-height","cell":null,"over":null,"mode":null,"by":null,"ok":[2,3],"bind":null,"trim":null,"split":null,"against":null,"pick":null,"why":null,"provenance":["unit-fixture.yaml","policy.extend[0]"]},{"kind":"extend","when":{"left":null,"right":null,"self_entry":null,"self_exit":null,"word":null,"feature":null},"id":null,"stance":null,"entry":"x-height","exit":null,"cell":null,"over":null,"mode":null,"by":null,"ok":[3,4],"bind":null,"trim":null,"split":null,"against":null,"pick":null,"why":null,"provenance":["unit-fixture.yaml","policy.extend[1]"]}]"#;
