/// A process that has run holds some memory, and its peaks only rise.
#[test]
fn the_peaks_are_read_and_never_fall() {
    let first = super::resident_peak_bytes().expect("readable");
    assert!(first > 0);
    let held = vec![1u8; 32 << 20];
    let second = super::resident_peak_bytes().expect("readable");
    assert!(second >= first, "{second} < {first}");
    if cfg!(target_os = "macos") {
        let footprint = super::footprint_peak_bytes().expect("readable on macOS");
        assert!(footprint > 0);
        assert!(super::footprint_peak_bytes().expect("readable") >= footprint);
    } else {
        assert_eq!(super::footprint_peak_bytes(), None);
    }
    drop(held);
}
