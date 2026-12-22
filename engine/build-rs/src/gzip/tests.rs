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
