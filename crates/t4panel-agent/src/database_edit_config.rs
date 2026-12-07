//! Explicit, bounded write access for configured bot databases.
use sqlx::mysql::MySqlConnectOptions;
use std::collections::{HashMap, HashSet};

const MAX_BOTS: usize = 2048;
const MAX_ROSTER_BYTES: usize = 64 * 1024;

pub(crate) fn from_env(
    connections: &HashMap<String, MySqlConnectOptions>,
) -> Result<HashSet<String>, Box<dyn std::error::Error>> {
    let legacy = std::env::var("T4PANEL_AGENT_DATABASE_EDIT_BOT");
    let roster = std::env::var("T4PANEL_AGENT_DATABASE_EDIT_BOTS");
    if matches!(&legacy, Err(std::env::VarError::NotUnicode(_)))
        || matches!(&roster, Err(std::env::VarError::NotUnicode(_)))
    {
        return Err("invalid database edit configuration encoding".into());
    }
    parse(legacy.ok().as_deref(), roster.ok().as_deref(), connections).map_err(Into::into)
}

fn parse(
    legacy: Option<&str>,
    roster: Option<&str>,
    connections: &HashMap<String, MySqlConnectOptions>,
) -> Result<HashSet<String>, &'static str> {
    if legacy.is_some() && roster.is_some() {
        return Err("conflicting database edit configurations");
    }
    let bots = match (legacy, roster) {
        (Some(bot), None) => vec![bot.to_owned()],
        (None, Some(raw)) if raw.len() <= MAX_ROSTER_BYTES => {
            serde_json::from_str::<Vec<String>>(raw).map_err(|_| "invalid database edit roster")?
        }
        (None, Some(_)) => return Err("database edit roster exceeds size limit"),
        (None, None) => Vec::new(),
        (Some(_), Some(_)) => unreachable!(),
    };
    if bots.len() > MAX_BOTS {
        return Err("database edit roster exceeds bot limit");
    }
    let mut result = HashSet::new();
    for bot in bots {
        if !crate::bot_id::valid(&bot) || !connections.contains_key(&bot) || !result.insert(bot) {
            return Err("invalid, duplicate or unbound database edit bot");
        }
    }
    Ok(result)
}

#[cfg(test)]
#[path = "database_edit_config_tests.rs"]
mod tests;
