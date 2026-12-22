//! Reads a windows head file (`table.windows_head_file`) whole into its unpacked bytes: one gzip member (RFC 1952) as this crate's windows writer writes it ([`crate::windows_parts`]) and `gzip.GzipFile(filename="", mtime=0)` would: a ten-byte header with no flag set, a deflate stream and an eight-byte trailer.
//!
//! The header must carry the gzip magic, the deflate method and no flag: the writer sets none, so a name, a comment, an extra field or a header CRC is refused rather than skipped. The deflate stream is inflated by `miniz_oxide`, and the trailer's CRC-32 and length, modulo 2^32, must be the unpacked bytes'. Anything else refuses the file: an empty file, a truncated member, a stream that does not inflate, and any byte after the trailer, a second member among them.
//!
//! The sweep crate reads gzip files of its own with a reader of the same shape (`engine/sweep-rs/src/gzip.rs`), which also takes the optional header fields and several members; the two crates share no source, because the sweep crate's sources are in the review corpus's stamp (`fingerprint.review_code_paths`), so moving its reader would make every corpus stale.

use miniz_oxide::inflate::TINFLStatus;
use miniz_oxide::inflate::core::{DecompressorOxide, decompress, inflate_flags};

/// The fixed header's length and the trailer's (RFC 1952, 2.3).
const HEADER: usize = 10;
const TRAILER: usize = 8;

/// The most bytes one byte of deflate stream can unpack to (RFC 1951's longest match from a two-bit code, about 1032 to 1), which caps the buffer the trailer's recorded length reserves up front: the length is read before the stream is checked, so a damaged trailer must not reserve more than the stream could hold.
const DEFLATE_RATIO: usize = 1032;

/// The unpacked bytes of one gzip member, as the module docstring describes.
pub fn gunzip(packed: &[u8]) -> Result<Vec<u8>, String> {
    if packed.is_empty() {
        return Err("an empty file is not gzip".to_owned());
    }
    let Some(header) = packed.get(..HEADER) else {
        return Err("the gzip member ends inside its header".to_owned());
    };
    if header[0] != 0x1F || header[1] != 0x8B {
        return Err("not gzip: the magic bytes are not 1f 8b".to_owned());
    }
    if header[2] != 8 {
        return Err(format!(
            "the gzip member's compression method is {}, not deflate",
            header[2]
        ));
    }
    if header[3] != 0 {
        return Err(format!(
            "the gzip member's header sets the flags {:#04x}, where the writer sets none",
            header[3]
        ));
    }
    let Some(stream_end) = packed
        .len()
        .checked_sub(TRAILER)
        .filter(|end| *end >= HEADER)
    else {
        return Err("the gzip member ends before its trailer".to_owned());
    };
    let trailer = &packed[stream_end..];
    let crc = u32::from_le_bytes([trailer[0], trailer[1], trailer[2], trailer[3]]);
    let length = u32::from_le_bytes([trailer[4], trailer[5], trailer[6], trailer[7]]);
    let stream = &packed[HEADER..stream_end];
    let hint = usize::try_from(length)
        .unwrap_or(0)
        .min(packed.len().saturating_mul(DEFLATE_RATIO));
    let (bytes, read) = inflate(stream, hint)?;
    if read != stream.len() {
        return Err(format!(
            "{} bytes follow the gzip member's deflate stream before its trailer, where the writer writes one member and nothing after it",
            stream.len() - read
        ));
    }
    if crc32(&bytes) != crc {
        return Err("the gzip member's CRC-32 is not its trailer's".to_owned());
    }
    // The trailer records the length modulo 2^32, so the comparison truncates on purpose.
    if bytes.len() as u32 != length {
        return Err("the gzip member's length is not its trailer's".to_owned());
    }
    Ok(bytes)
}

/// Inflates the deflate stream at the start of `stream` and returns its bytes and how many bytes of `stream` it took. `hint` is the expected length, which sizes the first buffer.
fn inflate(stream: &[u8], hint: usize) -> Result<(Vec<u8>, usize), String> {
    let flags = inflate_flags::TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF;
    let mut out = vec![0u8; hint.max(1 << 16)];
    let mut state = Box::<DecompressorOxide>::default();
    let mut read = 0;
    let mut written = 0;
    loop {
        let (status, taken, made) =
            decompress(&mut state, &stream[read..], &mut out, written, flags);
        read += taken;
        written += made;
        match status {
            TINFLStatus::Done => {
                out.truncate(written);
                return Ok((out, read));
            }
            TINFLStatus::HasMoreOutput => {
                let grown = out.len().saturating_mul(2);
                out.resize(grown, 0);
            }
            TINFLStatus::FailedCannotMakeProgress | TINFLStatus::NeedsMoreInput => {
                return Err("the gzip member's deflate stream is truncated".to_owned());
            }
            other => {
                return Err(format!(
                    "the gzip member's deflate stream does not inflate ({other:?})"
                ));
            }
        }
    }
}

