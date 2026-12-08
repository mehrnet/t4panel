use super::*;
use std::{
    fs,
    os::unix::fs::{PermissionsExt, symlink},
    sync::{
        Arc, Barrier,
        atomic::{AtomicU64, Ordering},
    },
};

fn root() -> PathBuf {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let path = std::env::temp_dir().join(format!(
        "t4-write-journal-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    fs::create_dir(&path).unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
    fs::write(path.join(".initialized"), b"t4panel-write-journal-v1\n").unwrap();
    fs::set_permissions(path.join(".initialized"), fs::Permissions::from_mode(0o600)).unwrap();
    path
}

const BOT: &str = "8863203143";
const OPERATION: &str = "0123456789abcdef0123456789abcdef";

fn concurrent_reservations(store: Arc<Store>) {
    let barrier = Arc::new(Barrier::new(8));
    let handles: Vec<_> = (0..8)
        .map(|_| {
            let store = store.clone();
            let barrier = barrier.clone();
            std::thread::spawn(move || {
                barrier.wait();
                store.reserve(BOT, OPERATION, "UPDATE t SET a=1").unwrap()
            })
        })
        .collect();
    let reservations: Vec<_> = handles
        .into_iter()
        .map(|handle| handle.join().unwrap())
        .collect();
    assert_eq!(
        reservations
            .iter()
            .filter(|value| matches!(value, Reservation::Fresh(_)))
            .count(),
        1
    );
    assert_eq!(
        reservations
            .iter()
            .filter(|value| matches!(value, Reservation::Existing(_)))
            .count(),
        7
    );
    assert!(matches!(
        store.reserve(BOT, OPERATION, "DELETE FROM t").unwrap(),
        Reservation::Conflict
    ));
    assert!(store.read("8973044179", OPERATION).unwrap().is_none());
}

fn completed_result(store: Store, root: &std::path::Path) {
    assert_eq!(
        store.read(BOT, OPERATION).unwrap().unwrap().status,
        Outcome::Unconfirmed
    );
    store.finish(BOT, OPERATION, Some(7)).unwrap();
    let record = store.read(BOT, OPERATION).unwrap().unwrap();
    assert_eq!(record.status, Outcome::Completed);
    assert_eq!(record.public()["affectedRows"], 7);
    assert!(store.finish(BOT, OPERATION, Some(7)).is_err());
    let raw =
        fs::read_to_string(root.join("8863203143.0123456789abcdef0123456789abcdef.json")).unwrap();
    assert!(!raw.contains("UPDATE"));
}

#[test]
fn duplicate_reservations_cannot_execute_twice_and_survive_restart() {
    let root = root();
    let store = Arc::new(Store::new(root.clone()).unwrap());
    assert!(Store::new(root.clone()).is_err());
    concurrent_reservations(store.clone());
    drop(store);
    completed_result(Store::new(root.clone()).unwrap(), &root);
    let store = Store::new(root.clone()).unwrap();
    assert_eq!(
        store.read(BOT, OPERATION).unwrap().unwrap().status,
        Outcome::Completed
    );
    drop(store);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn unknown_outcomes_are_retained_and_records_are_scoped() {
    let root = root();
    let store = Store::new(root.clone()).unwrap();
    let operation = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    assert!(matches!(
        store
            .reserve("8863203143", operation, "DELETE FROM t")
            .unwrap(),
        Reservation::Fresh(_)
    ));
    assert!(matches!(
        store
            .reserve("8973044179", operation, "DELETE FROM t")
            .unwrap(),
        Reservation::Fresh(_)
    ));
    store.finish("8863203143", operation, None).unwrap();
    assert_eq!(
        store.read("8863203143", operation).unwrap().unwrap().status,
        Outcome::Indeterminate
    );
    assert_eq!(
        store.read("8973044179", operation).unwrap().unwrap().status,
        Outcome::Unconfirmed
    );
    for bad in [
        "",
        "../a",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "0",
        "z0000000000000000000000000000000",
    ] {
        assert!(store.read("8863203143", bad).is_err());
    }
    assert!(store.read("../8863203143", operation).is_err());
    drop(store);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn unsafe_roots_and_records_fail_closed_and_quota_does_not_remove_history() {
    let root = root();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
    assert!(Store::new(root.clone()).is_err());
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    symlink("missing", root.join(".agent.lock")).unwrap();
    assert!(Store::new(root.clone()).is_err());
    fs::remove_file(root.join(".agent.lock")).unwrap();
    let store = Store::new(root.clone()).unwrap();
    let operation = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    let filename = root.join(format!("8863203143.{operation}.json"));
    symlink("/etc/passwd", &filename).unwrap();
    assert!(store.read("8863203143", operation).is_err());
    assert!(
        store
            .reserve("8863203143", operation, "DELETE FROM t")
            .is_err()
    );
    fs::remove_file(&filename).unwrap();
    for index in 0..MAX_PER_BOT {
        fs::write(
            root.join(format!("8863203143.{index:032x}.json")),
            b"invalid",
        )
        .unwrap();
    }
    assert!(matches!(
        store
            .reserve("8863203143", operation, "DELETE FROM t")
            .unwrap(),
        Reservation::Full
    ));
    assert!(matches!(
        store
            .reserve("8973044179", operation, "DELETE FROM t")
            .unwrap(),
        Reservation::Fresh(_)
    ));
    drop(store);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn lost_or_unsafe_initialization_marker_blocks_restart_and_writes() {
    let root = root();
    let marker = root.join(".initialized");
    let store = Store::new(root.clone()).unwrap();
    fs::remove_file(&marker).unwrap();
    assert!(store.reserve(BOT, OPERATION, "DELETE FROM t").is_err());
    drop(store);
    assert!(Store::new(root.clone()).is_err());
    symlink("/etc/passwd", &marker).unwrap();
    assert!(Store::new(root.clone()).is_err());
    fs::remove_file(&marker).unwrap();
    fs::write(&marker, b"wrong version\n").unwrap();
    fs::set_permissions(&marker, fs::Permissions::from_mode(0o600)).unwrap();
    assert!(Store::new(root.clone()).is_err());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn discovery_is_bounded_bot_scoped_and_fails_closed_on_bad_names() {
    let root = root();
    let store = Store::new(root.clone()).unwrap();
    let second = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    store.reserve(BOT, second, "DELETE FROM t").unwrap();
    store.reserve(BOT, OPERATION, "DELETE FROM t").unwrap();
    store
        .reserve("8973044179", second, "DELETE FROM t")
        .unwrap();
    assert_eq!(store.operation_ids(BOT).unwrap(), vec![OPERATION, second]);
    assert_eq!(store.operation_ids("8973044179").unwrap(), vec![second]);
    assert!(store.operation_ids("../8863203143").is_err());
    let invalid = root.join(format!("{BOT}.invalid.json"));
    fs::write(&invalid, b"invalid").unwrap();
    assert!(store.operation_ids(BOT).is_err());
    assert_eq!(store.operation_ids("8973044179").unwrap(), vec![second]);
    fs::remove_file(invalid).unwrap();
    for index in 0..MAX_PER_BOT {
        fs::write(root.join(format!("{BOT}.{index:032x}.json")), b"invalid").unwrap();
    }
    assert!(store.operation_ids(BOT).is_err());
    fs::remove_file(root.join(".initialized")).unwrap();
    assert!(store.operation_ids("8973044179").is_err());
    drop(store);
    fs::remove_dir_all(root).unwrap();
}
