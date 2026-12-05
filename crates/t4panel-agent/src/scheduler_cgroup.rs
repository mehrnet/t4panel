//! Fail-closed observation of detached cron descendants in cgroup v2.
use std::{fs, io, os::unix::fs::MetadataExt, path::Path};

const ROOT: &str = "/sys/fs/cgroup/system.slice/t4panel-scheduler.service";
const SELF_CGROUP: &str = "0::/system.slice/t4panel-scheduler.service";

pub(crate) fn enabled() -> io::Result<bool> {
    match std::env::var("T4PANEL_SCHEDULER_CGROUP") {
        Ok(value) if value == "1" => Ok(true),
        Ok(value) if value == "0" => Ok(false),
        Err(std::env::VarError::NotPresent) => Ok(false),
        _ => Err(io::Error::other("invalid scheduler cgroup mode")),
    }
}

fn directory(path: &Path) -> io::Result<()> {
    let info = fs::symlink_metadata(path)?;
    if !info.is_dir()
        || info.uid() != 0
        || info.mode() & 0o022 != 0
        || fs::canonicalize(path)? != path
    {
        return Err(io::Error::other("unsafe scheduler cgroup directory"));
    }
    Ok(())
}

pub(crate) fn verify() -> io::Result<()> {
    if !enabled()? {
        return Ok(());
    }
    if !fs::read_to_string("/proc/self/cgroup")?
        .lines()
        .any(|line| line == SELF_CGROUP)
    {
        return Err(io::Error::other(
            "scheduler is outside its delegated service cgroup",
        ));
    }
    directory(Path::new(ROOT))?;
    if !Path::new(ROOT).join("cgroup.controllers").is_file() {
        return Err(io::Error::other(
            "scheduler cgroup v2 delegation is unavailable",
        ));
    }
    Ok(())
}

pub(crate) fn active(bot: &str) -> io::Result<bool> {
    if !enabled()? {
        return Ok(false);
    }
    if !crate::bot_id::valid(bot) {
        return Err(io::Error::other("invalid scheduler bot ID"));
    }
    directory(Path::new(ROOT))?;
    let group = Path::new(ROOT).join(format!("t4panel-job-{bot}"));
    match directory(&group) {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error),
    }
    parse(&fs::read_to_string(group.join("cgroup.events"))?)
}

fn parse(value: &str) -> io::Result<bool> {
    if value.len() > 4096 {
        return Err(io::Error::other("scheduler cgroup status is too large"));
    }
    let matches: Vec<_> = value
        .lines()
        .filter_map(|line| line.strip_prefix("populated "))
        .collect();
    match matches.as_slice() {
        ["0"] => Ok(false),
        ["1"] => Ok(true),
        _ => Err(io::Error::other("invalid scheduler cgroup status")),
    }
}

#[cfg(test)]
mod tests {
    use super::parse;

    #[test]
    fn population_status_rejects_missing_invalid_and_duplicate_values() {
        assert!(parse("populated 1\nfrozen 0\n").unwrap());
        assert!(!parse("populated 0\nfrozen 0\n").unwrap());
        for value in [
            "",
            "populated 2\n",
            "populated 0\npopulated 1\n",
            "populated 1 \n",
        ] {
            assert!(parse(value).is_err());
        }
    }
}