/// The CRC-32 tables of the reflected polynomial `0xEDB88320`, eight of them so [`crc32`] folds eight bytes a step: table `k` maps a byte to its CRC after `k` more zero bytes.
const fn crc_tables() -> [[u32; 256]; 8] {
    let mut tables = [[0u32; 256]; 8];
    let mut byte = 0;
    while byte < 256 {
        let mut crc = byte as u32;
        let mut bit = 0;
        while bit < 8 {
            crc = if crc & 1 == 0 {
                crc >> 1
            } else {
                0xEDB8_8320 ^ (crc >> 1)
            };
            bit += 1;
        }
        tables[0][byte] = crc;
        byte += 1;
    }
    let mut byte = 0;
    while byte < 256 {
        let mut crc = tables[0][byte];
        let mut table = 1;
        while table < 8 {
            crc = tables[0][(crc & 0xFF) as usize] ^ (crc >> 8);
            tables[table][byte] = crc;
            table += 1;
        }
        byte += 1;
    }
    tables
}

static CRC_TABLES: [[u32; 256]; 8] = crc_tables();

/// The CRC-32 gzip's trailer records (ISO 3309, as zlib's `crc32` computes it).
pub fn crc32(bytes: &[u8]) -> u32 {
    let mut crc = !0u32;
    let (chunks, remainder) = bytes.as_chunks::<8>();
    for chunk in chunks {
        let low = u32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]) ^ crc;
        let high = u32::from_le_bytes([chunk[4], chunk[5], chunk[6], chunk[7]]);
        crc = CRC_TABLES[7][(low & 0xFF) as usize]
            ^ CRC_TABLES[6][((low >> 8) & 0xFF) as usize]
            ^ CRC_TABLES[5][((low >> 16) & 0xFF) as usize]
            ^ CRC_TABLES[4][(low >> 24) as usize]
            ^ CRC_TABLES[3][(high & 0xFF) as usize]
            ^ CRC_TABLES[2][((high >> 8) & 0xFF) as usize]
            ^ CRC_TABLES[1][((high >> 16) & 0xFF) as usize]
            ^ CRC_TABLES[0][(high >> 24) as usize];
    }
    for byte in remainder {
        crc = CRC_TABLES[0][((crc ^ u32::from(*byte)) & 0xFF) as usize] ^ (crc >> 8);
    }
    !crc
}

/// `bytes` gzipped as one member with no flag and no time, as the windows writer frames it, for the tests that write head files.
#[cfg(test)]
pub fn pack(bytes: &[u8]) -> Vec<u8> {
    let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    member.extend(miniz_oxide::deflate::compress_to_vec(bytes, 1));
    member.extend_from_slice(&crc32(bytes).to_le_bytes());
    member.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    member
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_crc_is_zlib_s() {
        assert_eq!(crc32(b""), 0);
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
        let long: Vec<u8> = (0..1000u32).map(|n| (n * 7 % 251) as u8).collect();
        let mut slow = !0u32;
        for byte in &long {
            slow = CRC_TABLES[0][((slow ^ u32::from(*byte)) & 0xFF) as usize] ^ (slow >> 8);
        }
        assert_eq!(crc32(&long), !slow);
    }

    #[test]
    fn a_member_unpacks_to_its_bytes() {
        let line = b"# ams-windows/3\t{\"config\":\"default\"}\n".repeat(5000);
        assert_eq!(gunzip(&pack(&line)), Ok(line));
        assert_eq!(gunzip(&pack(b"")), Ok(Vec::new()));
    }

    /// The writer sets no flag and writes one member, so every departure from that is refused by name, as is a damaged member.
    #[test]
    fn a_member_the_writer_never_writes_is_refused() {
        let good = pack(b"a head line\n");
        let refusal = |bytes: &[u8]| gunzip(bytes).expect_err("refused");
        assert_eq!(refusal(b""), "an empty file is not gzip");
        assert_eq!(
            refusal(&good[..5]),
            "the gzip member ends inside its header"
        );
        assert_eq!(
            refusal(&good[..12]),
            "the gzip member ends before its trailer"
        );
        let mut magic = good.clone();
        magic[0] = 0;
        assert_eq!(refusal(&magic), "not gzip: the magic bytes are not 1f 8b");
        let mut method = good.clone();
        method[2] = 7;
        assert!(refusal(&method).contains("compression method is 7"));
        let mut named = good.clone();
        named[3] = 0x08;
        assert!(refusal(&named).contains("sets the flags 0x08"));
        let mut crc = good.clone();
        let at = crc.len() - 8;
        crc[at] ^= 1;
        assert_eq!(
            refusal(&crc),
            "the gzip member's CRC-32 is not its trailer's"
        );
        let mut length = good.clone();
        let at = length.len() - 1;
        length[at] ^= 1;
        assert_eq!(
            refusal(&length),
            "the gzip member's length is not its trailer's"
        );
        let mut two = good.clone();
        two.extend_from_slice(&good);
        assert!(refusal(&two).contains("follow the gzip member's deflate stream"));
        let mut cut = good[..good.len() - 8].to_vec();
        cut.truncate(cut.len() - 2);
        cut.extend_from_slice(&good[good.len() - 8..]);
        assert!(refusal(&cut).contains("deflate stream"));
    }
}
