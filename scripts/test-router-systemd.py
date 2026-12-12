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
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
BOT = "8863203143"
DOMAIN = "router-systemd.example.test"
ROUTER_ETC = Path("/etc/t4panel-router")
AGENT_ETC = Path("/etc/t4panel-agent")
AGENT_STATE = Path("/var/lib/t4panel-agent")
ROUTER_STATE = Path("/var/lib/t4panel-router")
LIFECYCLE_STATE = Path("/var/lib/t4panel-lifecycle")
WORKTREES = Path("/t4panel")
LIBEXEC = Path("/usr/local/libexec/t4panel")
UNITS = ("t4panel-agent.service", "t4panel-router.service",
         "t4panel-router-apply.service", "t4panel-router-apply.path",
         "t4panel-lifecycle.socket", "t4panel-lifecycle@.service",
         "t4panel-ci-caddy.service")
created_users, created_groups = [], []
installed_units = []
created_runtime_paths = []
created_config_paths = []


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


def accept_fpm_probes(listener):
    while True:
        try:
            connection, _ = listener.accept()
        except OSError:
            return
        connection.close()


def write_policy(root, paths, uid, gid):
    target = root / f"{BOT}.json"
    temporary = root / f".{BOT}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps({"blocked_paths": paths}, separators=(",", ":")))
    temporary.chmod(0o600)
    os.chown(temporary, uid, gid)
    os.replace(temporary, target)


def request(port, path):
    with socket.create_connection(("127.0.0.1", port), timeout=0.5) as connection:
        connection.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {BOT}.{DOMAIN}:{port}\r\n"
            "Accept-Encoding: identity\r\nConnection: close\r\n\r\n".encode()
        )
        response = http.client.HTTPResponse(connection)
        response.begin()
        return response.status, response.read()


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
        except (OSError, ssl.SSLError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"{path} did not return {expected}; last response: {last}")


def wait_route_withdrawn(request_fn, path):
    deadline = time.monotonic() + 20
    last = None
    while time.monotonic() < deadline:
        try:
            last = request_fn(path)
            if last[0] in (421, 503):
                return last
            if 200 <= last[0] < 300:
                raise AssertionError(f"withdrawn route served a successful response: {last!r}")
        except (OSError, ssl.SSLError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"withdrawn route did not close; last response: {last}")


def preflight():
    if os.geteuid() != 0 or not Path("/run/systemd/system").is_dir():
        raise RuntimeError("test requires an isolated systemd host and root")
    run(["systemctl", "show", "--property=Version"], stdout=subprocess.DEVNULL)
    occupied = [ROUTER_ETC, AGENT_ETC, AGENT_STATE, ROUTER_STATE,
                LIFECYCLE_STATE, Path("/run/t4panel-lifecycle"),
                Path("/var/lib/botsaz-zone"), Path("/run/botsaz-zone"),
                Path("/etc/tmpfiles.d/t4panel-lifecycle.conf"),
                WORKTREES, LIBEXEC, Path("/opt/t4panel-agent"),
                Path("/run/t4panel-router"), Path("/run/t4panel-router-apply"),
                Path("/run/t4panel-runtime"),
                Path("/run/lock/t4panel-8863203143-php.lock"),
                Path("/run/t4panel-runtime/8863203143"),
                Path("/run/t4panel-runtime/8973044179")]
    occupied.append(Path(f"/run/t4panel-{BOT}"))
    occupied.extend((Path(f"/etc/t4panel-ci-caddy-{os.getpid()}"),
                     Path(f"/var/lib/t4panel-ci-caddy-{os.getpid()}")))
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
                       ("t4panel_lifecycle.py", 0o755),
                       ("t4panel_migration_fence.py", 0o644),
                       ("t4panel_scheduler_control.py", 0o755),
                       ("t4panel_scheduler_external.py", 0o644),
                       ("t4panel_scheduler_cgroup.py", 0o644),
                       ("t4panel_scheduler_roster.py", 0o644),
                       ("t4panel_scheduler_owner.py", 0o644),
                       ("t4panel_webhook_journal.py", 0o644),
                       ("t4panel_webhook_transition.py", 0o644),
                       ("test-lifecycle-socket-client.py", 0o755),
                       ("router-policy-inventory.py", 0o644),
                       ("render-public-router.py", 0o644)):
        source = ROOT / "scripts" / name
        shutil.copy2(source, LIBEXEC / name)
        (LIBEXEC / name).chmod(mode)
    bridge = ROOT / "deploy/t4panel-lifecycle-control.py"
    shutil.copy2(bridge, LIBEXEC / bridge.name)
    (LIBEXEC / bridge.name).chmod(0o755)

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
        "t4panel-lifecycle.socket": ROOT / "deploy/t4panel-lifecycle.socket",
        "t4panel-lifecycle@.service": ROOT / "deploy/t4panel-lifecycle@.service",
    }
    for name, source in unit_map.items():
        destination = Path("/etc/systemd/system") / name
        shutil.copy2(source, destination)
        destination.chmod(0o644)
        if name == "t4panel-router.service":
            # A fresh Debian install may not have writable Nginx default paths.
            with destination.open("a") as unit:
                unit.write("\n[Service]\nInaccessiblePaths=-/var/lib/nginx\n")
        installed_units.append(destination)
    tmpfiles = Path("/etc/tmpfiles.d/t4panel-lifecycle.conf")
    if tmpfiles.exists() or tmpfiles.is_symlink():
        raise RuntimeError("refusing to replace existing t4panel lifecycle tmpfiles config")
    shutil.copy2(ROOT / "deploy/t4panel-lifecycle.tmpfiles", tmpfiles)
    installed_units.append(tmpfiles)
    run(["systemctl", "daemon-reload"])
    run(["systemd-tmpfiles", "--create", str(tmpfiles)])

    run(["systemctl", "start", "t4panel-agent.service"])
    policy_root = AGENT_STATE / "router-policies"
    deadline = time.monotonic() + 10
    while not policy_root.is_dir() and time.monotonic() < deadline:
        time.sleep(0.1)
    if not policy_root.is_dir():
        raise RuntimeError("agent StateDirectory was not created")
    write_policy(policy_root, [], agent.pw_uid, agent_group.gr_gid)
    prepare_lifecycle_runtime()
    run(["systemctl", "start", "t4panel-lifecycle.socket"])


