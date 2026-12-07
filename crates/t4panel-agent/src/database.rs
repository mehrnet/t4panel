use crate::database_schema::{count_rows, next_offset};
use axum::{
    Json, Router,
    extract::{DefaultBodyLimit, Path, Query, State},
    http::{HeaderMap, StatusCode},
    routing::get,
};
use serde_json::{Value, json};
use sqlx::mysql::MySqlConnectOptions;
use sqlx::{Connection, MySqlConnection, Row};
use std::{collections::HashMap, sync::Arc, time::Duration};

pub(crate) struct Access {
    pub(crate) zone: String,
    pub(crate) key: [u8; 32],
    pub(crate) connections: HashMap<String, MySqlConnectOptions>,
    pub(crate) permits: Arc<tokio::sync::Semaphore>,
    pub(crate) journal_reads: Arc<tokio::sync::Semaphore>,
    pub(crate) write_journal: Option<crate::database_write_journal::Store>,
}
pub fn routes(
    zone: String,
    key: [u8; 32],
    raw: &str,
) -> Result<Router, Box<dyn std::error::Error>> {
    let connections = crate::database_import::load_connections(raw)?;
    let write_journal = std::env::var_os("T4PANEL_AGENT_WRITE_JOURNAL")
        .map(|path| crate::database_write_journal::Store::new(path.into()))
        .transpose()?;
    Ok(Router::new()
        .route(
            "/v1/database/{bot}",
            get(read).put(crate::database_edit::save),
        )
        .route(
            "/v1/database/{bot}/query",
            axum::routing::post(crate::database_query::execute),
        )
        .route(
            "/v1/database/{bot}/writes",
            get(crate::database_tracked_query::capabilities)
                .post(crate::database_tracked_query::submit),
        )
        .route(
            "/v1/database/{bot}/writes/{operation}",
            get(crate::database_tracked_query::status),
        )
        .route(
            "/v1/database/{bot}/table-import",
            axum::routing::post(crate::database_import::handle)
                .layer(DefaultBodyLimit::max(17 * 1024 * 1024)),
        )
        .route(
            "/v1/database/{bot}/export",
            get(crate::database_export::download),
        )
        .route(
            "/v1/database/{bot}/rows",
            axum::routing::post(crate::database_rows::handle),
        )
        .route(
            "/v1/database/{bot}/rows/batch-delete",
            axum::routing::post(crate::database_rows_batch::handle),
        )
        .layer(DefaultBodyLimit::max(110_000))
        .with_state(Arc::new(Access {
            zone,
            key,
            connections,
            permits: Arc::new(tokio::sync::Semaphore::new(4)),
            journal_reads: Arc::new(tokio::sync::Semaphore::new(8)),
            write_journal,
        })))
}
async fn read(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    Query(query): Query<HashMap<String, String>>,
    headers: HeaderMap,
) -> Result<Json<Value>, StatusCode> {
    if !crate::service::authorized(&headers, &state.zone, &state.key, &bot, "database") {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let settings = state.connections.get(&bot).ok_or(StatusCode::NOT_FOUND)?;
    let page = page_params(&query).ok_or(StatusCode::BAD_REQUEST)?;
    let _permit = state
        .permits
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    tokio::time::timeout(Duration::from_secs(2), async {
        let mut connection = MySqlConnection::connect_with(settings)
            .await
            .map_err(db_error)?;
        if let Some(table) = query.get("table") {
            if query.get("schema").is_some_and(|value| value == "1") {
                crate::database_schema::read(&mut connection, table).await
            } else {
                read_rows(
                    &mut connection,
                    table,
                    page,
                    crate::database_edit::enabled(&bot),
                )
                .await
            }
        } else {
            crate::database_tables::read_tables(
                &mut connection,
                page,
                query.get("q").map_or("", String::as_str),
            )
            .await
        }
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?
    .map(Json)
}
fn page_params(query: &HashMap<String, String>) -> Option<(u32, u32)> {
    let limit = query.get("limit").map_or(Some(25), |s| s.parse().ok())?;
    let offset = query.get("offset").map_or(Some(0), |s| s.parse().ok())?;
    (query
        .keys()
        .all(|key| matches!(key.as_str(), "limit" | "offset" | "table" | "schema" | "q"))
        && (1..=25).contains(&limit)
        && query
            .get("q")
            .is_none_or(|q| q.len() <= 512 && !q.contains('\0'))
        && !(query.contains_key("table") && query.contains_key("q")))
    .then_some((limit, offset))
}
async fn read_rows(
    db: &mut MySqlConnection,
    table: &str,
    (limit, offset): (u32, u32),
    editable: bool,
) -> Result<Value, StatusCode> {
    if table.is_empty() || table.len() > 256 || table.contains('\0') {
        return Err(StatusCode::BAD_REQUEST);
    }
    let (columns, primary) = table_layout(db, table).await?;
    let projection = crate::database_schema::project_columns(&columns);
    let order = if primary.is_empty() {
        columns
            .iter()
            .map(|col| {
                format!(
                    "BINARY LEFT(CONVERT({} USING utf8mb4), 1024)",
                    quote_identifier(col)
                )
            })
            .collect::<Vec<_>>()
    } else {
        primary
            .iter()
            .map(|col| quote_identifier(col))
            .collect::<Vec<_>>()
    }
    .join(",");
    let editing = if editable {
        crate::database_edit::layout(db, table).await?
    } else {
        None
    };
    let table = quote_identifier(table);
    let sql = format!("SELECT {projection} FROM {table} ORDER BY {order} LIMIT ? OFFSET ?");
    let total = count_rows(db, &table).await?;
    let rows = sqlx::query(&sql)
        .bind(limit)
        .bind(offset)
        .fetch_all(db)
        .await
        .map_err(db_error)?;
    let values = row_values(&rows, columns.len())?;
    Ok(
        json!({"columns": columns, "rows": values, "editing": editing, "total": total, "nextOffset": next_offset(total, limit, offset)}),
    )
}
fn row_values(
    rows: &[sqlx::mysql::MySqlRow],
    width: usize,
) -> Result<Vec<Vec<Option<String>>>, StatusCode> {
    rows.iter()
        .map(|row| {
            (0..width)
                .map(|i| row.try_get::<Option<String>, _>(i))
                .collect::<Result<Vec<_>, _>>()
        })
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error)
}
pub(crate) async fn table_layout(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<(Vec<String>, Vec<String>), StatusCode> {
    let exists: i64 = sqlx::query_scalar(
        "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() \
         AND BINARY TABLE_NAME = ? AND TABLE_TYPE = 'BASE TABLE'",
    )
    .bind(table)
    .fetch_one(&mut *db)
    .await
    .map_err(db_error)?;
    if exists != 1 {
        return Err(StatusCode::NOT_FOUND);
    }
    let columns: Vec<String> = sqlx::query_scalar(
        "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() \
         AND BINARY TABLE_NAME = ? ORDER BY ORDINAL_POSITION LIMIT 65",
    )
    .bind(table)
    .fetch_all(&mut *db)
    .await
    .map_err(db_error)?;
    let primary: Vec<String> = sqlx::query_scalar(
        "SELECT COLUMN_NAME FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() \
         AND BINARY TABLE_NAME = ? AND INDEX_NAME = 'PRIMARY' ORDER BY SEQ_IN_INDEX LIMIT 65",
    )
    .bind(table)
    .fetch_all(&mut *db)
    .await
    .map_err(db_error)?;
    if columns.is_empty() || columns.len() > 64 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok((columns, primary))
}
pub(crate) fn quote_identifier(value: &str) -> String {
    format!("`{}`", value.replace('`', "``"))
}
pub(crate) fn db_error(_: sqlx::Error) -> StatusCode {
    StatusCode::SERVICE_UNAVAILABLE
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn table_search_is_bounded_and_cannot_mix_with_row_queries() {
        let query = |entries: &[(&str, &str)]| {
            entries
                .iter()
                .map(|(k, v)| (k.to_string(), v.to_string()))
                .collect()
        };
        assert!(page_params(&query(&[("q", "literal_%")])).is_some());
        assert!(page_params(&query(&[("q", "bad\0name")])).is_none());
        assert!(page_params(&query(&[("q", &"x".repeat(513))])).is_none());
        assert!(page_params(&query(&[("q", "x"), ("table", "x")])).is_none());
    }
}
