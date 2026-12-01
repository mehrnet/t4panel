#!/usr/bin/env python3
"""Rehearse offline backup recovery with disposable Git and MariaDB fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

import t4panel_backup_build as build
import t4panel_backup_restore as restore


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
CREATE TRIGGER source_db.item_insert AFTER INSERT ON source_db.items
  FOR EACH ROW INSERT INTO source_db.audit VALUES (NEW.id);
INSERT INTO source_db.items VALUES (1, 'fixture'), (2, 'private');
INSERT INTO source_db.children VALUES (10, 1);
CREATE VIEW source_db.item_view AS SELECT id, label FROM source_db.items;
CREATE PROCEDURE source_db.item_count(OUT n INT) SELECT COUNT(*) INTO n FROM source_db.items;
"""
    command(client, input=sql.encode())


def run_fixture(root, socket):
    client = ["mariadb", "--no-defaults", f"--socket={socket}", "-uroot"]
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
    dump = command(["mariadb-dump", "--no-defaults", f"--socket={socket}", "-uroot",
                    "--single-transaction", "--routines", "--events", "--triggers", "source_db"])
    sql.write_bytes(dump.stdout)
    archive = root / "backup.tar.gz"
    build.build(BOT, tree, sql, archive)
    target = root / "restored"
    restore.restore(archive, target, BOT)
    restored_tree = target / "tree"
    assert command(["git", "-C", str(restored_tree), "rev-parse", "HEAD"]).stdout == original_head
    command(["git", "-C", str(restored_tree), "fsck", "--full"])
    assert (restored_tree / "config.php").read_text() == "uncommitted private configuration\n"
    assert (restored_tree / "secret.txt").read_text() == "untracked private file\n"
    command(client + ["-e", "DROP DATABASE source_db; CREATE DATABASE source_db CHARACTER SET utf8mb4"])
    command(client + ["source_db"], input=(target / "database.sql").read_bytes())
    query = "SELECT COUNT(*) FROM items; SELECT COUNT(*) FROM audit; SELECT COUNT(*) FROM item_view;"
    result = command(client + ["--batch", "--skip-column-names", "source_db", "-e", query]).stdout
    assert result.splitlines() == [b"2", b"2", b"2"]
    command(client + ["source_db", "-e", "INSERT INTO items VALUES (3, 'after restore')"])
    result = command(client + ["--batch", "--skip-column-names", "source_db", "-e",
                               "SELECT COUNT(*) FROM audit"]).stdout
    assert result.strip() == b"3"
    result = command(client + ["--batch", "--skip-column-names", "source_db", "-e",
                               "CALL item_count(@n); SELECT @n; SELECT COUNT(*) FROM children"]).stdout
    assert result.splitlines() == [b"3", b"1"]
    rejected = subprocess.run(client + ["source_db", "-e",
                              "INSERT INTO children VALUES (11, 999)"], capture_output=True)
    assert rejected.returncode != 0, "restored foreign key was not enforced"


def main():
    with tempfile.TemporaryDirectory(prefix="t4panel-backup-mysql-") as temporary:
        root = Path(temporary)
        data, socket = root / "data", root / "mysql.sock"
        command(["mariadb-install-db", "--no-defaults", f"--datadir={data}",
                 "--auth-root-authentication-method=normal", "--skip-test-db"])
        server = subprocess.Popen(["mariadbd", "--no-defaults", f"--datadir={data}",
                                   f"--socket={socket}", f"--pid-file={root / 'pid'}",
                                   "--skip-networking", f"--log-error={root / 'error.log'}"])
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
            run_fixture(root, socket)
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    print("offline Git, private files and MariaDB backup recovery passed")


if __name__ == "__main__":
    main()
