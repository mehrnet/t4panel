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

async fn test_schema_changes(root: &mut MySqlConnection, socket: &str) {
    sqlx::query("CREATE DATABASE t4_schema_peer")
        .execute(&mut *root)
        .await
        .unwrap();
    sqlx::query("CREATE USER 't4_schema_owner'@'localhost' IDENTIFIED BY 'fixture-password'")
        .execute(&mut *root)
        .await
        .unwrap();
    sqlx::query("GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, INDEX ON test.* TO 't4_schema_owner'@'localhost'")
        .execute(&mut *root).await.unwrap();
    let options = sqlx::mysql::MySqlConnectOptions::new()
        .socket(socket)
        .username("t4_schema_owner")
        .password("fixture-password")
        .database("test");
    let mut scoped = crate::database_scope::connect(&options).await.unwrap();
    exercise_schema_changes(&mut scoped).await;
    drop(scoped);
    sqlx::query("DROP USER 't4_schema_owner'@'localhost'")
        .execute(&mut *root)
        .await
        .unwrap();
    sqlx::query("DROP DATABASE t4_schema_peer")
        .execute(&mut *root)
        .await
        .unwrap();
}

async fn exercise_schema_changes(scoped: &mut MySqlConnection) {
    for sql in [
        "CREATE TABLE t4_schema_item (id INT PRIMARY KEY, label VARCHAR(32))",
        "CREATE INDEX t4_schema_index ON t4_schema_item (label)",
        "ALTER TABLE t4_schema_item ADD COLUMN extra INT",
        "INSERT INTO t4_schema_item (id,label) VALUES (1,'fixture')",
        "TRUNCATE TABLE t4_schema_item",
        "RENAME TABLE t4_schema_item TO t4_schema_renamed",
        "DROP INDEX t4_schema_index ON t4_schema_renamed",
    ] {
        assert!(write_query(scoped, sql).await.is_ok(), "{sql}");
    }
    let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM t4_schema_renamed")
        .fetch_one(&mut *scoped)
        .await
        .unwrap();
    assert_eq!(count, 0);
    assert_eq!(
        write_query(scoped, "CREATE TABLE t4_schema_peer.other (id INT)").await,
        Err(StatusCode::UNPROCESSABLE_ENTITY)
    );
    assert_eq!(
        write_query(
            scoped,
            "RENAME TABLE t4_schema_renamed TO t4_schema_peer.other"
        )
        .await,
        Err(StatusCode::UNPROCESSABLE_ENTITY)
    );
    assert!(
        write_query(scoped, "DROP TABLE t4_schema_renamed")
            .await
            .is_ok()
    );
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
                .socket(&socket)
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
            test_schema_changes(&mut db, &socket).await;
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

#[test]
fn table_and_index_schema_changes_require_confirmation_and_one_statement() {
    for statement in [
        "CREATE TABLE item (id INT)",
        "create unique index idx on item (id)",
        "ALTER TABLE item ADD label TEXT",
        "DROP INDEX idx ON item",
        "DROP TABLE IF EXISTS item",
        "TRUNCATE TABLE item",
        "RENAME TABLE item TO renamed",
    ] {
        let mut request = Request {
            sql: statement.into(),
            confirm_write: false,
        };
        assert_eq!(
            query_for(&request, true),
            Err(StatusCode::FORBIDDEN),
            "{statement}"
        );
        request.confirm_write = true;
        assert_eq!(
            query_for(&request, false),
            Err(StatusCode::FORBIDDEN),
            "{statement}"
        );
        assert!(query_for(&request, true).unwrap().1, "{statement}");
    }
    for statement in [
        "DROP DATABASE test",
        "CREATE USER fixture",
        "ALTER USER fixture",
        "CREATE TRIGGER t BEFORE INSERT ON item FOR EACH ROW SET @x=1",
        "CREATE TABLE item (id INT); DROP TABLE other",
        "CREATE TABLE item (id INT) -- comment",
    ] {
        let request = Request {
            sql: statement.into(),
            confirm_write: true,
        };
        assert_eq!(
            query_for(&request, true),
            Err(StatusCode::BAD_REQUEST),
            "{statement}"
        );
    }
}
