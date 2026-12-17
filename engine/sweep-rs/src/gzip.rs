//! Reads a gzip file (RFC 1952) into its unpacked bytes, whole ([`gunzip`]) for the table diff's inputs ([`crate::table_diff`]), the snapshot's tables and certificates and a build's windows head file, or as a stream ([`Reader`]) for a windows output's parts, which unpack to gigabytes ([`crate::windows`]); and writes one ([`pack_best`]) for the snapshot's tables ([`crate::snapshot`]), and one at the default level ([`pack`]) for the store the accept keeps ([`crate::accept_apply`]).
//!
//! A file is one or more members back to back, as Python's `gzip` reads them. A member is a ten-byte header, the optional fields its flags name, a deflate stream and an eight-byte trailer. The header must carry the gzip magic, the deflate method and no reserved flag bit; an extra field, a name and a comment are skipped, and a header CRC is checked, as Python's reader checks it. The deflate stream is inflated by `miniz_oxide`, and the trailer's CRC-32 and length, modulo 2^32, must be the unpacked member's. Anything else refuses the file: an empty file, bytes after the last member, zero padding among them, a truncated member and a stream that does not inflate. Each member inflates into a buffer of its own, so a back-reference cannot reach into the member before it. The stream reads the same files and refuses the same ones, a damaged member when the read reaches it.
//!
//! [`pack_best`] frames one member as Python's `gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0)` frames it: no name, a zero time, the extra flags byte of the best compression and the unknown system. Its deflate stream is `miniz_oxide`'s at level 9, whose bytes are not zlib's: Python's packs the same content into other bytes. The snapshot's record and digest rest on the unpacked content, never on the packed bytes, so the two read as the same snapshot. [`pack`] frames one as `gzip.compress(bytes, compresslevel=6, mtime=0)` frames it, the extra flags byte of a middle level, and packs it with `miniz_oxide` at level 6, so its packed bytes too differ from Python's and its unpacked bytes are the same.

use std::io::Read;

use miniz_oxide::inflate::TINFLStatus;
use miniz_oxide::inflate::core::{DecompressorOxide, decompress, inflate_flags};

/// The header flags (RFC 1952, 2.3.1).
const FLAG_HEADER_CRC: u8 = 0x02;
const FLAG_EXTRA: u8 = 0x04;
const FLAG_NAME: u8 = 0x08;
const FLAG_COMMENT: u8 = 0x10;
const FLAG_RESERVED: u8 = 0xE0;

/// The most bytes one byte of deflate stream can unpack to (RFC 1951's longest match from a two-bit code, about 1032 to 1), which caps the buffer the last member's recorded length reserves up front: the length is read before the stream is checked, so a damaged trailer must not reserve more than the stream could hold.
const DEFLATE_RATIO: usize = 1032;

/// The unpacked bytes of a whole gzip file, as the module docstring describes.
pub fn gunzip(packed: &[u8]) -> Result<Vec<u8>, String> {
    if packed.is_empty() {
        return Err("an empty file is not gzip".to_owned());
    }
    let mut unpacked: Vec<u8> = Vec::new();
    let mut at = 0;
    while at < packed.len() {
        let member = &packed[at..];
        let header = header_length(member)?;
        let hint = if at == 0 { last_length(packed) } else { 0 };
        let (bytes, read) = inflate_member(&member[header..], hint)?;
        let trailer = header + read;
        let Some(fields) = member.get(trailer..trailer + 8) else {
            return Err("a gzip member ends before its trailer".to_owned());
        };
        let crc = u32::from_le_bytes([fields[0], fields[1], fields[2], fields[3]]);
        let length = u32::from_le_bytes([fields[4], fields[5], fields[6], fields[7]]);
        if crc32(&bytes) != crc {
            return Err("a gzip member's CRC-32 is not its trailer's".to_owned());
        }
        // The trailer records the length modulo 2^32, so the comparison truncates on purpose.
        if bytes.len() as u32 != length {
            return Err("a gzip member's length is not its trailer's".to_owned());
        }
        if unpacked.is_empty() {
            unpacked = bytes;
        } else {
            unpacked.extend_from_slice(&bytes);
        }
        at += trailer + 8;
    }
    Ok(unpacked)
}

