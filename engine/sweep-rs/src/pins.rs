//! The `data-expect` corpus: the pages that carry pins ([`PIN_PAGES`]), the collector that reads each pin with its text split into runs ([`collect_pins`]), and the split of a pin's tokens among its runs ([`Pin::runs_with_tokens`]). It reads the pages through the scanner [`crate::html`], which reads the HTML the project writes and refuses what the pages do not hold.
//!
//! A pin is a `<td>`, `<span>` or `<dd>` element that carries a `data-expect` attribute, or a `data-expect-noncanonically` one when it has no `data-expect`, whose value is not empty or whitespace. A pin inside another pin is part of the outer pin's text and is not collected on its own. The pin's text is split into runs, each a stretch shaped with one font and one feature set: a descendant `<td>`, `<span>` or `<dd>` whose class list holds `force-junior` starts a Junior run, one with a `data-stylistic-set` starts a run with those stylistic sets (`"2 10"` is `ss02` and `ss10`), and each run carries the sets of every descendant still open around it. Text outside every `force-junior` descendant is Senior. The pin's own `data-stylistic-set` turns its sets on for every run ([`Pin::runs_with_tokens`]). A pin is pending when it carries [`PENDING_ATTRIBUTE`] with a value.
//!
//! A page is refused, with the line of the element at fault, for what would leave a pin unread: an attribute that begins `data-expect` and is not one of [`EXPECT_ATTRIBUTES`] or [`PENDING_ATTRIBUTE`]; one of those on an element other than a `<td>`, `<span>` or `<dd>`; and a pin that is not closed, which a browser may close where the page does not, so that the pins after it would read as part of its text.

use std::path::Path;

use crate::expect::{Connection, Grammar, Token, is_modifier_char};
use crate::html::{self, Handler};

/// The pages whose pins the suite and the build's pin gate check.
pub const PIN_PAGES: [&str; 2] = ["site/index.html", "site/the-manual.html"];

/// The attribute that marks a pin the engine disagrees with, its value saying why. The checker reports such a pin as an expected failure, and as a failure once it passes.
pub const PENDING_ATTRIBUTE: &str = "data-expect-pending";

/// The attributes that make an element a pin.
pub const EXPECT_ATTRIBUTES: [&str; 2] = ["data-expect", "data-expect-noncanonically"];

/// Which font a run shapes with.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RunFont {
    Senior,
    Junior,
}

impl RunFont {
    pub fn name(self) -> &'static str {
        match self {
            Self::Senior => "senior",
            Self::Junior => "junior",
        }
    }
}

/// One run of a pin's text: its font, its text, and the features it turns on, in the order the collector met them.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Run {
    pub font: RunFont,
    pub text: String,
    pub features: Vec<String>,
}

/// A run with the tokens and connections of the pin that fall in it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PartitionedRun {
    pub run: Run,
    pub tokens: Vec<Token>,
    pub connections: Vec<Connection>,
}

/// One pin: where it is, its whole text and expect string, the features its own `data-stylistic-set` turns on, its runs, and its pending reason.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pin {
    pub page: String,
    pub line: usize,
    pub text: String,
    pub expect: String,
    pub features: Vec<String>,
    pub runs: Vec<Run>,
    pub pending: Option<String>,
}

/// Adds `feature` to `features` unless it is there, so each feature keeps the place it first took.
fn add_feature(features: &mut Vec<String>, feature: String) {
    if !features.contains(&feature) {
        features.push(feature);
    }
}

/// The features a `data-stylistic-set` value turns on: each whitespace-separated number, padded on the left with zeros to two characters, after `ss`.
pub fn stylistic_set_features(value: Option<&str>) -> Vec<String> {
    let mut features = Vec::new();
    for number in value.unwrap_or_default().split_whitespace() {
        add_feature(&mut features, format!("ss{number:0>2}"));
    }
    features
}

impl Pin {
    /// `page:line`, where a message says the pin is.
    pub fn source(&self) -> String {
        format!("{}:{}", self.page, self.line)
    }

