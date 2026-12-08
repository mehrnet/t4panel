use super::*;

fn action(name: &str) -> crate::worktree_actions::Action {
    crate::worktree_actions::Action {
        action: name.into(),
        path: "private.txt".into(),
        destination: None,
        data: None,
    }
}

#[test]
fn distinct_bot_roots_cannot_operate_on_each_other() {
    let parent = std::env::temp_dir().join(format!("t4-registry-{}", std::process::id()));
    let first = parent.join("8863203143");
    let second = parent.join("8973044179");
    fs::create_dir_all(&first).unwrap();
    fs::create_dir_all(&second).unwrap();
    let raw = serde_json::json!({
        "8863203143": first.to_string_lossy(),
        "8973044179": second.to_string_lossy()
    })
    .to_string();
    let roots = load_roots(Some(&raw), None, &parent).unwrap();
    crate::worktree_actions::execute(
        roots.get("8863203143").unwrap(),
        Some(roots.get("8863203143").unwrap()),
        action("create"),
    )
    .unwrap();
    assert!(
        crate::worktree_actions::execute(
            roots.get("8973044179").unwrap(),
            None,
            action("delete_file")
        )
        .is_err()
    );
    fs::remove_dir_all(parent).unwrap();
}

#[test]
fn rejects_shared_nested_symlink_and_invalid_roots() {
    let parent = std::env::temp_dir().join(format!("t4-registry-invalid-{}", std::process::id()));
    assert!(open_parent(Path::new("/")).is_err());
    fs::create_dir_all(parent.join("8863203143")).unwrap();
    fs::create_dir_all(parent.join("8973044179")).unwrap();
    let first = parent.join("8863203143");
    let second = parent.join("8973044179");
    let shared = serde_json::json!({
        "8863203143": first.to_string_lossy(),
        "8973044179": first.to_string_lossy()
    })
    .to_string();
    assert!(load_roots(Some(&shared), None, &parent).is_err());
    let nested = serde_json::json!({
        "8863203143": first.to_string_lossy(),
        "8973044179": first.join("child").to_string_lossy()
    })
    .to_string();
    assert!(load_roots(Some(&nested), None, &parent).is_err());
    let invalid = serde_json::json!({"bad-id": second.to_string_lossy()}).to_string();
    assert!(load_roots(Some(&invalid), None, &parent).is_err());
    let outside = parent.with_extension("outside");
    fs::create_dir_all(&outside).unwrap();
    fs::remove_dir(&second).unwrap();
    std::os::unix::fs::symlink(&outside, &second).unwrap();
    let linked = serde_json::json!({"8973044179": second.to_string_lossy()}).to_string();
    assert!(load_roots(Some(&linked), None, &parent).is_err());
    fs::remove_file(second).unwrap();
    fs::remove_dir_all(outside).unwrap();
    fs::remove_dir_all(parent).unwrap();
}

#[test]
fn legacy_pilot_path_maps_to_the_original_bot() {
    assert!(
        load_roots(None, None, Path::new("/missing-parent"))
            .unwrap()
            .is_empty()
    );
    let parent = std::env::temp_dir().join(format!("t4-registry-pilot-{}", std::process::id()));
    let path = parent.join(crate::worktree::BOT);
    fs::create_dir_all(&path).unwrap();
    let roots = load_roots(None, Some(&path), &parent).unwrap();
    assert!(roots.contains_key(crate::worktree::BOT));
    fs::remove_dir_all(parent).unwrap();
}

#[test]
fn dynamic_registry_discovers_a_later_bot_directory() {
    let parent = std::env::temp_dir().join(format!("t4-registry-dynamic-{}", std::process::id()));
    fs::create_dir_all(&parent).unwrap();
    let registry = Registry {
        roots: HashMap::new(),
        dynamic_parent: Some(open_parent(&parent).unwrap()),
        staging_parent: Some(open_parent(&parent).unwrap()),
        staging_instance: Mutex::new(None),
    };
    let bot = "7654321098";
    fs::create_dir(parent.join(bot)).unwrap();
    assert!(registry.open(bot).unwrap().is_some());
    assert!(registry.open("bad-id").unwrap().is_none());
    let outside = parent.with_extension("outside");
    fs::create_dir(&outside).unwrap();
    std::os::unix::fs::symlink(&outside, parent.join("7654321099")).unwrap();
    assert!(registry.open("7654321099").is_err());
    fs::remove_dir_all(outside).unwrap();
    fs::remove_dir_all(parent).unwrap();
}
