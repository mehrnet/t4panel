use super::*;
use std::os::unix::fs::PermissionsExt;

#[test]
fn write_session_is_revalidated_after_lock_acquisition() {
    use hmac::{Hmac, Mac};
    use sha2::Sha256;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs();
    let key = [7; 32];
    let claims = format!("zone:8863203143:pizza:{}:{}", now + 60, now + 120);
    let mut mac = Hmac::<Sha256>::new_from_slice(&key).unwrap();
    mac.update(claims.as_bytes());
    let token = format!("Bearer {claims}.{:x}", mac.finalize().into_bytes());
    let mut headers = axum::http::HeaderMap::new();
    headers.insert(axum::http::header::AUTHORIZATION, token.parse().unwrap());
    assert!(acquire_authorized("8863203143", &headers, &key, "pizza").is_ok());
    assert!(acquire_authorized("8973044179", &headers, &key, "pizza").is_err());
    assert!(acquire_authorized("8863203143", &headers, &key, "pasta").is_err());
    headers.clear();
    assert!(acquire_authorized("8863203143", &headers, &key, "pizza").is_err());
}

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
    assert!(acquire_from(&root, "8863203143", owner, false).is_err());
    assert!(acquire_from(&root, "8973044179", owner, false).is_ok());
    drop(held);
    assert!(acquire_from(&root, "8863203143", owner, false).is_ok());
    fs::set_permissions(&first, fs::Permissions::from_mode(0o666)).unwrap();
    assert!(acquire_from(&root, "8863203143", owner, false).is_err());
    fs::remove_file(&first).unwrap();
    std::os::unix::fs::symlink(&second, &first).unwrap();
    assert!(acquire_from(&root, "8863203143", owner, false).is_err());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn sealed_lock_rejects_replacement_and_unsafe_identity() {
    let root = std::env::temp_dir().join(format!("t4-sealed-fence-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    let bot = "8863203143";
    let lock = root.join(format!("{bot}.lock"));
    let seal = root.join(format!("{bot}.seal"));
    fs::write(&lock, "").unwrap();
    fs::set_permissions(&lock, fs::Permissions::from_mode(0o640)).unwrap();
    let info = fs::metadata(&lock).unwrap();
    let value = serde_json::json!({"schema":1,"botId":bot,"device":info.dev(),"inode":info.ino()});
    fs::write(&seal, value.to_string()).unwrap();
    fs::set_permissions(&seal, fs::Permissions::from_mode(0o640)).unwrap();
    let owner = fs::metadata(&root).unwrap().uid();
    assert!(acquire_from(&root, bot, owner, true).is_ok());
    let old = root.join("old.lock");
    fs::rename(&lock, &old).unwrap();
    fs::write(&lock, "").unwrap();
    fs::set_permissions(&lock, fs::Permissions::from_mode(0o640)).unwrap();
    assert!(acquire_from(&root, bot, owner, true).is_err());
    assert!(acquire_from(&root, bot, owner, false).is_ok());
    fs::remove_file(&lock).unwrap();
    fs::rename(&old, &lock).unwrap();
    fs::set_permissions(&seal, fs::Permissions::from_mode(0o644)).unwrap();
    assert!(acquire_from(&root, bot, owner, true).is_err());
    fs::remove_file(&seal).unwrap();
    assert!(acquire_from(&root, bot, owner, true).is_err());
    let peer = "8973044179";
    let peer_lock = root.join(format!("{peer}.lock"));
    let peer_seal = root.join(format!("{peer}.seal"));
    fs::write(&peer_lock, "").unwrap();
    fs::set_permissions(&peer_lock, fs::Permissions::from_mode(0o640)).unwrap();
    let info = fs::metadata(&peer_lock).unwrap();
    let value = serde_json::json!({"schema":1,"botId":peer,"device":info.dev(),"inode":info.ino()});
    fs::write(&peer_seal, value.to_string()).unwrap();
    fs::set_permissions(&peer_seal, fs::Permissions::from_mode(0o640)).unwrap();
    assert!(acquire_from(&root, peer, owner, true).is_ok());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn cancelled_caller_does_not_release_inflight_lock() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async {
            let path = std::env::temp_dir().join(format!("t4-fence-cancel-{}", std::process::id()));
            fs::write(&path, "").unwrap();
            let held = File::open(&path).unwrap();
            flock(&held, FlockOperation::NonBlockingLockShared).unwrap();
            let (started_tx, started_rx) = tokio::sync::oneshot::channel();
            let (release_tx, release_rx) = tokio::sync::oneshot::channel();
            let caller = tokio::spawn(finish(Some(held), Duration::from_secs(60), async move {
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
