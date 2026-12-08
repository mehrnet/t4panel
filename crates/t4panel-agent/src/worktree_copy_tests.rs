use super::*;
use rustix::fs::fgetxattr;
use std::os::unix::fs::PermissionsExt;

#[test]
fn single_file_copy_preserves_posix_acl_when_supported() {
    let dir = std::env::temp_dir().join(format!("t4-copy-acl-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    std::fs::write(dir.join("source"), b"acl").unwrap();
    let status = std::process::Command::new("setfacl")
        .args(["-m", "u:12345:r--"])
        .arg(dir.join("source"))
        .status();
    if status.is_ok_and(|s| s.success()) {
        let root = File::open(&dir).unwrap();
        let source = File::open(dir.join("source")).unwrap();
        copy_one(&source, &root, &root, "copy").unwrap();
        let output = File::open(dir.join("copy")).unwrap();
        let mut before = [0u8; 4096];
        let mut after = [0u8; 4096];
        let a = fgetxattr(&source, "system.posix_acl_access", &mut before[..]).unwrap();
        let b = fgetxattr(&output, "system.posix_acl_access", &mut after[..]).unwrap();
        assert_eq!(&before[..a], &after[..b]);
    }
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn single_file_copy_preserves_mode_and_rejects_unsafe_sources() {
    let dir = std::env::temp_dir().join(format!("t4-copy-file-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    std::fs::write(dir.join("source"), b"content").unwrap();
    std::fs::set_permissions(dir.join("source"), std::fs::Permissions::from_mode(0o640)).unwrap();
    let root = File::open(&dir).unwrap();
    let source = File::open(dir.join("source")).unwrap();
    copy_one(&source, &root, &root, "copy").unwrap();
    assert_eq!(std::fs::read(dir.join("copy")).unwrap(), b"content");
    assert_eq!(
        std::fs::metadata(dir.join("copy")).unwrap().mode() & 0o777,
        0o640
    );
    assert!(copy_one(&source, &root, &root, "copy").is_err());
    std::fs::set_permissions(dir.join("source"), std::fs::Permissions::from_mode(0o4640)).unwrap();
    assert!(copy_one(&source, &root, &root, "special-copy").is_err());
    std::fs::set_permissions(dir.join("source"), std::fs::Permissions::from_mode(0o640)).unwrap();
    std::fs::hard_link(dir.join("source"), dir.join("hardlink")).unwrap();
    assert!(copy_one(&source, &root, &root, "hard-copy").is_err());
    assert!(!dir.join("hard-copy").exists());
    let huge = std::fs::File::create(dir.join("huge")).unwrap();
    huge.set_len(10 * 1024 * 1024 + 1).unwrap();
    assert!(
        copy_one(
            &File::open(dir.join("huge")).unwrap(),
            &root,
            &root,
            "huge-copy"
        )
        .is_err()
    );
    assert!(!dir.join("huge-copy").exists());
    assert!(!std::fs::read_dir(&dir).unwrap().any(|entry| {
        entry
            .unwrap()
            .file_name()
            .to_string_lossy()
            .starts_with(".t4panel-copy-")
    }));
    std::fs::remove_dir_all(dir).unwrap();
}
#[test]
fn copies_nested_files_without_following_links_or_overwriting() {
    let dir = std::env::temp_dir().join(format!("t4-copy-{}", std::process::id()));
    std::fs::create_dir_all(dir.join("source/nested")).unwrap();
    std::fs::write(dir.join("source/nested/data"), b"hello").unwrap();
    let root = File::open(&dir).unwrap();
    copy(&root, &root, "source", "copy").unwrap();
    assert_eq!(
        std::fs::read(dir.join("copy/nested/data")).unwrap(),
        b"hello"
    );
    assert!(copy(&root, &root, "source", "copy").is_err());
    assert!(copy(&root, &root, "source", "source/child").is_err());
    std::os::unix::fs::symlink("/etc/passwd", dir.join("source/link")).unwrap();
    assert!(copy(&root, &root, "source", "bad").is_err());
    assert!(!dir.join("bad").exists());
    assert!(!std::fs::read_dir(&dir).unwrap().any(|entry| {
        entry
            .unwrap()
            .file_name()
            .to_string_lossy()
            .starts_with(".t4panel-copy-")
    }));
    std::fs::remove_dir_all(dir).unwrap();
}
