use super::*;
use std::os::unix::fs::{PermissionsExt, symlink};

fn write_atomic(root: &Path, contents: &str) {
    let temp = root.join("next.json");
    fs::write(&temp, contents).unwrap();
    fs::set_permissions(&temp, fs::Permissions::from_mode(0o640)).unwrap();
    fs::rename(temp, root.join("databases.json")).unwrap();
}

#[test]
fn registry_reloads_atomic_updates_and_rejects_unsafe_or_invalid_files() {
    let root = std::env::temp_dir().join(format!("t4-database-registry-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    let owner = fs::metadata(&root).unwrap().uid();
    let path = root.join("databases.json");
    write_atomic(&root, r#"{"schema":1,"bindings":[]}"#);
    let registry = DynamicRegistry::new_owned(&path, owner).unwrap();
    let first = registry.snapshot().unwrap();
    assert!(Arc::ptr_eq(&first, &registry.snapshot().unwrap()));
    let registry = crate::database_registry::Registry::Dynamic(registry);
    let fence = Some(File::open(&path).unwrap());
    assert!(registry.ensure_write_snapshot(&first, &fence).is_ok());
    assert!(registry.ensure_write_snapshot(&first, &None).is_err());
    write_atomic(
        &root,
        r#"{"schema":1,"bindings":[{"botId":"8863203143","socket":"/run/mysql.sock","database":"one","username":"u","password":"secret","writable":true}]}"#,
    );
    let next = registry.snapshot().unwrap();
    assert!(!Arc::ptr_eq(&first, &next));
    assert_eq!(
        registry.ensure_write_snapshot(&first, &fence),
        Err(axum::http::StatusCode::CONFLICT)
    );
    assert!(next.editable_bots.contains("8863203143"));
    write_atomic(&root, "invalid");
    assert!(registry.snapshot().is_err());
    write_atomic(&root, r#"{"schema":1,"bindings":[]}"#);
    fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
    assert!(registry.snapshot().is_err());
    fs::set_permissions(&path, fs::Permissions::from_mode(0o640)).unwrap();
    fs::hard_link(&path, root.join("hardlink")).unwrap();
    assert!(registry.snapshot().is_err());
    fs::remove_file(root.join("hardlink")).unwrap();
    fs::remove_file(&path).unwrap();
    symlink("missing", &path).unwrap();
    assert!(registry.snapshot().is_err());
    fs::remove_file(&path).unwrap();
    write_atomic(&root, r#"{"schema":1,"bindings":[]}"#);
    fs::set_permissions(&root, fs::Permissions::from_mode(0o777)).unwrap();
    assert!(registry.snapshot().is_err());
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    fs::remove_dir_all(root).unwrap();
}
