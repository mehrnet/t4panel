use std::{
    collections::{HashMap, HashSet},
    fs::{self, File},
    io,
    io::Read,
    os::unix::fs::MetadataExt,
    path::Path,
};

use rustix::fs::{Dir, Mode, OFlags, ResolveFlags, openat2};
use serde_json::{Value, json};

pub(crate) const BOT: &str = "8863203143";
const PREVIEW_BYTES: u64 = 1024 * 1024;
const MAX_ENTRIES: usize = 20_000;
const MAX_WORKTREES: usize = 512;

pub(crate) fn from_env() -> io::Result<HashMap<String, File>> {
    let raw = std::env::var("T4PANEL_AGENT_WORKTREES").ok();
    let pilot = std::env::var_os("T4PANEL_AGENT_PILOT_WORKTREE");
    load_roots(raw.as_deref(), pilot.as_deref().map(Path::new))
}

fn load_roots(raw: Option<&str>, pilot: Option<&Path>) -> io::Result<HashMap<String, File>> {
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
            .insert(BOT.to_owned(), value.to_owned())
            .is_some_and(|previous| previous != value)
        {
            return Err(io::ErrorKind::InvalidInput.into());
        }
    }
    if configured.len() > MAX_WORKTREES {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let mut roots: Vec<std::path::PathBuf> = Vec::new();
    let mut identities = HashSet::new();
    configured
        .into_iter()
        .map(|(bot, value)| {
            if !valid_bot_id(&bot) {
                return Err(io::ErrorKind::InvalidInput.into());
            }
            let path = Path::new(&value);
            let canonical = fs::canonicalize(path)?;
            let metadata = fs::symlink_metadata(path)?;
            if !path.is_absolute()
                || canonical != path
                || metadata.file_type().is_symlink()
                || !metadata.is_dir()
                || !identities.insert((metadata.dev(), metadata.ino()))
                || roots
                    .iter()
                    .any(|root| root.starts_with(&canonical) || canonical.starts_with(root))
            {
                return Err(io::ErrorKind::InvalidInput.into());
            }
            roots.push(canonical);
            Ok((bot, File::open(path)?))
        })
        .collect()
}

fn valid_bot_id(bot: &str) -> bool {
    (1..=20).contains(&bot.len())
        && !bot.starts_with('0')
        && bot.bytes().all(|byte| byte.is_ascii_digit())
}

fn open(root: &File, path: &str) -> io::Result<File> {
    Ok(File::from(openat2(
        root,
        path,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?))
}

pub(crate) fn read(tree: &File, path: Option<&str>) -> io::Result<Value> {
    if let Some(path) = path {
        return preview(tree, path);
    }
    let mut entries = Vec::new();
    walk(tree, "", 0, &mut entries)?;
    entries.sort_unstable_by(|a, b| a["path"].as_str().cmp(&b["path"].as_str()));
    Ok(json!({"entries": entries, "writable": true}))
}

fn walk(dir: &File, prefix: &str, depth: usize, entries: &mut Vec<Value>) -> io::Result<()> {
    for entry in Dir::read_from(dir)? {
        let entry = entry?;
        let Ok(name) = entry.file_name().to_str() else {
            continue;
        };
        if matches!(name, "." | "..") {
            continue;
        }
        if entries.len() >= MAX_ENTRIES || depth >= 64 {
            return Err(io::Error::other("worktree listing exceeds limits"));
        }
        let path = format!("{prefix}{name}");
        let Ok(file) = open(dir, name) else { continue };
        let metadata = file.metadata()?;
        if metadata.is_dir() {
            entries.push(json!({"path": path, "directory": true}));
            walk(&file, &format!("{path}/"), depth + 1, entries)?;
        } else if metadata.is_file() && metadata.nlink() == 1 {
            entries.push(json!({"path": path, "bytes": metadata.len()}));
        }
    }
    Ok(())
}

fn preview(tree: &File, path: &str) -> io::Result<Value> {
    if path.split('/').any(|part| matches!(part, "" | "." | "..")) {
        return Err(io::ErrorKind::NotFound.into());
    }
    let file = open(tree, path)?;
    let metadata = file.metadata()?;
    if !metadata.is_file() || metadata.nlink() != 1 {
        return Err(io::ErrorKind::NotFound.into());
    }
    let mut bytes = Vec::new();
    file.take(PREVIEW_BYTES + 1).read_to_end(&mut bytes)?;
    let text = if bytes.len() as u64 <= PREVIEW_BYTES && !bytes.contains(&0) {
        String::from_utf8(bytes).ok()
    } else {
        None
    };
    Ok(json!({"path": path, "text": text, "bytes": metadata.len(), "editable": text.is_some()}))
}

#[cfg(test)]
mod registry_tests {
    use super::*;

    #[test]
    fn registry_binds_distinct_bots_to_distinct_directories() {
        let base = std::env::temp_dir().join(format!("t4-registry-{}", std::process::id()));
        let first = base.join("first");
        let second = base.join("second");
        fs::create_dir_all(&first).unwrap();
        fs::create_dir_all(&second).unwrap();
        let raw = serde_json::json!({
            "8863203143": first.to_string_lossy(),
            "8973044179": second.to_string_lossy()
        })
        .to_string();
        let roots = load_roots(Some(&raw), None).unwrap();
        assert_eq!(roots.len(), 2);
        assert!(roots.contains_key("8863203143"));
        assert!(roots.contains_key("8973044179"));
        crate::worktree_actions::execute(
            roots.get("8863203143").unwrap(),
            crate::worktree_actions::Action {
                action: "create".into(),
                path: "private.txt".into(),
                destination: None,
                data: None,
            },
        )
        .unwrap();
        assert!(
            crate::worktree_actions::execute(
                roots.get("8973044179").unwrap(),
                crate::worktree_actions::Action {
                    action: "delete_file".into(),
                    path: "private.txt".into(),
                    destination: None,
                    data: None,
                },
            )
            .is_err()
        );
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn registry_rejects_bad_ids_shared_roots_and_symlinks() {
        let base = std::env::temp_dir().join(format!("t4-registry-invalid-{}", std::process::id()));
        fs::create_dir_all(&base).unwrap();
        let path = base.to_string_lossy();
        let shared = serde_json::json!({"8863203143": path, "8973044179": path}).to_string();
        assert!(load_roots(Some(&shared), None).is_err());
        let child = base.join("child");
        fs::create_dir(&child).unwrap();
        let nested = serde_json::json!({
            "8863203143": base.to_string_lossy(),
            "8973044179": child.to_string_lossy()
        })
        .to_string();
        assert!(load_roots(Some(&nested), None).is_err());
        let invalid = serde_json::json!({"bot-886": path}).to_string();
        assert!(load_roots(Some(&invalid), None).is_err());
        let alias = base.with_extension("link");
        std::os::unix::fs::symlink(&base, &alias).unwrap();
        let linked = serde_json::json!({"8863203143": alias.to_string_lossy()}).to_string();
        assert!(load_roots(Some(&linked), None).is_err());
        fs::remove_file(alias).unwrap();
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn pilot_environment_maps_to_the_original_bot_id() {
        let base = std::env::temp_dir().join(format!("t4-registry-pilot-{}", std::process::id()));
        fs::create_dir_all(&base).unwrap();
        let roots = load_roots(None, Some(&base)).unwrap();
        assert!(roots.contains_key(BOT));
        fs::remove_dir_all(base).unwrap();
    }
}
