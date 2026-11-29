use std::{
    fs::File,
    io::{self, Read, Write},
    os::unix::fs::MetadataExt,
    sync::{
        Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

use rustix::fs::{
    AtFlags, Mode, OFlags, ResolveFlags, XattrFlags, fchmod, fgetxattr, fsetxattr, openat2,
    renameat, unlinkat,
};

pub(crate) static LOCK: Mutex<()> = Mutex::new(());
static NEXT: AtomicU64 = AtomicU64::new(0);
const MAX_BYTES: usize = 1024 * 1024;

pub(crate) fn save(root: &File, path: &str, expected: &str, text: &str) -> io::Result<bool> {
    if expected.len() > MAX_BYTES || text.len() > MAX_BYTES {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (directory, name) = split_path(path)?;
    let _guard = LOCK
        .lock()
        .map_err(|_| io::Error::other("file lock unavailable"))?;
    let parent = File::from(openat2(
        root,
        directory,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let old = File::from(openat2(
        &parent,
        name,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let meta = old.metadata()?;
    if !meta.is_file() || meta.nlink() != 1 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let mut bytes = Vec::new();
    (&old)
        .take((MAX_BYTES + 1) as u64)
        .read_to_end(&mut bytes)?;
    if bytes != expected.as_bytes() {
        return Ok(false);
    }
    let temp = format!(
        ".t4panel-save-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let file = File::from(openat2(
        &parent,
        temp.as_str(),
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC,
        Mode::from_bits_truncate(0o600),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let result = write_replacement(&parent, name, &old, &meta, &file, &temp, text);
    if result.is_err() {
        let _ = unlinkat(&parent, temp.as_str(), AtFlags::empty());
    }
    result.map(|()| true)
}

fn split_path(path: &str) -> io::Result<(&str, &str)> {
    let (directory, name) = match path.rsplit_once('/') {
        Some(parts) => parts,
        None => (".", path),
    };
    if path.split('/').any(|part| matches!(part, "" | "." | "..")) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok((directory, name))
}

fn write_replacement(
    parent: &File,
    name: &str,
    old: &File,
    meta: &std::fs::Metadata,
    mut replacement: &File,
    temp: &str,
    text: &str,
) -> io::Result<()> {
    replacement.write_all(text.as_bytes())?;
    fchmod(replacement, Mode::from_bits_truncate(meta.mode() & 0o777))?;
    let mut acl = [0u8; 16384];
    match fgetxattr(old, "system.posix_acl_access", &mut acl[..]) {
        Ok(length) => fsetxattr(
            replacement,
            "system.posix_acl_access",
            &acl[..length],
            XattrFlags::empty(),
        )?,
        Err(rustix::io::Errno::NODATA) => {}
        Err(error) => return Err(error.into()),
    }
    replacement.sync_all()?;
    let current = File::from(openat2(
        parent,
        name,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let current = current.metadata()?;
    if current.ino() != meta.ino()
        || current.mtime_nsec() != meta.mtime_nsec()
        || current.mtime() != meta.mtime()
        || current.len() != meta.len()
    {
        return Err(io::Error::new(io::ErrorKind::AlreadyExists, "file changed"));
    }
    renameat(parent, temp, parent, name)?;
    parent.sync_all()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn edits_only_the_selected_regular_file_and_rejects_stale_data() {
        let dir = std::env::temp_dir().join(format!("t4-save-test-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("config.php"), "old").unwrap();
        std::os::unix::fs::symlink("/etc/passwd", dir.join("link")).unwrap();
        let root = File::open(&dir).unwrap();
        assert!(save(&root, "config.php", "old", "new").unwrap());
        assert!(!save(&root, "config.php", "old", "bad").unwrap());
        assert!(save(&root, "../config.php", "", "bad").is_err());
        assert!(save(&root, "link", "", "bad").is_err());
        assert_eq!(
            std::fs::read_to_string(dir.join("config.php")).unwrap(),
            "new"
        );
        std::fs::remove_dir_all(dir).unwrap();
    }
}
