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
