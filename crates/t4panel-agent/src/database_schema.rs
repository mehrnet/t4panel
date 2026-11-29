use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::{MySqlConnection, Row};

pub async fn read(db: &mut MySqlConnection, table: &str) -> Result<Value, StatusCode> {
    let columns = sqlx::query(
        "SELECT c.COLUMN_NAME, c.COLUMN_TYPE, c.IS_NULLABLE, c.COLUMN_DEFAULT, c.COLUMN_KEY, c.EXTRA          FROM information_schema.COLUMNS c JOIN information_schema.TABLES t          ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME          WHERE c.TABLE_SCHEMA = DATABASE() AND BINARY c.TABLE_NAME = ? AND t.TABLE_TYPE = 'BASE TABLE'          ORDER BY c.ORDINAL_POSITION LIMIT 257",
    )
    .bind(table)
    .fetch_all(&mut *db)
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    if columns.is_empty() {
        return Err(StatusCode::NOT_FOUND);
    }
    if columns.len() > 256 {
        return Err(StatusCode::PAYLOAD_TOO_LARGE);
    }
    let columns = columns
        .iter()
        .map(|row| {
            Ok(json!({
                "name": row.try_get::<String, _>(0)?,
                "type": row.try_get::<String, _>(1)?,
                "nullable": row.try_get::<String, _>(2)? == "YES",
                "default": row.try_get::<Option<String>, _>(3)?,
                "key": row.try_get::<String, _>(4)?,
                "extra": row.try_get::<String, _>(5)?,
            }))
        })
        .collect::<Result<Vec<_>, sqlx::Error>>()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let indexes = crate::database_schema_relations::indexes(db, table).await?;
    let foreign_keys = crate::database_schema_relations::foreign_keys(db, table).await?;
    Ok(json!({"schema": columns, "indexes": indexes, "foreignKeys": foreign_keys}))
}

pub(crate) fn next_offset(total: i64, limit: u32, offset: u32) -> Option<u32> {
    offset
        .checked_add(limit)
        .filter(|next| i64::from(*next) < total)
}

pub(crate) async fn count_rows(
    db: &mut MySqlConnection,
    quoted_table: &str,
) -> Result<i64, StatusCode> {
    sqlx::query_scalar(&format!("SELECT COUNT(*) FROM {quoted_table}"))
        .fetch_one(db)
        .await
        .map_err(crate::database::db_error)
}

pub(crate) fn project_columns(columns: &[String]) -> String {
    columns
        .iter()
        .map(|col| {
            format!(
                "LEFT(CONVERT({} USING utf8mb4), 1024)",
                crate::database::quote_identifier(col)
            )
        })
        .collect::<Vec<_>>()
        .join(",")
}

#[cfg(test)]
#[path = "database_schema_tests.rs"]
mod tests;
