use crate::database::db_error;
use axum::http::StatusCode;
use sha2::{Digest, Sha256};
use sqlx::MySqlConnection;

const MARKER: &str = "-- t4panel-schema-sha256=";

type Column = (
    String,
    String,
    String,
    Option<String>,
    Option<String>,
    String,
);

pub(crate) async fn fingerprint(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<String, StatusCode> {
    let columns: Vec<Column> = sqlx::query_as("SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, CHARACTER_SET_NAME, COLLATION_NAME, EXTRA FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? ORDER BY ORDINAL_POSITION")
        .bind(table).fetch_all(db).await.map_err(db_error)?;
    let bytes = serde_json::to_vec(&columns).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    Ok(format!("{:x}", Sha256::digest(bytes)))
}

pub(crate) fn marker(hash: &str) -> String {
    format!("{MARKER}{hash}\n")
}

pub(crate) fn from_export(body: &str) -> Result<Option<&str>, StatusCode> {
    let mut hashes = body.lines().filter_map(|line| line.strip_prefix(MARKER));
    let Some(hash) = hashes.next() else {
        return Ok(None);
    };
    if hashes.next().is_some() || hash.len() != 64 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(StatusCode::BAD_REQUEST);
    }
    Ok(Some(hash))
}
