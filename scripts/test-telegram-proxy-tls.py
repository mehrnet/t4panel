#!/usr/bin/env python3
"""Exercise the local TLS proxy and ensure runtime logs hide bot tokens."""
import http.client
import http.server
import importlib.util
import json
from pathlib import Path
import socket
import ssl
import subprocess
import tempfile
from threading import Thread
import time

from t4panel_telegram_proxy import Server

ROOT = Path(__file__).resolve().parents[1]
CERT_SPEC = importlib.util.spec_from_file_location("cert", ROOT / "scripts/provision-telegram-proxy-cert.py")
CERT = importlib.util.module_from_spec(CERT_SPEC)
CERT_SPEC.loader.exec_module(CERT)
HTTP_SPEC = importlib.util.spec_from_file_location("upstream", ROOT / "scripts/test-telegram-proxy-http.py")
HTTP = importlib.util.module_from_spec(HTTP_SPEC)
HTTP_SPEC.loader.exec_module(HTTP)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port, ca, path, source="127.0.0.1"):
    context = ssl.create_default_context(cafile=str(ca))
    with socket.socket() as raw:
        raw.settimeout(4)
        raw.bind((source, 0))
        raw.connect(("127.0.0.1", port))
        with context.wrap_socket(raw, server_hostname="api.telegram.org") as connection:
            connection.sendall(("GET " + path + " HTTP/1.1\r\nHost: api.telegram.org\r\n"
                                "Connection: close\r\n\r\n").encode())
            response = http.client.HTTPResponse(connection)
            response.begin()
            return response.status, response.read()


def config(root, tls_port, proxy_port):
    site = (ROOT / "deploy/t4panel-telegram-proxy.Caddyfile").read_text()
    site = site.replace("https://api.telegram.org {", f"https://api.telegram.org:{tls_port} {{\n    bind 127.0.0.1")
    site = site.replace("/etc/t4panel-telegram-proxy/server.pem", str(root / "cert/server.pem"))
    site = site.replace("127.0.0.1:48082", f"127.0.0.1:{proxy_port}")
    return ("{\n    admin off\n    auto_https disable_redirects\n    log {\n"
            "        format filter {\n            wrap json\n            fields {\n"
            "                request>uri replace REDACTED\n            }\n        }\n    }\n}\n" + site)


def run():
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        CERT.provision(root / "cert", 0)
        data = root / "data"
        (data / HTTP.BOT / "photos").mkdir(parents=True)
        (data / HTTP.BOT / "photos" / "one.jpg").write_bytes(b"picture")
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), HTTP.Upstream) as upstream:
            upstream.requests, upstream.root = [], data
            worker = Thread(target=upstream.serve_forever, daemon=True)
            worker.start()
            with Server(("127.0.0.1", 0), upstream.server_port, data, HTTP.KEY) as proxy:
                runner = Thread(target=proxy.serve_forever, daemon=True)
                runner.start()
                tls_port = free_port()
                config_path, log_path = root / "Caddyfile", root / "caddy.log"
                config_path.write_text(config(root, tls_port, proxy.server_port))
                with log_path.open("wb") as log:
                    caddy = subprocess.Popen(["caddy", "run", "--config", str(config_path)], stdout=log, stderr=log)
                    try:
                        probe(caddy, tls_port, root, proxy, runner)
                    except Exception:
                        print(log_path.read_text(errors="replace").replace(HTTP.BOT, "[test-token]"))
                        raise
                    finally:
                        caddy.terminate()
                        caddy.wait(timeout=10)
                assert HTTP.BOT not in log_path.read_text(errors="replace"), "Caddy logged a bot token"
            upstream.shutdown()
            worker.join()
    print("Telegram local HTTPS, loopback and log-redaction checks passed")


def probe(caddy, port, root, proxy, runner):
    path = "/bot" + HTTP.BOT + "/getFile"
    for _ in range(100):
        if caddy.poll() is not None:
            raise RuntimeError("Caddy failed to start")
        try:
            status, body = request(port, root / "cert/ca.crt", path)
            break
        except OSError:
            time.sleep(.1)
    else:
        raise RuntimeError("Caddy did not become ready")
    assert status == 200 and json.loads(body)["result"]["file_path"].startswith("t4panel-file-v1/")
    assert request(port, root / "cert/ca.crt", path, source="127.0.0.2")[0] == 403
    proxy.shutdown()
    runner.join()
    proxy.server_close()
    assert request(port, root / "cert/ca.crt", path)[0] == 502


if __name__ == "__main__":
    run()
