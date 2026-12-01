use super::*;
use std::os::unix::fs::PermissionsExt;

#[test]
fn journal_survives_reload_and_rejects_unsafe_state() {
    let root = std::env::temp_dir().join(format!("t4panel-fault-journal-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    let path = root.join("faults.json");
    let owner = fs::metadata(&root).unwrap().uid();
    assert!(load_owned(&path, owner).unwrap().is_empty());
    let bots = HashSet::from(["8863203143".to_owned(), "8973044179".to_owned()]);
    save(&path, &bots).unwrap();
    assert_eq!(load_owned(&path, owner).unwrap(), bots);
    save(&path, &HashSet::from(["8863203143".to_owned()])).unwrap();
    assert_eq!(load_owned(&path, owner).unwrap().len(), 1);
    fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
    assert!(load_owned(&path, owner).is_err());
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
    fs::write(&path, r#"{"schema":1,"bots":["8863203143","8863203143"]}"#).unwrap();
    assert!(load_owned(&path, owner).is_err());
    fs::remove_file(&path).unwrap();
    std::os::unix::fs::symlink("missing", &path).unwrap();
    assert!(load_owned(&path, owner).is_err());
    fs::remove_dir_all(root).unwrap();
}
