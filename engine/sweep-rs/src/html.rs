//! The scanner the pin collector reads the pin pages through (`crate::pins`). It reads the HTML the project writes in `site/index.html` and `site/the-manual.html` and reports each start tag with its attributes and its line, each end tag, and the text between them. It refuses everything else with the page's line, rather than guess what a browser would make of it.
//!
//! What it reads:
//!
//! - **A start tag**: `<`, a name (an ASCII letter, then ASCII letters, digits and `-`), attributes, optional whitespace, and `>`, or `/>`, which ends the element at once. An attribute is a name (ASCII letters, digits, `-`, `_`, `:` and `.`) alone, or with `=` and a value in double or single quotes; whitespace comes before each attribute. Tag and attribute names are reported lowercased.
//! - **An end tag**: `</`, a name, optional whitespace and `>`.
//! - **Text**, between tags, and quoted attribute values, with their character references decoded: `&#` and decimal digits, or `&#x` and hexadecimal digits, then `;`, naming a character that is not a control character; and `&name;` for a name in [`NAMED`]. A `&` followed by neither `#` nor an ASCII letter is an ampersand, as the pages write `& as in`.
//! - **Skipped**: a comment, `<!--` to the next `-->`; a doctype, `<!doctype …>` in any case; and the content of a `<script>` or a `<style>`, up to the next `</script>` or `</style>`.
//!
//! What it refuses, each with the line it starts on: a tag, comment, doctype, script or style that the page ends inside; a `<` that starts none of the above (`<!` before anything else, `<?`, `<` before a space or a digit); an attribute that is malformed, unquoted, not preceded by whitespace, or given twice; an end tag with anything but its name; a reference without its `;`, a named reference outside [`NAMED`], and a numeric one that names no character or a control character.
//!
//! A line is counted at each `\n`, and [`read_page`] reads a page as UTF-8 with each `\r\n` and lone `\r` read as `\n`, as Python's `Path.read_text` does.

use std::path::Path;

/// The named character references a page may use: the ones the pin pages hold and a few others as common.
pub const NAMED: [(&str, char); 20] = [
    ("amp", '&'),
    ("lt", '<'),
    ("gt", '>'),
    ("quot", '"'),
    ("apos", '\''),
    ("nbsp", '\u{a0}'),
    ("zwnj", '\u{200c}'),
    ("zwj", '\u{200d}'),
    ("ensp", '\u{2002}'),
    ("emsp", '\u{2003}'),
    ("thinsp", '\u{2009}'),
    ("ldquo", '\u{201c}'),
    ("rdquo", '\u{201d}'),
    ("lsquo", '\u{2018}'),
    ("rsquo", '\u{2019}'),
    ("pound", '\u{a3}'),
    ("minus", '\u{2212}'),
    ("ndash", '\u{2013}'),
    ("mdash", '\u{2014}'),
    ("hellip", '\u{2026}'),
];

/// What the scanner reports.
pub trait Handler {
    /// A start tag: its lowercased name, its attributes in order (each lowercased name with its decoded value, or `None` for an attribute with no value), and its line.
    fn start_tag(&mut self, tag: &str, attrs: &[(String, Option<String>)], line: usize);
    /// An end tag, its name lowercased. A tag closed with `/>` reports its start and then its end.
    fn end_tag(&mut self, tag: &str);
    /// Text between tags, its references decoded.
    fn data(&mut self, text: &str);
}

/// Why a page does not read: the line and what is there.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ScanError {
    pub line: usize,
    pub message: String,
}

/// Reads a page as UTF-8, each `\r\n` and lone `\r` read as `\n`.
pub fn read_page(path: &Path) -> Result<String, String> {
    let bytes = std::fs::read(path).map_err(|error| format!("{}: {error}", path.display()))?;
    let text = String::from_utf8(bytes)
        .map_err(|error| format!("{}: not UTF-8: {error}", path.display()))?;
    Ok(text.replace("\r\n", "\n").replace('\r', "\n"))
}

struct Scanner<'a> {
    html: &'a str,
    /// Where each `\n` is.
    newlines: Vec<usize>,
}

/// A start tag as [`Scanner::start_tag`] reads it.
struct StartTag {
    name: String,
    attrs: Vec<(String, Option<String>)>,
    /// Whether `/>` closes it.
    closed: bool,
    /// Where it ends.
    end: usize,
}

