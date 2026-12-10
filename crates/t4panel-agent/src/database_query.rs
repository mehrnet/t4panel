use crate::database::{Access, db_error};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use futures_util::TryStreamExt;
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::{Column, Connection, MySqlConnection, Row};
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

#[path = "database_query_schema.rs"]
mod schema;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Request {
    pub(crate) sql: String,
    #[serde(default)]
    pub(crate) confirm_write: bool,
}

fn single_query(sql: &str) -> Result<&str, StatusCode> {
    let sql = sql
        .trim()
        .strip_suffix(';')
        .unwrap_or(sql.trim())
        .trim_end();
    if sql.len() > 16_384
        || sql.is_empty()
        || sql.contains(';')
        || sql.contains('#')
        || sql.contains("--")
        || sql.contains("/*")
    {
        return Err(StatusCode::BAD_REQUEST);
    }
    Ok(sql)
}

fn keyword(sql: &str, word: &str) -> bool {
    sql.get(..word.len())
        .is_some_and(|s| s.eq_ignore_ascii_case(word))
        && sql
            .as_bytes()
            .get(word.len())
            .is_some_and(u8::is_ascii_whitespace)
}

fn bounded_query(sql: &str) -> Result<String, StatusCode> {
    let sql = single_query(sql)?;
    if !keyword(sql, "SELECT") {
        return Err(StatusCode::BAD_REQUEST);
    }
    Ok(format!("SELECT * FROM ({sql}) AS t4panel_query LIMIT 101"))
}

pub(crate) fn query_for(request: &Request, can_write: bool) -> Result<(String, bool), StatusCode> {
    let input = single_query(&request.sql)?;
    let write = ["INSERT", "UPDATE", "DELETE"]
        .iter()
        .any(|word| keyword(input, word))
        || schema::is_write(input);
    if write && (!request.confirm_write || !can_write) {
        return Err(StatusCode::FORBIDDEN);
    }
    let sql = if write {
        input.to_owned()
    } else {
        bounded_query(input)?
    };
    Ok((sql, write))
}

pub(crate) fn authorize(headers: &HeaderMap, state: &Access, bot: &str) -> Result<(), StatusCode> {
    let token = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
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
    Ok(())
}

fn write_fence(
    write: bool,
    bot: &str,
    headers: &HeaderMap,
    state: &Access,
    snapshot: &Arc<crate::database_registry::Snapshot>,
) -> Result<Option<std::fs::File>, StatusCode> {
    if !write {
        return Ok(None);
    }
    let fence = crate::mutation_fence::acquire_authorized(bot, headers, &state.key, &state.zone)?;
    state.registry.ensure_write_snapshot(snapshot, &fence)?;
    Ok(fence)
}

pub(crate) async fn execute(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Request>,
) -> Result<Json<Value>, StatusCode> {
    authorize(&headers, &state, &bot)?;
    let registry = state.registry.snapshot()?;
    let (sql, write) = query_for(&request, registry.editable_bots.contains(&bot))?;
    let fence = write_fence(write, &bot, &headers, &state, &registry)?;
    let fenced = fence.is_some();
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    let task = tokio::task::spawn_blocking(move || {
        let _fence = fence;
        let _permit = state
            .permits
            .try_acquire()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        runtime.block_on(async {
            let operation = async {
                let mut db = crate::database_scope::connect(&settings).await?;
                if write {
                    write_query(&mut db, &sql).await
                } else {
                    run(&mut db, &sql).await
                }
            };
            if write && fenced {
                operation.await
            } else {
                tokio::time::timeout(Duration::from_secs(5), operation)
                    .await
                    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
            }
        })
    });
    let result = tokio::time::timeout(Duration::from_secs(5), task)
        .await
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    result.map(Json)
}

pub(crate) async fn write_query(db: &mut MySqlConnection, sql: &str) -> Result<Value, StatusCode> {
    crate::database_edit::strict_writes(db).await?;
    let result = if schema::is_write(sql) {
        // MariaDB implicitly commits DDL. Do not claim a transaction can roll it back.
        sqlx::query(sql)
            .execute(&mut *db)
            .await
            .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?
    } else {
        let mut tx = db.begin().await.map_err(db_error)?;
        let result = sqlx::query(sql)
            .execute(&mut *tx)
            .await
            .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
        tx.commit().await.map_err(db_error)?;
        result
    };
    let affected = result.rows_affected();
    Ok(
        json!({"columns": [], "rows": [], "truncated": false, "readOnly": false, "affectedRows": affected}),
    )
}

async fn run(db: &mut MySqlConnection, sql: &str) -> Result<Value, StatusCode> {
    sqlx::query("START TRANSACTION READ ONLY")
        .execute(&mut *db)
        .await
        .map_err(db_error)?;
    let (columns, values, truncated) = read_query(db, sql).await?;
    sqlx::query("ROLLBACK")
        .execute(&mut *db)
        .await
        .map_err(db_error)?;
    Ok(json!({"columns": columns, "rows": values, "truncated": truncated, "readOnly": true}))
}

type QueryRows = (Vec<String>, Vec<Vec<Option<String>>>, bool);
async fn read_query(db: &mut MySqlConnection, sql: &str) -> Result<QueryRows, StatusCode> {
    let mut stream = sqlx::raw_sql(sql).fetch(db);
    let mut columns = Vec::new();
    let mut values = Vec::new();
    let mut bytes = 0usize;
    while let Some(row) = stream
        .try_next()
        .await
        .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?
    {
        if values.len() == 100 {
            return Ok((columns, values, true));
        }
        if row.len() > 256 {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        if columns.is_empty() {
            columns = row.columns().iter().map(|c| c.name().to_owned()).collect();
        }
        let mut output = Vec::with_capacity(row.len());
        for i in 0..row.len() {
            let value = row
                .try_get_unchecked::<Option<String>, _>(i)
                .map_err(|_| StatusCode::UNPROCESSABLE_ENTITY)?;
            bytes = bytes.saturating_add(value.as_ref().map_or(0, String::len));
            if bytes > 1024 * 1024 {
                return Err(StatusCode::PAYLOAD_TOO_LARGE);
            }
            output.push(value);
        }
        values.push(output);
    }
    Ok((columns, values, false))
}

#[cfg(test)]
#[path = "database_query_tests.rs"]
mod tests;
