#!/usr/bin/env python3
"""Transactionally reconcile one drained bot pool in shared PHP-FPM masters."""
import argparse
import base64
import fcntl
import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import time

import t4panel_fastcgi


CONFIG_ROOT = Path("/etc/t4panel/php-fpm")
LOG_ROOT = Path("/var/log/t4panel")
RUN_ROOT = Path("/run")
WORKTREE_ROOT = Path("/t4panel")
BOOTSTRAP = Path("/opt/t4panel/runtime/php/bootstrap.php")
POOL_SPEC = importlib.util.spec_from_file_location(
    "t4panel_reconcile_pool", Path(__file__).with_name("render-fpm-pool.py"))
POOL = importlib.util.module_from_spec(POOL_SPEC)
POOL_SPEC.loader.exec_module(POOL)
APPLY_SPEC = importlib.util.spec_from_file_location(
    "t4panel_reconcile_apply", Path(__file__).with_name("apply-fpm-pool.py"))
APPLY = importlib.util.module_from_spec(APPLY_SPEC)
APPLY_SPEC.loader.exec_module(APPLY)
BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
MAX_FILE = 64 * 1024
MAX_JOURNAL = 256 * 1024


def _root_directory(path, mode=None):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or path != Path(path.resolve()):
        raise ValueError("managed directory must be an absolute normalized path")
    path.mkdir(mode=mode or 0o755, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
            or (mode is not None and stat.S_IMODE(info.st_mode) != mode)):
        raise ValueError(f"unsafe managed directory: {path}")
    return path


def _read_root_file(path, limit=MAX_FILE):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & 0o022 or info.st_size > limit):
        raise ValueError(f"unsafe managed file: {path}")
    return path.read_bytes()


def _atomic(path, content, mode=0o644):
    APPLY.atomic_write(path, content, mode)


def _unlink_managed(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or info.st_mode & 0o022):
        raise ValueError(f"refusing to remove unsafe managed file: {path}")
    path.unlink()
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _directory(root, relative):
    current = root
    for component in Path(relative).parts:
        current = current / component
        try:
            current.lstat()
        except FileNotFoundError:
            continue
        APPLY.secure_directory(current)
    return current


def _ensure_directory(root, relative):
    current = root
    for component in Path(relative).parts:
        current = current / component
        try:
            current.mkdir(mode=0o755)
        except FileExistsError:
            pass
        APPLY.secure_directory(current)
    return current


def _paths(root, version, bot):
    version_root = _directory(root, version)
    pools = _directory(root, f"{version}/pools")
    return version_root / "fpm.conf", pools / f"{bot}.conf"


def _pool_versions(root, bot):
    found = {}
    for version in sorted(POOL.VERSIONS):
        _, pool_path = _paths(root, version, bot)
        content = _read_root_file(pool_path)
        if content is not None:
            found[version] = content
    if len(found) > 1:
        raise ValueError("bot has pool files in multiple PHP versions")
    return found


def current_version(bot, config_root=CONFIG_ROOT):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    found = _pool_versions(_root_directory(config_root), bot)
    return next(iter(found), None)


def _runtime_lock(bot, run_root):
    runtime = Path(run_root) / "t4panel-runtime" / bot
    account = pwd.getpwnam("t4b" + bot)
    group = grp.getgrnam("t4b" + bot)
    runtime_info = runtime.lstat()
    if (not stat.S_ISDIR(runtime_info.st_mode) or runtime_info.st_uid != 0
            or runtime_info.st_gid != group.gr_gid
            or stat.S_IMODE(runtime_info.st_mode) != 0o750
            or account.pw_gid != group.gr_gid or account.pw_uid == 0):
        raise ValueError("bot runtime directory is not safely provisioned")
    marker = runtime / "draining"
    try:
        marker_info = marker.lstat()
    except FileNotFoundError as error:
        raise ValueError("FPM pool reconciliation requires a root-owned drain marker") from error
    if (not stat.S_ISREG(marker_info.st_mode) or marker_info.st_uid != 0
            or marker_info.st_nlink != 1 or marker_info.st_mode & 0o022):
        raise ValueError("FPM pool reconciliation requires a root-owned drain marker")
    path = runtime / "execution.lock"
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != group.gr_gid
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640):
        os.close(fd)
        raise ValueError("unsafe bot execution lock")
    deadline = time.monotonic() + 30
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if time.monotonic() >= deadline:
                os.close(fd)
                raise RuntimeError("bot executions did not drain before timeout")
            time.sleep(0.05)


def _journal_directory(root):
    path = root / ".transactions"
    if not path.exists() and not path.is_symlink():
        path.mkdir(mode=0o700)
        os.chmod(path, 0o700)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("unsafe FPM transaction directory")
    return path


