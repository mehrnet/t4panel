#!/usr/bin/env python3
"""Rehearse atomic router apply, rollback and journal recovery with Nginx."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def load_script(name, module_name):
    spec = importlib.util.spec_from_file_location(module_name, ROOT / "scripts" / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


APPLY = load_script("apply-public-router.py", "router_apply")
RENDER = load_script("render-public-router.py", "public_router")


def response(port, path):
    request = Request(f"http://127.0.0.1:{port}{path}", headers={"Host": "8863203143.zone.example.test"})
    try:
        with urlopen(request, timeout=1) as result:
            return result.status, result.read()
    except HTTPError as error:
        return error.code, error.read()


def wait_http(port, path, status, body=None):
    for _ in range(100):
        try:
            actual_status, actual_body = response(port, path)
            if actual_status == status and (body is None or actual_body == body):
                return
        except URLError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"router did not serve {path} with expected status {status}")


def fixture(base, port):
    base.chmod(0o755)
    etc, state, ready = base / "etc", base / "state", base / "ready"
    tree, policies, prefix = base / "worktrees", base / "policies", base / "nginx"
    config_dir, applied_dir = etc / "t4panel-router", state / "t4panel-router"
    for directory in (tree, policies, ready, prefix / "logs", config_dir, applied_dir):
        directory.mkdir(parents=True, exist_ok=True, mode=0o755)
    policies.chmod(0o700)
    (tree / "8863203143").mkdir(mode=0o755)
    (tree / "8863203143" / "custom").write_text("custom route")
    (tree / "8863203143" / "normal").write_text("normal route")
    (ready / "8863203143-public-ready").touch(mode=0o644)
    (ready / "8863203143-public-ready").chmod(0o644)
    worktree = str(tree)
    run_root = base / "run"
    pid = str(run_root / "t4panel-router" / "nginx.pid")
    for name in ("client_body", "fastcgi", "proxy", "uwsgi", "scgi"):
        (run_root / "t4panel-router" / name).mkdir(parents=True, mode=0o700)
    active = config_dir / "nginx.conf"
    baseline = RENDER.render({"bots": [{"botId": "8863203143", "blockedPaths": []}]},
                             "zone.example.test", worktree, str(run_root), str(ready),
                             f"127.0.0.1:{port}", pid)
    active.write_text(baseline)
    active.chmod(0o644)
    config = {
        "zoneDomain": "zone.example.test", "worktreeRoot": worktree, "runRoot": str(run_root),
        "readyRoot": str(ready), "listen": f"127.0.0.1:{port}", "pidFile": pid,
        "policyRoot": str(policies), "configPath": str(active),
        "appliedPath": str(applied_dir / "applied.json"),
        "lockPath": str(base / "run" / "apply.lock"),
        "nginxPath": "/usr/sbin/nginx", "serviceName": "t4panel-router.service",
    }
    return config, active, policies, prefix


def main():
    if os.geteuid() != 0:
        raise SystemExit("run as root to match the router apply service")
    with tempfile.TemporaryDirectory(prefix="t4panel-router-apply-") as raw:
        base = Path(raw)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        config, active, policies, prefix = fixture(base, port)
        command = ["/usr/sbin/nginx", "-p", f"{prefix}/", "-c", str(active), "-g", "daemon off;"]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            wait_http(port, "/normal", 200, b"normal route")
            validate = lambda path: APPLY.command([
                config["nginxPath"], "-t", "-p", f"{prefix}/", "-c", str(path)
            ])
            def activate(expected_revision):
                APPLY.command([config["nginxPath"], "-s", "reload", "-p", f"{prefix}/", "-c", str(active)])
                APPLY.probe(config, expected_revision)

            policy = policies / "8863203143.json"
            policy.write_text('{"blocked_paths":["/custom"]}')
            policy.chmod(0o600)
            APPLY.apply(config, validate, activate)
            wait_http(port, "/custom", 404)
            wait_http(port, "/normal", 200, b"normal route")
            status = json.loads(Path(config["appliedPath"]).read_text())
            expected = hashlib.sha256(b'{"blocked_paths":["/custom"]}').hexdigest()
            assert status["policies"]["8863203143"] == expected

            old_config = active.read_bytes()
            policy.write_text('{"blocked_paths":["/../outside"]}')
            try:
                APPLY.apply(config, validate, activate)
            except ValueError:
                pass
            else:
                raise AssertionError("unsafe path policy was accepted")
            assert active.read_bytes() == old_config

            policy.write_text('{"blocked_paths":["/normal"]}')
            ignore_reload = [True]
            def ignore_reload_once(expected_revision):
                if ignore_reload[0]:
                    ignore_reload[0] = False
                    APPLY.probe(config, expected_revision)
                else:
                    activate(expected_revision)
            try:
                APPLY.apply(config, validate, ignore_reload_once)
            except RuntimeError as error:
                assert "previous router was restored" in str(error)
            else:
                raise AssertionError("stale router health revision was accepted")
            assert active.read_bytes() == old_config

            fail_once = [True]
            def fail_after_reload(expected_revision):
                activate(expected_revision)
                if fail_once[0]:
                    fail_once[0] = False
                    raise RuntimeError("injected post-reload verification failure")
            try:
                APPLY.apply(config, validate, fail_after_reload)
            except RuntimeError as error:
                assert "previous router was restored" in str(error)
            else:
                raise AssertionError("injected router failure was not surfaced")
            assert active.read_bytes() == old_config
            wait_http(port, "/custom", 404)
            wait_http(port, "/normal", 200, b"normal route")
            assert not Path(str(active) + ".transaction").exists()

            journal = Path(str(active) + ".transaction")
            backup = Path(str(active) + ".rollback")
            candidate_doc = {"bots": [{"botId": "8863203143", "blockedPaths": ["/normal"]}]}
            candidate = RENDER.render(candidate_doc,
                                      config["zoneDomain"], config["worktreeRoot"], config["runRoot"],
                                      config["readyRoot"], config["listen"], config["pidFile"]).encode()
            state = json.dumps({"schema": 1, "revision": hashlib.sha256(candidate).hexdigest(),
                                "routing_revision": RENDER.routing_revision(candidate_doc),
                                "policies": {"8863203143": hashlib.sha256(b'{"blocked_paths":["/normal"]}').hexdigest()}},
                               separators=(",", ":")).encode()
            backup.write_bytes(old_config)
            backup.chmod(0o644)
            active.write_bytes(candidate)
            journal.write_text(json.dumps({"schema": 1, "oldSha256": hashlib.sha256(old_config).hexdigest(),
                                           "candidateSha256": hashlib.sha256(candidate).hexdigest(),
                                           "statusSha256": hashlib.sha256(state).hexdigest()}))
            journal.chmod(0o600)
            APPLY.recover(config, validate, activate)
            assert active.read_bytes() == old_config
            wait_http(port, "/custom", 404)
            assert not journal.exists() and not backup.exists()

            missing = Path(config["readyRoot"]) / "8973044179-public-ready"
            missing.touch(mode=0o644)
            missing.chmod(0o644)
            APPLY.apply(config, validate, activate)
            status = json.loads(Path(config["appliedPath"]).read_text())
            assert "8863203143" in status["policies"] and "8973044179" not in status["policies"]
            wait_http(port, "/custom", 200)
            wait_http(port, "/normal", 404)
            unsafe = Path(config["worktreeRoot"]) / "8973044179"
            unsafe.symlink_to(Path(config["worktreeRoot"]) / "8863203143")
            try:
                APPLY.apply(config, validate, activate)
            except ValueError:
                pass
            else:
                raise AssertionError("symlinked worktree was accepted")
            wait_http(port, "/normal", 404)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
    print("router apply, health verification, rollback and crash recovery passed")


if __name__ == "__main__":
    main()
