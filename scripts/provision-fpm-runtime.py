#!/usr/bin/env python3
"""Provision isolated filesystem and identity prerequisites for one FPM pool."""
import argparse
import fcntl
import grp
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
RUN_ROOT = Path("/run")
ROUTER = "t4panel-router"
NOLOGIN = {"/usr/sbin/nologin", "/sbin/nologin"}
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def command(name, *arguments):
    executable = shutil.which(name)
    if not executable:
        raise RuntimeError(f"required system command is missing: {name}")
    result = subprocess.run([executable, *arguments], capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or f"{name} failed").strip())


def validate_group(group_info, group, user):
    if group_info.gr_gid == 0:
        raise ValueError("tenant group cannot be privileged")
    if any(account.pw_name != user and account.pw_gid == group_info.gr_gid
           for account in pwd.getpwall()):
        raise ValueError("tenant group is shared with another account")
    for entry in grp.getgrall():
        if entry.gr_gid == group_info.gr_gid and entry.gr_name != group:
            raise ValueError("tenant group has an unexpected alias")
        if entry.gr_name == group and any(member != user for member in entry.gr_mem):
            raise ValueError("tenant group has an unexpected member")


def ensure_identity(bot):
    user, group = "t4b" + bot, "t4b" + bot
    created_group = created_user = False
    try:
        user_info = pwd.getpwnam(user)
    except KeyError:
        user_info = None
    try:
        group_info = grp.getgrnam(group)
    except KeyError:
        if user_info is not None:
            raise ValueError("tenant account exists without its dedicated group")
        command("groupadd", "--system", group)
        created_group = True
        group_info = grp.getgrnam(group)
    validate_group(group_info, group, user)
    if user_info is None:
        command("useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent",
                "--shell", "/usr/sbin/nologin", "--gid", group, user)
        created_user = True
        user_info = pwd.getpwnam(user)
    if (user_info.pw_uid == 0 or user_info.pw_gid != group_info.gr_gid
            or user_info.pw_dir != "/nonexistent" or user_info.pw_shell not in NOLOGIN):
        raise ValueError("existing tenant account does not match the isolated system identity")
    for entry in grp.getgrall():
        if user in entry.gr_mem and entry.gr_name != group:
            raise ValueError("tenant account has an unexpected supplementary group")
    return user_info, group_info, created_user, created_group


def open_root(path, allow_sticky_writable=False):
    if (not path.is_absolute() or ".." in path.parts or str(path) != str(path.resolve())):
        raise ValueError("runtime root must be an absolute normalized path")
    descriptor = os.open(path, DIRECTORY)
    info = os.fstat(descriptor)
    sticky_writable = info.st_mode & stat.S_ISVTX and allow_sticky_writable
    if (info.st_uid != 0 or (info.st_mode & 0o022 and not sticky_writable)):
        os.close(descriptor)
        raise ValueError("runtime root must be root-owned and protected")
    return descriptor


def ensure_directory(parent, name, uid, gid, mode):
    created = False
    try:
        os.mkdir(name, mode, dir_fd=parent)
        created = True
    except FileExistsError:
        pass
    descriptor = os.open(name, DIRECTORY, dir_fd=parent)
    info = os.fstat(descriptor)
    if created:
        os.fchown(descriptor, uid, gid)
        os.fchmod(descriptor, mode)
        info = os.fstat(descriptor)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != gid
            or stat.S_IMODE(info.st_mode) != mode):
        os.close(descriptor)
        raise ValueError(f"unsafe existing runtime directory: {name}")
    return descriptor, created


def ensure_file(directory, name, uid, gid, mode):
    created = False
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             mode, dir_fd=directory)
        created = True
    except FileExistsError:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    info = os.fstat(descriptor)
    if created:
        os.fchown(descriptor, uid, gid)
        os.fchmod(descriptor, mode)
        info = os.fstat(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != uid
            or info.st_gid != gid or stat.S_IMODE(info.st_mode) != mode):
        os.close(descriptor)
        raise ValueError(f"unsafe existing runtime file: {name}")
    os.close(descriptor)
    return created