/// The length the file's last trailer records, as a capacity hint for its first member, which is its only member in every file this crate reads.
fn last_length(packed: &[u8]) -> usize {
    let Some(tail) = packed.len().checked_sub(4).map(|start| &packed[start..]) else {
        return 0;
    };
    let length = u32::from_le_bytes([tail[0], tail[1], tail[2], tail[3]]);
    usize::try_from(length)
        .unwrap_or(0)
        .min(packed.len().saturating_mul(DEFLATE_RATIO))
}

/// The length of the member header at the start of `member`, its optional fields included.
fn header_length(member: &[u8]) -> Result<usize, String> {
    let Some(fixed) = member.get(..10) else {
        return Err("a gzip member ends inside its header".to_owned());
    };
    if fixed[0] != 0x1F || fixed[1] != 0x8B {
        return Err("not gzip: the magic bytes are not 1f 8b".to_owned());
    }
    if fixed[2] != 8 {
        return Err(format!(
            "a gzip member's compression method is {}, not deflate",
            fixed[2]
        ));
    }
    let flags = fixed[3];
    if flags & FLAG_RESERVED != 0 {
        return Err("a gzip member's header sets a reserved flag".to_owned());
    }
    let mut at = 10;
    if flags & FLAG_EXTRA != 0 {
        let Some(size) = member.get(at..at + 2) else {
            return Err("a gzip member ends inside its extra field".to_owned());
        };
        at += 2 + usize::from(u16::from_le_bytes([size[0], size[1]]));
    }
    for flag in [FLAG_NAME, FLAG_COMMENT] {
        if flags & flag != 0 {
            let Some(end) = member
                .get(at..)
                .and_then(|rest| rest.iter().position(|byte| *byte == 0))
            else {
                return Err("a gzip member ends inside its name or comment".to_owned());
            };
            at += end + 1;
        }
    }
    if flags & FLAG_HEADER_CRC != 0 {
        let (Some(covered), Some(recorded)) = (member.get(..at), member.get(at..at + 2)) else {
            return Err("a gzip member ends inside its header CRC".to_owned());
        };
        // The header CRC is the low half of the header's CRC-32 (RFC 1952, 2.3.1).
        if crc32(covered) as u16 != u16::from_le_bytes([recorded[0], recorded[1]]) {
            return Err("a gzip member's header CRC is not its header's".to_owned());
        }
        at += 2;
    }
    if at > member.len() {
        return Err("a gzip member ends inside its header".to_owned());
    }
    Ok(at)
}

