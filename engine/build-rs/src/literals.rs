//! How the command line's literals read: a hexadecimal integer ([`HexInt::parse`]), the whitespace around a sequence position ([`strip`]), an integer in a message or a report ([`HexInt::hex4`]), a quoted argument in a message ([`repr`]), and a decimal digit of any script ([`decimal_value`]). Each follows the Python built-in its documentation names, CPython 3.15.2's over Unicode 17.0.0, so the grammar the subcommands read is that of `int(text, 16)`, `str.strip`, `f"{value:04X}"`, `repr` and the regular expression `\d`.
//!
//! One gap remains: `repr` escapes every unassigned code point, and [`repr`] escapes only the noncharacters among them, beside the control, format, separator and private-use characters it lists.

/// The first code point of each run of ten decimal digits outside ASCII: every character Unicode 17.0.0 puts in the category `Nd`, which Python's `str.isdecimal`, `\d` and `int` read as a digit, is one of these plus its value. CPython 3.15.2's `unicodedata` lists the runs, and each holds the digits 0 to 9 in order.
const DECIMAL_ZEROS: [u32; 76] = [
    0x660, 0x6F0, 0x7C0, 0x966, 0x9E6, 0xA66, 0xAE6, 0xB66, 0xBE6, 0xC66, 0xCE6, 0xD66, 0xDE6,
    0xE50, 0xED0, 0xF20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80, 0x1A90, 0x1B50,
    0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0, 0xAA50, 0xABF0, 0xFF10,
    0x104A0, 0x10D30, 0x10D40, 0x11066, 0x110F0, 0x11136, 0x111D0, 0x112F0, 0x11450, 0x114D0,
    0x11650, 0x116C0, 0x116D0, 0x116DA, 0x11730, 0x118E0, 0x11950, 0x11BF0, 0x11C50, 0x11D50,
    0x11DA0, 0x11DE0, 0x11F50, 0x16130, 0x16A60, 0x16AC0, 0x16B50, 0x16D70, 0x1CCF0, 0x1D7CE,
    0x1D7D8, 0x1D7E2, 0x1D7EC, 0x1D7F6, 0x1E140, 0x1E2F0, 0x1E4F0, 0x1E5F1, 0x1E950, 0x1FBF0,
];

/// The value of a decimal digit of any script, `0` to `9`, or `None` for a character that is not one ([`DECIMAL_ZEROS`]).
pub fn decimal_value(character: char) -> Option<u8> {
    if let Some(value) = character.to_digit(10) {
        return u8::try_from(value).ok();
    }
    let code = u32::from(character);
    DECIMAL_ZEROS
        .iter()
        .find(|zero| (**zero..**zero + 10).contains(&code))
        .and_then(|zero| u8::try_from(code - zero).ok())
}

/// Whether `int` skips this byte at either end of its text: the ASCII whitespace C's `isspace` names. `int` reads every other whitespace character as a space first ([`HexInt::parse`]).
fn ascii_space(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r')
}

/// Whether Python's `str.isspace` holds of the character: Unicode's whitespace, plus the four ASCII separators U+001C to U+001F, which Python counts and Rust's `char::is_whitespace` does not.
pub fn is_space(character: char) -> bool {
    character.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&character)
}

/// The text with the whitespace `str.strip` strips removed from both ends.
pub fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

/// An integer of any size, as `int(text, 16)` returns it: a sign and the uppercase hexadecimal digits of its magnitude, with no leading zero but a lone `0` for zero, which has no sign.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HexInt {
    negative: bool,
    digits: String,
}

impl HexInt {
    /// The integer `int(text, 16)` returns, or `None` where it raises `ValueError`. Every non-ASCII whitespace character reads as a space and every non-ASCII decimal digit as its ASCII digit ([`decimal_value`]); any other non-ASCII character, and DEL, refuse the text. The text is then: optional ASCII whitespace, an optional sign, an optional `0x` or `0X` with at most one underscore after it, one or more hexadecimal digits with single underscores between them, and optional ASCII whitespace.
    pub fn parse(text: &str) -> Option<Self> {
        let mut bytes: Vec<u8> = Vec::with_capacity(text.len());
        for character in text.chars() {
            if character.is_ascii() && character != '\u{7f}' {
                bytes.push(character as u8);
            } else if character.is_whitespace() {
                bytes.push(b' ');
            } else {
                bytes.push(b'0' + decimal_value(character)?);
            }
        }
        let mut at = 0;
        while at < bytes.len() && ascii_space(bytes[at]) {
            at += 1;
        }
        let mut negative = false;
        match bytes.get(at) {
            Some(b'+') => at += 1,
            Some(b'-') => {
                negative = true;
                at += 1;
            }
            _ => {}
        }
        if bytes.get(at) == Some(&b'0') && matches!(bytes.get(at + 1), Some(b'x' | b'X')) {
            at += 2;
            if bytes.get(at) == Some(&b'_') {
                at += 1;
            }
        }
        if bytes.get(at) == Some(&b'_') {
            return None;
        }
        let mut digits = String::new();
        let mut previous = 0u8;
        while let Some(&byte) = bytes.get(at) {
            if byte == b'_' {
                if previous == b'_' {
                    return None;
                }
            } else if byte.is_ascii_hexdigit() {
                digits.push(byte.to_ascii_uppercase() as char);
            } else {
                break;
            }
            previous = byte;
            at += 1;
        }
        if previous == b'_' || digits.is_empty() {
            return None;
        }
        while at < bytes.len() && ascii_space(bytes[at]) {
            at += 1;
        }
        if at != bytes.len() {
            return None;
        }
        let trimmed = digits.trim_start_matches('0');
        let digits = if trimmed.is_empty() {
            "0".to_owned()
        } else {
            trimmed.to_owned()
        };
        let negative = negative && digits != "0";
        Some(Self { negative, digits })
    }

