//! The one call that swaps two directories in place, which the land swaps a pass's corpus in for the served one with ([`crate::land`]), as `landing._swap_call` makes it: `renamex_np` with `RENAME_SWAP` on macOS and `renameat2` with `RENAME_EXCHANGE` on Linux, and none elsewhere. A call into the C library is `unsafe`; this module, [`crate::stop_signal`], [`crate::peak`], [`crate::store_lock`] and [`crate::hb`] are the only ones that allow it, behind functions that are safe to call.

#![allow(unsafe_code)]

use std::ffi::CString;
use std::os::unix::ffi::OsStrExt as _;
use std::path::Path;

/// Swaps the trees at `a` and `b` in one call: `Ok(true)` when it did, `Ok(false)` where the platform has no such call, and the call's error otherwise.
pub fn swap(a: &Path, b: &Path) -> std::io::Result<bool> {
    let a = CString::new(a.as_os_str().as_bytes())?;
    let b = CString::new(b.as_os_str().as_bytes())?;
    #[cfg(target_os = "macos")]
    // SAFETY: `renamex_np` reads the two NUL-terminated paths, which live for the call.
    let status = unsafe { libc::renamex_np(a.as_ptr(), b.as_ptr(), libc::RENAME_SWAP) };
    #[cfg(all(target_os = "linux", target_env = "gnu"))]
    // SAFETY: `renameat2` reads the two NUL-terminated paths, which live for the call, relative to the working directory.
    let status = unsafe {
        libc::renameat2(
            libc::AT_FDCWD,
            a.as_ptr(),
            libc::AT_FDCWD,
            b.as_ptr(),
            libc::RENAME_EXCHANGE,
        )
    };
    #[cfg(not(any(target_os = "macos", all(target_os = "linux", target_env = "gnu"))))]
    {
        let _ = (a, b);
        return Ok(false);
    }
    #[cfg(any(target_os = "macos", all(target_os = "linux", target_env = "gnu")))]
    if status == 0 {
        Ok(true)
    } else {
        Err(std::io::Error::last_os_error())
    }
}
