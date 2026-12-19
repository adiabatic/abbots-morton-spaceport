//! The Manual pages as the kern inventory reads them ([`crate::kern_inventory`]): their digest, which the inventory's stamp carries (`kern_inventory.manual_digest`), and their Quikscript words, which the witness search settles first (`kern_inventory.manual_words`).
//!
//! **The digest** is the SHA-256, in lowercase hexadecimal, of one line a page, joined by newlines with none after the last: the page's name, a tab, and the SHA-256 of its bytes, or `missing` for a page that does not exist.
//!
//! **The words** are every run of Quikscript letters (U+E650 to U+E67F) and ZWNJs in the pages, with any ZWNJ at either end dropped, whose letters the alphabet holds, without repeats and sorted by their code points. A run with a code point of that block the alphabet lacks is left out whole, not cut around it. Where the spec has kern glyphs, a run may also hold the code points the marks are typed with that are no letter and no ZWNJ, and must hold at least one letter, so the inventory holds the Manual's own meetings of a letter and a mark and of two marks.
//!
//! **The two readings** are Python's. With no mark, a page is read as it stands with its numeric references decoded, inside tags too, and everything else, tags and named references among it, is text; text of that kind is ASCII, which ends a run, so `&zwnj;` there splits the letters on either side of it into two words. With marks, each tag (`<`, then no `<` or `>`, then `>`: an element's tag, a comment, a doctype, but not the text between a `<script>` and its `</script>`) is first replaced by a NUL, so nothing inside one is any word's, and then every reference is decoded, named ones too, so `&zwnj;` is a ZWNJ inside the run and the letters on either side of it are one word.
//!
//! **References.** A numeric reference is `&#` and decimal digits, or `&#x` or `&#X` and hexadecimal digits, then `;`; a named one is `&`, a name of HTML 4.01's ([`super::html4_entities`], case-sensitive), then `;`. Where Python decodes a form these leave out (`html.unescape` reads every name of HTML5's, a few hundred of them without their `;`, and numeric references without theirs), a page is refused rather than read otherwise than Python reads it, with the page's name, the line the `&` is on and what to write instead. A reference is checked only where the reading decodes it:
//!
//! - With marks, outside the tags: an `&` followed by an ASCII letter that does not open a named reference (a name HTML 4.01 lacks, `&AMP;` and `&apos;` among them, or a name with no `;` after it, as in `&quot` or `AT&T`), and an `&#` that does not open a whole numeric reference, are refused, with `&amp;` named as the way to write a literal ampersand. An `&` followed by anything else is the character itself. Nothing inside a tag is read, so nothing there is checked.
//! - With no mark, only numeric references are read, wherever they are: one that is not whole is text, as Python keeps it, and named references, whole or not, are text too, which no word can hold; none of those is checked.
//! - On either reading, a whole numeric reference to a control character, a surrogate, a noncharacter (U+FDD0 to U+FDEF and the last two code points of every plane) or a value past U+10FFFF is refused: Python drops, replaces or keeps some of these and fails on the last.
//!
//! A page that is not UTF-8 is refused too.

use std::collections::{BTreeSet, HashSet};
use std::fmt::Write as _;

use sha2::Digest as _;

use super::html4_entities;

/// The ZWNJ's code point.
pub const ZWNJ: u32 = 0x200C;
/// The block of code points a Quikscript run is made of, besides ZWNJs and marks.
pub const QUIKSCRIPT_BLOCK: (u32, u32) = (0xE650, 0xE67F);
/// What a refusal names as the way to write an ampersand that opens no reference.
const LITERAL_AMPERSAND: &str = "write &amp; for a literal ampersand";

/// One Manual page: its name, which the digest carries, and its bytes, or `None` for a page that does not exist.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Page {
    pub name: String,
    pub bytes: Option<Vec<u8>>,
}

/// Reads each page at its path, a page that does not exist read as `None`; any other failure to read is an error naming the path.
pub fn read_pages(pages: &[(String, String)]) -> Result<Vec<Page>, String> {
    pages
        .iter()
        .map(|(name, path)| match std::fs::read(path) {
            Ok(bytes) => Ok(Page {
                name: name.clone(),
                bytes: Some(bytes),
            }),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(Page {
                name: name.clone(),
                bytes: None,
            }),
            Err(error) => Err(format!("{path}: {error}")),
        })
        .collect()
}