impl Scanner<'_> {
    fn line(&self, at: usize) -> usize {
        1 + self.newlines.partition_point(|newline| *newline < at)
    }

    fn refuse<T>(&self, at: usize, message: impl Into<String>) -> Result<T, ScanError> {
        Err(ScanError {
            line: self.line(at),
            message: message.into(),
        })
    }

    /// The end of the run of characters from `at` that `accept` takes.
    fn run_end(&self, at: usize, accept: impl Fn(u8) -> bool) -> usize {
        at + self.html.as_bytes()[at..]
            .iter()
            .take_while(|byte| accept(**byte))
            .count()
    }

    /// `text`, starting at `at`, with its character references decoded.
    fn decode(&self, text: &str, at: usize) -> Result<String, ScanError> {
        let mut out = String::with_capacity(text.len());
        let mut rest = text;
        while let Some(amp) = rest.find('&') {
            out.push_str(&rest[..amp]);
            let after = &rest[amp + 1..];
            let here = at + (text.len() - rest.len()) + amp;
            let starts_reference =
                after.starts_with('#') || after.starts_with(|ch: char| ch.is_ascii_alphabetic());
            if !starts_reference {
                out.push('&');
                rest = after;
                continue;
            }
            let semicolon = after
                .find(|ch: char| !(ch.is_ascii_alphanumeric() || ch == '#'))
                .unwrap_or(after.len());
            let name = &after[..semicolon];
            if !after[semicolon..].starts_with(';') {
                return self.refuse(
                    here,
                    format!("a character reference without its `;`: &{name}"),
                );
            }
            let decoded = if let Some(number) = name.strip_prefix('#') {
                let (digits, radix) = match number.strip_prefix(['x', 'X']) {
                    Some(hex) => (hex, 16),
                    None => (number, 10),
                };
                u32::from_str_radix(digits, radix)
                    .ok()
                    .and_then(char::from_u32)
                    .filter(|ch| !ch.is_control())
            } else {
                NAMED
                    .iter()
                    .find(|(known, _)| *known == name)
                    .map(|(_, ch)| *ch)
            };
            let Some(ch) = decoded else {
                return self.refuse(
                    here,
                    format!("a character reference this scanner does not read: &{name};"),
                );
            };
            out.push(ch);
            rest = &after[semicolon + 1..];
        }
        out.push_str(rest);
        Ok(out)
    }

    /// The start tag at `at`.
    fn start_tag(&self, at: usize) -> Result<StartTag, ScanError> {
        let bytes = self.html.as_bytes();
        let name_end = self.run_end(at + 1, |byte| byte.is_ascii_alphanumeric() || byte == b'-');
        let name = self.html[at + 1..name_end].to_ascii_lowercase();
        let mut attrs: Vec<(String, Option<String>)> = Vec::new();
        let mut cursor = name_end;
        loop {
            let spaced = self.run_end(cursor, |byte| byte.is_ascii_whitespace());
            let closed = match bytes.get(spaced) {
                None => return self.refuse(at, format!("an unterminated <{name}> tag")),
                Some(b'>') => Some((false, spaced + 1)),
                Some(b'/') if bytes.get(spaced + 1) == Some(&b'>') => Some((true, spaced + 2)),
                _ if spaced == cursor => {
                    return self.refuse(at, format!("a malformed <{name}> tag"));
                }
                _ => None,
            };
            if let Some((closed, end)) = closed {
                return Ok(StartTag {
                    name,
                    attrs,
                    closed,
                    end,
                });
            }
            let attr_end = self.run_end(spaced, |byte| {
                byte.is_ascii_alphanumeric() || b"-_:.".contains(&byte)
            });
            if attr_end == spaced {
                return self.refuse(at, format!("a malformed attribute in the <{name}> tag"));
            }
            let attr = self.html[spaced..attr_end].to_ascii_lowercase();
            if attrs.iter().any(|(given, _)| *given == attr) {
                return self.refuse(
                    at,
                    format!("the attribute {attr} given twice in the <{name}> tag"),
                );
            }
            cursor = attr_end;
            let mut value = None;
            if bytes.get(cursor) == Some(&b'=') {
                let quote =
                    match bytes.get(cursor + 1) {
                        Some(quote @ (b'"' | b'\'')) => *quote,
                        _ => return self.refuse(
                            at,
                            format!(
                                "the attribute {attr} with a value in no quotes in the <{name}> tag"
                            ),
                        ),
                    };
                let open = cursor + 2;
                let Some(length) = self.html[open..].find(char::from(quote)) else {
                    return self.refuse(
                        at,
                        format!("an unterminated value of {attr} in the <{name}> tag"),
                    );
                };
                value = Some(self.decode(&self.html[open..open + length], open)?);
                cursor = open + length + 1;
            }
            attrs.push((attr, value));
        }
    }

    fn scan(&self, handler: &mut impl Handler) -> Result<(), ScanError> {
        let (html, bytes) = (self.html, self.html.as_bytes());
        let mut at = 0;
        while at < html.len() {
            let Some(offset) = html[at..].find('<') else {
                handler.data(&self.decode(&html[at..], at)?);
                break;
            };
            if offset > 0 {
                handler.data(&self.decode(&html[at..at + offset], at)?);
            }
            at += offset;
            let rest = &html[at..];
            let next = bytes.get(at + 1).copied().unwrap_or_default();
            if let Some(comment) = rest.strip_prefix("<!--") {
                let Some(close) = comment.find("-->") else {
                    return self.refuse(at, "an unterminated comment");
                };
                at += 4 + close + 3;
            } else if rest
                .get(..9)
                .is_some_and(|head| head.eq_ignore_ascii_case("<!doctype"))
            {
                let Some(close) = rest.find('>') else {
                    return self.refuse(at, "an unterminated doctype");
                };
                at += close + 1;
            } else if next == b'/' {
                let name_end =
                    self.run_end(at + 2, |byte| byte.is_ascii_alphanumeric() || byte == b'-');
                let close = self.run_end(name_end, |byte| byte.is_ascii_whitespace());
                if name_end == at + 2
                    || !bytes[at + 2].is_ascii_alphabetic()
                    || bytes.get(close) != Some(&b'>')
                {
                    return self.refuse(at, "a malformed end tag");
                }
                handler.end_tag(&html[at + 2..name_end].to_ascii_lowercase());
                at = close + 1;
            } else if next.is_ascii_alphabetic() {
                let tag = self.start_tag(at)?;
                handler.start_tag(&tag.name, &tag.attrs, self.line(at));
                let start = at;
                at = tag.end;
                if tag.closed {
                    handler.end_tag(&tag.name);
                } else if tag.name == "script" || tag.name == "style" {
                    let closing = format!("</{}>", tag.name);
                    let Some(close) = html[at..].find(&closing) else {
                        return self.refuse(start, format!("an unterminated <{}>", tag.name));
                    };
                    at += close + closing.len();
                    handler.end_tag(&tag.name);
                }
            } else {
                return self.refuse(
                    at,
                    "a `<` that starts no tag, comment or doctype this scanner reads",
                );
            }
        }
        Ok(())
    }
}

