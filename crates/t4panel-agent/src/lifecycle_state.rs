use serde::Deserialize;
use std::{
    fs,
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::Path,
};

pub(crate) struct State {
    pub(crate) state: String,
    pub(crate) updated_at: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema: u64,
    #[serde(rename = "botId")]
    bot_id: String,
    state: String,
    #[serde(rename = "updatedAt")]
    updated_at: u64,
}

pub(crate) fn read(path: &Path, bot: &str, owner: u32) -> io::Result<Option<State>> {
    let metadata = match fs::symlink_metadata(path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(error),
    };
    if !metadata.file_type().is_file()
        || metadata.uid() != owner
        || metadata.nlink() != 1
        || metadata.len() > 4096
        || metadata.mode() & 0o022 != 0
    {
        return Err(io::Error::other("unsafe lifecycle state"));
    }
    let mut bytes = Vec::new();
    fs::File::open(path)?.take(4097).read_to_end(&mut bytes)?;
    if bytes.len() > 4096 {
        return Err(io::Error::other("lifecycle state too large"));
    }
    let document: Document = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
    if document.schema != 1
        || document.bot_id != bot
        || !matches!(
            document.state.as_str(),
            "starting" | "running" | "stopping" | "stopped"
        )
    {
        return Err(io::Error::other("invalid lifecycle state"));
    }
    Ok(Some(State {
        state: document.state,
        updated_at: document.updated_at,
    }))
}

pub(crate) fn blocks(path: &Path, bot: &str, owner: u32) -> io::Result<bool> {
    Ok(read(path, bot, owner)?.is_some_and(|state| state.state != "running"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn durable_state_blocks_only_non_running_state_for_its_bot() {
        let dir = std::env::temp_dir().join(format!("t4-lifecycle-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("8863203143.json");
        let owner = fs::metadata(&dir).unwrap().uid();
        fs::write(
            &path,
            r#"{"schema":1,"botId":"8863203143","state":"running","updatedAt":100}"#,
        )
        .unwrap();
        assert!(!blocks(&path, "8863203143", owner).unwrap());
        fs::write(
            &path,
            r#"{"schema":1,"botId":"8863203143","state":"stopping","updatedAt":101}"#,
        )
        .unwrap();
        assert!(blocks(&path, "8863203143", owner).unwrap());
        assert!(read(&path, "8973044179", owner).is_err());
        fs::write(&path, "invalid").unwrap();
        assert!(blocks(&path, "8863203143", owner).is_err());
        fs::remove_dir_all(dir).unwrap();
    }
}