def _lock_config(root):
    path = root / ".reconcile.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) != 0o600):
        os.close(fd)
        raise ValueError("unsafe FPM reconciliation lock")
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _file_key(relative, bot):
    match = re.fullmatch(r"(7\.4|8\.[1-6])/(fpm\.conf|pools/[1-9][0-9]{0,19}\.conf)", relative)
    if not match or (match.group(2).startswith("pools/")
                     and match.group(2) != f"pools/{bot}.conf"):
        raise ValueError("invalid path in FPM transaction journal")
    return relative


def _encode_before(files):
    return [{"path": name, "before": None if data is None else
             base64.b64encode(data).decode("ascii")} for name, data in sorted(files.items())]


def _journal_write(path, document):
    content = json.dumps(document, separators=(",", ":")).encode()
    if len(content) > MAX_JOURNAL:
        raise ValueError("FPM transaction journal exceeds its size limit")
    _atomic(path, content, 0o600)


def _journal_read(path, expected_bot=None):
    raw = _read_root_file(path, MAX_JOURNAL)
    if raw is None:
        return None
    document = json.loads(raw)
    if (not isinstance(document, dict)
            or set(document) != {"schema", "botId", "oldVersion", "targetVersion", "files"}
            or document["schema"] != 1 or not BOT_ID.fullmatch(document["botId"])
            or (expected_bot and document["botId"] != expected_bot)
            or document["targetVersion"] not in POOL.VERSIONS
            or (document["oldVersion"] is not None
                and document["oldVersion"] not in POOL.VERSIONS)
            or not isinstance(document["files"], list) or len(document["files"]) > 4):
        raise ValueError("invalid FPM transaction journal")
    seen = set()
    for entry in document["files"]:
        if not isinstance(entry, dict) or set(entry) != {"path", "before"}:
            raise ValueError("invalid FPM transaction journal entry")
        name = _file_key(entry["path"], document["botId"])
        if name in seen:
            raise ValueError("duplicate FPM transaction journal entry")
        seen.add(name)
        if entry["before"] is not None:
            try:
                data = base64.b64decode(entry["before"], validate=True)
            except (TypeError, ValueError) as error:
                raise ValueError("invalid FPM transaction file backup") from error
            if len(data) > MAX_FILE:
                raise ValueError("FPM transaction file backup is too large")
    return document


def _restore_files(root, document):
    bot = document["botId"]
    for entry in document["files"]:
        relative = _file_key(entry["path"], bot)
        path = root / relative
        parent_relative = str(Path(relative).parent)
        _ensure_directory(root, parent_relative)
        before = entry["before"]
        if before is None:
            _unlink_managed(path)
        else:
            _atomic(path, base64.b64decode(before, validate=True), 0o644)


def _has_pools(root, version):
    pools = _directory(root, f"{version}/pools")
    if not pools.exists():
        return False
    found = False
    for path in pools.glob("*.conf"):
        _read_root_file(path)
        found = True
    return found


def _systemd_sync(version, running):
    unit = f"t4panel-php-fpm@{version}.service"
    active = subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 0
    action = "start" if running and not active else "reload" if running else "stop" if active else None
    if action:
        result = subprocess.run(["systemctl", action, unit], capture_output=True,
                                text=True, timeout=120, check=False)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout or
                                f"could not {action} {unit}").strip())
    if running and subprocess.run(["systemctl", "is-active", "--quiet", unit],
                                  check=False).returncode:
        raise RuntimeError(f"shared PHP-FPM master is not active: {unit}")


