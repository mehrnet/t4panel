#!/usr/bin/env python3
"""Exercise the installed router units and path-trigger on an isolated CI runner."""
import importlib.util
import grp
import http.client
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
BOT = "8863203143"
DOMAIN = "router-systemd.example.test"
ROUTER_ETC = Path("/etc/t4panel-router")
AGENT_ETC = Path("/etc/t4panel-agent")
AGENT_STATE = Path("/var/lib/t4panel-agent")
ROUTER_STATE = Path("/var/lib/t4panel-router")
WORKTREES = Path("/t4panel")
LIBEXEC = Path("/usr/local/libexec/t4panel")
UNITS = ("t4panel-agent.service", "t4panel-router.service",
         "t4panel-router-apply.service", "t4panel-router-apply.path")
created_users, created_groups = [], []
installed_units = []


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)


def import_renderer():
    path = ROOT / "scripts/render-public-router.py"
    spec = importlib.util.spec_from_file_location("router_systemd_renderer", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ensure_identity(name):
    try:
        group = grp.getgrnam(name)
    except KeyError:
        run(["groupadd", "--system", name])
        created_groups.append(name)
        group = grp.getgrnam(name)
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        run(["useradd", "--system", "--no-create-home", "--shell",
             "/usr/sbin/nologin", "--gid", name, name])
        created_users.append(name)
        account = pwd.getpwnam(name)
    return account, group


def free_port():
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


def write_policy(root, paths, uid, gid):
    target = root / f"{BOT}.json"
    temporary = root / f".{BOT}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps({"blocked_paths": paths}, separators=(",", ":")))
    temporary.chmod(0o600)
    os.chown(temporary, uid, gid)
    os.replace(temporary, target)


def request(port, path):
    message = Request(f"http://127.0.0.1:{port}{path}",
                      headers={"Host": f"{BOT}.{DOMAIN}"})
    try:
        with urlopen(message, timeout=0.5) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def request_caddy(port, path):
    host = f"{BOT}.{DOMAIN}"
    raw = socket.create_connection(("127.0.0.1", port), timeout=0.5)
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with context.wrap_socket(raw, server_hostname=host) as connection:
        connection.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Accept-Encoding: identity\r\nConnection: close\r\n\r\n".encode()
        )
        response = http.client.HTTPResponse(connection)
        response.begin()
        return response.status, response.read()


def wait_response(request_fn, path, expected):
    deadline = time.monotonic() + 20
    last = None
    while time.monotonic() < deadline:
        try:
            last = request_fn(path)
            if last[0] == expected:
                return last
        except (OSError, ssl.SSLError, URLError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"{path} did not return {expected}; last response: {last}")


def preflight():
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("test requires an isolated systemd host and root")
    run(["systemctl", "show", "--property=Version"], stdout=subprocess.DEVNULL)
    occupied = [ROUTER_ETC, AGENT_ETC, AGENT_STATE, ROUTER_STATE,
                WORKTREES, LIBEXEC, Path("/opt/t4panel-agent"),
                Path("/run/t4panel-router"), Path("/run/t4panel-router-apply")]
    occupied.append(Path(f"/run/t4panel-{BOT}"))
    occupied.extend(Path("/etc/systemd/system") / unit for unit in UNITS)
    existing = [str(path) for path in occupied if path.exists() or path.is_symlink()]
    if existing:
        raise RuntimeError("refusing to overwrite existing CI paths: " + ", ".join(existing))
    if not Path("/usr/sbin/nginx").is_file():
        raise RuntimeError("Nginx must be installed by the CI workflow")
    if not Path("/usr/bin/caddy").is_file():
        raise RuntimeError("Caddy must be installed by the CI workflow")