def prepare_lifecycle_runtime():
    runtime_root = Path("/run/t4panel-runtime")
    if not runtime_root.exists():
        runtime_root.mkdir(mode=0o755)
        created_runtime_paths.append(runtime_root)
    for bot in (BOT, "8973044179"):
        _, group = ensure_identity("t4b" + bot)
        runtime = runtime_root / bot
        runtime.mkdir(mode=0o750)
        os.chown(runtime, 0, group.gr_gid)
        execution = runtime / "execution.lock"
        execution.touch(mode=0o640)
        os.chown(execution, 0, group.gr_gid)
        execution.chmod(0o640)
        created_runtime_paths.append(runtime)
    scheduler_lock = Path(f"/run/lock/t4panel-{BOT}-php.lock")
    scheduler_lock.touch(mode=0o644)
    scheduler_lock.chmod(0o644)
    created_runtime_paths.append(scheduler_lock)


def start_caddy(port, upstream_port):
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
    config_directory = Path(f"/etc/t4panel-ci-caddy-{os.getpid()}")
    config_directory.mkdir(mode=0o755)
    created_config_paths.append(config_directory)
    for path in (Path("/var/lib/botsaz-zone"), Path("/run/botsaz-zone")):
        path.mkdir(mode=0o755)
        created_runtime_paths.append(path)
    config = config_directory / "Caddyfile"
    config.write_text(source)
    unit_source = (ROOT / "deploy/pizza-pilot/t4panel-pizza-pilot-caddy.service").read_text()
    unit_source = unit_source.replace("/etc/t4panel-pizza-pilot/Caddyfile", str(config))
    unit_source = unit_source.replace("t4panel-pizza-pilot-router.service", "t4panel-router.service")
    public_file = WORKTREES / BOT / "hello.txt"
    unit_source = unit_source.replace(
        "ExecStartPre=/usr/bin/caddy validate",
        f"ExecStartPre=/bin/sh -c '! test -r {public_file}'\n"
        "ExecStartPre=/usr/bin/caddy validate",
    )
    state_directory = f"t4panel-ci-caddy-{os.getpid()}"
    unit_source = unit_source.replace("Environment=HOME=/var/lib/caddy",
                                     f"Environment=HOME=/var/lib/{state_directory}")
    unit_source = unit_source.replace("ReadWritePaths=/var/lib/caddy",
                                     f"ReadWritePaths=/var/lib/{state_directory}\n"
                                     f"StateDirectory={state_directory}\nStateDirectoryMode=0750")
    created_runtime_paths.append(Path("/var/lib") / state_directory)
    unit_path = Path("/etc/systemd/system/t4panel-ci-caddy.service")
    unit_path.write_text(unit_source)
    unit_path.chmod(0o644)
    installed_units.append(unit_path)
    run(["systemctl", "daemon-reload"])
    run(["systemctl", "start", "t4panel-ci-caddy.service"])
    return "t4panel-ci-caddy.service"


