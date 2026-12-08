use crate::database::{Access, db_error, quote_identifier};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::Deserialize;
use serde_json::{Value, json};
use sqlx::mysql::MySqlConnectOptions;
use sqlx::{Connection, MySqlConnection};
use std::collections::{HashMap, HashSet};
use std::{
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const MAX_SQL: usize = 16 * 1024 * 1024;
const HEADER: &str =
    "-- t4panel: single InnoDB table; triggers and other database objects are excluded\n";
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Import {
    pub(crate) table: String,
    pub(crate) sql: String,
    pub(crate) apply: bool,
}

pub(crate) fn valid(request: &Import) -> bool {
    request.sql.len() <= MAX_SQL
        && !request.table.is_empty()
        && request.table.len() <= 256
        && !request.table.contains('\0')
}

fn authorized(headers: &HeaderMap, state: &Access, bot: &str) -> Result<(), StatusCode> {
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

pub(crate) async fn handle(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(request): Json<Import>,
) -> Result<Json<Value>, StatusCode> {
    authorized(&headers, &state, &bot)?;
    let registry = state.registry.snapshot()?;
    if !registry.editable_bots.contains(&bot) {
        return Err(StatusCode::FORBIDDEN);
    }
    let fence = if request.apply {
        crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?
    } else {
        None
    };
    if request.apply {
        state.registry.ensure_write_snapshot(&registry, &fence)?;
    }
    if !valid(&request) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    let result = crate::mutation_fence::finish(fence, Duration::from_secs(30), async move {
        let _permit = state
            .permits
            .try_acquire()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let mut db = MySqlConnection::connect_with(&settings)
            .await
            .map_err(db_error)?;
        process(&mut db, &request).await
    })
    .await?;
    result.map(Json)
}

fn is_value(value: &str) -> bool {
    if value == "NULL" {
        return true;
    }
    value
        .strip_prefix("UNHEX('")
        .and_then(|s| s.strip_suffix("')"))
        .is_some_and(|s| s.len() % 2 == 0 && s.bytes().all(|b| b.is_ascii_hexdigit()))
}

fn parse<'a>(sql: &'a str, table: &str, columns: &[String]) -> Result<Vec<&'a str>, StatusCode> {
    let (body, expected_rows) =
        crate::database_integrity::verify(sql).ok_or(StatusCode::BAD_REQUEST)?;
    if !body.starts_with(HEADER) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let names = columns
        .iter()
        .map(|c| quote_identifier(c))
        .collect::<Vec<_>>()
        .join(",");
    let prefix = format!("INSERT INTO {} ({names}) VALUES (", quote_identifier(table));
    let mut rows = Vec::new();
    for line in body.lines() {
        if !line.starts_with("INSERT INTO ") {
            continue;
        }
        let values = line
            .strip_prefix(&prefix)
            .and_then(|s| s.strip_suffix(");"))
            .ok_or(StatusCode::BAD_REQUEST)?;
        let values = values.split(',').collect::<Vec<_>>();
        if values.len() != columns.len()
            || !values.iter().all(|v| is_value(v))
            || rows.len() >= crate::database_integrity::MAX_ROWS
        {
            return Err(StatusCode::BAD_REQUEST);
        }
        rows.push(line);
    }
    if rows.len() != expected_rows {
        return Err(StatusCode::BAD_REQUEST);
    }
    Ok(rows)
}

pub(crate) async fn process(
    db: &mut MySqlConnection,
    request: &Import,
) -> Result<Value, StatusCode> {
    crate::database_edit::strict_writes(db).await?;
    let mut tx = db.begin().await.map_err(db_error)?;
    sqlx::query(&format!(
        "SELECT * FROM {} LIMIT 0",
        quote_identifier(&request.table)
    ))
    .execute(&mut *tx)
    .await
    .map_err(db_error)?;
    let columns = crate::database_export::validate_table(&mut tx, &request.table).await?;
    let rows = parse(&request.sql, &request.table, &columns)?;
    let (body, _) =
        crate::database_integrity::verify(&request.sql).ok_or(StatusCode::BAD_REQUEST)?;
    let expected = crate::database_schema_fingerprint::from_export(body)?;
    if let Some(expected) = expected {
        let actual =
            crate::database_schema_fingerprint::fingerprint(&mut tx, &request.table).await?;
        if expected != actual {
            return Err(StatusCode::PRECONDITION_FAILED);
        }
    }
    let conflicts = if request.apply {
        None
    } else {
        crate::database_import_preview::conflicts(&mut tx, &request.table, &columns, &rows).await?
    };
    if request.apply {
        for row in &rows {
            sqlx::query(row)
                .execute(&mut *tx)
                .await
                .map_err(|_| StatusCode::CONFLICT)?;
        }
        tx.commit().await.map_err(db_error)?;
    } else {
        tx.rollback().await.map_err(db_error)?;
    }
    Ok(
        json!({"table":request.table,"rows":rows.len(),"applied":request.apply,"schemaVerified":expected.is_some(),"existingKeyConflicts":conflicts}),
    )
}

pub(crate) fn load_connections(
    raw: &str,
) -> Result<HashMap<String, MySqlConnectOptions>, Box<dyn std::error::Error>> {
    let settings: HashMap<String, Vec<String>> = serde_json::from_str(raw)?;
    build_connections(settings)
}

pub(crate) fn build_connections(
    settings: HashMap<String, Vec<String>>,
) -> Result<HashMap<String, MySqlConnectOptions>, Box<dyn std::error::Error>> {
    let mut connections = HashMap::new();
    let mut schemas = HashSet::new();
    let mut users = HashSet::new();
    for (bot, settings) in settings {
        let [socket, database, user, password] = settings.as_slice() else {
            return Err("Expected socket, database, user and password".into());
        };
        if !crate::bot_id::valid(&bot)
            || !socket.starts_with('/')
            || !crate::database_export::identifier(database)
            || user.is_empty()
            || password.is_empty()
        {
            return Err("Invalid database binding".into());
        }
        // Existing symlink aliases for the same socket must share an identity.
        // An unavailable socket remains usable as configuration, so provisioning
        // must independently verify server identity and grants before activation.
        let socket_id = std::fs::canonicalize(socket)
            .unwrap_or_else(|_| std::path::PathBuf::from(socket.as_str()));
        if !schemas.insert((socket_id.clone(), database.clone()))
            || !users.insert((socket_id, user.clone()))
        {
            return Err(
                "Database bindings must have a unique schema and account per socket".into(),
            );
        }
        connections.insert(
            bot,
            MySqlConnectOptions::new()
                .socket(socket)
                .database(database)
                .username(user)
                .password(password),
        );
    }
    Ok(connections)
}

#[cfg(test)]
#[path = "database_import_tests.rs"]
mod tests;