def install_fixture(port, agent, agent_group):
    for name in ("t4panel-agent", "t4panel-router"):
        ensure_identity(name)
    ROUTER_ETC.mkdir(parents=True, mode=0o755)
    (ROUTER_ETC / "ready").mkdir(mode=0o755)
    AGENT_ETC.mkdir(parents=True, mode=0o755)
    Path("/opt/t4panel-agent/current").mkdir(parents=True, mode=0o755)
    WORKTREES.mkdir(mode=0o755)
    (WORKTREES / BOT).mkdir(mode=0o755)
    (WORKTREES / BOT / "hello.txt").write_text("router systemd fixture")
    (WORKTREES / BOT / "open.txt").write_text("open fixture")
    LIBEXEC.mkdir(parents=True, mode=0o755)
    for name, mode in (("apply-public-router.py", 0o755),
                       ("public-router-readiness.py", 0o755),
                       ("router-policy-inventory.py", 0o644),
                       ("render-public-router.py", 0o644)):
        shutil.copy2(ROOT / "scripts" / name, LIBEXEC / name)
        (LIBEXEC / name).chmod(mode)

    fake_agent = Path("/opt/t4panel-agent/current/t4panel-agent")
    fake_agent.write_text("#!/bin/sh\n[ \"$1\" = serve ] || exit 64\nexec sleep infinity\n")
    fake_agent.chmod(0o755)
    (AGENT_ETC / "agent.env").write_text("T4PANEL_AGENT_LISTEN=127.0.0.1:27310\n")
    (AGENT_ETC / "agent.env").chmod(0o600)

    config = {
        "zoneDomain": DOMAIN,
        "worktreeRoot": str(WORKTREES),
        "runRoot": "/run",
        "readyRoot": str(ROUTER_ETC / "ready"),
        "listen": f"127.0.0.1:{port}",
        "pidFile": "/run/t4panel-router/nginx.pid",
        "policyRoot": str(AGENT_STATE / "router-policies"),
        "configPath": str(ROUTER_ETC / "nginx.conf"),
        "appliedPath": str(ROUTER_STATE / "applied.json"),
        "lockPath": "/run/t4panel-router-apply/apply.lock",
        "nginxPath": "/usr/sbin/nginx",
        "serviceName": "t4panel-router.service",
    }
    (ROUTER_ETC / "router.json").write_text(json.dumps(config, indent=2) + "\n")
    (ROUTER_ETC / "router.json").chmod(0o600)
    renderer = import_renderer()
    baseline = renderer.render({"bots": []}, DOMAIN, str(WORKTREES), "/run",
                               str(ROUTER_ETC / "ready"), config["listen"],
                               config["pidFile"])
    (ROUTER_ETC / "nginx.conf").write_text(baseline)
    (ROUTER_ETC / "nginx.conf").chmod(0o644)

    unit_map = {
        "t4panel-agent.service": ROOT / "deploy/t4panel-agent.service",
        "t4panel-router.service": ROOT / "deploy/t4panel-router.service",
        "t4panel-router-apply.service": ROOT / "deploy/t4panel-router-apply.service",
        "t4panel-router-apply.path": ROOT / "deploy/t4panel-router-apply.path",
    }
    for name, source in unit_map.items():
        destination = Path("/etc/systemd/system") / name
        shutil.copy2(source, destination)
        destination.chmod(0o644)
        installed_units.append(destination)
    run(["systemctl", "daemon-reload"])

    run(["systemctl", "start", "t4panel-agent.service"])
    policy_root = AGENT_STATE / "router-policies"
    deadline = time.monotonic() + 10
    while not policy_root.is_dir() and time.monotonic() < deadline:
        time.sleep(0.1)
    if not policy_root.is_dir():
        raise RuntimeError("agent StateDirectory was not created")
    write_policy(policy_root, [], agent.pw_uid, agent_group.gr_gid)