def stop_caddy(unit):
    subprocess.run(["systemctl", "stop", unit], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def verify_apply(port, caddy_port):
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
    router = pwd.getpwnam('t4panel-router')
    router_group = grp.getgrnam('t4panel-router')
    os.chown(runtime_directory, 0, router_group.gr_gid)
    fpm_listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    fpm_listener.bind(str(runtime_directory / "web.sock"))
    fpm_listener.listen(1)
    threading.Thread(target=accept_fpm_probes, args=(fpm_listener,), daemon=True).start()
    rejected = subprocess.run([str(readiness), "enable", BOT], capture_output=True, text=True)
    if rejected.returncode == 0 or marker.exists():
        raise AssertionError('readiness helper accepted the wrong PHP-FPM socket owner')
    os.chown(runtime_directory / 'web.sock', router.pw_uid, router_group.gr_gid)
    os.chmod(runtime_directory / 'web.sock', 0o660)
    run([str(readiness), "enable", BOT], umask=0o077)
    assert marker.stat().st_mode & 0o777 == 0o644
    marker.chmod(0o600)
    run([str(readiness), "enable", BOT], umask=0o077)
    response = wait_response(direct, "/hello.txt", 200)
    if response[1] != b"router systemd fixture":
        raise AssertionError(f"unexpected public fixture response: {response!r}")

    caddy = start_caddy(caddy_port, port)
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
                env=env, umask=0o077,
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
        # A migration can generate more starts than systemd's default burst
        # limit. The watcher and later readiness changes must remain usable.
        for _ in range(8):
            run(["systemctl", "start", "t4panel-router-apply.service"])
        if subprocess.run(["systemctl", "is-failed", "--quiet", "t4panel-router-apply.path"],
                          check=False).returncode == 0:
            raise AssertionError("router path watcher entered a failed state during an apply burst")
        verify_lifecycle(via_caddy)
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


def lifecycle_call(user, action, bot):
    command = ["/usr/bin/python3", str(LIBEXEC / "test-lifecycle-socket-client.py"),
               action, bot]
    if user:
        command = ["runuser", "-u", user, "--", *command]
    result = subprocess.run(command, capture_output=True, text=True, timeout=350)
    if result.returncode:
        raise AssertionError(f"lifecycle socket request failed: {result.stderr}{result.stdout}")
    return json.loads(result.stdout)


def verify_lifecycle(request_fn):
    denied = lifecycle_call(None, "stop", "--empty")
    if denied.get("ok") is not False:
        raise AssertionError(f"root peer was unexpectedly authorized: {denied!r}")
    if (LIFECYCLE_STATE / f"{BOT}.json").exists():
        raise AssertionError("unauthorized peer changed durable bot lifecycle state")
    if request_fn("/hello.txt") != (200, b"router systemd fixture"):
        raise AssertionError("unauthorized peer changed public route state")
    started = lifecycle_call("t4panel-agent", "start", BOT)
    if started.get("ok") is not True or started["data"].get("state") != "running":
        raise AssertionError(f"lifecycle start failed: {started!r}")
    stopped = lifecycle_call("t4panel-agent", "stop", BOT)
    if stopped.get("ok") is not True or stopped["data"].get("state") != "stopped":
        raise AssertionError(f"lifecycle stop failed: {stopped!r}")
    if stopped["data"].get("publicRoute") != "disabled":
        raise AssertionError(f"stop did not withdraw the public route: {stopped!r}")
    withdrawn = wait_route_withdrawn(request_fn, "/hello.txt")
    if withdrawn[1] == b"router systemd fixture":
        raise AssertionError("withdrawn route served the bot's public fixture")
    marker = LIFECYCLE_STATE / f"{BOT}.migration-fence"
    marker.write_text(json.dumps({"schema": 1, "botId": BOT, "epoch": 2, "operation": "a" * 32}))
    marker.chmod(0o600)
    fenced = lifecycle_call("t4panel-agent", "start", BOT)
    if fenced.get("ok") is not False:
        raise AssertionError(f"migration-fenced bot was restarted: {fenced!r}")
    if wait_route_withdrawn(request_fn, "/hello.txt")[1] == b"router systemd fixture":
        raise AssertionError("migration fence exposed a stopped route")
    marker.unlink()
    restarted = lifecycle_call("t4panel-agent", "start", BOT)
    if restarted.get("ok") is not True or restarted["data"].get("state") != "running":
        raise AssertionError(f"lifecycle restart failed: {restarted!r}")
    response = wait_response(request_fn, "/hello.txt", 200)
    if response[1] != b"router systemd fixture":
        raise AssertionError(f"route returned unexpected content after lifecycle restart: {response!r}")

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
                 LIFECYCLE_STATE, Path("/run/t4panel-lifecycle"),
                 WORKTREES, LIBEXEC, Path("/opt/t4panel-agent"),
                 Path("/run/t4panel-router"), Path("/run/t4panel-router-apply"),
                 Path(f"/run/t4panel-{BOT}")):
        shutil.rmtree(path, ignore_errors=True)
    for path in reversed(created_runtime_paths):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    for path in reversed(created_config_paths):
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
        verify_apply(port, caddy_port)
    except Exception:
        for unit in UNITS:
            subprocess.run(["journalctl", "-u", unit, "--no-pager", "-n", "50"],
                           check=False)
        instances = subprocess.run(
            ["systemctl", "list-units", "--all", "--plain", "--no-legend"],
            check=False, capture_output=True, text=True,
        )
        for line in instances.stdout.splitlines():
            fields = line.split(maxsplit=1)
            if fields and fields[0].startswith("t4panel-lifecycle@"):
                subprocess.run(["journalctl", "-u", fields[0], "--no-pager", "-n", "50"],
                               check=False)
        subprocess.run(["journalctl", "--since", "5 minutes ago", "--no-pager", "-n", "300"],
                       check=False)
        raise
    finally:
        cleanup()
    print("systemd router, Caddy, lifecycle socket, route drain and restart passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"router systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
