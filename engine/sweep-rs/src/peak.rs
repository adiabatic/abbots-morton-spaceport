//! This process's peak memory, which the accept sweep's record carries ([`crate::accept_sweep`]), read as `peak_rss.peak_footprint_self_bytes` reads a process's own: on macOS the most physical footprint the process has had in its life, `proc_pid_rusage`'s `ri_lifetime_max_phys_footprint`, and elsewhere, or where that call fails, the resident peak `getrusage` reports, in bytes. A call into the C library is `unsafe`, and this module, [`crate::stop_signal`], [`crate::store_lock`], [`crate::rename_swap`], [`crate::sweep_proc`] and [`crate::hb`] are the only ones that allow it, behind functions that are safe to call.

#![allow(unsafe_code)]

use std::mem::MaybeUninit;

/// This process's peak footprint in bytes, as the module docstring says; 0 where neither call answers.
pub fn footprint_bytes() -> u64 {
    #[cfg(target_os = "macos")]
    {
        let mut info = MaybeUninit::<libc::rusage_info_v4>::zeroed();
        let pid = libc::c_int::try_from(std::process::id()).unwrap_or(0);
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
            return unsafe { info.assume_init() }.ri_lifetime_max_phys_footprint;
        }
    }
    resident_peak_bytes()
}

/// The resident peak `getrusage` reports for this process, in bytes: `ru_maxrss` is bytes on macOS and KiB elsewhere.
pub fn resident_peak_bytes() -> u64 {
    let mut usage = MaybeUninit::<libc::rusage>::zeroed();
    // SAFETY: `getrusage` writes one `rusage` into the buffer it is given, which is that struct's own, zeroed first.
    let status = unsafe { libc::getrusage(libc::RUSAGE_SELF, usage.as_mut_ptr()) };
    if status != 0 {
        return 0;
    }
    // SAFETY: the call succeeded, so it filled the struct, which was zeroed before it.
    let peak = u64::try_from(unsafe { usage.assume_init() }.ru_maxrss).unwrap_or(0);
    if cfg!(target_os = "macos") {
        peak
    } else {
        peak * 1024
    }
}

#[cfg(test)]
mod tests {
    /// A process that has run holds some memory, and its peak only rises.
    #[test]
    fn the_peak_is_read_and_never_falls() {
        let first = super::footprint_bytes();
        assert!(first > 0);
        let held = vec![1u8; 32 << 20];
        let second = super::footprint_bytes();
        assert!(second >= first, "{second} < {first}");
        drop(held);
    }
}