def start_caddy(port, upstream_port, directory):
    source = (ROOT / "deploy/pizza-pilot/Caddyfile").read_text()
    site = "https://135818.xyz:8443, https://*.135818.xyz:8443"
    if site not in source or "reverse_proxy 127.0.0.1:18443" not in source:
        raise AssertionError("pilot Caddyfile lost the expected HTTPS proxy contract")
    source = source.replace(
        site,
        f"https://{DOMAIN}:{port}, https://*.{DOMAIN}:{port}",
    )
    source = source.replace(
        "\treverse_proxy 127.0.0.1:18443",
        f"\tbind 127.0.0.1\n\treverse_proxy 127.0.0.1:{upstream_port}",
    )
    config = directory / "Caddyfile"
    config.write_text(source)
    env = os.environ.copy()
    env.update({
        "HOME": str(directory / "home"),
        "XDG_CONFIG_HOME": str(directory / "config"),
        "XDG_DATA_HOME": str(directory / "data"),
    })
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
        Path(env[name]).mkdir(parents=True, exist_ok=True)
    checked = subprocess.run(
        ["/usr/bin/caddy", "validate", "--config", str(config), "--adapter", "caddyfile"],
        capture_output=True, text=True, env=env,
    )
    if checked.returncode:
        raise AssertionError(f"Caddy config validation failed: {checked.stdout}{checked.stderr}")
    return subprocess.Popen(
        ["/usr/bin/caddy", "run", "--config", str(config), "--adapter", "caddyfile"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, start_new_session=True,
    )


def stop_caddy(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def verify_apply(port, caddy_port, caddy_directory):
    run(["systemctl", "start", "t4panel-router.service"])
    run(["systemctl", "start", "t4panel-router-apply.service"])
    direct = lambda path: request(port, path)
    response = wait_response(direct, "/hello.txt", 421)
    if response[0] != 421:
        raise AssertionError(f"unready bot route was not denied: {response!r}")

    readiness = LIBEXEC / "public-router-readiness.py"
    rejected = subprocess.run([str(readiness), "enable", BOT], capture_output=True, text=True)
    marker = ROUTER_ETC / "ready" / f"{BOT}-public-ready"
    if rejected.returncode == 0 or marker.exists():
        raise AssertionError("readiness helper exposed a bot without a PHP-FPM socket")

    runtime_directory = Path(f"/run/t4panel-{BOT}")
    runtime_directory.mkdir(mode=0o750)
    fpm_listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    fpm_listener.bind(str(runtime_directory / "web.sock"))
    fpm_listener.listen(1)
    run([str(readiness), "enable", BOT])
    response = wait_response(direct, "/hello.txt", 200)
    if response[1] != b"router systemd fixture":
        raise AssertionError(f"unexpected public fixture response: {response!r}")
    response = direct("/open.txt")
    if response[0] != 200:
        active = (ROUTER_ETC / "nginx.conf").read_text()
        applied = (ROUTER_STATE / "applied.json").read_text()
        raise AssertionError(
            f"unblocked path did not serve before policy edit: {response!r}; "
            f"marker={marker.exists()}; routeConfigured={f'server_name {BOT}.{DOMAIN};' in active}; "
            f"applied={applied}; nginxConfig={active}"
        )

    caddy = start_caddy(caddy_port, port, caddy_directory)
    try:
        via_caddy = lambda path: request_caddy(caddy_port, path)
        response = wait_response(via_caddy, "/hello.txt", 200)
        if response[1] != b"router systemd fixture":
            raise AssertionError(f"Caddy did not proxy the expected bot response: {response!r}")
        response = via_caddy("/open.txt")
        if response[0] != 200:
            raise AssertionError(f"Caddy proxy changed the initial route response: {response!r}")

        policy_root = AGENT_STATE / "router-policies"
        agent = pwd.getpwnam("t4panel-agent")
        agent_group = grp.getgrnam("t4panel-agent")
        with tempfile.TemporaryDirectory(prefix="t4-readiness-fail-") as temp:
            failing_path = Path(temp)
            fake_systemctl = failing_path / "systemctl"
            fake_systemctl.write_text("#!/bin/sh\nexit 1\n")
            fake_systemctl.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = str(failing_path) + os.pathsep + env["PATH"]
            failed_disable = subprocess.run(
                [str(readiness), "disable", BOT], capture_output=True, text=True,
                env=env,
            )
        if failed_disable.returncode == 0 or not marker.exists():
            raise AssertionError(
                "injected apply failure did not preserve the previous ready marker: "
                f"{failed_disable.stdout}{failed_disable.stderr}"
            )
        response = via_caddy("/hello.txt")
        if response != (200, b"router systemd fixture"):
            raise AssertionError(f"failed disable did not restore the active route: {response!r}")

        write_policy(policy_root, [], agent.pw_uid, agent_group.gr_gid)
        run(["systemctl", "start", "t4panel-router-apply.service"])
        run(["systemctl", "start", "t4panel-router-apply.path"])
        write_policy(policy_root, ["/open.txt"], agent.pw_uid, agent_group.gr_gid)
        wait_response(via_caddy, "/open.txt", 404)
        applied = json.loads((ROUTER_STATE / "applied.json").read_text())
        if BOT not in applied["policies"]:
            raise AssertionError("apply service did not publish the test bot revision")

        run([str(readiness), "disable", BOT])
        wait_response(via_caddy, "/hello.txt", 421)
    finally:
        stop_caddy(caddy)
        fpm_listener.close()

def cleanup():
    for unit in reversed(UNITS):
        subprocess.run(["systemctl", "stop", unit], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for unit in installed_units:
        unit.unlink(missing_ok=True)
    if installed_units:
        subprocess.run(["systemctl", "daemon-reload"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for path in (ROUTER_ETC, AGENT_ETC, AGENT_STATE, ROUTER_STATE,
                 WORKTREES, LIBEXEC, Path("/opt/t4panel-agent"),
                 Path("/run/t4panel-router"), Path("/run/t4panel-router-apply"),
                 Path(f"/run/t4panel-{BOT}")):
        shutil.rmtree(path, ignore_errors=True)
    for name in reversed(created_users):
        subprocess.run(["userdel", name], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for name in reversed(created_groups):
        subprocess.run(["groupdel", name], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    preflight()
    try:
        port = free_port()
        caddy_port = free_port()
        agent, agent_group = ensure_identity("t4panel-agent")
        install_fixture(port, agent, agent_group)
        with tempfile.TemporaryDirectory(prefix="t4panel-router-caddy-") as raw:
            verify_apply(port, caddy_port, Path(raw))
    except Exception:
        for unit in UNITS:
            subprocess.run(["journalctl", "-u", unit, "--no-pager", "-n", "50"],
                           check=False)
        raise
    finally:
        cleanup()
    print("systemd router apply, Caddy proxy, path-triggered update and readiness withdrawal passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"router systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