def validate_drain_marker(runtime):
    try:
        descriptor = os.open("draining", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=runtime)
    except FileNotFoundError:
        return
    info = os.fstat(descriptor)
    os.close(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != 0
            or info.st_mode & 0o022):
        raise ValueError("unsafe existing drain marker")


def validate_socket_directory(directory, router_uid, router_gid):
    for name in os.listdir(directory):
        if name != "web.sock":
            raise ValueError("socket directory contains an unmanaged entry")
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != router_uid
                or info.st_gid != router_gid or stat.S_IMODE(info.st_mode) != 0o660):
            raise ValueError("existing FPM socket has unexpected type or permissions")


def provision(bot, run_root=RUN_ROOT, lock_root=Path("/run/lock")):
    if not isinstance(bot, str) or not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    root = open_root(Path(run_root))
    try:
        scheduler_root = open_root(Path(lock_root), allow_sticky_writable=True)
    except Exception:
        os.close(root)
        raise
    try:
        lock_fd = os.open(".t4panel-runtime-provision.lock",
                          os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=root)
    except Exception:
        os.close(scheduler_root)
        os.close(root)
        raise
    lock_info = os.fstat(lock_fd)
    if (not stat.S_ISREG(lock_info.st_mode) or lock_info.st_uid != 0
            or lock_info.st_nlink != 1 or stat.S_IMODE(lock_info.st_mode) != 0o600):
        os.close(lock_fd)
        os.close(root)
        os.close(scheduler_root)
        raise ValueError("unsafe runtime provision lock")
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    descriptors = [root, scheduler_root, lock_fd]
    try:
        tenant, tenant_group, created_user, created_group = ensure_identity(bot)
        scheduler_lock_created = ensure_file(
            scheduler_root, f"t4panel-{bot}-php.lock", 0, 0, 0o600)
        router = pwd.getpwnam(ROUTER)
        router_group = grp.getgrnam(ROUTER)
        if router.pw_gid != router_group.gr_gid or router.pw_uid == 0:
            raise ValueError("router account does not match its dedicated system group")
        socket_dir, socket_created = ensure_directory(
            root, "t4panel-" + bot, 0, router_group.gr_gid, 0o750)
        descriptors.append(socket_dir)
        validate_socket_directory(socket_dir, router.pw_uid, router_group.gr_gid)
        try:
            pwd.getpwnam("t4panel-agent")
        except KeyError:
            pass
        else:
            command("setfacl", "-m", "u:t4panel-agent:--x", str(Path(run_root) / ("t4panel-" + bot)))
        runtime_base, base_created = ensure_directory(root, "t4panel-runtime", 0, 0, 0o755)
        descriptors.append(runtime_base)
        runtime, runtime_created = ensure_directory(
            runtime_base, bot, 0, tenant_group.gr_gid, 0o750)
        descriptors.append(runtime)
        lock_created = ensure_file(runtime, "execution.lock", 0, tenant_group.gr_gid, 0o640)
        validate_drain_marker(runtime)
        names = set(os.listdir(runtime))
        if names - {"execution.lock", "draining"}:
            raise ValueError("runtime directory contains an unmanaged entry")
        return {"botId": bot, "user": tenant.pw_name,
                "created": {"user": created_user, "group": created_group,
                            "socketDirectory": socket_created,
                            "runtimeRoot": base_created, "runtimeDirectory": runtime_created,
                            "executionLock": lock_created,
                            "schedulerLock": scheduler_lock_created}}
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    parser.add_argument("--create-worktree", action="store_true",
                        help="also provision the private non-bare Git tree for a fresh tenant")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("runtime provisioning must run as root")
    try:
        result = provision(args.bot_id)
        if args.create_worktree:
            helper = Path(__file__).with_name("provision-tenant-worktree.py")
            output = subprocess.check_output([sys.executable, str(helper), args.bot_id], text=True)
            result["worktree"] = json.loads(output)
        print(json.dumps(result, separators=(",", ":")))
    except Exception as error:
        print(f"t4panel FPM runtime provision: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
