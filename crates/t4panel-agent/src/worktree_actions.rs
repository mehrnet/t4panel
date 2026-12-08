use base64::{Engine as _, engine::general_purpose::STANDARD};
use rustix::fs::{
    AtFlags, Mode, OFlags, RenameFlags, ResolveFlags, XattrFlags, fchmod, fgetxattr, fsetxattr,
    mkdirat, openat2, renameat_with, unlinkat,
};
use serde::Deserialize;
use std::{
    fs::File,
    io::{self, Write},
    os::unix::fs::MetadataExt,
};

const LIMIT: usize = 10 * 1024 * 1024;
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
fn inherit_acl(parent: &File, file: &File) -> io::Result<()> {
    let mut acl = [0u8; 16384];
    match fgetxattr(parent, "system.posix_acl_default", &mut acl[..]) {
        Ok(length) => {
            fsetxattr(
                file,
                "system.posix_acl_access",
                &acl[..length],
                XattrFlags::empty(),
            )?;
            fchmod(file, Mode::from_bits_truncate(0o660))?;
            Ok(())
        }
        Err(rustix::io::Errno::NODATA) => Ok(()),
        Err(error) => Err(error.into()),
    }
}
fn create(parent: &File, stage: &File, name: &str, bytes: &[u8]) -> io::Result<()> {
    if bytes.len() > LIMIT {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (temp, mut file) = crate::worktree_save::temporary(stage, Mode::from_bits_truncate(0o660))?;
    let result = file
        .write_all(bytes)
        .and_then(|()| inherit_acl(parent, &file))
        .and_then(|()| file.sync_all())
        .and_then(|()| {
            renameat_with(stage, temp.as_str(), parent, name, RenameFlags::NOREPLACE)
                .map_err(Into::into)
        });
    if result.is_err() {
        let _ = unlinkat(stage, temp.as_str(), AtFlags::empty());
    }
    result?;
    parent.sync_all()?;
    stage.sync_all()
}
pub(crate) fn execute(root: &File, stage: Option<&File>, action: Action) -> io::Result<()> {
    let lock = crate::worktree_lock::for_tree(root)?;
    let _guard = lock
        .lock()
        .map_err(|_| io::Error::other("file lock unavailable"))?;
    let _process_guard = crate::worktree_lock::ProcessLock::acquire(root)?;
    let (source, name) = parent(root, &action.path)?;
    match action.action.as_str() {
        "mkdir" => {
            mkdirat(&source, name, Mode::from_bits_truncate(0o770))?;
            source.sync_all()
        }
        "create" => create(&source, stage.ok_or(io::ErrorKind::NotFound)?, name, &[]),
        "upload" => {
            let raw = action.data.ok_or(io::ErrorKind::InvalidInput)?;
            if raw.len() > LIMIT.div_ceil(3) * 4 {
                return Err(io::ErrorKind::InvalidInput.into());
            }
            let data = STANDARD
                .decode(raw)
                .map_err(|_| io::ErrorKind::InvalidInput)?;
            create(&source, stage.ok_or(io::ErrorKind::NotFound)?, name, &data)
        }
        "delete_file" => {
            let _file = open_file(&source, name)?;
            unlinkat(&source, name, AtFlags::empty())?;
            source.sync_all()
        }
        "delete_directory" => delete_directory(&source, name),
        "copy_directory" => crate::worktree_copy::copy(
            root,
            stage.ok_or(io::ErrorKind::NotFound)?,
            &action.path,
            action
                .destination
                .as_deref()
                .ok_or(io::ErrorKind::InvalidInput)?,
        ),
        "move" | "copy" | "move_directory" => transfer(
            root,
            stage,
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
fn transfer(
    root: &File,
    stage: Option<&File>,
    path: &str,
    source: &File,
    name: &str,
    action: &str,
) -> io::Result<()> {
    let (dest, target) = parent(root, path)?;
    if action == "copy" {
        let file = open_file(source, name)?;
        crate::worktree_copy::copy_one(&file, stage.ok_or(io::ErrorKind::NotFound)?, &dest, target)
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
        let needs_stage = matches!(
            action.action.as_str(),
            "create" | "upload" | "copy" | "copy_directory"
        );
        let stage = needs_stage
            .then(|| state.worktrees.staging(&root))
            .transpose()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let result = execute(&root, stage.as_ref(), action);
        #[cfg(debug_assertions)]
        if let Err(error) = &result {
            eprintln!("file action failed: {error}");
        }
        result.map_err(|error| match error.kind() {
            io::ErrorKind::AlreadyExists | io::ErrorKind::DirectoryNotEmpty => StatusCode::CONFLICT,
            io::ErrorKind::WouldBlock => StatusCode::LOCKED,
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
#[path = "worktree_actions_tests.rs"]
mod tests;
