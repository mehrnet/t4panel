//! Bounded in-memory quota counts for the exclusively locked write journal.
use crate::database_write_journal_io::{Directory, Stamp};
use std::{collections::HashMap, io};

const MAX_CACHED_BOTS: usize = 2048;

#[derive(Default)]
pub(crate) struct Counts {
    stamp: Option<Stamp>,
    values: HashMap<String, usize>,
    #[cfg(test)]
    pub(crate) scans: usize,
}

impl Counts {
    pub(crate) fn invalidate(&mut self) {
        self.stamp = None;
        self.values.clear();
    }

    pub(crate) fn synchronize(&mut self, directory: &Directory) -> io::Result<()> {
        let stamp = directory.stamp()?;
        if self.stamp != Some(stamp) {
            self.values.clear();
            self.stamp = Some(stamp);
        }
        Ok(())
    }

    pub(crate) fn count(&mut self, directory: &Directory, bot: &str) -> io::Result<usize> {
        self.synchronize(directory)?;
        if let Some(value) = self.values.get(bot) {
            return Ok(*value);
        }
        let before = self.stamp;
        #[cfg(test)]
        {
            self.scans += 1;
        }
        let count = directory.count(&format!("{bot}."))?;
        if Some(directory.stamp()?) != before {
            self.invalidate();
            return Err(io::Error::other("write journal changed while counting"));
        }
        if self.values.len() >= MAX_CACHED_BOTS {
            self.values.clear();
        }
        self.values.insert(bot.to_owned(), count);
        Ok(count)
    }

    pub(crate) fn unchanged(&mut self, directory: &Directory) -> io::Result<()> {
        if self.stamp != Some(directory.stamp()?) {
            self.invalidate();
            return Err(io::Error::other("write journal changed before reservation"));
        }
        Ok(())
    }

    pub(crate) fn changed(&mut self, directory: &Directory, bot: Option<&str>) -> io::Result<()> {
        let stamp = directory.stamp()?;
        if let Some(bot) = bot {
            let count = self.values.get_mut(bot).ok_or(io::ErrorKind::InvalidData)?;
            *count = count.checked_add(1).ok_or(io::ErrorKind::InvalidData)?;
        }
        self.stamp = Some(stamp);
        Ok(())
    }
}
