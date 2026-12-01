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
    let root = match std::env::var_os("T4PANEL_AGENT_MUTATION_FENCE_ROOT") {
        None => return Ok(None),
        Some(root) => root,
    };
    acquire_from(Path::new(&root), bot, 0).map(Some)
}

fn acquire_from(root: &Path, bot: &str, owner: u32) -> io::Result<File> {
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
    Ok(file)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn held_exclusive_lock_blocks_one_bot_without_blocking_a_peer() {
        let root = std::env::temp_dir().join(format!("t4-fence-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        let first = root.join("8863203143.lock");
        let second = root.join("8973044179.lock");
        fs::write(&first, "").unwrap();
        fs::write(&second, "").unwrap();
        fs::set_permissions(&first, fs::Permissions::from_mode(0o640)).unwrap();
        fs::set_permissions(&second, fs::Permissions::from_mode(0o640)).unwrap();
        let owner = fs::metadata(&root).unwrap().uid();
        let held = File::open(&first).unwrap();
        flock(&held, FlockOperation::NonBlockingLockExclusive).unwrap();
        assert!(acquire_from(&root, "8863203143", owner).is_err());
        assert!(acquire_from(&root, "8973044179", owner).is_ok());
        drop(held);
        assert!(acquire_from(&root, "8863203143", owner).is_ok());
        fs::set_permissions(&first, fs::Permissions::from_mode(0o666)).unwrap();
        assert!(acquire_from(&root, "8863203143", owner).is_err());
        fs::remove_file(&first).unwrap();
        std::os::unix::fs::symlink(&second, &first).unwrap();
        assert!(acquire_from(&root, "8863203143", owner).is_err());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn cancelled_caller_does_not_release_inflight_lock() {
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let path =
                    std::env::temp_dir().join(format!("t4-fence-cancel-{}", std::process::id()));
                fs::write(&path, "").unwrap();
                let held = File::open(&path).unwrap();
                flock(&held, FlockOperation::NonBlockingLockShared).unwrap();
                let (started_tx, started_rx) = tokio::sync::oneshot::channel();
                let (release_tx, release_rx) = tokio::sync::oneshot::channel();
                let caller =
                    tokio::spawn(finish(Some(held), Duration::from_secs(60), async move {
                        started_tx.send(()).unwrap();
                        let _ = release_rx.await;
                    }));
                started_rx.await.unwrap();
                caller.abort();
                let probe = File::open(&path).unwrap();
                assert!(flock(&probe, FlockOperation::NonBlockingLockExclusive).is_err());
                release_tx.send(()).unwrap();
                for _ in 0..100 {
                    if flock(&probe, FlockOperation::NonBlockingLockExclusive).is_ok() {
                        fs::remove_file(path).unwrap();
                        return;
                    }
                    tokio::time::sleep(Duration::from_millis(10)).await;
                }
                panic!("completed operation did not release its lock");
            });
    }

    #[test]
    fn response_timeout_does_not_release_inflight_lock() {
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let path =
                    std::env::temp_dir().join(format!("t4-fence-timeout-{}", std::process::id()));
                fs::write(&path, "").unwrap();
                let held = File::open(&path).unwrap();
                flock(&held, FlockOperation::NonBlockingLockShared).unwrap();
                let (release_tx, release_rx) = tokio::sync::oneshot::channel();
                let result = finish(Some(held), Duration::from_millis(10), async move {
                    let _ = release_rx.await;
                })
                .await;
                assert_eq!(result, Err(axum::http::StatusCode::SERVICE_UNAVAILABLE));
                let probe = File::open(&path).unwrap();
                assert!(flock(&probe, FlockOperation::NonBlockingLockExclusive).is_err());
                release_tx.send(()).unwrap();
                for _ in 0..100 {
                    if flock(&probe, FlockOperation::NonBlockingLockExclusive).is_ok() {
                        fs::remove_file(path).unwrap();
                        return;
                    }
                    tokio::time::sleep(Duration::from_millis(10)).await;
                }
                panic!("completed operation did not release its lock");
            });
    }

    #[test]
    fn unfenced_operation_remains_bounded() {
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let (sender, receiver) = tokio::sync::oneshot::channel::<()>();
                let result = finish(None, Duration::from_millis(10), async move {
                    let _sender = sender;
                    std::future::pending::<()>().await;
                })
                .await;
                assert_eq!(result, Err(axum::http::StatusCode::SERVICE_UNAVAILABLE));
                assert!(
                    tokio::time::timeout(Duration::from_secs(1), receiver)
                        .await
                        .unwrap()
                        .is_err()
                );
            });
    }
}
