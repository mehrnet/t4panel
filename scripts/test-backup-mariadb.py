#!/usr/bin/env python3
"""Rehearse offline backup recovery with disposable Git and MariaDB fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
from unittest.mock import patch

import t4panel_backup_auth as auth
import t4panel_backup_build as build
import t4panel_backup_bundle as bundle
import t4panel_backup_restore as restore
import t4panel_backup_sql as backup_sql


BOT = "8863203143"


def command(args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **kwargs)


def create_database(client):
    sql = """
CREATE DATABASE source_db CHARACTER SET utf8mb4;
CREATE TABLE source_db.items (id INT PRIMARY KEY, label VARCHAR(100), INDEX label_idx(label));
CREATE TABLE source_db.audit (id INT);
CREATE TABLE source_db.children (id INT PRIMARY KEY, parent_id INT,
  CONSTRAINT child_parent FOREIGN KEY (parent_id) REFERENCES source_db.items(id));
CREATE TABLE source_db.binary_data (id INT PRIMARY KEY, payload BLOB);
CREATE SEQUENCE source_db.fixture_sequence START WITH 10 NOCACHE;
CREATE TRIGGER source_db.item_insert AFTER INSERT ON source_db.items
  FOR EACH ROW INSERT INTO source_db.audit VALUES (NEW.id);
INSERT INTO source_db.items VALUES (1, 'fixture'), (2, 'private');
INSERT INTO source_db.children VALUES (10, 1);
INSERT INTO source_db.binary_data VALUES (1, X'00FF7F');
CREATE VIEW source_db.item_view AS SELECT id, label FROM source_db.items;
CREATE PROCEDURE source_db.item_count(OUT n INT) SELECT COUNT(*) INTO n FROM source_db.items;
CREATE FUNCTION source_db.fixture_function() RETURNS INT DETERMINISTIC RETURN 7;
CREATE EVENT source_db.fixture_event ON SCHEDULE EVERY 1 DAY STARTS CURRENT_TIMESTAMP + INTERVAL 1 DAY
  DO INSERT INTO source_db.audit VALUES (-1);
