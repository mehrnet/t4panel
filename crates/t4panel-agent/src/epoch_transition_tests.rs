use super::*;
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};

#[test]
fn transition_is_bounded_to_one_bot_epoch_and_session_deadline() {
    let root = std::env::temp_dir().join(format!("t4-epoch-transition-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
    let owner = fs::metadata(&root).unwrap().uid();
    let bot = "8863203143";
    let file = root.join(format!("{bot}.legacy"));
    assert!(!read_from(&root, bot, owner, 5, 100, 200).unwrap());
    fs::write(&file, "5 1000\n").unwrap();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
    assert!(read_from(&root, bot, owner, 5, 100, 1000).unwrap());
    assert!(!read_from(&root, bot, owner, 6, 100, 200).unwrap());
    assert!(!read_from(&root, bot, owner, 5, 1000, 1000).unwrap());
    assert!(!read_from(&root, bot, owner, 5, 100, 1001).unwrap());
    assert!(!read_from(&root, "8973044179", owner, 5, 100, 200).unwrap());
    fs::write(&file, "5 50000\n").unwrap();
    assert!(!read_from(&root, bot, owner, 5, 100, 200).unwrap());
    fs::write(&file, "05 1000\n").unwrap();
    assert!(read_from(&root, bot, owner, 5, 100, 200).is_err());
    fs::write(&file, "5 1000\n").unwrap();
    fs::set_permissions(&file, fs::Permissions::from_mode(0o666)).unwrap();
    assert!(read_from(&root, bot, owner, 5, 100, 200).is_err());
    fs::remove_file(&file).unwrap();
    symlink("missing", &file).unwrap();
    assert!(read_from(&root, bot, owner, 5, 100, 200).is_err());
    fs::remove_dir_all(root).unwrap();
}
