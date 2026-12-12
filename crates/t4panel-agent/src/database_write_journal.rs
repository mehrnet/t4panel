//! At-most-once reservations and durable, conservative write outcomes.
use crate::database_write_journal_counts::Counts;
use crate::database_write_journal_io::Directory;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{io, path::PathBuf, sync::Mutex};

pub(crate) const MAX_PER_BOT: usize = 512;

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub(crate) struct Record {
    schema: u8,
    bot_id: String,
    operation_id: String,
    digest: String,
    status: Outcome,
    affected_rows: Option<u64>,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Outcome {
    Unconfirmed,
    Completed,
    Indeterminate,
}

impl Record {
    pub(crate) fn public(&self) -> serde_json::Value {
        serde_json::json!({"botId":self.bot_id,"operationId":self.operation_id,
            "status":self.status,"affectedRows":self.affected_rows})
    }

    fn valid(&self, bot: &str, operation: &str) -> bool {
        self.schema == 1
            && self.bot_id == bot
            && self.operation_id == operation
            && self.digest.len() == 64
            && self.digest.bytes().all(|b| b.is_ascii_hexdigit())
            && (self.status == Outcome::Completed) == self.affected_rows.is_some()
    }
}

pub(crate) enum Reservation {
    Fresh(Record),
    Existing(Record),
    Conflict,
    Full,
}

pub(crate) struct Store {
    directory: Directory,
    lock: Mutex<Counts>,
}

pub(crate) fn valid_operation(operation: &str) -> bool {
    operation.len() == 32
        && operation
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn name(bot: &str, operation: &str) -> io::Result<String> {
    if !crate::bot_id::valid(bot) || !valid_operation(operation) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(format!("{bot}.{operation}.json"))
}

fn digest(sql: &str) -> String {
    format!("{:x}", Sha256::digest(sql.as_bytes()))
}

impl Store {
    pub(crate) fn new(root: PathBuf) -> io::Result<Self> {
        Ok(Self {
            directory: Directory::new(root)?,
            lock: Mutex::new(Counts::default()),
        })
    }

    fn read_locked(&self, bot: &str, operation: &str) -> io::Result<Option<Record>> {
        self.directory.check_bot_import(bot)?;
        let Some(bytes) = self.directory.read(&name(bot, operation)?)? else {
            self.directory.check_bot_import(bot)?;
            return Ok(None);
        };
        let record: Record = serde_json::from_slice(&bytes).map_err(io::Error::other)?;
        if !record.valid(bot, operation) {
            return Err(io::ErrorKind::InvalidData.into());
        }
        self.directory.check_bot_import(bot)?;
        Ok(Some(record))
    }

    pub(crate) fn read(&self, bot: &str, operation: &str) -> io::Result<Option<Record>> {
        let _guard = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("write journal lock"))?;
        self.read_locked(bot, operation)
    }

    pub(crate) fn operation_ids(&self, bot: &str) -> io::Result<Vec<String>> {
        if !crate::bot_id::valid(bot) {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        self.directory.check_bot_import(bot)?;
        let prefix = format!("{bot}.");
        let mut ids = Vec::new();
        for name in self.directory.names(&prefix, MAX_PER_BOT)? {
            let operation = name
                .strip_prefix(&prefix)
                .and_then(|s| s.strip_suffix(".json"))
                .filter(|s| valid_operation(s))
                .ok_or(io::ErrorKind::InvalidData)?;
            ids.push(operation.to_owned());
        }
        ids.sort_unstable();
        self.directory.check_bot_import(bot)?;
        Ok(ids)
    }

    pub(crate) fn reserve(&self, bot: &str, operation: &str, sql: &str) -> io::Result<Reservation> {
        let mut counts = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("write journal lock"))?;
        if let Some(record) = self.read_locked(bot, operation)? {
            return Ok(if record.digest == digest(sql) {
                Reservation::Existing(record)
            } else {
                Reservation::Conflict
            });
        }
        if counts.count(&self.directory, bot)? >= MAX_PER_BOT {
            return Ok(Reservation::Full);
        }
        counts.unchanged(&self.directory)?;
        let record = Record {
            schema: 1,
            bot_id: bot.into(),
            operation_id: operation.into(),
            digest: digest(sql),
            status: Outcome::Unconfirmed,
            affected_rows: None,
        };
        let bytes = serde_json::to_vec(&record).map_err(io::Error::other)?;
        self.directory.check_bot_import(bot)?;
        if let Err(error) = self.directory.create(&name(bot, operation)?, &bytes) {
            counts.invalidate();
            return Err(error);
        }
        if let Err(error) = counts.changed(&self.directory, Some(bot)) {
            counts.invalidate();
            return Err(error);
        }
        Ok(Reservation::Fresh(record))
    }

    pub(crate) fn finish(
        &self,
        bot: &str,
        operation: &str,
        affected: Option<u64>,
    ) -> io::Result<()> {
        let mut counts = self
            .lock
            .lock()
            .map_err(|_| io::Error::other("write journal lock"))?;
        counts.synchronize(&self.directory)?;
        let mut record = self
            .read_locked(bot, operation)?
            .ok_or(io::ErrorKind::NotFound)?;
        if record.status != Outcome::Unconfirmed {
            return Err(io::ErrorKind::InvalidData.into());
        }
        record.status = if affected.is_some() {
            Outcome::Completed
        } else {
            Outcome::Indeterminate
        };
        record.affected_rows = affected;
        let bytes = serde_json::to_vec(&record).map_err(io::Error::other)?;
        self.directory.check_bot_import(bot)?;
        let temporary = format!(".{bot}.{operation}.{}.tmp", std::process::id());
        if let Err(error) = self
            .directory
            .replace(&name(bot, operation)?, &temporary, &bytes)
        {
            counts.invalidate();
            return Err(error);
        }
        if let Err(error) = counts.changed(&self.directory, None) {
            counts.invalidate();
            return Err(error);
        }
        Ok(())
    }
}

#[cfg(test)]
#[path = "database_write_journal_tests.rs"]
mod tests;

#[cfg(test)]
#[path = "database_write_journal_counts_tests.rs"]
mod counts_tests;

#[cfg(test)]
#[path = "database_write_journal_transfer_tests.rs"]
mod transfer_tests;