    /// The integer `value`.
    pub fn of(value: i64) -> Self {
        Self {
            negative: value < 0,
            digits: format!("{:X}", value.unsigned_abs()),
        }
    }

    /// The integer's value where it fits an `i64`.
    pub fn value(&self) -> Option<i64> {
        if self.digits.len() > 16 {
            return None;
        }
        let magnitude = i128::from(u64::from_str_radix(&self.digits, 16).ok()?);
        i64::try_from(if self.negative { -magnitude } else { magnitude }).ok()
    }

    /// The integer as `f"{value:04X}"` writes it: uppercase hexadecimal, zero-padded to four characters counting a leading minus sign.
    pub fn hex4(&self) -> String {
        if self.negative {
            format!("-{:0>3}", self.digits)
        } else {
            format!("{:0>4}", self.digits)
        }
    }
}

/// The text quoted as Python's `repr` quotes a `str`: in single quotes, or in double quotes when it holds a single quote and no double quote; the quote and the backslash escaped; tab, newline and carriage return as `\t`, `\n` and `\r`; any other character `str.isprintable` refuses ([`printable`]) as `\xNN`, `\uNNNN` or `\UNNNNNNNN` in lowercase; and every other character as itself.
pub fn repr(text: &str) -> String {
    let quote = if text.contains('\'') && !text.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(text.len() + 2);
    out.push(quote);
    for character in text.chars() {
        match character {
            '\\' => out.push_str("\\\\"),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ if character == quote => {
                out.push('\\');
                out.push(character);
            }
            _ if printable(character) => out.push(character),
            _ => {
                let code = u32::from(character);
                if code <= 0xff {
                    out.push_str(&format!("\\x{code:02x}"));
                } else if code <= 0xffff {
                    out.push_str(&format!("\\u{code:04x}"));
                } else {
                    out.push_str(&format!("\\U{code:08x}"));
                }
            }
        }
    }
    out.push(quote);
    out
}

