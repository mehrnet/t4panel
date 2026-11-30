"""Exercise isolated shared PHP-FPM master serving and reload behavior."""
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
MASTER_SCRIPT = ROOT / "scripts/shared-fpm-master.py"


def record(kind, payload):
    padding = (-len(payload)) % 8
    return (struct.pack("!BBHHBB", 1, kind, 1, len(payload), padding, 0)
            + payload + bytes(padding))


def encoded_length(length):
    return bytes([length]) if length < 128 else struct.pack("!I", length | 0x80000000)


def recv_exact(connection, length):
    result = bytearray()
    while len(result) < length:
        chunk = connection.recv(length - len(result))
        if not chunk:
            raise OSError("FastCGI peer closed an incomplete response")
        result.extend(chunk)
    return bytes(result)


def request(root, bot, script):
    socket_path = root / "run" / f"t4panel-{bot}" / "web.sock"
    params = {
        "GATEWAY_INTERFACE": "CGI/1.1", "REQUEST_METHOD": "GET",
        "SERVER_PROTOCOL": "HTTP/1.1", "REDIRECT_STATUS": "200",
        "REQUEST_URI": "/probe.php", "SCRIPT_NAME": "/probe.php",
        "SCRIPT_FILENAME": str(script), "DOCUMENT_ROOT": str(script.parent),
        "QUERY_STRING": "",
    }
    body = bytearray()
    for name, value in params.items():
        key, item = name.encode(), value.encode()
        body.extend(encoded_length(len(key)) + encoded_length(len(item)) + key + item)
    begin = struct.pack("!HB5s", 1, 0, bytes(5))
    payload = (record(1, begin) + record(4, bytes(body)) + record(4, b"")
               + record(5, b""))
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(str(socket_path))
        connection.sendall(payload)
        output = bytearray()
        while True:
            header = recv_exact(connection, 8)
            _, kind, _, length, padding, _ = struct.unpack("!BBHHBB", header)
            data = recv_exact(connection, length + padding)
            if kind == 6:
                output.extend(data[:length])
            if kind == 3:
                return bytes(output)


def wait_response(process, root, bot, script):
    deadline, last_error = time.monotonic() + 10, None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stderr.read() if process.stderr else ""
            raise AssertionError(f"shared PHP-FPM master exited: {output}")
        try:
            response = request(root, bot, script)
            if response.endswith(bot.encode()):
                return response
            last_error = response
        except OSError as error:
            last_error = error
        time.sleep(0.1)
    raise AssertionError(f"shared PHP-FPM pool {bot} did not answer: {last_error!r}")


def verify(root, config_root, bots, binary):
    scripts = []
    for bot in bots:
        script = root / "worktrees" / bot / "probe.php"
        script.write_text('<?php echo getenv("T4PANEL_BOT_ID");\n')
        scripts.append(script)
    process = subprocess.Popen(
        [sys.executable, str(MASTER_SCRIPT), "serve", "8.2",
         "--config-root", str(config_root), "--binary", binary],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for bot, script in zip(bots, scripts):
            assert wait_response(process, root, bot, script).endswith(bot.encode())
        pool = config_root / "8.2" / "pools" / f"{bots[0]}.conf"
        original = pool.read_bytes()
        pool.write_bytes(original + b"unknown_directive = yes\n")
        result = subprocess.run(
            [sys.executable, str(MASTER_SCRIPT), "validate", "8.2",
             "--config-root", str(config_root), "--binary", binary],
            capture_output=True, text=True)
        if result.returncode == 0:
            raise AssertionError("shared FPM manager accepted an invalid reload candidate")
        assert wait_response(process, root, bots[0], scripts[0]).endswith(bots[0].encode())
        pool.write_bytes(original)
        os.kill(process.pid, signal.SIGUSR2)
        for bot, script in zip(bots, scripts):
            assert wait_response(process, root, bot, script).endswith(bot.encode())
    finally:
        if process.poll() is None:
            os.kill(process.pid, signal.SIGQUIT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
