//! Private, independently locked staging for one agent registry.
use rustix::fs::{FlockOperation, Mode, OFlags, ResolveFlags, flock, mkdirat, openat2};
use std::{
    fs::File,
    io,
    os::unix::fs::MetadataExt,
    sync::atomic::{AtomicU64, Ordering},
    time::{SystemTime, UNIX_EPOCH},
};

static NEXT: AtomicU64 = AtomicU64::new(0);

pub(crate) struct Instance {
    parent: (u64, u64),
    name: String,
    directory: File,
}

pub(crate) struct RootLock<'a>(&'a File);

impl<'a> RootLock<'a> {
    pub(crate) fn acquire(root: &'a File) -> io::Result<Self> {
        flock(root, FlockOperation::NonBlockingLockExclusive).map_err(io::Error::from)?;
        Ok(Self(root))
    }
}

impl Drop for RootLock<'_> {
    fn drop(&mut self) {
        let _ = flock(self.0, FlockOperation::Unlock);
    }
}

pub(crate) fn open_directory(parent: &File, name: &str) -> io::Result<File> {
    Ok(File::from(openat2(
        parent,
        name,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?))
}

fn identity(file: &File) -> io::Result<(u64, u64)> {
    let meta = file.metadata()?;
    Ok((meta.dev(), meta.ino()))
}

fn valid_directory(file: &File) -> io::Result<()> {
    let meta = file.metadata()?;
    if !meta.is_dir()
        || meta.uid() != rustix::process::geteuid().as_raw()
        || meta.mode() & 0o7777 != 0o700
    {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    Ok(())
}

impl Instance {
    pub(crate) fn create(root: &File) -> io::Result<Self> {
        let _root_lock = RootLock::acquire(root)?;
        crate::worktree_stage_cleanup::reclaim(root);
        let parent = identity(root)?;
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(io::Error::other)?
            .as_nanos();
        for _ in 0..16 {
            let name = format!(
                ".t4panel-run-v1-{}-{nanos:032x}-{:016x}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            );
            match mkdirat(root, name.as_str(), Mode::from_bits_truncate(0o700)) {
                Ok(()) => {
                    let directory = open_directory(root, &name)?;
                    valid_directory(&directory)?;
                    flock(&directory, FlockOperation::NonBlockingLockExclusive)
                        .map_err(io::Error::from)?;
                    return Ok(Self {
                        parent,
                        name,
                        directory,
                    });
                }
                Err(rustix::io::Errno::EXIST) => continue,
                Err(error) => return Err(error.into()),
            }
        }
        Err(io::ErrorKind::AlreadyExists.into())
    }

    pub(crate) fn open(&self, root: &File) -> io::Result<File> {
        if self.parent != identity(root)? {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        let current = open_directory(root, &self.name)?;
        valid_directory(&current)?;
        if identity(&current)? != identity(&self.directory)? {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        self.directory.try_clone()
    }
}
