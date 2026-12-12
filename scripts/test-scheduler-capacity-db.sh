#!/bin/sh
# Disposable Debian container with the MariaDB Unix socket authentication plugin.
set -eu
if [ "$1" = start ]; then
  install -d -o mysql -g mysql /run/mysqld
  mariadbd --user=mysql --skip-networking --innodb-buffer-pool-size=64M >/tmp/mariadb.log 2>&1 &
  pid=$!
  for _ in $(seq 1 60); do
    if mariadb-admin ping --silent >/dev/null 2>&1; then exit 0; fi
    kill -0 "$pid" || { cat /tmp/mariadb.log >&2; exit 1; }
    sleep 1
  done
  exit 1
fi
case "$2" in ''|*[!0-9]*) exit 1 ;; esac
tenant=t4b$2
case "$1" in
  prepare)
    mariadb <<SQL
CREATE DATABASE $tenant;
CREATE USER '$tenant'@'localhost' IDENTIFIED VIA unix_socket;
GRANT SELECT, UPDATE, INSERT ON $tenant.* TO '$tenant'@'localhost';
USE $tenant;
CREATE TABLE subscriptions (id INT PRIMARY KEY, due INT, INDEX(due,id)) ENGINE=InnoDB;
INSERT INTO subscriptions SELECT seq, 0 FROM seq_1_to_512;
CREATE TABLE processed (id INT PRIMARY KEY) ENGINE=InnoDB;
SQL
    ;;
  verify)
    counts=$(mariadb -NB "$tenant" -e 'SELECT COUNT(*), COUNT(p.id), SUM(s.due), SUM(s.due <> (p.id IS NOT NULL)) FROM subscriptions s LEFT JOIN processed p USING(id)')
    echo "$counts" | awk 'NF==4 && $1==512 && $2>=32 && $2%32==0 && $2==$3 && $4==0 {ok=1} END{exit !ok}'
    ;;
  *) exit 1 ;;
esac