    /// The pin's runs with its tokens and connections split among them ([`partition_by_runs`]), each run's features after the pin's own. Returns the message of a parse or partition error.
    pub fn runs_with_tokens(&self, grammar: &Grammar) -> Result<Vec<PartitionedRun>, String> {
        let parse = grammar.parse(&self.expect)?;
        let mut runs = partition_by_runs(&self.runs, &parse.tokens, &parse.connections)?;
        for partitioned in &mut runs {
            let mut merged = self.features.clone();
            for feature in std::mem::take(&mut partitioned.run.features) {
                add_feature(&mut merged, feature);
            }
            partitioned.run.features = merged;
        }
        Ok(runs)
    }
}

/// Each token goes to the run that holds its characters, a variation selector going with the token before it, and each connection between two tokens of one run to that run; a connection between runs is dropped, since each run is shaped on its own. Returns a message when a token straddles two runs, a run's tokens are not contiguous, or the characters and tokens do not line up.
pub fn partition_by_runs(
    runs: &[Run],
    tokens: &[Token],
    connections: &[Connection],
) -> Result<Vec<PartitionedRun>, String> {
    let mut full: Vec<char> = Vec::new();
    let mut run_of: Vec<usize> = Vec::new();
    for (index, run) in runs.iter().enumerate() {
        for ch in run.text.chars() {
            full.push(ch);
            run_of.push(index);
        }
    }
    let mut token_run: Vec<usize> = Vec::with_capacity(tokens.len());
    let mut at = 0;
    for token in tokens {
        while at < full.len() && is_modifier_char(full[at]) {
            at += 1;
        }
        if at >= full.len() {
            return Err(format!(
                "Not enough input chars for token {} at char {at}",
                token.repr()
            ));
        }
        let owner = run_of[at];
        let mut consumed = 0;
        while consumed < token.input_char_count() {
            if at >= full.len() {
                return Err(format!("Token {} overruns text at char {at}", token.repr()));
            }
            if is_modifier_char(full[at]) {
                at += 1;
                continue;
            }
            if run_of[at] != owner {
                return Err(format!(
                    "Token {} straddles run boundary at char {at}",
                    token.repr()
                ));
            }
            at += 1;
            consumed += 1;
        }
        while at < full.len() && is_modifier_char(full[at]) {
            at += 1;
        }
        token_run.push(owner);
    }
    if at != full.len() {
        return Err(format!(
            "Run text not fully consumed: used {at} of {} chars",
            full.len()
        ));
    }
    let mut partitioned = Vec::with_capacity(runs.len());
    for (index, run) in runs.iter().enumerate() {
        let members: Vec<usize> = token_run
            .iter()
            .enumerate()
            .filter(|(_, owner)| **owner == index)
            .map(|(token, _)| token)
            .collect();
        let mut run_connections = Vec::new();
        for pair in members.windows(2) {
            if pair[1] != pair[0] + 1 {
                return Err(format!(
                    "Non-contiguous tokens in run {index}: {} -> {}",
                    pair[0], pair[1]
                ));
            }
            run_connections.push(connections[pair[0]]);
        }
        partitioned.push(PartitionedRun {
            run: run.clone(),
            tokens: members.iter().map(|&token| tokens[token].clone()).collect(),
            connections: run_connections,
        });
    }
    Ok(partitioned)
}

/// One element open inside a pin, or the pin's own: its tag, whether it is the pin's own element, whether it starts a Junior run, and its `data-stylistic-set`. Only a `<td>`, `<span>` or `<dd>` starts a run.
struct OpenTag {
    tag: String,
    is_pin: bool,
    junior: bool,
    stylistic_set: Option<String>,
}

/// What the collector keeps of the pin it is in.
struct PinStart {
    expect: String,
    line: usize,
    stylistic_set: Option<String>,
    pending: Option<String>,
}

