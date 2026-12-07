//! File reading as Python's `Path.read_text()` does it: strict UTF-8 with `UnicodeDecodeError`'s text on a bad byte, universal newlines (`\r\n` and a lone `\r` read as `\n`), and `OSError`'s `[Errno N] …: 'path'` text when the file cannot be opened.

use std::io::ErrorKind;
use std::path::Path;

use crate::pyvalue::{PyErr, str_repr};

/// `Path.read_text()`, with `label` as `str(path)`.
pub fn read_text(path: &Path, label: &str) -> Result<String, PyErr> {
    let bytes = std::fs::read(path).map_err(|error| os_error(&error, label))?;
    let text = decode_utf8(&bytes)?;
    Ok(universal_newlines(&text))
}

/// The `OSError` text Python prints for a failed open of `label`.
pub fn os_error(error: &std::io::Error, label: &str) -> PyErr {
    let (kind, errno, reason) = match error.kind() {
        ErrorKind::NotFound => ("FileNotFoundError", 2, "No such file or directory"),
        ErrorKind::PermissionDenied => ("PermissionError", 13, "Permission denied"),
        ErrorKind::IsADirectory => ("IsADirectoryError", 21, "Is a directory"),
        _ => (
            "OSError",
            error.raw_os_error().unwrap_or(5),
            "Input/output error",
        ),
    };
    PyErr::new(
        kind,
        format!("[Errno {errno}] {reason}: {}", str_repr(label)),
    )
}

/// Strict UTF-8 decoding with CPython's `UnicodeDecodeError` text.
pub fn decode_utf8(bytes: &[u8]) -> Result<String, PyErr> {
    match std::str::from_utf8(bytes) {
        Ok(text) => Ok(text.to_string()),
        Err(error) => {
            let start = error.valid_up_to();
            let lead = bytes[start];
            let (length, reason) = match error.error_len() {
                None => (bytes.len() - start, "unexpected end of data"),
                Some(length) => {
                    let valid_lead = (0xC2..=0xF4).contains(&lead);
                    (
                        length,
                        if valid_lead {
                            "invalid continuation byte"
                        } else {
                            "invalid start byte"
                        },
                    )
                }
            };
            let message = if length == 1 {
                format!(
                    "'utf-8' codec can't decode byte 0x{lead:02x} in position {start}: {reason}"
                )
            } else {
                format!(
                    "'utf-8' codec can't decode bytes in position {start}-{}: {reason}",
                    start + length - 1
                )
            };
            Err(PyErr::new("UnicodeDecodeError", message))
        }
    }
}

/// Translates `\r\n` and a lone `\r` to `\n`.
pub fn universal_newlines(text: &str) -> String {
    if !text.contains('\r') {
        return text.to_string();
    }
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\r' {
            if chars.peek() == Some(&'\n') {
                chars.next();
            }
            out.push('\n');
        } else {
            out.push(ch);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decode_errors_follow_cpython() {
        assert_eq!(
            decode_utf8(b"ab\xff").unwrap_err().message,
            "'utf-8' codec can't decode byte 0xff in position 2: invalid start byte"
        );
        assert_eq!(
            decode_utf8(b"\xe2\x28\xa1").unwrap_err().message,
            "'utf-8' codec can't decode byte 0xe2 in position 0: invalid continuation byte"
        );
        assert_eq!(
            decode_utf8(b"\xf0\x9f\x98").unwrap_err().message,
            "'utf-8' codec can't decode bytes in position 0-2: unexpected end of data"
        );
        assert_eq!(
            decode_utf8(b"\xf0\x9f\x28").unwrap_err().message,
            "'utf-8' codec can't decode bytes in position 0-1: invalid continuation byte"
        );
    }

    #[test]
    fn newlines_are_universal() {
        assert_eq!(universal_newlines("a\r\nb\rc\n"), "a\nb\nc\n");
    }
}
