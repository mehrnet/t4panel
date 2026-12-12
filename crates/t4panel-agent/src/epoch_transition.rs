//! Time-limited acceptance of already-issued sessions during epoch enrollment.
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use std::{
    fs::{self, File},
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::Path,
};

const LIFETIME: u64 = 8 * 3600;

pub(crate) fn allowed(bot: &str, epoch: u64, now: u64, deadline: u64) -> bool {
    if std::env::var_os("T4PANEL_AGENT_ACCESS_GATE_ROOT").is_none()
        || std::env::var_os("T4PANEL_AGENT_REVOCATION_ROOT").is_none()
    {
        return false;
    }
    std::env::var_os("T4PANEL_AGENT_ACCESS_EPOCH_ROOT")
        .and_then(|root| read_from(Path::new(&root), bot, 0, epoch, now, deadline).ok())
        .unwrap_or(false)
}

fn read_from(
    root: &Path,
    bot: &str,
    owner: u32,
    epoch: u64,
    now: u64,
    deadline: u64,
) -> io::Result<bool> {
    if !crate::bot_id::valid(bot) || !root.is_absolute() || fs::canonicalize(root)? != root {
        return Err(io::Error::other("unsafe epoch transition directory"));
    }
    let directory = File::open(root)?;
    let info = directory.metadata()?;
    if !info.is_dir() || info.uid() != owner || info.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe epoch transition directory"));
    }
    let fd = match openat2(
        &directory,
        format!("{bot}.legacy"),
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    ) {
        Ok(fd) => fd,
        Err(error) if io::Error::from(error).kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(io::Error::from(error)),
    };
    let file = File::from(fd);
    let info = file.metadata()?;
    if !info.is_file() || info.uid() != owner || info.nlink() != 1 || info.mode() & 0o7777 != 0o644
    {
        return Err(io::Error::other("unsafe epoch transition file"));
    }
    let mut content = String::new();
    file.take(45).read_to_string(&mut content)?;
    let (observed, until) = content
        .strip_suffix('\n')
        .and_then(|value| value.split_once(' '))
        .and_then(|(first, second)| Some((first.parse::<u64>().ok()?, second.parse::<u64>().ok()?)))
        .ok_or_else(|| io::Error::other("invalid epoch transition file"))?;
    if content != format!("{observed} {until}\n") {
        return Err(io::Error::other("invalid epoch transition file"));
    }
    Ok(observed == epoch
        && until > now
        && until <= now.saturating_add(LIFETIME)
        && deadline <= until)
}

#[cfg(test)]
#[path = "epoch_transition_tests.rs"]
mod tests;
