use super::*;
use sqlx::{Connection, MySqlConnection};

#[test]
fn schema_exposes_indexes_and_foreign_key_columns() {
    let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
        return;
    };
    tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
        let options = sqlx::mysql::MySqlConnectOptions::new().socket(socket).username("root").database("test");
        let mut db = MySqlConnection::connect_with(&options).await.unwrap();
        sqlx::raw_sql("CREATE TABLE t4_schema_parent (a INT NOT NULL, b INT NOT NULL, PRIMARY KEY(a,b)) ENGINE=InnoDB; CREATE TABLE t4_schema_child (id INT PRIMARY KEY, a INT, b INT, label VARCHAR(40), UNIQUE KEY t4_combo(a,b), KEY t4_prefix(label(5)), CONSTRAINT t4_fk FOREIGN KEY(a,b) REFERENCES t4_schema_parent(a,b) ON UPDATE CASCADE ON DELETE SET NULL) ENGINE=InnoDB").execute(&mut db).await.unwrap();
        let result = read(&mut db, "t4_schema_child").await.unwrap();
        let indexes = result["indexes"].as_array().unwrap();
        let combo: Vec<_> = indexes.iter().filter(|entry| entry["name"] == "t4_combo").collect();
        assert_eq!(combo.len(), 2);
        assert_eq!(combo[0]["column"], "a");
        assert_eq!(combo[1]["column"], "b");
        assert_eq!(combo[0]["unique"], true);
        assert_eq!(indexes.iter().find(|entry| entry["name"] == "t4_prefix").unwrap()["prefixLength"], 5);
        let keys = result["foreignKeys"].as_array().unwrap();
        assert_eq!(keys.len(), 2);
        assert_eq!(keys[0]["column"], "a");
        assert_eq!(keys[1]["referencedColumn"], "b");
        assert_eq!(keys[0]["referencedTable"], "t4_schema_parent");
        assert_eq!(keys[0]["onUpdate"], "CASCADE");
        assert_eq!(keys[0]["onDelete"], "SET NULL");
        sqlx::raw_sql("CREATE USER 't4_schema_viewer'@'localhost' IDENTIFIED BY 'fixture'; GRANT SELECT ON test.* TO 't4_schema_viewer'@'localhost'").execute(&mut db).await.unwrap();
        let restricted = sqlx::mysql::MySqlConnectOptions::new().socket(std::env::var("T4PANEL_TEST_MYSQL_SOCKET").unwrap()).username("t4_schema_viewer").password("fixture").database("test");
        let mut viewer = MySqlConnection::connect_with(&restricted).await.unwrap();
        let restricted_result = read(&mut viewer, "t4_schema_child").await.unwrap();
        assert_eq!(restricted_result["indexes"], result["indexes"]);
        let restricted_keys = restricted_result["foreignKeys"].as_array().unwrap();
        assert_eq!(restricted_keys.len(), 2);
        assert_eq!(restricted_keys[0]["column"], "a");
        assert_eq!(restricted_keys[1]["referencedColumn"], "b");
        assert!(restricted_keys[0]["onUpdate"].is_null());
        assert!(restricted_keys[0]["onDelete"].is_null());
        drop(viewer);
        sqlx::query("DROP USER 't4_schema_viewer'@'localhost'").execute(&mut db).await.unwrap();
        assert_eq!(read(&mut db, "missing_schema_table").await, Err(StatusCode::NOT_FOUND));
        sqlx::raw_sql("DROP TABLE t4_schema_child; DROP TABLE t4_schema_parent").execute(&mut db).await.unwrap();
    });
}
