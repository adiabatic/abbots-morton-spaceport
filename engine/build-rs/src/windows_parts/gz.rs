//! Gzip as a stream, for the windows parts and head files: a writer that frames one member as Python's `gzip.GzipFile(filename=…, mode="wb", mtime=0, compresslevel=1)` frames it, and a reader of one member that hands its unpacked bytes on as they inflate, so a part of gigabytes passes through either in a buffer's worth of memory.
//!
//! **The writer** ([`GzWriter`]) writes the ten-byte header that `GzipFile` writes at level 1 with no time: the magic, the deflate method, the flags, four zero bytes of time, `XFL` 4 (fastest) and `OS` 255 (unknown). The flags are `FNAME` and the name follows, ended by a zero byte, when the member is named: the name is the given name's last path component as Latin-1 without a trailing `.gz`, and a name Latin-1 cannot spell, or an empty one, names nothing, all as `GzipFile._write_gzip_header` has it. Then comes a raw deflate stream from `miniz_oxide` at [`LEVEL`] and the trailer, the CRC-32 and the length modulo 2^32 of the unpacked bytes. The deflate stream is not zlib's, so a member's packed bytes, and with them its size and SHA-256, differ from the ones Python writes for the same content; the unpacked bytes and the header are the same.
//!
//! **The reader** ([`GzReader`]) takes any header RFC 1952 allows (an extra field, a name, a comment and a header CRC are skipped), inflates as it is read from, and at the end of the deflate stream holds the trailer's CRC-32 and length to the bytes it handed on and refuses anything after the member. A reader that stops early, as a header check does, checks no trailer. `crate::gzip` reads a head file whole and refuses every flag; this reader is for the parts, whose segments are named.
//!
//! The CRC-32 here is fed in pieces ([`Crc32`]); `crate::gzip::crc32` takes its bytes at once, and a test holds the two to the same sums.

use std::io::{self, Read, Write};

use miniz_oxide::deflate::core::CompressorOxide;
use miniz_oxide::deflate::stream::deflate;
use miniz_oxide::inflate::stream::{InflateState, inflate};
use miniz_oxide::{DataFormat, MZError, MZFlush, MZStatus};

const MAGIC: [u8; 2] = [0x1f, 0x8b];
const DEFLATE_METHOD: u8 = 8;
const FHCRC: u8 = 0x02;
const FEXTRA: u8 = 0x04;
const FNAME: u8 = 0x08;
const FCOMMENT: u8 = 0x10;
/// `XFL` as `GzipFile` writes it at level 1: the fastest algorithm.
const FASTEST: u8 = 4;
/// `OS` as `GzipFile` writes it: unknown.
const UNKNOWN_OS: u8 = 0xff;
/// The `miniz_oxide` level this writer packs at: the lowest that packs a payload into no more bytes than the Python writer's zlib level 1 does, which is what a pass's written bytes are measured against, at about the Python writer's speed. Over the first 600 MB of the live `ss07` base's unpacked bytes, a head line of 12.7 MB and 8.1 million rows, on the 18-core M5 Pro 48 GiB MacBook Pro in Low Power Mode on 2026-12-21, one configuration alone, three runs each: a pass here (the route, the payload and the commit) packs the base into 33.4 MB and the head file into 0.61 MB in 1.5 s at level 2, and into 42.7 MB and 0.85 MB in 1.0 s at level 1, where `run_build._take_windows` packs them into 36.7 MB and 0.63 MB in 1.4 s. The level changes no unpacked byte, and the header says `XFL` 4 at either, as the Python writer's does.
const LEVEL: u8 = 2;
/// The bytes each stream moves a step: the packed bytes a writer holds before it writes them, and the packed bytes a reader holds before it inflates them.
const BUFFER: usize = 1 << 16;

/// The CRC-32 tables of the reflected polynomial `0xEDB88320`, eight of them so [`Crc32::update`] folds eight bytes a step, as `crate::gzip` builds its own.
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

/// The CRC-32 gzip's trailer records, over bytes given in pieces.
pub struct Crc32(u32);

impl Crc32 {
    pub fn new() -> Self {
        Self(!0)
    }

    pub fn update(&mut self, bytes: &[u8]) {
        let mut crc = self.0;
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
        self.0 = crc;
    }

    pub fn sum(&self) -> u32 {
        !self.0
    }
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.to_owned())
}

fn truncated(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::UnexpectedEof, message.to_owned())
}

