use super::*;
async fn test_large_result(db: &mut MySqlConnection) {
    let too_large = bounded_query("SELECT REPEAT('a', 1048577) AS data").unwrap();
    assert_eq!(
        run(db, &too_large).await,
        Err(StatusCode::PAYLOAD_TOO_LARGE)
    );
    sqlx::query("ROLLBACK").execute(db).await.unwrap();
}
async fn test_update_and_delete(db: &mut MySqlConnection) {
    let result = write_query(db, "UPDATE query_insert_test SET value=5 WHERE id=1")
        .await
        .unwrap();
    assert_eq!(result["affectedRows"], 1);
    let value: i32 = sqlx::query_scalar("SELECT value FROM query_insert_test WHERE id=1")
        .fetch_one(&mut *db)
        .await
        .unwrap();
    assert_eq!(value, 5);
    let result = write_query(db, "DELETE FROM query_insert_test WHERE id=1")
        .await
        .unwrap();
    assert_eq!(result["affectedRows"], 1);
}
#[test]
fn executes_real_select_in_fixture() {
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
            let result = run(
                &mut db,
                &bounded_query("SELECT 123 AS n, 'hello' AS text, NULL AS empty").unwrap(),
            )
            .await
            .unwrap();
            assert_eq!(result["rows"][0], json!(["123", "hello", null]));
            test_large_result(&mut db).await;
            sqlx::query("CREATE TABLE query_insert_test (id INT PRIMARY KEY, value INT NOT NULL)")
                .execute(&mut db)
                .await
                .unwrap();
            let result = write_query(&mut db, "INSERT INTO query_insert_test VALUES (1, 42)")
                .await
                .unwrap();
            assert_eq!(result["affectedRows"], 1);
            assert!(
                write_query(
                    &mut db,
                    "INSERT INTO query_insert_test VALUES (2, 'invalid')"
                )
                .await
                .is_err()
            );
            let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM query_insert_test")
                .fetch_one(&mut db)
                .await
                .unwrap();
            assert_eq!(count, 1);
            test_update_and_delete(&mut db).await;
            sqlx::query("DROP TABLE query_insert_test")
                .execute(&mut db)
                .await
                .unwrap();
        });
}
#[test]
fn accepts_bounded_single_select() {
    assert!(bounded_query("SELECT 1").is_ok());
    assert_eq!(
        single_query("INSERT INTO t VALUES (1);"),
        Ok("INSERT INTO t VALUES (1)")
    );
    assert!(keyword("insert into t values (1)", "INSERT"));
    assert!(!keyword("INSERTION into t", "INSERT"));
    for sql in [
        "DELETE FROM t",
        "SELECT 1; DROP TABLE t",
        "SELECT 1 -- comment",
        "SELECT 1 # comment",
        "SELECT 1 /* comment */",
        "SELECT1",
    ] {
        assert!(bounded_query(sql).is_err(), "{sql}");
    }
}
#[test]
fn writes_require_confirmation_and_bot_write_permission() {
    let mut request = Request {
        sql: "INSERT INTO t VALUES (1)".into(),
        confirm_write: false,
    };
    assert_eq!(query_for(&request, true), Err(StatusCode::FORBIDDEN));
    request.confirm_write = true;
    assert_eq!(query_for(&request, false), Err(StatusCode::FORBIDDEN));
    assert!(query_for(&request, true).unwrap().1);
    for statement in ["UPDATE t SET a=1", "DELETE FROM t"] {
        request.sql = statement.into();
        assert!(query_for(&request, true).unwrap().1);
        assert_eq!(query_for(&request, false), Err(StatusCode::FORBIDDEN));
    }
    request.sql = "INSERT INTO t VALUES (1); DELETE FROM t".into();
    assert_eq!(query_for(&request, true), Err(StatusCode::BAD_REQUEST));
}
