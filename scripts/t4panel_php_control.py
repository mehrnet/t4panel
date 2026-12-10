#!/usr/bin/env python3
"""Coordinate one test bot's shared PHP-FPM selection with its lifecycle."""
import importlib.util
import os
from pathlib import Path
import stat
import subprocess

from t4panel_lifecycle import checked_bot
from t4panel_migration_fence import assert_unfenced
from t4panel_scheduler_control import control_lock

VERSIONS = frozenset(("7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"))
LIB = Path(__file__).parent


class PHPUnavailable(RuntimeError):
    """The selected PHP runtime is not installed with required extensions."""


def load_reconciler():
    spec = importlib.util.spec_from_file_location("t4panel_php_reconciler", LIB / "reconcile-fpm-pool.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def binary_paths(version):
    if version not in VERSIONS:
        raise ValueError("unsupported PHP version")
    root = Path("/") if version == "8.2" else Path("/opt/t4panel/php") / version
    return root / "usr/bin" / ("php" + version), root / "usr/sbin" / ("php-fpm" + version)


def available(version):
    cli, fpm = binary_paths(version)
    try:
        for path in (cli, fpm):
            info = path.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or not os.access(path, os.X_OK):
                raise PHPUnavailable("PHP runtime is unavailable")
        extensions = ("curl", "pdo_mysql", "mysqli", "mbstring", "xml", "gd", "zip", "bcmath")
        expression = "exit((" + " && ".join("extension_loaded('" + name + "')" for name in extensions) + ") ? 0 : 1);"
        env = {"PATH": "/usr/bin:/bin"}
        if version != "8.2":
            root = Path("/opt/t4panel/php") / version / "config"
            env.update(PHPRC=str(root / "php.ini"), PHP_INI_SCAN_DIR=str(root / "conf.d"))
        result = subprocess.run([str(cli), "-r", expression], env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
        if result.returncode:
            raise PHPUnavailable("PHP runtime is missing required extensions")
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PHPUnavailable("PHP runtime is unavailable") from error


def current(bot, reconciler):
    checked_bot(bot)
    version = reconciler.current_version(bot)
    if version not in VERSIONS:
        raise RuntimeError("bot has no active PHP-FPM pool")
    return version


def status(bot, manager, reconciler):
    checked_bot(bot)
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        descriptor = manager._operation_lock(bot, blocking=False)
        try:
            manager._check_fpm_transaction(bot)
            return {"botId": bot, "phpVersion": current(bot, reconciler)}
        finally:
            os.close(descriptor)


def restore_on_failure(bot, previous, manager, reconciler):
    manager._check_fpm_transaction(bot)
    if current(bot, reconciler) != previous:
        reconciler.reconcile(bot, previous)
    manager._start_locked(bot, 30)


def change_locked(bot, version, manager, reconciler, *, check=available):
    assert_unfenced(manager, bot)
    manager._check_webhook_transition(bot)
    manager._check_fpm_transaction(bot)
    previous = current(bot, reconciler)
    state = manager.state(bot)
    if state["state"] not in ("running", "stopped"):
        raise RuntimeError("bot lifecycle is not stable")
    if state["state"] == "running" and (state["draining"] or state["publicRoute"] != "enabled"):
        raise RuntimeError("running bot is not ready")
    if version == previous:
        return {"botId": bot, "phpVersion": version, "changed": False}
    check(version)
    was_running = state["state"] == "running"
    if was_running:
        manager._stop_locked(bot, 30)
    elif not state["draining"] or state["publicRoute"] != "disabled":
        raise RuntimeError("stopped bot is not fenced")
    try:
        reconciler.reconcile(bot, version)
        if was_running:
            manager._start_locked(bot, 30)
    except Exception:
        if was_running:
            try:
                restore_on_failure(bot, previous, manager, reconciler)
            except Exception:
                pass  # The bot remains fenced; its transaction requires inspection.
        raise
    return {"botId": bot, "phpVersion": version, "changed": True}


def change(bot, version, manager, reconciler, *, check=available):
    checked_bot(bot)
    if version not in VERSIONS:
        raise ValueError("unsupported PHP version")
    with control_lock(bot, root=manager.state_root, owner=manager.root_uid):
        descriptor = manager._operation_lock(bot, blocking=False)
        try:
            return change_locked(bot, version, manager, reconciler, check=check)
        finally:
            os.close(descriptor)
