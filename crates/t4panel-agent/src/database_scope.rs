//! Conservative grant checks before a panel database connection is used.
use axum::http::StatusCode;
use futures_util::TryStreamExt;
use sqlx::{Connection, MySqlConnection, Row, mysql::MySqlConnectOptions};

const MAX_GRANTS: usize = 512;
const MAX_GRANT_BYTES: usize = 16_384;

pub(crate) async fn connect(options: &MySqlConnectOptions) -> Result<MySqlConnection, StatusCode> {
    let mut db = MySqlConnection::connect_with(options)
        .await
        .map_err(crate::database::db_error)?;
    inspect(&mut db).await?;
    Ok(db)
}

async fn inspect(db: &mut MySqlConnection) -> Result<(), StatusCode> {
    let database: Option<String> = sqlx::query_scalar("SELECT DATABASE()")
        .fetch_one(&mut *db)
        .await
        .map_err(crate::database::db_error)?;
    let database = database
        .filter(|name| crate::database_export::identifier(name))
        .ok_or(StatusCode::SERVICE_UNAVAILABLE)?;
    let role: Option<String> = sqlx::query_scalar("SELECT CURRENT_ROLE()")
        .fetch_one(&mut *db)
        .await
        .map_err(crate::database::db_error)?;
    if role.is_some_and(|role| !role.is_empty() && role != "NONE") {
        return Err(StatusCode::SERVICE_UNAVAILABLE);
    }
    // MariaDB includes inherited PUBLIC grants in SHOW GRANTS without FOR;
    // explicitly naming CURRENT_USER can omit them.
    let mut rows = sqlx::query("SHOW GRANTS").fetch(&mut *db);
    let mut count = 0;
    let mut scoped = false;
    while let Some(row) = rows.try_next().await.map_err(crate::database::db_error)? {
        count += 1;
        let grant: String = row.try_get(0).map_err(crate::database::db_error)?;
        if count > MAX_GRANTS || grant.len() > MAX_GRANT_BYTES {
            return Err(StatusCode::SERVICE_UNAVAILABLE);
        }
        match classify(&grant, &database) {
            Some(true) => scoped = true,
            Some(false) => (),
            None => return Err(StatusCode::SERVICE_UNAVAILABLE),
        }
    }
    if scoped {
        Ok(())
    } else {
        Err(StatusCode::SERVICE_UNAVAILABLE)
    }
}

// SHOW GRANTS is server-generated, but unrecognized forms are always denied.
fn classify(grant: &str, database: &str) -> Option<bool> {
    let rest = grant.strip_prefix("GRANT ")?;
    let (privileges, rest) = rest.split_once(" ON ")?;
    let (scope, recipient) = rest.split_once(" TO ")?;
    if privileges.is_empty()
        || grant.contains(" WITH GRANT OPTION")
        || recipient == "PUBLIC"
        || recipient.starts_with("PUBLIC ")
        || recipient == "`PUBLIC`"
        || recipient.starts_with("`PUBLIC` ")
    {
        return None;
    }
    if scope == "*.*" {
        return (privileges == "USAGE").then_some(false);
    }
    let escaped = database.replace('_', "\\_");
    if scope == format!("`{escaped}`.*") {
        return Some(true);
    }
    let prefix = format!("`{database}`.`");
    let object = scope.strip_prefix(&prefix)?.strip_suffix('`')?;
    valid_quoted_identifier(object).then_some(true)
}

fn valid_quoted_identifier(value: &str) -> bool {
    if value.is_empty() {
        return false;
    }
    let mut chars = value.chars();
    while let Some(ch) = chars.next() {
        if ch == '`' && chars.next() != Some('`') {
            return false;
        }
    }
    true
}

#[cfg(test)]
#[path = "database_scope_tests.rs"]
mod tests;