"""
    command(client, input=sql.encode())


def run_fixture(root, socket, target_socket):
    client = ["mariadb", "--no-defaults", f"--socket={socket}", "-uroot"]
    target_client = ["mariadb", "--no-defaults", f"--socket={target_socket}", "-uroot"]
    create_database(client)
    tree = root / "tree"
    tree.mkdir()
    command(["git", "init", "-q", str(tree)])
    (tree / "config.php").write_text("private configuration\n")
    command(["git", "-C", str(tree), "add", "config.php"])
    command(["git", "-C", str(tree), "-c", "user.name=Fixture", "-c",
             "user.email=fixture@example.invalid", "commit", "-qm", "initial"])
    (tree / "config.php").write_text("uncommitted private configuration\n")
    (tree / "secret.txt").write_text("untracked private file\n")
    original_head = command(["git", "-C", str(tree), "rev-parse", "HEAD"]).stdout
    sql = root / "snapshot.sql"
    credentials = root / "database.cnf"
    credentials.write_text(f"[client]\nuser=root\nsocket={socket}\n")
    credentials.chmod(0o600)
    check_dump_rejections(root, credentials)
    backup_sql.dump("source_db", credentials, sql)
    assert sql.stat().st_mode & 0o777 == 0o600
    try:
        backup_sql.dump("source_db", credentials, root / "too-small.sql", max_bytes=128)
    except (RuntimeError, ValueError):
        pass
    else:
        raise AssertionError("oversized SQL snapshot was accepted")
    assert not (root / "too-small.sql").exists()
    archive = root / "backup.tar.gz"
    build.build(BOT, tree, sql, archive)
    target = root / "restored"
    restore.restore(archive, target, BOT)
    restored_tree = target / "tree"
    assert command(["git", "-C", str(restored_tree), "rev-parse", "HEAD"]).stdout == original_head
    command(["git", "-C", str(restored_tree), "fsck", "--full"])
    assert (restored_tree / "config.php").read_text() == "uncommitted private configuration\n"
    assert (restored_tree / "secret.txt").read_text() == "untracked private file\n"
    command(target_client + ["-e", "CREATE DATABASE source_db CHARACTER SET utf8mb4"])
    command(target_client + ["source_db"], input=(target / "database.sql").read_bytes())
    query = "SELECT COUNT(*) FROM items; SELECT COUNT(*) FROM audit; SELECT COUNT(*) FROM item_view;"
    result = command(target_client + ["--batch", "--skip-column-names", "source_db", "-e", query]).stdout
    assert result.splitlines() == [b"2", b"2", b"2"]
    command(target_client + ["source_db", "-e", "INSERT INTO items VALUES (3, 'after restore')"])
    result = command(target_client + ["--batch", "--skip-column-names", "source_db", "-e",
                               "SELECT COUNT(*) FROM audit"]).stdout
    assert result.strip() == b"3"
    result = command(target_client + ["--batch", "--skip-column-names", "source_db", "-e",
                               "CALL item_count(@n); SELECT @n; SELECT COUNT(*) FROM children"]).stdout
    assert result.splitlines() == [b"3", b"1"]
    rejected = subprocess.run(target_client + ["source_db", "-e",
                              "INSERT INTO children VALUES (11, 999)"], capture_output=True)
    assert rejected.returncode != 0, "restored foreign key was not enforced"
    result = command(target_client + ["--batch", "--skip-column-names", "source_db", "-e",
                     "SELECT HEX(payload) FROM binary_data; "
                     "SELECT COUNT(*) FROM information_schema.EVENTS "
                     "WHERE EVENT_SCHEMA='source_db' AND EVENT_NAME='fixture_event'"]).stdout
    assert result.splitlines() == [b"00FF7F", b"1"]
    source_count = command(client + ["--batch", "--skip-column-names", "source_db", "-e",
                                     "SELECT COUNT(*) FROM items"]).stdout
    assert source_count.strip() == b"2", "restore changed the source database"
    verify_bundle(root, tree, credentials, target_client)


def verify_bundle(root, tree, credentials, target_client):
    key_path = root / "backup.key"
    key_path.write_bytes(b"fixture-key-" * 4)
    key_path.chmod(0o600)
    with patch.object(auth, "MAX_ARCHIVE", 1):
        try:
            bundle.create(BOT, tree, "source_db", credentials, key_path, root / "oversized-bundle")
        except ValueError as error:
            assert "exceeds size limit" in str(error)
        else:
            raise AssertionError("oversized authenticated bundle was published")
    assert not (root / "oversized-bundle").exists()
    archive = root / "authenticated-backup"
    bundle.create(BOT, tree, "source_db", credentials, key_path, archive)
    assert archive.stat().st_mode & 0o777 == 0o700
    assert sorted(path.name for path in archive.iterdir()) == ["backup.tar.gz", "receipt.json"]
    restored = root / "bundle-restored"
    manifest = bundle.restore_bundle(BOT, archive, key_path, restored)
    assert manifest["database"] == "source_db"
    assert (restored / "tree/secret.txt").read_text() == "untracked private file\n"
    command(target_client + ["-e", "DROP DATABASE source_db; CREATE DATABASE source_db"])
    command(target_client + ["source_db"], input=(restored / "database.sql").read_bytes())
    result = command(target_client + ["--batch", "--skip-column-names", "source_db", "-e",
                                     "SELECT COUNT(*) FROM items"]).stdout
    assert result.strip() == b"2"
    with (archive / "backup.tar.gz").open("ab") as output:
        output.write(b"tampered")
    try:
        bundle.restore_bundle(BOT, archive, key_path, root / "tampered-output")
    except ValueError:
        pass
    else:
        raise AssertionError("tampered authenticated bundle was accepted")
    assert not (root / "tampered-output").exists()


def check_dump_rejections(root, credentials):
    link = root / "credentials-link"
    link.symlink_to(credentials)
    for candidate in (link,):
        try:
            backup_sql.dump("source_db", candidate, root / "unsafe.sql")
        except (ValueError, OSError):
            pass
        else:
            raise AssertionError("unsafe credentials file was accepted")
    credentials.chmod(0o644)
    try:
        backup_sql.dump("source_db", credentials, root / "unsafe.sql")
    except ValueError:
        pass
    else:
        raise AssertionError("world-readable credentials file was accepted")
    finally:
        credentials.chmod(0o600)
    try:
        backup_sql.dump("missing_fixture_db", credentials, root / "missing.sql")
    except RuntimeError:
        pass
    else:
        raise AssertionError("missing database dump was accepted")
    assert not (root / "unsafe.sql").exists() and not (root / "missing.sql").exists()


def start_server(root, name):
    data, socket = root / f"{name}-data", root / f"{name}.sock"
    command(["mariadb-install-db", "--no-defaults", f"--datadir={data}",
             "--auth-root-authentication-method=normal", "--skip-test-db"])
    arguments = ["mariadbd", "--no-defaults"]
    if os.geteuid() == 0:
        arguments.append("--user=root")
    server = subprocess.Popen([*arguments, f"--datadir={data}", f"--socket={socket}",
                               f"--pid-file={root / (name + '.pid')}", "--skip-networking",
                               f"--log-error={root / (name + '.log')}"])
    try:
        for _ in range(150):
            result = subprocess.run(["mariadb", "--no-defaults", f"--socket={socket}",
                                     "-uroot", "-e", "SELECT 1"], capture_output=True)
            if result.returncode == 0:
                break
            if server.poll() is not None:
                raise RuntimeError("disposable MariaDB exited")
            time.sleep(0.1)
        else:
            raise RuntimeError("disposable MariaDB did not start")
        return server, socket
    except BaseException:
        stop_server(server)
        raise


def stop_server(server):
    if server.poll() is not None:
        return
    server.terminate()
    try:
        server.wait(timeout=15)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def main():
    with tempfile.TemporaryDirectory(prefix="t4panel-backup-mysql-") as temporary:
        root = Path(temporary)
        source, socket = start_server(root, "source")
        try:
            target, target_socket = start_server(root, "target")
            try:
                run_fixture(root, socket, target_socket)
            finally:
                stop_server(target)
        finally:
            stop_server(source)
    print("offline Git, private files and MariaDB backup recovery passed")


if __name__ == "__main__":
    main()