/// One collected element: its whole text, its expect string, its line, its own `data-stylistic-set`, its runs and its pending reason.
struct Cell {
    text: String,
    expect: String,
    line: usize,
    stylistic_set: Option<String>,
    runs: Vec<Run>,
    pending: Option<String>,
}

/// The collector the module docstring describes.
#[derive(Default)]
struct Collector {
    cells: Vec<Cell>,
    open: Vec<OpenTag>,
    active: Option<PinStart>,
    runs: Vec<Run>,
    /// The first fault found, with its line. Nothing after it is read.
    fault: Option<(usize, String)>,
}

/// The elements a pin is read from, and the ones that start a run inside it.
const TAGS: [&str; 3] = ["td", "span", "dd"];

/// The elements that hold nothing and have no end tag.
const VOID: [&str; 13] = [
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track",
    "wbr",
];

/// What is wrong with the attributes of a `<tag>` whose names begin as a pin's do, if anything is.
fn attribute_fault(tag: &str, attrs: &[(String, Option<String>)]) -> Option<String> {
    let (name, _) = attrs.iter().find(|(name, _)| {
        name.starts_with("data-expect")
            && !(TAGS.contains(&tag)
                && (EXPECT_ATTRIBUTES.contains(&name.as_str()) || name == PENDING_ATTRIBUTE))
    })?;
    if EXPECT_ATTRIBUTES.contains(&name.as_str()) || name == PENDING_ATTRIBUTE {
        return Some(format!(
            "{name} on a <{tag}>, where no pin is read; put it on a <td>, <span> or <dd>"
        ));
    }
    Some(format!(
        "the attribute {name} is not one a pin has: {}, {} and {PENDING_ATTRIBUTE} are",
        EXPECT_ATTRIBUTES[0], EXPECT_ATTRIBUTES[1]
    ))
}

impl Collector {
    fn current_font(&self) -> RunFont {
        if self.open.iter().any(|tag| tag.junior) {
            RunFont::Junior
        } else {
            RunFont::Senior
        }
    }

    fn current_features(&self) -> Vec<String> {
        let mut features = Vec::new();
        for tag in &self.open {
            if let Some(sets) = tag.stylistic_set.as_deref().filter(|sets| !sets.is_empty()) {
                for feature in stylistic_set_features(Some(sets)) {
                    add_feature(&mut features, feature);
                }
            }
        }
        features
    }

    /// Records that the pin in hand is still open where `before` comes.
    fn unclosed(&mut self, before: &str) {
        let (Some(start), Some(open)) = (self.active.as_ref(), self.open.last()) else {
            return;
        };
        let what = if open.is_pin {
            format!("the pin's <{}> is not closed", open.tag)
        } else {
            format!("the pin holds a <{}> that is not closed", open.tag)
        };
        self.fault = Some((start.line, format!("{what} before {before}")));
    }

    fn start_run(&mut self) {
        let run = Run {
            font: self.current_font(),
            text: String::new(),
            features: self.current_features(),
        };
        self.runs.push(run);
    }
}

/// An attribute's value, `Some(None)` for an attribute with no value and `None` for one the tag lacks. The scanner refuses an attribute given twice.
fn attribute<'a>(attrs: &'a [(String, Option<String>)], name: &str) -> Option<Option<&'a str>> {
    attrs
        .iter()
        .find(|(key, _)| key == name)
        .map(|(_, value)| value.as_deref())
}

