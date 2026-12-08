use crate::database::{Access, db_error, quote_identifier, table_layout};
use crate::database_rows::{Change, run_change, valid};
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
pub(crate) struct Batch {
    table: String,
    pub(crate) rows: Vec<BTreeMap<String, Option<String>>>,
}

pub(crate) fn valid_batch(batch: &Batch) -> bool {
    !batch.table.is_empty()
        && batch.table.len() <= 256
        && !batch.table.contains('\0')
        && !batch.rows.is_empty()
        && batch.rows.len() <= 100
}

pub(crate) async fn handle(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    headers: HeaderMap,
    Json(batch): Json<Batch>,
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
    if !valid_batch(&batch) {
        return Err(StatusCode::BAD_REQUEST);
    }
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?
        .clone();
    let count = batch.rows.len();
    crate::mutation_fence::finish(fence, Duration::from_secs(10), async move {
        let _permit = state
            .permits
            .try_acquire()
            .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
        let mut db = MySqlConnection::connect_with(&settings)
            .await
            .map_err(db_error)?;
        delete(&mut db, &batch).await
    })
    .await??;
    Ok(Json(json!({"ok":true,"deleted":count})))
}

pub(crate) async fn delete(db: &mut MySqlConnection, batch: &Batch) -> Result<(), StatusCode> {
    crate::database_edit::strict_writes(db).await?;
    let mut tx = db.begin().await.map_err(db_error)?;
    sqlx::query(&format!(
        "SELECT * FROM {} LIMIT 0",
        quote_identifier(&batch.table)
    ))
    .execute(&mut *tx)
    .await
    .map_err(db_error)?;
    let (columns, primary) = table_layout(&mut tx, &batch.table).await?;
    let engine: Option<String> = sqlx::query_scalar("SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? AND TABLE_TYPE='BASE TABLE'")
        .bind(&batch.table).fetch_one(&mut *tx).await.map_err(db_error)?;
    if primary.is_empty() || !engine.is_some_and(|value| value.eq_ignore_ascii_case("innodb")) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    for row in &batch.rows {
        let change = Change {
            action: "delete".into(),
            table: batch.table.clone(),
            values: row.clone(),
        };
        if !valid(&change)
            || row.len() != columns.len()
            || row.keys().any(|key| !columns.contains(key))
            || primary
                .iter()
                .any(|key| row.get(key).is_none_or(Option::is_none))
            || row
                .values()
                .flatten()
                .any(|value| value.chars().count() >= 1024)
        {
            return Err(StatusCode::BAD_REQUEST);
        }
        if run_change(&mut tx, &change).await? != 1 {
            return Err(StatusCode::CONFLICT);
        }
    }
    tx.commit().await.map_err(db_error)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn batch_conflict_rolls_back_all_deletions() {
        let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
            return;
        };
        tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
            let settings = sqlx::mysql::MySqlConnectOptions::new().socket(socket).username("root").database("test");
            let mut db = MySqlConnection::connect_with(&settings).await.unwrap();
            sqlx::raw_sql("CREATE TABLE batch_test (id INT PRIMARY KEY, value TEXT) ENGINE=InnoDB; INSERT INTO batch_test VALUES (1,'a'),(2,'b')").execute(&mut db).await.unwrap();
            let row = |id: &str, value: &str| BTreeMap::from([("id".into(), Some(id.into())), ("value".into(), Some(value.into()))]);
            let mut batch = Batch { table: "batch_test".into(), rows: vec![row("1", "a"), row("2", "wrong")] };
            assert_eq!(delete(&mut db, &batch).await, Err(StatusCode::CONFLICT));
            let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM batch_test").fetch_one(&mut db).await.unwrap();
            assert_eq!(count, 2);
            batch.rows[1] = row("2", "b");
            assert!(delete(&mut db, &batch).await.is_ok());
            let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM batch_test").fetch_one(&mut db).await.unwrap();
            assert_eq!(count, 0);
            sqlx::query("DROP TABLE batch_test").execute(&mut db).await.unwrap();
        });
    }
}