/// The name a member's header carries for `name`, as `GzipFile._write_gzip_header` derives it: the last path component as Latin-1, without a trailing `.gz`; empty, which names nothing, when Latin-1 cannot spell it.
fn header_name(name: &str) -> Vec<u8> {
    let base = name.rsplit('/').next().unwrap_or(name);
    let Some(mut latin) = base
        .chars()
        .map(|character| u8::try_from(u32::from(character)).ok())
        .collect::<Option<Vec<u8>>>()
    else {
        return Vec::new();
    };
    if latin.ends_with(b".gz") {
        latin.truncate(latin.len() - 3);
    }
    latin
}

/// One gzip member written as its bytes arrive, as the module docstring describes.
pub struct GzWriter<W: Write> {
    inner: W,
    compressor: Box<CompressorOxide>,
    packed: Vec<u8>,
    crc: Crc32,
    length: u64,
}

impl<W: Write> GzWriter<W> {
    /// Starts a member in `inner` by writing its header, which names `name` as `GzipFile` would; an empty `name` names no file.
    pub fn new(mut inner: W, name: &str) -> io::Result<Self> {
        let name = header_name(name);
        let flags = if name.is_empty() { 0 } else { FNAME };
        let mut header = vec![
            MAGIC[0],
            MAGIC[1],
            DEFLATE_METHOD,
            flags,
            0,
            0,
            0,
            0,
            FASTEST,
            UNKNOWN_OS,
        ];
        if !name.is_empty() {
            header.extend_from_slice(&name);
            header.push(0);
        }
        inner.write_all(&header)?;
        let mut compressor = Box::<CompressorOxide>::default();
        compressor.set_format_and_level(DataFormat::Raw, LEVEL);
        Ok(Self {
            inner,
            compressor,
            packed: vec![0; BUFFER],
            crc: Crc32::new(),
            length: 0,
        })
    }

    /// Packs `data` into the member.
    pub fn write_all(&mut self, mut data: &[u8]) -> io::Result<()> {
        self.crc.update(data);
        self.length += data.len() as u64;
        while !data.is_empty() {
            let step = deflate(&mut self.compressor, data, &mut self.packed, MZFlush::None);
            self.inner.write_all(&self.packed[..step.bytes_written])?;
            data = &data[step.bytes_consumed..];
            if step.status.is_err() || (step.bytes_consumed == 0 && step.bytes_written == 0) {
                return Err(io::Error::other(format!(
                    "the deflate stream does not take its input ({:?})",
                    step.status
                )));
            }
        }
        Ok(())
    }

    /// Ends the deflate stream, writes the trailer and returns `inner`.
    pub fn finish(mut self) -> io::Result<W> {
        loop {
            let step = deflate(&mut self.compressor, &[], &mut self.packed, MZFlush::Finish);
            self.inner.write_all(&self.packed[..step.bytes_written])?;
            match step.status {
                Ok(MZStatus::StreamEnd) => break,
                Ok(_) if step.bytes_written > 0 => {}
                status => {
                    return Err(io::Error::other(format!(
                        "the deflate stream does not end ({status:?})"
                    )));
                }
            }
        }
        self.inner.write_all(&self.crc.sum().to_le_bytes())?;
        // The trailer records the length modulo 2^32, so the conversion truncates on purpose.
        self.inner.write_all(&(self.length as u32).to_le_bytes())?;
        Ok(self.inner)
    }
}

/// One gzip member read as its bytes are asked for, as the module docstring describes.
pub struct GzReader<R: Read> {
    inner: R,
    state: Box<InflateState>,
    packed: Vec<u8>,
    start: usize,
    end: usize,
    opened: bool,
    ended: bool,
    crc: Crc32,
    length: u64,
}

impl<R: Read> GzReader<R> {
    pub fn new(inner: R) -> Self {
        Self {
            inner,
            state: InflateState::new_boxed(DataFormat::Raw),
            packed: vec![0; BUFFER],
            start: 0,
            end: 0,
            opened: false,
            ended: false,
            crc: Crc32::new(),
            length: 0,
        }
    }

    /// Reads more packed bytes when none is held, and returns whether any is held.
    fn refill(&mut self) -> io::Result<bool> {
        if self.start < self.end {
            return Ok(true);
        }
        loop {
            match self.inner.read(&mut self.packed) {
                Ok(count) => {
                    self.start = 0;
                    self.end = count;
                    return Ok(count > 0);
                }
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => return Err(error),
            }
        }
    }

    /// The next packed byte, or the refusal `what` names when the file ends first.
    fn byte(&mut self, what: &str) -> io::Result<u8> {
        if !self.refill()? {
            return Err(truncated(what));
        }
        let byte = self.packed[self.start];
        self.start += 1;
        Ok(byte)
    }