impl Handler for Collector {
    fn start_tag(&mut self, tag: &str, attrs: &[(String, Option<String>)], line: usize) {
        if self.fault.is_some() {
            return;
        }
        if let Some(message) = attribute_fault(tag, attrs) {
            self.fault = Some((line, message));
            return;
        }
        if !TAGS.contains(&tag) {
            if self.active.is_some() && !VOID.contains(&tag) {
                self.open.push(OpenTag {
                    tag: tag.to_owned(),
                    is_pin: false,
                    junior: false,
                    stylistic_set: None,
                });
            }
            return;
        }
        let expect = attribute(attrs, "data-expect")
            .unwrap_or_else(|| attribute(attrs, "data-expect-noncanonically").flatten());
        let class = attribute(attrs, "class").flatten().unwrap_or_default();
        let junior = class.split_whitespace().any(|name| name == "force-junior");
        let stylistic_set = attribute(attrs, "data-stylistic-set").flatten();

        if let Some(expect) = expect
            && self.active.is_none()
        {
            self.active = Some(PinStart {
                expect: expect.to_owned(),
                line,
                stylistic_set: stylistic_set.map(str::to_owned),
                pending: attribute(attrs, PENDING_ATTRIBUTE)
                    .flatten()
                    .map(str::to_owned),
            });
            self.runs = vec![Run {
                font: RunFont::Senior,
                text: String::new(),
                features: Vec::new(),
            }];
            self.open.push(OpenTag {
                tag: tag.to_owned(),
                is_pin: true,
                junior: false,
                stylistic_set: None,
            });
            return;
        }

        if self.active.is_some() {
            let starts_run = junior || stylistic_set.is_some_and(|sets| !sets.is_empty());
            self.open.push(OpenTag {
                tag: tag.to_owned(),
                is_pin: false,
                junior,
                stylistic_set: stylistic_set.map(str::to_owned),
            });
            if starts_run {
                self.start_run();
            }
        }
    }

    fn end_tag(&mut self, tag: &str) {
        if self.fault.is_some() || VOID.contains(&tag) {
            return;
        }
        let Some(top) = self.open.last() else {
            return;
        };
        if top.tag != tag {
            self.unclosed(&format!("</{tag}>"));
            return;
        }
        let closed = self.open.pop().expect("the top was just read");
        let Some(start) = self.active.as_ref() else {
            return;
        };
        if closed.is_pin {
            let mut runs: Vec<Run> = self
                .runs
                .iter()
                .filter_map(|run| {
                    let text = run.text.trim();
                    (!text.is_empty()).then(|| Run {
                        font: run.font,
                        text: text.to_owned(),
                        features: run.features.clone(),
                    })
                })
                .collect();
            if runs.is_empty() {
                runs.push(Run {
                    font: RunFont::Senior,
                    text: String::new(),
                    features: Vec::new(),
                });
            }
            let whole: String = self.runs.iter().map(|run| run.text.as_str()).collect();
            self.cells.push(Cell {
                text: whole.trim().to_owned(),
                expect: start.expect.clone(),
                line: start.line,
                stylistic_set: start.stylistic_set.clone(),
                runs,
                pending: start.pending.clone(),
            });
            self.active = None;
            self.runs.clear();
        } else if closed.junior || closed.stylistic_set.is_some_and(|sets| !sets.is_empty()) {
            self.start_run();
        }
    }

    fn data(&mut self, text: &str) {
        if self.active.is_some()
            && let Some(run) = self.runs.last_mut()
        {
            run.text.push_str(text);
        }
    }
}

/// The pins of one page's HTML, `page` being its name in messages, in document order, leaving out each element whose expect attribute is empty or whitespace. A page the scanner or the collector refuses is an error naming the page and the line.
pub fn collect_pins(page: &str, html_text: &str) -> Result<Vec<Pin>, String> {
    let mut collector = Collector::default();
    let scanned = html::tokenize(html_text, &mut collector);
    // A fault of the collector's comes before the place the scanner stopped at.
    if collector.fault.is_none() {
        scanned.map_err(|error| format!("{page}:{}: {}", error.line, error.message))?;
        collector.unclosed("the page ends");
    }
    if let Some((line, message)) = collector.fault {
        return Err(format!("{page}:{line}: {message}"));
    }
    Ok(collector
        .cells
        .into_iter()
        .filter(|cell| !cell.expect.trim().is_empty())
        .map(|cell| Pin {
            page: page.to_owned(),
            line: cell.line,
            text: cell.text,
            features: stylistic_set_features(cell.stylistic_set.as_deref()),
            expect: cell.expect,
            runs: cell.runs,
            pending: cell.pending,
        })
        .collect())
}

