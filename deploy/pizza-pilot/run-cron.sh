#!/bin/sh
set -eu
# An explicitly assigned shared owner may have made the PHP lock root-only.
# Check before opening it, then check again after acquiring it below.
owner_guard=${T4PANEL_SCHEDULER_OWNER_GUARD:-/usr/local/libexec/t4panel/check-t4panel-scheduler-owner.py}
if /usr/bin/python3 "$owner_guard" 8863203143 legacy; then
    :
else
    owner_status=$?
    if [ "$owner_status" -eq 75 ]; then
        echo 'Skipping cron: another scheduler owns this bot.' >&2
        [ "${T4PANEL_SCHEDULER:-}" = 1 ] && exit 75
        exit 0
    fi
    echo 'Cannot verify scheduler ownership; refusing to run cron.' >&2
    exit 74
fi
# Share the version switcher's exclusive lock for the entire PHP process.
# Open read-only so the tenant cannot replace a root-owned lock in /run/lock.
exec 9</run/lock/t4panel-8863203143-php.lock
if ! flock -n 9; then
    echo 'Skipping cron: PHP version switch or another run holds the lock.' >&2
    [ "${T4PANEL_SCHEDULER:-}" = 1 ] && exit 75
    exit 0
fi
# A drain can begin after scheduler dispatch but before this process acquires
# the runner lock. Recheck under the lock before starting PHP.
if [ -e /run/t4panel-runtime/8863203143/draining ]; then
    echo 'Skipping cron: bot runtime is draining.' >&2
    [ "${T4PANEL_SCHEDULER:-}" = 1 ] && exit 75
    exit 0
fi
# Keep legacy cron fenced after the scheduler owner changes, including reboot.
if /usr/bin/python3 "$owner_guard" 8863203143 legacy; then
    :
else
    owner_status=$?
    if [ "$owner_status" -eq 75 ]; then
        echo 'Skipping cron: another scheduler owns this bot.' >&2
        [ "${T4PANEL_SCHEDULER:-}" = 1 ] && exit 75
        exit 0
    fi
    echo 'Cannot verify scheduler ownership; refusing to run cron.' >&2
    exit 74
fi
# The /run marker is intentionally ephemeral. Keep legacy timer launches
# fenced after reboot by consulting the durable lifecycle state as well.
lifecycle_guard=${T4PANEL_LIFECYCLE_GUARD:-/usr/local/libexec/t4panel/check-t4panel-lifecycle.py}
if /usr/bin/python3 "$lifecycle_guard" 8863203143; then
    :
else
    lifecycle_status=$?
    if [ "$lifecycle_status" -eq 75 ]; then
        echo 'Skipping cron: bot lifecycle is not running.' >&2
        [ "${T4PANEL_SCHEDULER:-}" = 1 ] && exit 75
        exit 0
    fi
    echo 'Cannot verify bot lifecycle state; refusing to run cron.' >&2
    exit 74
fi
# The version switcher changes this file while holding the same lock.
# Read it here rather than using the potentially stale service environment.
. /etc/t4panel-pizza-pilot/php-version.env
. /etc/t4panel-pizza-pilot/php-paths.sh
exec "$T4PANEL_PHP_CLI" -d opcache.enable_cli=0 \
    -d pdo_mysql.default_socket=/run/mysqld/mysqld.sock \
    -d mysqli.default_socket=/run/mysqld/mysqld.sock \
    -d auto_prepend_file=/etc/t4panel-pizza-pilot/bootstrap.php \
    /t4panel/8863203143/cronbot/run.php
