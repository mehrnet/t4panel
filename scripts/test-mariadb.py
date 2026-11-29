#!/usr/bin/env python3
"""Run the agent's database integration tests against a disposable local server."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def main():
    with tempfile.TemporaryDirectory(prefix="t4panel-mariadb-") as temp:
        data = Path(temp) / "data"
        sock = Path(temp) / "mysql.sock"
        subprocess.run(["mariadb-install-db", "--no-defaults", f"--datadir={data}",
                        "--auth-root-authentication-method=normal", "--skip-test-db"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        server = subprocess.Popen(["mariadbd", "--no-defaults", f"--datadir={data}",
                                   f"--socket={sock}", f"--pid-file={temp}/pid", "--skip-networking",
                                   f"--log-error={temp}/error.log", "--sql-mode="])
        try:
            client = ["mariadb", "--no-defaults", f"--socket={sock}", "-uroot"]
            for _ in range(150):
                if server.poll() is not None:
                    raise RuntimeError("MariaDB exited during startup")
                if sock.exists() and subprocess.run(client + ["-e", "SELECT 1"],
                                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("MariaDB failed to become ready")
            subprocess.run(client + ["-e", "CREATE DATABASE test CHARACTER SET utf8mb4"], check=True)
            env = dict(os.environ, T4PANEL_TEST_MYSQL_SOCKET=str(sock))
            subprocess.run(["cargo", "test", "--locked", "-p", "t4panel-agent", "database_", "--", "--test-threads=1"],
                           check=True, env=env)
        except Exception:
            log = Path(temp) / "error.log"
            if log.exists():
                print(log.read_text(errors="replace"), file=sys.stderr)
            raise
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    main()
