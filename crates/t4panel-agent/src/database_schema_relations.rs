use axum::http::StatusCode;
use serde_json::{Value, json};
use sqlx::{MySqlConnection, Row, mysql::MySqlRow};

const MAX_ROWS: usize = 512;
fn index_row(row: &MySqlRow) -> Result<Value, sqlx::Error> {
    Ok(json!({
        "name": row.try_get::<String, _>(0)?,
        "unique": row.try_get::<i64, _>(1)? == 0,
        "position": row.try_get::<i64, _>(2)?,
        "column": row.try_get::<Option<String>, _>(3)?,
        "type": row.try_get::<String, _>(4)?,
        "prefixLength": row.try_get::<Option<i64>, _>(5)?,
        "order": row.try_get::<Option<String>, _>(6)?,
    }))
}
fn foreign_key_row(row: &MySqlRow) -> Result<Value, sqlx::Error> {
    Ok(json!({
        "name": row.try_get::<String, _>(0)?,
        "position": row.try_get::<i64, _>(1)?,
        "column": row.try_get::<String, _>(2)?,
        "referencedSchema": row.try_get::<String, _>(3)?,
        "referencedTable": row.try_get::<String, _>(4)?,
        "referencedColumn": row.try_get::<String, _>(5)?,
        "onUpdate": row.try_get::<Option<String>, _>(6)?,
        "onDelete": row.try_get::<Option<String>, _>(7)?,
    }))
}
fn convert(
    rows: &[MySqlRow],
    render: fn(&MySqlRow) -> Result<Value, sqlx::Error>,
) -> Result<Vec<Value>, StatusCode> {
    if rows.len() > MAX_ROWS {
        return Err(StatusCode::PAYLOAD_TOO_LARGE);
    }
    rows.iter()
        .map(render)
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}
pub(crate) async fn indexes(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<Vec<Value>, StatusCode> {
    let rows = sqlx::query("SELECT INDEX_NAME, CAST(NON_UNIQUE AS SIGNED), CAST(SEQ_IN_INDEX AS SIGNED), COLUMN_NAME, INDEX_TYPE, CAST(SUB_PART AS SIGNED), COLLATION FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? ORDER BY BINARY INDEX_NAME, SEQ_IN_INDEX LIMIT 513")
        .bind(table).fetch_all(db).await.map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    convert(&rows, index_row)
}
pub(crate) async fn foreign_keys(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<Vec<Value>, StatusCode> {
    let rows = sqlx::query("SELECT k.CONSTRAINT_NAME, CAST(k.ORDINAL_POSITION AS SIGNED), k.COLUMN_NAME, k.REFERENCED_TABLE_SCHEMA, k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME, r.UPDATE_RULE, r.DELETE_RULE FROM information_schema.KEY_COLUMN_USAGE k LEFT JOIN information_schema.REFERENTIAL_CONSTRAINTS r ON r.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA AND r.CONSTRAINT_NAME=k.CONSTRAINT_NAME AND r.TABLE_NAME=k.TABLE_NAME WHERE k.TABLE_SCHEMA=DATABASE() AND BINARY k.TABLE_NAME=? AND k.REFERENCED_TABLE_NAME IS NOT NULL ORDER BY BINARY k.CONSTRAINT_NAME, k.ORDINAL_POSITION LIMIT 513")
        .bind(table).fetch_all(db).await.map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    convert(&rows, foreign_key_row)
}
