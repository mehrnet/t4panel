//! Bounded reads of root-managed, bot-scoped runtime logs.
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use std::{
    fs::File,
    io::{Read, Seek, SeekFrom},
    os::unix::fs::MetadataExt,
    path::Path,
};

const LIMIT: u64 = 16 * 1024;

pub(crate) fn tail(bot: &str) -> Option<String> {
    tail_from(Path::new("/var/log/t4panel"), bot, 0)
}

pub(crate) fn cron_tail(bot: &str) -> Option<String> {
    cron_tail_from(Path::new("/var/log/t4panel-scheduler-output"), bot, 0)
}

fn protected_root(root: &Path, owner: u32) -> Option<File> {
    let root = File::open(root).ok()?;
    let info = root.metadata().ok()?;
    (info.is_dir() && info.uid() == owner && info.mode() & 0o022 == 0).then_some(root)
}

fn tail_from(root: &Path, bot: &str, owner: u32) -> Option<String> {
    if !crate::bot_id::valid(bot) {
        return None;
    }
    let root = protected_root(root, owner)?;
    let directory = File::from(
        openat2(
            &root,
            bot,
            OFlags::PATH | OFlags::DIRECTORY | OFlags::CLOEXEC | OFlags::NOFOLLOW,
            Mode::empty(),
            ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
        )
        .ok()?,
    );
    let directory_info = directory.metadata().ok()?;
    if directory_info.uid() != owner || directory_info.mode() & 0o022 != 0 {
        return None;
    }
    read_log(&directory, "php-error.log", owner)
}

fn cron_tail_from(root: &Path, bot: &str, owner: u32) -> Option<String> {
    if !crate::bot_id::valid(bot) {
        return None;
    }
    read_log(
        &protected_root(root, owner)?,
        &format!("{bot}.cron.log"),
        owner,
    )
}

fn read_log(directory: &File, name: &str, owner: u32) -> Option<String> {
    let mut file = File::from(
        openat2(
            directory,
            name,
            OFlags::RDONLY | OFlags::CLOEXEC | OFlags::NONBLOCK | OFlags::NOFOLLOW,
            Mode::empty(),
            ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
        )
        .ok()?,
    );
    let info = file.metadata().ok()?;
    if !info.is_file() || info.uid() != owner || info.nlink() != 1 || info.mode() & 0o007 != 0 {
        return None;
    }
    file.seek(SeekFrom::Start(info.len().saturating_sub(LIMIT)))
        .ok()?;
    let mut bytes = Vec::new();
    file.take(LIMIT).read_to_end(&mut bytes).ok()?;
    Some(String::from_utf8_lossy(&bytes).into_owned())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{PermissionsExt, symlink};

    #[test]
    fn log_tail_is_bounded_and_rejects_unsafe_paths() {
        let root = std::env::temp_dir().join(format!("t4-log-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let bot = root.join("8863203143");
        std::fs::create_dir(&bot).unwrap();
        let log = bot.join("php-error.log");
        std::fs::write(&log, vec![b'x'; 20000]).unwrap();
        std::fs::set_permissions(&log, std::fs::Permissions::from_mode(0o640)).unwrap();
        // The agent can traverse this directory but cannot list its contents.
        std::fs::set_permissions(&bot, std::fs::Permissions::from_mode(0o111)).unwrap();
        let owner = root.metadata().unwrap().uid();
        assert_eq!(
            tail_from(&root, "8863203143", owner).unwrap().len(),
            LIMIT as usize
        );
        assert!(tail_from(&root, "../8863203143", owner).is_none());
        std::fs::set_permissions(&bot, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::fs::remove_file(&log).unwrap();
        symlink(root.join("missing"), &log).unwrap();
        std::fs::set_permissions(&bot, std::fs::Permissions::from_mode(0o111)).unwrap();
        assert!(tail_from(&root, "8863203143", owner).is_none());
        std::fs::set_permissions(&bot, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn scheduler_logs_are_bot_scoped_and_reject_unsafe_files() {
        let root = std::env::temp_dir().join(format!("t4-cron-log-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let first = root.join("8863203143.cron.log");
        let peer = root.join("8973044179.cron.log");
        std::fs::write(&first, vec![b'a'; 20000]).unwrap();
        std::fs::write(&peer, b"peer output").unwrap();
        for path in [&first, &peer] {
            std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o640)).unwrap();
        }
        let owner = root.metadata().unwrap().uid();
        assert_eq!(
            cron_tail_from(&root, "8863203143", owner).unwrap().len(),
            LIMIT as usize
        );
        assert_eq!(
            cron_tail_from(&root, "8973044179", owner).as_deref(),
            Some("peer output")
        );
        assert!(cron_tail_from(&root, "../8973044179", owner).is_none());
        std::fs::remove_file(&first).unwrap();
        symlink(&peer, &first).unwrap();
        assert!(cron_tail_from(&root, "8863203143", owner).is_none());
        std::fs::remove_dir_all(root).unwrap();
    }
}
