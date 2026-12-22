use std::time::{Duration, Instant};

use super::*;

/// A kernel that exits with more of its standard input to come than a pipe holds breaks the pipe of what feeds it at once, since this process holds no read end of it: the run says what was not read, and does not wait for the grace to say that something holds the pipe.
#[test]
fn a_standard_input_nobody_reads_is_told_at_once() {
    let lock = std::env::temp_dir().join(format!("ams-build-ask-{}", std::process::id()));
    let grace = Duration::from_secs(20);
    let question = Question {
        verb: "replay-emitted",
        kernel: Path::new("/usr/bin/true"),
        relink_lock: &lock,
        limits: Limits {
            kernel: grace,
            relink: grace,
            grace,
        },
        allocator: false,
        timings: false,
        findings: &[],
    };
    // More than a pipe holds.
    let rows = vec![b'x'; 1 << 20];
    let stdin = ("the rows".to_owned(), Input::Bytes(&rows));
    let began = Instant::now();
    let asked = ask(
        question,
        Vec::new(),
        Some(stdin),
        |_| Vec::new(),
        &Watch::new(),
    );
    let _ = std::fs::remove_file(&lock);
    assert_eq!(
        asked,
        Err(Failure::Error(
            "the kernel exited 0 on replay-emitted without reading all of the rows".to_owned()
        ))
    );
    assert!(began.elapsed() < grace);
}
