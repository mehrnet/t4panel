//! Optional bot-specific access fence for ownership handoffs.
use rustix::fs::{Mode, OFlags, ResolveFlags, openat2};
use std::{
    fs::{self, File},
    io,
    os::unix::fs::MetadataExt,
    path::Path,
};

pub(crate) fn allowed(bot: &str) -> bool {
    match std::env::var_os("T4PANEL_AGENT_ACCESS_GATE_ROOT") {
        None => true,
        Some(root) => allowed_from(Path::new(&root), bot, 0).unwrap_or(false),
    }
}

fn allowed_from(root: &Path, bot: &str, owner: u32) -> io::Result<bool> {
    if !crate::bot_id::valid(bot) || !root.is_absolute() || fs::canonicalize(root)? != root {
        return Err(io::Error::other("unsafe access fence directory"));
    }
    let directory = File::open(root)?;
    let info = directory.metadata()?;
    if !info.is_dir() || info.uid() != owner || info.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe access fence directory"));
    }
    match openat2(
        &directory,
        format!("{bot}.denied"),
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    ) {
        Ok(_) => Ok(false),
        Err(error) if io::Error::from(error).kind() == io::ErrorKind::NotFound => Ok(true),
        Err(error) => Err(io::Error::from(error)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};

    #[test]
    fn bot_access_fence_denies_one_bot_and_fails_closed_on_unsafe_paths() {
        let root = std::env::temp_dir().join(format!("t4-access-gate-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
        let owner = fs::metadata(&root).unwrap().uid();
        let first = "8863203143";
        let second = "8973044179";
        assert!(allowed_from(&root, first, owner).unwrap());
        fs::write(root.join(format!("{first}.denied")), "").unwrap();
        assert!(!allowed_from(&root, first, owner).unwrap());
        assert!(allowed_from(&root, second, owner).unwrap());
        fs::remove_file(root.join(format!("{first}.denied"))).unwrap();
        symlink("missing", root.join(format!("{first}.denied"))).unwrap();
        assert!(allowed_from(&root, first, owner).is_err());
        fs::set_permissions(&root, fs::Permissions::from_mode(0o777)).unwrap();
        assert!(allowed_from(&root, second, owner).is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
