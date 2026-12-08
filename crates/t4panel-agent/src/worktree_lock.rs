//! Serialize mutations within one opened worktree without blocking other bots.
use rustix::fs::{FlockOperation, flock};
use std::{
    collections::HashMap,
    fs::File,
    io,
    os::unix::fs::MetadataExt,
    sync::{Arc, Mutex, OnceLock, Weak},
};

type Identity = (u64, u64);
type Locks = HashMap<Identity, Weak<Mutex<()>>>;
static LOCKS: OnceLock<Mutex<Locks>> = OnceLock::new();

/// Cooperating agent processes lock the same opened worktree inode.
pub(crate) struct ProcessLock<'a>(&'a File);

impl<'a> ProcessLock<'a> {
    pub(crate) fn acquire(root: &'a File) -> io::Result<Self> {
        flock(root, FlockOperation::NonBlockingLockExclusive).map_err(io::Error::from)?;
        Ok(Self(root))
    }
}

impl Drop for ProcessLock<'_> {
    fn drop(&mut self) {
        let _ = flock(self.0, FlockOperation::Unlock);
    }
}

pub(crate) fn for_tree(root: &File) -> io::Result<Arc<Mutex<()>>> {
    let meta = root.metadata()?;
    if !meta.is_dir() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let mut locks = LOCKS
        .get_or_init(|| Mutex::new(HashMap::new()))
        .lock()
        .map_err(|_| io::Error::other("worktree lock registry unavailable"))?;
    locks.retain(|_, lock| lock.strong_count() > 0);
    let key = (meta.dev(), meta.ino());
    if let Some(lock) = locks.get(&key).and_then(Weak::upgrade) {
        return Ok(lock);
    }
    let lock = Arc::new(Mutex::new(()));
    locks.insert(key, Arc::downgrade(&lock));
    Ok(lock)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_tree_serializes_while_another_remains_available() {
        let parent = std::env::temp_dir().join(format!("t4-lock-test-{}", std::process::id()));
        std::fs::create_dir(&parent).unwrap();
        std::fs::create_dir(parent.join("a")).unwrap();
        std::fs::create_dir(parent.join("b")).unwrap();
        let a = File::open(parent.join("a")).unwrap();
        let b = File::open(parent.join("b")).unwrap();
        let first = for_tree(&a).unwrap();
        let same = for_tree(&a).unwrap();
        let other = for_tree(&b).unwrap();
        assert!(Arc::ptr_eq(&first, &same));
        assert!(!Arc::ptr_eq(&first, &other));
        let _held = first.lock().unwrap();
        assert!(matches!(
            same.try_lock(),
            Err(std::sync::TryLockError::WouldBlock)
        ));
        assert!(other.try_lock().is_ok());
        std::fs::remove_dir_all(parent).unwrap();
    }
}
