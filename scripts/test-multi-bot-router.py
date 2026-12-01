#!/usr/bin/env python3
"""Exercise the generated multi-bot Nginx router using disposable worktrees."""
import importlib.util
import grp
import os
import pwd
import signal
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


REPO = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO / "scripts/render-public-router.py"
SPEC = importlib.util.spec_from_file_location("public_router", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
DOMAIN = "zone.example.test"
BOT_A = "8863203143"
BOT_B = "8973044179"
RUNTIME_USERS = {BOT_A: "t4panel-ci-a", BOT_B: "t4panel-ci-b"}


def ensure_users():
    created = []
    for user in ("t4panel-router", "t4panel-agent", *RUNTIME_USERS.values()):
        try:
            pwd.getpwnam(user)
        except KeyError:
            subprocess.run(["useradd", "--system", "--no-create-home", user], check=True)
            created.append(user)
    return created


def call(port, host, path):
    request = Request(f"http://127.0.0.1:{port}{path}", headers={"Host": host})
    try:
        with urlopen(request, timeout=2) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def fixture_tree(base):
    base.chmod(0o755)
    worktrees, runs, ready = (base / name for name in ("worktrees", "runs", "ready"))
    for path in (worktrees, runs, ready):
        path.mkdir(mode=0o755)
        path.chmod(0o755)
    (runs / "t4panel-router" / "client_body").mkdir(parents=True, mode=0o700)
    (runs / "t4panel-router" / "fastcgi").mkdir(mode=0o700)
    for bot in (BOT_A, BOT_B):
        root = worktrees / bot
        root.mkdir(mode=0o755)
        runtime = runs / f"t4panel-{bot}"
        runtime.mkdir(mode=0o755)
        runtime.chmod(0o755)
        (root / "ok.txt").write_text(f"public-{bot}")
        (root / "index.php").write_text(f'<?php echo "php-{bot}";')
        (root / "secret.txt").write_text(f"secret-{bot}")
    (worktrees / BOT_A / "manual").write_text("blocked")
    (worktrees / BOT_A / "manualx").write_text("neighbor")
    (worktrees / BOT_A / "config.php").write_text("private")
    (worktrees / BOT_A / "peer-link").symlink_to(worktrees / BOT_B / "ok.txt")
    (worktrees / BOT_A / "host-link").symlink_to("/etc/passwd")
    (worktrees / BOT_A / "peer.php").symlink_to(worktrees / BOT_B / "index.php")
    (worktrees / BOT_A / "host.php").symlink_to("/etc/passwd")
    (worktrees / BOT_A / "peer-check.php").write_text(
        f'<?php echo @file_get_contents("{worktrees}/{BOT_B}/secret.txt") === false ? "denied" : "exposed";')
    for bot in (BOT_A, BOT_B):
        root = worktrees / bot
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "add", "--all"], check=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=CI", "-c",
                        "user.email=ci@example.invalid", "commit", "-qm", "fixture"], check=True)
        subprocess.run(["bash", str(REPO / "scripts/provision-worktree-acl.sh"), bot,
                        RUNTIME_USERS[bot], str(worktrees)], check=True)
    router = pwd.getpwnam("t4panel-router")
    for path in (runs / "t4panel-router", runs / "t4panel-router" / "client_body",
                 runs / "t4panel-router" / "fastcgi"):
        os.chown(path, router.pw_uid, router.pw_gid)
    (ready / f"{BOT_A}-public-ready").touch()
    return worktrees, runs, ready