/// The pins of each page under `root`, page by page.
pub fn read_pins(root: &Path, pages: &[String]) -> Result<Vec<Pin>, String> {
    let mut pins = Vec::new();
    for page in pages {
        let text = html::read_page(&root.join(page))?;
        pins.extend(collect_pins(page, &text)?);
    }
    Ok(pins)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn runs_of(inner: &str) -> Vec<Run> {
        let html = format!(
            "<span data-expect=\"x\"><span data-stylistic-set=\"10\">{inner}</span></span>"
        );
        let pins = collect_pins("page.html", &html).expect("the page scans");
        assert_eq!(pins.len(), 1);
        pins[0].runs.clone()
    }

    fn run(font: RunFont, text: &str, features: &[&str]) -> Run {
        Run {
            font,
            text: text.to_owned(),
            features: features
                .iter()
                .map(|feature| (*feature).to_owned())
                .collect(),
        }
    }

    /// A nested run keeps the stylistic sets of the descendants still open around it.
    #[test]
    fn nested_runs_keep_the_enclosing_sets() {
        use RunFont::{Junior, Senior};
        assert_eq!(
            runs_of("A<span class=\"force-junior\">B</span>C"),
            [
                run(Senior, "A", &["ss10"]),
                run(Junior, "B", &["ss10"]),
                run(Senior, "C", &["ss10"]),
            ]
        );
        assert_eq!(
            runs_of("A<span data-stylistic-set=\"02\">B</span>C"),
            [
                run(Senior, "A", &["ss10"]),
                run(Senior, "B", &["ss10", "ss02"]),
                run(Senior, "C", &["ss10"]),
            ]
        );
        assert_eq!(
            runs_of("A<span class=\"force-junior\" data-stylistic-set=\"02\">B</span>C"),
            [
                run(Senior, "A", &["ss10"]),
                run(Junior, "B", &["ss10", "ss02"]),
                run(Senior, "C", &["ss10"]),
            ]
        );
    }

    #[test]
    fn a_pin_carries_its_pending_reason_and_its_own_stylistic_set() {
        let html = "<td data-expect=\"·May | ·Tea\" data-stylistic-set=\"03\" data-expect-pending=\"why\">\u{e665}\u{e652}</td><dd data-expect=\"\">x</dd>";
        let pins = collect_pins("page.html", html).expect("the page scans");
        assert_eq!(pins.len(), 1);
        let pin = &pins[0];
        assert_eq!(
            (pin.source(), pin.pending.as_deref(), pin.features.clone()),
            (
                "page.html:1".to_owned(),
                Some("why"),
                vec!["ss03".to_owned()]
            )
        );
        let grammar = Grammar::embedded().expect("the embedded map reads");
        let runs = pin
            .runs_with_tokens(&grammar)
            .expect("the pin fits its text");
        assert_eq!(runs.len(), 1);
        assert_eq!(runs[0].run.features, ["ss03"]);
        let bases: Vec<&str> = runs[0]
            .tokens
            .iter()
            .map(|token| token.base.as_str())
            .collect();
        assert_eq!(bases, ["qsMay", "qsTea"]);
    }

    #[test]
    fn a_token_across_runs_is_refused() {
        let grammar = Grammar::embedded().expect("the embedded map reads");
        let pins = collect_pins(
            "page.html",
            "<span data-expect=\"·Day+Utter\">\u{e653}<span class=\"force-junior\">\u{e67a}</span></span>",
        )
        .expect("the page scans");
        let error = pins[0]
            .runs_with_tokens(&grammar)
            .expect_err("a straddling token");
        assert!(
            error.contains("straddles run boundary at char 1"),
            "{error}"
        );
    }

    /// What would leave a pin unread refuses the page, at the line of the element at fault.
    #[test]
    fn a_pin_that_would_go_unread_is_refused_with_its_line() {
        for (html, message) in [
            (
                "\n<td data-expect=\"·Pea\">\n<span>a</td><td data-expect=\"·Tea\">b</td>",
                "2: the pin holds a <span> that is not closed before </td>",
            ),
            (
                "<p>\n<span data-expect=\"·Pea\">a</p>\n<span data-expect=\"·Tea\">b</span>",
                "2: the pin's <span> is not closed before </p>",
            ),
            (
                "<tr><td data-expect=\"·Pea\">a<td data-expect=\"·Tea\">b</td></tr>",
                "1: the pin's <td> is not closed before </tr>",
            ),
            (
                "<span data-expect=\"·Pea\">a",
                "1: the pin's <span> is not closed before the page ends",
            ),
            (
                "<p>\n<b data-expect=\"·Pea\">a</b></p>",
                "2: data-expect on a <b>, where no pin is read; put it on a <td>, <span> or <dd>",
            ),
            (
                "<p data-expect-pending=\"why\">a</p>",
                "1: data-expect-pending on a <p>, where no pin is read; put it on a <td>, <span> or <dd>",
            ),
            (
                "<span data-expects=\"·Pea\">a</span>&bogus;",
                "1: the attribute data-expects is not one a pin has: data-expect, data-expect-noncanonically and data-expect-pending are",
            ),
            (
                "<span data-expect=\"·Pea\">a<i data-expect-pendin=\"why\"></i></span>",
                "1: the attribute data-expect-pendin is not one a pin has: data-expect, data-expect-noncanonically and data-expect-pending are",
            ),
        ] {
            assert_eq!(
                collect_pins("page.html", html),
                Err(format!("page.html:{message}")),
                "{html:?}"
            );
        }
    }

    /// An element with no end tag leaves the pin around it whole, and the pins after it read.
    #[test]
    fn a_pin_may_hold_any_element_with_no_end_tag() {
        for tag in [
            "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
            "track", "wbr",
        ] {
            let html =
                format!("<td data-expect=\"·Pea\">a<{tag}>b</td><td data-expect=\"·Tea\">c</td>");
            let pins = collect_pins("page.html", &html).expect(tag);
            let texts: Vec<&str> = pins.iter().map(|pin| pin.text.as_str()).collect();
            assert_eq!(texts, ["ab", "c"], "{tag}");
        }
    }

    /// Elements other than runs, and ones with no end tag, may sit inside a pin.
    #[test]
    fn a_pin_may_hold_other_elements() {
        let pins = collect_pins(
            "page.html",
            "<td data-expect=\"·Pea\"><b>a</b><br>b<br/></td><td data-expect=\"·Tea\">c</td>",
        )
        .expect("the page scans");
        let texts: Vec<&str> = pins.iter().map(|pin| pin.text.as_str()).collect();
        assert_eq!(texts, ["ab", "c"]);
    }

    /// A page the scanner refuses is an error naming the page and the line.
    #[test]
    fn a_page_the_scanner_refuses_names_its_line() {
        assert_eq!(
            collect_pins(
                "page.html",
                "<p>\n<span data-expect=\"·Pea\">&bogus;</span>"
            ),
            Err(
                "page.html:2: a character reference this scanner does not read: &bogus;".to_owned()
            )
        );
    }

    /// The pins of `html`'s markup page, read from disk: the two outside the comment, at their lines, with the stylistic set of the second.
    #[test]
    fn pins_read_from_a_page_keep_their_lines() {
        let root = crate::html::tests::markup_page("markup-pins");
        let pins = read_pins(&root, &["page.html".to_owned()]).expect("the page reads");
        let found: Vec<(usize, &str, &str)> = pins
            .iter()
            .map(|pin| (pin.line, pin.expect.as_str(), pin.text.as_str()))
            .collect();
        assert_eq!(found, [(3, "·Pea", "a"), (5, "·May", "c\nd")]);
        assert_eq!(pins[1].features, ["ss03"]);
        assert!(read_pins(&root, &["absent.html".to_owned()]).is_err());
    }
}