/// Inflates the deflate stream at the start of `stream` and returns its bytes and how many bytes of `stream` it took. `hint` is the expected length, which sizes the first buffer.
fn inflate_member(stream: &[u8], hint: usize) -> Result<(Vec<u8>, usize), String> {
    let flags = inflate_flags::TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF;
    let mut out = vec![0u8; hint.max(stream.len().saturating_mul(4)).max(1 << 16)];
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
                return Err("a gzip member's deflate stream is truncated".to_owned());
            }
            other => {
                return Err(format!(
                    "a gzip member's deflate stream does not inflate ({other:?})"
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
    crc32_update(0, bytes)
}

/// The CRC-32 of the bytes `crc` is the CRC-32 of followed by `bytes`, as zlib's `crc32(crc, bytes)` continues one.
pub fn crc32_update(crc: u32, bytes: &[u8]) -> u32 {
    let mut crc = !crc;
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

/// `bytes` gzipped as one member as the module docstring says: Python's framing at level 9, `miniz_oxide`'s deflate stream at level 9.
pub fn pack_best(bytes: &[u8]) -> Vec<u8> {
    let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 2, 0xff];
    member.extend(miniz_oxide::deflate::compress_to_vec(bytes, 9));
    member.extend_from_slice(&crc32(bytes).to_le_bytes());
    // The trailer records the length modulo 2^32, so the cast truncates on purpose.
    member.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    member
}

/// How many packed bytes [`Reader`] reads from its source at a time, and how many unpacked bytes [`Ahead`] hands over at a time.
const READ_BYTES: usize = 1 << 20;

/// How many unpacked pieces of [`READ_BYTES`] [`Ahead`] holds ready beyond the one its reader has.
const AHEAD_PIECES: usize = 4;

/// A [`Reader`] run on a thread of its own, which inflates and checks up to [`AHEAD_PIECES`] pieces of [`READ_BYTES`] ahead of the reader, so a reader that does work of its own on each piece waits for neither. It reads what [`Reader`] reads and fails where it fails, once the pieces before the failure are read.
pub struct Ahead {
    pieces: std::sync::mpsc::Receiver<std::io::Result<Vec<u8>>>,
    piece: Vec<u8>,
    at: usize,
    done: bool,
}

impl Ahead {
    pub fn new<R: Read + Send + 'static>(source: R) -> Self {
        let (send, pieces) = std::sync::mpsc::sync_channel(AHEAD_PIECES);
        std::thread::spawn(move || {
            let mut reader = Reader::new(source);
            loop {
                let mut piece = vec![0; READ_BYTES];
                let mut filled = 0;
                let mut failure = None;
                while filled < READ_BYTES {
                    match reader.read(&mut piece[filled..]) {
                        Ok(0) => break,
                        Ok(read) => filled += read,
                        Err(error) => {
                            failure = Some(error);
                            break;
                        }
                    }
                }
                piece.truncate(filled);
                if filled > 0 && send.send(Ok(piece)).is_err() {
                    return;
                }
                if let Some(error) = failure {
                    let _ = send.send(Err(error));
                    return;
                }
                if filled < READ_BYTES {
                    let _ = send.send(Ok(Vec::new()));
                    return;
                }
            }
        });
        Self {
            pieces,
            piece: Vec::new(),
            at: 0,
            done: false,
        }
    }
}

impl Read for Ahead {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        while self.at == self.piece.len() {
            if self.done {
                return Ok(0);
            }
            match self.pieces.recv() {
                Ok(Ok(piece)) => {
                    if piece.is_empty() {
                        self.done = true;
                    }
                    self.piece = piece;
                    self.at = 0;
                }
                Ok(Err(error)) => {
                    self.done = true;
                    return Err(error);
                }
                Err(_) => {
                    self.done = true;
                    return Err(std::io::Error::other("the inflating thread ended early"));
                }
            }
        }
        let count = out.len().min(self.piece.len() - self.at);
        out[..count].copy_from_slice(&self.piece[self.at..self.at + count]);
        self.at += count;
        Ok(count)
    }
}

/// How many unpacked bytes a back-reference may reach (RFC 1951's window), which [`Reader`] keeps in front of what it inflates next.
const HISTORY: usize = 1 << 15;

/// How much room [`Reader`] keeps free past its history: once less is left, it moves the last [`HISTORY`] bytes to the front of its window.
const MIN_ROOM: usize = 1 << 16;

/// A gzip file read as a stream of its unpacked bytes, as the module docstring says, through a buffer of [`READ_BYTES`] packed bytes and a window of [`READ_BYTES`] unpacked ones. Each member inflates through `miniz_oxide`'s decompressor into the window as into a buffer that does not wrap, so a back-reference to a byte before the member's start is refused as [`gunzip`] refuses it; once the window is nearly full, its last [`HISTORY`] bytes, all a back-reference can reach, move to its front and inflating goes on after them. A file that is not whole gzip fails the read that reaches the damage with an `InvalidData` error naming it.
pub struct Reader<R: Read> {
    source: R,
    input: Vec<u8>,
    start: usize,
    end: usize,
    exhausted: bool,
    state: Box<DecompressorOxide>,
    window: Vec<u8>,
    written: usize,
    handed: usize,
    crc: u32,
    length: u32,
    in_member: bool,
    members: usize,
    done: bool,
}

fn invalid(message: &str) -> std::io::Error {
    std::io::Error::new(std::io::ErrorKind::InvalidData, message.to_owned())
}

