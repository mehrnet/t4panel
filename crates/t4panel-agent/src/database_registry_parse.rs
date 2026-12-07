//! Parse complete database snapshots without logging or exposing credentials.
use crate::database_registry::Snapshot;
use serde::Deserialize;
use std::{
    collections::{HashMap, HashSet},
    io,
};

const MAX_BOTS: usize = 2048;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema: u8,
    bindings: Vec<Binding>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
struct Binding {
    bot_id: String,
    socket: String,
    database: String,
    username: String,
    password: String,
    writable: bool,
}

pub(crate) fn parse(bytes: &[u8]) -> io::Result<Snapshot> {
    let document: Document =
        serde_json::from_slice(bytes).map_err(|_| io::Error::other("invalid database registry"))?;
    if document.schema != 1 || document.bindings.len() > MAX_BOTS {
        return Err(io::Error::other("invalid database registry"));
    }
    let mut raw = HashMap::new();
    let mut editable_bots = HashSet::new();
    for row in document.bindings {
        if !crate::bot_id::valid(&row.bot_id)
            || row.password.len() > 4096
            || row.username.len() > 256
            || row.socket.len() > 4096
            || raw
                .insert(
                    row.bot_id.clone(),
                    vec![row.socket, row.database, row.username, row.password],
                )
                .is_some()
        {
            return Err(io::Error::other(
                "invalid or duplicate database registry binding",
            ));
        }
        if row.writable {
            editable_bots.insert(row.bot_id);
        }
    }
    let connections = crate::database_import::build_connections(raw)
        .map_err(|_| io::Error::other("invalid database registry binding"))?;
    Ok(Snapshot {
        connections,
        editable_bots,
    })
}

#[cfg(test)]
#[path = "database_registry_parse_tests.rs"]
mod tests;