/// Whether `str.isprintable` holds of the character, as far as this module knows Unicode's categories: it fails for the control characters (Cc), the format characters (Cf) and private-use characters (Co) Unicode assigns, the separators (Zs, Zl, Zp) other than the ASCII space, and the noncharacters. Other unassigned code points read as printable here, where Python escapes them.
fn printable(character: char) -> bool {
    let code = u32::from(character);
    const UNPRINTABLE: &[(u32, u32)] = &[
        (0x00, 0x1f),
        (0x7f, 0xa0),
        (0xad, 0xad),
        (0x600, 0x605),
        (0x61c, 0x61c),
        (0x6dd, 0x6dd),
        (0x70f, 0x70f),
        (0x890, 0x891),
        (0x8e2, 0x8e2),
        (0x1680, 0x1680),
        (0x180e, 0x180e),
        (0x2000, 0x200f),
        (0x2028, 0x202f),
        (0x205f, 0x2064),
        (0x2066, 0x206f),
        (0x3000, 0x3000),
        (0xe000, 0xf8ff),
        (0xfdd0, 0xfdef),
        (0xfeff, 0xfeff),
        (0xfff9, 0xfffb),
        (0x110bd, 0x110bd),
        (0x110cd, 0x110cd),
        (0x13430, 0x1343f),
        (0x1bca0, 0x1bca3),
        (0x1d173, 0x1d17a),
        (0xe0001, 0xe0001),
        (0xe0020, 0xe007f),
        (0xf0000, 0x10ffff),
    ];
    if code & 0xfffe == 0xfffe {
        return false;
    }
    !UNPRINTABLE
        .iter()
        .any(|(first, last)| (*first..=*last).contains(&code))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(text: &str) -> Option<String> {
        HexInt::parse(text).map(|value| value.hex4())
    }

    /// `int(text, 16)` takes a sign, the `0x` prefix with one underscore after it, single underscores between digits, either case and whitespace at either end, Unicode's included, and refuses everything else; the answers here are CPython 3.15's.
    #[test]
    fn a_hexadecimal_integer_reads_as_python_reads_it() {
        for (text, expected) in [
            ("E650", Some("E650")),
            (" E650 ", Some("E650")),
            ("+E650", Some("E650")),
            ("-E650", Some("-E650")),
            ("0xE650", Some("E650")),
            ("0XE650", Some("E650")),
            ("0x_E650", Some("E650")),
            ("E6_50", Some("E650")),
            ("e650", Some("E650")),
            ("0", Some("0000")),
            ("-0", Some("0000")),
            ("0_0", Some("0000")),
            ("0b1", Some("00B1")),
            ("-0x_1", Some("-001")),
            ("\tE650\n", Some("E650")),
            ("\u{0b}E650\u{0c}", Some("E650")),
            ("\u{a0}E650\u{3000}", Some("E650")),
            ("E650\u{85}", Some("E650")),
            ("-10", Some("-010")),
            ("-1000", Some("-1000")),
            ("10FFFF", Some("10FFFF")),
            ("FFFFFFFFFFFFFFFFFFFFFFFF", Some("FFFFFFFFFFFFFFFFFFFFFFFF")),
            ("\u{663}", Some("0003")),
            ("\u{661}\u{662}", Some("0012")),
            ("-\u{663}", Some("-003")),
            ("\u{ff11}\u{1d7ce}", Some("0010")),
        ] {
            assert_eq!(read(text).as_deref(), expected, "{text:?}");
        }
        for text in [
            "0x__E650",
            "_E650",
            "E6__50",
            "E650_",
            "0x",
            "- 1",
            "+-1",
            "\u{1c}E650",
            "E650\u{0}",
            "E6\u{a0}50",
            "0x 1",
            "1_",
            "x1",
            "0x0x1",
            "",
            " ",
            "+_1",
            "0x1_",
            "\u{7f}E650",
            "qsMay",
            "\u{b2}",
            "\u{2160}",
        ] {
            assert_eq!(read(text), None, "{text:?}");
        }
    }

    /// A decimal digit of any script reads as its value, the first and last of a run alike, and a number that is not a decimal digit, a superscript or a numeral letter, reads as none.
    #[test]
    fn a_decimal_digit_of_any_script_reads_as_its_value() {
        for (character, value) in [
            ('7', 7),
            ('\u{660}', 0),
            ('\u{669}', 9),
            ('\u{116da}', 0),
            ('\u{116e3}', 9),
            ('\u{1fbf9}', 9),
        ] {
            assert_eq!(decimal_value(character), Some(value), "{character:?}");
        }
        for character in ['a', '\u{b2}', '\u{2160}', '\u{65f}', '\u{1fbfa}'] {
            assert_eq!(decimal_value(character), None, "{character:?}");
        }
    }

    /// The value is the integer's where it fits an `i64`: a code point, a negative number, and nothing for one past the range.
    #[test]
    fn a_value_is_the_integers_where_it_fits() {
        assert_eq!(
            HexInt::parse("E650").and_then(|value| value.value()),
            Some(0xE650)
        );
        assert_eq!(
            HexInt::parse("-1").and_then(|value| value.value()),
            Some(-1)
        );
        assert_eq!(
            HexInt::parse("7FFFFFFFFFFFFFFF").and_then(|value| value.value()),
            Some(i64::MAX)
        );
        assert_eq!(
            HexInt::parse("-8000000000000000").and_then(|value| value.value()),
            Some(i64::MIN)
        );
        assert_eq!(
            HexInt::parse("8000000000000000").and_then(|value| value.value()),
            None
        );
        assert_eq!(HexInt::of(0xB7).hex4(), "00B7");
        assert_eq!(HexInt::of(-1), HexInt::parse("-1").expect("an integer"));
        assert_eq!(HexInt::of(0), HexInt::parse("-0").expect("an integer"));
    }

    /// `repr` picks the quote that needs no escape where it can, escapes the backslash, the three named controls and every character `str.isprintable` refuses, and keeps every other character, a letter outside ASCII or an emoji among them; the expected texts are CPython 3.15's.
    #[test]
    fn a_text_quotes_as_python_quotes_it() {
        assert_eq!(repr("a'b"), "\"a'b\"");
        assert_eq!(repr("a\"b"), "'a\"b'");
        assert_eq!(repr("a'b\"c"), "'a\\'b\"c'");
        assert_eq!(repr("\\"), "'\\\\'");
        assert_eq!(
            repr(
                "\t\n\r\u{0}\u{1f}\u{7f}\u{80}\u{9f}\u{a0}\u{ad}\u{200c}\u{e650}\u{f0000}\u{1f600}é\u{2028}\u{fffe}\u{e0001}\u{10ffff}"
            ),
            "'\\t\\n\\r\\x00\\x1f\\x7f\\x80\\x9f\\xa0\\xad\\u200c\\ue650\\U000f0000\u{1f600}é\\u2028\\ufffe\\U000e0001\\U0010ffff'"
        );
    }

    /// `str.strip` strips Unicode's whitespace and the four ASCII separators, and nothing else.
    #[test]
    fn strip_strips_what_python_strips() {
        assert_eq!(strip(" \u{1c}\u{1f}ab\u{85} "), "ab");
        assert_eq!(strip("\u{200b}ab"), "\u{200b}ab");
    }
}