impl<R: Read> Reader<R> {
    pub fn new(source: R) -> Self {
        Self {
            source,
            input: vec![0; READ_BYTES],
            start: 0,
            end: 0,
            exhausted: false,
            state: Box::<DecompressorOxide>::default(),
            window: vec![0; READ_BYTES + HISTORY],
            written: 0,
            handed: 0,
            crc: 0,
            length: 0,
            in_member: false,
            members: 0,
            done: false,
        }
    }

    fn available(&self) -> &[u8] {
        &self.input[self.start..self.end]
    }

    /// Reads from the source until `wanted` bytes are buffered past the read position or the source ends, moving what is buffered to the buffer's front first.
    fn fill(&mut self, wanted: usize) -> std::io::Result<()> {
        if self.end - self.start >= wanted || self.exhausted {
            return Ok(());
        }
        self.input.copy_within(self.start..self.end, 0);
        self.end -= self.start;
        self.start = 0;
        if self.input.len() < wanted {
            self.input.resize(wanted, 0);
        }
        while self.end < wanted && !self.exhausted {
            let read = self.source.read(&mut self.input[self.end..])?;
            if read == 0 {
                self.exhausted = true;
            }
            self.end += read;
        }
        Ok(())
    }

    /// Reads past one member's header, as [`header_length`] reads one, filling the buffer as far as the header's fields reach.
    fn header(&mut self) -> std::io::Result<()> {
        let mut wanted = 10;
        loop {
            self.fill(wanted)?;
            let buffered = self.available();
            match header_length(buffered) {
                Ok(length) => {
                    self.start += length;
                    return Ok(());
                }
                Err(error) if !error.contains(" ends inside ") || self.exhausted => {
                    return Err(invalid(&error));
                }
                Err(_) => wanted = buffered.len() + 4096,
            }
        }
    }

    /// Reads one member's trailer and checks its CRC-32 and length against what the member unpacked to.
    fn trailer(&mut self) -> std::io::Result<()> {
        self.fill(8)?;
        let Some(fields) = self.available().get(..8) else {
            return Err(invalid("a gzip member ends before its trailer"));
        };
        let crc = u32::from_le_bytes([fields[0], fields[1], fields[2], fields[3]]);
        let length = u32::from_le_bytes([fields[4], fields[5], fields[6], fields[7]]);
        if crc != self.crc {
            return Err(invalid("a gzip member's CRC-32 is not its trailer's"));
        }
        if length != self.length {
            return Err(invalid("a gzip member's length is not its trailer's"));
        }
        self.start += 8;
        Ok(())
    }
}

impl<R: Read> Read for Reader<R> {
    fn read(&mut self, out: &mut [u8]) -> std::io::Result<usize> {
        if out.is_empty() {
            return Ok(0);
        }
        loop {
            if self.handed < self.written {
                let count = out.len().min(self.written - self.handed);
                out[..count].copy_from_slice(&self.window[self.handed..self.handed + count]);
                self.handed += count;
                return Ok(count);
            }
            if self.done {
                return Ok(0);
            }
            if !self.in_member {
                self.fill(1)?;
                if self.available().is_empty() {
                    if self.members == 0 {
                        return Err(invalid("an empty file is not gzip"));
                    }
                    self.done = true;
                    return Ok(0);
                }
                self.header()?;
                self.state.init();
                self.written = 0;
                self.handed = 0;
                self.crc = 0;
                self.length = 0;
                self.in_member = true;
            }
            if self.window.len() - self.written < MIN_ROOM {
                let keep = HISTORY.min(self.written);
                self.window
                    .copy_within(self.written - keep..self.written, 0);
                self.written = keep;
                self.handed = keep;
            }
            if self.start == self.end {
                self.fill(1)?;
            }
            let more = if self.exhausted {
                0
            } else {
                inflate_flags::TINFL_FLAG_HAS_MORE_INPUT
            };
            let (status, consumed, made) = decompress(
                &mut self.state,
                &self.input[self.start..self.end],
                &mut self.window,
                self.written,
                inflate_flags::TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF | more,
            );
            self.start += consumed;
            let fresh = &self.window[self.written..self.written + made];
            self.crc = crc32_update(self.crc, fresh);
            // The trailer records the length modulo 2^32, so the cast truncates on purpose.
            self.length = self.length.wrapping_add(made as u32);
            self.written += made;
            match status {
                TINFLStatus::Done => {
                    self.trailer()?;
                    self.in_member = false;
                    self.members += 1;
                }
                TINFLStatus::HasMoreOutput => {}
                TINFLStatus::NeedsMoreInput => {
                    if self.exhausted {
                        return Err(invalid("a gzip member's deflate stream is truncated"));
                    }
                    self.fill(self.end - self.start + 1)?;
                }
                TINFLStatus::FailedCannotMakeProgress => {
                    return Err(invalid("a gzip member's deflate stream is truncated"));
                }
                other => {
                    return Err(invalid(&format!(
                        "a gzip member's deflate stream does not inflate ({other:?})"
                    )));
                }
            }
        }
    }
}