def _wait_socket_absent(path, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(info.st_mode):
            raise ValueError("bot FastCGI socket path was replaced by a non-socket")
        time.sleep(0.05)
    raise RuntimeError("previous PHP-FPM pool did not release its bot socket")


def _probe(bot, version, run_root, attempts=50):
    socket_path = Path(run_root) / f"t4panel-{bot}" / "web.sock"
    expected = f"t4panel-pong-{bot}-php-{version}".encode()
    last = None
    for _ in range(attempts):
        try:
            response = t4panel_fastcgi.request(socket_path, "/_t4panel-ping", timeout=1)
            if expected in response:
                return
            last = response
        except OSError as error:
            last = error
        time.sleep(0.1)
    raise RuntimeError(f"FastCGI health probe failed for bot {bot}, PHP {version}: {last!r}")


def _validate(version, root, binary):
    master = _directory(root, version) / "fpm.conf"
    if _read_root_file(master) is None:
        raise ValueError("shared PHP-FPM master config is missing")
    APPLY.validate(binary or APPLY.php_fpm_binary(version), master)


def _sync_version(version, root, control):
    control(version, _has_pools(root, version))


def _affected(document):
    versions = {document["targetVersion"]}
    if document["oldVersion"]:
        versions.add(document["oldVersion"])
    return versions


def _rollback(document, root, journal, control, probe, run_root, binary_for,
              validator=None, offline=False):
    _restore_files(root, document)
    for version in sorted(_affected(document)):
        master, _ = _paths(root, version, document["botId"])
        if _has_pools(root, version):
            if _read_root_file(master) is None:
                raise ValueError(f"shared PHP-FPM master config is missing for PHP {version}")
            if validator:
                validator(version, root, binary_for(version))
            else:
                _validate(version, root, binary_for(version))
    if not offline:
        target = document["targetVersion"]
        old = document["oldVersion"]
        if old and old != target:
            _sync_version(target, root, control)
            _wait_socket_absent(Path(run_root) / f"t4panel-{document['botId']}" / "web.sock")
            _sync_version(old, root, control)
        else:
            _sync_version(target, root, control)
            if old is None:
                _wait_socket_absent(
                    Path(run_root) / f"t4panel-{document['botId']}" / "web.sock")
        if old:
            probe(document["botId"], old, run_root)
    _unlink_managed(journal)


def _recover_one(bot, root, journal_dir, control, run_root, binary_for,
                 validator=None, probe=None, offline=False):
    journal = journal_dir / f"{bot}.json"
    document = _journal_read(journal, bot)
    if document is None:
        return False
    if offline:
        for version in _affected(document):
            active = subprocess.run(
                ["systemctl", "is-active", "--quiet", f"t4panel-php-fpm@{version}.service"],
                check=False).returncode == 0
            if active:
                raise RuntimeError(f"offline recovery requires PHP {version} master to be stopped")
    execution_fd = _runtime_lock(bot, run_root)
    try:
        _rollback(document, root, journal, control,
                  probe or (lambda bot_id, version, runs: _probe(bot_id, version, runs)),
                  run_root, binary_for, validator, offline)
    finally:
        os.close(execution_fd)
    return True


def _recover_all(root, journal_dir, control, run_root, binary_for,
                 validator=None, probe=None, offline=False):
    recovered = []
    for path in sorted(journal_dir.glob("*.json")):
        bot = path.stem
        if not BOT_ID.fullmatch(bot):
            raise ValueError("unexpected file in FPM transaction directory")
        if _recover_one(bot, root, journal_dir, control, run_root, binary_for,
                        validator, probe, offline):
            recovered.append(bot)
    return recovered


def _file_snapshots(root, bot, old, target):
    versions = {target}
    if old:
        versions.add(old)
    result = {}
    for version in versions:
        master, pool = _paths(root, version, bot)
        result[str(master.relative_to(root))] = _read_root_file(master)
        result[str(pool.relative_to(root))] = _read_root_file(pool)
    return result


def _prepare_logs(bot, version, log_root):
    APPLY.secure_directory(log_root)
    APPLY.prepare_log_file(log_root / f"php-fpm-{version}.log", 0, 0o640)
    APPLY.prepare_bot_logs(log_root, bot)


def _stage_target(bot, version, root, log_root, worktree_root, run_root,
                  runtime_root, bootstrap, binary):
    version_root = _ensure_directory(root, version)
    pools = _ensure_directory(root, f"{version}/pools")
    master = version_root / "fpm.conf"
    desired_master = APPLY.master_config(version, pools, log_root)
    previous_master = _read_root_file(master)
    if previous_master not in (None, desired_master):
        raise ValueError("existing shared PHP-FPM master config differs from the managed template")
    if previous_master is None:
        _atomic(master, desired_master)
    _prepare_logs(bot, version, log_root)
    rendered = POOL.render(bot, version, str(worktree_root), str(run_root),
                           str(log_root), str(runtime_root), str(bootstrap)).encode()
    _atomic(pools / f"{bot}.conf", rendered)
    _validate(version, root, binary)


def _worktree(bot, root):
    if not root.is_absolute() or ".." in root.parts or root != Path(root.resolve()):
        raise ValueError("worktree root must be an absolute normalized path")
    parent = root.lstat()
    tree = (root / bot).lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022
            or not stat.S_ISDIR(tree.st_mode) or root / bot != Path((root / bot).resolve())):
        raise ValueError("bot worktree is missing or unsafe")


