use crate::router_policy::Policy;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::{
        Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

const MAX_POLICY_BYTES: u64 = 64 * 1024;

pub(crate) struct Store {
    root: PathBuf,
    lock: Mutex<()>,
}

#[derive(Debug)]
pub(crate) struct Record {
    pub(crate) policy: Policy,
    pub(crate) revision: String,
}

impl Store {
    pub(crate) fn new(root: PathBuf) -> io::Result<Self> {
        let metadata = fs::symlink_metadata(&root)?;
        if !metadata.is_dir()
            || metadata.file_type().is_symlink()
            || metadata.mode() & 0o077 != 0
            || fs::canonicalize(&root)? != root
        {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        Ok(Self {
            root,
            lock: Mutex::new(()),
        })
    }

    pub(crate) fn read(&self, bot: &str) -> io::Result<Record> {
        let _guard = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("policy lock unavailable"))?;
        self.read_locked(bot)
    }

    pub(crate) fn save(
        &self,
        bot: &str,
        expected: &str,
        policy: &Policy,
    ) -> io::Result<Option<Record>> {
        let _guard = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("policy lock unavailable"))?;
        let current = self.read_locked(bot)?;
        if current.revision != expected {
            return Ok(None);
        }
        let bytes = serde_json::to_vec(policy).map_err(io::Error::other)?;
        if bytes.len() as u64 > MAX_POLICY_BYTES {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        write_atomic(&self.root, &self.path(bot)?, &bytes)?;
        self.read_locked(bot).map(Some)
    }

    fn read_locked(&self, bot: &str) -> io::Result<Record> {
        let path = self.path(bot)?;
        let policy = match fs::symlink_metadata(&path) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => Policy::default(),
            Err(error) => return Err(error),
            Ok(metadata)
                if metadata.is_file()
                    && metadata.nlink() == 1
                    && metadata.mode() & 0o077 == 0
                    && metadata.len() <= MAX_POLICY_BYTES =>
            {
                let mut bytes = Vec::new();
                File::open(path)?
                    .take(MAX_POLICY_BYTES + 1)
                    .read_to_end(&mut bytes)?;
                if bytes.len() as u64 > MAX_POLICY_BYTES {
                    return Err(io::ErrorKind::InvalidData.into());
                }
                let mut policy: Policy = serde_json::from_slice(&bytes).map_err(|_| {
                    io::Error::new(io::ErrorKind::InvalidData, "invalid stored policy")
                })?;
                policy.validate().map_err(|_| io::ErrorKind::InvalidData)?;
                policy.normalize();
                policy
            }
            Ok(_) => return Err(io::ErrorKind::InvalidData.into()),
        };
        let bytes = serde_json::to_vec(&policy).map_err(io::Error::other)?;
        Ok(Record {
            revision: format!("{:x}", Sha256::digest(bytes)),
            policy,
        })
    }

    fn path(&self, bot: &str) -> io::Result<PathBuf> {
        if !crate::bot_id::valid(bot) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        Ok(self.root.join(format!("{bot}.json")))
    }
}

fn write_atomic(root: &Path, path: &Path, bytes: &[u8]) -> io::Result<()> {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let (temporary, mut file) = loop {
        let candidate = root.join(format!(
            ".policy-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        match OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&candidate)
        {
            Ok(file) => break (candidate, file),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error),
        }
    };
    let result = file
        .write_all(bytes)
        .and_then(|()| file.sync_all())
        .and_then(|()| fs::rename(&temporary, path));
    if result.is_err() {
        let _ = fs::remove_file(temporary);
    }
    result?;
    File::open(root)?.sync_all()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_root() -> PathBuf {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let root = std::env::temp_dir().join(format!(
            "t4-router-policy-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&root).unwrap();
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        root
    }

    #[test]
    fn stores_normalized_policy_with_compare_and_swap_revision() {
        let root = temp_root();
        let store = Store::new(root.clone()).unwrap();
        let initial = store.read("8863203143").unwrap();
        let next = Policy {
            blocked_paths: vec!["/z".into(), "/a".into(), "/a".into()],
        };
        let saved = store
            .save("8863203143", &initial.revision, &next)
            .unwrap()
            .unwrap();
        assert_eq!(saved.policy.blocked_paths, ["/a", "/z"]);
        assert_ne!(saved.revision, initial.revision);
        assert!(
            store
                .save("8863203143", &initial.revision, &next)
                .unwrap()
                .is_none()
        );
        assert_eq!(store.read("8863203143").unwrap().revision, saved.revision);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn rejects_symlink_and_writable_policy_roots() {
        let root = temp_root();
        let link = root.with_extension("link");
        std::os::unix::fs::symlink(&root, &link).unwrap();
        assert!(Store::new(link.clone()).is_err());
        fs::remove_file(link).unwrap();
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&root, fs::Permissions::from_mode(0o777)).unwrap();
        assert!(Store::new(root.clone()).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
