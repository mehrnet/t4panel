use super::*;
use sqlx::Connection;
use sqlx::mysql::MySqlConnectOptions;

#[test]
fn null_value_is_explicit_and_missing_value_is_rejected() {
    let mut input = json!({"table":"t", "column":"c", "key":"k", "expected":null, "value":null});
    assert!(
        serde_json::from_value::<Edit>(input.clone())
            .unwrap()
            .value
            .is_none()
    );
    input.as_object_mut().unwrap().remove("value");
    assert!(serde_json::from_value::<Edit>(input).is_err());
}

#[test]
fn updates_text_and_integer_keys_against_mariadb() {
    let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
        return;
    };
    tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
        let opts = MySqlConnectOptions::new().socket(socket).username("root").database("test");
        let mut db = MySqlConnection::connect_with(&opts).await.unwrap();
        sqlx::query("CREATE TABLE t4_edit_test (id VARCHAR(50) PRIMARY KEY, value INT, description TEXT)")
            .execute(&mut db).await.unwrap();
        sqlx::query("INSERT INTO t4_edit_test VALUES ('AbC', 1, 'old')").execute(&mut db).await.unwrap();
        let editing = layout(&mut db, "t4_edit_test").await.unwrap().unwrap();
        assert_eq!(editing.key, "id");
        assert!(editing.columns.contains(&"value".into()));
        assert!(editing.nullable.contains(&"description".into()));
        let change = |key: &str, expected: &str, value: &str| Edit {
            table: "t4_edit_test".into(), column: "value".into(), key: key.into(),
            expected: Some(expected.into()), value: Some(value.into()),
        };
        assert!(update(&mut db, change("AbC", "1", "2")).await.is_ok());
        assert!(update(&mut db, change("AbC", "2", "not an integer")).await.is_err());
        let unchanged: i32 = sqlx::query_scalar("SELECT value FROM t4_edit_test WHERE id = 'AbC'")
            .fetch_one(&mut db).await.unwrap();
        assert_eq!(unchanged, 2);
        assert_eq!(update(&mut db, change("abc", "2", "3")).await, Err(StatusCode::CONFLICT));
        assert_eq!(update(&mut db, change("AbC", "1", "3")).await, Err(StatusCode::CONFLICT));
        let clear = Edit { table: "t4_edit_test".into(), column: "description".into(), key: "AbC".into(),
            expected: Some("old".into()), value: None };
        assert!(update(&mut db, clear).await.is_ok());
        let cleared: Option<String> = sqlx::query_scalar("SELECT description FROM t4_edit_test WHERE id = 'AbC'")
            .fetch_one(&mut db).await.unwrap();
        assert_eq!(cleared, None);
        sqlx::query("DROP TABLE t4_edit_test").execute(&mut db).await.unwrap();
    });
}
