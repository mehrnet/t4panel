//! Private, durable files for the tracked-write journal.
use rustix::fs::{FlockOperation, OFlags, flock};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::{
        ffi::OsStrExt,
        fs::{MetadataExt, OpenOptionsExt},
    },
    path::PathBuf,
};

const MAX_RECORD: u64 = 4096;
const MARKER: &[u8] = b"t4panel-write-journal-v1\n";

#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) struct Stamp {
    device: u64,
    inode: u64,
    modified: (i64, i64),
    changed: (i64, i64),
}

pub(crate) struct Directory {
    pub(crate) path: PathBuf,
    directory: File,
    owner: u32,
    _lock: File,
}

fn nofollow() -> i32 {
    (OFlags::NOFOLLOW | OFlags::NONBLOCK).bits() as i32
}

fn safe_file(file: &File, owner: u32) -> io::Result<()> {
    let info = file.metadata()?;
    if !info.is_file() || info.uid() != owner || info.nlink() != 1 || info.mode() & 0o7777 != 0o600
    {
        return Err(io::Error::other("unsafe write journal file"));
    }
    Ok(())
}

impl Directory {
    pub(crate) fn check_bot_import(&self, bot: &str) -> io::Result<()> {
        if !crate::bot_id::valid(bot) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        self.check()?;
        match fs::symlink_metadata(self.path.join(format!(".import-pending-{bot}"))) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
            _ => Err(io::Error::other("bot write journal import is incomplete")),
        }
    }

    pub(crate) fn stamp(&self) -> io::Result<Stamp> {
        self.check()?;
        let info = self.directory.metadata()?;
        Ok(Stamp {
            device: info.dev(),
            inode: info.ino(),
            modified: (info.mtime(), info.mtime_nsec()),
            changed: (info.ctime(), info.ctime_nsec()),
        })
    }

    pub(crate) fn new(path: PathBuf) -> io::Result<Self> {
        let owner = fs::metadata("/proc/self")?.uid();
        let info = fs::symlink_metadata(&path)?;
        if !path.is_absolute()
            || !info.is_dir()
            || info.uid() != owner
            || info.mode() & 0o7777 != 0o700
            || fs::canonicalize(&path)? != path
        {
            return Err(io::Error::other("unsafe write journal directory"));
        }
        let directory = File::open(&path)?;
        let opened = directory.metadata()?;
        if opened.dev() != info.dev() || opened.ino() != info.ino() {
            return Err(io::Error::other("write journal directory changed"));
        }
        let lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .custom_flags(nofollow())
            .open(path.join(".agent.lock"))?;
        safe_file(&lock, owner)?;
        flock(&lock, FlockOperation::NonBlockingLockExclusive).map_err(io::Error::from)?;
        let result = Self {
            path,
            directory,
            owner,
            _lock: lock,
        };
        result.check()?;
        Ok(result)
    }

    fn check(&self) -> io::Result<()> {
        let info = fs::symlink_metadata(&self.path)?;
        let opened = self.directory.metadata()?;
        if !info.is_dir()
            || info.uid() != self.owner
            || info.mode() & 0o7777 != 0o700
            || info.dev() != opened.dev()
            || info.ino() != opened.ino()
        {
            return Err(io::Error::other("write journal directory changed"));
        }
        match fs::symlink_metadata(self.path.join(".import-pending")) {
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            _ => return Err(io::Error::other("write journal import is incomplete")),
        }
        self.marker()
    }

    fn marker(&self) -> io::Result<()> {
        let file = OpenOptions::new()
            .read(true)
            .custom_flags(nofollow())
            .open(self.path.join(".initialized"))?;
        safe_file(&file, self.owner)?;
        let mut bytes = Vec::new();
        file.take(MARKER.len() as u64 + 1).read_to_end(&mut bytes)?;
        if bytes != MARKER {
            return Err(io::Error::other("invalid write journal marker"));
        }
        Ok(())
    }

    pub(crate) fn read(&self, name: &str) -> io::Result<Option<Vec<u8>>> {
        self.check()?;
        let file = match OpenOptions::new()
            .read(true)
            .custom_flags(nofollow())
            .open(self.path.join(name))
        {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
            Err(error) => return Err(error),
        };
        safe_file(&file, self.owner)?;
        if file.metadata()?.len() > MAX_RECORD {
            return Err(io::ErrorKind::InvalidData.into());
        }
        let mut bytes = Vec::new();
        file.take(MAX_RECORD + 1).read_to_end(&mut bytes)?;
        if bytes.len() as u64 > MAX_RECORD {
            return Err(io::ErrorKind::InvalidData.into());
        }
        Ok(Some(bytes))
    }

    pub(crate) fn create(&self, name: &str, bytes: &[u8]) -> io::Result<()> {
        self.check()?;
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(nofollow())
            .open(self.path.join(name))?;
        safe_file(&file, self.owner)?;
        file.write_all(bytes)?;
        file.sync_all()?;
        self.directory.sync_all()
    }

    pub(crate) fn replace(&self, name: &str, temporary: &str, bytes: &[u8]) -> io::Result<()> {
        self.create(temporary, bytes)?;
        self.check()?;
        fs::rename(self.path.join(temporary), self.path.join(name))?;
        self.directory.sync_all()
    }

    pub(crate) fn count(&self, prefix: &str) -> io::Result<usize> {
        self.check()?;
        let mut count = 0;
        for entry in fs::read_dir(&self.path)? {
            let name = entry?.file_name();
            if name
                .to_str()
                .is_some_and(|name| name.starts_with(prefix) && name.ends_with(".json"))
            {
                count += 1;
            }
        }
        Ok(count)
    }

    pub(crate) fn names(&self, prefix: &str, limit: usize) -> io::Result<Vec<String>> {
        self.check()?;
        let mut names = Vec::new();
        for entry in fs::read_dir(&self.path)? {
            let name = entry?.file_name();
            let bytes = name.as_bytes();
            if bytes.starts_with(prefix.as_bytes()) && bytes.ends_with(b".json") {
                if names.len() == limit {
                    return Err(io::ErrorKind::InvalidData.into());
                }
                names.push(name.into_string().map_err(|_| io::ErrorKind::InvalidData)?);
            }
        }
        self.check()?;
        Ok(names)
    }
}
