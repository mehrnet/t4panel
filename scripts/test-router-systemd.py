#!/usr/bin/env python3
"""Exercise the installed router units and path-trigger on an isolated CI runner."""
import importlib.util
import grp
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import sys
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


def wait_response(port, path, expected):
    deadline = time.monotonic() + 20
    last = None
    while time.monotonic() < deadline:
        try:
            last = request(port, path)
            if last[0] == expected:
                return last
        except URLError:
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
    occupied.extend(Path("/etc/systemd/system") / unit for unit in UNITS)
    existing = [str(path) for path in occupied if path.exists() or path.is_symlink()]
    if existing:
        raise RuntimeError("refusing to overwrite existing CI paths: " + ", ".join(existing))
    if not Path("/usr/sbin/nginx").is_file():
        raise RuntimeError("Nginx must be installed by the CI workflow")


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
    (WORKTREES / BOT / "private").write_text("private fixture")
    ready = ROUTER_ETC / "ready" / f"{BOT}-public-ready"
    ready.touch(mode=0o644)
    ready.chmod(0o644)

    LIBEXEC.mkdir(parents=True, mode=0o755)
    for name, mode in (("apply-public-router.py", 0o755),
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


def verify_apply(port):
    run(["systemctl", "start", "t4panel-router.service"])
    run(["systemctl", "start", "t4panel-router-apply.service"])
    response = wait_response(port, "/hello.txt", 200)
    if response[1] != b"router systemd fixture":
        raise AssertionError(f"unexpected public fixture response: {response!r}")
    response = request(port, "/private")
    if response[0] != 200:
        raise AssertionError(f"unblocked path did not serve before policy edit: {response!r}")

    policy_root = AGENT_STATE / "router-policies"
    agent = pwd.getpwnam("t4panel-agent")
    agent_group = grp.getgrnam("t4panel-agent")
    run(["systemctl", "start", "t4panel-router-apply.path"])
    write_policy(policy_root, ["/private"], agent.pw_uid, agent_group.gr_gid)
    wait_response(port, "/private", 404)
    applied = json.loads((ROUTER_STATE / "applied.json").read_text())
    if BOT not in applied["policies"]:
        raise AssertionError("apply service did not publish the test bot revision")

    (ROUTER_ETC / "ready" / f"{BOT}-public-ready").unlink()
    wait_response(port, "/hello.txt", 421)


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
                 Path("/run/t4panel-router"), Path("/run/t4panel-router-apply")):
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
        agent, agent_group = ensure_identity("t4panel-agent")
        install_fixture(port, agent, agent_group)
        verify_apply(port)
    except Exception:
        for unit in UNITS:
            subprocess.run(["journalctl", "-u", unit, "--no-pager", "-n", "50"],
                           check=False)
        raise
    finally:
        cleanup()
    print("systemd router apply, path-triggered update and readiness withdrawal passed")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"router systemd rehearsal: {error}", file=sys.stderr)
        raise SystemExit(1)
