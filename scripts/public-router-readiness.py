#!/usr/bin/env python3
"""Safely publish or withdraw a bot route after checking its local PHP socket."""
import argparse
import fcntl
import grp
import importlib.util
import json
import os
import pwd
import re
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path


CONFIG = Path("/etc/t4panel-router/router.json")
APPLY_SERVICE = "t4panel-router-apply.service"
BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
MAX_STATUS = 1024 * 1024


def load_inventory():
    path = Path(__file__).with_name("router-policy-inventory.py")
    spec = importlib.util.spec_from_file_location("t4panel_readiness_inventory", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def marker_mode(directory_fd, name):
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
    except FileNotFoundError:
        return None
    try:
        metadata = os.fstat(descriptor)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
                or metadata.st_nlink != 1 or metadata.st_mode & 0o022):
            raise ValueError("unsafe readiness marker")
    finally:
        os.close(descriptor)
    return stat.S_IMODE(metadata.st_mode)


def write_marker(directory_fd, name, bot):
    temporary = f".{name}.{os.getpid()}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o644, dir_fd=directory_fd)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            # Nginx opens this non-secret marker when disable_symlinks is on.
            os.fchmod(output.fileno(), 0o644)
            json.dump({"schema": 1, "botId": bot}, output, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.rename(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
        os.fsync(directory_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory_fd)
        except FileNotFoundError:
            pass


def remove_marker(directory_fd, name):
    if marker_mode(directory_fd, name) is not None:
        os.unlink(name, dir_fd=directory_fd)
        os.fsync(directory_fd)


def verify_runtime(config, bot):
    inventory = load_inventory()
    router = pwd.getpwnam('t4panel-router')
    router_group = grp.getgrnam('t4panel-router')
    if router.pw_uid == 0 or router.pw_gid != router_group.gr_gid:
        raise ValueError('invalid router identity')
    tree_fd = inventory.secure_directory(Path(config["worktreeRoot"]))
    runtime_fd = -1
    try:
        tree = os.open(bot, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=tree_fd)
        os.close(tree)
        runtime_directory = Path(config["runRoot"]) / f"t4panel-{bot}"
        runtime_fd = os.open(runtime_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        directory_info = os.fstat(runtime_fd)
        if (directory_info.st_uid != 0 or directory_info.st_gid != router_group.gr_gid
                or stat.S_IMODE(directory_info.st_mode) != 0o750):
            raise ValueError("bot runtime directory has unexpected ownership or mode")
        socket_info = os.stat("web.sock", dir_fd=runtime_fd, follow_symlinks=False)
        if (not stat.S_ISSOCK(socket_info.st_mode) or socket_info.st_uid != router.pw_uid
                or socket_info.st_gid != router_group.gr_gid or stat.S_IMODE(socket_info.st_mode) != 0o660):
            raise ValueError("bot PHP-FPM socket is missing or has unexpected ownership or mode")
        endpoint = runtime_directory / "web.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(2)
            probe.connect(str(endpoint))
    finally:
        if runtime_fd >= 0:
            os.close(runtime_fd)
        os.close(tree_fd)


def run_apply(command=subprocess.run):
    result = command(["systemctl", "start", APPLY_SERVICE], capture_output=True,
                     text=True, timeout=75, check=False)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "router apply failed").strip())


def applied_state(config, bot):
    path = Path(config["appliedPath"])
    metadata = path.lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
            or metadata.st_nlink != 1 or metadata.st_mode & 0o022
            or metadata.st_size > MAX_STATUS):
        raise ValueError("unsafe applied router status")
    document = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(document, dict) or document.get("schema") != 1
            or not isinstance(document.get("policies"), dict)):
        raise ValueError("invalid applied router status")
    return bot in document["policies"]


def apply_until_confirmed(config, bot, enabled, apply):
    # systemd can coalesce a start with an older path-triggered apply that
    # already read the previous marker. Request another apply in that case.
    deadline = time.monotonic() + 5
    while True:
        apply()
        if applied_state(config, bot) == enabled:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("router apply did not confirm the requested bot state")
        time.sleep(0.05)


def set_readiness(action, bot, config, apply=run_apply):
    if (action not in ("enable", "disable") or not BOT_ID.fullmatch(bot)
            or os.geteuid() != 0):
        raise ValueError("expected enable or disable and a numeric bot ID")
    inventory = load_inventory()
    lock_path = Path(config["appliedPath"]).with_name("readiness.lock")
    lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_directory_fd = inventory.secure_directory(lock_path.parent)
    os.close(lock_directory_fd)
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        metadata = os.fstat(lock_fd)
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0
                or metadata.st_nlink != 1 or metadata.st_mode & 0o077):
            raise ValueError("unsafe router readiness lock")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        ready_fd = inventory.secure_directory(Path(config["readyRoot"]))
        name = f"{bot}-public-ready"
        try:
            mode = marker_mode(ready_fd, name)
            previous = mode is not None
            if action == "enable":
                verify_runtime(config, bot)
            try:
                if action == "enable" and mode != 0o644:
                    write_marker(ready_fd, name, bot)
                elif action == "disable" and previous:
                    remove_marker(ready_fd, name)
                apply_until_confirmed(config, bot, action == "enable", apply)
            except Exception as failure:
                try:
                    if previous:
                        write_marker(ready_fd, name, bot)
                    else:
                        remove_marker(ready_fd, name)
                    apply_until_confirmed(config, bot, previous, apply)
                except Exception as rollback:
                    raise RuntimeError(
                        f"readiness change failed ({failure}); rollback failed ({rollback})"
                    ) from failure
                raise
        finally:
            os.close(ready_fd)
    finally:
        os.close(lock_fd)


def main():
    if os.geteuid() != 0:
        raise SystemExit("public router readiness must run as root")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "disable"))
    parser.add_argument("bot_id")
    args = parser.parse_args()
    config = load_inventory().checked_config(CONFIG)
    set_readiness(args.action, args.bot_id, config)
    print(f"public route {args.action}d for bot {args.bot_id}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"t4panel public readiness: {error}", file=sys.stderr)
        raise SystemExit(1)
