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
    path
}

#[test]
fn duplicate_reservations_cannot_execute_twice_and_survive_restart() {
    let root = root();
    let store = Arc::new(Store::new(root.clone()).unwrap());
    assert!(Store::new(root.clone()).is_err());
    let barrier = Arc::new(Barrier::new(8));
    let handles: Vec<_> = (0..8)
        .map(|_| {
            let store = store.clone();
            let barrier = barrier.clone();
            std::thread::spawn(move || {
                barrier.wait();
                store
                    .reserve(
                        "8863203143",
                        "0123456789abcdef0123456789abcdef",
                        "UPDATE t SET a=1",
                    )
                    .unwrap()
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
        store
            .reserve(
                "8863203143",
                "0123456789abcdef0123456789abcdef",
                "DELETE FROM t"
            )
            .unwrap(),
        Reservation::Conflict
    ));
    assert!(
        store
            .read("8973044179", "0123456789abcdef0123456789abcdef")
            .unwrap()
            .is_none()
    );
    drop(store);
    let store = Store::new(root.clone()).unwrap();
    assert_eq!(
        store
            .read("8863203143", "0123456789abcdef0123456789abcdef")
            .unwrap()
            .unwrap()
            .status,
        Outcome::Unconfirmed
    );
    store
        .finish("8863203143", "0123456789abcdef0123456789abcdef", Some(7))
        .unwrap();
    let record = store
        .read("8863203143", "0123456789abcdef0123456789abcdef")
        .unwrap()
        .unwrap();
    assert_eq!(record.status, Outcome::Completed);
    assert_eq!(record.public()["affectedRows"], 7);
    assert!(
        store
            .finish("8863203143", "0123456789abcdef0123456789abcdef", Some(7))
            .is_err()
    );
    let raw =
        fs::read_to_string(root.join("8863203143.0123456789abcdef0123456789abcdef.json")).unwrap();
    assert!(!raw.contains("UPDATE"));
    drop(store);
    let store = Store::new(root.clone()).unwrap();
    assert_eq!(
        store
            .read("8863203143", "0123456789abcdef0123456789abcdef")
            .unwrap()
            .unwrap()
            .status,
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
