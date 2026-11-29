use std::{
    collections::{HashMap, HashSet},
    fs::{self, File},
    io,
    os::unix::fs::MetadataExt,
    path::Path,
};

use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};

const MAX_WORKTREES: usize = 512;

pub(crate) fn from_env() -> io::Result<HashMap<String, File>> {
    let raw = std::env::var("T4PANEL_AGENT_WORKTREES").ok();
    let pilot = std::env::var_os("T4PANEL_AGENT_PILOT_WORKTREE");
    let parent =
        std::env::var_os("T4PANEL_AGENT_WORKTREE_PARENT").unwrap_or_else(|| "/t4panel".into());
    load_roots(
        raw.as_deref(),
        pilot.as_deref().map(Path::new),
        Path::new(&parent),
    )
}

fn load_roots(
    raw: Option<&str>,
    pilot: Option<&Path>,
    parent_path: &Path,
) -> io::Result<HashMap<String, File>> {
    let configured = configuration(raw, pilot, parent_path)?;
    if configured.is_empty() {
        return Ok(HashMap::new());
    }
    let parent = open_parent(parent_path)?;
    let mut identities = HashSet::new();
    configured
        .into_keys()
        .map(|bot| {
            let root = open_bot(&parent, &bot, &mut identities)?;
            Ok((bot, root))
        })
        .collect()
}

fn open_parent(path: &Path) -> io::Result<File> {
    if !path.is_absolute() || path == Path::new("/") || fs::canonicalize(path)? != path {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let root = File::open("/")?;
    let relative = path
        .strip_prefix("/")
        .map_err(|_| io::ErrorKind::InvalidInput)?;
    let fd = openat2(
        &root,
        relative,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS,
    )?;
    let parent = File::from(fd);
    if !parent.metadata()?.is_dir() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(parent)
}

fn configuration(
    raw: Option<&str>,
    pilot: Option<&Path>,
    parent: &Path,
) -> io::Result<HashMap<String, String>> {
    let mut configured = match raw {
        Some(value) => serde_json::from_str::<HashMap<String, String>>(value)
            .map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))?,
        None => HashMap::new(),
    };
    if let Some(path) = pilot {
        let value = path
            .to_str()
            .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?;
        if configured
            .insert(crate::worktree::BOT.to_owned(), value.to_owned())
            .is_some_and(|previous| previous != value)
        {
            return Err(io::ErrorKind::InvalidInput.into());
        }
    }
    if configured.len() > MAX_WORKTREES
        || configured
            .iter()
            .any(|(bot, path)| !valid_bot_id(bot) || Path::new(path) != parent.join(bot))
    {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(configured)
}

fn open_bot(parent: &File, bot: &str, identities: &mut HashSet<(u64, u64)>) -> io::Result<File> {
    let fd = openat2(
        parent,
        bot,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS,
    )?;
    let root = File::from(fd);
    let metadata = root.metadata()?;
    if !metadata.is_dir() || !identities.insert((metadata.dev(), metadata.ino())) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(root)
}

fn valid_bot_id(bot: &str) -> bool {
    (1..=20).contains(&bot.len())
        && !bot.starts_with('0')
        && bot.bytes().all(|byte| byte.is_ascii_digit())
}

#[cfg(test)]
mod tests {
    use super::*;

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
        crate::worktree_actions::execute(roots.get("8863203143").unwrap(), action("create"))
            .unwrap();
        assert!(
            crate::worktree_actions::execute(
                roots.get("8973044179").unwrap(),
                action("delete_file")
            )
            .is_err()
        );
        fs::remove_dir_all(parent).unwrap();
    }

    fn action(name: &str) -> crate::worktree_actions::Action {
        crate::worktree_actions::Action {
            action: name.into(),
            path: "private.txt".into(),
            destination: None,
            data: None,
        }
    }

    #[test]
    fn rejects_shared_nested_symlink_and_invalid_roots() {
        let parent =
            std::env::temp_dir().join(format!("t4-registry-invalid-{}", std::process::id()));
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
}
