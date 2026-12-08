use crate::database::{Access, db_error, quote_identifier, table_layout};
use axum::{
    Json,
    extract::{Path, State},
    http::{HeaderMap, StatusCode, header},
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::{Connection, MySqlConnection};
use std::{
    collections::BTreeMap,
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Change {
    pub(crate) action: String,
    pub(crate) table: String,
    pub(crate) values: BTreeMap<String, Option<String>>,
}

pub(crate) fn valid(change: &Change) -> bool {
    matches!(change.action.as_str(), "insert" | "delete")
        && !change.table.is_empty()
        && change.table.len() <= 256
        && !change.table.contains('\0')
        && !change.values.is_empty()
        && change.values.len() <= 64
        && change.values.iter().all(|(key, value)| {
            !key.is_empty() && key.len() <= 256 && value.as_ref().is_none_or(|v| v.len() <= 16384)
        })
}

pub(crate) async fn handle(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(change): Json<Change>,
) -> Result<Json<Value>, StatusCode> {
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
    let registry = state.registry.snapshot()?;
    if !registry.editable_bots.contains(&bot) {
        return Err(StatusCode::FORBIDDEN);
    }
    let fence = crate::mutation_fence::acquire_authorized(&bot, &headers, &state.key, &state.zone)?;
    state.registry.ensure_write_snapshot(&registry, &fence)?;
    if !valid(&change) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    crate::mutation_fence::finish(fence, Duration::from_secs(5), async move {
        let _permit = state
            .permits
            .try_acquire()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let mut db = crate::database_scope::connect(&settings).await?;
        apply(&mut db, &change).await
    })
    .await??;
    Ok(Json(json!({"ok":true})))
}

async fn apply(db: &mut MySqlConnection, change: &Change) -> Result<(), StatusCode> {
    apply_inner(db, change, false).await
}

pub(crate) async fn apply_tracked(
    db: &mut MySqlConnection,
    change: &Change,
) -> Result<(), StatusCode> {
    apply_inner(db, change, true).await
}

async fn apply_inner(
    db: &mut MySqlConnection,
    change: &Change,
    require_innodb: bool,
) -> Result<(), StatusCode> {
    crate::database_edit::strict_writes(db).await?;
    let mut tx = db.begin().await.map_err(db_error)?;
    if require_innodb {
        require_transactional_table(&mut tx, &change.table).await?;
    }
    let (columns, primary) = table_layout(&mut tx, &change.table).await?;
    if change.values.keys().any(|key| !columns.contains(key)) {
        return Err(StatusCode::BAD_REQUEST);
    }
    if change.action == "delete"
        && (primary.is_empty()
            || change.values.len() != columns.len()
            || primary
                .iter()
                .any(|key| change.values.get(key).is_none_or(Option::is_none))
            || change
                .values
                .values()
                .flatten()
                .any(|value| value.chars().count() >= 1024))
    {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let affected = run_change(&mut tx, change).await?;
    if affected != 1 {
        return Err(StatusCode::CONFLICT);
    }
    tx.commit().await.map_err(db_error)?;
    Ok(())
}

async fn require_transactional_table(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<(), StatusCode> {
    // Keep a metadata lock until commit so the checked table cannot change engines.
    sqlx::query(&format!(
        "SELECT * FROM {} LIMIT 0",
        quote_identifier(table)
    ))
    .execute(&mut *db)
    .await
    .map_err(db_error)?;
    let engine: Option<String> = sqlx::query_scalar("SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? AND TABLE_TYPE='BASE TABLE'")
        .bind(table).fetch_optional(&mut *db).await.map_err(db_error)?.flatten();
    if !engine.is_some_and(|value| value.eq_ignore_ascii_case("innodb")) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(())
}

pub(crate) async fn run_change(
    db: &mut MySqlConnection,
    change: &Change,
) -> Result<u64, StatusCode> {
    let table = quote_identifier(&change.table);
    let columns: Vec<String> = change
        .values
        .keys()
        .map(|key| quote_identifier(key))
        .collect();
    let sql = if change.action == "insert" {
        format!(
            "INSERT INTO {table} ({}) VALUES ({})",
            columns.join(","),
            vec!["?"; columns.len()].join(",")
        )
    } else {
        let conditions = columns
            .iter()
            .map(|key| format!("BINARY CONVERT({key} USING utf8mb4) <=> BINARY ?"))
            .collect::<Vec<_>>()
            .join(" AND ");
        format!("DELETE FROM {table} WHERE {conditions} LIMIT 1")
    };
    let mut query = sqlx::query(&sql);
    for value in change.values.values() {
        query = query.bind(value.as_deref());
    }
    Ok(query.execute(db).await.map_err(db_error)?.rows_affected())
}

#[cfg(test)]
mod tests {
    use super::*;
    async fn rejects_invalid_insert(db: &mut MySqlConnection, change: &mut Change) {
        change.values.insert("value".into(), Some("invalid".into()));
        assert!(apply(db, change).await.is_err());
        let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM row_test")
            .fetch_one(db)
            .await
            .unwrap();
        assert_eq!(count, 0);
        change.values.insert("value".into(), Some("2".into()));
    }
    #[test]
    fn transactional_insert_delete_and_conflicts() {
        let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
            return;
        };
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let opts = sqlx::mysql::MySqlConnectOptions::new()
                    .socket(socket)
                    .username("root")
                    .database("test");
                let mut db = MySqlConnection::connect_with(&opts).await.unwrap();
                sqlx::query(
                    "CREATE TABLE row_test (id VARCHAR(20) PRIMARY KEY, value INT, note TEXT NULL)",
                )
                .execute(&mut db)
                .await
                .unwrap();
                let mut values = BTreeMap::new();
                values.insert("id".into(), Some("ABC".into()));
                values.insert("value".into(), Some("2".into()));
                values.insert("note".into(), None);
                let mut change = Change {
                    action: "insert".into(),
                    table: "row_test".into(),
                    values,
                };
                rejects_invalid_insert(&mut db, &mut change).await;
                assert!(apply(&mut db, &change).await.is_ok());
                change.action = "delete".into();
                change.values.insert("value".into(), Some("3".into()));
                assert_eq!(apply(&mut db, &change).await, Err(StatusCode::CONFLICT));
                let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM row_test")
                    .fetch_one(&mut db)
                    .await
                    .unwrap();
                assert_eq!(count, 1);
                change.values.insert("value".into(), Some("2".into()));
                assert!(apply(&mut db, &change).await.is_ok());
                assert_eq!(apply(&mut db, &change).await, Err(StatusCode::CONFLICT));
                sqlx::query("DROP TABLE row_test")
                    .execute(&mut db)
                    .await
                    .unwrap();
            });
    }
}
