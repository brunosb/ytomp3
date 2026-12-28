//! Fail closed: uncertain owners (including OS leases) survive until app restart.
//! The registry contains only weak references; normal completion never extends a lease.
use super::LeaseState;
use std::sync::{Arc, Mutex, OnceLock, Weak, atomic::Ordering};

fn registry() -> &'static Mutex<Vec<Weak<LeaseState>>> {
    static LEASES: OnceLock<Mutex<Vec<Weak<LeaseState>>>> = OnceLock::new();
    LEASES.get_or_init(|| Mutex::new(Vec::new()))
}

pub(super) fn register(lease: &Arc<LeaseState>) {
    let mut leases = registry().lock().unwrap_or_else(|error| error.into_inner());
    leases.retain(|lease| lease.strong_count() != 0);
    leases.push(Arc::downgrade(lease));
}

pub(super) fn holds() -> Result<Vec<Weak<LeaseState>>, String> {
    // The synchronous caller keeps Prepared/Lease alive until run returns (also
    // on unwind). Snapshot weak references so normal runs on independent roots
    // do not extend each other's lock lifetimes. Upgrade BEFORE returning an
    // uncertain cleanup error, while that ordinary caller still owns its lease.
    let mut leases = registry().lock().unwrap_or_else(|error| error.into_inner());
    let live: Vec<_> = leases.iter().filter_map(Weak::upgrade).collect();
    leases.retain(|lease| lease.strong_count() != 0);
    for lease in &live { lease.check()?; }
    Ok(live.iter().map(Arc::downgrade).collect())
}

pub(super) fn poison(leases: &[Weak<LeaseState>]) -> Vec<Arc<LeaseState>> {
    let retained: Vec<_> = leases.iter().filter_map(Weak::upgrade).collect();
    for lease in &retained { lease.uncertain.store(true, Ordering::Release); }
    retained
}

pub(super) fn retain<T>(owner: T) {
    // Deliberately never drop this owner. Closing a job is NOT proof of tree exit.
    // OS teardown on application restart is the recovery boundary. No cleanup
    // thread, allocation-dependent queue, or thread-local lifetime may unlock it.
    let _ = Box::leak(Box::new(owner));
}