fn sha256_hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(64);
    for byte in sha2::Sha256::digest(bytes) {
        let _ = write!(out, "{byte:02x}");
    }
    out
}

/// The pages' digest, as the module docstring says.
pub fn digest(pages: &[Page]) -> String {
    let lines: Vec<String> = pages
        .iter()
        .map(|page| {
            let held = page
                .bytes
                .as_deref()
                .map_or_else(|| "missing".to_owned(), sha256_hex);
            format!("{}\t{held}", page.name)
        })
        .collect();
    sha256_hex(lines.join("\n").as_bytes())
}

/// Whether a code point is a noncharacter: U+FDD0 to U+FDEF, and the last two of every plane.
fn noncharacter(point: u32) -> bool {
    (0xFDD0..=0xFDEF).contains(&point) || point & 0xFFFE == 0xFFFE
}

/// What the `&` at `at` opens: a reference the reading decodes, to its character, with its length in characters, or `None` for an `&` that is the character itself; or the refusal of a reference the reading cannot read, as the module docstring says.
fn reference(text: &[char], at: usize, marked: bool) -> Result<Option<(char, usize)>, String> {
    let rest = &text[at + 1..];
    if rest.first() == Some(&'#') {
        let (hex, digits_from) = match rest.get(1) {
            Some('x' | 'X') => (true, 2),
            _ => (false, 1),
        };
        let digits = rest[digits_from..]
            .iter()
            .take_while(|character| {
                if hex {
                    character.is_ascii_hexdigit()
                } else {
                    character.is_ascii_digit()
                }
            })
            .count();
        let end = digits_from + digits;
        let opened: String = text[at..at + 1 + end].iter().collect();
        if digits == 0 || rest.get(end) != Some(&';') {
            if !marked {
                return Ok(None);
            }
            return Err(format!(
                "{opened} is not a whole numeric character reference (&# and decimal digits, or &#x and hexadecimal digits, then ;): finish it, or {LITERAL_AMPERSAND}"
            ));
        }
        let spelled: String = rest[digits_from..end].iter().collect();
        let character = u32::from_str_radix(&spelled, if hex { 16 } else { 10 })
            .ok()
            .filter(|point| !noncharacter(*point))
            .and_then(char::from_u32)
            .filter(|character| !character.is_control());
        let Some(character) = character else {
            return Err(format!(
                "the numeric character reference {opened}; names no character a Manual text holds: a control character, a surrogate, a noncharacter or a value past U+10FFFF"
            ));
        };
        return Ok(Some((character, end + 2)));
    }
    if !marked || !rest.first().is_some_and(char::is_ascii_alphabetic) {
        return Ok(None);
    }
    let length = rest
        .iter()
        .take_while(|character| character.is_ascii_alphanumeric())
        .count();
    let name: String = rest[..length].iter().collect();
    if rest.get(length) != Some(&';') {
        return Err(format!(
            "&{name} is no whole character reference: end a named reference with ;, or {LITERAL_AMPERSAND}"
        ));
    }
    match html4_entities::character(&name) {
        Some(character) => Ok(Some((character, length + 2))),
        None => Err(format!(
            "&{name}; names no character of HTML 4.01's, the named references the Manual words decode (Python's html.entities.name2codepoint): write the character as a numeric reference, or {LITERAL_AMPERSAND}"
        )),
    }
}

/// Where the tag that starts at `at`, a `<`, ends: the position of its `>`, or `None` when a `<` comes first or nothing closes it.
fn tag_end(text: &[char], at: usize) -> Option<usize> {
    text[at + 1..]
        .iter()
        .position(|character| *character == '<' || *character == '>')
        .map(|offset| at + 1 + offset)
        .filter(|end| text[*end] == '>')
}

