//! Optional identity seals prevent replacement of bot-scoped mutation locks.
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use serde::Deserialize;
use std::{
    fs::{File, Metadata},
    io::{self, Read},
    os::unix::fs::MetadataExt,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct Seal {
    schema: u8,
    bot_id: String,
    device: u64,
    inode: u64,
}

pub(crate) fn required() -> io::Result<bool> {
    match std::env::var_os("T4PANEL_AGENT_MUTATION_FENCE_SEALS") {
        None => Ok(false),
        Some(value) if value == "0" => Ok(false),
        Some(value) if value == "1" => Ok(true),
        _ => Err(io::Error::other(
            "invalid mutation fence seal configuration",
        )),
    }
}

fn open(directory: &File, name: &str, owner: u32) -> io::Result<(File, Metadata)> {
    let file = File::from(openat2(
        directory,
        name,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?);
    let info = file.metadata()?;
    if !info.is_file()
        || info.uid() != owner
        || info.nlink() != 1
        || info.mode() & 0o7777 != 0o640
        || info.dev() != directory.metadata()?.dev()
    {
        return Err(io::Error::other("unsafe mutation fence identity file"));
    }
    Ok((file, info))
}

fn fingerprint(info: &Metadata) -> (u64, u64, u64, i64, i64, i64, i64) {
    (
        info.dev(),
        info.ino(),
        info.len(),
        info.mtime(),
        info.mtime_nsec(),
        info.ctime(),
        info.ctime_nsec(),
    )
}

pub(crate) fn verify(directory: &File, lock: &File, bot: &str, owner: u32) -> io::Result<()> {
    let (mut file, before) = open(directory, &format!("{bot}.seal"), owner)?;
    if before.len() == 0 || before.len() > 512 {
        return Err(io::Error::other("invalid mutation fence seal"));
    }
    let mut bytes = Vec::new();
    (&mut file).take(513).read_to_end(&mut bytes)?;
    let (_, current_seal) = open(directory, &format!("{bot}.seal"), owner)?;
    if bytes.len() as u64 != before.len()
        || fingerprint(&before) != fingerprint(&file.metadata()?)
        || fingerprint(&before) != fingerprint(&current_seal)
    {
        return Err(io::Error::other("mutation fence seal changed"));
    }
    let seal: Seal = serde_json::from_slice(&bytes)
        .map_err(|_| io::Error::other("invalid mutation fence seal"))?;
    let info = lock.metadata()?;
    let (_, current_lock) = open(directory, &format!("{bot}.lock"), owner)?;
    if seal.schema != 1
        || seal.bot_id != bot
        || (seal.device, seal.inode) != (info.dev(), info.ino())
        || (info.dev(), info.ino()) != (current_lock.dev(), current_lock.ino())
    {
        return Err(io::Error::other("mutation fence identity mismatch"));
    }
    Ok(())
}