    /// Reads the member's header, skipping the fields its flags announce.
    fn open(&mut self) -> io::Result<()> {
        const ENDS: &str = "the gzip member ends inside its header";
        if !self.refill()? {
            return Err(truncated("an empty file is not gzip"));
        }
        let mut fixed = [0u8; 10];
        for slot in &mut fixed {
            *slot = self.byte(ENDS)?;
        }
        if fixed[..2] != MAGIC {
            return Err(invalid("not gzip: the magic bytes are not 1f 8b"));
        }
        if fixed[2] != DEFLATE_METHOD {
            return Err(invalid(
                "the gzip member's compression method is not deflate",
            ));
        }
        let flags = fixed[3];
        if flags & FEXTRA != 0 {
            let length = usize::from(self.byte(ENDS)?) | (usize::from(self.byte(ENDS)?) << 8);
            for _ in 0..length {
                self.byte(ENDS)?;
            }
        }
        for field in [FNAME, FCOMMENT] {
            if flags & field != 0 {
                while self.byte(ENDS)? != 0 {}
            }
        }
        if flags & FHCRC != 0 {
            self.byte(ENDS)?;
            self.byte(ENDS)?;
        }
        self.opened = true;
        Ok(())
    }

    /// Holds the trailer to the bytes handed on, and refuses anything after it.
    fn close(&mut self) -> io::Result<()> {
        const ENDS: &str = "the gzip member ends before its trailer";
        let mut trailer = [0u8; 8];
        for slot in &mut trailer {
            *slot = self.byte(ENDS)?;
        }
        let crc = u32::from_le_bytes([trailer[0], trailer[1], trailer[2], trailer[3]]);
        let length = u32::from_le_bytes([trailer[4], trailer[5], trailer[6], trailer[7]]);
        if crc != self.crc.sum() {
            return Err(invalid("the gzip member's CRC-32 is not its trailer's"));
        }
        // The trailer records the length modulo 2^32, so the comparison truncates on purpose.
        if length != self.length as u32 {
            return Err(invalid("the gzip member's length is not its trailer's"));
        }
        if self.refill()? {
            return Err(invalid(
                "bytes follow the gzip member, where the writer writes one member and nothing after it",
            ));
        }
        self.ended = true;
        Ok(())
    }
}

