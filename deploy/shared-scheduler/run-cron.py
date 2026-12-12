#!/usr/bin/python3
"""Root-owned per-tenant CLI supervisor for the shared scheduler."""
import fcntl
import grp
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys

import t4panel_scheduler_entrypoint as entrypoint
import t4panel_scheduler_cgroup as cgroup
import t4panel_scheduler_cli as cli
import t4panel_scheduler_external as external
import t4panel_scheduler_output as output


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
VERSIONS = ("7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6")
LOCK_ROOT = Path("/run/lock")
WORKTREE_ROOT = Path("/t4panel")
RUNTIME_ROOT = Path("/run/t4panel-runtime")
PHP_CONFIG_ROOT = Path("/etc/t4panel/php-fpm")
BOOTSTRAP = Path("/opt/t4panel/runtime/php/bootstrap.php")
LIFECYCLE_GUARD = Path("/usr/local/libexec/t4panel/check-t4panel-lifecycle.py")
OWNER_GUARD = Path("/usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py")


def safe_directory(path, owner=0, group=None, exact_mode=None, allow_group_write=False):
    info = path.lstat()
    forbidden = 0o007 if allow_group_write else 0o022
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != owner
            or (group is not None and info.st_gid != group)
            or (exact_mode is not None and stat.S_IMODE(info.st_mode) != exact_mode)
            or info.st_mode & forbidden or os.path.realpath(path) != str(path)):
        raise ValueError(f"unsafe directory: {path}")
    return info


def safe_lock_directory(path):
    info = path.lstat()
    mode = stat.S_IMODE(info.st_mode)
    sticky_writable = mode & 0o022 and mode & stat.S_ISVTX
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or os.path.realpath(path) != str(path)
            or (mode & 0o022 and not sticky_writable)):
        raise ValueError(f"unsafe lock directory: {path}")
    return info


def secure_root_file(path, limit=65536):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(descriptor)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or info.st_size > limit or info.st_mode & 0o022):
            raise ValueError(f"unsafe root file: {path}")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            return source.read(limit + 1)
    finally:
        os.close(descriptor)


def tenant_identity(bot):
    name = "t4b" + bot
    account, group = pwd.getpwnam(name), grp.getgrnam(name)
    if (account.pw_uid == 0 or account.pw_gid != group.gr_gid
            or account.pw_dir != "/nonexistent"
            or account.pw_shell not in ("/usr/sbin/nologin", "/sbin/nologin")):
        raise ValueError("tenant system identity is unsafe")
    for entry in grp.getgrall():
        if ((name in entry.gr_mem and entry.gr_gid != group.gr_gid)
                or (entry.gr_gid == group.gr_gid and entry.gr_name != name)):
            raise ValueError("tenant has an unexpected supplementary group")
    if any(account.pw_name != name and account.pw_gid == group.gr_gid
           for account in pwd.getpwall()):
        raise ValueError("tenant group is shared with another account")
    return name, account.pw_uid, group.gr_gid


def worktree(bot, uid, gid):
    safe_directory(WORKTREE_ROOT)
    tree = WORKTREE_ROOT / bot
    safe_directory(tree, owner=uid, group=gid, allow_group_write=True)
    script = entrypoint.resolve(tree, entrypoint.read(bot), uid, gid)
    return tree, script


def acquire_lock(bot):
    safe_lock_directory(LOCK_ROOT)
    path = LOCK_ROOT / f"t4panel-{bot}-php.lock"
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(descriptor)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600):
        os.close(descriptor)
        raise ValueError("tenant PHP lock must be root-only mode 0600")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor
    except BlockingIOError:
        os.close(descriptor)
        return None


def is_draining(bot, gid):
    safe_directory(RUNTIME_ROOT)
    runtime = RUNTIME_ROOT / bot
    safe_directory(runtime, group=gid, exact_mode=0o750)
    marker = runtime / "draining"
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & 0o022):
        raise ValueError("unsafe tenant drain marker")
    return True


def lifecycle_allows(bot):
    result = subprocess.run([str(LIFECYCLE_GUARD), bot], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                            close_fds=True, check=False)
    if result.returncode == 75:
        return False
    if result.returncode:
        raise ValueError("cannot verify tenant lifecycle state")
    return True


