use super::*;
use sqlx::{Connection, MySqlConnection};

#[test]
fn searches_all_tables_with_exact_filtered_pagination() {
    let Ok(socket) = std::env::var("T4PANEL_TEST_MYSQL_SOCKET") else {
        return;
    };
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async {
            let options = sqlx::mysql::MySqlConnectOptions::new()
                .socket(socket)
                .username("root")
                .database("test");
            let mut db = MySqlConnection::connect_with(&options).await.unwrap();
            for name in ["t4srch_Alpha", "t4srch_beta", "t4srch_%literal", "t4other"] {
                sqlx::query(&format!(
                    "CREATE TABLE {} (id INT) ENGINE=InnoDB",
                    quote_identifier(name)
                ))
                .execute(&mut db)
                .await
                .unwrap();
            }
            let first = read_tables(&mut db, (2, 0), "T4SRCH_").await.unwrap();
            assert_eq!(first["total"], 3);
            assert_eq!(first["tables"].as_array().unwrap().len(), 2);
            assert_eq!(first["nextOffset"], 2);
            let second = read_tables(&mut db, (2, 2), "t4srch_").await.unwrap();
            assert_eq!(second["total"], 3);
            assert_eq!(second["tables"].as_array().unwrap().len(), 1);
            assert!(second["nextOffset"].is_null());
            let literal = read_tables(&mut db, (25, 0), "%").await.unwrap();
            assert_eq!(literal["total"], 1);
            assert_eq!(literal["tables"][0], "t4srch_%literal");
            assert_eq!(
                read_tables(&mut db, (25, 0), "' OR 1=1 --").await.unwrap()["total"],
                0
            );
            for name in ["t4srch_Alpha", "t4srch_beta", "t4srch_%literal", "t4other"] {
                sqlx::query(&format!("DROP TABLE {}", quote_identifier(name)))
                    .execute(&mut db)
                    .await
                    .unwrap();
            }
        });
}
