use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::{
        Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

pub struct Edits {
    root: PathBuf,
    lock: Mutex<()>,
}

impl Edits {
    pub fn new(root: PathBuf) -> Self {
        Self {
            root,
            lock: Mutex::new(()),
        }
    }

    fn path(&self, bot: &str, path: &str) -> PathBuf {
        self.root
            .join(format!("{:x}", Sha256::digest(format!("{bot}/{path}"))))
    }

    pub fn size(&self, bot: &str, path: &str) -> Option<u64> {
        fs::metadata(self.path(bot, path)).ok().map(|m| m.len())
    }

    pub fn apply(&self, bot: &str, path: &str, preview: &mut Value) -> io::Result<()> {
        match fs::read_to_string(self.path(bot, path)) {
            Ok(text) => preview["text"] = json!(text),
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => return Err(error),
        }
        preview["editable"] = json!(true);
        Ok(())
    }

    pub fn save(
        &self,
        bot: &str,
        path: &str,
        preview: &mut Value,
        expected: &str,
        text: &str,
    ) -> io::Result<bool> {
        let _guard = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("file edit lock unavailable"))?;
        self.apply(bot, path, preview)?;
        if preview["text"].as_str() != Some(expected) {
            return Ok(false);
        }
        write_atomic(&self.root, &self.path(bot, path), text)?;
        Ok(true)
    }
}

fn write_atomic(root: &Path, path: &Path, text: &str) -> io::Result<()> {
    use std::io::Write;
    static NEXT: AtomicU64 = AtomicU64::new(0);
    let temporary = root.join(format!(
        ".save-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)?;
    let result = file
        .write_all(text.as_bytes())
        .and_then(|()| file.sync_all())
        .and_then(|()| fs::rename(&temporary, path));
    if result.is_err() {
        let _ = fs::remove_file(temporary);
    }
    result
}
