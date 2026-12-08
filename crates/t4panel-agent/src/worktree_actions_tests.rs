use super::*;

#[test]
fn operations_stay_in_tree_and_never_overwrite() {
    let dir = std::env::temp_dir().join(format!("t4-actions-{}", std::process::id()));
    std::fs::create_dir(&dir).unwrap();
    let root = File::open(&dir).unwrap();
    let act = |action: &str, path: &str, destination: Option<&str>| Action {
        action: action.into(),
        path: path.into(),
        destination: destination.map(str::to_string),
        data: None,
    };
    let perform = |action| execute(&root, Some(&root), action);
    perform(act("mkdir", "sub", None)).unwrap();
    perform(act("create", "sub/a", None)).unwrap();
    let upload = Action {
        action: "upload".into(),
        path: "binary".into(),
        destination: None,
        data: Some(STANDARD.encode([0, 255, 42])),
    };
    perform(upload).unwrap();
    assert_eq!(std::fs::read(dir.join("binary")).unwrap(), [0, 255, 42]);
    std::os::unix::fs::symlink("/etc", dir.join("link")).unwrap();
    assert!(perform(act("create", "link/escape", None)).is_err());
    assert!(perform(act("create", "sub/a", None)).is_err());
    perform(act("copy", "sub/a", Some("b"))).unwrap();
    assert!(perform(act("move", "b", Some("sub/a"))).is_err());
    assert!(perform(act("create", "../escape", None)).is_err());
    assert!(perform(act("delete_directory", "sub", None)).is_err());
    assert!(perform(act("move_directory", "link", Some("linked"))).is_err());
    assert!(perform(act("move_directory", "sub", Some("sub/nested"))).is_err());
    perform(act("move_directory", "sub", Some("renamed"))).unwrap();
    assert!(dir.join("renamed/a").exists());
    perform(act("move_directory", "renamed", Some("sub"))).unwrap();
    perform(act("delete_file", "sub/a", None)).unwrap();
    perform(act("delete_directory", "sub", None)).unwrap();
    std::fs::remove_dir_all(dir).unwrap();
}
