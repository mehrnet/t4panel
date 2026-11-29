use crate::database::{db_error, quote_identifier, table_layout};
use axum::http::StatusCode;
use sqlx::MySqlConnection;

// Rows are already validated as exact exporter-generated INSERT statements.
pub(crate) async fn conflicts(
    db: &mut MySqlConnection,
    table: &str,
    columns: &[String],
    rows: &[&str],
) -> Result<Option<u64>, StatusCode> {
    let (_, primary) = table_layout(db, table).await?;
    if primary.is_empty() {
        return Ok(None);
    }
    let positions = primary
        .iter()
        .map(|key| {
            columns
                .iter()
                .position(|column| column == key)
                .ok_or(StatusCode::UNPROCESSABLE_ENTITY)
        })
        .collect::<Result<Vec<_>, _>>()?;
    let name = quote_identifier(table);
    let mut matches = 0u64;
    for batch in rows.chunks(50) {
        let mut conditions = Vec::with_capacity(batch.len());
        for row in batch {
            let values = row
                .rsplit_once(" VALUES (")
                .and_then(|(_, v)| v.strip_suffix(");"))
                .ok_or(StatusCode::BAD_REQUEST)?
                .split(',')
                .collect::<Vec<_>>();
            let clauses = primary
                .iter()
                .zip(&positions)
                .map(|(key, index)| format!("{} <=> {}", quote_identifier(key), values[*index]))
                .collect::<Vec<_>>()
                .join(" AND ");
            conditions.push(format!("EXISTS(SELECT 1 FROM {name} WHERE {clauses})"));
        }
        let query = format!("SELECT {}", conditions.join(" + "));
        let count: i64 = sqlx::query_scalar(&query)
            .fetch_one(&mut *db)
            .await
            .map_err(db_error)?;
        matches = matches
            .saturating_add(u64::try_from(count).map_err(|_| StatusCode::SERVICE_UNAVAILABLE)?);
    }
    Ok(Some(matches))
}
