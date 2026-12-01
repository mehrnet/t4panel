use super::*;

#[test]
fn database_bindings_accept_other_valid_numeric_bot_ids() {
    let raw = r#"{"7654321098":["/run/mysql.sock","tenant_db","tenant_user","secret"]}"#;
    let connections = load_connections(raw).unwrap();
    assert!(connections.contains_key("7654321098"));
    assert!(load_connections(r#"{"07654321098":["/run/mysql.sock","db","u","p"]}"#).is_err());
}

#[test]
fn database_bindings_reject_reused_schema_or_database_account() {
    let separate = r#"{"8863203143":["/run/mysql.sock","one","user_one","x"],"8973044179":["/run/mysql.sock","two","user_two","y"]}"#;
    assert_eq!(load_connections(separate).unwrap().len(), 2);
    let same_schema = r#"{"8863203143":["/run/mysql.sock","one","user_one","x"],"8973044179":["/run/mysql.sock","one","user_two","y"]}"#;
    assert!(load_connections(same_schema).is_err());
    let same_user = r#"{"8863203143":["/run/mysql.sock","one","shared","x"],"8973044179":["/run/mysql.sock","two","shared","y"]}"#;
    assert!(load_connections(same_user).is_err());
    let distinct_servers = r#"{"8863203143":["/run/a.sock","one","shared","x"],"8973044179":["/run/b.sock","one","shared","y"]}"#;
    assert_eq!(load_connections(distinct_servers).unwrap().len(), 2);
}

#[test]
fn database_bindings_reject_existing_socket_symlink_aliases() {
    let root = std::env::temp_dir().join(format!("t4panel-db-socket-alias-{}", std::process::id()));
    std::fs::create_dir(&root).unwrap();
    let socket = root.join("socket");
    let alias = root.join("alias");
    std::fs::write(&socket, "").unwrap();
    std::os::unix::fs::symlink(&socket, &alias).unwrap();
    let raw = serde_json::json!({
        "8863203143": [socket, "one", "shared", "x"],
        "8973044179": [alias, "two", "shared", "y"]
    });
    assert!(load_connections(&raw.to_string()).is_err());
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn parser_accepts_only_expected_table_columns_and_hex_values() {
    let columns = vec!["id".into(), "value".into()];
    let good = crate::database_integrity::seal(
        &format!(
            "{HEADER}CREATE TABLE ignored;\nINSERT INTO `x` (`id`,`value`) VALUES (UNHEX('31'),NULL);\n"
        ),
        1,
    );
    assert_eq!(parse(&good, "x", &columns).unwrap().len(), 1);
    assert!(parse(&good, "other", &columns).is_err());
    assert!(parse(&good.replace("rows=1", "rows=0"), "x", &columns).is_err());
    assert!(parse(good.trim_end(), "x", &columns).is_err());
    assert!(
        parse(
            &crate::database_integrity::seal(&format!("{HEADER}CREATE TABLE ignored;\nINSERT INTO `x` (`id`,`value`) VALUES (1); DROP TABLE `x`; SELECT (1,NULL);\n"), 1),
            "x",
            &columns
        )
        .is_err()
    );
    assert!(parse(&crate::database_integrity::seal(&format!("{HEADER}CREATE TABLE ignored;\nINSERT INTO `x` (`id`,`value`) VALUES (UNHEX('3Z'),NULL);\n"), 1), "x", &columns).is_err());
    assert!(
        parse(
            "INSERT INTO `x` (`id`,`value`) VALUES (NULL,NULL);",
            "x",
            &columns
        )
        .is_err()
    );
}
#[test]
fn import_rolls_back_conflicting_rows() {
    let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
        return;
    };
    tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
        let opts = sqlx::mysql::MySqlConnectOptions::new().socket(socket).username("root").database("test");
        let mut db = MySqlConnection::connect_with(&opts).await.unwrap();
        sqlx::query("CREATE TABLE import_test (id INT PRIMARY KEY, value TEXT) ENGINE=InnoDB").execute(&mut db).await.unwrap();
        let sql = crate::database_integrity::seal(&format!("{HEADER}CREATE TABLE ignored;\nINSERT INTO `import_test` (`id`,`value`) VALUES (UNHEX('31'),UNHEX('61'));\nINSERT INTO `import_test` (`id`,`value`) VALUES (UNHEX('32'),NULL);\n"), 2);
        let mut request = Import { table: "import_test".into(), sql, apply: false };
        assert_eq!(process(&mut db, &request).await.unwrap()["rows"], 2);
        assert_eq!(process(&mut db, &request).await.unwrap()["existingKeyConflicts"], 0);
        sqlx::query("INSERT INTO import_test VALUES (2, 'existing')").execute(&mut db).await.unwrap();
        assert_eq!(process(&mut db, &request).await.unwrap()["existingKeyConflicts"], 1);
        request.apply = true;
        assert_eq!(process(&mut db, &request).await, Err(StatusCode::CONFLICT));
        let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM import_test").fetch_one(&mut db).await.unwrap();
        assert_eq!(count, 1);
        sqlx::query("DELETE FROM import_test").execute(&mut db).await.unwrap();
        assert_eq!(process(&mut db, &request).await.unwrap()["rows"], 2);
        let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM import_test").fetch_one(&mut db).await.unwrap();
        assert_eq!(count, 2);
        let exported = crate::database_export::export(&mut db, "import_test").await.unwrap();
        sqlx::query("DELETE FROM import_test").execute(&mut db).await.unwrap();
        request.sql = exported;
        request.apply = false;
        assert_eq!(process(&mut db, &request).await.unwrap()["schemaVerified"], true);
        sqlx::query("ALTER TABLE import_test MODIFY value VARCHAR(10)").execute(&mut db).await.unwrap();
        assert_eq!(process(&mut db, &request).await, Err(StatusCode::PRECONDITION_FAILED));
        sqlx::query("ALTER TABLE import_test MODIFY value TEXT").execute(&mut db).await.unwrap();
        request.apply = true;
        assert_eq!(process(&mut db, &request).await.unwrap()["rows"], 2);
        let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM import_test").fetch_one(&mut db).await.unwrap();
        assert_eq!(count, 2);
        sqlx::query("DROP TABLE import_test").execute(&mut db).await.unwrap();
    });
}
