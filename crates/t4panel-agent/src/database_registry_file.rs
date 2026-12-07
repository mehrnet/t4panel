//! Read and cache a protected, atomically replaced database registry.
use crate::database_registry::Snapshot;
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use std::{
    ffi::OsString,
    fs::{self, File, Metadata},
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
};

const MAX_BYTES: u64 = 2 * 1024 * 1024;

#[derive(Clone, PartialEq, Eq)]
struct Fingerprint {
    device: u64,
    inode: u64,
    mode: u32,
    uid: u32,
    gid: u32,
    links: u64,
    size: u64,
    modified: (i64, i64),
    changed: (i64, i64),
}

impl Fingerprint {
    fn of(info: &Metadata) -> Self {
        Self {
            device: info.dev(),
            inode: info.ino(),
            mode: info.mode(),
            uid: info.uid(),
            gid: info.gid(),
            links: info.nlink(),
            size: info.len(),
            modified: (info.mtime(), info.mtime_nsec()),
            changed: (info.ctime(), info.ctime_nsec()),
        }
    }
}

pub(crate) struct DynamicRegistry {
    parent: PathBuf,
    name: OsString,
    owner: u32,
    cache: Mutex<Option<(Fingerprint, Arc<Snapshot>)>>,
}

impl DynamicRegistry {
    pub(crate) fn new(path: &Path) -> io::Result<Self> {
        Self::new_owned(path, 0)
    }

    fn new_owned(path: &Path, owner: u32) -> io::Result<Self> {
        if !path.is_absolute() {
            return Err(io::Error::other("invalid database registry path"));
        }
        let parent = path
            .parent()
            .ok_or_else(|| io::Error::other("missing registry parent"))?;
        let name = path
            .file_name()
            .ok_or_else(|| io::Error::other("missing registry name"))?;
        if parent == Path::new("/") || fs::canonicalize(parent)? != parent {
            return Err(io::Error::other("unsafe database registry path"));
        }
        Ok(Self {
            parent: parent.to_owned(),
            name: name.to_owned(),
            owner,
            cache: Mutex::new(None),
        })
    }

    pub(crate) fn snapshot(&self) -> io::Result<Arc<Snapshot>> {
        let parent = open_parent(&self.parent, self.owner)?;
        let (mut file, before) = open_file(&parent, &self.name, self.owner)?;
        let mut cache = self
            .cache
            .lock()
            .map_err(|_| io::Error::other("database registry lock"))?;
        if let Some((fingerprint, value)) = cache.as_ref() {
            if *fingerprint == before {
                return Ok(Arc::clone(value));
            }
        }
        let mut bytes = Vec::new();
        (&mut file).take(MAX_BYTES + 1).read_to_end(&mut bytes)?;
        if bytes.len() as u64 != before.size || Fingerprint::of(&file.metadata()?) != before {
            return Err(io::Error::other("database registry changed while reading"));
        }
        let (_current, after) = open_file(&parent, &self.name, self.owner)?;
        if before != after {
            return Err(io::Error::other("database registry changed while reading"));
        }
        let value = Arc::new(crate::database_registry_parse::parse(&bytes)?);
        *cache = Some((before, Arc::clone(&value)));
        Ok(value)
    }
}

fn open_parent(path: &Path, owner: u32) -> io::Result<File> {
    if fs::canonicalize(path)? != path {
        return Err(io::Error::other("unsafe database registry parent"));
    }
    for ancestor in path.ancestors() {
        let info = fs::symlink_metadata(ancestor)?;
        let sticky_root = info.uid() == 0 && info.mode() & 0o1000 != 0;
        if !info.is_dir()
            || (info.uid() != 0 && info.uid() != owner)
            || (info.mode() & 0o022 != 0 && !sticky_root)
        {
            return Err(io::Error::other("unsafe database registry ancestor"));
        }
    }
    let root = File::open("/")?;
    let relative = path.strip_prefix("/").map_err(io::Error::other)?;
    let fd = openat2(
        &root,
        relative,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS,
    )?;
    let parent = File::from(fd);
    let current = fs::symlink_metadata(path)?;
    let info = parent.metadata()?;
    if !info.is_dir()
        || info.uid() != owner
        || info.mode() & 0o022 != 0
        || (info.dev(), info.ino()) != (current.dev(), current.ino())
    {
        return Err(io::Error::other("unsafe database registry parent"));
    }
    Ok(parent)
}

fn open_file(parent: &File, name: &OsString, owner: u32) -> io::Result<(File, Fingerprint)> {
    let fd = openat2(
        parent,
        name,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    let file = File::from(fd);
    let info = file.metadata()?;
    if !info.is_file()
        || info.uid() != owner
        || info.nlink() != 1
        || info.mode() & 0o7777 != 0o640
        || info.len() == 0
        || info.len() > MAX_BYTES
        || info.dev() != parent.metadata()?.dev()
    {
        return Err(io::Error::other("unsafe database registry file"));
    }
    Ok((file, Fingerprint::of(&info)))
}

#[cfg(test)]
#[path = "database_registry_file_tests.rs"]
mod tests;
