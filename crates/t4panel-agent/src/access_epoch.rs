//! Optional local ownership epoch fence; absent unless explicitly configured.
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use std::{
    fs::{self, File},
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::Path,
};

pub(crate) fn current(bot: &str) -> io::Result<Option<u64>> {
    match std::env::var_os("T4PANEL_AGENT_ACCESS_EPOCH_ROOT") {
        None => Ok(None),
        Some(root) => read_from(Path::new(&root), bot, 0).map(Some),
    }
}

fn read_from(root: &Path, bot: &str, owner: u32) -> io::Result<u64> {
    if !crate::bot_id::valid(bot) || !root.is_absolute() || fs::canonicalize(root)? != root {
        return Err(io::Error::other("unsafe epoch directory"));
    }
    let directory = File::open(root)?;
    let info = directory.metadata()?;
    if !info.is_dir() || info.uid() != owner || info.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe epoch directory"));
    }
    let fd = openat2(
        &directory,
        format!("{bot}.epoch"),
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    let file = File::from(fd);
    let info = file.metadata()?;
    if !info.is_file() || info.uid() != owner || info.nlink() != 1 || info.mode() & 0o7777 != 0o644
    {
        return Err(io::Error::other("unsafe epoch file"));
    }
    let mut content = String::new();
    file.take(22).read_to_string(&mut content)?;
    let epoch = content
        .strip_suffix('\n')
        .and_then(|value| value.parse::<u64>().ok())
        .filter(|value| *value > 0 && *value <= 9_007_199_254_740_991)
        .ok_or_else(|| io::Error::other("invalid epoch"))?;
    if content != format!("{epoch}\n") {
        return Err(io::Error::other("invalid epoch"));
    }
    Ok(epoch)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
    #[test]
    fn epoch_file_rejects_bad_modes_values_and_links() {
        let root = std::env::temp_dir().join(format!("t4-access-epoch-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
        let owner = fs::metadata(&root).unwrap().uid();
        let file = root.join("8863203143.epoch");
        fs::write(&file, "7\n").unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(read_from(&root, "8863203143", owner).unwrap(), 7);
        fs::set_permissions(&file, fs::Permissions::from_mode(0o666)).unwrap();
        assert!(read_from(&root, "8863203143", owner).is_err());
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        fs::write(&file, "07\n").unwrap();
        assert!(read_from(&root, "8863203143", owner).is_err());
        fs::remove_file(&file).unwrap();
        symlink("missing", &file).unwrap();
        assert!(read_from(&root, "8863203143", owner).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
