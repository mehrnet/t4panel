use super::*;
use std::{
    os::unix::fs::{PermissionsExt, symlink},
    sync::{
        Arc, Barrier,
        atomic::{AtomicU64, Ordering},
    },
    thread,
};

const FIRST: &str = "7654321098";
const PEER: &str = "7654321099";

fn fixture() -> std::path::PathBuf {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let path = std::env::temp_dir().join(format!(
        "t4-revoke-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    fs::create_dir(&path).unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
    for bot in [FIRST, PEER] {
        for (suffix, content) in [("cutoff", "0 0\n"), ("lock", "")] {
            let file = path.join(format!("{bot}.{suffix}"));
            fs::write(&file, content).unwrap();
            fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        }
    }
    path
}

#[test]
fn revokes_only_one_bot_and_keeps_new_logins() {
    let path = fixture();
    let now = 1_000_000;
    let old = now - 1 + LIFETIME;
    assert!(allowed(&path, FIRST, old).unwrap());
    assert!(revoke(&path, FIRST, now, old).unwrap());
    assert!(!allowed(&path, FIRST, old).unwrap());
    assert!(!allowed(&path, FIRST, now + LIFETIME).unwrap());
    assert!(allowed(&path, FIRST, now + 1 + LIFETIME).unwrap());
    assert!(allowed(&path, PEER, old).unwrap());
    assert!(!revoke(&path, FIRST, now + 1, old).unwrap());
    assert!(!allowed(&path, FIRST, old).unwrap());
    fs::remove_dir_all(path).unwrap();
}

#[test]
fn fails_closed_for_missing_unsafe_or_malformed_state() {
    let path = fixture();
    let lock = path.join(format!("{FIRST}.lock"));
    fs::remove_file(&lock).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    symlink(path.join(format!("{PEER}.lock")), &lock).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    fs::remove_file(&lock).unwrap();
    fs::write(&lock, "").unwrap();
    fs::set_permissions(&lock, fs::Permissions::from_mode(0o600)).unwrap();
    let cutoff = path.join(format!("{FIRST}.cutoff"));
    fs::remove_file(&cutoff).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    symlink(path.join(format!("{PEER}.cutoff")), &cutoff).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    fs::remove_file(&cutoff).unwrap();
    fs::write(&cutoff, "01 0\n").unwrap();
    fs::set_permissions(&cutoff, fs::Permissions::from_mode(0o600)).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    fs::write(&cutoff, "0 0\n").unwrap();
    fs::set_permissions(&cutoff, fs::Permissions::from_mode(0o666)).unwrap();
    assert!(allowed(&path, FIRST, 10).is_err());
    fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
    assert!(allowed(&path, PEER, 10).is_err());
    fs::remove_dir_all(path).unwrap();
}

#[test]
fn revocation_keeps_its_cutoff_after_the_clock_moves_backwards() {
    let path = fixture();
    let older = 100 + LIFETIME;
    let newer = 200 + LIFETIME;
    assert!(observe(&path, FIRST, older).unwrap());
    assert!(!observe_with_clock(&path, FIRST, newer, || Ok(150), || true).unwrap());
    assert!(observe(&path, FIRST, newer).unwrap());
    assert!(revoke(&path, FIRST, 150, older).unwrap());
    assert!(!allowed(&path, FIRST, newer).unwrap());
    assert!(!observe(&path, FIRST, newer).unwrap());
    assert!(allowed(&path, FIRST, 201 + LIFETIME).unwrap());
    assert!(allowed(&path, PEER, older).unwrap());
    fs::remove_dir_all(path).unwrap();
}

#[test]
fn access_fence_prevents_late_session_state_changes() {
    let path = fixture();
    let old = 100 + LIFETIME;
    let pending = 200 + LIFETIME;
    assert!(observe(&path, FIRST, old).unwrap());
    let checks = std::cell::Cell::new(0);
    let gate = || {
        checks.set(checks.get() + 1);
        checks.get() == 1
    };
    assert!(!observe_with_clock(&path, FIRST, pending, || Ok(200), gate).unwrap());
    assert_eq!(checks.get(), 2);
    assert!(!revoke_with_gate(&path, FIRST, 200, old, || false).unwrap());
    assert!(allowed(&path, FIRST, old).unwrap());
    let state = read(&root(&path).unwrap(), FIRST).unwrap();
    assert_eq!((state.cutoff, state.latest_issued), (0, 100));
    assert!(allowed(&path, PEER, old).unwrap());
    fs::remove_dir_all(path).unwrap();
}

#[test]
fn concurrent_revocations_do_not_restore_old_access() {
    let path = fixture();
    let barrier = Arc::new(Barrier::new(3));
    let now = 1_000_000;
    let mut tasks = Vec::new();
    for _ in 0..2 {
        let path = path.clone();
        let barrier = barrier.clone();
        tasks.push(thread::spawn(move || {
            barrier.wait();
            revoke(&path, FIRST, now, now - 1 + LIFETIME)
        }));
    }
    barrier.wait();
    let successes = tasks
        .into_iter()
        .map(|task| task.join())
        .filter(|result| matches!(result, Ok(Ok(true))))
        .count();
    assert_eq!(successes, 1);
    assert!(!allowed(&path, FIRST, now - 1 + LIFETIME).unwrap());
    assert!(allowed(&path, PEER, now - 1 + LIFETIME).unwrap());
    fs::remove_dir_all(path).unwrap();
}