def _execute(bot, version, *, config_root, log_root, worktree_root, run_root,
             bootstrap, binary_for, control, validator, probe, checkpoint):
    if not BOT_ID.fullmatch(bot) or version not in POOL.VERSIONS:
        raise ValueError("invalid bot ID or unsupported PHP version")
    root = _root_directory(config_root)
    logs = _root_directory(log_root)
    _worktree(bot, Path(worktree_root))
    lock_fd = _lock_config(root)
    execution_fd = None
    try:
        journal_dir = _journal_directory(root)
        pending = sorted(journal_dir.glob("*.json"))
        for path in pending:
            if path.stem != bot:
                raise RuntimeError(
                    f"unrecovered FPM transaction for bot {path.stem}; recover it while drained first")
        _recover_one(bot, root, journal_dir, control, run_root, binary_for,
                     validator, probe)
        execution_fd = _runtime_lock(bot, run_root)
        pools = _pool_versions(root, bot)
        old = next(iter(pools), None)
        _, target_pool = _paths(root, version, bot)
        if old != version and _read_root_file(target_pool) is not None:
            raise ValueError("target PHP version already contains this bot's pool")
        snapshots = _file_snapshots(root, bot, old, version)
        desired = POOL.render(bot, version, str(worktree_root), str(run_root),
                              str(log_root), str(Path(run_root) / "t4panel-runtime"),
                              str(bootstrap)).encode()
        if old == version and pools[version] == desired:
            _validate(version, root, binary_for(version))
            probe(bot, version, run_root)
            return {"botId": bot, "phpVersion": version, "changed": False,
                    "drained": True}
        journal = journal_dir / f"{bot}.json"
        document = {"schema": 1, "botId": bot, "oldVersion": old,
                    "targetVersion": version, "files": _encode_before(snapshots)}
        _journal_write(journal, document)
        touched = set()
        try:
            _stage_target(bot, version, root, logs, Path(worktree_root), Path(run_root),
                          Path(run_root) / "t4panel-runtime", Path(bootstrap),
                          binary_for(version))
            if validator:
                validator(version, root, binary_for(version))
            checkpoint("target-staged")
            if old and old != version:
                _, old_pool = _paths(root, old, bot)
                _unlink_managed(old_pool)
                if _has_pools(root, old):
                    if validator:
                        validator(old, root, binary_for(old))
                    else:
                        _validate(old, root, binary_for(old))
                touched.add(old)
                control(old, _has_pools(root, old))
                _wait_socket_absent(Path(run_root) / f"t4panel-{bot}" / "web.sock")
                checkpoint("old-withdrawn")
            touched.add(version)
            control(version, True)
            checkpoint("target-started")
            probe(bot, version, run_root)
            checkpoint("target-probed")
        except Exception as failure:
            try:
                _rollback(document, root, journal, control, probe, run_root,
                          binary_for, validator, offline=not touched)
            except Exception as rollback:
                raise RuntimeError(
                    f"FPM reconciliation failed ({failure}); rollback failed ({rollback}); "
                    f"journal retained at {journal}") from failure
            raise RuntimeError(f"FPM reconciliation failed and prior state was restored: {failure}") from failure
        _unlink_managed(journal)
        return {"botId": bot, "phpVersion": version, "changed": True,
                "previousPhpVersion": old, "drained": True}
    finally:
        if execution_fd is not None:
            os.close(execution_fd)
        os.close(lock_fd)


def reconcile(bot, version, config_root=CONFIG_ROOT, log_root=LOG_ROOT,
              worktree_root=WORKTREE_ROOT, run_root=RUN_ROOT,
              bootstrap=BOOTSTRAP, binary_for=None, control=None,
              validator=None, probe=None, checkpoint=None):
    binary_for = binary_for or (lambda _version: None)
    control = control or _systemd_sync
    probe = probe or (lambda bot_id, php_version, runs: _probe(bot_id, php_version, runs))
    checkpoint = checkpoint or (lambda _phase: None)
    return _execute(bot, version, config_root=Path(config_root),
                    log_root=Path(log_root), worktree_root=Path(worktree_root),
                    run_root=Path(run_root), bootstrap=Path(bootstrap),
                    binary_for=binary_for, control=control, validator=validator,
                    probe=probe, checkpoint=checkpoint)


def recover_all(config_root=CONFIG_ROOT, run_root=RUN_ROOT, control=None,
                binary_for=None, validator=None, probe=None, offline=False):
    root = _root_directory(config_root)
    journal_dir = _journal_directory(root)
    lock_fd = _lock_config(root)
    try:
        recovered = _recover_all(root, journal_dir, control or _systemd_sync,
                                 Path(run_root), binary_for or (lambda _version: None),
                                 validator, probe, offline)
        return {"recovered": recovered, "offline": offline}
    finally:
        os.close(lock_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    reconcile_parser = sub.add_parser("reconcile")
    reconcile_parser.add_argument("bot_id")
    reconcile_parser.add_argument("php_version")
    recovery = sub.add_parser("recover-all")
    recovery.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("FPM reconciliation must run as root")
    try:
        result = (reconcile(args.bot_id, args.php_version) if args.action == "reconcile"
                  else recover_all(offline=args.offline))
        print(json.dumps(result, separators=(",", ":")))
    except Exception as error:
        print(f"t4panel FPM reconciler: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
