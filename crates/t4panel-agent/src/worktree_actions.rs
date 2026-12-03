use base64::{Engine as _, engine::general_purpose::STANDARD};
use rustix::fs::{
    AtFlags, Mode, OFlags, RenameFlags, ResolveFlags, mkdirat, openat2, renameat_with, unlinkat,
};
use serde::Deserialize;
use std::{
    fs::File,
    io::{self, Write},
    os::unix::fs::MetadataExt,
    sync::atomic::{AtomicU64, Ordering},
};

const LIMIT: usize = 10 * 1024 * 1024;
static NEXT: AtomicU64 = AtomicU64::new(0);
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Action {
    pub action: String,
    pub path: String,
    pub destination: Option<String>,
    pub data: Option<String>,
}

pub(crate) fn parent<'a>(root: &File, path: &'a str) -> io::Result<(File, &'a str)> {
    if path.len() > 4096 || path.split('/').any(|part| matches!(part, "" | "." | "..")) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (dir, name) = path.rsplit_once('/').unwrap_or((".", path));
    let parent = openat2(
        root,
        dir,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    Ok((File::from(parent), name))
}
pub(crate) fn open_file(parent: &File, name: &str) -> io::Result<File> {
    let file = File::from(openat2(
        parent,
        name,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let meta = file.metadata()?;
    if !meta.is_file() || meta.nlink() != 1 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(file)
}
fn create(parent: &File, name: &str, bytes: &[u8]) -> io::Result<()> {
    if bytes.len() > LIMIT {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let temp = format!(
        ".t4panel-create-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let mut file = File::from(openat2(
        parent,
        temp.as_str(),
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC,
        Mode::from_bits_truncate(0o660),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let result = file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .and_then(|()| {
            renameat_with(parent, temp.as_str(), parent, name, RenameFlags::NOREPLACE)
                .map_err(Into::into)
        });
    if result.is_err() {
        let _ = unlinkat(parent, temp.as_str(), AtFlags::empty());
    }
    result?;
    parent.sync_all()
}
pub(crate) fn execute(root: &File, action: Action) -> io::Result<()> {
    let _guard = crate::worktree_save::LOCK
        .lock()
        .map_err(|_| io::Error::other("file lock unavailable"))?;
    let (source, name) = parent(root, &action.path)?;
    match action.action.as_str() {
        "mkdir" => {
            mkdirat(&source, name, Mode::from_bits_truncate(0o770))?;
            source.sync_all()
        }
        "create" => create(&source, name, &[]),
        "upload" => {
            let raw = action.data.ok_or(io::ErrorKind::InvalidInput)?;
            if raw.len() > LIMIT.div_ceil(3) * 4 {
                return Err(io::ErrorKind::InvalidInput.into());
            }
            let data = STANDARD
                .decode(raw)
                .map_err(|_| io::ErrorKind::InvalidInput)?;
            create(&source, name, &data)
        }
        "delete_file" => {
            let _file = open_file(&source, name)?;
            unlinkat(&source, name, AtFlags::empty())?;
            source.sync_all()
        }
        "delete_directory" => delete_directory(&source, name),
        "copy_directory" => crate::worktree_copy::copy(
            root,
            &action.path,
            action
                .destination
                .as_deref()
                .ok_or(io::ErrorKind::InvalidInput)?,
        ),
        "move" | "copy" | "move_directory" => transfer(
            root,
            action
                .destination
                .as_deref()
                .ok_or(io::ErrorKind::InvalidInput)?,
            &source,
            name,
            &action.action,
        ),
        _ => Err(io::ErrorKind::InvalidInput.into()),
    }
}
fn delete_directory(source: &File, name: &str) -> io::Result<()> {
    let _directory = openat2(
        source,
        name,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    unlinkat(source, name, AtFlags::REMOVEDIR)?;
    source.sync_all()
}
fn transfer(root: &File, path: &str, source: &File, name: &str, action: &str) -> io::Result<()> {
    let (dest, target) = parent(root, path)?;
    if action == "copy" {
        let file = open_file(source, name)?;
        crate::worktree_copy::copy_one(&file, &dest, target)
    } else {
        if action == "move_directory" {
            let _dir = openat2(
                source,
                name,
                OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
                Mode::empty(),
                ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
            )?;
        } else {
            let _file = open_file(source, name)?;
        }
        renameat_with(source, name, &dest, target, RenameFlags::NOREPLACE)?;
        source.sync_all()?;
        dest.sync_all()
    }
}
pub(crate) async fn handle(
    axum::extract::State(state): axum::extract::State<std::sync::Arc<crate::service::FileAccess>>,
    axum::extract::Path(bot): axum::extract::Path<String>,
    headers: axum::http::HeaderMap,
    axum::Json(action): axum::Json<Action>,
) -> Result<axum::Json<serde_json::Value>, axum::http::StatusCode> {
    use axum::http::{StatusCode, header};
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    let owns_bot = crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
        .is_some_and(|(subject, _)| subject == bot);
    if !owns_bot {
        return Err(StatusCode::UNAUTHORIZED);
    }
    tokio::task::spawn_blocking(move || {
        let _fence =
            crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
        let root = state
            .worktrees
            .open(&bot)
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
            .ok_or(StatusCode::NOT_FOUND)?;
        execute(&root, action).map_err(|error| match error.kind() {
            io::ErrorKind::AlreadyExists | io::ErrorKind::DirectoryNotEmpty => StatusCode::CONFLICT,
            io::ErrorKind::InvalidInput => StatusCode::BAD_REQUEST,
            io::ErrorKind::NotFound => StatusCode::NOT_FOUND,
            io::ErrorKind::PermissionDenied => StatusCode::FORBIDDEN,
            _ => StatusCode::SERVICE_UNAVAILABLE,
        })?;
        Ok(axum::Json(serde_json::json!({"ok":true})))
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
}

#[cfg(test)]
mod tests {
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
        execute(&root, act("mkdir", "sub", None)).unwrap();
        execute(&root, act("create", "sub/a", None)).unwrap();
        let upload = Action {
            action: "upload".into(),
            path: "binary".into(),
            destination: None,
            data: Some(STANDARD.encode([0, 255, 42])),
        };
        execute(&root, upload).unwrap();
        assert_eq!(std::fs::read(dir.join("binary")).unwrap(), [0, 255, 42]);
        std::os::unix::fs::symlink("/etc", dir.join("link")).unwrap();
        assert!(execute(&root, act("create", "link/escape", None)).is_err());
        assert!(execute(&root, act("create", "sub/a", None)).is_err());
        execute(&root, act("copy", "sub/a", Some("b"))).unwrap();
        assert!(execute(&root, act("move", "b", Some("sub/a"))).is_err());
        assert!(execute(&root, act("create", "../escape", None)).is_err());
        assert!(execute(&root, act("delete_directory", "sub", None)).is_err());
        assert!(execute(&root, act("move_directory", "link", Some("linked"))).is_err());
        assert!(execute(&root, act("move_directory", "sub", Some("sub/nested"))).is_err());
        execute(&root, act("move_directory", "sub", Some("renamed"))).unwrap();
        assert!(dir.join("renamed/a").exists());
        execute(&root, act("move_directory", "renamed", Some("sub"))).unwrap();
        execute(&root, act("delete_file", "sub/a", None)).unwrap();
        execute(&root, act("delete_directory", "sub", None)).unwrap();
        std::fs::remove_dir_all(dir).unwrap();
    }
}
