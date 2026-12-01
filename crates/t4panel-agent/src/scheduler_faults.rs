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
    load_or_initialize(path, 0)
}

fn load_or_initialize(path: &Path, owner: u32) -> io::Result<HashSet<String>> {
    let marker = path.with_file_name("fault-reservations.initialized");
    match fs::symlink_metadata(&marker) {
        Ok(_) => {
            if !load_owned(&marker, owner)?.is_empty() {
                return Err(io::Error::other("invalid scheduler initialization marker"));
            }
            fs::symlink_metadata(path)
                .map_err(|_| io::Error::other("scheduler fault journal is missing"))?;
            load_owned(path, owner)
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {
            let parent = path
                .parent()
                .ok_or_else(|| io::Error::other("missing journal parent"))?;
            if parent.read_dir()?.next().transpose()?.is_some() {
                return Err(io::Error::other(
                    "scheduler journal bootstrap requires an empty state directory",
                ));
            }
            let empty = HashSet::new();
            save(path, &empty)?;
            save(&marker, &empty)?;
            Ok(empty)
        }
        Err(error) => Err(error),
    }
}

fn load_owned(path: &Path, owner: u32) -> io::Result<HashSet<String>> {
    let fd = match open(
        path,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
    ) {
        Ok(fd) => fd,
        Err(rustix::io::Errno::NOENT) => return Ok(HashSet::new()),
        Err(error) => return Err(error.into()),
    };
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
