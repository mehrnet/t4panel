//! Validated root-owned roster for the shared tenant scheduler.
use rustix::fs::{Mode, OFlags, open};
use serde::Deserialize;
use std::{
    collections::{HashMap, HashSet},
    fs,
    io::{self, Read},
    os::unix::fs::MetadataExt,
    path::Path,
};

// Accommodates 2,048 maximum-length IDs and 2,048 per-bot revisions.
const MAX_BYTES: u64 = 256 * 1024;
const MAX_BOTS: usize = 2048;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema: u64,
    #[serde(rename = "botIds")]
    bot_ids: Vec<String>,
    #[serde(default)]
    revisions: HashMap<String, String>,
}

fn exceeds_tracking_limit(document: &Document) -> bool {
    document
        .bot_ids
        .iter()
        .chain(document.revisions.keys())
        .collect::<HashSet<_>>()
        .len()
        > MAX_BOTS
}

pub(crate) fn load(path: &Path) -> io::Result<Vec<String>> {
    load_owned(path, 0)
}

pub(crate) fn snapshot(path: &Path) -> io::Result<(Vec<String>, HashMap<String, String>)> {
    document_owned(path, 0).map(|document| (document.bot_ids, document.revisions))
}

pub(crate) fn enabled(path: &Path, bot: &str) -> io::Result<bool> {
    load(path).map(|bots| bots.iter().any(|candidate| candidate == bot))
}

fn load_owned(path: &Path, owner: u32) -> io::Result<Vec<String>> {
    document_owned(path, owner).map(|document| document.bot_ids)
}

fn document_owned(path: &Path, owner: u32) -> io::Result<Document> {
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::other("scheduler roster has no parent"))?;
    let directory = fs::symlink_metadata(parent)?;
    if !directory.is_dir() || directory.uid() != owner || directory.mode() & 0o022 != 0 {
        return Err(io::Error::other("unsafe scheduler roster directory"));
    }
    let descriptor = open(
        path,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )
    .map_err(io::Error::from)?;
    let mut file = fs::File::from(descriptor);
    let metadata = file.metadata()?;
    if !metadata.is_file()
        || metadata.uid() != owner
        || metadata.nlink() != 1
        || metadata.len() > MAX_BYTES
        || metadata.mode() & 0o022 != 0
    {
        return Err(io::Error::other("unsafe scheduler roster file"));
    }
    let mut bytes = Vec::new();
    Read::take(&mut file, MAX_BYTES + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err(io::Error::other("scheduler roster too large"));
    }
    let document: Document = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
    let mut seen = HashSet::new();
    if document.schema != 1
        || document.bot_ids.len() > MAX_BOTS
        || document.revisions.len() > MAX_BOTS
        || exceeds_tracking_limit(&document)
        || document.revisions.iter().any(|(bot, revision)| {
            !crate::bot_id::valid(bot)
                || revision.len() != 32
                || !revision
                    .bytes()
                    .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
        })
        || document
            .bot_ids
            .iter()
            .any(|bot| !crate::bot_id::valid(bot) || !seen.insert(bot))
    {
        return Err(io::Error::other("invalid scheduler roster"));
    }
    Ok(document)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn maximum_length_ids_and_revisions_fit_the_roster() {
        let directory =
            std::env::temp_dir().join(format!("t4-roster-capacity-{}", std::process::id()));
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
        let path = directory.join("bots.json");
        let bots: Vec<String> = (0..MAX_BOTS)
            .map(|id| format!("{}", 10_000_000_000_000_000_000_u64 + id as u64))
            .collect();
        let revisions: HashMap<_, _> = bots
            .iter()
            .map(|bot| (bot.clone(), "a".repeat(32)))
            .collect();
        let bytes = serde_json::to_vec(
            &serde_json::json!({"schema": 1, "botIds": bots, "revisions": revisions}),
        )
        .unwrap();
        assert!(bytes.len() > 64 * 1024 && bytes.len() as u64 <= MAX_BYTES);
        fs::write(&path, bytes).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let owner = fs::metadata(&directory).unwrap().uid();
        let document = document_owned(&path, owner).unwrap();
        assert_eq!(document.bot_ids.len(), MAX_BOTS);
        assert_eq!(document.revisions.len(), MAX_BOTS);
        let mut revisions = document.revisions;
        revisions.remove(&document.bot_ids[0]);
        revisions.insert("7654321098".to_owned(), "b".repeat(32));
        fs::write(
            &path,
            serde_json::to_vec(&serde_json::json!({"schema":1,"botIds":document.bot_ids,
                                                  "revisions":revisions}))
            .unwrap(),
        )
        .unwrap();
        assert!(document_owned(&path, owner).is_err());
        fs::remove_dir_all(directory).unwrap();
    }

    #[test]
    fn validates_schema_ids_duplicates_size_and_file_type() {
        let directory = std::env::temp_dir().join(format!("t4-roster-{}", std::process::id()));
        fs::create_dir(&directory).unwrap();
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700)).unwrap();
        let path = directory.join("bots.json");
        fs::write(
            &path,
            r#"{"schema":1,"botIds":["8863203143","8973044179"]}"#,
        )
        .unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let owner = fs::metadata(&directory).unwrap().uid();
        assert_eq!(load_owned(&path, owner).unwrap().len(), 2);
        fs::write(&path, r#"{"schema":1,"botIds":[],"revisions":{"8863203143":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}"#).unwrap();
        assert_eq!(document_owned(&path, owner).unwrap().revisions.len(), 1);
        fs::write(
            &path,
            r#"{"schema":1,"botIds":[],"revisions":{"8863203143":"invalid"}}"#,
        )
        .unwrap();
        assert!(document_owned(&path, owner).is_err());
        fs::write(
            &path,
            r#"{"schema":1,"botIds":["8863203143","8863203143"]}"#,
        )
        .unwrap();
        assert!(load_owned(&path, owner).is_err());
        fs::write(&path, r#"{"schema":2,"botIds":[]}"#).unwrap();
        assert!(load_owned(&path, owner).is_err());
        let oversized = (1..=MAX_BOTS + 1)
            .map(|id| id.to_string())
            .collect::<Vec<_>>();
        fs::write(
            &path,
            serde_json::to_vec(&serde_json::json!({"schema":1,"botIds":oversized})).unwrap(),
        )
        .unwrap();
        assert!(load_owned(&path, owner).is_err());
        fs::remove_file(&path).unwrap();
        fs::write(directory.join("target"), r#"{"schema":1,"botIds":[]}"#).unwrap();
        std::os::unix::fs::symlink(directory.join("target"), &path).unwrap();
        assert!(load_owned(&path, owner).is_err());
        fs::remove_dir_all(directory).unwrap();
    }
}
