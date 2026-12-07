//! Optional bot-scoped write fence for coordinated offline snapshots.
use rustix::fs::{FlockOperation, Mode, OFlags, ResolveFlags, flock, openat2};
use std::{
    fs::{self, File},
    future::Future,
    io,
    os::unix::fs::MetadataExt,
    path::Path,
    time::Duration,
};

/// A disconnected HTTP client must not drop the fence while a write is running.
pub(crate) async fn finish<T: Send + 'static>(
    fence: Option<File>,
    deadline: Duration,
    operation: impl Future<Output = T> + Send + 'static,
) -> Result<T, axum::http::StatusCode> {
    let task = tokio::spawn(async move {
        let held_fence = fence;
        if held_fence.is_some() {
            Ok(operation.await)
        } else {
            tokio::time::timeout(deadline, operation)
                .await
                .map_err(|_| axum::http::StatusCode::SERVICE_UNAVAILABLE)
        }
    });
    tokio::time::timeout(deadline, task)
        .await
        .map_err(|_| axum::http::StatusCode::SERVICE_UNAVAILABLE)?
        .map_err(|_| axum::http::StatusCode::SERVICE_UNAVAILABLE)?
}

pub(crate) fn acquire(bot: &str) -> io::Result<Option<File>> {
    if !crate::bot_id::valid(bot) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let sealed = crate::mutation_fence_seal::required()?;
    let root = match std::env::var_os("T4PANEL_AGENT_MUTATION_FENCE_ROOT") {
        None if sealed => return Err(io::Error::other("sealed mutation fences require a root")),
        None => return Ok(None),
        Some(root) => root,
    };
    acquire_from(Path::new(&root), bot, 0, sealed).map(Some)
}

/// Recheck the session after acquiring the lock: ownership may have changed
/// between an endpoint's initial authentication and the start of its write.
pub(crate) fn acquire_authorized(
    bot: &str,
    headers: &axum::http::HeaderMap,
    key: &[u8; 32],
    zone: &str,
) -> Result<Option<File>, axum::http::StatusCode> {
    use axum::http::{StatusCode, header};
    let fence = acquire(bot).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if !crate::browser_grant::session_bot(token, key, zone, now, "zone")
        .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    Ok(fence)
}

fn acquire_from(root: &Path, bot: &str, owner: u32, sealed: bool) -> io::Result<File> {
    if !root.is_absolute() || fs::canonicalize(root)? != root {
        return Err(io::Error::other("unsafe mutation fence directory"));
    }
    let directory = File::open(root)?;
    let info = directory.metadata()?;
    if !info.is_dir() || info.uid() != owner || info.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe mutation fence directory"));
    }
    let file = File::from(openat2(
        &directory,
        format!("{bot}.lock"),
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let info = file.metadata()?;
    if !info.is_file() || info.uid() != owner || info.nlink() != 1 || info.mode() & 0o7777 != 0o640
    {
        return Err(io::Error::other("unsafe mutation fence lock"));
    }
    flock(&file, FlockOperation::NonBlockingLockShared).map_err(io::Error::from)?;
    if sealed {
        crate::mutation_fence_seal::verify(&directory, &file, bot, owner)?;
    }
    Ok(file)
}

#[cfg(test)]
#[path = "mutation_fence_tests.rs"]
mod tests;
