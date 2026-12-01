//! Durable fail-closed reservations for uninitialized tenant scheduler state.
use rustix::fs::{Mode, OFlags, open};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashSet,
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_BYTES: u64 = 256 * 1024;
const MAX_BOTS: usize = 2048;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema: u8,
    bots: Vec<String>,
}

pub(crate) fn load(path: &Path) -> io::Result<HashSet<String>> {
    load_initialized(
        path,
        Path::new("/etc/t4panel-scheduler/fault-reservations.seal"),
        0,
    )
}

fn load_initialized(path: &Path, seal: &Path, owner: u32) -> io::Result<HashSet<String>> {
    let parent = seal
        .parent()
        .ok_or_else(|| io::Error::other("missing scheduler seal directory"))?;
    let info = fs::symlink_metadata(parent)?;
    if !info.is_dir() || info.uid() != owner || info.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe scheduler seal directory"));
    }
    let sealed = load_owned(seal, owner)
        .map_err(|error| io::Error::other(format!("scheduler initialization seal: {error}")))?;
    if !sealed.is_empty() {
        return Err(io::Error::other("invalid scheduler initialization seal"));
    }
    let marker = path.with_file_name("fault-reservations.initialized");
    let initialized = load_owned(&marker, owner)
        .map_err(|error| io::Error::other(format!("scheduler initialization marker: {error}")))?;
    if !initialized.is_empty() {
        return Err(io::Error::other("invalid scheduler initialization marker"));
    }
    load_owned(path, owner).map_err(|error| {
        if error.kind() == io::ErrorKind::NotFound {
            io::Error::other("scheduler fault journal is missing")
        } else {
            error
        }
    })
}

fn load_owned(path: &Path, owner: u32) -> io::Result<HashSet<String>> {
    let fd = open(
        path,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
    )
    .map_err(io::Error::from)?;
    let file = File::from(fd);
    let info = file.metadata()?;
    if !info.is_file()
        || info.uid() != owner
        || info.nlink() != 1
        || info.mode() & 0o7777 != 0o600
        || info.len() > MAX_BYTES
    {
        return Err(io::Error::other("unsafe scheduler fault journal"));
    }
    let mut bytes = Vec::new();
    file.take(MAX_BYTES + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(io::Error::other("scheduler fault journal too large"));
    }
    let document: Document = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
    let mut bots = HashSet::new();
    if document.schema != 1
        || document.bots.len() > MAX_BOTS
        || document
            .bots
            .into_iter()
            .any(|bot| !crate::bot_id::valid(&bot) || !bots.insert(bot))
    {
        return Err(io::Error::other("invalid scheduler fault journal"));
    }
    Ok(bots)
}

pub(crate) fn save(path: &Path, bots: &HashSet<String>) -> io::Result<()> {
    if bots.len() > MAX_BOTS || bots.iter().any(|bot| !crate::bot_id::valid(bot)) {
        return Err(io::Error::other("invalid scheduler fault reservations"));
    }
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::other("missing journal parent"))?;
    let mut sorted = bots.iter().cloned().collect::<Vec<_>>();
    sorted.sort();
    let bytes = serde_json::to_vec(&Document {
        schema: 1,
        bots: sorted,
    })
    .map_err(io::Error::other)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(io::Error::other("scheduler fault journal too large"));
    }
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(io::Error::other)?
        .as_nanos();
    let temporary = parent.join(format!(".scheduler-faults-{}-{nonce}", std::process::id()));
    let result = (|| {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&temporary)?;
        file.write_all(&bytes)?;
        file.sync_all()?;
        fs::rename(&temporary, path)?;
        File::open(parent)?.sync_all()
    })();
    let _ = fs::remove_file(temporary);
    result
}

#[cfg(test)]
#[path = "scheduler_faults_tests.rs"]
mod tests;