def ownership_allows(bot):
    result = subprocess.run([str(OWNER_GUARD), bot, "shared"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                            close_fds=True, check=False)
    if result.returncode == 75:
        return False
    if result.returncode:
        raise ValueError("cannot verify scheduler ownership")
    return True


def php_version(bot):
    safe_directory(PHP_CONFIG_ROOT)
    found = []
    for version in VERSIONS:
        pools = PHP_CONFIG_ROOT / version / "pools"
        pool = pools / f"{bot}.conf"
        try:
            pool.lstat()
        except FileNotFoundError:
            continue
        safe_directory(PHP_CONFIG_ROOT / version)
        safe_directory(pools)
        header = secure_root_file(pool, 65536).splitlines()[:1]
        if header != [f"; Generated for PHP {version}".encode()]:
            raise ValueError("active PHP-FPM pool version is invalid")
        found.append(version)
    if len(found) != 1:
        raise ValueError("tenant must have exactly one active PHP-FPM pool")
    return found[0]


def php_paths(version):
    if version == "8.2":
        return ("/usr/bin/php8.2", "/etc/php/8.2/cli/php.ini", "/etc/php/8.2/cli/conf.d")
    root = Path("/opt/t4panel/php") / version
    return (str(root / "usr/bin" / f"php{version}"),
            str(root / "config/php.ini"), str(root / "config/conf.d"))


def execute(bot, tree, script, runtime, user, version, group=None):
    php, phprc, scan = php_paths(version)
    binary = os.stat(php)
    if (not stat.S_ISREG(binary.st_mode) or binary.st_uid != 0
            or binary.st_mode & 0o022 or not os.access(php, os.X_OK)):
        raise ValueError(f"selected PHP CLI {version} is unavailable")
    bootstrap = secure_root_file(BOOTSTRAP)
    if not bootstrap:
        raise ValueError("managed PHP bootstrap is empty")
    bin_dir, inherited_scan = cli.prepare(version, php, BOOTSTRAP)
    env = [f"PATH={bin_dir}:/usr/bin:/bin", f"PHPRC={phprc}",
           f"PHP_INI_SCAN_DIR={scan}:{inherited_scan}",
           f"BOTSAZ_INSTANCE_DIR={tree}", f"BOTSAZ_RELEASE_DIR={tree}",
           "BOTSAZ_TENANT_ROOT=/t4panel", "BOTSAZ_LOCAL_TELEGRAM=1",
           "T4PANEL_SCHEDULER=1", f"T4PANEL_BOT_ID={bot}",
           "T4PANEL_TENANT_ROOT=/t4panel", f"T4PANEL_BOT_ROOT={tree}",
           "T4PANEL_RUNTIME_ROOT=/run/t4panel-runtime", f"T4PANEL_RUNTIME_DIR={runtime}",
           "T4PANEL_LIFECYCLE_STATE_ROOT=/var/lib/t4panel-lifecycle"]
    command = ["/usr/sbin/runuser", "--user", user, "--", "/usr/bin/env", "-i", *env,
               php, "-d", "opcache.enable_cli=0", "-d",
               "memory_limit=128M", "-d",
               "pdo_mysql.default_socket=/run/mysqld/mysqld.sock", "-d",
               "mysqli.default_socket=/run/mysqld/mysqld.sock", "-d",
               f"auto_prepend_file={BOOTSTRAP}", str(script)]
    if group is not None:
        # A tracked cgroup ensures the supervisor retains the capture until all
        # descendants have exited. Untracked runs keep their original streams.
        with output.capture(bot):
            return cgroup.execute(command, group, cwd=tree)
    return subprocess.run(command, cwd=tree, stdin=subprocess.DEVNULL,
                          close_fds=True, check=False).returncode


def validate(bot):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    user, uid, gid = tenant_identity(bot)
    tree, script = worktree(bot, uid, gid)
    safe_directory(RUNTIME_ROOT)
    safe_directory(RUNTIME_ROOT / bot, group=gid, exact_mode=0o750)
    version = php_version(bot)
    php, _, _ = php_paths(version)
    binary = os.stat(php)
    if (not stat.S_ISREG(binary.st_mode) or binary.st_uid != 0
            or binary.st_mode & 0o022 or not os.access(php, os.X_OK)):
        raise ValueError(f"selected PHP CLI {version} is unavailable")
    if not secure_root_file(BOOTSTRAP):
        raise ValueError("managed PHP bootstrap is empty")
    return {"botId": bot, "phpVersion": version, "entrypoint": str(script)}


def run(bot):
    if not isinstance(bot, str) or BOT_ID.fullmatch(bot) is None:
        raise ValueError("invalid bot ID")
    descriptor = acquire_lock(bot)
    if descriptor is None:
        return 75
    group = None
    try:
        configured = validate(bot)
        user, _, gid = tenant_identity(bot)
        tree, script = WORKTREE_ROOT / bot, Path(configured["entrypoint"])
        runtime = RUNTIME_ROOT / bot
        if is_draining(bot, gid) or not lifecycle_allows(bot) or not ownership_allows(bot):
            return 75
        if cgroup.enabled():
            # A preflight at roster enable is not enough if Botsaz is started
            # later. This check is conservative, not an atomic handoff fence.
            external.require_botsaz_absent()
            group = cgroup.prepare(bot)
            if group is None:
                return 75
        return execute(bot, tree, script, runtime, user, configured["phpVersion"], group)
    finally:
        try:
            if group is not None:
                cgroup.retire(group)
        finally:
            os.close(descriptor)


def main():
    if os.geteuid() != 0 or len(sys.argv) not in (2, 3):
        print("t4panel cron supervisor requires root and one bot ID", file=sys.stderr)
        return 74
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--check":
            print(json.dumps(validate(sys.argv[2]), separators=(",", ":")))
            return 0
        if len(sys.argv) != 2:
            raise ValueError("invalid supervisor arguments")
        return run(sys.argv[1])
    except Exception as error:
        print(f"t4panel cron supervisor: {error}", file=sys.stderr)
        return 74


if __name__ == "__main__":
    raise SystemExit(main())
