//! SIGINT, SIGTERM and SIGHUP for a subcommand given a lifeline ([`crate::lifeline`]), which treats each as its lifeline closing, and for the sweep driver ([`crate::sweep_run`]), which kills its units and ends with 128 plus the signal's number: [`block`] blocks the three in the calling thread before any other thread starts, so every thread the process starts inherits the block and none of them ends the process by its default disposition mid-write, and [`wait`] waits for one on a thread of its own. A signal the process started with ignored, as a shell script starts a background job with SIGINT ignored, stays ignored: the kernel discards it before the wait can take it, and the lifeline still stops the process. [`hold_off`] blocks the three in the calling thread for a section that must finish once begun, the land's ([`crate::land`]), and restores the mask after it, so a stop signal that arrived meanwhile takes its default disposition only then. A call into the C library is `unsafe`, and this module, [`crate::peak`], [`crate::store_lock`], [`crate::rename_swap`], [`crate::sweep_proc`] and [`crate::hb`] are the only ones that allow it, behind functions that are safe to call.

#![allow(unsafe_code)]

use std::mem::MaybeUninit;

/// The signals [`block`] blocks and [`wait`] waits for.
#[derive(Clone, Copy)]
pub struct Stops(libc::sigset_t);

/// Blocks SIGINT, SIGTERM and SIGHUP in the calling thread, and so in every thread it starts after, and returns the set to wait on. Called before the process starts any thread, it leaves none of them able to end the process but through [`wait`].
pub fn block() -> Result<Stops, String> {
    let mut set = MaybeUninit::<libc::sigset_t>::zeroed();
    // SAFETY: `sigemptyset` and `sigaddset` write the set they are given, which is a `sigset_t` of its own, zeroed first; `pthread_sigmask` reads it and writes no old mask, its third argument being null.
    let status = unsafe {
        libc::sigemptyset(set.as_mut_ptr());
        libc::sigaddset(set.as_mut_ptr(), libc::SIGINT);
        libc::sigaddset(set.as_mut_ptr(), libc::SIGTERM);
        libc::sigaddset(set.as_mut_ptr(), libc::SIGHUP);
        libc::pthread_sigmask(libc::SIG_BLOCK, set.as_ptr(), std::ptr::null_mut())
    };
    if status != 0 {
        return Err(format!(
            "SIGINT, SIGTERM and SIGHUP cannot be blocked (error {status})"
        ));
    }
    // SAFETY: `sigemptyset` initialized the set above.
    Ok(Stops(unsafe { set.assume_init() }))
}

/// The signal mask a section of the calling thread ran under before [`hold_off`] blocked the stop signals, restored when it is dropped: a stop signal that arrived meanwhile is then delivered, and takes its default disposition.
pub struct HeldOff(libc::sigset_t);

/// Blocks SIGINT, SIGTERM and SIGHUP in the calling thread for a section that must finish once begun, the land's swap and store write ([`crate::land`]), until the returned [`HeldOff`] is dropped.
pub fn hold_off() -> Result<HeldOff, String> {
    let mut set = MaybeUninit::<libc::sigset_t>::zeroed();
    let mut previous = MaybeUninit::<libc::sigset_t>::zeroed();
    // SAFETY: as in [`block`], and `pthread_sigmask` writes the previous mask into a `sigset_t` of this frame's own, zeroed first.
    let status = unsafe {
        libc::sigemptyset(set.as_mut_ptr());
        libc::sigaddset(set.as_mut_ptr(), libc::SIGINT);
        libc::sigaddset(set.as_mut_ptr(), libc::SIGTERM);
        libc::sigaddset(set.as_mut_ptr(), libc::SIGHUP);
        libc::pthread_sigmask(libc::SIG_BLOCK, set.as_ptr(), previous.as_mut_ptr())
    };
    if status != 0 {
        return Err(format!(
            "SIGINT, SIGTERM and SIGHUP cannot be blocked (error {status})"
        ));
    }
    // SAFETY: the call succeeded, so it wrote the previous mask.
    Ok(HeldOff(unsafe { previous.assume_init() }))
}

impl Drop for HeldOff {
    fn drop(&mut self) {
        // SAFETY: `pthread_sigmask` reads the mask [`hold_off`] saved, this value's own, and writes no old mask.
        unsafe {
            libc::pthread_sigmask(libc::SIG_SETMASK, &raw const self.0, std::ptr::null_mut());
        }
    }
}

/// Waits for SIGINT, SIGTERM or SIGHUP, which [`block`] blocked, and returns its name.
pub fn wait(stops: &Stops) -> &'static str {
    loop {
        let mut signal: libc::c_int = 0;
        // SAFETY: `sigwait` reads the set it is given and writes one `c_int`, both this frame's own.
        let status = unsafe { libc::sigwait(&raw const stops.0, &raw mut signal) };
        if status == 0 {
            return match signal {
                libc::SIGINT => "SIGINT",
                libc::SIGHUP => "SIGHUP",
                _ => "SIGTERM",
            };
        }
    }
}
