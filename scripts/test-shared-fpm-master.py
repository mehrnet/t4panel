"""Exercise isolated shared PHP-FPM master serving and reload behavior."""
import os
from pathlib import Path
import grp
import pwd
import signal
import subprocess
import sys
import time
from t4panel_fastcgi import request as fastcgi_request


ROOT = Path(__file__).resolve().parents[1]
MASTER_SCRIPT = ROOT / "scripts/shared-fpm-master.py"


def request(root, bot, script):
    socket_path = root / "run" / f"t4panel-{bot}" / "web.sock"
    return fastcgi_request(socket_path, "/probe.php", str(script), timeout=5)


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


def agent_access(root, bot):
    socket_path = root / "run" / f"t4panel-{bot}" / "web.sock"
    code = ("import socket,sys; s=socket.socket(socket.AF_UNIX); "
            "s.connect(sys.argv[1]); s.close()")
    result = subprocess.run(["runuser", "-u", "t4panel-agent", "-G", "t4panel-router", "--", sys.executable, "-c", code,
                             str(socket_path)], capture_output=True, timeout=5)
    assert result.returncode == 0, "agent cannot observe the PHP socket"


def verify(root, config_root, bots, binary):
    scripts = []
    for bot in bots:
        script = root / "worktrees" / bot / "probe.php"
        script.write_text('<?php '
                          'if (BOTSAZ_INSTANCE_DIR !== T4PANEL_BOT_ROOT || '
                          'BOTSAZ_RELEASE_DIR !== T4PANEL_BOT_ROOT || '
                          'getenv("BOTSAZ_INSTANCE_DIR") !== T4PANEL_BOT_ROOT || '
                          'getenv("BOTSAZ_RELEASE_DIR") !== T4PANEL_BOT_ROOT) { '
                          'http_response_code(500); exit; } '
                          'echo getenv("T4PANEL_BOT_ID");\n')
        scripts.append(script)
    process = subprocess.Popen(
        [sys.executable, str(MASTER_SCRIPT), "serve", "8.2",
         "--config-root", str(config_root), "--binary", binary],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for bot, script in zip(bots, scripts):
            assert wait_response(process, root, bot, script).endswith(bot.encode())
            sock = (root / "run" / f"t4panel-{bot}" / "web.sock").stat()
            assert (sock.st_uid, sock.st_gid, sock.st_mode & 0o777) == (
                pwd.getpwnam("t4panel-router").pw_uid,
                grp.getgrnam("t4panel-router").gr_gid, 0o660)
            subprocess.run(["setfacl", "-m", "u:t4panel-agent:--x", str(root / "run" / f"t4panel-{bot}")],
                           check=True)
            agent_access(root, bot)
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
