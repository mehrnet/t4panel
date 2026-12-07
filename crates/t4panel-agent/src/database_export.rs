use crate::database::{Access, db_error, quote_identifier, table_layout};
use axum::{
    body::Body,
    extract::{Path, Query, State},
    http::{HeaderMap, StatusCode, header},
    response::Response,
};
use futures_util::TryStreamExt;
use serde::Deserialize;
use sqlx::{Connection, MySqlConnection, Row};
use std::{sync::Arc, time::Duration};

const LIMIT: usize = 16 * 1024 * 1024;
pub(crate) fn identifier(value: &str) -> bool {
    (1..=64).contains(&value.len())
        && value
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'_')
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Params {
    table: String,
}

pub(crate) async fn download(
    State(state): State<Arc<Access>>,
    Path(bot): Path<String>,
    Query(params): Query<Params>,
    headers: HeaderMap,
) -> Result<Response, StatusCode> {
    if !crate::service::authorized(&headers, &state.zone, &state.key, &bot, "database") {
        return Err(StatusCode::UNAUTHORIZED);
    }
    let registry = state.registry.snapshot()?;
    let settings = registry
        .connections
        .get(&bot)
        .ok_or(StatusCode::NOT_FOUND)?;
    let _permit = state
        .permits
        .try_acquire()
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?;
    let content = tokio::time::timeout(Duration::from_secs(30), async {
        let mut db = MySqlConnection::connect_with(settings)
            .await
            .map_err(db_error)?;
        export(&mut db, &params.table).await
    })
    .await
    .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)??;
    Response::builder()
        .header(header::CONTENT_TYPE, "application/sql; charset=utf-8")
        .header(
            header::CONTENT_DISPOSITION,
            "attachment; filename=table-export.sql",
        )
        .header(header::CACHE_CONTROL, "no-store")
        .header("X-Content-Type-Options", "nosniff")
        .body(Body::from(content))
        .map_err(|_| StatusCode::SERVICE_UNAVAILABLE)
}

