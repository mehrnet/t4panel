//! Require an InnoDB base table while holding its transaction metadata lock.
use crate::database::{db_error, quote_identifier};
use axum::http::StatusCode;
use sqlx::MySqlConnection;

pub(crate) async fn require_innodb(
    db: &mut MySqlConnection,
    table: &str,
) -> Result<(), StatusCode> {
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