/// Scans `html` and reports to `handler`, or returns where and why it does not read.
pub fn tokenize(html: &str, handler: &mut impl Handler) -> Result<(), ScanError> {
    let newlines = html.match_indices('\n').map(|(at, _)| at).collect();
    Scanner { html, newlines }.scan(handler)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    #[derive(Default)]
    struct Record {
        events: Vec<String>,
    }

    impl Handler for Record {
        fn start_tag(&mut self, tag: &str, attrs: &[(String, Option<String>)], line: usize) {
            self.events.push(format!("<{tag} {attrs:?} @{line}>"));
        }
        fn end_tag(&mut self, tag: &str) {
            self.events.push(format!("</{tag}>"));
        }
        fn data(&mut self, text: &str) {
            self.events.push(format!("{text:?}"));
        }
    }

    fn events(html: &str) -> Result<Vec<String>, ScanError> {
        let mut record = Record::default();
        tokenize(html, &mut record).map(|()| record.events)
    }

    fn refusal(html: &str) -> (usize, String) {
        let error = events(html).expect_err(html);
        (error.line, error.message)
    }

    /// The pages' own constructs: a doctype, a comment, a style and a script skipped whole, valueless attributes and attributes in either quote style, a tag closed with `/>`, nested spans with `force-junior`, `&zwnj;` and numeric references, a literal ampersand, and the line of each start tag.
    #[test]
    fn the_pages_constructs_read() {
        let html = "<!DOCTYPE html>\n<!-- a <span data-expect=\"x\"> note -->\n<style>p < q { }</style><script type=\"module\">if (a < b && c) {}</script>\n<td data-expect=\"·Day+Utter\" class='x force-junior' hidden>&#xE653;&#57978;<span class=\"force-junior\">&zwnj;\u{e650}&#xFE00;</span></td><br/>& as in";
        assert_eq!(
            events(html).expect("the page reads"),
            [
                "\"\\n\"",
                "\"\\n\"",
                "<style [] @3>",
                "</style>",
                "<script [(\"type\", Some(\"module\"))] @3>",
                "</script>",
                "\"\\n\"",
                "<td [(\"data-expect\", Some(\"·Day+Utter\")), (\"class\", Some(\"x force-junior\")), (\"hidden\", None)] @4>",
                "\"\\u{e653}\\u{e27a}\"",
                "<span [(\"class\", Some(\"force-junior\"))] @4>",
                "\"\\u{200c}\\u{e650}\\u{fe00}\"",
                "</span>",
                "</td>",
                "<br [] @4>",
                "</br>",
                "\"& as in\"",
            ]
        );
    }

    #[test]
    fn references_decode_from_the_table_and_by_number() {
        let text = "&amp;&lt;&gt;&quot;&apos;&nbsp;&zwnj;&zwj;&ensp;&emsp;&thinsp;&ldquo;&rdquo;&lsquo;&rsquo;&pound;&minus;&ndash;&mdash;&hellip;&#65;&#x42;&#X43;";
        assert_eq!(
            events(text).expect("the references read"),
            ["\"&<>\\\"'\\u{a0}\\u{200c}\\u{200d}\\u{2002}\\u{2003}\\u{2009}“”‘’£−–—…ABC\""]
        );
        assert_eq!(
            events("<span title=\"a &amp; b\">x</span>").expect("a value with a reference")[0],
            "<span [(\"title\", Some(\"a & b\"))] @1>"
        );
    }

    /// Each refusal names what is there and the line it starts on.
    #[test]
    fn what_it_does_not_read_is_refused_with_its_line() {
        for (html, line, message) in [
            (
                "a\n&notit; b",
                2,
                "a character reference this scanner does not read: &notit;",
            ),
            ("&amp b", 1, "a character reference without its `;`: &amp"),
            ("&amp", 1, "a character reference without its `;`: &amp"),
            (
                "&#x110000;",
                1,
                "a character reference this scanner does not read: &#x110000;",
            ),
            (
                "&#0;",
                1,
                "a character reference this scanner does not read: &#0;",
            ),
            (
                "&#x80;",
                1,
                "a character reference this scanner does not read: &#x80;",
            ),
            (
                "&#;",
                1,
                "a character reference this scanner does not read: &#;",
            ),
            (
                "x\n\n<span data-expect=\"a",
                3,
                "an unterminated value of data-expect in the <span> tag",
            ),
            ("<span\n", 1, "an unterminated <span> tag"),
            (
                "<span a=b>",
                1,
                "the attribute a with a value in no quotes in the <span> tag",
            ),
            ("<span a=\"1\"b=\"2\">", 1, "a malformed <span> tag"),
            (
                "<span a=\"1\" a=\"2\">",
                1,
                "the attribute a given twice in the <span> tag",
            ),
            (
                "<span =\"1\">",
                1,
                "a malformed attribute in the <span> tag",
            ),
            ("</span class=\"x\">", 1, "a malformed end tag"),
            ("</>", 1, "a malformed end tag"),
            ("\n<!-- open", 2, "an unterminated comment"),
            ("<!doctype html", 1, "an unterminated doctype"),
            (
                "<![CDATA[ x ]]>",
                1,
                "a `<` that starts no tag, comment or doctype this scanner reads",
            ),
            (
                "<?xml?>",
                1,
                "a `<` that starts no tag, comment or doctype this scanner reads",
            ),
            (
                "a < b",
                1,
                "a `<` that starts no tag, comment or doctype this scanner reads",
            ),
            ("<script>x", 1, "an unterminated <script>"),
        ] {
            assert_eq!(refusal(html), (line, message.to_owned()), "{html:?}");
        }
    }

    /// The markup page the collector's tests read from disk: its line endings, a comment, nested pins in either quote style, and a self-closed tag.
    pub(crate) const MARKUP_PAGE: &str = "<!doctype html>\r\n<!-- <span data-expect=\"·Tea\">x</span> -->\r<span data-expect=\"·Pea\">a</span>\r\n<p>\n<span data-expect='·May' data-stylistic-set=\"03\">c\r\nd<br/></span>\n</p>";

    /// `MARKUP_PAGE` written under `target/`, for a test named `name`.
    pub(crate) fn markup_page(name: &str) -> std::path::PathBuf {
        let directory = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target/test-scratch")
            .join(name);
        let _ = std::fs::remove_dir_all(&directory);
        std::fs::create_dir_all(&directory).expect("the scratch directory is makeable");
        std::fs::write(directory.join("page.html"), MARKUP_PAGE).expect("the page writes");
        directory
    }

    #[test]
    fn a_page_reads_with_its_line_endings_as_newlines() {
        let text =
            read_page(&markup_page("markup-events").join("page.html")).expect("the page reads");
        assert!(!text.contains('\r'));
        let events = events(&text).expect("the page scans");
        assert_eq!(events[2], "<span [(\"data-expect\", Some(\"·Pea\"))] @3>");
        assert_eq!(
            events[8],
            "<span [(\"data-expect\", Some(\"·May\")), (\"data-stylistic-set\", Some(\"03\"))] @5>"
        );
        assert_eq!(events[9], "\"c\\nd\"");
        assert_eq!(events.len(), 15);
    }
}