pub(crate) async fn export(db: &mut MySqlConnection, table: &str) -> Result<String, StatusCode> {
    if table.is_empty() || table.len() > 256 || table.contains('\0') {
        return Err(StatusCode::BAD_REQUEST);
    }
    sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        .execute(&mut *db)
        .await
        .map_err(db_error)?;
    sqlx::query("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        .execute(&mut *db)
        .await
        .map_err(db_error)?;
    let result = snapshot(db, table).await;
    sqlx::query("ROLLBACK")
        .execute(db)
        .await
        .map_err(db_error)?;
    result
}

pub(crate) async fn validate_table(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<Vec<String>, StatusCode> {
    let (columns, _) = table_layout(db, table).await?;
    let engine: Option<String> = sqlx::query_scalar("SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? AND TABLE_TYPE='BASE TABLE'")
        .bind(table).fetch_one(&mut *db).await.map_err(db_error)?;
    if !engine.is_some_and(|s| s.eq_ignore_ascii_case("innodb")) {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    let unsupported: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND BINARY TABLE_NAME=? AND (EXTRA LIKE '%GENERATED%' OR DATA_TYPE NOT IN ('tinyint','smallint','mediumint','int','bigint','decimal','char','varchar','tinytext','text','mediumtext','longtext','binary','varbinary','tinyblob','blob','mediumblob','longblob','date','datetime','time'))")
        .bind(table).fetch_one(&mut *db).await.map_err(db_error)?;
    if unsupported != 0 {
        return Err(StatusCode::UNPROCESSABLE_ENTITY);
    }
    Ok(columns)
}

async fn snapshot(db: &mut MySqlConnection, table: &str) -> Result<String, StatusCode> {
    // Keep a metadata lock until the snapshot has finished, preventing concurrent DDL.
    sqlx::query(&format!(
        "SELECT * FROM {} LIMIT 0",
        quote_identifier(table)
    ))
    .execute(&mut *db)
    .await
    .map_err(db_error)?;
    let columns = validate_table(db, table).await?;
    let name = quote_identifier(table);
    let create: (String, String) = sqlx::query_as(&format!("SHOW CREATE TABLE {name}"))
        .fetch_one(&mut *db)
        .await
        .map_err(db_error)?;
    let mut out = format!(
        "-- t4panel: single InnoDB table; triggers and other database objects are excluded\nSET NAMES utf8mb4;\n{};\n",
        create.1
    );
    let fingerprint = crate::database_schema_fingerprint::fingerprint(db, table).await?;
    out.push_str(&crate::database_schema_fingerprint::marker(&fingerprint));
    append_rows(db, &columns, &name, &mut out).await
}

async fn append_rows(
    db: &mut MySqlConnection,
    columns: &[String],
    name: &str,
    out: &mut String,
) -> Result<String, StatusCode> {
    let projection = columns
        .iter()
        .map(|c| format!("HEX(CAST({} AS BINARY))", quote_identifier(c)))
        .collect::<Vec<_>>()
        .join(",");
    let names = columns
        .iter()
        .map(|c| quote_identifier(c))
        .collect::<Vec<_>>()
        .join(",");
    let query = format!("SELECT {projection} FROM {name}");
    let mut rows = sqlx::query(&query).fetch(db);
    let mut row_count = 0;
    while let Some(row) = rows.try_next().await.map_err(db_error)? {
        row_count += 1;
        if row_count > crate::database_integrity::MAX_ROWS {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        let values = (0..columns.len())
            .map(|i| {
                row.try_get::<Option<String>, _>(i)
                    .map(|v| v.map_or_else(|| "NULL".to_owned(), |hex| format!("UNHEX('{hex}')")))
            })
            .collect::<Result<Vec<_>, _>>()
            .map_err(db_error)?;
        let line = format!(
            "INSERT INTO {name} ({names}) VALUES ({});\n",
            values.join(",")
        );
        if out.len().saturating_add(line.len()).saturating_add(128) > LIMIT {
            return Err(StatusCode::PAYLOAD_TOO_LARGE);
        }
        out.push_str(&line);
    }
    Ok(crate::database_integrity::seal(out, row_count))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn table_export_round_trip() {
        let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
            return;
        };
        tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
            let opts = sqlx::mysql::MySqlConnectOptions::new().socket(socket).username("root").database("test");
            let mut db = MySqlConnection::connect_with(&opts).await.unwrap();
            sqlx::raw_sql("CREATE TABLE `export-test` (id INT PRIMARY KEY, name VARCHAR(100), bin VARBINARY(10), emptycol TEXT NULL) ENGINE=InnoDB; INSERT INTO `export-test` VALUES (1,'hello',UNHEX('00FF'),NULL),(2,'سلام',UNHEX('1234'),'')").execute(&mut db).await.unwrap();
            let dump = export(&mut db, "export-test").await.unwrap();
            sqlx::query("RENAME TABLE `export-test` TO original_export").execute(&mut db).await.unwrap();
            sqlx::raw_sql(&dump).execute(&mut db).await.unwrap();
            let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM `export-test` a JOIN original_export b ON a.id=b.id WHERE BINARY a.name=BINARY b.name AND a.bin=b.bin AND a.emptycol <=> b.emptycol").fetch_one(&mut db).await.unwrap();
            assert_eq!(count, 2);
            sqlx::raw_sql("DROP TABLE `export-test`; DROP TABLE original_export").execute(&mut db).await.unwrap();
            sqlx::query("CREATE TABLE non_transactional (id INT) ENGINE=MyISAM").execute(&mut db).await.unwrap();
            assert_eq!(export(&mut db, "non_transactional").await, Err(StatusCode::UNPROCESSABLE_ENTITY));
            sqlx::query("DROP TABLE non_transactional").execute(&mut db).await.unwrap();
            sqlx::query("CREATE TABLE unsafe_type (id FLOAT) ENGINE=InnoDB").execute(&mut db).await.unwrap();
            assert_eq!(export(&mut db, "unsafe_type").await, Err(StatusCode::UNPROCESSABLE_ENTITY));
            sqlx::query("DROP TABLE unsafe_type").execute(&mut db).await.unwrap();
        });
    }
}
