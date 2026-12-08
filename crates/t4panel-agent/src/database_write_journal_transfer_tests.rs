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
