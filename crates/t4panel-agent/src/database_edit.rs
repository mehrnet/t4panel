use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::{Connection, MySqlConnection};

use crate::database::{Access, db_error, quote_identifier, table_layout};

#[derive(Serialize)]
pub(crate) struct Editing {
    key: String,
    columns: Vec<String>,
    nullable: Vec<String>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Edit {
    pub(crate) table: String,
    pub(crate) column: String,
    pub(crate) key: String,
    pub(crate) expected: Option<String>,
    #[serde(deserialize_with = "Option::deserialize")]
    pub(crate) value: Option<String>,
}

pub(crate) async fn strict_writes(db: &mut MySqlConnection) -> Result<(), StatusCode> {
    sqlx::query("SET SESSION sql_mode = CONCAT(@@SESSION.sql_mode, ',STRICT_ALL_TABLES')")
        .execute(db)
        .await
        .map_err(db_error)?;
    Ok(())
}

pub(crate) async fn layout(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<Option<Editing>, StatusCode> {
    let (_, primary) = table_layout(db, table).await?;
    let [key] = primary.as_slice() else {
        return Ok(None);
    };
    let columns: Vec<(String, String, String, String, String)> = sqlx::query_as(
        "SELECT COLUMN_NAME, DATA_TYPE, EXTRA, PRIVILEGES, IS_NULLABLE FROM information_schema.COLUMNS \
         WHERE TABLE_SCHEMA = DATABASE() AND BINARY TABLE_NAME = ?",
    )
    .bind(table)
    .fetch_all(db)
    .await
    .map_err(db_error)?;
    let supported_key = columns.iter().any(|(column, kind, _, _, _)| {
        column == key
            && matches!(
                kind.as_str(),
                "tinyint" | "smallint" | "mediumint" | "int" | "bigint" | "char" | "varchar"
            )
    });
    if !supported_key {
        return Ok(None);
    }
    let nullable = columns
        .iter()
        .filter(|(_, _, _, _, nullable)| nullable == "YES")
        .map(|(name, _, _, _, _)| name.clone())
        .collect();
    let columns = columns
        .into_iter()
        .filter_map(|(column, kind, extra, privileges, _)| {
            (column != *key
                && !extra.to_ascii_lowercase().contains("generated")
                && privileges
                    .split(',')
                    .any(|privilege| privilege.trim().eq_ignore_ascii_case("update"))
                && editable_type(&kind))
            .then_some(column)
        })
        .collect();
    Ok(Some(Editing {
        key: key.clone(),
        columns,
        nullable,
    }))
}

fn editable_type(kind: &str) -> bool {
    matches!(
        kind,
        "char"
            | "varchar"
            | "tinytext"
            | "text"
            | "mediumtext"
            | "longtext"
            | "tinyint"
            | "smallint"
            | "mediumint"
            | "int"
            | "bigint"
            | "decimal"
            | "float"
            | "double"
            | "date"
            | "datetime"
            | "timestamp"
            | "time"
    )
}

pub(crate) fn valid_edit(edit: &Edit) -> bool {
    !edit.table.is_empty()
        && edit.table.len() <= 256
        && edit
            .value
            .as_ref()
            .is_none_or(|value| value.len() <= 16_384)
        && edit
            .expected
            .as_ref()
            .is_none_or(|value| value.chars().count() < 1024)
        && edit.key.chars().count() < 1024
}

pub(crate) async fn save(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(edit): Json<Edit>,
) -> Result<Json<Value>, StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.strip_prefix("Bearer "))
        .ok_or(StatusCode::UNAUTHORIZED)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .as_secs();
    if !crate::browser_grant::session_bot(token, &state.key, &state.zone, now, "zone")
        .is_some_and(|(subject, _)| subject == bot)
    {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let registry = state.registry.snapshot()?;
    if !registry.editable_bots.contains(&bot) {
        return Err(StatusCode::FORBIDDEN);
    }
    let fence = crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
    state.registry.ensure_write_snapshot(&registry, &fence)?;
    if !valid_edit(&edit) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    crate::mutation_fence::finish(fence, Duration::from_secs(2), async move {
        let _permit = state
            .permits
            .try_acquire()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let mut db = MySqlConnection::connect_with(&settings)
            .await
            .map_err(db_error)?;
        update(&mut db, edit).await
    })
    .await??;
    Ok(Json(json!({"ok": true})))
}

async fn update(db: &mut MySqlConnection, edit: Edit) -> Result<(), StatusCode> {
    if apply(db, &edit).await? != 1 {
        return Err(StatusCode::CONFLICT);
    }
    Ok(())
}

pub(crate) async fn apply(db: &mut MySqlConnection, edit: &Edit) -> Result<u64, StatusCode> {
    strict_writes(db).await?;
    let editing = layout(db, &edit.table)
        .await?
        .ok_or(StatusCode::UNPROCESSABLE_ENTITY)?;
    if !editing.columns.contains(&edit.column) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let table = quote_identifier(&edit.table);
    let key = quote_identifier(&editing.key);
    let column = quote_identifier(&edit.column);
    let result = sqlx::query(&format!(
        "UPDATE {table} SET {column} = ? WHERE BINARY CONVERT({key} USING utf8mb4) = BINARY ? \
         AND BINARY CONVERT({column} USING utf8mb4) <=> BINARY ?"
    ))
    .bind(edit.value.as_deref())
    .bind(&edit.key)
    .bind(edit.expected.as_deref())
    .execute(db)
    .await
    .map_err(db_error)?;
    Ok(result.rows_affected())
}

#[cfg(test)]
#[path = "database_edit_tests.rs"]
mod tests;