def start_fpm(base, runs):
    candidates = sorted(Path("/usr/sbin").glob("php-fpm[0-9]*"))
    binary = shutil.which("php-fpm") or (str(candidates[-1]) if candidates else None)
    if not binary:
        raise RuntimeError("PHP-FPM is required for router integration")
    config = base / "php-fpm.conf"
    contents = "[global]\ndaemonize = no\nerror_log = stderr\n"
    for bot in (BOT_A, BOT_B):
        account = pwd.getpwnam(RUNTIME_USERS[bot])
        group = grp.getgrgid(account.pw_gid).gr_name
        contents += (f"\n[bot{bot}]\nuser = {RUNTIME_USERS[bot]}\ngroup = {group}\n"
                     f"listen = {runs}/t4panel-{bot}/web.sock\nlisten.mode = 0666\n"
                     "pm = static\npm.max_children = 1\n")
    config.write_text(contents)
    process = subprocess.Popen([binary, "-y", str(config), "-F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               start_new_session=True)
    for _ in range(100):
        if process.poll() is not None:
            raise AssertionError(process.stderr.read().decode(errors="replace"))
        if all((runs / f"t4panel-{bot}" / "web.sock").is_socket() for bot in (BOT_A, BOT_B)):
            return process
        time.sleep(.05)
    process.terminate()
    process.wait(timeout=3)
    raise AssertionError("PHP-FPM fixture did not become ready")


def stop_process(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def nginx_config(base, port, worktrees, runs, ready):
    pid = runs / "t4panel-router" / "nginx.pid"
    config = MODULE.render(
        {"bots": [
            {"botId": BOT_A, "blockedPaths": ["/manual"]},
            {"botId": BOT_B, "blockedPaths": []},
        ]}, DOMAIN, str(worktrees), str(runs), str(ready),
        f"127.0.0.1:{port}", str(pid),
    )
    path = base / "nginx.conf"
    path.write_text(config)
    return path


def assert_rejects_invalid_inventory():
    for inventory in (
        {"bots": [{"botId": BOT_A, "blockedPaths": ["/ok\nreturn 200"]}]},
        {"bots": [{"botId": BOT_A, "blockedPaths": ["/%2fetc"]}]},
        {"bots": [{"botId": BOT_A}, {"botId": BOT_A}]},
        {"bots": [{"botId": BOT_A, "nginx": "return 200"}]},
        {"bots": [{"botId": "8863203143; return 200", "blockedPaths": []}]},
        {"bots": [], "listen": "0.0.0.0:18443"},
    ):
        try:
            MODULE.render(inventory, DOMAIN, "/t4panel", "/run/t4panel", "/etc/t4panel",
                          "127.0.0.1:18443", "/run/t4panel-router/nginx.pid")
        except ValueError:
            continue
        raise AssertionError(f"unsafe inventory accepted: {inventory!r}")


def main():
    if os.geteuid() != 0:
        raise SystemExit("run as root so the fixture uses the configured www-data worker")
    created = ensure_users()
    try:
        run_fixture()
    finally:
        for user in reversed(created):
            subprocess.run(["userdel", user], check=False)


def run_fixture():
    assert_rejects_invalid_inventory()
    with tempfile.TemporaryDirectory(prefix="t4panel-multi-router-") as raw:
        base = Path(raw)
        worktrees, runs, ready = fixture_tree(base)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        prefix = base / "prefix"
        (prefix / "logs").mkdir(parents=True)
        config = nginx_config(base, port, worktrees, runs, ready)
        pid = runs / "t4panel-router" / "nginx.pid"
        access = subprocess.run(["runuser", "-u", "t4panel-router", "--", "touch", str(pid)],
                                capture_output=True, text=True)
        if access.returncode:
            detail = subprocess.run(["namei", "-l", str(pid)], capture_output=True, text=True)
            raise AssertionError(f"router cannot create PID: {access.stderr}\n{detail.stdout}")
        pid.unlink()
        checked = subprocess.run(["runuser", "-u", "t4panel-router", "--", "nginx", "-t",
                                  "-p", f"{prefix}/", "-c", str(config)],
                                 capture_output=True, text=True)
        if checked.returncode:
            raise AssertionError(f"nginx -t failed: {checked.stdout}{checked.stderr}")
        fpm = start_fpm(base, runs)
        process = subprocess.Popen(["runuser", "-u", "t4panel-router", "--", "nginx",
                                    "-p", f"{prefix}/", "-c", str(config),
                                    "-g", "daemon off;"], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, start_new_session=True)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise AssertionError(process.stdout.read().decode(errors="replace"))
                try:
                    status, body = call(port, f"{BOT_A}.{DOMAIN}", "/ok.txt")
                    if status == 200:
                        assert body == f"public-{BOT_A}".encode()
                        break
                except URLError:
                    pass
                time.sleep(0.05)
            else:
                raise AssertionError("generated Nginx router did not become ready")
            expect(port, BOT_A, "/manual", 404)
            expect(port, BOT_A, "/manual/child", 404)
            expect(port, BOT_A, "/config.php", 404)
            expect(port, BOT_A, "/.git/config", 404)
            expect(port, BOT_A, "/.git/HEAD", 404)
            expect(port, BOT_A, "/vendor/autoload.php", 404)
            expect(port, BOT_A, "/manualx", 200, b"neighbor")
            expect(port, BOT_A, "/peer-link", (403, 404))
            expect(port, BOT_A, "/host-link", (403, 404))
            expect(port, BOT_A, "/index.php", 200, f"php-{BOT_A}".encode())
            expect(port, BOT_A, "/peer-check.php", 200, b"denied")
            expect(port, BOT_A, "/peer.php", (403, 404))
            expect(port, BOT_A, "/host.php", (403, 404))
            expect(port, BOT_A, "/ok.txt", 421, host="unknown.zone.example.test")
            expect(port, BOT_B, "/ok.txt", 503)
            (ready / f"{BOT_B}-public-ready").touch()
            expect(port, BOT_B, "/index.php", 200, f"php-{BOT_B}".encode())
            expect(port, BOT_B, "/.git/HEAD", 404)
            expect(port, BOT_A, "/x%2f..%2fconfig.php", (400, 404))
            expect(port, BOT_A, "/x%252f..%252fconfig.php", (400, 404))
        finally:
            stop_process(process)
            stop_process(fpm)
    print("multi-bot host, path, readiness and symlink isolation passed")


def expect(port, bot, path, statuses, body=None, host=None):
    status, content = call(port, host or f"{bot}.{DOMAIN}", path)
    accepted = (statuses,) if isinstance(statuses, int) else statuses
    assert status in accepted, f"{host or bot} {path} returned {status}, expected {accepted}"
    if body is not None:
        assert content == body, f"{path} returned an unexpected body"


if __name__ == "__main__":
    main()
