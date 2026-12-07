//! A code point as the command line writes it ([`Codepoint::parse`]) and as a report or a message writes it back ([`Codepoint::hex4`]).

/// A code point as hexadecimal digits: uppercase, with no leading zero but a lone `0` for zero. It holds any number of digits, so a value past every registry's code points still reads, and the tokenizer refuses it by name.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Codepoint {
    digits: String,
}

impl Codepoint {
    /// The code point `text` spells: one or more ASCII hexadecimal digits, in either case, after an optional `U+` or `0x` prefix, itself in either case. Anything else, a sign, whitespace or an underscore among it, is `None`.
    pub fn parse(text: &str) -> Option<Self> {
        let digits = ["U+", "u+", "0x", "0X"]
            .iter()
            .find_map(|prefix| text.strip_prefix(prefix))
            .unwrap_or(text);
        if digits.is_empty() || !digits.bytes().all(|byte| byte.is_ascii_hexdigit()) {
            return None;
        }
        let trimmed = digits.trim_start_matches('0').to_ascii_uppercase();
        Some(Self {
            digits: if trimmed.is_empty() {
                "0".to_owned()
            } else {
                trimmed
            },
        })
    }

    /// A registered code point, which is never negative.
    pub fn of(value: i64) -> Self {
        Self {
            digits: format!("{:X}", value.max(0)),
        }
    }

    /// The code point's value where it fits an `i64`.
    pub fn value(&self) -> Option<i64> {
        if self.digits.len() > 16 {
            return None;
        }
        i64::try_from(u64::from_str_radix(&self.digits, 16).ok()?).ok()
    }

    /// The code point as uppercase hexadecimal of at least four digits, zero-padded.
    pub fn hex4(&self) -> String {
        format!("{:0>4}", self.digits)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(text: &str) -> Option<String> {
        Codepoint::parse(text).map(|codepoint| codepoint.hex4())
    }

    /// A code point is hexadecimal digits in either case after an optional `U+` or `0x`; a sign, whitespace, an underscore, a second prefix, a digit of another script or an empty field is not one.
    #[test]
    fn a_code_point_is_hexadecimal_digits_after_an_optional_prefix() {
        for (text, expected) in [
            ("E650", "E650"),
            ("e650", "E650"),
            ("U+E650", "E650"),
            ("u+e650", "E650"),
            ("0xE650", "E650"),
            ("0XE650", "E650"),
            ("B7", "00B7"),
            ("0", "0000"),
            ("000E650", "E650"),
            ("FFFFFFFFFFFFFFFFFFFF", "FFFFFFFFFFFFFFFFFFFF"),
        ] {
            assert_eq!(read(text).as_deref(), Some(expected), "{text:?}");
        }
        for text in [
            "", "U+", "0x", "-1", "+E650", " E650", "E650 ", "E6_50", "0x0xE650", "U+0xE650",
            "qsMay", "\u{663}", "E65G",
        ] {
            assert_eq!(read(text), None, "{text:?}");
        }
    }

    /// The value is the code point's where it fits an `i64`, and nothing for one past the range.
    #[test]
    fn a_value_is_the_code_points_where_it_fits() {
        assert_eq!(
            Codepoint::parse("E650").and_then(|c| c.value()),
            Some(0xE650)
        );
        assert_eq!(
            Codepoint::parse("7FFFFFFFFFFFFFFF").and_then(|c| c.value()),
            Some(i64::MAX)
        );
        assert_eq!(
            Codepoint::parse("8000000000000000").and_then(|c| c.value()),
            None
        );
        assert_eq!(
            Codepoint::of(0xB7),
            Codepoint::parse("b7").expect("a code point")
        );
    }
}
