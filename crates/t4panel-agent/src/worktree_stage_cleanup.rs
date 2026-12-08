//! Bounded cleanup of abandoned versioned staging instances.
use rustix::fs::{AtFlags, Dir, FlockOperation, flock, unlinkat};
use std::{fs::File, io, os::unix::fs::MetadataExt};

const MAX_SCAN: usize = 64;
const MAX_INSTANCES: usize = 2;
const MAX_ENTRIES: usize = 1024;
// A staged copy adds its temporary root above the source's 64-directory limit.
const MAX_DEPTH: usize = 65;

fn recognized(name: &str) -> bool {
    let Some(rest) = name.strip_prefix(".t4panel-run-v1-") else {
        return false;
    };
    let Some((pid, rest)) = rest.split_once('-') else {
        return false;
    };
    let Some((nanos, serial)) = rest.split_once('-') else {
        return false;
    };
    !pid.is_empty()
        && pid.len() <= 10
        && pid.bytes().all(|byte| byte.is_ascii_digit())
        && nanos.len() == 32
        && serial.len() == 16
        && nanos
            .bytes()
            .chain(serial.bytes())
            .all(|byte| byte.is_ascii_hexdigit())
}

fn remove_tree(dir: &File, remaining: &mut usize, depth: usize) -> io::Result<()> {
    if depth > MAX_DEPTH {
        return Err(io::ErrorKind::InvalidData.into());
    }
    for entry in Dir::read_from(dir)? {
        let entry = entry?;
        let name = entry
            .file_name()
            .to_str()
            .map_err(|_| io::ErrorKind::InvalidData)?;
        if matches!(name, "." | "..") {
            continue;
        }
        *remaining = remaining.checked_sub(1).ok_or(io::ErrorKind::InvalidData)?;
        match crate::worktree_stage::open_directory(dir, name) {
            Ok(child) => {
                crate::worktree_copy::make_removable(&child)?;
                remove_tree(&child, remaining, depth + 1)?;
                unlinkat(dir, name, AtFlags::REMOVEDIR)?;
            }
            Err(error) if matches!(error.raw_os_error(), Some(20 | 40)) => {
                unlinkat(dir, name, AtFlags::empty())?;
            }
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

fn remove_instance(root: &File, name: &str, remaining: &mut usize) -> io::Result<()> {
    let directory = crate::worktree_stage::open_directory(root, name)?;
    let meta = directory.metadata()?;
    if meta.uid() != rustix::process::geteuid().as_raw() || meta.mode() & 0o7777 != 0o700 {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    flock(&directory, FlockOperation::NonBlockingLockExclusive).map_err(io::Error::from)?;
    remove_tree(&directory, remaining, 0)?;
    let current = crate::worktree_stage::open_directory(root, name)?.metadata()?;
    if (meta.dev(), meta.ino()) != (current.dev(), current.ino()) {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    unlinkat(root, name, AtFlags::REMOVEDIR)?;
    root.sync_all()
}

pub(crate) fn reclaim(root: &File) {
    let Ok(entries) = Dir::read_from(root) else {
        return;
    };
    let mut remaining = MAX_INSTANCES;
    let mut budget = MAX_ENTRIES;
    let mut deferred = 0usize;
    for entry in entries.take(MAX_SCAN).flatten() {
        let Ok(name) = entry.file_name().to_str() else {
            continue;
        };
        if recognized(name) {
            match remove_instance(root, name, &mut budget) {
                Ok(()) => remaining -= 1,
                Err(error) if error.kind() == io::ErrorKind::WouldBlock => (),
                Err(_) => deferred += 1,
            }
        }
        if remaining == 0 || budget == 0 {
            break;
        }
    }
    if remaining != MAX_INSTANCES || deferred != 0 {
        eprintln!(
            "File staging recovery: reclaimed={}, deferred={}, budget_exhausted={}",
            MAX_INSTANCES - remaining,
            deferred,
            budget == 0
        );
    }
}
