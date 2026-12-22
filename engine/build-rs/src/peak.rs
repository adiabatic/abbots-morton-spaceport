//! This process's peak memory, which `ams-build after-tables` answers for each of its phases ([`crate::after_tables`]): the resident peak `getrusage` reports, as `peak_rss.peak_rss_self_bytes` reads a process's own, and on macOS the most physical footprint the process has had in its life, `proc_pid_rusage`'s `ri_lifetime_max_phys_footprint`, as `peak_rss.peak_footprint_bytes` reads it. Both only rise, so a phase's figure is the process's peak up to that phase's end. The two functions are the sweep crate's (`engine/sweep-rs/src/peak.rs`), whose `footprint_bytes` falls back to the resident peak where this module's answers none. A call into the C library is `unsafe`, and this module is the only one of the crate that allows it, behind functions that are safe to call; `engine/test_build_code_closure.py` holds that it is the only one.

#![allow(unsafe_code)]

use std::mem::MaybeUninit;

/// The resident peak `getrusage` reports for this process, in bytes: `ru_maxrss` is bytes on macOS and KiB elsewhere. `None` where the call fails.
pub fn resident_peak_bytes() -> Option<u64> {
    let mut usage = MaybeUninit::<libc::rusage>::zeroed();
    // SAFETY: `getrusage` writes one `rusage` into the buffer it is given, which is that struct's own, zeroed first.
    let status = unsafe { libc::getrusage(libc::RUSAGE_SELF, usage.as_mut_ptr()) };
    if status != 0 {
        return None;
    }
    // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
    let peak = u64::try_from(unsafe { usage.assume_init() }.ru_maxrss).ok()?;
    Some(if cfg!(target_os = "macos") {
        peak
    } else {
        peak * 1024
    })
}

/// This process's peak footprint in bytes, on macOS; `None` elsewhere, where no call reports one, and where the call fails.
pub fn footprint_peak_bytes() -> Option<u64> {
    #[cfg(target_os = "macos")]
    {
        let mut info = MaybeUninit::<libc::rusage_info_v4>::zeroed();
        let pid = libc::c_int::try_from(std::process::id()).ok()?;
        // SAFETY: `proc_pid_rusage` writes at most one `rusage_info_v4` for the `RUSAGE_INFO_V4` flavor into the buffer it is given, which is that struct's own, zeroed first.
        let status = unsafe {
            libc::proc_pid_rusage(
                pid,
                libc::RUSAGE_INFO_V4,
                info.as_mut_ptr().cast::<libc::rusage_info_t>(),
            )
        };
        if status == 0 {
            // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
            return Some(unsafe { info.assume_init() }.ri_lifetime_max_phys_footprint);
        }
    }
    None
}

#[cfg(test)]
mod tests {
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
}
