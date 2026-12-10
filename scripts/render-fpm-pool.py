#!/usr/bin/env python3
"""Render one isolated PHP-FPM pool for a shared version master."""
import argparse
import re
import sys


BOT_ID = re.compile(r"^[1-9][0-9]{0,19}$")
SAFE_ROOT = re.compile(r"^/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$")
VERSIONS = {"7.4", "8.1", "8.2", "8.3", "8.4", "8.5", "8.6"}


def checked_root(value):
    if (not isinstance(value, str) or not SAFE_ROOT.fullmatch(value)
            or any(part in (".", "..") for part in value.split("/")[1:])):
        raise ValueError("configured root must be an absolute normalized path")
    return value.rstrip("/") or "/"


def render(bot, version, worktrees="/t4panel", runs="/run", logs="/var/log/t4panel",
           runtime_root="/run/t4panel-runtime",
           bootstrap="/opt/t4panel/runtime/php/bootstrap.php"):
    if not BOT_ID.fullmatch(bot):
        raise ValueError("invalid bot ID")
    if version not in VERSIONS:
        raise ValueError("unsupported PHP version")
    worktree = checked_root(worktrees) + "/" + bot
    runtime = checked_root(runs) + "/t4panel-" + bot
    log_root = checked_root(logs) + "/" + bot
    runtime_root = checked_root(runtime_root)
    if not isinstance(bootstrap, str) or not SAFE_ROOT.fullmatch(bootstrap) or any(
            part in (".", "..") for part in bootstrap.split("/")[1:]):
        raise ValueError("bootstrap must be an absolute normalized path")
    bot_runtime = runtime_root + "/" + bot
    tenant_user = "t4b" + bot
    return f"""; Generated for PHP {version}
[bot_{bot}]
user = {tenant_user}
group = {tenant_user}
env[T4PANEL_BOT_ID] = {bot}
env[T4PANEL_TENANT_ROOT] = {checked_root(worktrees)}
env[T4PANEL_BOT_ROOT] = {worktree}
env[T4PANEL_RUNTIME_ROOT] = {runtime_root}
env[T4PANEL_RUNTIME_DIR] = {bot_runtime}
env[T4PANEL_LIFECYCLE_STATE_ROOT] = /var/lib/t4panel-lifecycle
listen = {runtime}/web.sock
listen.owner = t4panel-router
listen.group = t4panel-router
listen.acl_users = t4panel-router,t4panel-agent
listen.mode = 0660
listen.backlog = 128
pm = ondemand
pm.max_children = 2
pm.process_idle_timeout = 60s
pm.max_requests = 500
ping.path = /_t4panel-ping
ping.response = t4panel-pong-{bot}-php-{version}
clear_env = yes
chdir = {worktree}
security.limit_extensions = .php
catch_workers_output = yes
access.log = {log_root}/access.log
php_admin_flag[display_errors] = off
php_admin_flag[log_errors] = on
php_admin_flag[opcache.enable] = off
php_admin_value[error_log] = {log_root}/php-error.log
php_admin_value[memory_limit] = 128M
php_admin_value[auto_prepend_file] = {bootstrap}
php_admin_value[pdo_mysql.default_socket] = /run/mysqld/mysqld.sock
php_admin_value[mysqli.default_socket] = /run/mysqld/mysqld.sock
php_admin_value[session.save_path] = {worktree}/tmp
php_admin_value[upload_tmp_dir] = {worktree}/tmp
php_admin_value[sys_temp_dir] = {worktree}/tmp
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bot_id")
    parser.add_argument("php_version")
    parser.add_argument("--worktree-root", default="/t4panel")
    parser.add_argument("--run-root", default="/run")
    parser.add_argument("--log-root", default="/var/log/t4panel")
    args = parser.parse_args()
    try:
        sys.stdout.write(render(args.bot_id, args.php_version,
                                args.worktree_root, args.run_root, args.log_root))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
