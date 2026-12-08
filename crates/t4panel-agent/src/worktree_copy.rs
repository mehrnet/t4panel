use crate::worktree_actions::parent;
use rustix::fs::{
    AtFlags, Dir, Mode, OFlags, RenameFlags, ResolveFlags, XattrFlags, fchmod, fgetxattr,
    fremovexattr, fsetxattr, mkdirat, openat2, renameat_with, unlinkat,
};
use std::{
    fs::File,
    io::{self, Read, Write},
    os::unix::fs::MetadataExt,
    sync::atomic::{AtomicU64, Ordering},
};

const MAX_BYTES: u64 = 50 * 1024 * 1024;
const MAX_ENTRIES: usize = 10_000;
static NEXT: AtomicU64 = AtomicU64::new(0);
struct Budget {
    bytes: u64,
    entries: usize,
    max_bytes: u64,
}
impl Default for Budget {
    fn default() -> Self {
        Self {
            bytes: 0,
            entries: 0,
            max_bytes: MAX_BYTES,
        }
    }
}
fn open_dir(dir: &File, name: &str) -> io::Result<File> {
    Ok(File::from(openat2(
        dir,
        name,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?))
}
fn copy_xattrs(src: &File, dest: &File, directory: bool) -> io::Result<()> {
    let read: fn(&File) -> io::Result<crate::worktree_xattr::Attributes> = if directory {
        crate::worktree_xattr::read_directory
    } else {
        crate::worktree_xattr::read
    };
    let user_attributes = read(src)?;
    fchmod(
        dest,
        Mode::from_bits_truncate(src.metadata()?.mode() & 0o777),
    )?;
    let attrs: &[&str] = if directory {
        &["system.posix_acl_access", "system.posix_acl_default"]
    } else {
        &["system.posix_acl_access"]
    };
    for name in attrs {
        let mut bytes = [0u8; 16384];
        match fgetxattr(src, *name, &mut bytes[..]) {
            Ok(length) => fsetxattr(dest, *name, &bytes[..length], XattrFlags::empty())?,
            Err(rustix::io::Errno::NODATA) => match fremovexattr(dest, *name) {
                Ok(()) | Err(rustix::io::Errno::NODATA) => {}
                Err(error) => return Err(error.into()),
            },
            Err(error) => return Err(error.into()),
        }
    }
    crate::worktree_xattr::write(dest, &user_attributes)?;
    if read(dest)? != user_attributes {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "file attributes changed",
        ));
    }
    Ok(())
}
fn changed(before: &std::fs::Metadata, after: &std::fs::Metadata) -> bool {
    before.ino() != after.ino()
        || before.len() != after.len()
        || before.mtime() != after.mtime()
        || before.mtime_nsec() != after.mtime_nsec()
        || before.ctime() != after.ctime()
        || before.ctime_nsec() != after.ctime_nsec()
}
fn new_file(dest: &File, name: &str) -> io::Result<File> {
    Ok(File::from(openat2(
        dest,
        name,
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC,
        Mode::from_bits_truncate(0o600),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?))
}
fn copy_into(src: &File, mut output: &File, budget: &mut Budget) -> io::Result<()> {
    let meta = src.metadata()?;
    if meta.nlink() != 1 || budget.bytes.saturating_add(meta.len()) > budget.max_bytes {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let count = io::copy(&mut src.take(meta.len() + 1), &mut output)?;
    if count != meta.len() || changed(&meta, &src.metadata()?) {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "source changed"));
    }
    budget.bytes += count;
    output.flush()?;
    copy_xattrs(src, output, false)?;
    if changed(&meta, &src.metadata()?) {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "source changed"));
    }
    output.sync_all()
}
fn copy_file(src: &File, dest: &File, name: &str, budget: &mut Budget) -> io::Result<()> {
    copy_into(src, &new_file(dest, name)?, budget)
}
pub(crate) fn copy_one(src: &File, stage: &File, dest: &File, target: &str) -> io::Result<()> {
    if src.metadata()?.len() > 10 * 1024 * 1024 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (temp, file) = crate::worktree_save::temporary(stage, Mode::from_bits_truncate(0o600))?;
    let mut budget = Budget {
        max_bytes: 10 * 1024 * 1024,
        ..Budget::default()
    };
    let result = copy_into(src, &file, &mut budget).and_then(|()| {
        renameat_with(stage, temp.as_str(), dest, target, RenameFlags::NOREPLACE)
            .map_err(Into::into)
    });
    if result.is_err() {
        let _ = unlinkat(stage, temp.as_str(), AtFlags::empty());
    }
    result?;
    dest.sync_all()?;
    stage.sync_all()
}
fn copy_dir(src: &File, dest: &File, budget: &mut Budget, depth: usize) -> io::Result<()> {
    if depth > 64 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let before = src.metadata()?;
    if before.mode() & 0o700 != 0o700 {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    for entry in Dir::read_from(src)? {
        let entry = entry?;
        let name = entry
            .file_name()
            .to_str()
            .map_err(|_| io::ErrorKind::InvalidData)?;
        if matches!(name, "." | "..") {
            continue;
        }
        budget.entries += 1;
        if budget.entries > MAX_ENTRIES {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let item = File::from(openat2(
            src,
            name,
            OFlags::RDONLY | OFlags::NONBLOCK | OFlags::CLOEXEC,
            Mode::empty(),
            ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
        )?);
        let meta = item.metadata()?;
        if meta.is_file() {
            copy_file(&item, dest, name, budget)?;
        } else if meta.is_dir() {
            mkdirat(dest, name, Mode::from_bits_truncate(0o700))?;
            let child = open_dir(dest, name)?;
            copy_dir(&item, &child, budget, depth + 1)?;
        } else {
            return Err(io::ErrorKind::InvalidInput.into());
        }
    }
    if changed(&before, &src.metadata()?) {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "source changed"));
    }
    copy_xattrs(src, dest, true)?;
    if changed(&before, &src.metadata()?) {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "source changed"));
    }
    dest.sync_all()
}
fn remove_tree(dir: &File) -> io::Result<()> {
    for entry in Dir::read_from(dir)? {
        let entry = entry?;
        let name = entry
            .file_name()
            .to_str()
            .map_err(|_| io::ErrorKind::InvalidData)?;
        if matches!(name, "." | "..") {
            continue;
        }
        match open_dir(dir, name) {
            Ok(child) => {
                fchmod(&child, Mode::from_bits_truncate(0o700))?;
                remove_tree(&child)?;
                unlinkat(dir, name, AtFlags::REMOVEDIR)?;
            }
            Err(_) => {
                unlinkat(dir, name, AtFlags::empty())?;
            }
        }
    }
    Ok(())
}
pub(crate) fn copy(root: &File, stage: &File, source: &str, destination: &str) -> io::Result<()> {
    if destination.starts_with(&format!("{source}/")) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let (src_parent, name) = parent(root, source)?;
    let src = open_dir(&src_parent, name)?;
    let (dest, target) = parent(root, destination)?;
    let temp = format!(
        ".t4panel-copy-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    mkdirat(stage, temp.as_str(), Mode::from_bits_truncate(0o700))?;
    let staged_dir = open_dir(stage, &temp)?;
    let result = copy_dir(&src, &staged_dir, &mut Budget::default(), 0).and_then(|()| {
        renameat_with(stage, temp.as_str(), &dest, target, RenameFlags::NOREPLACE)
            .map_err(Into::into)
    });
    if result.is_err() {
        let _ = fchmod(&staged_dir, Mode::from_bits_truncate(0o700));
        let _ = remove_tree(&staged_dir);
        let _ = unlinkat(stage, temp.as_str(), AtFlags::REMOVEDIR);
    }
    result?;
    dest.sync_all()?;
    stage.sync_all()
}

#[cfg(test)]
#[path = "worktree_copy_tests.rs"]
mod tests;
