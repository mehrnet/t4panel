#!/usr/bin/env python3
"""Apply saved t4panel route policies through a validated Nginx reload."""
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen


CONFIG = Path("/etc/t4panel-router/router.json")
INVENTORY = Path(__file__).with_name("router-policy-inventory.py")
MAX_RENDERED_RULES = 32_000
MAX_CONFIG_BYTES = 8 * 1024 * 1024


def load_inventory():
    spec = importlib.util.spec_from_file_location("t4panel_policy_inventory", INVENTORY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def atomic_write(path, content, mode):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def command(args):
    result = subprocess.run(args, text=True, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "command failed").strip())


def probe(config, expected_revision):
    host, port = config["listen"].rsplit(":", 1)
    request = Request(f"http://{host}:{port}/_t4panel_router_health",
                     headers={"Host": "t4panel-router.invalid"})
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            with urlopen(request, timeout=0.5) as response:
                expected = f"t4panel-router-ok:{expected_revision}".encode()
                if response.status == 200 and response.read() == expected:
                    return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("router health probe failed")


def activate(config, expected_revision):
    command(["systemctl", "reload-or-restart", config["serviceName"]])
    probe(config, expected_revision)


def remove_transaction_files(journal, backup):
    for path in (journal, backup):
        Path(path).unlink(missing_ok=True)
    directory = os.open(Path(journal).parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def recover(config, validate, activate_router):
    active = Path(config["configPath"])
    journal, backup = Path(str(active) + ".transaction"), Path(str(active) + ".rollback")
    try:
        metadata = journal.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
        raise ValueError("unsafe router transaction journal")
    transaction = json.loads(journal.read_text())
    if set(transaction) != {"schema", "oldSha256", "candidateSha256", "statusSha256"} or transaction["schema"] != 1:
        raise ValueError("invalid router transaction journal")
    backup_meta = backup.lstat()
    if not stat.S_ISREG(backup_meta.st_mode) or backup_meta.st_uid != 0 or backup_meta.st_mode & 0o022:
        raise ValueError("unsafe router rollback file")
    old = backup.read_bytes()
    if hashlib.sha256(old).hexdigest() != transaction["oldSha256"]:
        raise ValueError("router rollback file does not match its journal")
    current = active.read_bytes()
    status_path = Path(config["appliedPath"])
    status = status_path.read_bytes() if status_path.exists() else b""
    committed = (hashlib.sha256(current).hexdigest() == transaction["candidateSha256"]
                 and hashlib.sha256(status).hexdigest() == transaction["statusSha256"])
    if not committed:
        match = re.search(rb"t4panel-router-ok:([a-f0-9]{64})", old)
        if not match:
            raise ValueError("rollback config has no verifiable router revision")
        old_revision = match.group(1).decode()
        descriptor, candidate = tempfile.mkstemp(prefix=".nginx-rollback.", dir=active.parent)
        os.close(descriptor)
        candidate = Path(candidate)
        try:
            atomic_write(candidate, old, 0o644)
            validate(candidate)
            atomic_write(active, old, 0o644)
            activate_router(old_revision)
        finally:
            candidate.unlink(missing_ok=True)
    remove_transaction_files(journal, backup)


def apply(config, validate=None, activate_router=None):
    inventory_module = load_inventory()
    module = inventory_module.load_renderer()
    active = Path(config["configPath"])
    for directory in (active.parent, Path(config["appliedPath"]).parent):
        descriptor = inventory_module.secure_directory(directory)
        os.close(descriptor)
    validate = validate or (lambda path: command([
        config["nginxPath"], "-t", "-p", config["runRoot"].rstrip("/") + "/", "-c", str(path)
    ]))
    activate_router = activate_router or (lambda revision: activate(config, revision))
    recover(config, validate, activate_router)
    document, revisions = inventory_module.inventory(module, config)
    if sum(len(bot["blockedPaths"]) for bot in document["bots"]) > MAX_RENDERED_RULES:
        raise ValueError("total public route rules exceed the zone limit")
    route_revision = module.routing_revision(document)
    content = module.render(document, config["zoneDomain"], config["worktreeRoot"],
                            config["runRoot"], config["readyRoot"], config["listen"], config["pidFile"]).encode()
    if len(content) > MAX_CONFIG_BYTES:
        raise ValueError("generated router config exceeds the zone size limit")
    active_meta = active.lstat()
    if not stat.S_ISREG(active_meta.st_mode) or active_meta.st_uid != 0 or active_meta.st_mode & 0o022:
        raise ValueError("active router config must be a protected root-owned regular file")
    old = active.read_bytes()
    backup, journal = Path(str(active) + ".rollback"), Path(str(active) + ".transaction")
    state = json.dumps({"schema": 1, "revision": hashlib.sha256(content).hexdigest(),
                        "routing_revision": route_revision,
                        "policies": revisions}, separators=(",", ":")).encode()
    transaction = json.dumps({"schema": 1, "oldSha256": hashlib.sha256(old).hexdigest(),
                              "candidateSha256": hashlib.sha256(content).hexdigest(),
                              "statusSha256": hashlib.sha256(state).hexdigest()}, separators=(",", ":")).encode()
    descriptor, candidate = tempfile.mkstemp(prefix=".nginx-candidate.", dir=active.parent)
    os.close(descriptor)
    candidate = Path(candidate)
    try:
        atomic_write(candidate, content, 0o644)
        validate(candidate)
        atomic_write(backup, old, 0o644)
        atomic_write(journal, transaction, 0o600)
        try:
            atomic_write(active, content, 0o644)
            activate_router(route_revision)
            atomic_write(config["appliedPath"], state, 0o640)
        except Exception as failure:
            try:
                recover(config, validate, activate_router)
            except Exception as rollback:
                raise RuntimeError(f"apply failed ({failure}); router rollback failed ({rollback})") from failure
            raise RuntimeError(f"apply failed and previous router was restored: {failure}") from failure
        remove_transaction_files(journal, backup)
    finally:
        candidate.unlink(missing_ok=True)


def main():
    if os.geteuid() != 0:
        raise SystemExit("router apply must run as root")
    config = load_inventory().checked_config(CONFIG)
    lock_path = Path(config["lockPath"])
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        apply(config)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"t4panel router apply: {error}", file=sys.stderr)
        raise SystemExit(1)
