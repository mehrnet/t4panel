use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, Read},
    path::Path,
};

pub(crate) const MAX_BYTES: usize = 64 * 1024;

pub(crate) fn bounded_text<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    value[key].as_str().filter(|text| text.len() <= MAX_BYTES)
}

pub fn listing(
    root: &File,
    bot: &str,
    edits: Option<&crate::file_edits::Edits>,
) -> io::Result<Value> {
    let entries = manifest(root, bot)?;
    Ok(json!({"entries": entries.into_iter().map(|(path, origin)| {
        let bytes = edits.and_then(|store| store.size(bot, &path))
            .or_else(|| open_file(root, &format!("{bot}/{origin}/{path}")).ok()?.metadata().ok().map(|m| m.len()));
        json!({"path": path, "origin": origin, "bytes": bytes})
    }).collect::<Vec<_>>() }))
}

pub fn preview(root: &File, bot: &str, path: &str) -> io::Result<Value> {
    if !allowed_path(path) {
        return Err(invalid());
    }
    let origin = manifest(root, bot)?
        .into_iter()
        .find_map(|(entry, origin)| (entry == path).then_some(origin))
        .ok_or_else(invalid)?;
    let text = read_text(root, &format!("{bot}/{origin}/{path}"))?;
    Ok(json!({"path": path, "origin": origin, "text": text}))
}

fn manifest(root: &File, bot: &str) -> io::Result<Vec<(String, &'static str)>> {
    let raw = read_text(root, &format!("{bot}/manifest.json"))?;
    let parsed: Value = serde_json::from_str(&raw)?;
    let object = parsed
        .as_object()
        .filter(|entries| entries.len() <= 100)
        .ok_or_else(invalid)?;
    object
        .iter()
        .map(|(path, origin)| {
            if !allowed_path(path) {
                return Err(invalid());
            }
            let origin = match origin.as_str() {
                Some("shared") => "shared",
                Some("private") => "private",
                _ => return Err(invalid()),
            };
            Ok((path.clone(), origin))
        })
        .collect()
}

fn allowed_path(path: &str) -> bool {
    path.len() <= 240
        && path.split('/').all(|part| {
            !part.is_empty()
                && !part.starts_with('.')
                && part
                    .bytes()
                    .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
                && !matches!(
                    part.to_ascii_lowercase().as_str(),
                    "config" | "secrets" | "credentials"
                )
        })
        && Path::new(path)
            .extension()
            .and_then(|ext| ext.to_str())
            .is_some_and(|ext| {
                matches!(
                    ext,
                    "php" | "html" | "css" | "js" | "txt" | "md" | "json" | "lock" | "sh" | "svg"
                )
            })
        && Path::new(path)
            .file_stem()
            .and_then(|stem| stem.to_str())
            .is_some_and(|stem| {
                let stem = stem.to_ascii_lowercase();
                !["config", "secret", "credential", "token", "password"]
                    .iter()
                    .any(|word| stem.contains(word))
            })
}

fn open_file(root: &File, path: &str) -> io::Result<File> {
    let fd = openat2(
        root,
        path,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    let file = File::from(fd);
    if !file.metadata()?.is_file() {
        return Err(invalid());
    }
    Ok(file)
}

fn read_text(root: &File, path: &str) -> io::Result<String> {
    read_text_bounded(root, path, MAX_BYTES)
}

fn read_text_bounded(root: &File, path: &str, limit: usize) -> io::Result<String> {
    let file = open_file(root, path)?;
    let mut bytes = Vec::new();
    file.take((limit + 1) as u64).read_to_end(&mut bytes)?;
    if bytes.len() > limit {
        return Err(invalid());
    }
    String::from_utf8(bytes).map_err(|_| invalid())
}

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "file unavailable")
}
