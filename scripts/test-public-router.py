#!/usr/bin/env python3
"""Verify the pilot ingress delegates static paths to symlink-safe Nginx."""
from pathlib import Path
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


REPO = Path(__file__).resolve().parents[1]
BOT_HOST = "8863203143.135818.xyz"


def request(port, path):
    req = Request(f"http://127.0.0.1:{port}{path}", headers={"Host": BOT_HOST})
    try:
        with urlopen(req, timeout=2) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def render_config(directory, port):
    config = (REPO / "deploy/pizza-pilot/nginx.conf").read_text()
    replacements = {
        "pid /run/t4panel-pizza-pilot/nginx.pid;": f"pid {directory}/nginx.pid;",
        "127.0.0.1:18443": f"127.0.0.1:{port}",
        "/t4panel/8863203143": f"{directory}/public",
        "/etc/t4panel-pizza-pilot/8863203143-public-ready": f"{directory}/ready",
        "/etc/t4panel-pizza-pilot/mini-app-preview.html": f"{directory}/preview.html",
    }
    for old, new in replacements.items():
        if old not in config:
            raise AssertionError(f"pilot Nginx config lost expected setting: {old}")
        config = config.replace(old, new)
    config = "user www-data;\n" + config
    target = Path(directory) / "nginx.conf"
    target.write_text(config)
    return target


def check_config_contract():
    caddy = (REPO / "deploy/pizza-pilot/Caddyfile").read_text()
    caddy_unit = (REPO / "deploy/pizza-pilot/t4panel-pizza-pilot-caddy.service").read_text()
    nginx = (REPO / "deploy/pizza-pilot/nginx.conf").read_text()
    assert "reverse_proxy 127.0.0.1:18443" in caddy
    for directive in ("root *", "file_server", "php_fastcgi"):
        assert directive not in caddy, f"Caddy must not directly serve tenant paths: {directive}"
    assert "InaccessiblePaths=/t4panel" in caddy_unit
    assert "SupplementalGroups=t4pilot886320" not in caddy_unit
    assert "disable_symlinks on;" in nginx
    assert "listen 127.0.0.1:18443" in nginx


def main():
    check_config_contract()
    if os.geteuid() != 0:
        raise SystemExit("run as root so the fixture uses the configured www-data worker")
    with tempfile.TemporaryDirectory(prefix="t4panel-public-router-") as raw:
        fixture = Path(raw)
        fixture.chmod(0o755)
        public = fixture / "public"
        public.mkdir(mode=0o755)
        (fixture / "ready").touch()
        (fixture / "preview.html").write_text("mini-app-fixture")
        (public / "ok.txt").write_text("safe-file")
        (fixture / "host-secret.txt").write_text("host-secret-must-not-leak")
        peer = fixture / "peer-bot"
        peer.mkdir(mode=0o755)
        (peer / "secret.txt").write_text("peer-secret-must-not-leak")
        for path in [public / "host-link", public / "etc-link", public / "peer-link"]:
            if path.name == "host-link":
                path.symlink_to(fixture / "host-secret.txt")
            elif path.name == "etc-link":
                path.symlink_to("/etc/passwd")
            else:
                path.symlink_to(peer, target_is_directory=True)

        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        prefix = fixture / "prefix"
        (prefix / "logs").mkdir(parents=True)
        config = render_config(str(fixture), port)
        checked = subprocess.run(
            ["nginx", "-t", "-p", f"{prefix}/", "-c", str(config)],
            capture_output=True,
            text=True,
        )
        if checked.returncode:
            raise AssertionError(f"nginx -t failed: {checked.stdout}{checked.stderr}")
        process = subprocess.Popen(
            ["nginx", "-p", f"{prefix}/", "-c", str(config), "-g", "daemon off;"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise AssertionError(process.stdout.read().decode(errors="replace"))
                try:
                    status, body = request(port, "/ok.txt")
                    if status == 200:
                        assert body == b"safe-file"
                        break
                except URLError:
                    pass
                time.sleep(0.05)
            else:
                raise AssertionError("Nginx fixture did not become ready")
            for path, secret in (("/host-link", b"host-secret-must-not-leak"),
                                 ("/etc-link", b"root:"),
                                 ("/peer-link/secret.txt", b"peer-secret-must-not-leak")):
                status, body = request(port, path)
                assert status in (403, 404), f"symlink path {path} returned HTTP {status}"
                assert secret not in body, f"symlink target content leaked at {path}"
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
    print("pilot public router config and symlink boundary passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        message = f"{type(error).__name__}: {error}"
        message = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Public router symlink test::{message}", file=sys.stderr)
        raise