/// The text a page's words are read from, as the module docstring says, or the refusal of its first reference the reading cannot read, with the page's name and the line its `&` is on.
fn reading(name: &str, text: &[char], marked: bool) -> Result<Vec<char>, String> {
    let mut out = Vec::with_capacity(text.len());
    let mut line = 1usize;
    let mut at = 0;
    while at < text.len() {
        let character = text[at];
        if marked
            && character == '<'
            && let Some(end) = tag_end(text, at)
        {
            line += text[at..=end]
                .iter()
                .filter(|inside| **inside == '\n')
                .count();
            out.push('\0');
            at = end + 1;
            continue;
        }
        if character == '&' {
            let read =
                reference(text, at, marked).map_err(|error| format!("{name}:{line}: {error}"))?;
            if let Some((decoded, length)) = read {
                out.push(decoded);
                at += length;
                continue;
            }
        }
        if character == '\n' {
            line += 1;
        }
        out.push(character);
        at += 1;
    }
    Ok(out)
}

/// The Manual's words over `pages`, as the module docstring says: `letters` are the alphabet's code points and `marks` the code points the kern glyphs are typed with.
pub fn words(
    pages: &[Page],
    letters: &HashSet<u32>,
    marks: &[u32],
) -> Result<Vec<Vec<u32>>, String> {
    let marked: HashSet<u32> = marks
        .iter()
        .copied()
        .filter(|mark| !letters.contains(mark) && *mark != ZWNJ)
        .collect();
    let in_run = |point: u32| {
        (QUIKSCRIPT_BLOCK.0..=QUIKSCRIPT_BLOCK.1).contains(&point)
            || point == ZWNJ
            || marked.contains(&point)
    };
    let mut found: BTreeSet<Vec<u32>> = BTreeSet::new();
    for page in pages {
        let Some(bytes) = &page.bytes else {
            continue;
        };
        let source = std::str::from_utf8(bytes)
            .map_err(|error| format!("{}: not UTF-8 text: {error}", page.name))?;
        let text: Vec<char> = source.chars().collect();
        let read = reading(&page.name, &text, !marked.is_empty())?;
        let mut run: Vec<u32> = Vec::new();
        for point in read
            .iter()
            .map(|character| u32::from(*character))
            .chain([0])
        {
            if in_run(point) {
                run.push(point);
                continue;
            }
            let start = run.iter().position(|point| *point != ZWNJ);
            let end = run.iter().rposition(|point| *point != ZWNJ);
            if let (Some(start), Some(end)) = (start, end) {
                let word = &run[start..=end];
                if word.iter().any(|point| letters.contains(point))
                    && word.iter().all(|point| {
                        *point == ZWNJ || letters.contains(point) || marked.contains(point)
                    })
                {
                    found.insert(word.to_vec());
                }
            }
            run.clear();
        }
    }
    Ok(found.into_iter().collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    const NO: u32 = 0xE666;
    const TEA: u32 = 0xE652;
    const IT: u32 = 0xE670;

    fn page(name: &str, text: &str) -> Page {
        Page {
            name: name.to_owned(),
            bytes: Some(text.as_bytes().to_vec()),
        }
    }

    fn letters(points: &[u32]) -> HashSet<u32> {
        points.iter().copied().collect()
    }

    /// `test_kern_inventory.py`'s first case: each run is a word with its numeric references decoded and its end ZWNJs dropped; a run of ZWNJs alone and a ZWNJ beside nothing are no word.
    #[test]
    fn each_run_of_letters_is_a_word_with_its_references_decoded_and_its_end_zwnjs_dropped() {
        let pages = [page(
            "site/the-manual.html",
            "<p>&#xE666;&#xE652; and \u{200C}\u{E670}\u{200C}\u{E666}, \u{200C}\u{200C} &#59012;\u{E652}</p>",
        )];
        assert_eq!(
            words(&pages, &letters(&[NO, TEA, IT]), &[]),
            Ok(vec![vec![TEA], vec![NO, TEA], vec![IT, 0x200C, NO]])
        );
    }

    /// A run with a letter of the block the alphabet lacks is left out whole.
    #[test]
    fn a_word_with_a_letter_the_alphabet_lacks_is_left_out_whole() {
        let pages = [page("site/index.html", "\u{E666} \u{E666}\u{E650}")];
        assert_eq!(words(&pages, &letters(&[NO, TEA]), &[]), Ok(vec![vec![NO]]));
    }

    /// The marks the readings' tests type: the quotation marks, the period, the semicolon, the guillemet and the middle dot.
    const MARKS: [u32; 10] = [
        0x22, 0x2E, 0x3B, 0xAB, 0xB7, 0xBB, 0x2018, 0x2019, 0x201C, 0x201D,
    ];

    /// What one page gives on the marked reading and on the unmarked one: its words, or the start of its refusal.
    enum Read {
        Words(&'static [&'static [u32]]),
        Refused(&'static str),
    }

    fn check(name: &str, text: &str, marked: bool, expected: &Read) {
        let pages = [page("site/the-manual.html", text)];
        let marks: &[u32] = if marked { &MARKS } else { &[] };
        let found = words(&pages, &letters(&[NO, TEA, IT]), marks);
        let reading = if marked { "marked" } else { "unmarked" };
        match expected {
            Read::Words(expected) => {
                let expected: Vec<Vec<u32>> = expected.iter().map(|word| word.to_vec()).collect();
                assert_eq!(found, Ok(expected), "{name}, {reading}");
            }
            Read::Refused(start) => {
                let error = found.expect_err(&format!("{name}, {reading}"));
                assert!(
                    error.starts_with(&format!("site/the-manual.html:{start}")),
                    "{name}, {reading}: {error}"
                );
            }
        }
    }

    /// The review's constructs, each with the words both readings give or the refusal: every page whose words this gives is read as Python's `manual_words` reads it (each word list here is the one it gave for the same letters and marks), and every refusal is a reference the module docstring's rule refuses on that reading. With marks, a reference inside a tag or a comment is never read; a legacy reference without its `;`, a name HTML 4.01 lacks or spells otherwise (`&AMP;`, `&apos;`, `&ZWNJ;`), an `&` before a letter that opens no reference (`AT&T`) and an `&#` that is not whole are refused; with no mark, only whole numeric references are read, wherever they are. On either reading, a whole numeric reference to a control character, a surrogate or a noncharacter is refused.
    #[test]
    fn each_construct_reads_as_python_reads_it_or_is_refused() {
        use Read::{Refused, Words};
        const SPLIT: &[&[u32]] = &[&[TEA], &[NO]];
        const JOINED: &[&[u32]] = &[&[NO, TEA]];
        const LEGACY: &str = "1: &";
        let cases: [(&str, &str, Read, Read); 38] = [
            (
                "plain",
                "<p>\u{E666}\u{E652} \u{E670}</p>",
                Words(&[&[NO, TEA], &[IT]]),
                Words(&[&[NO, TEA], &[IT]]),
            ),
            (
                "amp-legacy-space",
                "<p>\u{E666}&amp \u{E652}</p>",
                Refused(
                    "1: &amp is no whole character reference: end a named reference with ;, or write &amp; for a literal ampersand",
                ),
                Words(SPLIT),
            ),
            (
                "quot-legacy-glued",
                "<p>\u{E666}&quot\u{E652}</p>",
                Refused(LEGACY),
                Words(SPLIT),
            ),
            (
                "middot-legacy-glued",
                "<p>\u{E666}&middot\u{E652}</p>",
                Refused(LEGACY),
                Words(SPLIT),
            ),
            (
                "laquo-legacy",
                "<p>&laquo\u{E666}\u{E652}</p>",
                Refused("1: &laquo is no whole"),
                Words(JOINED),
            ),
            (
                "quot-named",
                "<p>\u{E666}&quot;\u{E652}</p>",
                Words(&[&[NO, 0x22, TEA]]),
                Words(SPLIT),
            ),
            (
                "lsquo-named",
                "<p>&lsquo;\u{E666}\u{E652}&rsquo;</p>",
                Words(&[&[0x2018, NO, TEA, 0x2019]]),
                Words(JOINED),
            ),
            (
                "middot-named",
                "<p>\u{E666}&middot;\u{E652}</p>",
                Words(&[&[NO, 0xB7, TEA]]),
                Words(SPLIT),
            ),
            (
                "refs-in-comment",
                "<!-- old &mdash; &bogus; &#xFFFF; text -->\n<p>\u{E666}\u{E652}</p>",
                Words(JOINED),
                Refused("1: the numeric character reference &#xFFFF; names no character"),
            ),
            (
                "refs-in-attribute",
                "<p title=\"a &mdash; b &#10;\">\u{E666}\u{E652}</p>",
                Words(JOINED),
                Refused("1: the numeric character reference &#10; names no character"),
            ),
            (
                "AMP-upper",
                "<p>\u{E666}&AMP;\u{E652}</p>",
                Refused("1: &AMP; names no character of HTML 4.01's"),
                Words(SPLIT),
            ),
            (
                "apos",
                "<p>\u{E666}&apos;\u{E652}</p>",
                Refused("1: &apos; names no character of HTML 4.01's"),
                Words(SPLIT),
            ),
            (
                "ampx-prefix",
                "<p>\u{E666}&ampx;\u{E652}</p>",
                Refused("1: &ampx; names no character"),
                Words(SPLIT),
            ),
            (
                "nonchar-FFFF",
                "<p>\u{E666}&#xFFFF;\u{E652}</p>",
                Refused("1: the numeric character reference &#xFFFF; names no character"),
                Refused("1: the numeric character reference &#xFFFF;"),
            ),
            (
                "nonchar-10FFFF",
                "<p>\u{E666}&#x10FFFF;\u{E652}</p>",
                Refused("1: the numeric character reference &#x10FFFF;"),
                Refused("1: the numeric character reference &#x10FFFF;"),
            ),
            (
                "nonchar-FDD0",
                "<p>\u{E666}&#xFDD0;\u{E652}</p>",
                Refused("1: the numeric character reference &#xFDD0;"),
                Refused("1: the numeric character reference &#xFDD0;"),
            ),
            (
                "nonchar-1FFFE-dec",
                "<p>\u{E666}&#131070;\u{E652}</p>",
                Refused("1: the numeric character reference &#131070;"),
                Refused("1: the numeric character reference &#131070;"),
            ),
            (
                "nul-ref",
                "<p>\u{E666}&#0;\u{E652}</p>",
                Refused("1: the numeric character reference &#0;"),
                Refused("1: the numeric character reference &#0;"),
            ),
            (
                "c1-128",
                "<p>\u{E666}&#128;\u{E652}</p>",
                Refused("1: the numeric character reference &#128;"),
                Refused("1: the numeric character reference &#128;"),
            ),
            (
                "surrogate",
                "<p>\u{E666}&#xD800;\u{E652}</p>",
                Refused("1: the numeric character reference &#xD800;"),
                Refused("1: the numeric character reference &#xD800;"),
            ),
            (
                "tab-ref",
                "<p>\u{E666}&#9;\u{E652}</p>",
                Refused("1: the numeric character reference &#9;"),
                Refused("1: the numeric character reference &#9;"),
            ),
            (
                "overlong-zeros",
                "<p>\u{E666}&#0000000000000000000058962;</p>",
                Words(JOINED),
                Words(JOINED),
            ),
            (
                "hex-upper-X",
                "<p>&#XE666;&#X2e;</p>",
                Words(&[&[NO, 0x2E]]),
                Words(&[&[NO]]),
            ),
            (
                "hex-no-semicolon",
                "<p>\u{E666}&#x2E \u{E652}</p>",
                Refused("1: &#x2E is not a whole numeric character reference"),
                Words(SPLIT),
            ),
            (
                "dec-no-semicolon-glued",
                "<p>\u{E666}&#58962\u{E652}</p>",
                Refused("1: &#58962 is not a whole numeric character reference"),
                Words(SPLIT),
            ),
            (
                "amp-hash-nothing",
                "<p>\u{E666}&#;\u{E652}</p>",
                Refused(
                    "1: &# is not a whole numeric character reference (&# and decimal digits, or &#x and hexadecimal digits, then ;): finish it, or write &amp; for a literal ampersand",
                ),
                Words(SPLIT),
            ),
            (
                "amp-hash-at-end",
                "<p>\u{E666}\u{E652}</p>\n&#",
                Refused("2: &# is not a whole"),
                Words(JOINED),
            ),
            (
                "amp-at-end",
                "<p>\u{E666}\u{E652}</p>&",
                Words(JOINED),
                Words(JOINED),
            ),
            (
                "amp-then-space",
                "<p>\u{E666} & \u{E652} &&</p>",
                Words(SPLIT),
                Words(SPLIT),
            ),
            (
                "amp-then-digit",
                "<p>\u{E666}&1;\u{E652}</p>",
                Words(&[&[0x3B, TEA], &[NO]]),
                Words(SPLIT),
            ),
            (
                "numeric-in-attr",
                "<p title=\"&#xE670;&#xE666;\">\u{E652}</p>",
                Words(&[&[TEA]]),
                Words(&[&[TEA], &[IT, NO]]),
            ),
            (
                "script",
                "<script>var s = '\u{E666}\u{E652}';</script>",
                Words(JOINED),
                Words(JOINED),
            ),
            (
                "zwnj-named",
                "<p>\u{E666}&zwnj;\u{E652}</p>",
                Words(&[&[NO, 0x200C, TEA]]),
                Words(SPLIT),
            ),
            (
                "zwnj-upper",
                "<p>\u{E666}&ZWNJ;\u{E652}</p>",
                Refused("1: &ZWNJ; names no character"),
                Words(SPLIT),
            ),
            (
                "amp-hash-escaped",
                "<p>\u{E666}&amp;#x2E;\u{E652}</p>",
                Words(&[&[0x3B, TEA], &[NO]]),
                Words(SPLIT),
            ),
            (
                "tag-inside-ref",
                "<p>\u{E666}&am<b>p;\u{E652}</p>",
                Refused("1: &am is no whole character reference"),
                Words(SPLIT),
            ),
            (
                "semicolon-entity-like",
                "<p>\n\u{E666}&x;\u{E652}</p>",
                Refused("2: &x; names no character"),
                Words(SPLIT),
            ),
            (
                "at-and-t",
                "<p>AT&T \u{E666}\u{E652}</p>",
                Refused("1: &T is no whole character reference"),
                Words(JOINED),
            ),
        ];
        for (name, text, marked, unmarked) in &cases {
            check(name, text, true, marked);
            check(name, text, false, unmarked);
        }
    }

    /// A tag's newlines count toward the line a later reference is refused on, and an attribute's text is no word's on the marked reading.
    #[test]
    fn a_refusal_names_the_line_after_a_tag_spanning_lines() {
        let pages = [page(
            "site/index.html",
            "<p\n title=\"&bogus;\"\n>\u{E666}&quot\u{E652}</p>",
        )];
        let error = words(&pages, &letters(&[NO, TEA]), &MARKS).expect_err("refused");
        assert!(
            error.starts_with("site/index.html:3: &quot is no whole"),
            "{error}"
        );
    }

    /// The names HTML 4.01 gives are read case-sensitively, with their `;`, and every one stands for the character Python's table gives it; `&zwnj;` is among them.
    #[test]
    fn the_named_references_are_html_4_s() {
        assert_eq!(html4_entities::NAMED.len(), 252);
        assert!(
            html4_entities::NAMED
                .windows(2)
                .all(|pair| pair[0].0 < pair[1].0)
        );
        assert_eq!(html4_entities::character("zwnj"), Some('\u{200C}'));
        assert_eq!(html4_entities::character("Dagger"), Some('\u{2021}'));
        assert_eq!(html4_entities::character("dagger"), Some('\u{2020}'));
        assert_eq!(html4_entities::character("AMP"), None);
        assert_eq!(html4_entities::character("apos"), None);
    }

    /// A missing page reads as no words, and its name in the digest as `missing`, which moves the digest.
    #[test]
    fn the_digest_names_each_page_or_its_absence() {
        let missing = Page {
            name: "site/the-manual.html".to_owned(),
            bytes: None,
        };
        assert_eq!(
            words(std::slice::from_ref(&missing), &letters(&[NO]), &[]),
            Ok(Vec::new())
        );
        let held = page("site/the-manual.html", "x");
        assert_ne!(digest(std::slice::from_ref(&missing)), digest(&[held]));
        assert_eq!(
            digest(&[missing]),
            sha256_hex(b"site/the-manual.html\tmissing")
        );
        assert_eq!(
            digest(&[]),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }

    /// A page that is not UTF-8 is refused with its name.
    #[test]
    fn a_page_that_is_not_utf8_is_refused() {
        let pages = [Page {
            name: "site/index.html".to_owned(),
            bytes: Some(vec![0xFF]),
        }];
        assert!(
            words(&pages, &letters(&[NO]), &[])
                .expect_err("not UTF-8")
                .starts_with("site/index.html: not UTF-8 text")
        );
    }
}
