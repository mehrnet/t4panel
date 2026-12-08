use std::{
    collections::{HashMap, HashSet},
    fs::{self, File},
    io,
    os::unix::fs::MetadataExt,
    path::Path,
    sync::Mutex,
};

use rustix::fs::{AtFlags, Mode, OFlags, ResolveFlags, StatxFlags, fgetxattr, openat2, statx};

const MAX_WORKTREES: usize = 512;

pub(crate) struct Registry {
    roots: HashMap<String, File>,
    dynamic_parent: Option<File>,
    staging_parent: Option<File>,
    staging_instance: Mutex<Option<crate::worktree_stage::Instance>>,
}

impl Registry {
    pub(crate) fn open(&self, bot: &str) -> io::Result<Option<File>> {
        if let Some(root) = self.roots.get(bot) {
            return root.try_clone().map(Some);
        }
        let Some(parent) = &self.dynamic_parent else {
            return Ok(None);
        };
        if !valid_bot_id(bot) {
            return Ok(None);
        }
        match open_bot(parent, bot, &mut HashSet::new()) {
            Ok(root) => Ok(Some(root)),
            Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(error) => Err(error),
        }
    }

    pub(crate) fn configured(&self) -> bool {
        !self.roots.is_empty() || self.dynamic_parent.is_some()
    }

    fn staging_root(&self, tree: &File) -> io::Result<File> {
        let parent = self
            .staging_parent
            .as_ref()
            .ok_or(io::ErrorKind::NotFound)?;
        let parent_meta = parent.metadata()?;
        let agent_uid = rustix::process::geteuid().as_raw();
        if (parent_meta.uid() != 0 && parent_meta.uid() != agent_uid)
            || parent_meta.mode() & 0o022 != 0
        {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        let stage = File::from(openat2(
            parent,
            ".t4panel-agent-staging",
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
            Mode::empty(),
            ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
        )?);
        let meta = stage.metadata()?;
        if meta.uid() != agent_uid
            || meta.mode() & 0o7777 != 0o700
            || meta.dev() != tree.metadata()?.dev()
            || mount_id(&stage)? != mount_id(tree)?
        {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        let mut acl = [0u8; 16384];
        if !matches!(
            fgetxattr(&stage, "system.posix_acl_default", &mut acl[..]),
            Err(rustix::io::Errno::NODATA)
        ) {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        Ok(stage)
    }

    pub(crate) fn staging_ready(&self, tree: &File) -> io::Result<()> {
        let stage = self.staging_root(tree)?;
        let instance = self
            .staging_instance
            .lock()
            .map_err(|_| io::Error::other("staging lock unavailable"))?;
        if let Some(instance) = instance.as_ref() {
            instance.open(&stage)?;
        }
        Ok(())
    }

    pub(crate) fn staging(&self, tree: &File) -> io::Result<File> {
        let stage = self.staging_root(tree)?;
        let mut instance = self
            .staging_instance
            .lock()
            .map_err(|_| io::Error::other("staging lock unavailable"))?;
        if instance.is_none() {
            *instance = Some(crate::worktree_stage::Instance::create(&stage)?);
        }
        instance
            .as_ref()
            .ok_or(io::ErrorKind::NotFound)?
            .open(&stage)
    }
}

fn mount_id(file: &File) -> io::Result<u64> {
    let info = statx(file, "", AtFlags::EMPTY_PATH, StatxFlags::MNT_ID)?;
    if info.stx_mask & StatxFlags::MNT_ID.bits() == 0 {
        return Err(io::ErrorKind::Unsupported.into());
    }
    Ok(info.stx_mnt_id)
}

pub(crate) fn from_env() -> io::Result<Registry> {
    let raw = std::env::var("T4PANEL_AGENT_WORKTREES").ok();
    let pilot = std::env::var_os("T4PANEL_AGENT_PILOT_WORKTREE");
    let parent =
        std::env::var_os("T4PANEL_AGENT_WORKTREE_PARENT").unwrap_or_else(|| "/t4panel".into());
    let dynamic = match std::env::var("T4PANEL_AGENT_DYNAMIC_WORKTREES") {
        Ok(value) if value == "1" => true,
        Ok(_) => return Err(io::ErrorKind::InvalidInput.into()),
        Err(std::env::VarError::NotPresent) => false,
        Err(std::env::VarError::NotUnicode(_)) => return Err(io::ErrorKind::InvalidInput.into()),
    };
    let roots = load_roots(
        raw.as_deref(),
        pilot.as_deref().map(Path::new),
        Path::new(&parent),
    )?;
    let dynamic_parent = dynamic
        .then(|| open_parent(Path::new(&parent)))
        .transpose()?;
    let staging_parent = (!roots.is_empty() || dynamic)
        .then(|| open_parent(Path::new(&parent)))
        .transpose()?;
    Ok(Registry {
        roots,
        dynamic_parent,
        staging_parent,
        staging_instance: Mutex::new(None),
    })
}

fn load_roots(
    raw: Option<&str>,
    pilot: Option<&Path>,
    parent_path: &Path,
) -> io::Result<HashMap<String, File>> {
    let configured = configuration(raw, pilot, parent_path)?;
    if configured.is_empty() {
        return Ok(HashMap::new());
    }
    let parent = open_parent(parent_path)?;
    let mut identities = HashSet::new();
    configured
        .into_keys()
        .map(|bot| {
            let root = open_bot(&parent, &bot, &mut identities)?;
            Ok((bot, root))
        })
        .collect()
}

fn open_parent(path: &Path) -> io::Result<File> {
    if !path.is_absolute() || path == Path::new("/") || fs::canonicalize(path)? != path {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let root = File::open("/")?;
    let relative = path
        .strip_prefix("/")
        .map_err(|_| io::ErrorKind::InvalidInput)?;
    let fd = openat2(
        &root,
        relative,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS,
    )?;
    let parent = File::from(fd);
    if !parent.metadata()?.is_dir() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(parent)
}

fn configuration(
    raw: Option<&str>,
    pilot: Option<&Path>,
    parent: &Path,
) -> io::Result<HashMap<String, String>> {
    let mut configured = match raw {
        Some(value) => serde_json::from_str::<HashMap<String, String>>(value)
            .map_err(|_| io::Error::from(io::ErrorKind::InvalidInput))?,
        None => HashMap::new(),
    };
    if let Some(path) = pilot {
        let value = path
            .to_str()
            .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?;
        if configured
            .insert(crate::worktree::BOT.to_owned(), value.to_owned())
            .is_some_and(|previous| previous != value)
        {
            return Err(io::ErrorKind::InvalidInput.into());
        }
    }
    if configured.len() > MAX_WORKTREES
        || configured
            .iter()
            .any(|(bot, path)| !valid_bot_id(bot) || Path::new(path) != parent.join(bot))
    {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(configured)
}

fn open_bot(parent: &File, bot: &str, identities: &mut HashSet<(u64, u64)>) -> io::Result<File> {
    let fd = openat2(
        parent,
        bot,
        OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC,
        Mode::empty(),
        ResolveFlags::BENEATH | ResolveFlags::NO_SYMLINKS | ResolveFlags::NO_XDEV,
    )?;
    let root = File::from(fd);
    let metadata = root.metadata()?;
    if !metadata.is_dir() || !identities.insert((metadata.dev(), metadata.ino())) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(root)
}

fn valid_bot_id(bot: &str) -> bool {
    crate::bot_id::valid(bot)
}

#[cfg(test)]
#[path = "worktree_registry_tests.rs"]
mod tests;
