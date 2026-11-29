use crate::database::{db_error, quote_identifier};
use crate::database_schema::{count_rows, next_offset};
use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::MySqlConnection;

pub(crate) async fn read_tables(
    db: &mut MySqlConnection,
    (limit, offset): (u32, u32),
    search: &str,
) -> Result<Value, StatusCode> {
    let tables = sqlx::query_scalar::<_, String>(
        "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() \
         AND TABLE_TYPE = 'BASE TABLE' AND LOCATE(LOWER(?), LOWER(TABLE_NAME)) > 0 \
         ORDER BY BINARY TABLE_NAME LIMIT ? OFFSET ?",
    )
    .bind(search)
    .bind(limit)
    .bind(offset)
    .fetch_all(&mut *db)
    .await
    .map_err(db_error)?;
    let total: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE' AND LOCATE(LOWER(?), LOWER(TABLE_NAME)) > 0",
    ).bind(search).fetch_one(&mut *db).await.map_err(db_error)?;
    let mut counts = serde_json::Map::new();
    for table in &tables {
        counts.insert(
            table.clone(),
            json!(count_rows(db, &quote_identifier(table)).await?),
        );
    }
    Ok(
        json!({"tables": tables, "rowCounts": counts, "total": total, "nextOffset": next_offset(total, limit, offset)}),
    )
}

#[cfg(test)]
#[path = "database_tables_tests.rs"]
mod tests;
