//! Durable, bot-scoped session cutoffs. The directory is provisioned out of band.
use rustix::fs::{FlockOperation, Mode, OFlags, ResolveFlags, flock, openat2, renameat, unlinkat};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    os::unix::fs::MetadataExt,
    path::Path,
    sync::atomic::{AtomicU64, Ordering},
};

const LIFETIME: u64 = 8 * 3600;
const RESOLVE: ResolveFlags = ResolveFlags::BENEATH
    .union(ResolveFlags::NO_SYMLINKS)
    .union(ResolveFlags::NO_XDEV);

fn owner() -> io::Result<u32> {
    Ok(fs::metadata("/proc/self")?.uid())
}

fn root(path: &Path) -> io::Result<File> {
    let info = fs::symlink_metadata(path)?;
    if !path.is_absolute()
        || !info.is_dir()
        || info.uid() != owner()?
        || info.mode() & 0o7777 != 0o700
        || fs::canonicalize(path)? != path
    {
        return Err(io::Error::other("unsafe session revocation directory"));
    }
    let directory = File::open(path)?;
    let opened = directory.metadata()?;
    if (opened.dev(), opened.ino()) != (info.dev(), info.ino()) {
        return Err(io::Error::other("session revocation directory changed"));
    }
    Ok(directory)
}

fn open_file(directory: &File, name: &str, flags: OFlags) -> io::Result<File> {
    let file = File::from(openat2(
        directory,
        name,
        flags | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
        RESOLVE,
    )?);
    let info = file.metadata()?;
    if !info.is_file()
        || info.uid() != owner()?
        || info.nlink() != 1
        || info.mode() & 0o7777 != 0o600
    {
        return Err(io::Error::other("unsafe session revocation file"));
    }
    Ok(file)
}

fn read(directory: &File, bot: &str) -> io::Result<u64> {
    let file = open_file(
        directory,
        &format!("{bot}.cutoff"),
        OFlags::RDONLY | OFlags::NONBLOCK,
    )?;
    let mut content = String::new();
    file.take(22).read_to_string(&mut content)?;
    let cutoff = content
        .strip_suffix('\n')
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value <= u64::MAX - LIFETIME)
        .ok_or_else(|| io::Error::other("invalid session cutoff"))?;
    if content != format!("{cutoff}\n") {
        return Err(io::Error::other("invalid session cutoff"));
    }
    Ok(cutoff)
}

pub(crate) fn permits(cutoff: u64, deadline: u64) -> bool {
    cutoff == 0
        || deadline
            .checked_sub(LIFETIME)
            .is_some_and(|issued| issued > cutoff)
}

pub(crate) fn allowed(path: &Path, bot: &str, deadline: u64) -> io::Result<bool> {
    if !crate::bot_id::valid(bot) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let directory = root(path)?;
    // Both files are required: accepting sessions with a missing lock would
    // leave the owner unable to revoke those sessions safely.
    let _lock = open_file(
        &directory,
        &format!("{bot}.lock"),
        OFlags::RDWR | OFlags::NONBLOCK,
    )?;
    Ok(permits(read(&directory, bot)?, deadline))
}

fn publish(directory: &File, bot: &str, cutoff: u64) -> io::Result<()> {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let temp = format!(
        ".cutoff-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let fd = openat2(
        directory,
        temp.as_str(),
        OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::from_bits_truncate(0o600),
        RESOLVE,
    )?;
    let mut file = File::from(fd);
    let result = (|| {
        writeln!(file, "{cutoff}")?;
        file.sync_all()?;
        renameat(directory, temp.as_str(), directory, format!("{bot}.cutoff"))?;
        directory.sync_all()
    })();
    if result.is_err() {
        let _ = unlinkat(directory, temp.as_str(), rustix::fs::AtFlags::empty());
    }
    result
}

pub(crate) fn revoke(path: &Path, bot: &str, now: u64, deadline: u64) -> io::Result<bool> {
    if !crate::bot_id::valid(bot) || now == 0 || now > u64::MAX - LIFETIME {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let directory = root(path)?;
    let lock = open_file(
        &directory,
        &format!("{bot}.lock"),
        OFlags::RDWR | OFlags::NONBLOCK,
    )?;
    flock(&lock, FlockOperation::NonBlockingLockExclusive)?;
    let old = read(&directory, bot)?;
    if !permits(old, deadline) {
        return Ok(false);
    }
    publish(&directory, bot, old.max(now))?;
    let current = root(path)?;
    let before = directory.metadata()?;
    let after = current.metadata()?;
    if (before.dev(), before.ino()) != (after.dev(), after.ino()) {
        return Err(io::Error::other("session revocation directory changed"));
    }
    Ok(true)
}

#[cfg(test)]
#[path = "session_revocation_store_tests.rs"]
mod tests;
