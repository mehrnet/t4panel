use super::*;
use std::{fs, os::unix::fs::PermissionsExt};

const BOT: &str = "8863203143";
const OPERATION: &str = "0123456789abcdef0123456789abcdef";

fn root() -> PathBuf {
    let path = std::env::temp_dir().join(format!("t4-write-counts-{}", std::process::id()));
    fs::create_dir(&path).unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
    fs::write(path.join(".initialized"), b"t4panel-write-journal-v1\n").unwrap();
    fs::set_permissions(path.join(".initialized"), fs::Permissions::from_mode(0o600)).unwrap();
    path
}

#[test]
fn quota_counts_are_reused_and_invalidated_by_external_changes_and_failures() {
    let root = root();
    let store = Store::new(root.clone()).unwrap();
    let second = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let third = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    store.reserve(BOT, OPERATION, "DELETE FROM t").unwrap();
    store.finish(BOT, OPERATION, Some(1)).unwrap();
    store.reserve(BOT, second, "DELETE FROM t").unwrap();
    assert_eq!(store.lock.lock().unwrap().scans, 1);
    store.reserve("8973044179", second, "DELETE FROM t").unwrap();
    assert_eq!(store.lock.lock().unwrap().scans, 2);
    for index in 0..MAX_PER_BOT - 2 {
        fs::write(root.join(format!("{BOT}.{index:032x}.json")), b"invalid").unwrap();
    }
    assert!(matches!(store.reserve(BOT, third, "DELETE FROM t").unwrap(), Reservation::Full));
    assert_eq!(store.lock.lock().unwrap().scans, 3);
    fs::remove_file(root.join(format!("{BOT}.{:032x}.json", 0))).unwrap();
    assert!(matches!(store.reserve(BOT, third, "DELETE FROM t").unwrap(), Reservation::Fresh(_)));
    assert_eq!(store.lock.lock().unwrap().scans, 4);
    let temporary = root.join(format!(".{BOT}.{third}.{}.tmp", std::process::id()));
    fs::write(&temporary, b"interrupted").unwrap();
    assert!(store.finish(BOT, third, Some(1)).is_err());
    fs::remove_file(temporary).unwrap();
    store.finish(BOT, third, Some(1)).unwrap();
    assert!(matches!(store.reserve(BOT, OPERATION, "DELETE FROM t").unwrap(), Reservation::Existing(_)));
    assert_eq!(store.lock.lock().unwrap().scans, 4);
    store.reserve("8973044179", third, "DELETE FROM t").unwrap();
    assert_eq!(store.lock.lock().unwrap().scans, 5);
    drop(store);
    let reopened = Store::new(root.clone()).unwrap();
    assert!(matches!(reopened.reserve(BOT, second, "DELETE FROM t").unwrap(), Reservation::Existing(_)));
    assert!(matches!(reopened.reserve(BOT, "cccccccccccccccccccccccccccccccc", "DELETE FROM t").unwrap(), Reservation::Full));
    assert_eq!(reopened.lock.lock().unwrap().scans, 1);
    drop(reopened);
    fs::remove_dir_all(root).unwrap();
}