impl<R: Read> Read for GzReader<R> {
    fn read(&mut self, out: &mut [u8]) -> io::Result<usize> {
        const CUT: &str = "the gzip member's deflate stream is truncated";
        if out.is_empty() || self.ended {
            return Ok(0);
        }
        if !self.opened {
            self.open()?;
        }
        loop {
            let held = self.refill()?;
            let step = inflate(
                &mut self.state,
                &self.packed[self.start..self.end],
                out,
                MZFlush::None,
            );
            self.start += step.bytes_consumed;
            let written = step.bytes_written;
            self.crc.update(&out[..written]);
            self.length += written as u64;
            match step.status {
                Ok(MZStatus::StreamEnd) => {
                    self.close()?;
                    return Ok(written);
                }
                // `Buf` says the step had no input to take, which the checks below tell apart.
                Ok(_) | Err(MZError::Buf) => {}
                Err(error) => {
                    return Err(invalid(&format!(
                        "the gzip member's deflate stream does not inflate ({error:?})"
                    )));
                }
            }
            if written > 0 {
                return Ok(written);
            }
            if !held {
                return Err(truncated(CUT));
            }
            if step.bytes_consumed == 0 {
                return Err(invalid(
                    "the gzip member's deflate stream does not inflate (no progress)",
                ));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn packed(bytes: &[u8], name: &str) -> Vec<u8> {
        let mut writer = GzWriter::new(Vec::new(), name).expect("writable");
        for piece in bytes.chunks(777) {
            writer.write_all(piece).expect("writable");
        }
        writer.finish().expect("writable")
    }

    fn unpacked(member: &[u8]) -> io::Result<Vec<u8>> {
        let mut bytes = Vec::new();
        GzReader::new(member).read_to_end(&mut bytes)?;
        Ok(bytes)
    }

    fn rows() -> Vec<u8> {
        (0..40_000u32)
            .flat_map(|row| format!("qsTea\tqsIt.{row}\t-\t-\t-\t-\tqsTea.half\n").into_bytes())
            .collect()
    }

    /// The sums of the CRC fed in pieces are the ones `crate::gzip::crc32` gives the same bytes at once.
    #[test]
    fn the_crc_in_pieces_is_the_crc_at_once() {
        let bytes = rows();
        for size in [1, 7, 8, 9, 4096, bytes.len()] {
            let mut crc = Crc32::new();
            for piece in bytes.chunks(size) {
                crc.update(piece);
            }
            assert_eq!(crc.sum(), crate::gzip::crc32(&bytes), "pieces of {size}");
        }
        assert_eq!(Crc32::new().sum(), 0);
    }

    /// The header is `GzipFile`'s at level 1 with no time: no flag and nothing after the ten bytes for a member that names no file, and `FNAME` with the name and a zero byte for one that does, the name cut to its last component, without a trailing `.gz`, and dropped when Latin-1 cannot spell it.
    #[test]
    fn the_header_is_the_one_gzipfile_writes() {
        let fixed = [0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 4, 0xff];
        assert_eq!(packed(b"x", "")[..10], fixed);
        let named = packed(b"x", "windows-default.tsv.gz.4.1.delta");
        assert_eq!(named[..10], [0x1f, 0x8b, 8, 8, 0, 0, 0, 0, 4, 0xff]);
        assert_eq!(&named[10..43], b"windows-default.tsv.gz.4.1.delta\0");
        assert_eq!(header_name("a/b/rows.tsv.gz"), b"rows.tsv");
        assert_eq!(header_name("caf\u{e9}"), b"caf\xe9");
        assert_eq!(header_name("\u{b7}Tea\u{2014}"), b"");
        assert_eq!(packed(b"x", "\u{2014}")[..10], fixed);
    }

    /// What the writer packs, the reader unpacks, whatever the member's name and however the reads are cut; a member that names no file is one `crate::gzip` reads whole.
    #[test]
    fn a_member_unpacks_to_its_bytes() {
        let bytes = rows();
        for name in ["", "rows.0.1.delta"] {
            let member = packed(&bytes, name);
            assert!(member.len() < bytes.len() / 4, "packed");
            assert_eq!(unpacked(&member).expect("readable"), bytes);
            let mut reader = GzReader::new(member.as_slice());
            let mut small = Vec::new();
            let mut piece = [0u8; 5];
            loop {
                let count = reader.read(&mut piece).expect("readable");
                if count == 0 {
                    break;
                }
                small.extend_from_slice(&piece[..count]);
            }
            assert_eq!(small, bytes);
        }
        assert_eq!(crate::gzip::gunzip(&packed(&bytes, "")), Ok(bytes));
        assert_eq!(unpacked(&packed(b"", "")).expect("readable"), b"");
        assert_eq!(crate::gzip::gunzip(&packed(b"", "")), Ok(Vec::new()));
    }

    /// The reader skips every header field RFC 1952 allows.
    #[test]
    fn a_header_with_every_optional_field_reads() {
        let plain = packed(b"a row\n", "");
        let mut member = vec![
            0x1f,
            0x8b,
            8,
            FEXTRA | FNAME | FCOMMENT | FHCRC,
            0,
            0,
            0,
            0,
            0,
            3,
        ];
        member.extend_from_slice(&[3, 0, 1, 2, 3]);
        member.extend_from_slice(b"name\0comment\0");
        member.extend_from_slice(&[0, 0]);
        member.extend_from_slice(&plain[10..]);
        assert_eq!(unpacked(&member).expect("readable"), b"a row\n");
    }

    /// A member that is damaged, cut short or followed by anything is refused by name, and a reader that stops before the end checks no trailer.
    #[test]
    fn a_damaged_member_is_refused() {
        let bytes = rows();
        let good = packed(&bytes, "");
        let refusal = |member: &[u8]| unpacked(member).expect_err("refused").to_string();
        assert_eq!(refusal(b""), "an empty file is not gzip");
        assert_eq!(
            refusal(&good[..5]),
            "the gzip member ends inside its header"
        );
        let mut magic = good.clone();
        magic[0] = 0;
        assert_eq!(refusal(&magic), "not gzip: the magic bytes are not 1f 8b");
        let mut method = good.clone();
        method[2] = 7;
        assert_eq!(
            refusal(&method),
            "the gzip member's compression method is not deflate"
        );
        assert_eq!(
            refusal(&good[..good.len() / 2]),
            "the gzip member's deflate stream is truncated"
        );
        assert_eq!(
            refusal(&good[..good.len() - 3]),
            "the gzip member ends before its trailer"
        );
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
        assert!(refusal(&two).starts_with("bytes follow the gzip member"));
        let mut first = [0u8; 64];
        GzReader::new(&crc[..])
            .read_exact(&mut first)
            .expect("the first rows read before the trailer is reached");
        assert_eq!(first[..], bytes[..64]);
    }
}
