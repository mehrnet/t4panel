//! Durable, bot-scoped session cutoffs. The directory is provisioned out of band.
use rustix::fs::{FlockOperation, Mode, OFlags, ResolveFlags, flock, openat2, renameat, unlinkat};
use std::{
    fs::{self, File},
    io::{self, Read, Write},
    os::unix::fs::MetadataExt,
    path::Path,
    sync::atomic::{AtomicU64, Ordering},
    time::{SystemTime, UNIX_EPOCH},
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

#[derive(Clone, Copy)]
struct State {
    cutoff: u64,
    latest_issued: u64,
}

fn read(directory: &File, bot: &str) -> io::Result<State> {
    let file = open_file(
        directory,
        &format!("{bot}.cutoff"),
        OFlags::RDONLY | OFlags::NONBLOCK,
    )?;
    let mut content = String::new();
    file.take(43).read_to_string(&mut content)?;
    let (cutoff, latest_issued) = content
        .strip_suffix('\n')
        .and_then(|value| value.split_once(' '))
        .and_then(|(cutoff, latest)| {
            Some((cutoff.parse::<u64>().ok()?, latest.parse::<u64>().ok()?))
        })
        .filter(|(cutoff, latest)| *cutoff <= u64::MAX - LIFETIME && *latest <= u64::MAX - LIFETIME)
        .ok_or_else(|| io::Error::other("invalid session cutoff"))?;
    if content != format!("{cutoff} {latest_issued}\n") {
        return Err(io::Error::other("invalid session cutoff"));
    }
    Ok(State {
        cutoff,
        latest_issued,
    })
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
    Ok(permits(read(&directory, bot)?.cutoff, deadline))
}

fn publish(directory: &File, bot: &str, state: State) -> io::Result<()> {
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
        writeln!(file, "{} {}", state.cutoff, state.latest_issued)?;
        file.sync_all()?;
        renameat(directory, temp.as_str(), directory, format!("{bot}.cutoff"))?;
        directory.sync_all()
    })();
    if result.is_err() {
        let _ = unlinkat(directory, temp.as_str(), rustix::fs::AtFlags::empty());
    }
    result
}

pub(crate) fn observe(path: &Path, bot: &str, deadline: u64) -> io::Result<bool> {
    observe_with_clock(
        path,
        bot,
        deadline,
        || {
            Ok(SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(io::Error::other)?
                .as_secs())
        },
        || crate::access_gate::allowed(bot),
    )
}

fn observe_with_clock(
    path: &Path,
    bot: &str,
    deadline: u64,
    clock: impl FnOnce() -> io::Result<u64>,
    gate: impl Fn() -> bool,
) -> io::Result<bool> {
    if !crate::bot_id::valid(bot) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let issued = deadline
        .checked_sub(LIFETIME)
        .ok_or_else(|| io::Error::other("invalid session deadline"))?;
    let directory = root(path)?;
    let lock = open_file(
        &directory,
        &format!("{bot}.lock"),
        OFlags::RDWR | OFlags::NONBLOCK,
    )?;
    let existing = read(&directory, bot)?;
    if !gate() || !permits(existing.cutoff, deadline) {
        return Ok(false);
    }
    if issued <= existing.latest_issued {
        return Ok(true);
    }
    flock(&lock, FlockOperation::NonBlockingLockExclusive)?;
    let mut state = read(&directory, bot)?;
    if !gate() || !permits(state.cutoff, deadline) {
        return Ok(false);
    }
    if issued > state.latest_issued {
        // The wall clock may have stepped backwards since token validation.
        if issued > clock()? {
            return Ok(false);
        }
        state.latest_issued = issued;
        publish(&directory, bot, state)?;
    }
    Ok(true)
}

pub(crate) fn revoke(path: &Path, bot: &str, now: u64, deadline: u64) -> io::Result<bool> {
    revoke_with_gate(path, bot, now, deadline, || {
        crate::access_gate::allowed(bot)
    })
}

fn revoke_with_gate(
    path: &Path,
    bot: &str,
    now: u64,
    deadline: u64,
    gate: impl FnOnce() -> bool,
) -> io::Result<bool> {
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
    let mut state = read(&directory, bot)?;
    if !gate() || !permits(state.cutoff, deadline) {
        return Ok(false);
    }
    state.cutoff = state.cutoff.max(now).max(state.latest_issued);
    publish(&directory, bot, state)?;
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
