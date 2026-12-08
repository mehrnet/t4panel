use std::{
    fs::File,
    io::{self, Read, Write},
    os::unix::fs::{MetadataExt, fchown},
    sync::atomic::{AtomicU64, Ordering},
};

use rustix::fs::{
    AtFlags, Mode, OFlags, ResolveFlags, XattrFlags, fchmod, fgetxattr, fremovexattr, fsetxattr,
    openat2, renameat, unlinkat,
};

static NEXT: AtomicU64 = AtomicU64::new(0);
const MAX_BYTES: usize = 1024 * 1024;

pub(crate) fn save(
    root: &File,
    stage: &File,
    path: &str,
    expected: &str,
    text: &str,
) -> io::Result<bool> {
    if expected.len() > MAX_BYTES || text.len() > MAX_BYTES {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (directory, name) = split_path(path)?;
    let lock = crate::worktree_lock::for_tree(root)?;
    let _guard = lock
        .lock()
        .map_err(|_| io::Error::other("file lock unavailable"))?;
    let _process_guard = crate::worktree_lock::ProcessLock::acquire(root)?;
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
    validate_file(&meta)?;
    let mut bytes = Vec::new();
    (&old)
        .take((MAX_BYTES + 1) as u64)
        .read_to_end(&mut bytes)?;
    if bytes != expected.as_bytes() {
        return Ok(false);
    }
    let (temp, file) = temporary(stage, Mode::from_bits_truncate(0o600))?;
    let result = write_replacement(&parent, name, &old, &meta, &file, (stage, &temp), text);
    if result.is_err() {
        let _ = unlinkat(stage, temp.as_str(), AtFlags::empty());
    }
    result.map(|()| true)
}

pub(crate) fn temporary(stage: &File, mode: Mode) -> io::Result<(String, File)> {
    for _ in 0..16 {
        let name = format!(
            ".t4panel-stage-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        );
        match openat2(
            stage,
            name.as_str(),
            OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC,
            mode,
            ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
        ) {
            Ok(file) => return Ok((name, File::from(file))),
            Err(rustix::io::Errno::EXIST) => continue,
            Err(error) => return Err(error.into()),
        }
    }
    Err(io::ErrorKind::AlreadyExists.into())
}

fn validate_file(meta: &std::fs::Metadata) -> io::Result<()> {
    if !meta.is_file() || meta.nlink() != 1 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    if meta.mode() & 0o7000 != 0 {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    Ok(())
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
    staged: (&File, &str),
    text: &str,
) -> io::Result<()> {
    let (stage, temp) = staged;
    replacement.write_all(text.as_bytes())?;
    preserve_metadata(old, meta, replacement)?;
    replacement.sync_all()?;
    let current = File::from(openat2(
        parent,
        name,
        OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let current = current.metadata()?;
    if !same_version(meta, &current) {
        return Err(io::Error::new(io::ErrorKind::AlreadyExists, "file changed"));
    }
    renameat(stage, temp, parent, name)?;
    parent.sync_all()?;
    stage.sync_all()
}

fn preserve_metadata(old: &File, meta: &std::fs::Metadata, replacement: &File) -> io::Result<()> {
    let access = read_acl(old)?;
    let attributes = crate::worktree_xattr::read(old)?;
    set_acl(replacement, access.as_deref())?;
    crate::worktree_xattr::write(replacement, &attributes)?;
    fchmod(replacement, Mode::from_bits_truncate(meta.mode() & 0o777))?;
    let created = replacement.metadata()?;
    if created.uid() != meta.uid() || created.gid() != meta.gid() {
        fchown(replacement, Some(meta.uid()), Some(meta.gid()))?;
    }
    let created = replacement.metadata()?;
    if created.uid() != meta.uid()
        || created.gid() != meta.gid()
        || created.mode() & 0o777 != meta.mode() & 0o777
        || read_acl(replacement)? != access
        || crate::worktree_xattr::read(replacement)? != attributes
    {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "file metadata could not be preserved",
        ));
    }
    Ok(())
}

fn read_acl(file: &File) -> io::Result<Option<Vec<u8>>> {
    let mut acl = [0u8; 16384];
    match fgetxattr(file, "system.posix_acl_access", &mut acl[..]) {
        Ok(length) => Ok(Some(acl[..length].to_vec())),
        Err(rustix::io::Errno::NODATA) => Ok(None),
        Err(error) => Err(error.into()),
    }
}

fn set_acl(file: &File, access: Option<&[u8]>) -> io::Result<()> {
    match access {
        Some(acl) => fsetxattr(file, "system.posix_acl_access", acl, XattrFlags::empty())?,
        None => match fremovexattr(file, "system.posix_acl_access") {
            Ok(()) | Err(rustix::io::Errno::NODATA) => (),
            Err(error) => return Err(error.into()),
        },
    }
    Ok(())
}

fn same_version(old: &std::fs::Metadata, current: &std::fs::Metadata) -> bool {
    old.dev() == current.dev()
        && old.ino() == current.ino()
        && old.uid() == current.uid()
        && old.gid() == current.gid()
        && old.mode() == current.mode()
        && old.nlink() == current.nlink()
        && old.len() == current.len()
        && old.mtime() == current.mtime()
        && old.mtime_nsec() == current.mtime_nsec()
        && old.ctime() == current.ctime()
        && old.ctime_nsec() == current.ctime_nsec()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn edits_only_the_selected_regular_file_and_rejects_stale_data() {
        let dir = std::env::temp_dir().join(format!("t4-save-test-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("config.php"), "old").unwrap();
        std::os::unix::fs::symlink("/etc/passwd", dir.join("link")).unwrap();
        let root = File::open(&dir).unwrap();
        let staging = dir.join("staging");
        std::fs::create_dir(&staging).unwrap();
        let stage = File::open(&staging).unwrap();
        assert!(save(&root, &stage, "config.php", "old", "new").unwrap());
        assert!(!save(&root, &stage, "config.php", "old", "bad").unwrap());
        assert!(save(&root, &stage, "../config.php", "", "bad").is_err());
        assert!(save(&root, &stage, "link", "", "bad").is_err());
        assert_eq!(
            std::fs::read_to_string(dir.join("config.php")).unwrap(),
            "new"
        );
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn detects_permission_changes_even_if_contents_are_unchanged() {
        let dir = std::env::temp_dir().join(format!("t4-save-mode-test-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("config.php");
        std::fs::write(&path, "old").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        let before = std::fs::metadata(&path).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o640)).unwrap();
        let after = std::fs::metadata(&path).unwrap();
        assert!(!same_version(&before, &after));
        std::fs::remove_dir_all(dir).unwrap();
    }
}

#[cfg(test)]
#[path = "worktree_concurrency_tests.rs"]
mod concurrency_tests;
