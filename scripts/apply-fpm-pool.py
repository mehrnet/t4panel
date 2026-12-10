#!/usr/bin/env python3
"""Stage and validate one bot pool in a shared PHP-FPM version config."""
import argparse
import fcntl
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile


CONFIG_ROOT = Path("/etc/t4panel/php-fpm")
LOG_ROOT = Path("/var/log/t4panel")
RENDERER = Path(__file__).with_name("render-fpm-pool.py")
SPEC = importlib.util.spec_from_file_location("t4panel_pool_renderer", RENDERER)
POOL = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POOL)


def secure_directory(path):
    path.mkdir(mode=0o755, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("PHP-FPM configuration directories must be root-owned and protected")


def read_protected(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("existing PHP-FPM config must be a protected root-owned file")
    return path.read_bytes()


def atomic_write(path, content, mode=0o644):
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


def prepare_log_file(path, group_id, mode):
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT |
                         os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_gid not in (0, group_id) or info.st_mode & 0o007):
            raise ValueError("PHP-FPM log files must be protected root-owned regular files")
        os.fchown(descriptor, 0, group_id)
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def prepare_bot_logs(logs, bot):
    group_id = grp.getgrnam("t4b" + bot).gr_gid
    directory = logs / bot
    directory.mkdir(mode=0o750, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("bot PHP-FPM log directory must be protected and root-owned")
    os.chown(directory, 0, group_id)
    os.chmod(directory, 0o750)
    for name in ("access.log", "php-error.log"):
        prepare_log_file(directory / name, group_id, 0o660)
    try:
        pwd.getpwnam("t4panel-agent")
    except KeyError:
        return
    for path, permissions in ((directory, "--x"), (directory / "php-error.log", "r--")):
        result = subprocess.run(["setfacl", "-m", "u:t4panel-agent:" + permissions, str(path)],
                                capture_output=True, timeout=10, check=False)
        if result.returncode:
            raise RuntimeError("could not grant the agent read-only PHP error-log access")


def php_fpm_binary(version):
    if version == "8.2":
        return Path("/usr/sbin/php-fpm8.2")
    return Path(f"/opt/t4panel/php/{version}/usr/sbin/php-fpm{version}")


def master_config(version, pools, logs):
    return ("[global]\ndaemonize = no\n"
            f"error_log = {logs}/php-fpm-{version}.log\n"
            f"pid = {logs}/php-fpm-{version}.pid\n"
            f"include = {pools}/*.conf\n").encode()


def validate(binary, config):
    result = subprocess.run([str(binary), "-t", "-y", str(config)],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "FPM config rejected").strip())


def apply(bot, version, config_root=CONFIG_ROOT, binary=None, log_root=LOG_ROOT,
          worktree_root="/t4panel", run_root="/run",
          runtime_root="/run/t4panel-runtime",
          bootstrap="/opt/t4panel/runtime/php/bootstrap.php"):
    POOL.render(bot, version)
    root = Path(config_root)
    logs = Path(log_root)
    secure_directory(root)
    secure_directory(logs)
    lock_path = root / ".apply.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "r+b") as lock:
        info = os.fstat(lock.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            raise ValueError("unsafe PHP-FPM config lock")
        fcntl.flock(lock, fcntl.LOCK_EX)
        version_root, pools = root / version, root / version / "pools"
        secure_directory(version_root)
        secure_directory(pools)
        for other in POOL.VERSIONS - {version}:
            other_pool = root / other / "pools" / f"{bot}.conf"
            if other_pool.exists() or other_pool.is_symlink():
                raise ValueError("bot already has a pool in another PHP version; coordinated switching is required")
        pool_path, master_path = pools / f"{bot}.conf", version_root / "fpm.conf"
        previous_pool, previous_master = read_protected(pool_path), read_protected(master_path)
        previous_mode = stat.S_IMODE(pool_path.lstat().st_mode) if previous_pool is not None else 0o644
        prepare_log_file(logs / f"php-fpm-{version}.log", 0, 0o640)
        prepare_bot_logs(logs, bot)
        desired_master = master_config(version, pools, logs)
        if previous_master not in (None, desired_master):
            raise ValueError("existing PHP-FPM master config differs from the managed template")
        if previous_master is None:
            atomic_write(master_path, desired_master)
        desired_pool = POOL.render(bot, version, str(worktree_root), str(run_root),
                                   str(logs), str(runtime_root), str(bootstrap)).encode()
        if previous_pool == desired_pool:
            validate(binary or php_fpm_binary(version), master_path)
            return {"botId": bot, "phpVersion": version, "changed": False, "active": False}
        try:
            atomic_write(pool_path, desired_pool)
            validate(binary or php_fpm_binary(version), master_path)
        except Exception:
            if previous_pool is None:
                pool_path.unlink(missing_ok=True)
            else:
                atomic_write(pool_path, previous_pool, previous_mode)
            raise
        return {"botId": bot, "phpVersion": version, "changed": True, "active": False}


def main():
    if os.geteuid() != 0:
        raise SystemExit("PHP-FPM pool apply must run as root")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    parser.add_argument("php_version")
    args = parser.parse_args()
    print(json.dumps(apply(args.bot_id, args.php_version), separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"t4panel PHP-FPM pool apply: {error}", file=sys.stderr)
        raise SystemExit(1)
