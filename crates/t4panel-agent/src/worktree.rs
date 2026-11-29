use std::{fs::File, io, io::Read, os::unix::fs::MetadataExt};

use rustix::fs::{Dir, Mode, OFlags, ResolveFlags, openat2};
use serde_json::{Value, json};

pub(crate) const BOT: &str = "8863203143";
const PREVIEW_BYTES: u64 = 1024 * 1024;
const MAX_ENTRIES: usize = 20_000;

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
