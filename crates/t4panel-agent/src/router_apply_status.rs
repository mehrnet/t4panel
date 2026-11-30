use serde::Deserialize;
use std::{collections::BTreeMap, fs, io, os::unix::fs::MetadataExt, path::Path};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Status {
    schema: u8,
    revision: String,
    routing_revision: String,
    policies: BTreeMap<String, String>,
}

pub(crate) fn is_applied(bot: &str, revision: &str) -> io::Result<bool> {
    let Some(path) = std::env::var_os("T4PANEL_AGENT_ROUTER_APPLIED_FILE") else {
        return Ok(false);
    };
    status_at(Path::new(&path), bot, revision)
}

fn status_at(path: &Path, bot: &str, revision: &str) -> io::Result<bool> {
    status_at_owned(path, bot, revision, 0)
}

fn status_at_owned(path: &Path, bot: &str, revision: &str, owner_uid: u32) -> io::Result<bool> {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(false),
        Err(error) => return Err(error),
    };
    if !metadata.is_file()
        || metadata.uid() != owner_uid
        || metadata.nlink() != 1
        || metadata.mode() & 0o022 != 0
        || metadata.len() > 128 * 1024
    {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let status: Status = serde_json::from_slice(&fs::read(path)?)
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "invalid router status"))?;
    if status.schema != 1 || !valid_hash(&status.revision) || !valid_hash(&status.routing_revision)
    {
        return Err(io::ErrorKind::InvalidData.into());
    }
    Ok(status
        .policies
        .get(bot)
        .is_some_and(|applied| applied == revision))
}

fn valid_hash(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn matches_only_the_requested_bot_revision() {
        let path = std::env::temp_dir().join(format!(
            "t4-router-applied-{}-{}",
            std::process::id(),
            "b".repeat(64)
        ));
        fs::write(
            &path,
            format!(
                r#"{{"schema":1,"revision":"{}","routing_revision":"{}","policies":{{"8863203143":"{}"}}}}"#,
                "a".repeat(64),
                "c".repeat(64),
                "b".repeat(64)
            ),
        )
        .unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let owner_uid = fs::metadata(&path).unwrap().uid();
        assert!(status_at_owned(&path, "8863203143", &"b".repeat(64), owner_uid).unwrap());
        assert!(!status_at_owned(&path, "8973044179", &"b".repeat(64), owner_uid).unwrap());
        assert!(!status_at_owned(&path, "8863203143", &"c".repeat(64), owner_uid).unwrap());
        fs::remove_file(path).unwrap();
    }
}
