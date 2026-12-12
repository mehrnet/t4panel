use super::*;
use std::{
    fs,
    os::unix::fs::{PermissionsExt, symlink},
};

#[test]
fn incomplete_import_blocks_existing_access_and_agent_restart() {
    let root = std::env::temp_dir().join(format!("t4-write-import-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    fs::write(root.join(".initialized"), b"t4panel-write-journal-v1\n").unwrap();
    fs::set_permissions(root.join(".initialized"), fs::Permissions::from_mode(0o600)).unwrap();
    let store = Store::new(root.clone()).unwrap();
    fs::write(root.join(".import-pending"), b"fixture").unwrap();
    assert!(
        store
            .reserve(
                "8863203143",
                "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "DELETE FROM t"
            )
            .is_err()
    );
    drop(store);
    assert!(Store::new(root.clone()).is_err());
    fs::remove_file(root.join(".import-pending")).unwrap();
    symlink("missing", root.join(".import-pending")).unwrap();
    assert!(Store::new(root.clone()).is_err());
    fs::remove_file(root.join(".import-pending")).unwrap();
    assert!(Store::new(root.clone()).is_ok());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn bot_scoped_import_blocks_only_its_bot_across_restart() {
    let root = std::env::temp_dir().join(format!("t4-bot-write-import-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    fs::write(root.join(".initialized"), b"t4panel-write-journal-v1\n").unwrap();
    fs::set_permissions(root.join(".initialized"), fs::Permissions::from_mode(0o600)).unwrap();
    let bot = "8863203143";
    let peer = "8973044179";
    let operation = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let marker = root.join(format!(".import-pending-{bot}"));
    let store = Store::new(root.clone()).unwrap();
    assert!(matches!(
        store.reserve(bot, operation, "UPDATE t").unwrap(),
        Reservation::Fresh(_)
    ));
    fs::write(&marker, b"fixture").unwrap();
    assert!(store.read(bot, operation).is_err());
    assert!(store.operation_ids(bot).is_err());
    assert!(store.finish(bot, operation, Some(1)).is_err());
    assert!(store.reserve(bot, operation, "UPDATE t").is_err());
    assert!(matches!(
        store.reserve(peer, operation, "UPDATE t").unwrap(),
        Reservation::Fresh(_)
    ));
    store.finish(peer, operation, Some(1)).unwrap();
    drop(store);
    let store = Store::new(root.clone()).unwrap();
    assert!(store.read(bot, operation).is_err());
    assert!(store.read(peer, operation).unwrap().is_some());
    fs::remove_file(&marker).unwrap();
    symlink("missing", &marker).unwrap();
    assert!(store.operation_ids(bot).is_err());
    assert!(store.operation_ids(peer).is_ok());
    fs::remove_file(&marker).unwrap();
    assert!(store.read(bot, operation).unwrap().is_some());
    drop(store);
    fs::remove_dir_all(root).unwrap();
}
