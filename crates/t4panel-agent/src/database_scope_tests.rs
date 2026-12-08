use super::{account, classify};

#[test]
fn allows_only_exact_scoped_grants() {
    let database = "tenant_db";
    for (grant, expected) in [
        ("GRANT USAGE ON *.* TO `user`@`localhost`", Some(false)),
        (
            "GRANT ALL PRIVILEGES ON `tenant\\_db`.* TO `user`@`localhost`",
            Some(true),
        ),
        (
            "GRANT SELECT ON `tenant_db`.`table` TO `user`@`localhost`",
            Some(true),
        ),
        (
            "GRANT SELECT ON `tenant_db`.`back``tick` TO `user`@`localhost`",
            Some(true),
        ),
        ("GRANT SELECT ON `tenant_db`.* TO `user`@`localhost`", None),
        ("GRANT SELECT ON `tenant%db`.* TO `user`@`localhost`", None),
        (
            "GRANT SELECT ON `other`.`table` TO `user`@`localhost`",
            None,
        ),
        ("GRANT SELECT ON *.* TO `user`@`localhost`", None),
        ("GRANT SELECT ON `tenant\\_db`.* TO PUBLIC", None),
        ("GRANT SELECT ON `tenant\\_db`.* TO `PUBLIC`", None),
        ("GRANT SELECT ON `tenant\\_db`.* TO 'PUBLIC'", None),
        (
            "GRANT SELECT ON `tenant\\_db`.* TO `user`@`localhost` WITH GRANT OPTION",
            None,
        ),
        ("GRANT `administrator` TO `user`@`localhost`", None),
        (
            "GRANT EXECUTE ON FUNCTION `tenant_db`.`f` TO `user`@`localhost`",
            None,
        ),
        (
            "GRANT SELECT ON `tenant_db`.`broken`tick` TO `user`@`localhost`",
            None,
        ),
    ] {
        assert_eq!(
            classify(grant, database, "`user`@`localhost`"),
            expected,
            "{grant}"
        );
    }
}

#[test]
fn account_name_is_exact_and_quoted() {
    assert_eq!(
        account("user@localhost").as_deref(),
        Some("`user`@`localhost`")
    );
    assert_eq!(
        account("name@part@host").as_deref(),
        Some("`name@part`@`host`")
    );
    assert_eq!(account("name`x@host").as_deref(), Some("`name``x`@`host`"));
    assert_eq!(account("@localhost"), None);
    assert_eq!(account("unknown"), None);
}