/// `bytes` gzipped as one member with no name and no time at the default level, as Python's `gzip.compress(bytes, compresslevel=6, mtime=0)` frames it: the extra flags byte of a level between the fastest and the best, and the unknown system. The accept keeps the store as found in it ([`crate::accept_apply`]), and the tests write the table diff's inputs with it. Its deflate stream is `miniz_oxide`'s at level 6, whose bytes are not zlib's.
pub fn pack(bytes: &[u8]) -> Vec<u8> {
    let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
    member.extend(miniz_oxide::deflate::compress_to_vec(bytes, 6));
    member.extend_from_slice(&crc32(bytes).to_le_bytes());
    member.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    member
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `printf 'hello\n' | gzip -n | xxd -i`: one member, no name, no time.
    const HELLO: [u8; 26] = [
        0x1f, 0x8b, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x03, 0xcb, 0x48, 0xcd, 0xc9, 0xc9,
        0xe7, 0x02, 0x00, 0x20, 0x30, 0x3a, 0x36, 0x06, 0x00, 0x00, 0x00,
    ];

    /// A stored (uncompressed) deflate block holding `bytes`, wrapped in a gzip member with the header `flags` and `fields` after the fixed header.
    fn stored_member(bytes: &[u8], flags: u8, fields: &[u8]) -> Vec<u8> {
        let mut member = vec![0x1f, 0x8b, 8, flags, 0, 0, 0, 0, 0, 0xff];
        member.extend_from_slice(fields);
        if flags & FLAG_HEADER_CRC != 0 {
            let crc = crc32(&member) as u16;
            member.extend_from_slice(&crc.to_le_bytes());
        }
        let length = u16::try_from(bytes.len()).expect("a short test payload");
        member.push(1);
        member.extend_from_slice(&length.to_le_bytes());
        member.extend_from_slice(&(!length).to_le_bytes());
        member.extend_from_slice(bytes);
        member.extend_from_slice(&crc32(bytes).to_le_bytes());
        member.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
        member
    }

    #[test]
    fn the_crc_is_zlib_s() {
        assert_eq!(crc32(b""), 0);
        assert_eq!(crc32(b"123456789"), 0xCBF4_3926);
        let long: Vec<u8> = (0..1000u32).map(|n| (n * 7 % 251) as u8).collect();
        let mut bytewise = !0u32;
        for byte in &long {
            bytewise =
                CRC_TABLES[0][((bytewise ^ u32::from(*byte)) & 0xFF) as usize] ^ (bytewise >> 8);
        }
        assert_eq!(crc32(&long), !bytewise);
    }

    #[test]
    fn a_member_unpacks_to_its_bytes() {
        assert_eq!(gunzip(&HELLO).expect("gzip -n output"), b"hello\n");
    }

    /// Members back to back unpack to their bytes in order, and the optional header fields are skipped, the header CRC checked.
    #[test]
    fn members_and_header_fields_are_read() {
        let mut packed = stored_member(b"one ", 0, &[]);
        packed.extend(stored_member(
            b"two ",
            FLAG_NAME | FLAG_COMMENT,
            b"name\0comment\0",
        ));
        packed.extend(stored_member(
            b"three",
            FLAG_EXTRA | FLAG_HEADER_CRC,
            &[3, 0, 1, 2, 3],
        ));
        assert_eq!(gunzip(&packed).expect("three members"), b"one two three");
    }

    /// Every way a file can fail to be one whole gzip file is refused.
    #[test]
    fn a_damaged_file_is_refused() {
        let mut bad_crc = HELLO;
        bad_crc[18] ^= 1;
        let mut bad_length = HELLO;
        bad_length[22] ^= 1;
        let mut bad_method = HELLO;
        bad_method[2] = 7;
        let mut reserved = HELLO;
        reserved[3] = 0x20;
        let mut trailing = HELLO.to_vec();
        trailing.push(0);
        let mut bad_header_crc = stored_member(b"x", FLAG_HEADER_CRC, &[]);
        bad_header_crc[10] ^= 1;
        let cases: [(&[u8], &str); 10] = [
            (&[], "empty"),
            (&HELLO[..14], "truncated"),
            (&HELLO[..20], "before its trailer"),
            (&HELLO[..9], "inside its header"),
            (&bad_crc, "CRC-32"),
            (&bad_length, "length"),
            (&bad_method, "compression method"),
            (&reserved, "reserved flag"),
            (&trailing, "inside its header"),
            (&bad_header_crc, "header CRC"),
        ];
        for (packed, expected) in cases {
            let error = gunzip(packed).expect_err(expected);
            assert!(error.contains(expected), "{expected}: {error}");
        }
        assert!(gunzip(b"plain text, not gzip").is_err());
    }

    /// A compressed member ends where its deflate stream does, so the member after it is found at the right byte, whatever the first member's length; an empty last member adds nothing.
    #[test]
    fn a_compressed_member_is_followed_by_the_next() {
        let first: Vec<u8> = (0..50_000u32)
            .map(|n| b"qsTea\tqsPea.full\n"[(n % 16) as usize])
            .collect();
        let mut packed = pack(&first);
        assert!(
            packed.len() < first.len() / 10,
            "the first member is compressed"
        );
        packed.extend(pack(b"the second member"));
        packed.extend(pack(b""));
        let mut expected = first;
        expected.extend_from_slice(b"the second member");
        assert_eq!(gunzip(&packed).expect("three members"), expected);
    }

    /// A member whose output outgrows its first buffer inflates whole.
    #[test]
    fn a_large_member_grows_its_buffer() {
        let bytes: Vec<u8> = (0..300_000u32)
            .map(|n| b"ab\tcd\n"[(n % 6) as usize])
            .collect();
        let packed = miniz_oxide::deflate::compress_to_vec(&bytes, 6);
        let mut member = vec![0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff];
        member.extend_from_slice(&packed);
        member.extend_from_slice(&crc32(&bytes).to_le_bytes());
        member.extend_from_slice(&0u32.to_le_bytes());
        assert!(
            gunzip(&member)
                .expect_err("a wrong length")
                .contains("length")
        );
        let end = member.len() - 4;
        member[end..].copy_from_slice(&(bytes.len() as u32).to_le_bytes());
        assert_eq!(gunzip(&member).expect("a whole member"), bytes);
    }

    fn streamed(packed: &[u8]) -> std::io::Result<Vec<u8>> {
        let mut out = Vec::new();
        Reader::new(packed).read_to_end(&mut out)?;
        Ok(out)
    }

    fn ahead(packed: &[u8]) -> std::io::Result<Vec<u8>> {
        let mut out = Vec::new();
        Ahead::new(std::io::Cursor::new(packed.to_vec())).read_to_end(&mut out)?;
        Ok(out)
    }

    /// The stream and the reader ahead of it read what [`gunzip`] reads, members, header fields and members longer than a buffer included, and refuse every file it refuses.
    #[test]
    fn the_stream_reads_and_refuses_what_gunzip_does() {
        let long: Vec<u8> = (0..3_000_000u32)
            .map(|n| b"qsTea\tqsPea.full\n"[(n % 16) as usize] ^ u8::from(n % 7919 == 0))
            .collect();
        let mut members = pack(&long);
        members.extend(stored_member(
            b"two ",
            FLAG_NAME | FLAG_COMMENT,
            b"name\0comment\0",
        ));
        members.extend(stored_member(
            b"three",
            FLAG_EXTRA | FLAG_HEADER_CRC,
            &[3, 0, 1, 2, 3],
        ));
        members.extend(pack(b""));
        let whole = gunzip(&members).expect("four members");
        assert_eq!(streamed(&members).expect("four members"), whole);
        assert_eq!(ahead(&members).expect("four members"), whole);
        assert_eq!(streamed(&HELLO).expect("one member"), b"hello\n");
        let mut bad_crc = HELLO;
        bad_crc[18] ^= 1;
        let mut trailing = HELLO.to_vec();
        trailing.push(0);
        let mut late = pack(&long);
        let middle = late.len() / 2;
        late[middle] ^= 0xFF;
        for packed in [
            &[][..],
            &HELLO[..14],
            &HELLO[..20],
            &bad_crc,
            &trailing,
            &late,
            b"plain text",
        ] {
            assert!(gunzip(packed).is_err());
            assert!(streamed(packed).is_err(), "{packed:?}");
            assert!(ahead(packed).is_err());
        }
    }

    /// A back-reference to a byte before its member's start is refused by the whole-file reader, the stream and the reader ahead of it, as zlib refuses it ("invalid distance too far back"), whether it reaches before the file or into the member before; each trailer records what a reader that took the missing bytes as zeros, or from the member before, would make. Fixed-Huffman blocks written bit by bit.
    #[test]
    fn a_back_reference_before_the_member_is_refused() {
        let before_the_file: &[u8] = &[
            31, 139, 8, 0, 0, 0, 0, 0, 0, 255, 3, 2, 0, 18, 217, 65, 255, 3, 0, 0, 0,
        ];
        let into_the_member_before_as_zeros: &[u8] = &[
            31, 139, 8, 0, 0, 0, 0, 0, 0, 255, 115, 116, 114, 118, 1, 0, 165, 32, 23, 219, 4, 0, 0,
            0, 31, 139, 8, 0, 0, 0, 0, 0, 0, 255, 3, 98, 0, 18, 217, 65, 255, 3, 0, 0, 0,
        ];
        let into_the_member_before: &[u8] = &[
            31, 139, 8, 0, 0, 0, 0, 0, 0, 255, 115, 116, 114, 118, 1, 0, 165, 32, 23, 219, 4, 0, 0,
            0, 31, 139, 8, 0, 0, 0, 0, 0, 0, 255, 3, 98, 0, 72, 3, 131, 163, 3, 0, 0, 0,
        ];
        for packed in [
            before_the_file,
            into_the_member_before_as_zeros,
            into_the_member_before,
        ] {
            assert!(gunzip(packed).is_err());
            let error = streamed(packed).expect_err("a reference too far back");
            assert!(error.to_string().contains("does not inflate"), "{error}");
            assert!(ahead(packed).is_err());
        }
    }

    /// A member longer than the stream's window keeps inflating once its history moves to the window's front, back-references reaching across the move.
    #[test]
    fn a_member_longer_than_the_window_streams_whole() {
        let bytes: Vec<u8> = (0..5_000_000u32)
            .map(|n| (n.wrapping_mul(2_654_435_761) >> 27) as u8 % 7 + b'a')
            .collect();
        let packed = pack(&bytes);
        assert_eq!(streamed(&packed).expect("one member"), bytes);
    }

    /// A packed member is framed as Python's `GzipFile(filename="", compresslevel=9, mtime=0)` frames one and unpacks to its bytes.
    #[test]
    fn a_packed_member_is_framed_as_python_frames_it() {
        let bytes = b"qsTea\tqsPea\n".repeat(1000);
        let packed = pack_best(&bytes);
        assert_eq!(packed[..10], [0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 2, 0xff]);
        assert!(packed.len() < bytes.len() / 10);
        assert_eq!(gunzip(&packed).expect("one member"), bytes);
        assert_eq!(gunzip(&pack_best(b"")).expect("an empty member"), b"");
        assert_eq!(crc32_update(crc32(b"1234"), b"56789"), crc32(b"123456789"));
    }
}
